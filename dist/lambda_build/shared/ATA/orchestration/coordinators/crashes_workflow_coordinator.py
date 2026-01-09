#!/usr/bin/env python3
"""
Crashes-specific Workflow Coordinator

This module provides dedicated orchestration for the crashes feature,
following the web_config pattern for clean architecture and maintainability.

Key responsibilities:
- xconf_group filtering and validation
- Separate base/compare data fetching
- Hierarchical structure support
- Clean integration with CrashesMetricsCalculator
"""

from typing import Dict, Any, Optional, List, Tuple, Union, Iterable
import pandas as pd
from datetime import datetime, timedelta
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import importlib
import copy
import uuid
from collections import defaultdict
from dataclasses import dataclass, field

from shared.ATA.business_logic.crashes.hierarchical_reconstructor import (
    CrashesHierarchicalReconstructor,
)
from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger
from shared.ATA.orchestration.penetration_utils import (
    is_combined_penetration,
    apply_gate_wise_override,
    resolve_xconf_group_from_vtc,
    normalize_xconf_value,
    normalize_penetration_values,
    is_subtype_strict,
)
from shared.ATA.orchestration.penetration_orchestrator import (
    PenetrationContext,
    PenetrationFilterResult,
    PenetrationOrchestrator,
)
from src.utils.logger import logger, log_operation
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver


_CRASHES_LEVEL_NAMES = [
    "levelone",
    "leveltwo",
    "levelthree",
    "levelfour",
    "levelfive",
]

_CRASHES_SUM_METRIC_KEYS = {
    "device_reported",
    "metrics_sum",
    "count",
    "reported_count",
    "device_count",
}

_CRASHES_TOTAL_METRIC_KEYS = {
    "total_reported",
    "total_device_count",
}

_CRASHES_PERCENTILE_KEYS = {
    "metrics_25_percentile",
    "metrics_50_percentile",
    "metrics_75_percentile",
    "metrics_90_percentile",
    "metrics_95_percentile",
    "metrics_99_percentile",
}


def _default_float_dict() -> defaultdict[str, float]:
    return defaultdict(float)


def _default_int_dict() -> defaultdict[str, int]:
    return defaultdict(int)


def _default_children_map() -> Dict[str, Dict[str, "_HierarchyAccumulator"]]:
    return {level: {} for level in _CRASHES_LEVEL_NAMES}


@dataclass
class _HierarchyAccumulator:
    parameter: Optional[Any]
    sum_metrics: defaultdict[str, float] = field(default_factory=_default_float_dict)
    avg_sums: defaultdict[str, float] = field(default_factory=_default_float_dict)
    avg_counts: defaultdict[str, int] = field(default_factory=_default_int_dict)
    static_metrics: Dict[str, Any] = field(default_factory=dict)
    total_candidates: List[float] = field(default_factory=list)
    component_groups: set[str] = field(default_factory=set)
    children: Dict[str, Dict[str, "_HierarchyAccumulator"]] = field(
        default_factory=_default_children_map
    )
    provided_averages: List[float] = field(default_factory=list)
    provided_percentages: List[float] = field(default_factory=list)
    provided_sums: List[float] = field(default_factory=list)


def _accumulate_hierarchy_node(
    accumulator: Optional[_HierarchyAccumulator],
    source: Dict[str, Any],
    component_label: Optional[str],
    fallback_parameter: Optional[Any] = None,
) -> _HierarchyAccumulator:
    parameter_value = source.get("parameter", fallback_parameter)
    if accumulator is None:
        accumulator = _HierarchyAccumulator(parameter=parameter_value)
    elif accumulator.parameter is None and parameter_value is not None:
        accumulator.parameter = parameter_value

    if component_label:
        accumulator.component_groups.add(str(component_label))

    metrics = source.get("metrics") or {}
    for key, value in metrics.items():
        if value is None:
            continue
        if key in _CRASHES_SUM_METRIC_KEYS or (
            key.endswith("_count") and key not in _CRASHES_TOTAL_METRIC_KEYS
        ):
            accumulator.sum_metrics[key] += value
        elif key in _CRASHES_TOTAL_METRIC_KEYS:
            accumulator.total_candidates.append(value)
        elif key in _CRASHES_PERCENTILE_KEYS:
            accumulator.avg_sums[key] += value
            accumulator.avg_counts[key] += 1
        elif key == "metrics_average" and isinstance(value, (int, float)):
            accumulator.provided_averages.append(float(value))
        elif key == "metrics_percentage" and isinstance(value, (int, float)):
            accumulator.provided_percentages.append(float(value))
        elif key == "metrics_sum" and isinstance(value, (int, float)):
            accumulator.provided_sums.append(float(value))
        elif key not in {"metrics_average", "metrics_percentage", "metrics_sum"}:
            accumulator.static_metrics.setdefault(key, value)

    for level_name in _CRASHES_LEVEL_NAMES:
        children = source.get(level_name)
        if not children:
            continue
        level_store = accumulator.children.setdefault(level_name, {})
        for child in children:
            child_key = child.get("parameter")
            if child_key is None:
                child_key = (
                    child.get("metric_path")
                    or child.get("marker")
                    or child.get("code")
                    or str(child)
                )
            child_key_str = str(child_key)
            existing = level_store.get(child_key_str)
            level_store[child_key_str] = _accumulate_hierarchy_node(
                existing,
                child,
                component_label,
                fallback_parameter=child_key,
            )

    return accumulator


def _finalize_hierarchy_node(accumulator: _HierarchyAccumulator) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    if accumulator.parameter is not None:
        result["parameter"] = accumulator.parameter

    metrics: Dict[str, Any] = dict(accumulator.static_metrics)

    total_reported = None
    if accumulator.total_candidates:
        total_reported = max(accumulator.total_candidates)
        metrics["total_reported"] = total_reported
    else:
        total_reported = metrics.get("total_reported")

    for key, total in accumulator.sum_metrics.items():
        metrics[key] = total

    for key, total in accumulator.avg_sums.items():
        count = accumulator.avg_counts.get(key, 0)
        if count:
            metrics[key] = total / count

    if accumulator.component_groups:
        groups_sorted = sorted(accumulator.component_groups)
        metrics["_component_groups"] = groups_sorted
        metrics["_component_hits"] = len(groups_sorted)

    device_reported = metrics.get("device_reported")

    metrics_average: Optional[float] = None
    metrics_percentage: Optional[float] = None
    metrics_sum: Optional[float] = None

    metrics_from_counts = False

    if device_reported is not None and total_reported:
        try:
            metrics_average = (float(device_reported) / float(total_reported)) * 100.0
            metrics_from_counts = True
        except ZeroDivisionError:
            metrics_average = None

    if metrics_average is None and accumulator.provided_averages:
        metrics_average = sum(accumulator.provided_averages) / len(
            accumulator.provided_averages
        )

    if not metrics_from_counts and accumulator.provided_percentages:
        metrics_percentage = (
            sum(accumulator.provided_percentages) / len(accumulator.provided_percentages)
        )
        if metrics_average is None:
            metrics_average = metrics_percentage / 100.0

    if metrics_average is None and accumulator.provided_sums:
        metrics_sum = sum(accumulator.provided_sums) / len(accumulator.provided_sums)
        metrics_average = metrics_sum

    if metrics_average is not None:
        metrics["metrics_average"] = metrics_average
        if metrics_from_counts or metrics_percentage is None:
            metrics_percentage = metrics_average * 100.0
        metrics_sum = metrics_sum if metrics_sum is not None else metrics_average

    if metrics_percentage is not None:
        metrics["metrics_percentage"] = metrics_percentage
    if metrics_sum is not None:
        metrics["metrics_sum"] = metrics_sum

    if metrics:
        result["metrics"] = metrics

    for level_name in _CRASHES_LEVEL_NAMES:
        child_store = accumulator.children.get(level_name)
        if child_store:
            result[level_name] = [
                _finalize_hierarchy_node(child_acc)
                for child_acc in child_store.values()
            ]

    return result


def _merge_crashes_component_parameters(
    component_documents: List[Dict[str, Any]]
) -> Dict[str, Dict[str, Any]]:
    if not component_documents:
        return {}

    accumulators: Dict[str, _HierarchyAccumulator] = {}

    for doc in component_documents:
        parameters = doc.get("parameters") or {}
        component_label = (
            doc.get("_component_label")
            or doc.get("xconf_group_original")
            or doc.get("xconf_group")
        )
        for root_key, node in parameters.items():
            accumulator = accumulators.get(root_key)
            accumulators[root_key] = _accumulate_hierarchy_node(
                accumulator,
                node,
                component_label,
                fallback_parameter=root_key,
            )

    return {
        key: _finalize_hierarchy_node(accumulator)
        for key, accumulator in accumulators.items()
    }


class CrashesWorkflowCoordinator:
    """
    Dedicated workflow coordinator for crashes feature.
    Handles all crashes-specific logic following web_config architecture pattern.
    """

    def __init__(self, connection_manager, service_registry):
        """
        Initialize crashes workflow coordinator.

        Args:
            connection_manager: Database connection manager
            service_registry: Service registry for dependency injection
        """
        self.connection_manager = connection_manager
        self.service_registry = service_registry

        # Use global logger instance for crashes
        self.logger = logger or powertools_logger

        self.data_fetcher = service_registry.get_service("data_fetcher")

        # Initialize crashes-specific components
        self.reconstructor = CrashesHierarchicalReconstructor(self.logger)
        self.schema_transformer = SchemaTransformer()

        # Load crashes pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize business logic modules
        self._initialize_business_logic()

        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

        self.logger.info("🧩 CrashesWorkflowCoordinator initialized", extra={})

    def _normalize_parameter_node(
        self, node: Dict[str, Any], fallback: str = ""
    ) -> None:
        """Ensure a parameter node carries a non-empty name and normalize nested children."""
        if not isinstance(node, dict):
            return

        candidates: List[str] = []

        value = node.get("parameter")
        has_numeric_parameter = isinstance(value, (int, float))
        if has_numeric_parameter:
            node["parameter"] = value
        elif isinstance(value, str):
            candidates.append(value)

        if not has_numeric_parameter and isinstance(fallback, str) and fallback:
            candidates.append(fallback)

        for key in ("marker", "crash_signature", "code"):
            candidate = node.get(key)
            if isinstance(candidate, str):
                candidates.append(candidate)

        metric_path = node.get("metric_path")
        if isinstance(metric_path, str) and metric_path:
            candidates.append(metric_path.split("/")[-1])

        if not has_numeric_parameter:
            for candidate in candidates:
                if isinstance(candidate, str) and candidate.strip():
                    node["parameter"] = candidate.strip()
                    break

        for level_key in [
            "levelone",
            "leveltwo",
            "levelthree",
            "levelfour",
            "levelfive",
        ]:
            children = node.get(level_key)
            if isinstance(children, list):
                for child in children:
                    if isinstance(child, dict):
                        child_fallback = (
                            child.get("parameter")
                            or child.get("marker")
                            or child.get("crash_signature")
                        )
                        if not child_fallback:
                            child_metric_path = child.get("metric_path")
                            if isinstance(child_metric_path, str) and child_metric_path:
                                child_fallback = child_metric_path.split("/")[-1]

                        if isinstance(child_fallback, str):
                            fallback_value = child_fallback.strip()
                        elif child_fallback is None:
                            fallback_value = ""
                        else:
                            fallback_value = str(child_fallback)

                        self._normalize_parameter_node(child, fallback_value)

    def _normalize_parameter_tree(self, parameters: Any) -> None:
        """Recursively normalize all parameter nodes within a tree structure."""
        if isinstance(parameters, dict):
            for key, value in parameters.items():
                if isinstance(value, dict):
                    self._normalize_parameter_node(value, key)
                self._normalize_parameter_tree(value)
        elif isinstance(parameters, list):
            for item in parameters:
                if isinstance(item, dict):
                    fallback_raw = (
                        item.get("parameter")
                        or item.get("marker")
                        or item.get("crash_signature")
                        or ""
                    )
                    if isinstance(fallback_raw, str):
                        fallback = fallback_raw.strip()
                    elif fallback_raw is None:
                        fallback = ""
                    else:
                        fallback = str(fallback_raw)
                    self._normalize_parameter_node(item, fallback)
                    self._normalize_parameter_tree(item)

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load crashes pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/crashes.json"
        try:
            with open(config_path, "r") as f:
                config = json.load(f)
                self.logger.info(
                    f"Loaded crashes pipeline configuration from {config_path}"
                , extra={})
                return config
        except Exception as e:
            self.logger.error(f"Failed to load crashes pipeline config: {e}", extra={})
            return {}

    def _initialize_business_logic(self):
        """Initialize business logic modules for crashes."""
        try:
            # Import metrics calculator
            from shared.ATA.business_logic.crashes.metrics_calculator import (
                CrashesMetricsCalculator,
            )

            self.metrics_calculator = CrashesMetricsCalculator(
                self.data_fetcher, self.connection_manager
            )

            # Import decision engine
            from shared.ATA.business_logic.crashes.decision_engine import (
                CrashesDecisionEngine,
            )

            self.decision_engine = CrashesDecisionEngine()

            self.logger.info("Business logic modules initialized for crashes", extra={})
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic modules: {e}", extra={})
            raise

    def _filter_by_xconf_group(
        self,
        data: Union[List[Dict], pd.DataFrame],
        allowed_groups: Union[str, List[str]],
    ) -> Union[List[Dict], pd.DataFrame]:
        """
        Filter data by allowed xconf_groups.

        Args:
            data: Raw data (list of dicts or DataFrame)
            allowed_groups: Allowed xconf_group(s)

        Returns:
            Filtered data in same format as input
        """
        if not allowed_groups:
            return data

        # Ensure allowed_groups is a list
        if isinstance(allowed_groups, str):
            allowed_groups = [allowed_groups]

        if isinstance(data, pd.DataFrame):
            # DataFrame filtering
            if "xconf_group" in data.columns:
                mask = data["xconf_group"].isin(allowed_groups)
                filtered = data[mask]
                self.logger.info(
                    f"Filtered DataFrame: {len(data)} → {len(filtered)} rows (groups: {allowed_groups})"
                )
                return filtered
            return data
        elif isinstance(data, list):
            # List filtering
            filtered = []
            for doc in data:
                doc_group = doc.get("attributes", {}).get(
                    "xconf_group", doc.get("xconf_group")
                )
                if doc_group in allowed_groups:
                    filtered.append(doc)
            self.logger.info(
                f"Filtered list: {len(data)} → {len(filtered)} documents (groups: {allowed_groups})"
            )
            return filtered
        else:
            return data

    def _fetch_crashes_data(
        self,
        version_date: str,
        partner: str,
        version: str,
        penetration: Union[str, List[str]],
        start_date: datetime,
        end_date: datetime,
        time_window: int,
        run_id: Optional[str] = None,
    ) -> Any:
        """
        Fetch crashes data using SIMPLE FETCH + vectorized pandas processing.

        PERFORMANCE OPTIMIZATION:
        - Simple find() query: ~150ms (fast)
        - Aggregation pipeline: 170-700s (slow due to $unwind explosion)
        - Vectorized pandas handles all processing efficiently

        Args:
            version_date: Version-specific date
            partner: Partner name
            version: Firmware version
            penetration: Normalized penetration(s) for filtering
            start_date: Start of date range
            end_date: End of date range
            time_window: Number of days to fetch
            run_id: Optional VTC run_id for Elasticsearch correlation

        Returns:
            Raw crashes documents for vectorized pandas processing
        """
        try:
            # Simple fetch (fast ~150ms) + vectorized pandas processing
            self.logger.info(
                f"[SIMPLE_FETCH] Fetching crashes data for version {version} "
                f"({time_window} days: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')})"
            )
            
            # WARNING: General population (penetration "1") can fetch millions of documents
            # This can cause Lambda timeouts. Add logging to track data volume.
            if penetration == "1":
                self.logger.warning(
                    f"[DATA WARNING] Fetching general_population data (penetration='1') for version {version}. "
                    f"This may return a large dataset and cause performance issues."
                )

            # Track fetch timing to identify bottlenecks
            fetch_start = time.time()
            results = self.data_fetcher.fetch_crashes_simple(
                target_date=end_date,
                versions=[version],
                partner=partner,
                penetration=penetration,
                start_date=start_date,
                end_date=end_date,
                run_id=run_id,
            )
            fetch_elapsed = time.time() - fetch_start

            # Alert if we get too many documents or fetch takes too long
            if len(results) > 50000 or fetch_elapsed > 60:
                self.logger.error(
                    f"[DATA OVERLOAD] Retrieved {len(results)} documents for general_population in {fetch_elapsed:.1f}s. "
                    f"This is likely causing the timeout. Consider adding a LIMIT clause."
                )
            else:
                self.logger.info(
                    f"[FETCH TIMING] Retrieved {len(results)} documents in {fetch_elapsed:.2f}s"
                )
            
            self.logger.info(
                f"[SIMPLE_FETCH] Retrieved {len(results)} raw documents for version {version}"
            )
            return results

        except Exception as e:
            self.logger.error(f"Error fetching crashes data: {e}", exc_info=True)
            return []

    def _fetch_data_for_version(
        self,
        vtc_entry: Dict[str, Any],
        version_date: str,
        partner: str,
        version: str,
        penetration: str,
        filters: List[str],
        window: int,
        source_type: str,
        pen_context_obj: Optional[PenetrationContext],
        penetration_context: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Helper to fetch and aggregate data for a specific version (base or compare).
        Handles both simple and combined penetrations.
        """
        start_date, end_date = self._compute_date_range(version_date, window)
        if start_date is None or end_date is None:
            self.logger.warning(
                "Unable to compute date range for crashes aggregation",
                extra={"version_date": version_date, "window": window, "source_type": source_type},
            )
            return []

        # Extract run_id for ES correlation (available in all paths)
        run_id = vtc_entry.get("run_id") if vtc_entry else None

        if penetration and is_combined_penetration(penetration):
            self.logger.info(
                f"[COMBINED_PENETRATION] Processing combined {source_type} penetration: {penetration}",
            )
            if pen_context_obj:
                component_iterable = pen_context_obj.component_filters(source_type)
            else:
                component_iterable = penetration_context.get(f"{source_type}_component_filters") or []
            
            if not component_iterable:
                component_iterable = []

            total_components = len(component_iterable)
            subtype_token = (vtc_entry.get("sub_type_name") or "").strip()
            
            # OPTIMIZATION: Collect ALL component filters for SINGLE batch fetch
            all_filters: List[str] = []
            component_label_map: Dict[str, str] = {}  # filter -> label mapping
            
            for component_ctx in component_iterable:
                component_label = (
                    component_ctx.get("label")
                    or component_ctx.get("raw")
                    or component_ctx.get("component")
                )
                component_filters = (
                    component_ctx.get("filters")
                    or component_ctx.get("normalized")
                    or component_ctx.get("tokens")
                    or []
                )

                # Preserve original component casing with subtype suffix for fetch calls
                if component_ctx.get("raw") and subtype_token:
                    component_filters = [f"{component_ctx['raw']}_{subtype_token}"]

                if isinstance(component_filters, str):
                    component_filters = [component_filters]
                if not component_filters and component_ctx.get("raw"):
                    component_filters = [component_ctx["raw"]]
                
                # Add to batch and track label mapping
                for f in component_filters:
                    all_filters.append(f)
                    component_label_map[f.lower()] = component_label
            
            self.logger.info(
                f"[COMBINED_PENETRATION] BATCH fetching {source_type} with {total_components} components: {all_filters}",
            )

            # SINGLE batch fetch for ALL components
            batch_data = self._fetch_crashes_data(
                version_date,
                partner,
                version,
                all_filters,  # Pass all filters at once
                start_date,
                end_date,
                window,
                run_id=run_id,
            )
            
            # Normalize and tag documents with their component labels
            normalized_docs = self._normalize_component_documents(batch_data)
            component_results: List[Dict[str, Any]] = []
            if normalized_docs:
                for doc in normalized_docs:
                    # Find matching component label from xconf_group
                    doc_xconf = (doc.get("xconf_group") or "").lower()
                    component_label = component_label_map.get(doc_xconf, doc_xconf)
                    
                    doc.setdefault("_component_label", component_label)
                    normalized_label = normalize_xconf_value(component_label)
                    if normalized_label:
                        doc.setdefault("xconf_group_normalized", normalized_label)
                    doc.setdefault("xconf_group", component_label)
                    doc.setdefault("xconf_group_original", component_label)
                component_results.extend(normalized_docs)

            return self._aggregate_component_documents(
                component_results,
                self._select_combined_label(
                    filters,
                    penetration_context.get(f"effective_{source_type}") or penetration,
                ),
                partner,
                vtc_entry.get(f"{source_type}_total_device_count", 0) if vtc_entry else None,
            )
        else:
            return self._fetch_crashes_data(
                version_date,
                partner,
                version,
                filters,
                start_date,
                end_date,
                window,
                run_id=run_id,
            )

    def _process_single_vtc_entry(
        self, vtc_entry: Dict[str, Any], parameters: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Process a single VTC entry through the crashes pipeline.

        Args:
            vtc_entry: VTC entry to process
            parameters: Processing parameters and pipeline overrides

        Returns:
            Processed result or None if processing fails
        """
        try:
            parameters = parameters or {}
            profile_enabled = parameters.get("_debug_profile", False)
            timings: Dict[str, float] = {}
            
            # Thread timing: Record start time for thread-level monitoring
            thread_start_time = time.time()
            vtc_start_time = thread_start_time

            # Extract vtc_id for logging context
            vtc_id = str(vtc_entry.get("_id", "unknown"))
            run_id = vtc_entry.get("run_id") or vtc_id
            vtc_entry["run_id"] = run_id

            # Remove redundant log - already logged in process_vtc_entries

            # Extract key information
            base_version = vtc_entry.get("base_version", "") or vtc_entry.get(
                "lkg_version", ""
            )
            compare_version = vtc_entry.get("compare_version", "") or vtc_entry.get(
                "version_to_compare", ""
            )
            compare_date = vtc_entry.get("compare_date", "")
            partner = vtc_entry.get("partner", "")
            release_type = vtc_entry.get("release_type", "post")
            comparison_type = vtc_entry.get("comparison_type", "Date Wise Comparison")
            run_id = vtc_entry.get("run_id", vtc_id)

            # Initialize comparison strategy support
            strategy = ComparisonStrategyFactory.get_strategy(comparison_type)
            strategy_prepared = strategy.prepare_vtc_entry(vtc_entry)
            strategy_metadata = strategy.get_comparison_metadata(vtc_entry)
            strategy_windows = strategy.get_data_windows(
                release_type, self.pipeline_config
            )

            if strategy_prepared:
                self.logger.info(
                    "[STRATEGY] %s override applied for run_id=%s",
                    comparison_type,
                    run_id,
                )

            # Resolve version-specific dates
            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
            base_version_date = resolved_dates.get("base_version_date")
            compare_version_date = resolved_dates.get("compare_version_date")

            temporal_config: Optional[Dict[str, Any]] = None
            if base_version_date and compare_version_date:
                base_date_str = self._to_date_string(base_version_date)
                compare_date_str = self._to_date_string(compare_version_date)
                if base_date_str and compare_date_str:
                    temporal_config = strategy.should_use_compare_historical(
                        base_date_str, compare_date_str
                    )
                    if temporal_config.get("use_compare_historical"):
                        self.logger.warning(
                            "[STRATEGY] Temporal asymmetry detected for run_id=%s: %s",
                            run_id,
                            temporal_config.get("warning", ""),
                        )

            # Determine time windows using strategy guidance with config fallback
            time_windows = self._resolve_time_windows(
                release_type, parameters, strategy_windows
            )

            # TIMING: Penetration resolution
            t_pen_start = time.time()
            pen_context_obj, penetration_context = self._resolve_penetration_filters(
                vtc_entry, strategy_metadata
            )

            pipeline_parameters = self._build_pipeline_parameters(
                parameters,
                time_windows,
                vtc_entry,
                strategy_metadata,
                temporal_config,
                strategy_windows,
                penetration_context,
                resolved_dates,
                pen_context_obj,
            )
            timings["setup_and_penetration"] = time.time() - t_pen_start

            if not all([base_version, compare_version, compare_date]):
                self.logger.warning(
                    "Missing required fields in VTC entry", vtc_id=vtc_id, run_id=run_id
                )
                return None

            base_penetration = vtc_entry.get("base_penetration")
            current_penetration = vtc_entry.get("current_penetration")
            base_filters = penetration_context.get("base_filters", [])
            compare_filters = penetration_context.get("compare_filters", [])

            self.logger.debug(
                json.dumps(
                    {
                        "event": "penetration_mapping",
                        "vtc_id": str(vtc_entry.get("_id", "unknown")),
                        "base": base_filters,
                        "compare": compare_filters,
                    }
                )
            )

            parameters = {
                **parameters,
                "pipeline_parameters": pipeline_parameters,
                "resolved_dates": resolved_dates,
            }
            if release_type == "pre":
                base_window = time_windows["affected"]
                compare_window = 1
            else:
                base_window = time_windows["statistical"]  # 7 days - fetch all data upfront
                compare_window = 1

            self.logger.info(
                f"[CRASHES TIME WINDOWS] Release type: {release_type.upper()}, "
                f"Base version window={base_window} days, Compare version window={compare_window} days"
            )

            # TIMING: Data fetching
            t_fetch_start = time.time()
            
            # Parallel fetch base and compare data using ThreadPoolExecutor
            # This significantly reduces latency when both versions require extensive data fetching
            with ThreadPoolExecutor(max_workers=2) as executor:
                base_future = executor.submit(
                    self._fetch_data_for_version,
                    vtc_entry,
                    resolved_dates["base_version_date"],
                    partner,
                    base_version,
                    base_penetration,
                    base_filters,
                    base_window,
                    "base",
                    pen_context_obj,
                    penetration_context,
                )
                compare_future = executor.submit(
                    self._fetch_data_for_version,
                    vtc_entry,
                    resolved_dates["compare_version_date"],
                    partner,
                    compare_version,
                    current_penetration,
                    compare_filters,
                    compare_window,
                    "compare",
                    pen_context_obj,
                    penetration_context,
                )

                try:
                    base_raw_data = base_future.result()
                    compare_raw_data = compare_future.result()
                except Exception as e:
                    self.logger.error(f"Error in parallel data fetch for run_id={run_id}: {e}", exc_info=True)
                    return None

            base_raw_data = self._tag_documents_with_source(base_raw_data, "base")
            compare_raw_data = self._tag_documents_with_source(compare_raw_data, "compare")

            # Early exit if no base data in time window - nothing to compare
            base_count = len(base_raw_data) if base_raw_data else 0
            if base_count == 0:
                self.logger.warning(
                    f"[EARLY_EXIT] No base data for version={base_version} in "
                    f"date range (base_version_date={resolved_dates.get('base_version_date')} - {base_window} days), skipping VTC",
                    extra={"vtc_id": str(vtc_entry.get("_id", "unknown")), "run_id": run_id}
                )
                return None

            timings["data_fetch"] = time.time() - t_fetch_start

            # Log filtering results in structured format
            self.logger.info(
                json.dumps(
                    {
                        "event": "data_filtered",
                        "vtc_id": str(vtc_entry.get("_id", "unknown")),
                        "run_id": run_id,
                        "results": {
                            "base": {
                                "version": base_version,
                                "found": len(base_raw_data) if base_raw_data else 0,
                                "penetration": penetration_context.get(
                                    "base_filters", []
                                ),
                            },
                            "compare": {
                                "version": compare_version,
                                "found": len(compare_raw_data)
                                if compare_raw_data
                                else 0,
                                "penetration": penetration_context.get(
                                    "compare_filters", []
                                ),
                            },
                        },
                        "partner": partner,
                    }
                )
            )

            # TIMING: Pipeline execution (includes metrics calc, decision engine, reconstruction)
            t_pipeline_start = time.time()
            
            # Execute the crashes pipeline using configuration-driven approach with resolved dates
            result = self._execute_crashes_pipeline(
                base_raw_data, compare_raw_data, vtc_entry, parameters
            )
            timings["pipeline_execution"] = time.time() - t_pipeline_start
            
            # Calculate total time
            timings["total"] = time.time() - vtc_start_time
            
            # Record thread end time for thread-level monitoring
            thread_end_time = time.time()
            
            # Log timing profile (always enabled for production debugging)
            self.logger.info(
                f"[PROFILE] VTC {vtc_id} timings: "
                f"setup={timings.get('setup_and_penetration', 0):.2f}s, "
                f"fetch={timings.get('data_fetch', 0):.2f}s, "
                f"pipeline={timings.get('pipeline_execution', 0):.2f}s, "
                f"total={timings.get('total', 0):.2f}s"
            )

            # Return result with thread timing metadata for parent monitoring
            return {
                "result": result,
                "thread_timing": {
                    "thread_start": thread_start_time,
                    "thread_end": thread_end_time,
                    "vtc_id": vtc_id,
                },
            }

        except Exception as e:
            self.logger.error(
                f"Error processing VTC entry: {e}", vtc_id=vtc_id, run_id=run_id, exc_info=True
            )
            return None

    @staticmethod
    def _to_date_string(value: Optional[Union[str, datetime]]) -> Optional[str]:
        """Normalize date input to YYYY-MM-DD string."""
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, str):
            return value.split("T")[0]
        return None

    @staticmethod
    def _to_datetime(value: Optional[Union[str, datetime]]) -> Optional[datetime]:
        """Normalize input to datetime for range computations."""
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.strptime(value.split("T")[0], "%Y-%m-%d")
            except ValueError:
                try:
                    return datetime.fromisoformat(value)
                except ValueError:
                    return None
        return None

    def _compute_date_range(
        self, anchor_date: Optional[Union[str, datetime]], window_days: int
    ) -> Tuple[Optional[datetime], Optional[datetime]]:
        """Compute inclusive start/end dates for a window ending on anchor_date."""
        anchor_dt = self._to_datetime(anchor_date)
        if anchor_dt is None:
            return None, None

        try:
            days = int(window_days)
        except (TypeError, ValueError):
            days = 1

        days = max(1, days)
        start_date = anchor_dt - timedelta(days=days - 1)
        end_date = anchor_dt
        return start_date, end_date

    def _resolve_time_windows(
        self,
        release_type: str,
        parameters: Dict[str, Any],
        strategy_windows: Optional[Dict[str, int]] = None,
    ) -> Dict[str, int]:
        """Resolve time windows from strategy override or configuration."""
        if strategy_windows:
            affected = strategy_windows.get("affected")
            statistical = strategy_windows.get("statistical")
            if affected is not None and statistical is not None:
                return {"affected": affected, "statistical": statistical}

        decision_modes = self.pipeline_config.get("decision_modes", {})
        if release_type in decision_modes:
            mode_config = decision_modes[release_type]
        else:
            mode_config = decision_modes.get("default", {})

        if not mode_config:
            raise ValueError(
                "Missing decision mode configuration for crashes feature. "
                "Ensure crashes.json defines decision_modes with affected_device_count_window and statistical_analysis_window."
            )

        affected_window = mode_config.get("affected_device_count_window")
        statistical_window = mode_config.get("statistical_analysis_window")

        if affected_window is None or statistical_window is None:
            raise ValueError(
                "Incomplete decision mode configuration for crashes feature. "
                "Both affected_device_count_window and statistical_analysis_window are required."
            )

        return {"affected": affected_window, "statistical": statistical_window}

    def _build_pipeline_parameters(
        self,
        parameters: Dict[str, Any],
        time_windows: Dict[str, int],
        vtc_entry: Dict[str, Any],
        strategy_metadata: Dict[str, Any],
        temporal_config: Optional[Dict[str, Any]],
        strategy_windows: Optional[Dict[str, int]],
        penetration_filters: Dict[str, Any],
        resolved_dates: Dict[str, Any],
        pen_context_obj: Optional[PenetrationContext],
    ) -> Dict[str, Any]:
        """Assemble enriched pipeline parameters for metrics and decision layers."""
        config_parameters = self.pipeline_config.get("parameters", {})
        decision_modes = self.pipeline_config.get("decision_modes", {})

        sub_type_active = bool(
            penetration_filters.get("sub_type_active") if penetration_filters else False
        )
        pipeline_parameters = {
            "parameters": config_parameters,
            "decision_modes": decision_modes,
            "affected_device_count_window": time_windows.get("affected"),
            "statistical_analysis_window": time_windows.get("statistical"),
            "comparison_strategy_metadata": strategy_metadata,
            "comparison_temporal_config": temporal_config,
            "comparison_windows": strategy_windows,
            "comparison_type": vtc_entry.get("comparison_type", "Date Wise Comparison"),
            "release_type": vtc_entry.get("release_type", "post"),
            "vtc_entry": vtc_entry,
            "base_version_date": resolved_dates.get("base_version_date"),
            "compare_version_date": resolved_dates.get("compare_version_date"),
            "penetration_sub_type_active": sub_type_active,
            "penetration_sub_type": penetration_filters.get("sub_type_name") if penetration_filters else None,
            "penetration_sub_type_token_count": penetration_filters.get("sub_type_token_count") if penetration_filters else 0,
            "penetration_sub_type_tokens_truncated": penetration_filters.get("sub_type_tokens_truncated") if penetration_filters else False,
        }

        if pen_context_obj:
            pipeline_parameters["penetration_filters"] = pen_context_obj.pipeline_parameters
            pipeline_parameters["penetration_filters_metadata"] = pen_context_obj.to_pipeline_metadata()
        else:
            pipeline_parameters["penetration_filters"] = penetration_filters.get("pipeline_payload") if penetration_filters else None
            pipeline_parameters["penetration_filters_metadata"] = penetration_filters.get("pipeline_metadata") if penetration_filters else None

        if penetration_filters:
            pipeline_parameters["penetration_filters_payload"] = penetration_filters.get("pipeline_payload")
            pipeline_parameters["penetration_filters_base_components"] = penetration_filters.get("base_component_filters")
            pipeline_parameters["penetration_filters_compare_components"] = penetration_filters.get("compare_component_filters")
            pipeline_parameters["penetration_filters_base_tokens"] = penetration_filters.get("base_components")
            pipeline_parameters["penetration_filters_compare_tokens"] = penetration_filters.get("compare_components")
            pipeline_parameters["penetration_filters_raw_context"] = penetration_filters.get("raw_context")

        if time_windows.get("affected") is not None:
            pipeline_parameters["time_window"] = time_windows["affected"]

        if "_cached_time_window_resolutions" in parameters:
            pipeline_parameters["_cached_time_window_resolutions"] = parameters[
                "_cached_time_window_resolutions"
            ]

        return pipeline_parameters

    def _resolve_penetration_filters(
        self,
        vtc_entry: Dict[str, Any],
        strategy_metadata: Optional[Dict[str, Any]] = None,
    ) -> PenetrationFilterResult:
        if not hasattr(self, "penetration_orchestrator") or self.penetration_orchestrator is None:
            self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

        pen_context = self.penetration_orchestrator.prepare_penetration_context(
            vtc_entry,
            strategy_metadata=strategy_metadata,
        )

        raw_context: Dict[str, Any] = dict(pen_context.raw_context or {})

        def _normalize_tokens(values: Optional[Iterable[Any]]) -> List[str]:
            return [str(token).lower() for token in values or [] if token]

        base_filters = _normalize_tokens(pen_context.base_filters)
        compare_filters = _normalize_tokens(
            pen_context.compare_filters or pen_context.base_filters
        )
        sub_type_name = (
            str(pen_context.sub_type_name).lower() if pen_context.sub_type_name else None
        )
        sub_type_tokens = raw_context.get("sub_type_tokens", [])
        sub_type_tokens = [str(token).lower() for token in sub_type_tokens if token]
        sub_type_token_count = raw_context.get(
            "sub_type_token_count", len(sub_type_tokens)
        )
        sub_type_tokens_truncated = raw_context.get("sub_type_tokens_truncated", False)
        sub_type_active = raw_context.get("sub_type_active", bool(sub_type_name))

        if not sub_type_active:
            sub_type_name = None
            sub_type_tokens = []
            sub_type_token_count = 0

        log_operation(
            "penetration_context_resolved",
            details={
                "feature": getattr(self, "feature_name", "crashes"),
                "sub_type": sub_type_name,
                "sub_type_active": sub_type_active,
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": raw_context.get("effective_base_penetration") or pen_context.base_penetration,
                "effective_compare": raw_context.get("effective_compare_penetration") or pen_context.compare_penetration,
                "gate_wise_override": bool(vtc_entry.get("_gate_wise_override_applied")) if vtc_entry else False,
                "subtype_strict_mode": is_subtype_strict(),
                "sub_type_token_count": sub_type_token_count,
                "sub_type_tokens_truncated": sub_type_tokens_truncated,
                "sub_type_tokens": sub_type_tokens,
            },
            status="info",
        )

        try:
            log_operation(
                "penetration_filters_built",
                details={
                    "feature": getattr(self, "feature_name", "crashes"),
                    "sub_type": sub_type_name,
                    "base_filters": base_filters,
                    "compare_filters": compare_filters,
                    "gate_wise": bool(
                        vtc_entry
                        and str(vtc_entry.get("comparison_type", "")).strip().lower()
                        == "gate wise comparison"
                    ),
                    "subtype_strict_mode": is_subtype_strict(),
                    "sub_type_active": sub_type_active,
                    "sub_type_token_count": sub_type_token_count,
                    "sub_type_tokens_truncated": sub_type_tokens_truncated,
                    "sub_type_tokens": sub_type_tokens,
                    "vtc_run_id": vtc_entry.get("run_id") if vtc_entry else None,
                },
                status="info",
            )
        except Exception as e:
            self.logger.debug(
                f"[crashes.penetration_filters_built] logging failed: {e}"
            , extra={})

        metadata = {
            "effective_base": raw_context.get("effective_base_penetration") or pen_context.base_penetration,
            "effective_compare": raw_context.get("effective_compare_penetration") or pen_context.compare_penetration,
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "base_component_filters": raw_context.get("base_component_filters", []) or pen_context.component_filters("base"),
            "compare_component_filters": raw_context.get("compare_component_filters", []) or pen_context.component_filters("compare"),
            "base_components": pen_context.base_components,
            "compare_components": pen_context.compare_components,
            "sub_type_name": sub_type_name,
            "sub_type_active": sub_type_active,
            "sub_type_token_count": sub_type_token_count,
            "sub_type_tokens_truncated": sub_type_tokens_truncated,
            "sub_type_tokens": sub_type_tokens,
            "pipeline_payload": pen_context.pipeline_parameters,
            "pipeline_metadata": pen_context.to_pipeline_metadata(),
            "raw_context": raw_context,
        }

        return PenetrationFilterResult(pen_context, metadata)

    def _select_combined_label(
        self,
        filters: Optional[List[str]],
        fallback: Optional[str],
    ) -> Optional[str]:
        for value in filters or []:
            value_str = str(value).strip()
            if not value_str:
                continue
            if "_" in value_str:
                return value_str.lower()
        if fallback:
            return str(fallback).strip().lower()
        return None

    def _filter_bulk_data_for_version(
        self,
        bulk_data: Union[List, pd.DataFrame],
        version: str,
        partner: str,
        penetration: Union[str, List[str]],
    ) -> Union[List, pd.DataFrame]:
        """Retained for compatibility: filter legacy bulk payloads by version and penetration."""
        if bulk_data is None:
            return []

        normalized_partner = partner.lower() if partner else None
        normalized_penetrations = {
            normalize_xconf_value(token).lower()
            for token in normalize_penetration_values(penetration)
            if token
        }
        normalized_penetrations.discard("")

        if isinstance(bulk_data, pd.DataFrame):
            working = bulk_data.copy()
            if "attributes.imageName" in working.columns:
                working = working[working["attributes.imageName"] == version]
            if normalized_partner and "attributes.partner" in working.columns:
                working = working[
                    working["attributes.partner"].astype(str).str.lower()
                    == normalized_partner
                ]

            if normalized_penetrations:
                if "xconf_group_normalized" in working.columns:
                    working = working[
                        working["xconf_group_normalized"]
                        .astype(str)
                        .str.lower()
                        .isin(normalized_penetrations)
                    ]
                elif "xconf_group" in working.columns:
                    # VECTORIZED: Create normalized column once using .map() instead of repeated .apply()
                    # .map() is faster than .apply() for element-wise Series operations
                    working = working.copy()
                    working.loc[:, "xconf_group_normalized"] = (
                        working["xconf_group"]
                        .map(normalize_xconf_value)
                        .astype(str)
                        .str.lower()
                    )
                    working = working[
                        working["xconf_group_normalized"].isin(normalized_penetrations)
                    ]
            return working

        if isinstance(bulk_data, list):
            filtered: List[Dict[str, Any]] = []
            for doc in bulk_data:
                if not isinstance(doc, dict):
                    continue
                attrs = doc.get("attributes", {})
                if attrs.get("imageName") != version:
                    continue
                partner_value = attrs.get("partner")
                if normalized_partner and str(partner_value).lower() != normalized_partner:
                    continue
                if normalized_penetrations:
                    candidate = doc.get("xconf_group_normalized") or doc.get("xconf_group")
                    candidate_norm = normalize_xconf_value(candidate)
                    if not candidate_norm or candidate_norm.lower() not in normalized_penetrations:
                        continue
                filtered.append(doc)
            return filtered

        return []

    def _has_hierarchical_structure(self, data: Any) -> bool:
        """Check if data has hierarchical structure."""
        if isinstance(data, list) and data:
            # Check first item for hierarchical indicators
            first_item = data[0] if data else {}
            return (
                "metric_path" in first_item
                or "hierarchy_level" in first_item
                or "levelone" in str(first_item.get("parameters", {})).lower()
            )
        return False

    def _tag_documents_with_source(
        self,
        documents: Union[List[Dict[str, Any]], pd.DataFrame, None],
        source_type: str,
    ) -> List[Dict[str, Any]]:
        """Attach source metadata to documents to prevent cross-contamination."""
        if documents is None:
            return []

        if isinstance(documents, pd.DataFrame):
            iterable = documents.to_dict("records")
        else:
            iterable = documents

        tagged: List[Dict[str, Any]] = []
        for item in iterable:
            if not isinstance(item, dict):
                continue
            doc = copy.deepcopy(item)
            doc.setdefault("_data_source", source_type)
            doc.setdefault("_doc_id", f"{source_type}_{uuid.uuid4().hex[:8]}")
            tagged.append(doc)

        return tagged

    def _normalize_component_documents(
        self, component_data: Any
    ) -> List[Dict[str, Any]]:
        """Normalize component data into a list of daily_metrics-style documents."""
        normalized: List[Dict[str, Any]] = []

        if component_data is None:
            return normalized

        if isinstance(component_data, dict):
            normalized.append(component_data)
            return normalized

        if isinstance(component_data, list):
            for item in component_data:
                normalized.extend(self._normalize_component_documents(item))
            return normalized

        if isinstance(component_data, pd.DataFrame):
            if component_data.empty:
                return normalized

            if "parameters" in component_data.columns:
                records = component_data.to_dict("records")
                normalized.extend([rec for rec in records if isinstance(rec, dict)])
            else:
                records = component_data.to_dict("records")
                for rec in records:
                    param_name = (
                        rec.get("code") or rec.get("metric_path") or rec.get("marker")
                    )
                    if not param_name:
                        continue
                    document = {
                        "metrics_date": rec.get("metrics_date"),
                        "parameters": {
                            param_name: {
                                "metrics": {
                                    "device_reported": rec.get(
                                        "device_reported", rec.get("count", 0)
                                    ),
                                    "total_reported": rec.get(
                                        "total_reported",
                                        rec.get("total_device_count", 0),
                                    ),
                                    "metrics_average": rec.get("metrics_average"),
                                }
                            }
                        },
                    }
                    normalized.append(document)

            return normalized

        self.logger.warning(
            f"[COMBINED_PENETRATION] Skipping unsupported component data type: {type(component_data)}"
        )
        return normalized

    def _aggregate_component_documents(
        self,
        component_docs: List[Dict[str, Any]],
        combined_penetration: Optional[str],
        partner: Optional[str],
        vtc_total_devices: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Aggregate component documents by metrics_date using penetration aggregator."""

        if not component_docs:
            return []

        docs_by_date: Dict[Any, List[Dict[str, Any]]] = {}
        for doc in component_docs:
            if not isinstance(doc, dict):
                continue

            key = doc.get("metrics_date")
            docs_by_date.setdefault(key, []).append(doc)

        aggregated_docs: List[Dict[str, Any]] = []

        for key, docs in docs_by_date.items():
            aggregated_parameters = _merge_crashes_component_parameters(docs)
            if not aggregated_parameters:
                continue

            template_doc = copy.deepcopy(docs[0])
            template_doc["parameters"] = aggregated_parameters

            if combined_penetration:
                template_doc["xconf_group"] = combined_penetration
                normalized_label = normalize_xconf_value(combined_penetration)
                if normalized_label:
                    template_doc["xconf_group_normalized"] = normalized_label
                template_doc["xconf_group_original"] = combined_penetration

            attributes = template_doc.setdefault("attributes", {})
            if partner:
                attributes["partner"] = str(partner).lower()

            component_groups: set[str] = set()
            for doc in docs:
                label = (
                    doc.get("_component_label")
                    or doc.get("xconf_group_original")
                    or doc.get("xconf_group")
                )
                if label:
                    component_groups.add(str(label))

            if component_groups:
                template_doc["_component_groups"] = sorted(component_groups)
                template_doc["_component_hits"] = len(component_groups)

            aggregated_docs.append(template_doc)

        return aggregated_docs

    def _execute_crashes_pipeline(
        self,
        base_raw_data: Any,
        compare_raw_data: Any,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Execute the crashes analysis pipeline using config steps.

        Args:
            base_raw_data: Base version data
            compare_raw_data: Compare version data
            vtc_entry: VTC entry being processed
            parameters: Pipeline parameters

        Returns:
            Analysis results or None if pipeline fails
        """
        try:
            # Extract vtc_id for logging context
            vtc_id = str(vtc_entry.get("_id", "unknown"))

            # Extract key information
            base_version = vtc_entry.get("base_version", "") or vtc_entry.get(
                "lkg_version", ""
            )
            compare_version = vtc_entry.get("compare_version", "") or vtc_entry.get(
                "version_to_compare", ""
            )
            compare_date = vtc_entry.get("compare_date", "")
            partner = vtc_entry.get("partner", "")

            # Prepare pipeline parameters
            pipeline_params = parameters.get("pipeline_parameters", {}).copy()
            # Add the config parameters to the pipeline parameters
            pipeline_params["parameters"] = self.pipeline_config.get("parameters", {})

            # Resolve time windows based on release type
            release_type = vtc_entry.get("release_type", "post")
            decision_modes = self.pipeline_config.get("decision_modes", {})
            mode_config = decision_modes.get(
                release_type, decision_modes.get("default", {})
            )

            # Add time window configuration to pipeline parameters
            if "affected_device_count_window" in mode_config:
                pipeline_params["affected_device_count_window"] = mode_config[
                    "affected_device_count_window"
                ]
            if "statistical_analysis_window" in mode_config:
                pipeline_params["statistical_analysis_window"] = mode_config[
                    "statistical_analysis_window"
                ]
            if "time_window" in mode_config:
                pipeline_params["time_window"] = mode_config["time_window"]

            # Add decision modes to pipeline parameters
            pipeline_params["decision_modes"] = decision_modes

            # CRITICAL: Add vtc_entry to pipeline parameters for decision mode selection
            pipeline_params["vtc_entry"] = vtc_entry

            # Build context for pipeline execution
            pipeline_steps = self.pipeline_config.get("pipeline", [])

            # PHASE 1 FIX: Keep base and compare data SEPARATED
            # Do NOT combine them to prevent cross-version contamination
            # Log data separation in debug mode
            self.logger.debug(
                f"[CRASHES_FIX] Data separated - base: {len(base_raw_data) if base_raw_data else 0}, compare: {len(compare_raw_data) if compare_raw_data else 0}",
                vtc_id=vtc_id,
            )

            # Extract resolved dates from parameters
            resolved_dates = parameters.get("resolved_dates", {})

            context = {
                # Set raw_data to None to force separated processing path
                "raw_data": None,
                # Pass separated data for proper processing
                "base_raw_data": base_raw_data,
                "compare_raw_data": compare_raw_data,
                "base_version": base_version,
                "compare_version": compare_version,
                "compare_date": compare_date,
                "base_version_date": resolved_dates.get(
                    "base_version_date", compare_date
                ),
                "compare_version_date": resolved_dates.get(
                    "compare_version_date", compare_date
                ),
                "partner": partner,
                "vtc_entry": vtc_entry,
                "pipeline_parameters": pipeline_params,
                "feature": "crashes",
            }

            # Execute each pipeline step with timing
            step_timings = {}
            for step in pipeline_steps:
                step_name = step.get("step_name")
                step_start = time.time()
                # Log pipeline step execution in debug mode
                self.logger.debug(
                    json.dumps(
                        {"event": "pipeline_step", "step": step_name, "vtc_id": vtc_id}
                    )
                )

                # Load module and class
                module_name = step.get("module")
                class_name = step.get("class")
                method_name = step.get("method")

                try:
                    module = importlib.import_module(module_name)
                    cls = getattr(module, class_name)

                    # Get dependencies
                    dependencies = {}
                    for dep in step.get("dependencies", []):
                        if dep == "logger":
                            dependencies[dep] = self.logger
                        else:
                            dependencies[dep] = self.service_registry.get_service(dep)

                    # Instantiate class
                    instance = cls(**dependencies)

                    # Get inputs
                    inputs = {}
                    for input_key in step.get("inputs", []):
                        if input_key in context:
                            inputs[input_key] = context[input_key]

                    # Execute method
                    method = getattr(instance, method_name)
                    result = method(**inputs)

                    # Handle special cases for crashes metrics calculator result
                    if step_name == "calculate_metrics":
                        if isinstance(result, dict):
                            if result.get("status") == "error":
                                self.logger.error(
                                    f"Metrics calculation failed: {result.get('message')}",
                                    vtc_id=vtc_id,
                                )
                                return None
                            if result.get("status") == "no_data":
                                # Log structured no-data warning with details
                                self.logger.warning(
                                    json.dumps(
                                        {
                                            "event": "no_data",
                                            "vtc_id": str(
                                                vtc_entry.get("_id", "unknown")
                                            ),
                                            "reason": "no_metrics_data",
                                            "versions": {
                                                "base": base_version,
                                                "compare": compare_version,
                                            },
                                            "partner": partner,
                                        }
                                    )
                                )
                                return self._create_no_data_result(
                                    vtc_entry, compare_date
                                )
                            # Store the metrics data for next step
                            context["metrics_result"] = result
                        else:
                            context["metrics_result"] = result

                    # Store outputs
                    outputs = step.get("outputs", [])
                    if outputs and result is not None:
                        if len(outputs) == 1:
                            context[outputs[0]] = result
                        else:
                            for i, output in enumerate(outputs):
                                if i < len(result):
                                    context[output] = result[i]
                    
                    # Record step timing
                    step_timings[step_name] = time.time() - step_start

                except Exception as e:
                    step_timings[step_name] = time.time() - step_start
                    self.logger.error(
                        f"Pipeline step {step_name} failed: {e}", vtc_id=vtc_id
                    )
                    return None

            # Get final results
            final_results = context.get("final_analysis_results", {})

            # Apply hierarchical reconstruction if needed
            reconstruction_time = 0.0
            if final_results and "parameters" in final_results:
                params = final_results.get("parameters", {})

                # Check if reconstruction is needed
                needs_reconstruction = self._needs_hierarchical_reconstruction(params)

                if needs_reconstruction:
                    recon_start = time.time()
                    self.logger.info(
                        "🧩 [CRASHES] Applying hierarchical reconstruction",
                        vtc_id=vtc_id,
                    )
                    final_results = self._apply_hierarchical_reconstruction(
                        final_results, vtc_entry
                    )
                    reconstruction_time = time.time() - recon_start
                    step_timings["hierarchical_reconstruction"] = reconstruction_time

            # Log pipeline step breakdown
            step_timing_str = ", ".join(f"{k}={v:.2f}s" for k, v in step_timings.items())
            self.logger.info(f"[PIPELINE_STEPS] VTC {vtc_id}: {step_timing_str}", extra={})

            # Format result using ATAResultSchema
            return self._format_result(final_results, vtc_entry, context)

        except Exception as e:
            self.logger.error(
                f"Crashes pipeline execution failed: {e}", vtc_id=vtc_id, exc_info=True
            )
            return None

    def _needs_hierarchical_reconstruction(self, params: Any) -> bool:
        """Check if parameters need hierarchical reconstruction."""
        if isinstance(params, dict) and "crashes" in params:
            crashes_params = params.get("crashes", {})
            if (
                isinstance(crashes_params, dict)
                and "marker_decisions" in crashes_params
            ):
                marker_decisions = crashes_params.get("marker_decisions", [])
                if isinstance(marker_decisions, list) and marker_decisions:
                    # Check for hierarchical indicators
                    first_item = marker_decisions[0]
                    return (
                        "metric_path" in first_item
                        or "hierarchy_level" in first_item
                        or "levelone" in str(first_item).lower()
                    )
        elif isinstance(params, list) and params:
            # Direct list of parameters
            first_item = params[0]
            return (
                "metric_path" in first_item
                or "hierarchy_level" in first_item
                or "levelone" in str(first_item).lower()
            )
        return False

    def _apply_hierarchical_reconstruction(
        self, analysis_results: Dict[str, Any], vtc_entry: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Apply hierarchical reconstruction to analysis results."""
        try:
            # Use the hierarchical processor for crashes
            from shared.ATA.orchestration.hierarchical_processor import (
                get_hierarchical_processor,
            )

            processor = get_hierarchical_processor("crashes", logger=self.logger)

            # Get the data from results
            params = analysis_results.get("parameters", {}).get("crashes", {})
            if isinstance(params, dict) and "marker_decisions" in params:
                data = params["marker_decisions"]
            else:
                data = analysis_results.get("data", [])

            # Convert to DataFrame if needed
            if isinstance(data, list):
                df = pd.DataFrame(data)
            else:
                df = data
            base_penetration = vtc_entry.get("base_penetration", "")
            current_penetration = vtc_entry.get("current_penetration", "")

            # Reconstruct hierarchical structure
            hierarchical_result = processor.reconstruct_hierarchical_result(
                df, vtc_entry, feature="crashes"
            )

            # Update analysis results with hierarchical structure
            if hierarchical_result.get("parameters"):
                analysis_results["parameters"] = hierarchical_result["parameters"]
                analysis_results["has_hierarchical_structure"] = True

            return analysis_results

        except Exception as e:
            self.logger.error(f"Error applying hierarchical reconstruction: {e}", extra={})
            return analysis_results

    def _create_no_data_result(
        self, vtc_entry: Dict[str, Any], compare_date: str
    ) -> Dict[str, Any]:
        """Create a result when no data is found."""
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get("base_total_device_count", 0),
            compare_total_count=vtc_entry.get("compare_total_device_count", 0),
        )

        # ALWAYS use base_penetration for xconf_group to reflect BASE version's data source
        xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                "feature": "crashes",
                "metrics_date": compare_date,
                "xconf_group": xconf_group,
            },
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters={},
            analysis_date=compare_date,
        )

        if result is None:
            self.logger.info(
                "[CRASHES] Skipping no-data result due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get("_id", "unknown")),
                    "run_id": vtc_entry.get("run_id"),
                },
            )
            return None

        result["status"] = "no_data"
        result["message"] = "No crashes data found for analysis"

        return result

    def _format_result(
        self,
        analysis_results: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Format crashes results using ATAResultSchema."""
        try:
            # Extract parameters
            parameters = analysis_results.get("parameters", {})

            self._normalize_parameter_tree(parameters)

            # Build parameters object
            if isinstance(parameters, dict) and parameters:
                # Use parameters directly if already structured
                parameters_obj = parameters
            else:
                # OPTION 4: Handle DataFrame from pipeline (single conversion point)
                params_data = analysis_results.get("data")
                if isinstance(params_data, pd.DataFrame):
                    # Use optimized DataFrame conversion (7.5x faster than to_dict)
                    parameters_obj = ATAResultSchema.build_parameters_from_dataframe(
                        params_data, feature_name="crashes", vtc_entry=vtc_entry
                    )
                else:
                    # Fallback for List[Dict] format
                    parameters_obj = ATAResultSchema.build_parameters(
                        params_data or [], feature_name="crashes"
                    )

            # Build attributes with device counts from VTC entry
            attributes = ATAResultSchema.build_attributes(
                vtc_entry=vtc_entry,
                base_total_count=vtc_entry.get("base_total_device_count", 0),
                compare_total_count=vtc_entry.get("compare_total_device_count", 0),
            )

            # Get compare_date for analysis_date
            compare_date = context.get("compare_date")
            if isinstance(compare_date, str):
                analysis_date = compare_date
            else:
                analysis_date = (
                    compare_date.strftime("%Y-%m-%d") if compare_date else None
                )

            # Extract xconf_group from VTC entry - ALWAYS use base_penetration
            # This ensures xconf_group reflects the BASE version's data source
            base_penetration = vtc_entry.get("base_penetration", "unknown")
            xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

            self.logger.debug(
                f"[XCONF_GROUP_FIX] Using base_penetration: {base_penetration} → {xconf_group}"
            , extra={})

            # Create result document
            result = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc={
                    "feature": "crashes",
                    "metrics_date": context.get("compare_date"),
                    "xconf_group": xconf_group,
                },
                vtc_entry=vtc_entry,
                attributes=attributes,
                parameters=parameters_obj,
                analysis_date=analysis_date,
            )

            if result is None:
                self.logger.info(
                    "[CRASHES] Skipping result document because schema filtering removed all parameters",
                    extra={
                        "vtc_id": str(vtc_entry.get("_id", "unknown")),
                        "run_id": vtc_entry.get("run_id"),
                    },
                )
                return None

            # Add decision from analysis results
            if "decision" in analysis_results:
                result["decision"] = analysis_results["decision"]

            return result

        except Exception as e:
            self.logger.error(f"Error formatting crashes result: {e}", exc_info=True)
            return None

    def process_vtc_entries(
        self, vtc_entries: List[Dict[str, Any]], parameters: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries in batches to prevent queue timeouts.

        FIXED: Process VTCs in smaller batches (50) instead of all at once (268)
        This reduces queue wait times from 340s to ~20s by preventing sequential
        processing bottleneck.

        Args:
            vtc_entries: List of VTC entries to process
            parameters: Processing parameters

        Returns:
            List of processed results
        """
        parameters = parameters or {}
        profile_enabled = parameters.get("_debug_profile", False)
        batch_start_time = time.time()

        # Apply VTC limiting if specified (for debugging)
        max_vtcs = parameters.get("_debug_max_vtcs")
        original_count = len(vtc_entries)
        if max_vtcs and len(vtc_entries) > max_vtcs:
            self.logger.info(f"[DEBUG] Limiting VTCs from {len(vtc_entries)} to {max_vtcs}")
            vtc_entries = vtc_entries[:max_vtcs]

        # BATCH PROCESSING: Process VTCs in smaller batches to prevent queue timeouts
        BATCH_SIZE = 25  # Reduced from 50: further optimization for slow VTCs (target: <20s per batch)
        all_results = []
        all_thread_timing_stats = []

        total_batches = (len(vtc_entries) + BATCH_SIZE - 1) // BATCH_SIZE

        self.logger.info(
            json.dumps(
                {
                    "event": "vtc_batch_processing_start",
                    "total_vtcs": len(vtc_entries),
                    "original_count": original_count,
                    "batch_size": BATCH_SIZE,
                    "total_batches": total_batches,
                    "limited": max_vtcs is not None,
                    "profile_enabled": profile_enabled,
                }
            )
        )

        # Process VTCs in batches to reduce queue wait times
        for batch_num in range(total_batches):
            batch_start_idx = batch_num * BATCH_SIZE
            batch_end_idx = min(batch_start_idx + BATCH_SIZE, len(vtc_entries))
            batch_vtcs = vtc_entries[batch_start_idx:batch_end_idx]

            batch_start_time = time.time()
            self.logger.info(
                f"[BATCH] Processing batch {batch_num + 1}/{total_batches} "
                f"({len(batch_vtcs)} VTCs: indices {batch_start_idx}-{batch_end_idx - 1})"
            )

            # Log connection pool stats before batch processing
            self.logger.info(f"[POOL_MONITOR] Batch {batch_num + 1}: {self.connection_manager.get_connection_pool_stats()}")

            batch_results = []
            completed_count = 0
            batch_thread_timing_stats = []

            # Use ThreadPoolExecutor for parallel processing within this batch
            # OPTIMIZED: 4 workers for I/O-bound DocumentDB operations
            # AWS best practice: 2-4 workers for database I/O to prevent connection contention
            max_workers = min(len(batch_vtcs), 4) if batch_vtcs else 1

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                # Track submission times for each future
                future_to_vtc = {}
                future_submit_times = {}
                for i, vtc_entry in enumerate(batch_vtcs, batch_start_idx + 1):
                    submit_time = time.time()
                    future = executor.submit(self._process_single_vtc_entry, vtc_entry, parameters)
                    future_to_vtc[future] = i
                    future_submit_times[future] = submit_time

                for future in as_completed(future_to_vtc):
                    i = future_to_vtc[future]
                    submit_time = future_submit_times[future]
                    completed_count += 1
                    try:
                        wrapped_result = future.result()
                        response_time = time.time()

                        if wrapped_result:
                            # Extract actual result and thread timing from wrapped response
                            actual_result = wrapped_result.get("result")
                            thread_timing = wrapped_result.get("thread_timing", {})

                            if actual_result:
                                batch_results.append(actual_result)

                            # Calculate thread-level metrics if timing data available (always log for production monitoring)
                            if thread_timing:
                                thread_start = thread_timing.get("thread_start", submit_time)
                                thread_end = thread_timing.get("thread_end", response_time)
                                vtc_id = thread_timing.get("vtc_id", f"vtc_{i}")

                                # Calculate timing breakdowns
                                queue_wait = thread_start - submit_time  # Time waiting in queue
                                child_execution = thread_end - thread_start  # Actual processing time
                                response_overhead = response_time - thread_end  # Time to get result back
                                total_roundtrip = response_time - submit_time  # Total time

                                # Store for aggregate stats
                                batch_thread_timing_stats.append({
                                    "queue_wait": queue_wait,
                                    "child_execution": child_execution,
                                    "response_overhead": response_overhead,
                                    "total_roundtrip": total_roundtrip,
                                })

                                # Log individual thread timing (always enabled for production monitoring)
                                self.logger.info(
                                    f"[THREAD TIMING] Batch {batch_num + 1}, VTC {vtc_id}: "
                                    f"queue_wait={queue_wait:.3f}s, "
                                    f"child_exec={child_execution:.2f}s, "
                                    f"response_overhead={response_overhead:.4f}s, "
                                    f"total={total_roundtrip:.2f}s"
                                )

                                # Alert on slow VTCs (>30s child execution)
                                if child_execution > 30:
                                    self.logger.warning(
                                        f"[SLOW VTC] Batch {batch_num + 1}, VTC {vtc_id}: "
                                        f"Processing took {child_execution:.2f}s (threshold: 30s). "
                                        f"This VTC may need optimization or separate processing."
                                    )

                            if profile_enabled:
                                self.logger.info(f"[PROGRESS] Batch {batch_num + 1} VTC {completed_count}/{len(batch_vtcs)} complete (success)")
                        else:
                            if profile_enabled:
                                self.logger.info(f"[PROGRESS] Batch {batch_num + 1} VTC {completed_count}/{len(batch_vtcs)} complete (no result)")
                            self.logger.warning(f"Failed to process VTC entry {i}", extra={})
                    except Exception as e:
                        if profile_enabled:
                            self.logger.info(f"[PROGRESS] Batch {batch_num + 1} VTC {completed_count}/{len(batch_vtcs)} complete (error)")
                        self.logger.error(
                            f"[LOOP ERROR] Exception in batch {batch_num + 1}, VTC {i}: {str(e)}", exc_info=True
                        )

            batch_elapsed = time.time() - batch_start_time
            avg_per_vtc = batch_elapsed / len(batch_vtcs) if batch_vtcs else 0

            # Log batch summary
            self.logger.info(
                f"[BATCH SUMMARY] Batch {batch_num + 1}/{total_batches}: "
                f"VTCs: {len(batch_vtcs)}, "
                f"Successful: {len(batch_results)}, "
                f"Failed: {len(batch_vtcs) - len(batch_results)}, "
                f"Time: {batch_elapsed:.2f}s, "
                f"Avg per VTC: {avg_per_vtc:.2f}s"
            )

            # Log batch thread timing statistics
            if batch_thread_timing_stats:
                avg_queue_wait = sum(t["queue_wait"] for t in batch_thread_timing_stats) / len(batch_thread_timing_stats)
                max_queue_wait = max(t["queue_wait"] for t in batch_thread_timing_stats)
                avg_child_exec = sum(t["child_execution"] for t in batch_thread_timing_stats) / len(batch_thread_timing_stats)
                max_child_exec = max(t["child_execution"] for t in batch_thread_timing_stats)

                self.logger.info(
                    f"[BATCH TIMING] Batch {batch_num + 1}: "
                    f"workers={max_workers}, "
                    f"avg_queue_wait={avg_queue_wait:.3f}s, "
                    f"max_queue_wait={max_queue_wait:.3f}s, "
                    f"avg_child_exec={avg_child_exec:.2f}s, "
                    f"max_child_exec={max_child_exec:.2f}s"
                )

                # Accumulate for overall stats
                all_thread_timing_stats.extend(batch_thread_timing_stats)

            # Add batch results to overall results
            all_results.extend(batch_results)

            # Optional: Store intermediate results to prevent memory buildup
            # This allows GC to clean up batch-specific objects
            batch_results.clear()
            batch_thread_timing_stats.clear()

            # Log connection pool stats after batch processing
            self.logger.info(f"[POOL_MONITOR] Batch {batch_num + 1} complete: {self.connection_manager.get_connection_pool_stats()}")

        # Calculate overall statistics
        total_elapsed = time.time() - batch_start_time
        avg_per_vtc = total_elapsed / len(vtc_entries) if vtc_entries else 0

        # Log final summary
        summary = {
            "event": "vtc_batch_processing_complete",
            "total_vtcs": len(vtc_entries),
            "successful": len(all_results),
            "failed": len(vtc_entries) - len(all_results),
            "batch_size": BATCH_SIZE,
            "total_batches": total_batches,
        }

        # Always log timing summary for production monitoring
        summary["total_elapsed_seconds"] = round(total_elapsed, 2)
        summary["avg_seconds_per_vtc"] = round(avg_per_vtc, 2)
        summary["batches_processed"] = total_batches
        self.logger.info(
            f"[FINAL SUMMARY] Completed {total_batches} batches: "
            f"Total VTCs: {len(vtc_entries)}, "
            f"Successful: {len(all_results)}, "
            f"Failed: {len(vtc_entries) - len(all_results)}, "
            f"Total time: {total_elapsed:.2f}s, "
            f"Avg per VTC: {avg_per_vtc:.2f}s"
        )

        # Log overall thread timing statistics
        if all_thread_timing_stats:
            avg_queue_wait = sum(t["queue_wait"] for t in all_thread_timing_stats) / len(all_thread_timing_stats)
            max_queue_wait = max(t["queue_wait"] for t in all_thread_timing_stats)
            avg_child_exec = sum(t["child_execution"] for t in all_thread_timing_stats) / len(all_thread_timing_stats)
            min_child_exec = min(t["child_execution"] for t in all_thread_timing_stats)
            max_child_exec = max(t["child_execution"] for t in all_thread_timing_stats)
            avg_response_overhead = sum(t["response_overhead"] for t in all_thread_timing_stats) / len(all_thread_timing_stats)

            self.logger.info(
                f"[FINAL THREAD TIMING SUMMARY] "
                f"Processed {total_batches} batches, "
                f"avg_queue_wait={avg_queue_wait:.3f}s, "
                f"max_queue_wait={max_queue_wait:.3f}s, "
                f"avg_child_exec={avg_child_exec:.2f}s, "
                f"min_child_exec={min_child_exec:.2f}s, "
                f"max_child_exec={max_child_exec:.2f}s, "
                f"avg_response_overhead={avg_response_overhead:.4f}s"
            )

            # Add thread timing to summary for structured logging
            summary["thread_timing"] = {
                "batch_size": BATCH_SIZE,
                "total_batches": total_batches,
                "avg_queue_wait_seconds": round(avg_queue_wait, 4),
                "max_queue_wait_seconds": round(max_queue_wait, 4),
                "avg_child_exec_seconds": round(avg_child_exec, 2),
                "min_child_exec_seconds": round(min_child_exec, 2),
                "max_child_exec_seconds": round(max_child_exec, 2),
                "avg_response_overhead_seconds": round(avg_response_overhead, 4),
            }

        self.logger.info(json.dumps(summary))

        # Log connection pool stats after all processing
        self.logger.info(f"[POOL_MONITOR] Final pool stats: {self.connection_manager.get_connection_pool_stats()}")

        return all_results
