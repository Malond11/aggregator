#!/usr/bin/env python3
"""
Speed Test Workflow Coordinator

This module provides dedicated orchestration for the speed_test feature,
achieving full parity with web_config workflow coordination while handling
speed test specific data structures and decision logic.

Key responsibilities:
- xconf_group filtering and validation
- Separate base/compare data fetching
- Hierarchical structure support (Protocol → CMTS → Performance Range)
- Clean integration with SpeedTestMetricsCalculator
- Data transformation from input to output hierarchy
"""

import importlib
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple, Union

import pandas as pd

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from shared.ATA.business_logic.speed_test.hierarchical_reconstructor import (
    SpeedTestHierarchicalReconstructor,
)
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_metrics,
)
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator
from shared.ATA.orchestration.penetration_utils import (
    apply_gate_wise_override,
    filter_by_penetration,
    get_component_filter_sequence,
    is_combined_penetration,
    is_subtype_strict,
    normalize_penetration,
    normalize_penetration_values,
    normalize_xconf_value,
    resolve_xconf_group_from_vtc,
    tag_dataframe_with_version_info,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from src.utils.logger import logger as powertools_logger, log_operation


class SpeedTestWorkflowCoordinator:
    """
    Dedicated workflow coordinator for speed_test feature.
    Handles all speed_test-specific logic matching web_config parity.
    """

    def __init__(self, connection_manager, service_registry):
        """
        Initialize speed_test workflow coordinator.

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

        # Initialize speed_test-specific components
        self.reconstructor = SpeedTestHierarchicalReconstructor(self.logger)
        self.schema_transformer = SchemaTransformer()

        # Initialize penetration orchestrator for subtype support
        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

        # Load speed_test pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize business logic modules
        self._initialize_business_logic()

        self.logger.info("🚀 SpeedTestWorkflowCoordinator initialized")

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load speed_test pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/speed_test.json"
        try:
            with open(config_path, "r") as f:
                config = json.load(f)
                self.logger.info(
                    f"Loaded speed_test pipeline configuration from {config_path}"
                )
                return config
        except Exception as e:
            self.logger.error(f"Failed to load speed_test pipeline config: {e}")
            return {}

    def _initialize_business_logic(self):
        """Initialize business logic modules for speed_test."""
        try:
            # Import metrics calculator
            from shared.ATA.business_logic.speed_test.metrics_calculator import (
                SpeedTestMetricsCalculator,
            )

            self.metrics_calculator = SpeedTestMetricsCalculator(
                self.data_fetcher, self.connection_manager, self.logger
            )

            # Import decision engine
            from shared.ATA.business_logic.speed_test.decision_engine import (
                SpeedTestDecisionEngine,
            )

            self.decision_engine = SpeedTestDecisionEngine(self.logger)

            self.logger.info("Business logic modules initialized for speed_test")
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic modules: {e}")
            raise

    def _normalize_penetration_for_query(
        self, penetration: Optional[Union[str, List[str]]]
    ) -> Optional[List[str]]:
        """Normalize penetration(s) for database queries, preserving combined value tokens."""
        normalized = normalize_penetration_values(penetration)
        if normalized:
            self.logger.debug(f"Normalized penetration: {penetration} → {normalized}")
        return normalized or None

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

    def _fetch_speed_test_records(
        self,
        *,
        version: str,
        version_date: Optional[Union[str, datetime]],
        partner: Optional[str],
        window_days: int,
        role: str,
        pen_context,
        vtc_entry: Dict[str, Any],
        run_id: Optional[str],
    ) -> List[Dict[str, Any]]:
        """Fetch speed_test records for a single version with subtype-aware penetrations."""

        if version_date is None:
            return []

        if isinstance(version_date, str):
            version_date_dt = datetime.strptime(version_date, "%Y-%m-%d")
        else:
            version_date_dt = version_date

        start_date = version_date_dt - timedelta(days=max(window_days - 1, 0))

        if role == "base":
            filters = pen_context.base_fetch_filters
            components = pen_context.base_components
            is_combined = pen_context.is_base_combined
            sub_type = pen_context.sub_type_name
            total_devices = vtc_entry.get("base_total_device_count", 0)
        else:
            filters = pen_context.compare_fetch_filters
            components = pen_context.compare_components
            is_combined = pen_context.is_compare_combined
            sub_type = pen_context.sub_type_name
            total_devices = vtc_entry.get("compare_total_device_count", 0)

        def _fetch_frame(
            penetration_filters: Optional[List[str]],
            component_label: str,
            allow_fallback: bool = True,
        ) -> pd.DataFrame:
            normalized_filters = list(penetration_filters or [])

            self.logger.info(
                "📥 [SPEED_TEST] Fetching %s data",
                role,
                extra={
                    "version": version,
                    "start": start_date.strftime("%Y-%m-%d"),
                    "end": version_date_dt.strftime("%Y-%m-%d"),
                    "filters": normalized_filters,
                    "component_label": component_label,
                },
            )

            dataset = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],
                start_date=start_date,
                end_date=version_date_dt,
                feature="speed_test",
                partner=partner,
                platform=None,
                penetration=normalized_filters or None,
            )

            if dataset is None:
                frame = pd.DataFrame()
            elif isinstance(dataset, pd.DataFrame):
                frame = dataset.copy()
            elif isinstance(dataset, list):
                frame = pd.DataFrame(dataset)
            else:
                frame = pd.DataFrame(dataset)

            if frame.empty and normalized_filters and allow_fallback:
                token_set = {str(token).strip().lower() for token in normalized_filters}
                if "general_population" not in token_set:
                    self.logger.warning(
                        "[SPEED_TEST] No data for filters %s, retrying with general_population fallback",
                        normalized_filters,
                    )
                    return _fetch_frame(
                        ["general_population"],
                        "general_population",
                        allow_fallback=False,
                    )

            if frame.empty:
                return frame

            tagged = tag_dataframe_with_version_info(
                frame,
                vtc_entry,
                data_source=f"speed_test_{role}_component_{component_label}",
                version_hint=role,
                run_id=run_id,
            )

            if "xconf_group" not in tagged.columns and component_label:
                tagged["xconf_group"] = component_label
            if (
                "xconf_group_normalized" not in tagged.columns
                and "xconf_group" in tagged.columns
            ):
                tagged["xconf_group_normalized"] = (
                    tagged["xconf_group"].astype(str).map(normalize_xconf_value)
                )

            tagged["_requested_window_days"] = window_days
            if penetration_filters:
                tagged["_requested_penetration_filters"] = [
                    list(penetration_filters)
                ] * len(tagged)

            return tagged

        if is_combined and components:
            component_frames = (
                self.penetration_orchestrator.iterate_penetration_components(
                    components=list(components),
                    sub_type=sub_type,
                    fetch_callback=lambda component_filters,
                    component_label: _fetch_frame(
                        component_filters,
                        component_label,
                        allow_fallback=False,
                    ),
                    run_id=run_id,
                    vtc_id=str(vtc_entry.get("_id", "unknown")),
                    context=role,
                    tag_type=pen_context.tag_name if pen_context.tag_active else None,
                )
            )

            if not component_frames:
                return []

            aggregated = aggregate_penetration_metrics(
                component_dataframes=component_frames,
                vtc_total_devices=total_devices,
                feature_name="speed_test",
            )

            if aggregated.empty:
                return []

            aggregated["_data_source"] = role
            aggregated["_requested_window_days"] = window_days
            if filters:
                aggregated["_requested_penetration_filters"] = [list(filters)] * len(
                    aggregated
                )

            if (
                "xconf_group" in aggregated.columns
                and "xconf_group_normalized" not in aggregated.columns
            ):
                aggregated["xconf_group_normalized"] = (
                    aggregated["xconf_group"].astype(str).map(normalize_xconf_value)
                )

            return aggregated.to_dict("records")

        frame = _fetch_frame(filters, role)
        if frame.empty:
            return []

        return frame.to_dict("records")

    def _process_single_vtc_entry(
        self, vtc_entry: Dict[str, Any], parameters: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Process a single VTC entry through the speed_test pipeline.

        Args:
            vtc_entry: VTC entry to process
            parameters: Processing parameters including bulk data

        Returns:
            Processed result or None if processing fails
        """
        try:
            self.logger.info(
                f"🚀 [SPEED_TEST] Processing VTC: {vtc_entry.get('_id', 'unknown')}"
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

            # Resolve version-specific dates
            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)

            if not all([base_version, compare_version, compare_date]):
                self.logger.warning(f"Missing required fields in VTC entry")
                return None

            # Extract and normalize penetrations
            base_penetration = vtc_entry.get("base_penetration", "")
            current_penetration = vtc_entry.get("current_penetration", "")

            normalized_base_pen = self._normalize_penetration_for_query(
                base_penetration
            )
            normalized_current_pen = self._normalize_penetration_for_query(
                current_penetration
            )

            self.logger.info(
                f"VTC Penetrations - Base: {base_penetration} → {normalized_base_pen}, "
                f"Current: {current_penetration} → {normalized_current_pen}"
            )

            # Use PenetrationOrchestrator to resolve penetration context
            pen_context = self.penetration_orchestrator.prepare_penetration_context(
                vtc_entry=vtc_entry,
                strategy_metadata=None,
            )

            raw_penetration_context = dict(pen_context.raw_context or {})

            # Extract penetration filters and metadata
            base_filters = list(pen_context.base_filters)
            compare_filters = list(pen_context.compare_filters)
            sub_type_name = pen_context.sub_type_name

            # Get component filter sequences for logging and data fetching
            base_component_sequence = get_component_filter_sequence(
                raw_penetration_context,
                "base_component_filters",
                fallback_penetration=pen_context.base_penetration,
            )
            compare_component_sequence = get_component_filter_sequence(
                raw_penetration_context,
                "compare_component_filters",
                fallback_penetration=pen_context.compare_penetration,
            )

            # Log penetration context resolution
            log_operation(
                "penetration_context_resolved",
                details={
                    "feature": "speed_test",
                    "run_id": vtc_entry.get("run_id"),
                    "sub_type": sub_type_name,
                    "tag_name": pen_context.tag_name,
                    "tag_active": pen_context.tag_active,
                    "base_penetration": pen_context.base_penetration,
                    "compare_penetration": pen_context.compare_penetration,
                    "base_filters": base_filters,
                    "compare_filters": compare_filters,
                    "is_base_combined": pen_context.is_base_combined,
                    "is_compare_combined": pen_context.is_compare_combined,
                    "base_components": pen_context.base_components,
                    "compare_components": pen_context.compare_components,
                    "subtype_strict_mode": is_subtype_strict(),
                    "gate_wise_override": bool(
                        vtc_entry.get("_gate_wise_override_applied")
                    ),
                },
                status="info",
            )

            # Log penetration filters built
            log_operation(
                "penetration_filters_built",
                details={
                    "feature": "speed_test",
                    "sub_type": sub_type_name,
                    "tag_name": pen_context.tag_name,
                    "tag_active": pen_context.tag_active,
                    "base_filters": base_filters,
                    "compare_filters": compare_filters,
                    "base_component_sequence": base_component_sequence,
                    "compare_component_sequence": compare_component_sequence,
                    "subtype_strict_mode": is_subtype_strict(),
                    "sub_type_applied": bool(sub_type_name),
                    "gate_wise": bool(
                        vtc_entry
                        and str(vtc_entry.get("comparison_type", "")).strip().lower()
                        == "gate wise comparison"
                    ),
                    "vtc_run_id": vtc_entry.get("run_id"),
                },
                status="info",
            )

            # Check for bulk data
            bulk_daily_metrics = parameters.get("bulk_daily_metrics")

            if bulk_daily_metrics is not None:
                # Filter bulk data for base and compare versions separately
                base_raw_data = self._filter_bulk_data_for_version(
                    bulk_daily_metrics,
                    base_version,
                    partner,
                    penetration_filters=base_filters,
                )
                compare_raw_data = self._filter_bulk_data_for_version(
                    bulk_daily_metrics,
                    compare_version,
                    partner,
                    penetration_filters=compare_filters,
                )
            else:
                # Get time windows from configuration based on release type
                decision_modes = self.pipeline_config.get("decision_modes", {})
                mode_config = decision_modes.get(
                    release_type, decision_modes.get("post", {})
                )

                if release_type == "pre":
                    # PRE: base needs window for averaging, compare needs SINGLE DAY ONLY
                    base_window = mode_config.get("time_window", 60)
                    compare_window = 1  # ✅ FIXED: Compare version SINGLE DAY for 1:1 mapping with daily_metrics

                    self.logger.info(
                        f"PRE-release: Using {base_window}-day window for base, SINGLE DAY for compare",
                        vtc_id=vtc_entry.get("vtc_id", "unknown"),
                    )
                else:
                    # POST: base needs statistical window, compare needs 1 day only
                    base_window = mode_config.get("time_window", 15)
                    compare_window = 1  # Compare version only needs current day

                # Fix for combined penetrations (matching web_config pattern)
                if release_type == "post":
                    if base_penetration and is_combined_penetration(base_penetration):
                        # For post-release combined base penetrations, adjust window to prevent data loss
                        affected_window = mode_config.get(
                            "affected_device_count_window", 1
                        )
                        if affected_window == 1 and base_window > 1:
                            self.logger.info(
                                f"[COMBINED_PENETRATION_FIX] Adjusting base window for post-release combined penetration:\n"
                                f"  Base penetration: {base_penetration}\n"
                                f"  Original window: {base_window} days\n"
                                f"  Adjusted window: {affected_window} day (to prevent data loss)"
                            )
                            base_window = (
                                affected_window  # Use 1 day for combined penetrations
                            )

                    if current_penetration and is_combined_penetration(
                        current_penetration
                    ):
                        # Also adjust compare window if it's combined
                        if compare_window > 1:
                            self.logger.info(
                                f"[COMBINED_PENETRATION_FIX] Adjusting compare window for combined penetration:\n"
                                f"  Compare penetration: {current_penetration}\n"
                                f"  Adjusted to: 1 day"
                            )
                            # Compare is already 1 day in post-release, but let's be explicit

                # Fetch data directly if no bulk data with version-specific dates
                base_raw_data = self._fetch_speed_test_records(
                    version=base_version,
                    version_date=resolved_dates["base_version_date"],
                    partner=partner,
                    window_days=base_window,
                    role="base",
                    pen_context=pen_context,
                    vtc_entry=vtc_entry,
                    run_id=vtc_entry.get("run_id"),
                )
                compare_raw_data = self._fetch_speed_test_records(
                    version=compare_version,
                    version_date=resolved_dates["compare_version_date"],
                    partner=partner,
                    window_days=compare_window,
                    role="compare",
                    pen_context=pen_context,
                    vtc_entry=vtc_entry,
                    run_id=vtc_entry.get("run_id"),
                )

            self.logger.info(
                f"Data counts - Base: {len(base_raw_data) if base_raw_data else 0}, "
                f"Compare: {len(compare_raw_data) if compare_raw_data else 0}"
            )

            # Execute the speed_test pipeline using configuration-driven approach with resolved dates
            parameters_with_dates = {**parameters, "resolved_dates": resolved_dates}
            parameters_with_dates["penetration_filters_context"] = (
                raw_penetration_context
            )

            # Build comprehensive penetration filter payload with subtype metadata
            pipeline_filters = {
                "base": base_filters,
                "compare": compare_filters,
                "context": {
                    "base_filters": base_filters,
                    "compare_filters": compare_filters,
                    "effective_base_penetration": raw_penetration_context.get(
                        "effective_base_penetration"
                    ),
                    "effective_compare_penetration": raw_penetration_context.get(
                        "effective_compare_penetration"
                    ),
                    "sub_type_name": sub_type_name,
                    "tag_name": pen_context.tag_name,
                    "tag_active": pen_context.tag_active,
                },
            }

            pipeline_params = parameters_with_dates.setdefault(
                "pipeline_parameters", {}
            )
            pipeline_params["penetration_filters"] = pipeline_filters

            # Add subtype metadata to pipeline parameters
            pipeline_params["subtype_strict_mode"] = is_subtype_strict()
            pipeline_params["sub_type_name"] = sub_type_name
            pipeline_params["penetration_filters_built"] = True
            pipeline_params["base_component_sequence"] = base_component_sequence
            pipeline_params["compare_component_sequence"] = compare_component_sequence
            pipeline_params["penetration_tag_type"] = pen_context.tag_name
            pipeline_params["penetration_tag_active"] = pen_context.tag_active

            # Backward compatibility fields
            pipeline_params["penetration_sub_type"] = sub_type_name
            pipeline_params["penetration_sub_type_active"] = bool(sub_type_name)
            pipeline_params["penetration_tag_type_v1"] = pen_context.tag_name
            pipeline_params["penetration_tag_active_v1"] = pen_context.tag_active

            parameters_with_dates["penetration_filters"] = pipeline_filters

            result = self._execute_speed_test_pipeline(
                base_raw_data, compare_raw_data, vtc_entry, parameters_with_dates
            )

            return result

        except Exception as e:
            self.logger.error(f"Error processing VTC entry: {e}", exc_info=True)
            return None

    def _filter_bulk_data_for_version(
        self,
        bulk_data: Union[List, pd.DataFrame],
        version: str,
        partner: Optional[str],
        penetration_filters: Optional[List[str]] = None,
    ) -> Union[List, pd.DataFrame]:
        """
        Filter bulk data for specific version and penetration.

        Args:
            bulk_data: Bulk daily metrics data
            version: Firmware version to filter
            partner: Partner to filter
            penetration_filters: Penetration(s) to filter

        Returns:
            Filtered data
        """
        penetration_filters = penetration_filters or []

        partner_normalized = partner.lower() if partner else None

        if isinstance(bulk_data, pd.DataFrame):
            df = bulk_data.copy()
            mask = df["attributes.imageName"] == version
            if partner_normalized:
                mask &= (
                    df["attributes.partner"].astype(str).str.lower()
                    == partner_normalized
                )

            filtered = df[mask].copy()

            if not filtered.empty and "xconf_group" in filtered.columns:
                filtered["xconf_group_normalized"] = (
                    filtered["xconf_group"].astype(str).map(normalize_xconf_value)
                )
            if penetration_filters and not filtered.empty:
                filtered = filter_by_penetration(
                    filtered,
                    penetration_filters,
                    partner_normalized=None,
                    column="xconf_group_normalized",
                )

            return filtered

        if isinstance(bulk_data, list):
            df = pd.DataFrame(bulk_data)
            if df.empty:
                return []

            # Preserve original records for return
            df["_original_index"] = range(len(df))

            image_series = df.get("attributes", pd.Series([{}] * len(df)))
            image_names = image_series.apply(
                lambda attrs: attrs.get("imageName")
                if isinstance(attrs, dict)
                else None
            )
            partners = image_series.apply(
                lambda attrs: attrs.get("partner") if isinstance(attrs, dict) else None
            )

            mask = image_names == version
            if partner_normalized:
                mask &= partners.astype(str).str.lower() == partner_normalized

            filtered = df[mask].copy()

            if "xconf_group" in filtered.columns:
                filtered["xconf_group_normalized"] = (
                    filtered["xconf_group"].astype(str).map(normalize_xconf_value)
                )

            if penetration_filters and not filtered.empty:
                filtered = filter_by_penetration(
                    filtered,
                    penetration_filters,
                    partner_normalized=None,
                    column="xconf_group_normalized",
                )

            if filtered.empty:
                return []

            records = []
            for idx in filtered["_original_index"]:
                record = bulk_data[idx].copy()
                record["xconf_group_normalized"] = normalize_xconf_value(
                    record.get("xconf_group")
                )
                records.append(record)

            return records

        return bulk_data

    def _has_hierarchical_structure(self, data: Any) -> bool:
        """Check if data has hierarchical structure."""
        if isinstance(data, list) and data:
            # Check first item for hierarchical indicators
            first_item = data[0] if data else {}
            return (
                "metric_path" in first_item
                or "hierarchy_level" in first_item
                or "levelone" in first_item
                or "category" in first_item  # Speed test specific
                or "speed_tier" in first_item  # Speed test specific
                or any(
                    proto in str(first_item.get("marker", "")).lower()
                    for proto in ["ipv4", "ipv6"]
                )
            )
        return False

    def _execute_speed_test_pipeline(
        self,
        base_raw_data: Any,
        compare_raw_data: Any,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Execute the speed_test analysis pipeline using config steps.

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

            # Keep base and compare data SEPARATED (matching web_config pattern)
            self.logger.info(
                f"[SPEED_TEST_FIX] Keeping data separated - base: {len(base_raw_data) if base_raw_data else 0}, compare: {len(compare_raw_data) if compare_raw_data else 0}"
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
                "feature": "speed_test",
            }

            # Execute each pipeline step
            for step in pipeline_steps:
                step_name = step.get("step_name")
                self.logger.info(
                    f"🚀 [SPEED_TEST] Executing pipeline step: {step_name}"
                )

                # Load module and class
                module_name = step.get("module")
                class_name = step.get("class")
                method_name = step.get("method")

                try:
                    # For speed_test, use pre-initialized instances
                    if step_name == "calculate_metrics":
                        instance = self.metrics_calculator
                    elif step_name == "apply_decision_rules":
                        instance = self.decision_engine
                    else:
                        # Fallback to dynamic instantiation for other steps
                        module = importlib.import_module(module_name)
                        cls = getattr(module, class_name)

                        # Get dependencies
                        dependencies = {}
                        for dep in step.get("dependencies", []):
                            if dep == "logger":
                                dependencies[dep] = self.logger
                            elif dep == "data_fetcher":
                                dependencies[dep] = self.data_fetcher
                            elif dep == "connection_manager":
                                dependencies[dep] = self.connection_manager
                            else:
                                dependencies[dep] = self.service_registry.get_service(
                                    dep
                                )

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

                    # Handle special cases for speed_test metrics calculator result
                    if step_name == "calculate_metrics":
                        if isinstance(result, dict):
                            if result.get("status") == "error":
                                self.logger.error(
                                    f"Metrics calculation failed: {result.get('message')}"
                                )
                                return None
                            if result.get("status") == "no_data":
                                self.logger.warning(
                                    f"No data found for speed_test analysis"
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

                except Exception as e:
                    self.logger.error(f"Pipeline step {step_name} failed: {e}")
                    return None

            # Get final results
            final_results = context.get("final_analysis_results", {})

            # Debug log the final results structure
            self.logger.info(
                f"[SPEED_TEST_DEBUG] Final results structure: decision={final_results.get('decision')}, "
                f"has_parameters={bool(final_results.get('parameters'))}, "
                f"parameters_type={type(final_results.get('parameters'))}"
            )

            if final_results.get("parameters"):
                params = final_results.get("parameters")
                if isinstance(params, list):
                    self.logger.info(
                        f"[SPEED_TEST_DEBUG] Parameters is list with {len(params)} items"
                    )
                    if params:
                        self.logger.info(
                            f"[SPEED_TEST_DEBUG] First parameter: {params[0].keys() if isinstance(params[0], dict) else 'not dict'}"
                        )
                elif isinstance(params, dict):
                    self.logger.info(
                        f"[SPEED_TEST_DEBUG] Parameters is dict with keys: {list(params.keys())}"
                    )

            # Apply hierarchical reconstruction if needed
            if final_results and "parameters" in final_results:
                params = final_results.get("parameters", {})

                # Check if reconstruction is needed
                needs_reconstruction = self._needs_hierarchical_reconstruction(params)

                if needs_reconstruction:
                    self.logger.info(
                        "🚀 [SPEED_TEST] Applying hierarchical reconstruction"
                    )
                    final_results = self._apply_hierarchical_reconstruction(
                        final_results, vtc_entry
                    )

            # Format result using ATAResultSchema
            return self._format_result(final_results, vtc_entry, context)

        except Exception as e:
            self.logger.error(
                f"Speed test pipeline execution failed: {e}", exc_info=True
            )
            return None

    def _needs_hierarchical_reconstruction(self, params: Any) -> bool:
        """Check if parameters need hierarchical reconstruction."""
        if isinstance(params, dict):
            # Check for metrics_result with hierarchy flag
            if "data" in params and isinstance(params["data"], dict):
                return params["data"].get("has_hierarchy", False)

        if isinstance(params, list) and params:
            # Direct list of parameters - check for hierarchical indicators
            first_item = params[0]
            return (
                "metric_path" in first_item
                or "hierarchy_level" in first_item
                or "levelone" in first_item
                or any(
                    proto in str(first_item.get("marker", "")).lower()
                    for proto in ["ipv4", "ipv6"]
                )
            )
        return False

    def _apply_hierarchical_reconstruction(
        self, analysis_results: Dict[str, Any], vtc_entry: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Apply hierarchical reconstruction to analysis results."""
        try:
            # Use the speed_test hierarchical reconstructor
            params = analysis_results.get("parameters", [])

            if isinstance(params, list):
                # Already flat parameters - reconstruct hierarchy matching web_config format
                # Log input parameters
                if params:
                    self.logger.info(
                        f"[SPEED_TEST_COORDINATOR] Reconstructing from {len(params)} flat parameters"
                    )
                    if (
                        params[0].get("base_affected_count", 0) > 0
                        or params[0].get("compare_affected_count", 0) > 0
                    ):
                        self.logger.info(
                            f"[SPEED_TEST_COORDINATOR] First param has counts: base={params[0].get('base_affected_count')}, compare={params[0].get('compare_affected_count')}"
                        )
                # Reconstruct returns Download/Upload structure matching daily_metrics format exactly
                reconstructed = self.reconstructor.reconstruct_from_flat_parameters(
                    params
                )
                self.logger.info(
                    f"[SPEED_TEST_COORDINATOR] Reconstruction result keys: {reconstructed.keys() if isinstance(reconstructed, dict) else 'not dict'}"
                )
                if isinstance(reconstructed, dict):
                    self.logger.info(
                        f"[SPEED_TEST_COORDINATOR] Has Download: {'Download' in reconstructed}, Has Upload: {'Upload' in reconstructed}"
                    )
                analysis_results["parameters"] = reconstructed
                analysis_results["has_hierarchical_structure"] = True
            elif isinstance(params, dict) and "data" in params:
                # Handle metrics_result format
                data = params["data"]
                if isinstance(data, dict) and data.get("has_hierarchy"):
                    # Transform input hierarchy to output hierarchy
                    transformed = self.reconstructor.transform_input_hierarchy(data)
                    analysis_results["parameters"] = transformed
                    analysis_results["has_hierarchical_structure"] = True

            return analysis_results

        except Exception as e:
            self.logger.error(f"Error applying hierarchical reconstruction: {e}")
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
                "feature": "speed_test",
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
                "[SPEED_TEST] Skipping no-data result due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get("_id", "unknown")),
                    "run_id": vtc_entry.get("run_id"),
                },
            )
            return None

        result["status"] = "no_data"
        result["message"] = "No speed_test data found for analysis"

        return result

    def _format_result(
        self,
        analysis_results: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Format speed_test results using ATAResultSchema."""
        try:
            # Extract parameters
            parameters = analysis_results.get("parameters", {})

            # Build parameters object
            if isinstance(parameters, dict) and parameters:
                # Check if this is already in the new format (from reconstruction)
                if "Download" in parameters or "Upload" in parameters:
                    # Already reconstructed - use directly without speed_test wrapper
                    self.logger.info(
                        "[SPEED_TEST_COORDINATOR] Parameters already in Download/Upload format"
                    )
                    # Use parameters directly (no speed_test wrapper needed)
                    parameters_obj = parameters
                    self.logger.info(
                        f"[SPEED_TEST_COORDINATOR] Using parameters directly with keys: {parameters_obj.keys()}"
                    )
                else:
                    # Use parameters directly if already structured
                    parameters_obj = parameters
            elif isinstance(parameters, list) and parameters:
                # Speed test returns flat list from decision engine
                # Need to build hierarchical structure matching web_config format
                self.logger.info(
                    f"[SPEED_TEST_COORDINATOR] Building hierarchy from {len(parameters)} parameters"
                )
                if (
                    parameters[0].get("base_affected_count", 0) > 0
                    or parameters[0].get("compare_affected_count", 0) > 0
                ):
                    self.logger.info(
                        f"[SPEED_TEST_COORDINATOR] First param affected counts: base={parameters[0].get('base_affected_count')}, compare={parameters[0].get('compare_affected_count')}"
                    )
                # Reconstruct returns Download/Upload structure matching daily_metrics format exactly
                reconstructed = self.reconstructor.reconstruct_from_flat_parameters(
                    parameters
                )
                # Use reconstructed parameters directly (no speed_test wrapper)
                parameters_obj = reconstructed
            else:
                # Fallback: Use ATAResultSchema for proper formatting
                params_data = analysis_results.get("data", [])
                if not params_data:
                    # If no data key, use parameters directly as params_data
                    params_data = parameters if isinstance(parameters, list) else []
                parameters_obj = ATAResultSchema.build_parameters(
                    params_data, feature_name="speed_test"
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
            xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

            self.logger.debug(
                f"[XCONF_GROUP_FIX] Using base_penetration: {base_penetration} → {xconf_group}"
            )

            # Add comparison_type if not present (matching web_config format)
            if "comparison_type" not in vtc_entry:
                # Create comparison type from penetrations
                base_pen_normalized = (
                    resolve_xconf_group_from_vtc(vtc_entry).upper()
                    if base_penetration
                    else "UNKNOWN"
                )
                current_pen_normalized = (
                    normalize_penetration(current_penetration).upper()
                    if current_penetration
                    else "UNKNOWN"
                )
                vtc_entry["comparison_type"] = (
                    f"{base_pen_normalized}_{current_pen_normalized}"
                )

            # Create result document
            self.logger.info(
                f"[SPEED_TEST_COORDINATOR_DEBUG] Before ATAResultSchema: parameters_obj keys: {parameters_obj.keys() if isinstance(parameters_obj, dict) else 'not dict'}"
            )
            result = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc={
                    "feature": "speed_test",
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
                    "[SPEED_TEST] Skipping result document because schema filtering removed all parameters",
                    extra={
                        "vtc_id": str(vtc_entry.get("_id", "unknown")),
                        "run_id": vtc_entry.get("run_id"),
                    },
                )
                return None

            self.logger.info(
                f"[SPEED_TEST_COORDINATOR_DEBUG] After ATAResultSchema: result['parameters'] keys: {result.get('parameters', {}).keys() if isinstance(result.get('parameters'), dict) else 'not dict'}"
            )
            if "parameters" in result:
                params = result["parameters"]
                if isinstance(params, dict):
                    self.logger.info(
                        f"[SPEED_TEST_COORDINATOR_DEBUG] Final parameters keys: {params.keys()}"
                    )
                    if "Download" in params or "Upload" in params:
                        self.logger.info(
                            f"[SPEED_TEST_COORDINATOR_DEBUG] Parameters have Download/Upload structure (correct format)"
                        )

            # Do NOT add overall decision at document root level (matching web_config format)
            # Decision should only be at parameter levels within the hierarchy

            # Add compare_date field - handle both string and datetime formats
            if compare_date:
                if isinstance(compare_date, str):
                    # Parse string to datetime for MongoDB storage
                    from datetime import datetime

                    result["compare_date"] = datetime.strptime(compare_date, "%Y-%m-%d")
                else:
                    result["compare_date"] = compare_date
            else:
                # Fallback to metrics_date if compare_date not available
                result["compare_date"] = result.get("metrics_date")

            # Preserve decision engine metadata for downstream consumers/tests
            if isinstance(analysis_results, dict):
                if "metadata" in analysis_results:
                    result["metadata"] = analysis_results["metadata"]
                if "decision" in analysis_results:
                    result["decision"] = analysis_results["decision"]

            return result

        except Exception as e:
            self.logger.error(f"Error formatting speed_test result: {e}", exc_info=True)
            return None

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

        self.logger.info(
            f"🚀 [SPEED_TEST] Starting to process {len(vtc_entries)} VTC entries"
        )

        for i, vtc_entry in enumerate(vtc_entries, 1):
            self.logger.info(f"Processing VTC {i}/{len(vtc_entries)}")
            result = self._process_single_vtc_entry(vtc_entry, parameters)
            if result:
                results.append(result)
            else:
                self.logger.warning(f"Failed to process VTC entry {i}")

        self.logger.info(
            f"🚀 [SPEED_TEST] Processed {len(results)} of {len(vtc_entries)} VTC entries successfully"
        )
        return results
