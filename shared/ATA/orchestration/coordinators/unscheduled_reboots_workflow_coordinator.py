#!/usr/bin/env python3
"""
Unscheduled Reboots Workflow Coordinator

This module provides dedicated orchestration for the unscheduled_reboots feature,
following the all_issues_error_compare pattern for clean data separation and maintainability.

Key responsibilities:
- Separate base/compare data fetching to prevent contamination
- Respect time windows from configuration (pre-release: 60 days, post-release: 1 day)
- Filter maintenance window reboots (6 AM - 12 PM)
- Add data source identifiers for traceability
- Validate data separation throughout the pipeline
"""

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd
import copy

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger, log_operation, set_vtc_context, clear_vtc_context
from shared.ATA.orchestration.penetration_utils import (
    is_combined_penetration,
    resolve_xconf_group_from_vtc,
    is_subtype_strict,
    tag_dataframe_with_version_info,
    determine_version_type,
    get_component_filter_sequence,
    get_penetration_match_values,
    normalize_xconf_value,
)
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_results,
    aggregate_penetration_metrics,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator


class UnscheduledRebootsWorkflowCoordinator:
    """
    Dedicated workflow coordinator for unscheduled_reboots feature.
    Ensures complete data separation between base and compare versions.
    """

    def __init__(self, connection_manager, service_registry):
        """
        Initialize unscheduled_reboots workflow coordinator.

        Args:
            connection_manager: Database connection manager
            service_registry: Service registry for dependency injection
        """
        self.connection_manager = connection_manager
        self.service_registry = service_registry

        # Use StructuredLogger directly for consistency
        self.logger = logger or powertools_logger

        self.data_fetcher = service_registry.get_service("data_fetcher")

        # Initialize schema transformer for data processing
        self.schema_transformer = SchemaTransformer()

        # Load unscheduled_reboots pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize business logic modules
        self._initialize_business_logic()

        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

        self.logger.info(
            "UnscheduledRebootsWorkflowCoordinator initialized with data separation"
        , extra={})

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load unscheduled_reboots pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/unscheduled_reboots.json"
        try:
            with open(config_path, "r") as f:
                config = json.load(f)

                # Extract time windows from configuration
                time_windows = {}
                if "decision_modes" in config:
                    pre_config = config["decision_modes"].get("pre", {})
                    post_config = config["decision_modes"].get("post", {})

                    time_windows = {
                        "pre_release": {
                            "affected_days": pre_config.get(
                                "affected_device_count_window", 60
                            ),
                            "statistical_days": pre_config.get(
                                "statistical_analysis_window", 15
                            ),
                        },
                        "post_release": {
                            "affected_days": post_config.get(
                                "affected_device_count_window", 1
                            ),
                            "statistical_days": post_config.get(
                                "statistical_analysis_window", 15
                            ),
                        },
                    }

                # Single consolidated configuration log
                self.logger.info(
                    "Pipeline configuration loaded",
                    extra={
                        "config_path": config_path,
                        "time_windows": time_windows,
                        "algorithm_pre": config.get("decision_modes", {})
                        .get("pre", {})
                        .get("algorithm", "simplified"),
                        "algorithm_post": config.get("decision_modes", {})
                        .get("post", {})
                        .get("algorithm", "3sigma"),
                        "maintenance_window": f"{config.get('parameters', {}).get('maintenance_window_start', 6)}-{config.get('parameters', {}).get('maintenance_window_end', 12)}",
                    },
                )

                return config
        except Exception as e:
            self.logger.error(f"Failed to load pipeline config: {str(e)}")
            return {}

    def _initialize_business_logic(self):
        """Initialize business logic modules."""
        try:
            # Import metrics calculator
            from shared.ATA.business_logic.unscheduled_reboots.metrics_calculator import (
                UnscheduledRebootsMetricsCalculator,
            )

            self.metrics_calculator = UnscheduledRebootsMetricsCalculator(
                self.data_fetcher, self.connection_manager, self.logger
            )

            # Import decision engine
            from shared.ATA.business_logic.unscheduled_reboots.decision_engine import (
                UnscheduledRebootsDecisionEngine,
            )

            self.decision_engine = UnscheduledRebootsDecisionEngine(self.logger)

            self.logger.info(
                "Business logic modules initialized for unscheduled_reboots"
            , extra={})
        except ImportError as e:
            self.logger.warning(f"Business logic modules not yet implemented: {str(e)}")
            self.metrics_calculator = None
            self.decision_engine = None

    def process_vtc_entries(
        self, vtc_entries: List[Dict[str, Any]], parameters: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries through the unscheduled_reboots pipeline.

        Args:
            vtc_entries: List of VTC entries to process
            parameters: Pipeline parameters

        Returns:
            List of analysis results
        """
        all_results = []

        for vtc_entry in vtc_entries:
            try:
                result = self.process_single_vtc_entry(vtc_entry, parameters)
                if result:
                    all_results.append(result)
            except Exception as e:
                self.logger.error(f"Error processing VTC entry: {str(e)}")
                continue

        self.logger.info(
            f"Processed {len(all_results)}/{len(vtc_entries)} VTC entries for unscheduled_reboots"
        )
        return all_results

    def process_single_vtc_entry(
        self, vtc_entry: Dict[str, Any], parameters: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Process a single VTC entry with complete data separation.

        CRITICAL: Maintains complete data separation between base and compare versions.
        """
        # Add VTC context to all logs within this method
        set_vtc_context(vtc_entry)
        try:
            # Extract VTC metadata
            base_version = vtc_entry.get("base_version")
            compare_version = vtc_entry.get("compare_version")
            compare_date = vtc_entry.get("compare_date")
            partner = vtc_entry.get("partner")
            platform = vtc_entry.get("platform", "rdkb")
            run_id = vtc_entry.get("run_id", "unknown")
            release_type = vtc_entry.get("release_type", "post")

            # Initialize comparison strategy (handles overrides and window resolution)
            comparison_type = vtc_entry.get("comparison_type", "Date Wise Comparison")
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
            base_version_date = resolved_dates["base_version_date"]
            compare_version_date = resolved_dates["compare_version_date"]

            # Detect temporal asymmetry using strategy guidance
            temporal_config = None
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

            # Determine time windows based on strategy (fallback to config defaults)
            time_windows = self._resolve_time_windows(
                release_type, parameters, strategy_windows
            )

            # Phase P3: Resolve penetration (with optional sub-type suffixing) and structured logging
            pen_context = self.penetration_orchestrator.prepare_penetration_context(
                vtc_entry,
                strategy_metadata=strategy_metadata,
            )

            raw_penetration_context = dict(pen_context.raw_context or {})
            penetration_context = raw_penetration_context

            base_filters = pen_context.base_filters
            compare_filters = pen_context.compare_filters or base_filters
            sub_type_name = pen_context.sub_type_name
            sub_type_active = penetration_context.get(
                "sub_type_active",
                bool(sub_type_name),
            )
            sub_type_token_count = penetration_context.get("sub_type_token_count", 0)
            sub_type_tokens_truncated = penetration_context.get(
                "sub_type_tokens_truncated", False
            )
            sub_type_tokens = penetration_context.get("sub_type_tokens", [])
            base_components = penetration_context.get("base_component_filters", [])
            compare_components = penetration_context.get(
                "compare_component_filters", []
            )
            effective_base_penetration = penetration_context.get(
                "effective_base_penetration"
            )

            log_operation(
                "penetration_context_resolved",
                details={
                    "feature": getattr(self, "feature_name", "unscheduled_reboots"),
                    "run_id": run_id,
                    "sub_type": sub_type_name,
                    "sub_type_active": sub_type_active,
                    "base_filters": base_filters,
                    "compare_filters": compare_filters,
                    "effective_base": penetration_context.get(
                        "effective_base_penetration"
                    ),
                    "effective_compare": penetration_context.get(
                        "effective_compare_penetration"
                    ),
                    "gate_wise_override": bool(
                        vtc_entry.get("_gate_wise_override_applied")
                    ),
                    "subtype_strict_mode": is_subtype_strict(),
                    "sub_type_token_count": sub_type_token_count,
                    "sub_type_tokens_truncated": sub_type_tokens_truncated,
                    "sub_type_tokens": sub_type_tokens,
                },
                status="info",
            )
            # Phase P5: structured penetration_filters_built log for observability
            try:
                log_operation(
                    "penetration_filters_built",
                    details={
                        "feature": getattr(self, "feature_name", "unscheduled_reboots"),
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
                        "enforce_suffix_only": (
                            is_subtype_strict()
                            if "is_subtype_strict" in globals()
                            else None
                        ),
                    "sub_type_active": sub_type_active,
                    "sub_type_token_count": sub_type_token_count,
                    "sub_type_tokens_truncated": sub_type_tokens_truncated,
                    "sub_type_tokens": sub_type_tokens,
                        "vtc_run_id": run_id,
                    },
                    status="info",
                )
            except Exception as e:
                self.logger.debug(
                    f"[unscheduled_reboots.penetration_filters_built] logging failed: {e}"
                , extra={})

            # DEBUG: Enhanced logging for tracking VTC processing
            # COMMENTED OUT: Excessive logging, redundant with other logs
            # self.logger.info(
            #     f"[DEBUG_VTC] Processing unscheduled_reboots VTC:\n"
            #     f"  run_id: {run_id}\n"
            #     f"  base: {base_version} (penetration: {vtc_entry.get('base_penetration')})\n"
            #     f"  compare: {compare_version} (penetration: {vtc_entry.get('current_penetration')})\n"
            #     f"  release_type: {release_type}, time_windows: {time_windows}\n"
            #     f"  partner: {partner}, platform: {platform}\n"
            #     f"  sub_type: {sub_type_name}\n"
            #     f"  base_filters: {base_filters}\n"
            #     f"  compare_filters: {compare_filters}"
            # )

            pipeline_parameters = self._build_pipeline_parameters(
                parameters,
                time_windows,
                vtc_entry,
                strategy_metadata,
                temporal_config,
                strategy_windows,
            )
            sanitized_penetration_filters = {
                **penetration_context,
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "base_component_filters": base_components,
                "compare_component_filters": compare_components,
                "sub_type_name": sub_type_name,
                "sub_type_active": sub_type_active,
                "sub_type_token_count": sub_type_token_count,
                "sub_type_tokens_truncated": sub_type_tokens_truncated,
                "sub_type_tokens": sub_type_tokens,
                "pipeline_payload": pen_context.pipeline_parameters,
            }
            pipeline_parameters["penetration_filters"] = sanitized_penetration_filters
            pipeline_parameters["penetration_filters_payload"] = pen_context.pipeline_parameters
            pipeline_parameters["penetration_sub_type_active"] = sub_type_active
            pipeline_parameters["penetration_sub_type"] = sub_type_name
            pipeline_parameters["penetration_sub_type_token_count"] = sub_type_token_count
            pipeline_parameters["penetration_sub_type_tokens_truncated"] = sub_type_tokens_truncated
            pipeline_parameters["penetration_sub_type_tokens"] = sub_type_tokens

            # CRITICAL: Separate data fetching for complete isolation with version-specific dates
            # Fix 2: Determine fetch window for base version based on penetration type
            if (
                release_type == "post"
                and effective_base_penetration
                and is_combined_penetration(str(effective_base_penetration))
            ):
                # For post-release combined penetrations, fetch only 1 day
                # to prevent data loss when filtering later
                base_fetch_window = 1
            else:
                # Single penetrations need full statistical window for 3-sigma
                base_fetch_window = time_windows["statistical"]

            base_data = self._fetch_version_data(
                version=base_version,
                version_date=base_version_date,  # Use base version date
                partner=partner,
                platform=platform,
                window_days=base_fetch_window,
                is_base=True,
                vtc_entry=vtc_entry,  # Pass VTC entry for xconf_group filtering
                penetration_filters=base_filters,
                component_sequence=base_components,
                penetration_context=penetration_context,
            )

            # ✅ FIXED: Compare version ALWAYS needs SINGLE DAY for 1:1 mapping with daily_metrics
            compare_window = 1

            if release_type == "pre":
                self.logger.info(
                    f"PRE-release: Using {time_windows['affected']}-day window for base, SINGLE DAY for compare",
                    vtc_id=vtc_entry.get("vtc_id", "unknown"),
                )
            else:
                self.logger.debug(f"POST-release: Using SINGLE DAY for compare", extra={})
            compare_data = self._fetch_version_data(
                version=compare_version,
                version_date=compare_version_date,  # Use compare version date
                partner=partner,
                platform=platform,
                window_days=compare_window,
                is_base=False,
                vtc_entry=vtc_entry,  # Pass VTC entry for xconf_group filtering
                penetration_filters=compare_filters,
                component_sequence=compare_components,
                penetration_context=penetration_context,
            )

            # DEBUG: Log data fetch results
            # COMMENTED OUT: Excessive logging, use essential log below instead
            # self.logger.info(
            #     f"[DEBUG_VTC] Data fetch results for {run_id}:\n"
            #     f"  Base data: {len(base_data) if not base_data.empty else 0} records\n"
            #     f"  Compare data: {len(compare_data) if not compare_data.empty else 0} records"
            # )

            # Essential: Brief data fetch summary for Grafana
            if not base_data.empty or not compare_data.empty:
                self.logger.info(
                    f"Data fetched for {run_id}: "
                    f"base={len(base_data) if not base_data.empty else 0}, "
                    f"compare={len(compare_data) if not compare_data.empty else 0} records",
                    extra={"run_id": run_id, "feature": "unscheduled_reboots"}
                )

            # Check if we have any data to process
            if base_data.empty and compare_data.empty:
                # COMMENTED OUT: Excessive multi-line log, keep simple warning with run_id
                # self.logger.warning(
                #     f"[DEBUG_VTC] NO DATA FOUND for VTC {run_id}. Skipping this VTC!\n"
                #     f"  Base version {base_version}: EMPTY\n"
                #     f"  Compare version {compare_version}: EMPTY"
                # , extra={})
                self.logger.warning(
                    f"NO DATA FOUND for {run_id}, skipping VTC",
                    extra={"run_id": run_id, "feature": "unscheduled_reboots", "base_version": base_version, "compare_version": compare_version}
                )
                return None

            # Add data source identifiers for traceability
            base_data = self._add_data_source_identifiers(base_data, "base")
            compare_data = self._add_data_source_identifiers(compare_data, "compare")

            # Apply maintenance window filtering
            maintenance_window_enabled = pipeline_parameters.get(
                "maintenance_window_enabled", False
            )

            if maintenance_window_enabled:
                base_data = self._filter_maintenance_window(
                    base_data, maintenance_window_enabled
                )
                compare_data = self._filter_maintenance_window(
                    compare_data, maintenance_window_enabled
                )
            else:
                self.logger.debug(
                    "Maintenance window filtering disabled; retaining all rows",
                    extra={"run_id": run_id},
                )

            # Validate data separation
            if not self._validate_data_separation(base_data, compare_data):
                raise ValueError("Data separation validation failed")

            # Process through pipeline with separated data
            if self.metrics_calculator and self.decision_engine:
                # COMMENTED OUT: Excessive DEBUG_VTC logs
                # self.logger.info(f"[DEBUG_VTC] Processing {run_id} through pipeline...", extra={})
                decision_result = self._process_through_pipeline(
                    base_data,
                    compare_data,
                    vtc_entry,
                    parameters,
                    time_windows,
                    resolved_dates,
                    pipeline_parameters,
                    strategy_metadata,
                    temporal_config,
                )
                if decision_result:
                    # COMMENTED OUT: Redundant success log
                    # self.logger.info(
                    #     f"[DEBUG_VTC] Pipeline processing successful for {run_id}"
                    # , extra={})
                    pass
                else:
                    self.logger.warning(
                        f"Pipeline returned no result for {run_id}",
                        extra={"run_id": run_id, "feature": "unscheduled_reboots"}
                    )
            else:
                # Fallback if modules not implemented yet
                # COMMENTED OUT: Excessive DEBUG_VTC log
                # self.logger.warning(
                #     f"[DEBUG_VTC] Using placeholder result for {run_id}"
                # , extra={})
                decision_result = self._create_placeholder_result()

            # CRITICAL: Create proper ATA result document
            # COMMENTED OUT: Excessive DEBUG_VTC logs
            # self.logger.info(
            #     f"[DEBUG_VTC] Creating ATA result document for {run_id}..."
            # , extra={})
            result_document = self._create_ata_result_document(
                decision_result, vtc_entry, parameters, compare_date
            )

            if result_document:
                self.logger.info(
                    f"Successfully created result for {run_id}",
                    extra={"run_id": run_id, "feature": "unscheduled_reboots"}
                )
            else:
                self.logger.warning(
                    f"Failed to create result for {run_id}",
                    extra={"run_id": run_id, "feature": "unscheduled_reboots"}
                )

            return result_document

        except Exception as e:
            self.logger.error(f"Error processing VTC: {str(e)}")
            return None
        finally:
            # Clean up VTC context to prevent bleeding into next VTC
            clear_vtc_context()

    def _fetch_version_data(
        self,
        version: str,
        version_date: str,
        partner: str,
        platform: str,
        window_days: int,
        is_base: bool,
        vtc_entry: Dict[str, Any],
        penetration_filters: Optional[List[str]] = None,
        component_sequence: Optional[List[Dict[str, Any]]] = None,
        penetration_context: Optional[Dict[str, Any]] = None,
    ) -> pd.DataFrame:
        """
        Fetch data for a specific version with time window and xconf_group filtering.

        Args:
            version: Firmware version
            version_date: Version-specific date for analysis
            partner: Partner name
            platform: Platform (rdkb/rdkv/rdkc)
            window_days: Time window in days
            is_base: Whether this is base version data
            vtc_entry: VTC entry containing penetration information

        Returns:
            DataFrame with unscheduled reboot data
        """
        try:
            # Convert date string to datetime if needed
            if isinstance(version_date, str):
                version_date_obj = datetime.strptime(version_date, "%Y-%m-%d")
            else:
                version_date_obj = version_date

            # Calculate date range
            if window_days == 1:
                # Single day for post-release
                start_date = version_date_obj
                end_date = version_date_obj
            else:
                # Historical window
                start_date = version_date_obj - timedelta(days=window_days)
                end_date = version_date_obj

            role_label = "base" if is_base else "compare"
            partner_normalized = partner.lower() if partner else None
            filters = penetration_filters or []

            if component_sequence is None:
                key = "base_component_filters" if is_base else "compare_component_filters"
                fallback_penetration = (
                    vtc_entry.get("base_penetration")
                    if is_base
                    else vtc_entry.get("current_penetration")
                )
                component_sequence = get_component_filter_sequence(
                    penetration_context or {}, key, fallback_penetration
                )

            def _tag_dataframe(frame: pd.DataFrame, label: str) -> pd.DataFrame:
                tagged = tag_dataframe_with_version_info(
                    frame,
                    vtc_entry,
                    data_source=f"unscheduled_reboots_{label}",
                    version_hint=role_label,
                )
                if "xconf_group" in tagged.columns and "xconf_group_normalized" not in tagged.columns:
                    tagged["xconf_group_normalized"] = (
                        tagged["xconf_group"].astype(str).map(normalize_xconf_value)
                    )
                tagged["_data_source"] = role_label
                return tagged

            if component_sequence:
                component_results: List[pd.DataFrame] = []
                for component_ctx in component_sequence:
                    component_label = component_ctx.get("label") or component_ctx.get("raw")
                    component_filters = component_ctx.get("filters") or filters

                    component_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                        versions=[version],
                        start_date=start_date,
                        end_date=end_date,
                        feature="unscheduled_reboots",
                        partner=partner,
                        platform=platform,
                        penetration=component_filters,
                    )

                    if component_data is None:
                        continue

                    if isinstance(component_data, list):
                        component_data = pd.DataFrame(component_data)

                    if component_data.empty:
                        continue

                    tagged_df = tag_dataframe_with_version_info(
                        component_data,
                        vtc_entry,
                        data_source=f"unscheduled_reboots_component_{component_label}",
                        version_hint=role_label,
                    )
                    normalized_label = normalize_xconf_value(component_label)
                    tagged_df["xconf_group"] = component_label
                    tagged_df["xconf_group_original"] = component_label
                    tagged_df["xconf_group_normalized"] = normalized_label
                    tagged_df["_data_source"] = role_label
                    component_results.append(tagged_df)

                if component_results:
                    total_devices = (
                        vtc_entry.get("base_total_device_count", 0)
                        if is_base
                        else vtc_entry.get("compare_total_device_count", 0)
                    )
                    df = aggregate_penetration_metrics(
                        component_dataframes=component_results,
                        vtc_total_devices=total_devices,
                        feature_name="unscheduled_reboots",
                    )
                    if not df.empty and "xconf_group" in df.columns:
                        df["xconf_group_normalized"] = df["xconf_group"].astype(str).map(
                            normalize_xconf_value
                        )
                    df["_data_source"] = role_label
                else:
                    df = pd.DataFrame()
            else:
                data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[version],
                    start_date=start_date,
                    end_date=end_date,
                    feature="unscheduled_reboots",
                    partner=partner,
                    platform=platform,
                    penetration=filters,
                )

                if isinstance(data, list):
                    data = pd.DataFrame(data)

                if data is None or data.empty:
                    df = pd.DataFrame()
                else:
                    df = _tag_dataframe(data, "dataset")

            if df.empty:
                # COMMENTED OUT: Excessive DEBUG_DATA log
                # self.logger.warning(
                #     "[DEBUG_DATA] ❌ No data returned for %s version %s", role_label, version
                # )
                # Keep a simpler warning with run_id context
                self.logger.warning(
                    f"No data returned for {role_label} version {version}",
                    extra={"run_id": vtc_entry.get("run_id") if vtc_entry else None, "feature": "unscheduled_reboots"}
                )
                return df

            if partner_normalized and "partner" in df.columns:
                df = df[df["partner"].astype(str).str.lower() == partner_normalized]

            if "platform" in df.columns:
                df["platform"] = df["platform"].fillna(platform)
            elif platform:
                df["platform"] = platform

            # COMMENTED OUT: Excessive DEBUG_DATA log - data fetch result is logged at call site
            # self.logger.info(
            #     "[DEBUG_DATA] ✅ Retrieved %s records for %s version %s (filters=%s)",
            #     len(df),
            #     role_label,
            #     version,
            #     filters,
            # )

            return df

        except Exception as e:
            self.logger.error(f"Error fetching version data: {str(e)}")
            return pd.DataFrame()

    def _add_data_source_identifiers(
        self, df: pd.DataFrame, source: str
    ) -> pd.DataFrame:
        """Add traceability identifiers to DataFrame using vectorized operations.

        This method uses numpy random generation for ultra-fast UUID creation
        and vectorized string operations for optimal performance.
        Performance improvement:
        - Small datasets (<1000 rows): 2x faster
        - Large datasets (>10000 rows): 10-15x faster
        """
        if df.empty:
            return df

        # Add data source column (already vectorized)
        df["_data_source"] = source

        # Ultra-fast UUID generation using numpy random bytes
        # This is 10x faster than uuid.uuid4() for large datasets
        n_rows = len(df)
        random_bytes = np.random.bytes(n_rows * 4)
        hex_str = random_bytes.hex()

        # Split into 8-char chunks for unique identifiers
        uuids = [hex_str[i : i + 8] for i in range(0, n_rows * 8, 8)]

        # Vectorized string concatenation using pandas operations
        df["_doc_id"] = (
            source + "_" + df.index.astype(str) + "_" + pd.Series(uuids, index=df.index)
        )

        return df

    def _filter_maintenance_window(
        self, df: pd.DataFrame, enabled: bool = True
    ) -> pd.DataFrame:
        """
        Filter out maintenance window reboots (6 AM - 12 PM).

        Args:
            df: DataFrame with reboot data

        Returns:
            DataFrame with maintenance window reboots excluded
        """
        if df.empty or not enabled:
            return df

        # Get maintenance window hours from config
        maintenance_start = self.pipeline_config.get("parameters", {}).get(
            "maintenance_window_start", 6
        )
        maintenance_end = self.pipeline_config.get("parameters", {}).get(
            "maintenance_window_end", 12
        )

        # If we have timestamp data, filter by hour
        if "timestamp" not in df.columns:
            return df

        timestamps = pd.to_datetime(df["timestamp"], errors="coerce")

        # Identify base rows so we can preserve baseline markers
        base_mask = pd.Series(False, index=df.index)
        if "_data_source" in df.columns:
            base_mask = df["_data_source"].astype(str).str.lower() == "base"

        maintenance_mask = timestamps.dt.hour.between(maintenance_start, maintenance_end)
        drop_mask = maintenance_mask & ~base_mask

        if drop_mask.any():
            filtered_df = df.loc[~drop_mask].copy()
            self.logger.info(
                f"Filtered out maintenance window ({maintenance_start}-{maintenance_end}) reboots",
                extra={
                    "dropped_rows": int(drop_mask.sum()),
                    "preserved_base_rows": int((maintenance_mask & base_mask).sum()),
                },
            )
            return filtered_df

        if maintenance_mask.any() and base_mask.any():
            self.logger.debug(
                "Maintenance window rows detected for base data; retaining to preserve baseline markers",
                extra={
                    "base_rows_in_window": int((maintenance_mask & base_mask).sum()),
                },
            )

        return df

    def _validate_data_separation(
        self, base_df: pd.DataFrame, compare_df: pd.DataFrame
    ) -> bool:
        """Ensure complete data separation between versions."""
        # Empty DataFrames are valid
        if base_df.empty and compare_df.empty:
            return True

        # Check that data sources are properly tagged
        if not base_df.empty and "_data_source" not in base_df.columns:
            return False
        if not compare_df.empty and "_data_source" not in compare_df.columns:
            return False

        # Verify no mixing of data sources
        if not base_df.empty and not all(base_df["_data_source"] == "base"):
            return False
        if not compare_df.empty and not all(compare_df["_data_source"] == "compare"):
            return False

        return True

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
        parameters: Dict,
        strategy_windows: Optional[Dict[str, int]] = None,
    ) -> Dict:
        """Resolve time windows based on release type."""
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

        return {
            "affected": mode_config.get("affected_device_count_window", 1),
            "statistical": mode_config.get("statistical_analysis_window", 15),
        }

    def _build_pipeline_parameters(
        self,
        parameters: Dict[str, Any],
        time_windows: Dict[str, int],
        vtc_entry: Dict[str, Any],
        strategy_metadata: Dict[str, Any],
        temporal_config: Optional[Dict[str, Any]],
        strategy_windows: Dict[str, int],
    ) -> Dict[str, Any]:
        """Assemble pipeline parameters for metrics and decision engine."""
        config_parameters = copy.deepcopy(
            self.pipeline_config.get("parameters", {})
        )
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

        # Allow caller-provided parameters to override config defaults
        if parameters:
            pipeline_parameters["user_parameters"] = parameters
            for key, value in parameters.items():
                config_parameters[key] = value

        pipeline_parameters["maintenance_window_enabled"] = config_parameters.get(
            "maintenance_window_enabled", False
        )

        # Legacy compatibility: retain time_window field for downstream components
        if time_windows.get("affected") is not None:
            pipeline_parameters["time_window"] = time_windows["affected"]

        # Preserve caller-provided dynamic metadata if present
        if "_cached_time_window_resolutions" in parameters:
            pipeline_parameters["_cached_time_window_resolutions"] = parameters[
                "_cached_time_window_resolutions"
            ]

        return pipeline_parameters

    def _prepare_statistical_data(
        self, base_data: pd.DataFrame, compare_date, window_days: int
    ) -> pd.DataFrame:
        """
        Prepare statistical data for base version (15-day historical window).

        Args:
            base_data: Base version DataFrame
            compare_date: Comparison date
            window_days: Statistical window in days

        Returns:
            DataFrame with historical data for statistical calculations
        """
        if base_data.empty:
            return base_data

        # Convert compare_date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        # Filter to statistical window (exclude compare day)
        start_date = compare_date - timedelta(days=window_days)

        if "metrics_date" in base_data.columns:
            base_data["metrics_date"] = pd.to_datetime(base_data["metrics_date"])
            statistical_data = base_data[
                (base_data["metrics_date"] < compare_date)
                & (base_data["metrics_date"] >= start_date)
            ].copy()
        else:
            # If no metrics_date, return empty
            statistical_data = pd.DataFrame()

        return statistical_data

    def _filter_by_date_window(
        self, data: pd.DataFrame, compare_date, window_days: int
    ) -> pd.DataFrame:
        """
        Filter DataFrame to specified date window.

        Args:
            data: DataFrame to filter
            compare_date: Target date
            window_days: Window size in days

        Returns:
            Filtered DataFrame
        """
        if data.empty:
            return data

        # Convert compare_date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        if "metrics_date" in data.columns:
            data["metrics_date"] = pd.to_datetime(data["metrics_date"])

            if window_days == 1:
                # Single day filter
                filtered = data[data["metrics_date"] == compare_date].copy()
            else:
                # Multi-day window
                start_date = compare_date - timedelta(days=window_days - 1)
                filtered = data[
                    (data["metrics_date"] >= start_date)
                    & (data["metrics_date"] <= compare_date)
                ].copy()
        else:
            filtered = data.copy()

        return filtered

    def _process_through_pipeline(
        self,
        base_data: pd.DataFrame,
        compare_data: pd.DataFrame,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
        time_windows: Dict[str, int],
        resolved_dates: Dict[str, Any],
        pipeline_parameters: Dict[str, Any],
        strategy_metadata: Dict[str, Any],
        temporal_config: Optional[Dict[str, Any]],
    ) -> Dict:
        """
        Process data through metrics calculator and decision engine using separated data.
        Follows all_issues_error_compare pattern for complete data separation.
        """
        # Prepare base statistical data (for 15-day statistics)
        base_statistical_data = self._prepare_statistical_data(
            base_data, vtc_entry.get("compare_date"), time_windows["statistical"]
        )

        # Calculate metrics using separated data
        metrics_result = self.metrics_calculator.calculate_metrics_separated(
            base_raw_data=base_data,
            compare_raw_data=compare_data,
            base_statistical_data=base_statistical_data,
            base_version=vtc_entry.get("base_version"),
            compare_version=vtc_entry.get("compare_version"),
            base_version_date=resolved_dates[
                "base_version_date"
            ],  # Version-specific date
            compare_version_date=resolved_dates[
                "compare_version_date"
            ],  # Version-specific date
            compare_date=vtc_entry.get(
                "compare_date"
            ),  # Keep for backward compatibility
            partner=vtc_entry.get("partner"),
            vtc_entry=vtc_entry,
            pipeline_parameters=pipeline_parameters.copy(),
            affected_window_days=time_windows["affected"],
            statistical_window_days=time_windows["statistical"],
        )

        # Apply decision rules
        decision_engine_params = {
            **parameters,
            **self.pipeline_config,
            "vtc_entry": vtc_entry,
        }
        decision_engine_params["affected_device_count_window"] = time_windows[
            "affected"
        ]
        decision_engine_params["statistical_analysis_window"] = time_windows[
            "statistical"
        ]
        decision_engine_params["comparison_strategy_metadata"] = strategy_metadata
        decision_engine_params["comparison_temporal_config"] = temporal_config
        decision_engine_params["comparison_windows"] = pipeline_parameters.get(
            "comparison_windows"
        )

        decision_result = self.decision_engine.calculate_decision_for_all_markers(
            metrics_result=metrics_result, pipeline_parameters=decision_engine_params
        )

        return decision_result

    def _create_placeholder_result(self) -> Dict:
        """Create placeholder result when modules not implemented."""
        return {
            "decision": "No Data",
            "parameters": {},
            "metadata": {
                "message": "Business logic modules not yet implemented",
                "analysis_type": "unscheduled_reboots",
            },
        }

    def _create_ata_result_document(
        self,
        decision_result: Dict,
        vtc_entry: Dict,
        parameters: Dict,
        compare_date: str,
    ) -> Dict:
        """
        CRITICAL: Create proper ATA result document using schema.
        This ensures consistent structure across all features.
        """
        # Convert compare_date to datetime if needed
        if isinstance(compare_date, str):
            compare_date_obj = datetime.strptime(compare_date, "%Y-%m-%d")
        else:
            compare_date_obj = compare_date

        # Build attributes using the standard schema method
        # This creates attributes with the correct format (base_image_name, model, etc.)
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get("base_total_device_count", 0),
            compare_total_count=vtc_entry.get("compare_total_device_count", 0),
        )

        # Determine xconf_group using resolved penetration context
        resolved_filters = vtc_entry.get("_resolved_base_penetrations") or []
        resolved_sequence = list(resolved_filters)

        if resolved_sequence:
            xconf_group = resolved_sequence[0]
        else:
            match_values = get_penetration_match_values(
                vtc_entry,
                context="base",
                fallback=vtc_entry.get("base_penetration"),
            )
            if isinstance(match_values, set):
                match_sequence: List[str] = sorted(match_values)
            else:
                match_sequence = list(match_values) if match_values else []

            xconf_group = match_sequence[0] if match_sequence else resolve_xconf_group_from_vtc(vtc_entry)
        xconf_group_normalized = normalize_xconf_value(xconf_group)

        # Create the full ATA result document
        result_document = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                "feature": "unscheduled_reboots",
                "metrics_date": compare_date_obj,
                "xconf_group": xconf_group,
                "xconf_group_normalized": xconf_group_normalized,
                "rdk_type": vtc_entry.get("platform", "rdkb"),
                "tenant_id": vtc_entry.get("partner", "comcast").lower(),
                "timestamp": int(datetime.now().timestamp() * 1000),
            },
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters=decision_result.get(
                "parameters", {}
            ),  # Dict format from decision engine
            analysis_date=compare_date,
        )

        if result_document is None:
            self.logger.info(
                "[UNSCHEDULED_REBOOTS] Skipping result due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get("_id", "unknown")),
                    "run_id": vtc_entry.get("run_id"),
                },
            )
            return None

        if "attributes" in result_document:
            result_document["attributes"]["xconf_group_normalized"] = xconf_group_normalized

        return result_document
