#!/usr/bin/env python3
"""
Web Config-specific Workflow Coordinator

This module provides dedicated orchestration for the web_config feature,
completely isolated from the main workflow_coordinator to avoid complexity
and web_config-specific issues.

Key responsibilities:
- xconf_group filtering and validation
- Separate base/compare data fetching
- Hierarchical structure support
- Clean integration with WebConfigMetricsCalculator
- Penetration sub-type (EWAN/MAPT/POD/FDX) propagation (Phase P3)
"""

from typing import Dict, Any, Optional, List, Tuple, Union, Callable
import pandas as pd
from datetime import datetime, timedelta
import json
import importlib
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

from shared.ATA.business_logic.web_config.hierarchical_reconstructor import (
    WebConfigHierarchicalReconstructor,
)
from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger as powertools_logger, log_operation
from shared.ATA.orchestration.penetration_orchestrator import (
    PenetrationContext,
    PenetrationOrchestrator,
)
from shared.ATA.orchestration.penetration_utils import is_subtype_strict
from shared.ATA.orchestration.penetration_utils import (
    normalize_penetration,
    is_combined_penetration,
    split_penetration,
    normalize_penetration_components,
    apply_gate_wise_override,
    resolve_xconf_group_from_vtc,
    build_penetration_filter_sets,  # Phase P3 subtype-aware filters
    get_component_filter_sequence,
    get_penetration_match_values,
    filter_by_penetration,
    normalize_xconf_value,
    tag_dataframe_with_version_info,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory


class WebConfigWorkflowCoordinator:
    """
    Dedicated workflow coordinator for web_config feature.
    Handles all web_config-specific logic without generic workflow complexity.
    """

    def __init__(self, connection_manager, service_registry):
        """
        Initialize web_config workflow coordinator.

        Args:
            connection_manager: Database connection manager
            service_registry: Service registry for dependency injection
        """
        self.connection_manager = connection_manager
        self.service_registry = service_registry

        # Get logger from service registry or create a standard Python logger
        self.logger = service_registry.get_service("logger")
        if not self.logger:
            # Create a proper Python logger as fallback
            self.logger = powertools_logger
            self.logger.setLevel(logging.INFO)

        self.data_fetcher = service_registry.get_service("data_fetcher")

        # Initialize web_config-specific components
        self.reconstructor = WebConfigHierarchicalReconstructor()
        self.schema_transformer = SchemaTransformer()

        # Load web_config pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize business logic modules
        self._initialize_business_logic()

        # Initialize ThreadPoolExecutor for parallel VTC processing (8 workers optimal for Lambda)
        self.executor = ThreadPoolExecutor(max_workers=8)

        # Slice cache for shared version/penetration windows across VTCs
        self._slice_cache: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
        self._slice_cache_lock = threading.Lock()

        self.penetration_orchestrator: Optional[PenetrationOrchestrator] = None
        self.feature_name = "web_config"

        self.logger.info("🌐 WebConfigWorkflowCoordinator initialized with parallel processing (8 workers)", extra={})

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load web_config pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/web_config.json"
        try:
            with open(config_path, "r") as f:
                config = json.load(f)
                self.logger.info(
                    f"Loaded web_config pipeline configuration from {config_path}"
                , extra={})
                return config
        except Exception as e:
            self.logger.error(f"Failed to load web_config pipeline config: {e}", extra={})
            return {}

    def _initialize_business_logic(self):
        """Initialize business logic modules for web_config."""
        try:
            # Import metrics calculator
            from shared.ATA.business_logic.web_config.metrics_calculator import (
                WebConfigMetricsCalculator,
            )

            self.metrics_calculator = WebConfigMetricsCalculator(
                self.data_fetcher, self.connection_manager, self.logger
            )

            # Import decision engine
            from shared.ATA.business_logic.web_config.decision_engine import (
                WebConfigDecisionEngine,
            )

            self.decision_engine = WebConfigDecisionEngine(self.logger)

            self.logger.info("Business logic modules initialized for web_config", extra={})
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic modules: {e}", extra={})
            raise

    def _normalize_penetration_for_query(
        self, penetration: str
    ) -> Union[str, List[str]]:
        """
        Normalize penetration for database queries.

        Args:
            penetration: Raw penetration string from VTC

        Returns:
            Normalized penetration string or list of strings for combined penetrations
        """
        if not penetration:
            return None

        if is_combined_penetration(penetration):
            # Split and normalize each component
            components = split_penetration(penetration)
            normalized = normalize_penetration_components(components)
            self.logger.debug(
                f"Normalized combined penetration: {penetration} → {normalized}"
            , extra={})
            return normalized
        else:
            # Single penetration normalization
            normalized = normalize_penetration(penetration)
            self.logger.debug(f"Normalized penetration: {penetration} → {normalized}", extra={})
            return normalized

    def _ensure_penetration_orchestrator(self) -> PenetrationOrchestrator:
        if self.penetration_orchestrator is None:
            self.penetration_orchestrator = PenetrationOrchestrator(self.logger)
        return self.penetration_orchestrator

    def _resolve_penetration_context(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        strategy_metadata: Optional[Dict[str, Any]],
    ) -> PenetrationContext:
        orchestrator = self._ensure_penetration_orchestrator()
        return orchestrator.prepare_penetration_context(vtc_entry or {}, strategy_metadata)

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        strategy_metadata: Optional[Dict[str, Any]],
        pen_context: Optional[PenetrationContext] = None,
    ) -> Tuple[PenetrationContext, Dict[str, Any]]:
        """Resolve penetration context and emit structured metadata."""

        context = pen_context or self._resolve_penetration_context(vtc_entry, strategy_metadata)
        metadata = context.to_pipeline_metadata()

        base_filters = metadata.get("base", [])
        compare_filters = metadata.get("compare", base_filters)
        sub_type_name = metadata.get("sub_type_name")
        sub_type_active = metadata.get("sub_type_active", False)
        sub_type_token_count = metadata.get("sub_type_token_count", 0)
        sub_type_tokens_truncated = metadata.get("sub_type_tokens_truncated", False)
        sub_type_tokens = metadata.get("sub_type_tokens", [])
        tag_name = metadata.get("tag_name")
        tag_active = metadata.get("tag_active", False)

        raw_context = context.raw_context or {}

        # Structured logging (Phase P3 propagation)
        log_operation(
            "penetration_context_resolved",
            details={
                "feature": getattr(self, "feature_name", "web_config"),
                "run_id": vtc_entry.get("run_id") if isinstance(vtc_entry, dict) else None,
                "sub_type": sub_type_name,
                "sub_type_active": sub_type_active,
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": raw_context.get("effective_base_penetration"),
                "effective_compare": raw_context.get("effective_compare_penetration"),
                "tag_name": tag_name,
                "tag_active": tag_active,
                "gate_wise_override": bool(vtc_entry.get("_gate_wise_override_applied"))
                if isinstance(vtc_entry, dict)
                else False,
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
                    "feature": getattr(self, "feature_name", "web_config"),
                    "sub_type": sub_type_name,
                    "base_filters": base_filters,
                    "compare_filters": compare_filters,
                    "gate_wise": bool(
                        vtc_entry
                        and str(vtc_entry.get("comparison_type", ""))
                        .strip()
                        .lower()
                        == "gate wise comparison"
                    ),
                    "subtype_strict_mode": is_subtype_strict(),
                    "sub_type_active": sub_type_active,
                    "sub_type_token_count": sub_type_token_count,
                    "sub_type_tokens_truncated": sub_type_tokens_truncated,
                    "sub_type_tokens": sub_type_tokens,
                    "tag_name": tag_name,
                    "tag_active": tag_active,
                    "vtc_run_id": vtc_entry.get("run_id") if isinstance(vtc_entry, dict) else None,
                },
                status="info",
            )
        except Exception as exc:
            self.logger.debug(
                f"[web_config.penetration_filters_built] logging failed: {exc}"
            , extra={})

        payload = {
            "effective_base": raw_context.get("effective_base_penetration"),
            "effective_compare": raw_context.get("effective_compare_penetration"),
            "base": base_filters,
            "compare": compare_filters,
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "base_component_filters": metadata.get("base_component_filters", []),
            "compare_component_filters": metadata.get("compare_component_filters", []),
            "sub_type_name": sub_type_name,
            "sub_type_active": sub_type_active,
            "sub_type_token_count": sub_type_token_count,
            "sub_type_tokens_truncated": sub_type_tokens_truncated,
            "sub_type_tokens": sub_type_tokens,
            "tag_name": tag_name,
            "tag_active": tag_active,
            "context": raw_context,
            "pipeline_metadata": metadata,
        }

        return context, payload

    @staticmethod
    def _coerce_dataframe(data: Union[pd.DataFrame, List[Dict[str, Any]], None]) -> pd.DataFrame:
        if isinstance(data, pd.DataFrame):
            return data.copy()
        if isinstance(data, list):
            return pd.DataFrame(data) if data else pd.DataFrame()
        return pd.DataFrame()

    @staticmethod
    def _safe_data_length(data: Union[pd.DataFrame, List[Dict[str, Any]], None]) -> int:
        """
        Safely get the length of data regardless of type (DataFrame, list, or None).

        Args:
            data: Data to get length of (can be DataFrame, list, or None)

        Returns:
            Length of data or 0 if None/empty
        """
        if data is None:
            return 0
        if isinstance(data, pd.DataFrame):
            return len(data)
        if isinstance(data, list):
            return len(data)
        return 0

    @staticmethod
    def _normalize_cache_penetrations(penetration: Union[str, List[str], None]) -> Tuple[str, ...]:
        if penetration is None:
            return tuple()
        if isinstance(penetration, (list, tuple, set)):
            values = [str(item).strip() for item in penetration if str(item).strip()]
        else:
            token = str(penetration).strip()
            values = [token] if token else []
        return tuple(sorted(values))

    def _make_slice_key(
        self,
        source: str,
        version: Optional[str],
        partner: Optional[str],
        penetration: Union[str, List[str], None],
        window: Optional[int] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        bulk_id: Optional[int] = None,
    ) -> Tuple[Any, ...]:
        partner_token = (partner or "").strip().lower()
        penetration_token = self._normalize_cache_penetrations(penetration)

        def _date_token(value: Optional[datetime]) -> str:
            if value is None:
                return ""
            if isinstance(value, datetime):
                return value.strftime("%Y-%m-%d")
            return str(value)

        return (
            source,
            (version or "").strip(),
            partner_token,
            penetration_token,
            int(window or 0),
            _date_token(start_date),
            _date_token(end_date),
            bulk_id or 0,
        )

    def _acquire_slice(self, key: Tuple[Any, ...], builder: Callable[[], Union[pd.DataFrame, List[Dict[str, Any]]]]):
        with self._slice_cache_lock:
            entry = self._slice_cache.get(key)
            if entry:
                entry["refcount"] += 1
                return entry["data"]

        data = builder()

        with self._slice_cache_lock:
            entry = self._slice_cache.get(key)
            if entry:
                entry["refcount"] += 1
                return entry["data"]

            self._slice_cache[key] = {"data": data, "refcount": 1}

        return data

    def _release_slice(self, key: Tuple[Any, ...]):
        if not key:
            return
        with self._slice_cache_lock:
            entry = self._slice_cache.get(key)
            if not entry:
                return
            entry["refcount"] -= 1
            if entry["refcount"] <= 0:
                self._slice_cache.pop(key, None)

    @staticmethod
    def _ensure_penetration_columns(df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df

        working = df.copy()

        if "xconf_group_normalized" not in working.columns:
            source_column = None
            for candidate in (
                "xconf_group",
                "attributes.xconf_group",
                "parameters.xconf_group",
            ):
                if candidate in working.columns:
                    source_column = candidate
                    break

            if source_column:
                try:
                    working["xconf_group_normalized"] = (
                        working[source_column]
                        .astype(str)
                        .map(normalize_xconf_value)
                    )
                except Exception:
                    working["xconf_group_normalized"] = working[source_column]

                if "xconf_group_original" not in working.columns:
                    working["xconf_group_original"] = working[source_column]

        return working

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

    def _fetch_web_config_data(
        self,
        version_date: str,
        partner: str,
        version: str,
        penetration: Union[str, List[str]],
        time_window: int = 60,
        cache_tracker: Optional[List[Tuple[Any, ...]]] = None,
    ) -> Any:
        """
        Fetch web_config data using data_fetcher for consistency with subprocess.

        Args:
            version_date: Version-specific date (base_version_date or compare_version_date)
            partner: Partner name
            version: Firmware version
            penetration: Normalized penetration(s) for filtering
            time_window: Number of days to fetch (default 60 for web_config)
            cache_tracker: Optional list to track acquired cache keys for release

        Returns:
            Web_config data (DataFrame or list format)
        """
        try:
            # Calculate date range based on configuration
            if isinstance(version_date, str):
                version_date_obj = datetime.strptime(version_date, "%Y-%m-%d")
            else:
                version_date_obj = version_date

            # Use provided time window
            start_date = version_date_obj - timedelta(days=time_window)

            partner_normalized = str(partner).strip().lower() if partner else None

            cache_key = self._make_slice_key(
                source="direct",
                version=version,
                partner=partner_normalized,
                penetration=penetration,
                window=time_window,
                start_date=start_date,
                end_date=version_date_obj,
            )

            def builder() -> pd.DataFrame:
                self.logger.debug(
                    f"Fetching web_config data for version {version} with penetration {penetration}"
                , extra={})

                data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[version],
                    start_date=start_date,
                    end_date=version_date_obj,
                    feature="web_config",
                    partner=partner,
                    platform=None,
                    penetration=penetration,
                )

                frame_local = self._coerce_dataframe(data)
                if frame_local.empty:
                    self.logger.warning(
                        f"Fetched web_config data for {version}: None returned"
                    , extra={})
                    return pd.DataFrame()

                frame_local = self._ensure_penetration_columns(frame_local)

                if isinstance(penetration, list):
                    penetration_values_local = penetration
                elif penetration:
                    penetration_values_local = [penetration]
                else:
                    penetration_values_local = []

                filtered_local = filter_by_penetration(
                    frame_local,
                    penetration_values_local,
                    partner_normalized,
                    column="xconf_group_normalized"
                    if "xconf_group_normalized" in frame_local.columns
                    else "xconf_group",
                )

                self.logger.info(
                    "Fetched web_config data",
                    extra={
                        "version": version,
                        "rows_before": int(len(frame_local)),
                        "rows_after": int(len(filtered_local)),
                        "penetration_filters": penetration_values_local,
                    },
                )

                return filtered_local

            slice_df = self._acquire_slice(cache_key, builder)

            if cache_tracker is not None:
                cache_tracker.append(cache_key)

            if isinstance(slice_df, pd.DataFrame):
                return slice_df.to_dict("records") if not slice_df.empty else []
            return slice_df or []

        except Exception as e:
            self.logger.error(f"Error fetching web_config data: {e}", extra={})
            return []

    def _process_single_vtc_entry(
        self, vtc_entry: Dict[str, Any], parameters: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Process a single VTC entry through the web_config pipeline.

        Args:
            vtc_entry: VTC entry to process
            parameters: Processing parameters including bulk data

        Returns:
            Processed result or None if processing fails
        """
        acquired_slice_keys: List[Tuple[Any, ...]] = []
        try:
            parameters = parameters or {}
            self.logger.info(
                f"🌐 [WEB_CONFIG] Processing VTC: {vtc_entry.get('_id', 'unknown')}"
            )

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
            run_id = vtc_entry.get("run_id", str(vtc_entry.get("_id", "unknown")))
            base_penetration = vtc_entry.get("base_penetration", "")
            current_penetration = vtc_entry.get("current_penetration", "")

            # Initialize comparison strategy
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

            # Determine time windows
            time_windows = self._resolve_time_windows(
                release_type, parameters, strategy_windows
            )

            pipeline_parameters = self._build_pipeline_parameters(
                parameters,
                time_windows,
                vtc_entry,
                strategy_metadata,
                temporal_config,
                strategy_windows,
            )

            if not all([base_version, compare_version, compare_date]):
                self.logger.warning(f"Missing required fields in VTC entry", extra={})
                return None

            pen_context, penetration_payload = self._resolve_penetration_filters(
                vtc_entry, strategy_metadata
            )

            pipeline_metadata = (
                penetration_payload.get("pipeline_metadata")
                or pen_context.to_pipeline_metadata()
            )
            base_filters = pipeline_metadata.get("base", [])
            compare_filters = pipeline_metadata.get("compare", base_filters)
            sub_type_name = pipeline_metadata.get("sub_type_name")

            pipeline_parameters.setdefault("penetration_filters", {})
            pipeline_parameters["penetration_filters"].update(pipeline_metadata)
            pipeline_parameters["penetration_filters"]["context"] = penetration_payload.get(
                "context", {}
            )
            pipeline_parameters["penetration_filters"]["context"].update(
                {
                    "tag_name": pen_context.tag_name,
                    "tag_active": pen_context.tag_active,
                }
            )

            pipeline_parameters["penetration_sub_type_active"] = pen_context.sub_type_active
            pipeline_parameters["penetration_sub_type"] = sub_type_name
            pipeline_parameters["penetration_sub_type_token_count"] = (
                pen_context.sub_type_token_count
            )
            pipeline_parameters["penetration_sub_type_tokens_truncated"] = (
                pen_context.sub_type_tokens_truncated
            )
            pipeline_parameters["penetration_sub_type_tokens"] = list(
                pen_context.sub_type_tokens or []
            )
            pipeline_parameters["penetration_tag_type"] = pen_context.tag_name
            pipeline_parameters["penetration_tag_active"] = pen_context.tag_active
            pipeline_parameters["penetration_tag_type_v1"] = pen_context.tag_name
            pipeline_parameters["penetration_tag_active_v1"] = pen_context.tag_active

            self.logger.info(
                "VTC Penetration Filters - Base: %s, Compare: %s, SubType: %s",
                base_filters,
                compare_filters,
                sub_type_name,
            )

            # Merge enhanced pipeline parameters for downstream usage
            parameters = {
                **parameters,
                "pipeline_parameters": pipeline_parameters,
                "resolved_dates": resolved_dates,
            }

            affected_window = time_windows.get("affected", 1) or 1
            statistical_window = time_windows.get("statistical", 15) or 15

            base_fetch_window = max(statistical_window, affected_window)
            compare_fetch_window = affected_window if release_type == "pre" else 1

            # Combined penetration adjustments (match legacy behaviour)
            if release_type == "post":
                if base_penetration and is_combined_penetration(base_penetration):
                    self.logger.info(
                        f"[COMBINED_PENETRATION_FIX] Post-release base combined penetration detected: {base_penetration}"
                    , extra={})
                    base_fetch_window = min(base_fetch_window, affected_window) or 1

                if current_penetration and is_combined_penetration(current_penetration):
                    self.logger.info(
                        f"[COMBINED_PENETRATION_FIX] Post-release compare combined penetration detected: {current_penetration}"
                    , extra={})
                    compare_fetch_window = 1

            base_raw_data = self._get_version_slice(
                version=base_version,
                partner=partner,
                penetration=base_filters,
                version_date=resolved_dates.get("base_version_date"),
                window_days=base_fetch_window,
                cache_tracker=acquired_slice_keys,
                pen_context=pen_context,
                source="base",
                vtc_entry=vtc_entry,
                run_id=run_id,
            )

            compare_raw_data = self._get_version_slice(
                version=compare_version,
                partner=partner,
                penetration=compare_filters,
                version_date=resolved_dates.get("compare_version_date"),
                window_days=compare_fetch_window,
                cache_tracker=acquired_slice_keys,
                pen_context=pen_context,
                source="compare",
                vtc_entry=vtc_entry,
                run_id=run_id,
            )

            base_count = self._safe_data_length(base_raw_data)
            compare_count = self._safe_data_length(compare_raw_data)

            if base_count == 0 and compare_count == 0:
                self.logger.warning(
                    f"⚠️ EARLY EXIT: No data found for VTC {vtc_entry.get('_id', 'unknown')} "
                    f"after per-version fetch (base_version={base_version}, compare_version={compare_version})"
                )
                return self._create_no_data_result(vtc_entry, compare_date)

            self.logger.info(
                f"Data counts - Base: {self._safe_data_length(base_raw_data)}, "
                f"Compare: {self._safe_data_length(compare_raw_data)}"
            )

            # Execute the web_config pipeline using configuration-driven approach with resolved dates
            result = self._execute_web_config_pipeline(
                base_raw_data, compare_raw_data, vtc_entry, parameters
            )

            return result

        except Exception as e:
            self.logger.error(f"Error processing VTC entry: {e}", exc_info=True)
            return None
        finally:
            for key in acquired_slice_keys:
                self._release_slice(key)

    @staticmethod
    def _to_date_string(value: Optional[Union[str, datetime]]) -> Optional[str]:
        """Normalize date input to YYYY-MM-DD string."""
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, str):
            return value.split("T")[0]
        return None

    def _resolve_time_windows(
        self,
        release_type: str,
        parameters: Dict[str, Any],
        strategy_windows: Optional[Dict[str, int]] = None,
    ) -> Dict[str, int]:
        """Resolve time windows from strategy overrides or pipeline configuration."""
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
                "Missing decision mode configuration for web_config feature. "
                "Ensure web_config.json defines decision_modes with affected_device_count_window and statistical_analysis_window."
            )

        affected_window = mode_config.get("affected_device_count_window")
        statistical_window = mode_config.get("statistical_analysis_window")

        if affected_window is None or statistical_window is None:
            raise ValueError(
                "Incomplete decision mode configuration for web_config feature. "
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
    ) -> Dict[str, Any]:
        """Assemble enriched pipeline parameters for downstream steps."""
        config_parameters = self.pipeline_config.get("parameters", {})
        decision_modes = self.pipeline_config.get("decision_modes", {})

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
        }

        if time_windows.get("affected") is not None:
            pipeline_parameters["time_window"] = time_windows["affected"]

        if "_cached_time_window_resolutions" in parameters:
            pipeline_parameters["_cached_time_window_resolutions"] = parameters[
                "_cached_time_window_resolutions"
            ]

        return pipeline_parameters

    def _build_bulk_slice_frame(
        self,
        bulk_data: Union[List, pd.DataFrame],
        version: str,
        partner: str,
        penetration: Union[str, List[str]],
    ) -> Union[pd.DataFrame, List[Dict[str, Any]]]:
        frame = self._coerce_dataframe(bulk_data)
        if frame.empty:
            return [] if isinstance(bulk_data, list) else frame

        frame = self._ensure_penetration_columns(frame)

        if "attributes.imageName" in frame.columns:
            frame = frame[frame["attributes.imageName"] == version]
        elif "version" in frame.columns:
            frame = frame[frame["version"] == version]

        partner_normalized = str(partner).strip().lower() if partner else None
        if partner_normalized and "attributes.partner" in frame.columns:
            frame = frame[frame["attributes.partner"] == partner_normalized]

        penetration_values: List[str]
        if isinstance(penetration, list):
            penetration_values = penetration
        elif penetration:
            penetration_values = [penetration]
        else:
            penetration_values = []

        if not frame.empty:
            frame = filter_by_penetration(
                frame,
                penetration_values,
                partner_normalized=None,
                column="xconf_group_normalized"
                if "xconf_group_normalized" in frame.columns
                else "xconf_group",
            )

        if isinstance(bulk_data, list):
            return frame.to_dict("records") if not frame.empty else []

        return frame

    def _filter_bulk_data_for_version(
        self,
        bulk_data: Union[List, pd.DataFrame],
        version: str,
        partner: str,
        penetration: Union[str, List[str]],
        cache_tracker: Optional[List[Tuple[Any, ...]]] = None,
    ) -> Union[List, pd.DataFrame]:
        """
        Filter bulk data for specific version and penetration.

        Args:
            bulk_data: Bulk daily metrics data
            version: Firmware version to filter
            partner: Partner to filter
            penetration: Penetration(s) to filter

        Returns:
            Filtered data
        """
        source_id = id(bulk_data)
        partner_normalized = str(partner).strip().lower() if partner else None
        key = self._make_slice_key(
            source="bulk",
            version=version,
            partner=partner_normalized,
            penetration=penetration,
            bulk_id=source_id,
        )

        def builder():
            return self._build_bulk_slice_frame(bulk_data, version, partner, penetration)

        slice_data = self._acquire_slice(key, builder)

        if cache_tracker is not None:
            cache_tracker.append(key)

        return slice_data

    def _get_version_slice(
        self,
        version: str,
        partner: str,
        penetration: Union[str, List[str]],
        version_date: Optional[Union[str, datetime]],
        window_days: int,
        cache_tracker: Optional[List[Tuple[Any, ...]]] = None,
        *,
        pen_context: Optional[PenetrationContext] = None,
        source: str = "base",
        vtc_entry: Optional[Dict[str, Any]] = None,
        run_id: Optional[str] = None,
    ) -> pd.DataFrame:
        if not version or window_days <= 0 or version_date is None:
            return pd.DataFrame()

        if isinstance(version_date, str):
            version_date_obj = datetime.strptime(version_date, "%Y-%m-%d")
        else:
            version_date_obj = version_date

        end_date = version_date_obj
        start_date = end_date - timedelta(days=max(window_days - 1, 0))

        partner_normalized = str(partner).strip().lower() if partner else None
        source_normalized = str(source or "base").strip().lower()

        filters_to_use: List[str]
        components_raw: List[str] = []
        sub_type = None
        tag_type = None
        is_combined = False
        total_devices = 0

        if pen_context:
            if source_normalized == "compare":
                filters_to_use = pen_context.compare_fetch_filters or []
                is_combined = pen_context.is_compare_combined
                components_raw = list(pen_context.compare_components or [])
                total_devices = (
                    vtc_entry.get("compare_total_device_count", 0)
                    if isinstance(vtc_entry, dict)
                    else 0
                )
            else:
                filters_to_use = pen_context.base_fetch_filters or []
                is_combined = pen_context.is_base_combined
                components_raw = list(pen_context.base_components or [])
                total_devices = (
                    vtc_entry.get("base_total_device_count", 0)
                    if isinstance(vtc_entry, dict)
                    else 0
                )
            sub_type = pen_context.sub_type_name
            tag_type = pen_context.tag_name if pen_context.tag_active else None
        else:
            filters_to_use = []

        if not filters_to_use:
            if isinstance(penetration, list):
                filters_to_use = list(penetration)
            elif penetration:
                filters_to_use = [penetration]
            else:
                filters_to_use = []

        key = self._make_slice_key(
            source=f"version_slice_{source_normalized}",
            version=version,
            partner=partner_normalized,
            penetration=filters_to_use,
            window=window_days,
            start_date=start_date,
            end_date=end_date,
        )

        orchestrator = self._ensure_penetration_orchestrator() if pen_context else None

        def _component_fetch(component_filters: List[str], component_label: str) -> pd.DataFrame:
            component_key = self._make_slice_key(
                source=f"component_{source_normalized}",
                version=version,
                partner=partner_normalized,
                penetration=component_filters,
                window=window_days,
                start_date=start_date,
                end_date=end_date,
            )

            def component_builder() -> pd.DataFrame:
                frame = self._build_version_slice_frame(
                    version=version,
                    partner=partner,
                    penetration_filters=component_filters,
                    start_date=start_date,
                    end_date=end_date,
                    data_source=source_normalized,
                    vtc_entry=vtc_entry,
                    run_id=run_id,
                )
                if not frame.empty and component_label:
                    frame["_penetration_component"] = component_label
                return frame

            slice_frame = self._acquire_slice(component_key, component_builder)

            if cache_tracker is not None:
                cache_tracker.append(component_key)

            if isinstance(slice_frame, pd.DataFrame):
                return slice_frame.copy()
            return pd.DataFrame(slice_frame)

        def builder() -> pd.DataFrame:
            if pen_context and orchestrator and is_combined:
                vtc_identifier = (
                    str(vtc_entry.get("_id"))
                    if isinstance(vtc_entry, dict) and vtc_entry.get("_id") is not None
                    else "unknown"
                )

                component_results = orchestrator.iterate_penetration_components(
                    components=components_raw,
                    sub_type=sub_type,
                    fetch_callback=_component_fetch,
                    run_id=run_id,
                    vtc_id=vtc_identifier,
                    context=source_normalized,
                    tag_type=tag_type,
                )

                if not component_results:
                    return pd.DataFrame()

                vtc_total_devices = (
                    total_devices if isinstance(total_devices, (int, float)) and total_devices > 0 else 1
                )

                if vtc_total_devices == 1 and (total_devices is None or total_devices == 0):
                    self.logger.debug(
                        "[WEB_CONFIG] Defaulting vtc_total_devices to 1 for combined aggregation",
                        extra={
                            "source": source_normalized,
                            "version": version,
                            "components": components_raw,
                        },
                    )

                aggregated = aggregate_penetration_metrics(
                    component_dataframes=component_results,
                    vtc_total_devices=vtc_total_devices,
                    marker_col="metric_path",
                    feature_name="web_config",
                )

                if aggregated.empty:
                    return aggregated

                aggregated = tag_dataframe_with_version_info(
                    dataframe=aggregated,
                    vtc_entry=vtc_entry,
                    data_source=source_normalized,
                    version_hint=source_normalized,
                    run_id=run_id,
                )

                aggregated["_aggregation_source"] = "combined"
                aggregated["_requested_penetrations"] = [filters_to_use] * len(aggregated)
                return aggregated

            return self._build_version_slice_frame(
                version=version,
                partner=partner,
                penetration_filters=filters_to_use,
                start_date=start_date,
                end_date=end_date,
                data_source=source_normalized,
                vtc_entry=vtc_entry,
                run_id=run_id,
            )

        slice_df = self._acquire_slice(key, builder)

        if cache_tracker is not None:
            cache_tracker.append(key)

        if isinstance(slice_df, pd.DataFrame):
            return slice_df.copy()

        return pd.DataFrame(slice_df)

    def _build_version_slice_frame(
        self,
        *,
        version: str,
        partner: str,
        penetration_filters: Optional[Union[str, List[str]]],
        start_date: datetime,
        end_date: datetime,
        data_source: str,
        vtc_entry: Optional[Dict[str, Any]],
        run_id: Optional[str],
    ) -> pd.DataFrame:
        data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
            versions=[version],
            start_date=start_date,
            end_date=end_date,
            feature="web_config",
            partner=partner,
            platform=None,
            penetration=penetration_filters if penetration_filters else None,
        )

        frame = self._coerce_dataframe(data)
        if frame.empty:
            return pd.DataFrame()

        frame = self._ensure_penetration_columns(frame)

        docs = frame.to_dict("records")
        flattened = self.schema_transformer.flatten_hierarchical_data(docs)

        if flattened.empty:
            return flattened

        working = flattened.copy()

        if "metrics_date" in working.columns:
            working["metrics_date"] = pd.to_datetime(working["metrics_date"], errors="coerce")

        if "version" in working.columns:
            working = working[working["version"] == version]
        elif "all_fields" in working.columns:
            working = working[working["all_fields"] == version]

        tagged = tag_dataframe_with_version_info(
            dataframe=working,
            vtc_entry=vtc_entry,
            data_source=data_source,
            version_hint=data_source,
            run_id=run_id,
        )

        if penetration_filters:
            if isinstance(penetration_filters, (list, tuple, set)):
                requested = [str(token) for token in penetration_filters]
            else:
                requested = [str(penetration_filters)]
            tagged["_requested_penetrations"] = [requested] * len(tagged)

        return tagged

    def _has_hierarchical_structure(self, data: Any) -> bool:
        """Check if data has hierarchical structure."""
        if isinstance(data, list) and data:
            # Check first item for hierarchical indicators
            first_item = data[0] if data else {}
            return (
                "metric_path" in first_item
                or "hierarchy_level" in first_item
                or "telemetry" in str(first_item.get("marker", "")).lower()
            )
        return False

    def _execute_web_config_pipeline(
        self,
        base_raw_data: Any,
        compare_raw_data: Any,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Execute the web_config analysis pipeline using config steps.

        Args:
            base_raw_data: Base version data
            compare_raw_data: Compare version data
            vtc_entry: VTC entry being processed
            parameters: Pipeline parameters

        Returns:
            Analysis results or None if pipeline fails
        """
        try:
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
            self.logger.info(
                f"[WEB_CONFIG_FIX] Keeping data separated - base: {self._safe_data_length(base_raw_data)}, compare: {self._safe_data_length(compare_raw_data)}"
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
                "feature": "web_config",
            }

            # Execute each pipeline step
            for step in pipeline_steps:
                step_name = step.get("step_name")
                self.logger.info(
                    f"🌐 [WEB_CONFIG] Executing pipeline step: {step_name}"
                , extra={})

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

                    # Handle special cases for web_config metrics calculator result
                    if step_name == "calculate_metrics":
                        if isinstance(result, dict):
                            if result.get("status") == "error":
                                self.logger.error(
                                    f"Metrics calculation failed: {result.get('message')}"
                                )
                                return None
                            if result.get("status") == "no_data":
                                self.logger.warning(
                                    f"No data found for web_config analysis"
                                , extra={})
                                return self._create_no_data_result(
                                    vtc_entry, compare_date
                                )
                            # Store the metrics data for next step
                            context["metrics_result"] = result.get("data", [])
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

                except Exception as e:
                    self.logger.error(f"Pipeline step {step_name} failed: {e}", extra={})
                    return None

            # Get final results
            final_results = context.get("final_analysis_results", {})

            # Apply hierarchical reconstruction if needed
            if final_results and "parameters" in final_results:
                params = final_results.get("parameters", {})

                # Check if reconstruction is needed
                needs_reconstruction = self._needs_hierarchical_reconstruction(params)

                if needs_reconstruction:
                    self.logger.info(
                        "🌐 [WEB_CONFIG] Applying hierarchical reconstruction"
                    , extra={})
                    final_results = self._apply_hierarchical_reconstruction(
                        final_results, vtc_entry
                    )

            # Format result using ATAResultSchema
            return self._format_result(final_results, vtc_entry, context)

        except Exception as e:
            self.logger.error(
                f"Web config pipeline execution failed: {e}", exc_info=True
            )
            return None

    def _needs_hierarchical_reconstruction(self, params: Any) -> bool:
        """Check if parameters need hierarchical reconstruction."""
        if isinstance(params, dict) and "web_config" in params:
            web_config_params = params.get("web_config", {})
            if (
                isinstance(web_config_params, dict)
                and "marker_decisions" in web_config_params
            ):
                marker_decisions = web_config_params.get("marker_decisions", [])
                if isinstance(marker_decisions, list) and marker_decisions:
                    # Check for hierarchical indicators
                    first_item = marker_decisions[0]
                    return (
                        "metric_path" in first_item
                        or "hierarchy_level" in first_item
                        or "telemetry" in str(first_item.get("marker", "")).lower()
                    )
        elif isinstance(params, list) and params:
            # Direct list of parameters
            first_item = params[0]
            return (
                "metric_path" in first_item
                or "hierarchy_level" in first_item
                or "telemetry" in str(first_item.get("marker", "")).lower()
            )
        return False

    def _apply_hierarchical_reconstruction(
        self, analysis_results: Dict[str, Any], vtc_entry: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Apply hierarchical reconstruction to analysis results."""
        try:
            params = analysis_results.get("parameters", {}).get("web_config", {})
            data: Any = []
            if isinstance(params, dict) and "marker_decisions" in params:
                data = params["marker_decisions"]
            elif isinstance(params, list):
                data = params
            elif params is not None:
                data = params

            if isinstance(data, list):
                flat_rows = data
            elif isinstance(data, pd.DataFrame):
                flat_rows = data.to_dict("records")
            else:
                flat_rows = pd.DataFrame(data or []).to_dict("records")

            raw_base_penetration = vtc_entry.get("base_penetration", "")
            current_penetration = vtc_entry.get("current_penetration", "")
            xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

            self.logger.debug(
                "[XCONF_GROUP_FIX] base_penetration=%s current_penetration=%s resolved_xconf_group=%s",
                raw_base_penetration,
                current_penetration,
                xconf_group,
            )

            hierarchical_params = self.reconstructor.reconstruct_from_flat_parameters(
                flat_rows
            )

            if hierarchical_params:
                analysis_results["parameters"] = hierarchical_params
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
                "feature": "web_config",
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
                "[WEB_CONFIG] Skipping no-data result due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get("_id", "unknown")),
                    "run_id": vtc_entry.get("run_id"),
                },
            )
            return None

        result["status"] = "no_data"
        result["message"] = "No web_config data found for analysis"

        return result

    def _format_result(
        self,
        analysis_results: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Format web_config results using ATAResultSchema."""
        try:
            # Extract parameters
            parameters = analysis_results.get("parameters", {})

            # Build parameters object
            if isinstance(parameters, dict) and parameters:
                # Use parameters directly if already structured
                parameters_obj = parameters
            else:
                # Use ATAResultSchema for proper formatting
                params_data = analysis_results.get("data", [])
                parameters_obj = self._build_structured_parameters(
                    params_data, vtc_entry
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
            base_penetration = vtc_entry.get("base_penetration", "")
            current_penetration = vtc_entry.get("current_penetration", "")

            # Extract xconf_group from VTC entry - ALWAYS use base_penetration
            # This ensures xconf_group reflects the BASE version's data source
            xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

            self.logger.debug(
                f"[XCONF_GROUP_FIX] Using base_penetration: {base_penetration} → {xconf_group}"
            , extra={})

            # Create result document
            result = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc={
                    "feature": "web_config",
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
                    "[WEB_CONFIG] Skipping result document because schema filtering removed all parameters",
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
            self.logger.error(f"Error formatting web_config result: {e}", exc_info=True)
            return None

    def _build_structured_parameters(
        self, flat_parameters: List[Dict[str, Any]], vtc_entry: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Build hierarchical parameters, using reconstructor when metric paths exist."""
        if not flat_parameters:
            return {}

        has_metric_paths = any(
            isinstance(param, dict) and param.get("metric_path")
            for param in flat_parameters
        )

        if has_metric_paths:
            try:
                reconstructed = self.reconstructor.reconstruct_from_flat_parameters(
                    flat_parameters
                )
                if reconstructed:
                    return reconstructed
            except Exception as exc:
                self.logger.error(
                    "[WEB_CONFIG] Hierarchical reconstruction failed, falling back to ATAResultSchema",
                    exc_info=True,
                )

        return ATAResultSchema.build_parameters(
            flat_parameters, vtc_entry, feature_name="web_config"
        )

    def _bulk_fetch_all_data(
        self, vtc_entries: List[Dict[str, Any]], parameters: Dict[str, Any]
    ) -> Optional[pd.DataFrame]:
        """
        Pre-fetch ALL data for ALL VTCs in a single bulk query to eliminate N+1 pattern.

        Args:
            vtc_entries: List of VTC entries to process
            parameters: Processing parameters

        Returns:
            DataFrame with all data or None if fetch fails
        """
        try:
            if not vtc_entries:
                return None

            # Collect all unique versions and penetrations from VTCs
            all_versions = set()
            all_dates = set()
            partners = set()

            for vtc_entry in vtc_entries:
                base_version = vtc_entry.get("base_version") or vtc_entry.get("lkg_version")
                compare_version = vtc_entry.get("compare_version") or vtc_entry.get("version_to_compare")
                partner = vtc_entry.get("partner")

                if base_version:
                    all_versions.add(base_version)
                if compare_version:
                    all_versions.add(compare_version)
                if partner:
                    partners.add(partner.lower())

                # Get dates from VTC
                compare_date = vtc_entry.get("compare_date")
                if compare_date:
                    all_dates.add(compare_date)

            if not all_versions or not all_dates:
                self.logger.warning("No versions or dates found in VTC entries for bulk fetch", extra={})
                return None

            # Calculate date range to cover all VTCs (use widest window: 60 days for safety)
            max_window_days = 60
            start_date = min(
                datetime.strptime(date, "%Y-%m-%d") if isinstance(date, str) else date
                for date in all_dates
            ) - timedelta(days=max_window_days)
            end_date = max(
                datetime.strptime(date, "%Y-%m-%d") if isinstance(date, str) else date
                for date in all_dates
            )

            self.logger.info(
                f"🚀 [BULK_FETCH] Fetching data for {len(all_versions)} versions, "
                f"{len(partners)} partners, date range: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"
            )

            # Use DataFetcher's bulk method for optimized query
            bulk_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=list(all_versions),
                start_date=start_date,
                end_date=end_date,
                feature="web_config",
                partner=list(partners)[0] if len(partners) == 1 else None,  # Single partner or None
                platform=None,  # web_config doesn't filter by platform
                penetration=None,  # Will filter per-VTC
            )

            if bulk_data is None or (isinstance(bulk_data, list) and len(bulk_data) == 0):
                self.logger.warning("Bulk fetch returned no data", extra={})
                return None

            # Convert to DataFrame if it's a list
            if isinstance(bulk_data, list):
                bulk_df = pd.DataFrame(bulk_data)
            else:
                bulk_df = bulk_data

            self.logger.info(
                f"✅ [BULK_FETCH] Successfully fetched {len(bulk_df)} records in SINGLE query "
                f"(eliminated {len(vtc_entries) * 2} individual queries!)"
            )

            return bulk_df

        except Exception as e:
            self.logger.error(f"Error in bulk data fetch: {e}", exc_info=True)
            return None

    def process_vtc_entries(
        self, vtc_entries: List[Dict[str, Any]], parameters: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries in parallel using ThreadPoolExecutor.

        Args:
            vtc_entries: List of VTC entries to process
            parameters: Processing parameters

        Returns:
            List of processed results
        """
        results = []

        self.logger.info(
            f"🌐 [WEB_CONFIG] Starting PARALLEL processing of {len(vtc_entries)} VTC entries (8 workers)"
        )

        # Early exit if no VTC entries
        if not vtc_entries:
            self.logger.warning("No VTC entries to process", extra={})
            return results

        # Submit all VTC processing tasks to thread pool
        futures = {}
        for i, vtc_entry in enumerate(vtc_entries, 1):
            vtc_id = vtc_entry.get("_id", f"unknown_{i}")
            future = self.executor.submit(
                self._process_single_vtc_entry, vtc_entry, parameters
            )
            futures[future] = {"index": i, "vtc_id": vtc_id, "vtc_entry": vtc_entry}

        self.logger.info(f"Submitted {len(futures)} VTC processing tasks to thread pool")

        # Collect results as they complete
        completed_count = 0
        failed_count = 0

        for future in as_completed(futures):
            task_info = futures[future]
            vtc_id = task_info["vtc_id"]
            index = task_info["index"]

            try:
                result = future.result()
                if result:
                    results.append(result)
                    completed_count += 1
                    self.logger.info(
                        f"✅ VTC {index}/{len(vtc_entries)} completed successfully (vtc_id={vtc_id})"
                    )
                else:
                    failed_count += 1
                    self.logger.warning(
                        f"⚠️ VTC {index}/{len(vtc_entries)} returned no result (vtc_id={vtc_id})"
                    )
            except Exception as e:
                failed_count += 1
                self.logger.error(
                    f"❌ VTC {index}/{len(vtc_entries)} failed with exception (vtc_id={vtc_id}): {e}",
                    exc_info=True
                )

        self.logger.info(
            f"🌐 [WEB_CONFIG] PARALLEL processing complete: {completed_count} succeeded, {failed_count} failed out of {len(vtc_entries)} total"
        )
        return results
