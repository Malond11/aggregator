#!/usr/bin/env python3
"""
Subprocess-specific Workflow Coordinator

This module provides dedicated orchestration for the subprocess feature,
completely isolated from the main workflow_coordinator to avoid complexity
and subprocess-specific issues.
"""

from typing import Dict, Any, Optional, List, Tuple, Union, Set
import pandas as pd
from datetime import datetime, timedelta
import json
import importlib
import copy

from shared.ATA.business_logic.subprocess.hierarchical_reconstructor import (
    SubprocessHierarchicalReconstructor,
)
from shared.ATA.ata_result_schema import ATAResultSchema
from src.utils.logger import logger, log_operation
from shared.ATA.orchestration.penetration_utils import (
    normalize_penetration,
    is_combined_penetration,
    split_penetration,
    normalize_penetration_components,
    normalize_base_penetration,
    normalize_base_penetration_components,
)
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_metrics,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory


class SubprocessWorkflowCoordinator:
    """
    Dedicated workflow coordinator for subprocess feature.
    Handles all subprocess-specific logic without generic workflow complexity.
    """

    def __init__(self, connection_manager, service_registry):
        """
        Initialize subprocess workflow coordinator.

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
            import logging

            self.logger = logging.getLogger(__name__)
            self.logger.setLevel(logging.INFO)

        self.data_fetcher = service_registry.get_service("data_fetcher")

        # Initialize subprocess-specific reconstructor
        self.reconstructor = SubprocessHierarchicalReconstructor(self.logger)

        # Load subprocess pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        self.logger.info("🔧 SubprocessWorkflowCoordinator initialized")

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load subprocess pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/subprocess.json"
        try:
            with open(config_path, "r") as f:
                config = json.load(f)
                self.logger.info(
                    f"Loaded subprocess pipeline configuration from {config_path}"
                )
                return config
        except Exception as e:
            self.logger.error(f"Failed to load subprocess pipeline config: {e}")
            return {}

    def _process_single_vtc_entry(
        self, vtc_entry: Dict[str, Any], parameters: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Process a single VTC entry through the subprocess pipeline.

        Args:
            vtc_entry: VTC entry to process
            parameters: Processing parameters including bulk data

        Returns:
            Processed result or None if processing fails
        """
        try:
            parameters = parameters or {}
            self.logger.info(
                f"🔧 [SUBPROCESS] Processing VTC: {vtc_entry.get('_id', 'unknown')}"
            )

            # Extract key information
            base_version = vtc_entry.get("base_version", "")
            compare_version = vtc_entry.get("compare_version", "")
            compare_date = vtc_entry.get("compare_date", "")
            partner = vtc_entry.get("partner", "")
            release_type = vtc_entry.get("release_type", "post")
            comparison_type = vtc_entry.get("comparison_type", "Date Wise Comparison")
            run_id = vtc_entry.get("run_id", str(vtc_entry.get("_id", "unknown")))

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
                self.logger.warning(f"Missing required fields in VTC entry")
                return None

            # Get bulk data if available
            bulk_daily_metrics = parameters.get("bulk_daily_metrics")

            # Extract penetration for filtering
            penetration = vtc_entry.get(
                "current_penetration", vtc_entry.get("base_penetration")
            )

            # Enrich parameters for downstream pipeline execution
            parameters = {
                **parameters,
                "pipeline_parameters": pipeline_parameters,
                "resolved_dates": resolved_dates,
            }

            # Filter data for this VTC if bulk data provided
            if bulk_daily_metrics is not None:
                raw_data = self._filter_bulk_data_for_vtc(
                    bulk_daily_metrics,
                    base_version,
                    compare_version,
                    partner,
                    penetration,
                    vtc_entry=vtc_entry,
                )
            else:
                # Fetch data directly if no bulk data
                platform = vtc_entry.get("platform", vtc_entry.get("rdk_type"))
                raw_data = self._fetch_subprocess_data(
                    base_version,
                    compare_version,
                    resolved_dates,
                    release_type,
                    partner,
                    platform,
                    penetration,
                    vtc_entry,
                    time_windows=time_windows,
                    temporal_config=temporal_config,
                )

            if (
                raw_data is None
                or (hasattr(raw_data, "empty") and raw_data.empty)
                or (isinstance(raw_data, list) and len(raw_data) == 0)
            ):
                self.logger.warning(
                    f"No subprocess data found for VTC: base={base_version}, compare={compare_version}, partner={partner}"
                )
                return None

            # Execute subprocess pipeline with resolved dates
            result = self._execute_subprocess_pipeline(raw_data, vtc_entry, parameters)

            return result

        except Exception as e:
            self.logger.error(f"Error processing subprocess VTC: {e}")
            return None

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
        """Resolve time windows via strategy override or pipeline configuration."""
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
                "Missing decision mode configuration for subprocess feature. "
                "Ensure subprocess.json defines decision_modes with affected_device_count_window and statistical_analysis_window."
            )

        affected_window = mode_config.get("affected_device_count_window")
        statistical_window = mode_config.get("statistical_analysis_window")

        if affected_window is None or statistical_window is None:
            raise ValueError(
                "Incomplete decision mode configuration for subprocess feature. "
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
        """Assemble enriched pipeline parameters for subprocess analysis."""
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
            "feature": "subprocess",
        }

        if time_windows.get("affected") is not None:
            pipeline_parameters["time_window"] = time_windows["affected"]

        if "_cached_time_window_resolutions" in parameters:
            pipeline_parameters["_cached_time_window_resolutions"] = parameters[
                "_cached_time_window_resolutions"
            ]

        return pipeline_parameters

    def _ensure_xconf_columns(self, data: Any) -> Any:
        """Ensure DataFrame payloads expose xconf_group and normalized columns."""

        if not isinstance(data, pd.DataFrame) or data.empty:
            return data

        frame = data

        if "xconf_group" not in frame.columns:
            candidate_series = None
            for candidate in (
                "xconf_group_original",
                "xconf_group_normalized",
                "attributes.xconf_group",
            ):
                if candidate in frame.columns:
                    candidate_series = frame[candidate]
                    break

            if candidate_series is None and "attributes" in frame.columns:
                candidate_series = frame["attributes"].map(
                    lambda attrs: (attrs or {}).get("xconf_group")
                )

            if candidate_series is not None:
                frame = frame.copy()
                frame.loc[:, "xconf_group"] = candidate_series

        if "xconf_group_normalized" not in frame.columns and "xconf_group" in frame.columns:
            frame = frame.copy()
            frame.loc[:, "xconf_group_normalized"] = frame["xconf_group"].map(
                lambda value: (normalize_penetration(value) or str(value or "")).lower()
            )

        return frame

    @staticmethod
    def _get_penetration_series(df: pd.DataFrame) -> Optional[pd.Series]:
        if df is None or df.empty:
            return None

        for candidate in ("xconf_group", "xconf_group_normalized", "xconf_group_original"):
            if candidate in df.columns:
                return df[candidate]

        if "attributes.xconf_group" in df.columns:
            return df["attributes.xconf_group"]

        if "attributes" in df.columns:
            return df["attributes"].map(lambda attrs: (attrs or {}).get("xconf_group"))

        return None

    def _filter_bulk_data_for_vtc(
        self,
        bulk_data: Any,
        base_version: str,
        compare_version: str,
        partner: str,
        penetration: str = None,
        vtc_entry: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Any:
        """Filter bulk data for specific VTC versions with penetration support."""
        try:
            # Subprocess ignores the penetration_filters shortcut used by other features

            comparison_type = vtc_entry.get("comparison_type") if vtc_entry else None
            base_penetration = vtc_entry.get("base_penetration") if vtc_entry else None

            effective_base_pen = normalize_base_penetration(
                base_penetration,
                penetration,
                comparison_type,
            )

            base_tokens = normalize_base_penetration_components(
                base_penetration,
                penetration,
                comparison_type,
            )

            if not base_tokens and effective_base_pen:
                base_tokens = [normalize_penetration(effective_base_pen)]

            if penetration and is_combined_penetration(penetration):
                components = split_penetration(penetration)
                compare_tokens = normalize_penetration_components(components)
                self.logger.info(
                    f"Processing combined penetration: {penetration} -> {compare_tokens}"
                )
            else:
                compare_tokens = (
                    [normalize_penetration(penetration)] if penetration else []
                )

            base_tokens_lower = [token.lower() for token in base_tokens or [] if token]
            compare_tokens_lower = [token.lower() for token in compare_tokens or [] if token]

            if base_tokens_lower or compare_tokens_lower:
                log_operation(
                    "SUBPROCESS_PEN_FILTER_CONTEXT",
                    details={
                        "base_tokens": base_tokens_lower,
                        "compare_tokens": compare_tokens_lower,
                    },
                    status="info",
                )

            # Handle DataFrame format
            if isinstance(bulk_data, pd.DataFrame):
                working_data = self._ensure_xconf_columns(bulk_data)
                total_rows = len(working_data)
                partner_mask = pd.Series(True, index=working_data.index)

                if partner and "partner" in working_data.columns:
                    partner_mask = working_data["partner"] == partner.lower()
                elif partner and "partner_normalized" in working_data.columns:
                    partner_mask = (
                        working_data["partner_normalized"] == partner.lower()
                    )

                log_operation(
                    "SUBPROCESS_PARTNER_FILTER",
                    details={
                        "partner": partner,
                        "columns": ["partner", "partner_normalized"],
                        "matched_rows": int(partner_mask.sum()),
                        "total_rows": total_rows,
                    },
                    status="info",
                )

                version_column_name: Optional[str]
                if "version" in working_data.columns:
                    version_column_name = "version"
                elif "all_fields" in working_data.columns:
                    version_column_name = "all_fields"
                elif "attributes.imageName" in working_data.columns:
                    version_column_name = "attributes.imageName"
                elif "attributes" in working_data.columns:
                    working_data = working_data.copy()
                    working_data.loc[:, "_resolved_version"] = working_data[
                        "attributes"
                    ].map(lambda attrs: (attrs or {}).get("imageName"))
                    version_column_name = "_resolved_version"
                else:
                    working_data = working_data.copy()
                    working_data.loc[:, "_resolved_version"] = ""
                    version_column_name = "_resolved_version"

                version_series = working_data[version_column_name].fillna("")

                base_version_mask = version_series == base_version
                compare_version_mask = version_series == compare_version

                log_operation(
                    "SUBPROCESS_VERSION_FILTER",
                    details={
                        "columns": ["version", "all_fields"],
                        "available_columns": list(working_data.columns)[:12],
                        "version_values": [base_version, compare_version],
                        "matched_rows": int((base_version_mask | compare_version_mask).sum()),
                        "total_rows": total_rows,
                    },
                    status="info",
                )

                pen_series = self._get_penetration_series(working_data)
                if pen_series is not None:
                    normalized_series = pen_series.astype(str).str.lower()
                    sample_values = normalized_series.head(10).unique().tolist()
                    log_operation(
                        "SUBPROCESS_PEN_FILTER_VALUES",
                        details={
                            "expected_tokens": compare_tokens_lower or base_tokens_lower,
                            "sample_values": sample_values,
                        },
                        status="info",
                    )

                    if base_tokens_lower:
                        base_pen_mask = normalized_series.isin(base_tokens_lower)
                    else:
                        base_pen_mask = pd.Series(True, index=working_data.index)

                    if compare_tokens_lower:
                        compare_pen_mask = normalized_series.isin(compare_tokens_lower)
                    else:
                        compare_pen_mask = pd.Series(True, index=working_data.index)
                else:
                    normalized_series = pd.Series("", index=working_data.index)
                    log_operation(
                        "SUBPROCESS_PEN_FILTER_NO_SERIES",
                        details={
                            "expected_tokens": (compare_tokens_lower or base_tokens_lower),
                            "columns": list(working_data.columns)[:12],
                        },
                        status="warning",
                    )
                    base_pen_mask = pd.Series(True, index=working_data.index)
                    compare_pen_mask = pd.Series(True, index=working_data.index)

                base_mask = base_version_mask & partner_mask & base_pen_mask
                compare_mask = compare_version_mask & partner_mask & compare_pen_mask

                combined_mask = base_mask | compare_mask
                filtered = working_data[combined_mask]

                log_operation(
                    "SUBPROCESS_PEN_FILTER_MATCHES",
                    details={
                        "matched_rows": int(combined_mask.sum()),
                        "total_rows": total_rows,
                    },
                    status="info",
                )

                log_operation(
                    "SUBPROCESS_COMBINED_FILTER",
                    details={
                        "total_rows": total_rows,
                        "filtered_rows": int(combined_mask.sum()),
                    },
                    status="info",
                )

                filtered = self._ensure_xconf_columns(filtered)

                if compare_tokens_lower and len(compare_tokens_lower) > 1 and not filtered.empty:
                    if version_column_name and version_column_name in filtered.columns:
                        base_rows = filtered[
                            filtered[version_column_name] == base_version
                        ]
                        compare_rows = filtered[
                            filtered[version_column_name] == compare_version
                        ]
                        if not base_rows.empty:
                            base_rows = base_rows.copy()
                        if not compare_rows.empty:
                            compare_rows = compare_rows.copy()
                    else:
                        base_rows = pd.DataFrame()
                        compare_rows = filtered.copy()

                    component_frames: List[pd.DataFrame] = []
                    pen_series = self._get_penetration_series(compare_rows)

                    if pen_series is None:
                        self.logger.error("[SUBPROCESS] Missing penetration columns after filtering")
                    else:
                        normalized_pen_series = pen_series.astype(str).str.lower()
                        for component_lower in compare_tokens_lower:
                            component_subset = compare_rows[
                                normalized_pen_series == component_lower
                            ]
                            subset_count = len(component_subset)
                            log_operation(
                                "SUBPROCESS_PEN_COMPONENT",
                                details={
                                    "component": component_lower,
                                    "subset_count": subset_count,
                                },
                                status="info",
                            )
                            component_frame = self._ensure_xconf_columns(component_subset)
                            if not component_frame.empty:
                                component_frames.append(component_frame)

                    if component_frames:
                        base_total = (
                            vtc_entry.get("base_total_device_count", 0)
                            if vtc_entry
                            else 0
                        )
                        compare_total = (
                            vtc_entry.get("compare_total_device_count", 0)
                            if vtc_entry
                            else 0
                        )
                        total_devices = max(base_total, compare_total, 1)

                        aggregated = aggregate_penetration_metrics(
                            component_dataframes=component_frames,
                            vtc_total_devices=total_devices,
                            feature_name="subprocess",
                        )

                        if not aggregated.empty:
                            combined_token = normalize_penetration(penetration)
                            if combined_token:
                                combined_token = combined_token.lower()
                            aggregated = aggregated.copy()
                            aggregated.loc[:, "xconf_group"] = combined_token
                            aggregated.loc[:, "xconf_group_normalized"] = combined_token

                            if not base_rows.empty:
                                filtered = pd.concat([base_rows, aggregated], ignore_index=True)
                            else:
                                filtered = aggregated

                penetration_info = (
                    compare_tokens if compare_tokens else "None"
                )
                self.logger.info(
                    f"Filtered subprocess data: {len(filtered)} rows from {len(bulk_data)} (penetration: {penetration_info})"
                )
                return filtered

            # Handle list format (hierarchical documents)
            elif isinstance(bulk_data, list):
                filtered = []
                for doc in bulk_data:
                    if not isinstance(doc, dict):
                        continue

                    doc_version = doc.get("version") or doc.get("attributes", {}).get("imageName")
                    if doc_version not in {base_version, compare_version}:
                        continue

                    if partner:
                        doc_partner = doc.get("attributes", {}).get("partner", "")
                        if doc_partner.lower() != partner.lower():
                            continue

                    doc_tokens = base_tokens_lower if doc_version == base_version else compare_tokens_lower
                    if doc_tokens:
                        doc_xconf_group = (
                            doc.get("xconf_group")
                            or doc.get("xconf_group_normalized")
                            or doc.get("attributes", {}).get("xconf_group")
                            or ""
                        )
                        if str(doc_xconf_group).lower() not in doc_tokens:
                            continue

                    filtered.append(doc)

                penetration_info = {
                    "base": base_tokens_lower,
                    "compare": compare_tokens_lower,
                }
                self.logger.info(
                    f"Filtered subprocess docs: {len(filtered)} from {len(bulk_data)} (penetration: {penetration_info})"
                )
                return filtered

            return bulk_data

        except Exception as e:
            self.logger.error(f"Error filtering bulk data: {e}")
            return None

    def _fetch_subprocess_data(
        self,
        base_version: str,
        compare_version: str,
        resolved_dates: Dict[str, str],
        release_type: str,
        partner: str,
        platform: str = None,
        penetration: str = None,
        vtc_entry: Dict[str, Any] = None,
        time_windows: Optional[Dict[str, int]] = None,
        temporal_config: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Fetch subprocess data directly from database with penetration filtering and version-specific dates."""
        try:
            # Get time windows from configuration based on release type
            pipeline_config = self.pipeline_config or {}
            decision_modes = pipeline_config.get("decision_modes", {})
            mode_config = decision_modes.get(
                release_type, decision_modes.get("post", {})
            )

            # Determine time windows based on release type
            if time_windows:
                statistical_window = time_windows.get("statistical")
                affected_window = time_windows.get("affected")
            else:
                statistical_window = mode_config.get(
                    "statistical_analysis_window", mode_config.get("time_window", 15)
                )
                affected_window = mode_config.get(
                    "affected_device_count_window", 1
                )

            if statistical_window is None:
                statistical_window = mode_config.get("time_window", 15)
            if affected_window is None:
                affected_window = 1

            statistical_window = max(int(statistical_window), 0)
            affected_window = max(int(affected_window), 0)

            # Select window applied to compare fetches (affected) vs base fetches (statistical)
            if release_type == "pre" and statistical_window < affected_window:
                # Ensure pre-release keeps wider historical window for base calculations
                statistical_window, affected_window = affected_window, statistical_window

            # Fix 2: Date Window Adjustment for Combined Penetrations
            if (
                release_type == "post"
                and penetration
                and is_combined_penetration(penetration)
                and affected_window == 0
            ):
                self.logger.info(
                    "[COMBINED_PENETRATION_FIX] Expanding compare window to 1 day for combined penetration",
                    extra={
                        "penetration": penetration,
                        "previous_compare_window": affected_window,
                    },
                )
                affected_window = 1

            # Use version-specific dates
            base_version_date = resolved_dates["base_version_date"]
            compare_version_date = resolved_dates["compare_version_date"]

            # Parse dates
            if isinstance(base_version_date, str):
                base_date = datetime.strptime(base_version_date, "%Y-%m-%d")
            else:
                base_date = base_version_date

            if isinstance(compare_version_date, str):
                compare_date = datetime.strptime(compare_version_date, "%Y-%m-%d")
            else:
                compare_date = compare_version_date

            # Calculate independent date ranges for base and compare windows
            base_start_date = base_date - timedelta(days=statistical_window)
            compare_start_date = compare_date - timedelta(days=affected_window)

            self.logger.info(
                "[SUBPROCESS_WINDOWS] Using independent windows",
                extra={
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "base_date": base_date.strftime("%Y-%m-%d"),
                    "compare_date": compare_date.strftime("%Y-%m-%d"),
                    "base_window_days": statistical_window,
                    "compare_window_days": affected_window,
                },
            )

            def _prepare_frame(dataset: Any, source_label: str, component_label: str) -> Optional[pd.DataFrame]:
                if dataset is None:
                    return None
                if isinstance(dataset, list):
                    dataset = pd.DataFrame(dataset)
                if not isinstance(dataset, pd.DataFrame) or dataset.empty:
                    return None

                frame_local = self._ensure_xconf_columns(dataset)
                if frame_local.empty:
                    return None

                frame_local = frame_local.copy()
                frame_local.loc[:, "_data_source"] = source_label
                frame_local.loc[:, "_penetration_component"] = component_label
                return frame_local

            # Handle combined penetrations with aggregation
            if penetration and is_combined_penetration(penetration):
                self.logger.info(
                    f"[SUBPROCESS] Processing combined penetration: {penetration}"
                )
                components = split_penetration(penetration)
                normalized_components = normalize_penetration_components(components)
                component_results: List[pd.DataFrame] = []

                # Fetch data for each component separately
                for i, norm_component in enumerate(normalized_components):
                    self.logger.debug(
                        f"[SUBPROCESS] Fetching component {i + 1}/{len(normalized_components)}: {norm_component}"
                    )

                    base_component = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                        versions=[base_version],
                        start_date=base_start_date,
                        end_date=base_date,
                        feature="subprocess",
                        partner=partner,
                        platform=platform,
                        penetration=norm_component,
                    )

                    compare_component = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                        versions=[compare_version],
                        start_date=compare_start_date,
                        end_date=compare_date,
                        feature="subprocess",
                        partner=partner,
                        platform=platform,
                        penetration=norm_component,
                    )

                    base_frame = _prepare_frame(base_component, "base", norm_component)
                    if base_frame is not None:
                        component_results.append(base_frame)

                    compare_frame = _prepare_frame(compare_component, "compare", norm_component)
                    if compare_frame is not None:
                        component_results.append(compare_frame)

                # Aggregate using centralized function
                if component_results:
                    # Get VTC total device count for percentage calculations
                    # Use the larger of base/compare since we fetch data for both versions
                    base_device_count = (
                        vtc_entry.get("base_total_device_count", 0) if vtc_entry else 0
                    )
                    compare_device_count = (
                        vtc_entry.get("compare_total_device_count", 0)
                        if vtc_entry
                        else 0
                    )
                    total_devices = max(base_device_count, compare_device_count)

                    data = aggregate_penetration_metrics(
                        component_dataframes=component_results,
                        vtc_total_devices=total_devices,
                        feature_name="subprocess",
                    )
                    data = data.copy()
                    data.loc[:, "_original_penetration"] = penetration
                    combined_token = normalize_penetration(penetration)
                    if combined_token:
                        combined_lower = combined_token.lower()
                        data = data.copy()
                        data.loc[:, "xconf_group"] = combined_token
                        data.loc[:, "xconf_group_normalized"] = combined_lower
                    self.logger.info(
                        "[AGGREGATION_OUTPUT] Aggregated DataFrame diagnostics",
                        extra={
                            "shape": data.shape,
                            "columns": list(data.columns),
                            "has_metrics_date": "metrics_date" in data.columns,
                            "has_version": "version" in data.columns,
                            "has_all_fields": "all_fields" in data.columns,
                            "sample_dates": data["metrics_date"].dropna().unique().tolist()[:5]
                            if "metrics_date" in data.columns
                            else None,
                            "sample_versions": data["version"].dropna().unique().tolist()[:3]
                            if "version" in data.columns
                            else None,
                            "date_dtype": str(data["metrics_date"].dtype)
                            if "metrics_date" in data.columns
                            else None,
                        },
                    )
                    self.logger.info(
                        f"[SUBPROCESS] Aggregation complete: {len(data)} rows from {len(component_results)} components"
                    )
                else:
                    self.logger.warning(
                        f"[SUBPROCESS] No data found for any components of {penetration}"
                    )
                    data = pd.DataFrame()
            else:
                # Single penetration - existing logic
                self.logger.debug(
                    f"[SUBPROCESS] Processing single penetration: {penetration}"
                )
                frames: List[pd.DataFrame] = []

                base_slice = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[base_version],
                    start_date=base_start_date,
                    end_date=base_date,
                    feature="subprocess",
                    partner=partner,
                    platform=platform,
                    penetration=penetration,
                )
                base_frame = _prepare_frame(base_slice, "base", penetration)
                if base_frame is not None:
                    frames.append(base_frame)

                compare_slice = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[compare_version],
                    start_date=compare_start_date,
                    end_date=compare_date,
                    feature="subprocess",
                    partner=partner,
                    platform=platform,
                    penetration=penetration,
                )
                compare_frame = _prepare_frame(compare_slice, "compare", penetration)
                if compare_frame is not None:
                    frames.append(compare_frame)

                data = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

            if isinstance(data, pd.DataFrame) and not data.empty:
                data = self._ensure_xconf_columns(data)
                if penetration:
                    normalized_pen = normalize_penetration(penetration)
                    if normalized_pen:
                        normalized_lower = normalized_pen.lower()
                        data = data.copy()
                        data.loc[:, "_original_penetration"] = penetration
                        if "xconf_group" in data.columns:
                            data.loc[:, "xconf_group"] = data["xconf_group"].fillna(normalized_pen)
                        else:
                            data.loc[:, "xconf_group"] = normalized_pen
                        if "xconf_group_normalized" in data.columns:
                            data.loc[:, "xconf_group_normalized"] = data[
                                "xconf_group_normalized"
                            ].fillna(normalized_lower)
                        else:
                            data.loc[:, "xconf_group_normalized"] = normalized_lower

            # Log what type of data was returned
            if data is None or (hasattr(data, "empty") and data.empty):
                self.logger.warning("[SUBPROCESS] No data returned")
            elif hasattr(data, "shape"):
                self.logger.info(
                    f"[SUBPROCESS] Fetched data: {data.shape[0]} rows (DataFrame format)"
                )
            else:
                self.logger.info(
                    f"[SUBPROCESS] Fetched data: Unknown format {type(data)}"
                )

            return data

        except Exception as e:
            self.logger.error(f"Error fetching subprocess data: {e}")
            return None

    def _execute_subprocess_pipeline(
        self, raw_data: Any, vtc_entry: Dict[str, Any], parameters: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Execute the subprocess analysis pipeline with data source separation.

        Args:
            raw_data: Input data (DataFrame or list of documents)
            vtc_entry: VTC entry being processed
            parameters: Pipeline parameters

        Returns:
            Analysis results or None if pipeline fails
        """
        try:
            # CRITICAL: Separate base and compare data and add identifiers
            base_version = vtc_entry.get("base_version")
            compare_version = vtc_entry.get("compare_version")

            resolved_dates = parameters.get("resolved_dates", {})
            base_version_date_value = resolved_dates.get(
                "base_version_date", vtc_entry.get("compare_date")
            )
            compare_version_date_value = resolved_dates.get(
                "compare_version_date", vtc_entry.get("compare_date")
            )

            self.logger.info(
                f"🔧 [SUBPROCESS_SEPARATION] Separating data for base={base_version}, compare={compare_version}"
            )

            from shared.ATA.business_logic.subprocess.metrics_calculator import (
                SubprocessMetricsCalculator,
            )

            calculator = SubprocessMetricsCalculator(logger=self.logger)

            def _normalize_target_date(value: Any) -> Optional[pd.Timestamp]:
                if value is None:
                    return None
                timestamp = pd.to_datetime(value, errors="coerce")
                if timestamp is None or pd.isna(timestamp):
                    return None
                if not isinstance(timestamp, pd.Timestamp):
                    timestamp = pd.Timestamp(timestamp)
                if getattr(timestamp, "tzinfo", None) is not None:
                    timestamp = timestamp.tz_convert(None)
                return timestamp.normalize()

            base_target_day = _normalize_target_date(base_version_date_value)
            compare_target_day = _normalize_target_date(compare_version_date_value)

            separated_payload_prepared = False

            if isinstance(raw_data, pd.DataFrame):
                working_df = raw_data.copy()

                if not working_df.empty and "metrics_date" in working_df.columns:
                    metrics_ts = pd.to_datetime(
                        working_df["metrics_date"], utc=True, errors="coerce"
                    )
                    working_df.loc[:, "metrics_date"] = metrics_ts.dt.tz_convert(None)
                    working_df.loc[:, "_normalized_metrics_day"] = working_df[
                        "metrics_date"
                    ].dt.normalize()

                version_candidates = ["version", "all_fields", "attributes.imageName"]
                version_col = next(
                    (col for col in version_candidates if col in working_df.columns),
                    None,
                )

                if version_col is None:
                    self.logger.error(
                        "[SUBPROCESS_SEPARATION] Cannot separate DataFrame payload - no version column detected"
                    )
                    return None

                base_mask = working_df[version_col] == base_version
                compare_mask = working_df[version_col] == compare_version

                if (
                    base_target_day is not None
                    and "_normalized_metrics_day" in working_df.columns
                ):
                    base_mask &= (
                        working_df["_normalized_metrics_day"] == base_target_day
                    )
                if (
                    compare_target_day is not None
                    and "_normalized_metrics_day" in working_df.columns
                ):
                    compare_mask &= (
                        working_df["_normalized_metrics_day"] == compare_target_day
                    )

                base_df = working_df.loc[base_mask].copy()
                compare_df = working_df.loc[compare_mask].copy()

                working_df.drop(
                    columns=["_normalized_metrics_day"],
                    inplace=True,
                    errors="ignore",
                )
                base_df.drop(
                    columns=["_normalized_metrics_day"],
                    inplace=True,
                    errors="ignore",
                )
                compare_df.drop(
                    columns=["_normalized_metrics_day"],
                    inplace=True,
                    errors="ignore",
                )

                if not base_df.empty:
                    base_df = calculator._add_data_source_identifiers(base_df, "base")
                if not compare_df.empty:
                    compare_df = calculator._add_data_source_identifiers(
                        compare_df, "compare"
                    )

                raw_data = {
                    "base": base_df,
                    "compare": compare_df,
                    "combined": working_df,
                }
                separated_payload_prepared = True

                self.logger.info(
                    "[SUBPROCESS_SEPARATION] Prepared separated DataFrame payload",
                    extra={
                        "base_rows": int(len(base_df)),
                        "compare_rows": int(len(compare_df)),
                        "combined_rows": int(len(working_df)),
                    },
                )

            if not separated_payload_prepared and isinstance(raw_data, list):
                def _extract_version(doc: Dict[str, Any]) -> Optional[str]:
                    if not isinstance(doc, dict):
                        return None
                    attributes = doc.get("attributes")
                    if isinstance(attributes, dict) and attributes.get("imageName"):
                        return attributes.get("imageName")
                    return doc.get("version") or doc.get("all_fields")

                def _extract_normalized_day(doc: Dict[str, Any]) -> Optional[pd.Timestamp]:
                    if not isinstance(doc, dict):
                        return None
                    candidate = doc.get("metrics_date") or doc.get("metricsDate")
                    if candidate is None and isinstance(doc.get("metrics"), dict):
                        candidate = doc["metrics"].get("metrics_date")
                    if candidate is None:
                        return None
                    timestamp = pd.to_datetime(candidate, utc=True, errors="coerce")
                    if timestamp is None or pd.isna(timestamp):
                        return None
                    if not isinstance(timestamp, pd.Timestamp):
                        timestamp = pd.Timestamp(timestamp)
                    if getattr(timestamp, "tzinfo", None) is not None:
                        timestamp = timestamp.tz_convert(None)
                    return timestamp.normalize()

                base_docs: List[Dict[str, Any]] = []
                compare_docs: List[Dict[str, Any]] = []
                combined_docs: List[Dict[str, Any]] = []

                for doc in raw_data:
                    if not isinstance(doc, dict):
                        continue

                    doc_version = _extract_version(doc)
                    doc_day = _extract_normalized_day(doc)

                    combined_docs.append(copy.deepcopy(doc))

                    if doc_version == base_version:
                        matches_day = (
                            base_target_day is None or doc_day == base_target_day
                        )
                        if matches_day:
                            base_docs.append(copy.deepcopy(doc))
                    elif doc_version == compare_version:
                        matches_day = (
                            compare_target_day is None
                            or doc_day == compare_target_day
                        )
                        if matches_day:
                            compare_docs.append(copy.deepcopy(doc))

                base_df = pd.DataFrame(base_docs)
                compare_df = pd.DataFrame(compare_docs)
                combined_df = pd.DataFrame(combined_docs)

                if not base_df.empty:
                    base_df = calculator._add_data_source_identifiers(base_df, "base")
                if not compare_df.empty:
                    compare_df = calculator._add_data_source_identifiers(
                        compare_df, "compare"
                    )

                raw_data = {
                    "base": base_df,
                    "compare": compare_df,
                    "combined": combined_df,
                }
                separated_payload_prepared = True

                self.logger.info(
                    "[SUBPROCESS_SEPARATION] Prepared separated list payload",
                    extra={
                        "base_rows": int(len(base_df)),
                        "compare_rows": int(len(compare_df)),
                        "combined_rows": int(len(combined_df)),
                    },
                )

            # CRITICAL: Transform subprocess marker array structure BEFORE pipeline processing
            # Subprocess has unique structure with "marker" arrays at parameter level
            if isinstance(raw_data, list) and raw_data:
                # Check if this is subprocess marker array format
                needs_transformation = False
                for doc in raw_data:
                    if "parameters" in doc:
                        for param_name, param_data in doc.get("parameters", {}).items():
                            if isinstance(param_data, dict):
                                # Check for marker array at parameter level
                                if "marker" in param_data and isinstance(
                                    param_data["marker"], list
                                ):
                                    # Found marker array structure - needs transformation
                                    needs_transformation = True
                                    self.logger.debug(
                                        f"Found marker array in parameter '{param_name}'"
                                    )
                                    break
                            if needs_transformation:
                                break
                    if needs_transformation:
                        break

                if needs_transformation:
                    self.logger.info(
                        "🔧 [SUBPROCESS] Detected marker array structure - applying early transformation"
                    )
                    raw_data = self.reconstructor.transform_subprocess_to_hierarchical(
                        raw_data
                    )
                    self.logger.info(
                        f"🔧 [SUBPROCESS] Transformed {len(raw_data)} documents to hierarchical format"
                    )

            pipeline_steps = self.pipeline_config.get("pipeline", [])

            # Extract resolved dates from parameters
            resolved_dates = parameters.get("resolved_dates", {})

            pipeline_params = parameters.get("pipeline_parameters", {}).copy()
            if "parameters" not in pipeline_params:
                pipeline_params["parameters"] = self.pipeline_config.get(
                    "parameters", {}
                )
            if "decision_modes" not in pipeline_params:
                pipeline_params["decision_modes"] = self.pipeline_config.get(
                    "decision_modes", {}
                )

            context = {
                "raw_data": raw_data,
                "base_version": vtc_entry.get("base_version"),
                "compare_version": vtc_entry.get("compare_version"),
                "compare_date": vtc_entry.get("compare_date"),
                "base_version_date": resolved_dates.get(
                    "base_version_date", vtc_entry.get("compare_date")
                ),
                "compare_version_date": resolved_dates.get(
                    "compare_version_date", vtc_entry.get("compare_date")
                ),
                "partner": vtc_entry.get("partner"),
                "vtc_entry": vtc_entry,
                "pipeline_parameters": pipeline_params,
            }

            # Execute each pipeline step
            for step in pipeline_steps:
                step_name = step.get("step_name")
                self.logger.info(
                    f"🔧 [SUBPROCESS] Executing pipeline step: {step_name}"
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
                    self.logger.error(f"Pipeline step {step_name} failed: {e}")
                    return None

            # Get final results
            final_results = context.get("final_analysis_results", {})

            # Apply subprocess hierarchical reconstruction if needed
            if final_results and "parameters" in final_results:
                params = final_results["parameters"]

                # Check if reconstruction is needed
                needs_reconstruction = self._needs_hierarchical_reconstruction(params)

                if needs_reconstruction:
                    self.logger.info(
                        "🔧 [SUBPROCESS] Applying hierarchical reconstruction"
                    )

                    # Use subprocess reconstructor
                    if isinstance(params, list):
                        hierarchical_params = (
                            self.reconstructor.reconstruct_from_flat_parameters(params)
                        )
                    elif isinstance(params, dict):
                        hierarchical_params = (
                            self.reconstructor.reconstruct_from_decisions(params)
                        )
                    else:
                        hierarchical_params = params

                    final_results["parameters"] = hierarchical_params
                    self.logger.info(
                        f"🔧 [SUBPROCESS] Reconstructed {len(hierarchical_params)} hierarchical parameters"
                    )

            # Format result using ATAResultSchema
            return self._format_subprocess_result(final_results, vtc_entry, context)

        except Exception as e:
            self.logger.error(f"Subprocess pipeline execution failed: {e}")
            return None

    def _needs_hierarchical_reconstruction(self, params: Any) -> bool:
        """Check if parameters need hierarchical reconstruction."""
        if isinstance(params, list):
            # Check for subprocess markers with ranges
            for param in params:
                marker = param.get("marker", "")
                # Check for range patterns in markers (like "WPEPROCESS_CPU 0 to 10")
                if any(pattern in marker for pattern in [" to ", "+", " MB"]):
                    return True
        elif isinstance(params, dict):
            # Check for path separators indicating hierarchy (from flattened data)
            for key in params.keys():
                if "/" in key:
                    return True
                # Also check individual keys for range patterns
                if any(pattern in key for pattern in [" to ", "+", " MB"]):
                    return True
        return False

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
            )
            return normalized
        else:
            # Single penetration normalization
            normalized = normalize_penetration(penetration)
            self.logger.debug(f"Normalized penetration: {penetration} → {normalized}")
            return normalized

    def _format_subprocess_result(
        self,
        analysis_results: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Format subprocess results using ATAResultSchema."""
        try:
            # Extract parameters
            parameters = analysis_results.get("parameters", {})

            # Build parameters object
            if isinstance(parameters, dict):
                parameters_obj = parameters
            else:
                # Use ATAResultSchema for proper formatting
                # Note: build_parameters expects (analysis_results, feature_name) - not vtc_entry
                parameters_obj = ATAResultSchema.build_parameters(
                    parameters, feature_name="subprocess"
                )

            # Build attributes with device counts from VTC entry (not analysis results)
            # This ensures we use the actual VTC device counts, not zeros from analysis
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
                # Convert datetime to string if needed
                analysis_date = (
                    compare_date.strftime("%Y-%m-%d") if compare_date else None
                )

            # Extract xconf_group from VTC entry - ALWAYS use base_penetration
            # This ensures xconf_group reflects the BASE version's data source
            base_penetration = vtc_entry.get("base_penetration", "unknown")
            # Use the existing normalization method in subprocess
            if base_penetration != "unknown":
                normalized = self._normalize_penetration_for_query(base_penetration)
                # If it returns a list (combined penetration), use the first component
                xconf_group = (
                    normalized[0] if isinstance(normalized, list) else normalized
                )
            else:
                xconf_group = "unknown"

            self.logger.debug(
                f"[XCONF_GROUP_FIX] Using base_penetration: {base_penetration} → {xconf_group}"
            )

            # Create result document with CORRECT parameters
            result = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc={
                    "feature": "subprocess",
                    "metrics_date": context.get("compare_date"),
                    "xconf_group": xconf_group,  # Pass xconf_group explicitly
                },
                vtc_entry=vtc_entry,
                attributes=attributes,
                parameters=parameters_obj,  # Note: correct parameter name
                analysis_date=analysis_date,
            )

            if result is None:
                self.logger.info(
                    "[SUBPROCESS] Skipping result document because parameters were empty after filtering",
                    extra={
                        "vtc_id": str(vtc_entry.get("_id", "unknown")),
                        "run_id": vtc_entry.get("run_id"),
                    },
                )
                return None

            # Preserve aggregated parameter mapping for backward compatibility while keeping
            # the canonical dict-based parameters structure expected by downstream consumers
            result["parameters_aggregated"] = result.get("parameters", {})

            return result

        except Exception as e:
            self.logger.error(f"Error formatting subprocess result: {e}")
            return None

    @staticmethod
    def _convert_parameters_to_list(parameters: Any) -> List[Dict[str, Any]]:
        """Convert aggregated parameter dict into legacy list format for compatibility."""
        if isinstance(parameters, list):
            return parameters
        if not isinstance(parameters, dict):
            return []

        legacy_parameters: List[Dict[str, Any]] = []
        for marker, payload in parameters.items():
            entry: Dict[str, Any]
            if isinstance(payload, dict):
                entry = copy.deepcopy(payload)
            else:
                entry = {"metrics": payload}
            entry.setdefault("marker", marker)
            metrics = entry.get("metrics")
            if isinstance(metrics, dict):
                for metric_key, metric_value in metrics.items():
                    entry.setdefault(metric_key, metric_value)
            legacy_parameters.append(entry)
        return legacy_parameters

    def process_vtc_entries(
        self, vtc_entries: List[Dict[str, Any]], parameters: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries.

        Args:
            vtc_entries: List of VTC entries to process
            parameters: Processing parameters

        Returns:
            List of processed results
        """
        results = []

        for vtc_entry in vtc_entries:
            result = self._process_single_vtc_entry(vtc_entry, parameters)
            if result:
                results.append(result)

        self.logger.info(
            f"🔧 [SUBPROCESS] Processed {len(results)} of {len(vtc_entries)} VTC entries"
        )
        return results
