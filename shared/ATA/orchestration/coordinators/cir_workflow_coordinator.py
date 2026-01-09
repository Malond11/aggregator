#!/usr/bin/env python3
"""
CIR (Call-In Rate) Workflow Coordinator

This module provides dedicated orchestration for the CIR feature with full parity
to all_issues_error_compare, including complete data separation and traceability.

Key responsibilities:
- Separate base/compare data fetching to prevent contamination
- Respect time windows from configuration (pre-release: 60 days, post-release: 1 day)
- Add data source identifiers for traceability
- Validate data separation throughout the pipeline
"""

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple, Union

import pandas as pd

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory
from shared.ATA.orchestration.penetration_utils import (
    build_penetration_filter_sets,
    resolve_xconf_group_from_vtc,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from src.utils.logger import log_operation, logger


class CirWorkflowCoordinator:
    """
    Dedicated workflow coordinator for CIR feature.
    Ensures complete data separation between base and compare versions.
    """

    def __init__(self, connection_manager, service_registry):
        """
        Initialize CIR workflow coordinator.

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

        # Load CIR pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize business logic modules
        self._initialize_business_logic()

        self.logger.info(
            "✅ [CIR PARITY] CirWorkflowCoordinator initialized with data separation"
        , extra={})

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load CIR pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/cir.json"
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
                    "✅ [CIR PARITY] Pipeline configuration loaded",
                    extra={
                        "config_path": config_path,
                        "time_windows": time_windows,
                        "algorithm_pre": config.get("decision_modes", {})
                        .get("pre", {})
                        .get("algorithm", "simplified"),
                        "algorithm_post": config.get("decision_modes", {})
                        .get("post", {})
                        .get("algorithm", "3sigma"),
                    },
                )

                return config
        except Exception as e:
            self.logger.error(f"Failed to load CIR pipeline config: {e}", extra={})
            # Return default configuration
            return {
                "decision_modes": {
                    "pre": {
                        "affected_device_count_window": 60,
                        "statistical_analysis_window": 15,
                    },
                    "post": {
                        "affected_device_count_window": 1,
                        "statistical_analysis_window": 15,
                    },
                }
            }

    def _initialize_business_logic(self):
        """Initialize CIR business logic modules."""
        try:
            from shared.ATA.business_logic.cir.decision_engine import CirDecisionEngine
            from shared.ATA.business_logic.cir.metrics_calculator import (
                CirMetricsCalculator,
            )

            self.metrics_calculator = CirMetricsCalculator(logger=self.logger)
            self.decision_engine = CirDecisionEngine(logger=self.logger)

            self.logger.info("✅ [CIR PARITY] Business logic modules initialized", extra={})
        except ImportError as e:
            self.logger.error(f"Failed to import CIR business logic modules: {e}", extra={})
            self.metrics_calculator = None
            self.decision_engine = None

    def execute_workflow(
        self,
        event: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        pipeline_parameters: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        """
        Execute CIR workflow with complete data separation.

        Args:
            event: Lambda event containing analysis parameters
            vtc_entry: VTC entry with version information
            pipeline_parameters: Configuration parameters from pipeline

        Returns:
            Dict with CIR analysis results in ATA schema format
        """
        try:
            parameters = pipeline_parameters or {}
            self.logger.info(
                "✅ [CIR PARITY] Starting CIR workflow with data separation"
            , extra={})

            comparison_type = vtc_entry.get("comparison_type", "Date Wise Comparison")
            release_type = vtc_entry.get("release_type", "post")
            run_id = vtc_entry.get("run_id", str(vtc_entry.get("_id", "unknown")))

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

            compare_date = event.get("compare_date")
            partner = event.get("partner")
            platform = event.get("platform")
            base_version = vtc_entry.get("base_version")
            compare_version = vtc_entry.get("compare_version")

            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
            base_version_date = resolved_dates.get("base_version_date") or compare_date
            compare_version_date = (
                resolved_dates.get("compare_version_date") or compare_date
            )

            temporal_config = None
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

            penetration_context = self._resolve_penetration_filters(
                vtc_entry, strategy_metadata
            )
            base_filters = penetration_context.get("base_filters", [])
            compare_filters = penetration_context.get("compare_filters", [])

            pipeline_parameters["penetration_filters"] = penetration_context
            pipeline_parameters["base_version_date"] = self._to_date_string(
                base_version_date
            )
            pipeline_parameters["compare_version_date"] = self._to_date_string(
                compare_version_date
            )

            self.logger.info(
                "✅ [CIR PARITY] Using windows - affected: %s, statistical: %s",
                time_windows.get("affected"),
                time_windows.get("statistical"),
            )

            # Fetch base version data SEPARATELY
            base_raw_data = self._fetch_base_version_data(
                base_version,
                base_version_date,
                time_windows["affected"],
                partner,
                platform,
                event.get("feature", "cir"),
                penetration_filters=base_filters,
            )

            # Fetch compare version data SEPARATELY
            compare_raw_data = self._fetch_compare_version_data(
                compare_version,
                compare_version_date,
                time_windows["affected"],
                partner,
                platform,
                event.get("feature", "cir"),
                penetration_filters=compare_filters,
            )

            # Fetch base statistical data (15-day window)
            base_statistical_data = self._fetch_base_statistical_data(
                base_version,
                base_version_date,
                time_windows["statistical"],
                partner,
                platform,
                event.get("feature", "cir"),
                penetration_filters=base_filters,
            )

            # Validate data separation
            self._validate_data_separation(base_raw_data, compare_raw_data)

            # Calculate metrics with separated data
            if self.metrics_calculator:
                metrics_result = self.metrics_calculator.calculate_metrics_separated(
                    base_raw_data=base_raw_data,
                    compare_raw_data=compare_raw_data,
                    base_statistical_data=base_statistical_data,
                    base_version=base_version,
                    compare_version=compare_version,
                    base_version_date=base_version_date,
                    compare_version_date=compare_version_date,
                    compare_date=compare_date,
                    partner=partner,
                    vtc_entry=vtc_entry,
                    pipeline_parameters=pipeline_parameters,
                    affected_window_days=time_windows["affected"],
                    statistical_window_days=time_windows["statistical"],
                )
            else:
                self.logger.error("Metrics calculator not initialized", extra={})
                metrics_result = {}

            # Apply decision logic
            if self.decision_engine and metrics_result:
                decision_result = (
                    self.decision_engine.calculate_decision_for_all_markers(
                        metrics_result.get(
                            "markers", metrics_result.get("raw_details", [])
                        ),
                        {
                            "vtc_entry": vtc_entry,
                            "pipeline_parameters": pipeline_parameters,
                            "release_type": release_type,
                        },
                    )
                )
            else:
                decision_result = metrics_result.get("markers", [])

            # Check if we have any markers/parameters to report
            if not decision_result:
                self.logger.info(
                    f"✅ [CIR PARITY] No CIR markers found for {vtc_entry.get('base_version')} vs {vtc_entry.get('compare_version')} - skipping empty result"
                )
                return None  # Return None to indicate no result should be saved

            # Build ATA result document
            ata_result = self._build_ata_result(
                decision_result, vtc_entry, event, metrics_result
            )

            self.logger.info(
                f"✅ [CIR PARITY] Workflow completed with {len(decision_result)} markers processed"
            )
            return ata_result

        except Exception as e:
            self.logger.error(
                f"⚠️ [CIR PARITY] Workflow execution failed: {e}", exc_info=True
            )
            return self._build_error_result(vtc_entry, event, str(e))

    @staticmethod
    def _to_date_string(value: Optional[Union[str, datetime]]) -> Optional[str]:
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
        if strategy_windows:
            affected = strategy_windows.get("affected")
            statistical = strategy_windows.get("statistical")
            if affected is not None and statistical is not None:
                return {"affected": affected, "statistical": statistical}

        decision_modes = self.pipeline_config.get("decision_modes", {})
        mode_config = decision_modes.get(
            release_type, decision_modes.get("default", {})
        )

        affected = mode_config.get(
            "affected_device_count_window", mode_config.get("time_window", 1)
        )
        statistical = mode_config.get(
            "statistical_analysis_window", mode_config.get("time_window", 15)
        )

        return {"affected": affected, "statistical": statistical}

    def _build_pipeline_parameters(
        self,
        parameters: Dict[str, Any],
        time_windows: Dict[str, int],
        vtc_entry: Dict[str, Any],
        strategy_metadata: Dict[str, Any],
        temporal_config: Optional[Dict[str, Any]],
        strategy_windows: Optional[Dict[str, int]],
    ) -> Dict[str, Any]:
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
            "feature": "cir",
        }

        if time_windows.get("affected") is not None:
            pipeline_parameters["time_window"] = time_windows["affected"]

        if "_cached_time_window_resolutions" in parameters:
            pipeline_parameters["_cached_time_window_resolutions"] = parameters[
                "_cached_time_window_resolutions"
            ]

        return pipeline_parameters

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        strategy_metadata: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        context = build_penetration_filter_sets(vtc_entry, strategy_metadata)

        base_filters = context.get("base_filters", []) or []
        compare_filters = context.get("compare_filters", base_filters) or base_filters

        resolved = {
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "effective_base": context.get("effective_base_penetration"),
            "effective_compare": context.get("effective_compare_penetration"),
        }

        self.logger.info(
            "📊 [CIR DEBUG] Penetration filters resolved",
            extra={
                "effective_base": resolved["effective_base"],
                "base_filters": resolved["base_filters"],
                "effective_compare": resolved["effective_compare"],
                "compare_filters": resolved["compare_filters"],
            },
        )

        return resolved

    def _fetch_base_version_data(
        self,
        version: str,
        version_date,
        window_days: int,
        partner: str,
        platform: str,
        feature: str,
        penetration_filters: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """Fetch base version data with source tagging."""
        try:
            # Convert version_date to datetime if it's a string
            if isinstance(version_date, str):
                end_date = pd.to_datetime(version_date)
            elif version_date:
                end_date = version_date
            else:
                end_date = datetime.now()

            # Calculate start date
            start_date = end_date - timedelta(days=window_days)

            # Enhanced logging for debugging
            self.logger.info(
                "📊 [CIR DEBUG] Fetching base version data",
                extra={
                    "version": version,
                    "start_date": str(start_date),
                    "end_date": str(end_date),
                    "window_days": window_days,
                    "partner": partner,
                    "platform": platform,
                    "feature": feature,
                    "penetration_filters": penetration_filters or [],
                },
            )

            # Fetch data using bulk_enhanced for parity with all_issues
            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],  # SINGLE VERSION ONLY - key for data separation
                start_date=start_date,
                end_date=end_date,
                feature=feature,
                partner=partner,
                platform=platform,  # CIR uses platform filter unlike all_issues
                penetration=penetration_filters if penetration_filters else None,
            )

            # Handle different return types from bulk_enhanced
            if isinstance(data, list):
                data = pd.DataFrame(data) if data else pd.DataFrame()
            elif data is None:
                data = pd.DataFrame()
            # If already DataFrame, use as-is

            if not data.empty:
                # Enhanced logging to see what data we got
                sample_row = data.iloc[0].to_dict() if len(data) > 0 else {}
                self.logger.info(
                    "📊 [CIR DEBUG] Base data fetched successfully",
                    extra={
                        "records_count": len(data),
                        "columns": list(data.columns),
                        "has_parameters": "parameters" in data.columns,
                        "sample_parameters": list(
                            sample_row.get("parameters", {}).keys()
                        )
                        if "parameters" in sample_row
                        and isinstance(sample_row.get("parameters"), dict)
                        else "N/A",
                        "platforms_in_data": list(data["platform"].unique())
                        if "platform" in data.columns
                        else "N/A",
                        "has_attributes": "attributes" in data.columns,
                        "sample_attributes": list(
                            sample_row.get("attributes", {}).keys()
                        )[:5]
                        if "attributes" in sample_row
                        and isinstance(sample_row.get("attributes"), dict)
                        else "N/A",
                    },
                )

                # Fix platform field if missing
                if "platform" not in data.columns or data["platform"].isna().all():
                    data["platform"] = platform
                    self.logger.info(
                        f"📊 [CIR DEBUG] Added missing platform field: {platform}"
                    , extra={})

                # Add source tags
                data["_data_source"] = "base"
                data["_doc_id"] = [
                    f"base_{uuid.uuid4().hex[:8]}" for _ in range(len(data))
                ]

                self.logger.info(
                    f"✅ [CIR PARITY] Fetched {len(data)} base version records"
                )
            else:
                self.logger.warning(f"⚠️ No base version data found for {version}", extra={})

            return data

        except Exception as e:
            self.logger.error(f"Failed to fetch base version data: {e}", extra={})
            return pd.DataFrame()

    def _fetch_compare_version_data(
        self,
        version: str,
        version_date,
        window_days: int,
        partner: str,
        platform: str,
        feature: str,
        penetration_filters: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """Fetch compare version data with source tagging."""
        try:
            # Convert version_date to datetime if it's a string
            if isinstance(version_date, str):
                end_date = pd.to_datetime(version_date)
            elif version_date:
                end_date = version_date
            else:
                end_date = datetime.now()

            # Calculate start date
            start_date = end_date - timedelta(days=window_days)

            # Enhanced logging for debugging
            self.logger.info(
                "📊 [CIR DEBUG] Fetching compare version data",
                extra={
                    "version": version,
                    "start_date": str(start_date),
                    "end_date": str(end_date),
                    "window_days": window_days,
                    "partner": partner,
                    "platform": platform,
                    "feature": feature,
                    "penetration_filters": penetration_filters or [],
                },
            )

            # Fetch data using bulk_enhanced for parity with all_issues
            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],  # SINGLE VERSION ONLY - key for data separation
                start_date=start_date,
                end_date=end_date,
                feature=feature,
                partner=partner,
                platform=platform,  # CIR uses platform filter unlike all_issues
                penetration=penetration_filters if penetration_filters else None,
            )

            # Handle different return types from bulk_enhanced
            if isinstance(data, list):
                data = pd.DataFrame(data) if data else pd.DataFrame()
            elif data is None:
                data = pd.DataFrame()
            # If already DataFrame, use as-is

            if not data.empty:
                # Enhanced logging to see what data we got
                sample_row = data.iloc[0].to_dict() if len(data) > 0 else {}
                self.logger.info(
                    "📊 [CIR DEBUG] Compare data fetched successfully",
                    extra={
                        "records_count": len(data),
                        "columns": list(data.columns),
                        "has_parameters": "parameters" in data.columns,
                        "sample_parameters": list(
                            sample_row.get("parameters", {}).keys()
                        )
                        if "parameters" in sample_row
                        and isinstance(sample_row.get("parameters"), dict)
                        else "N/A",
                        "platforms_in_data": list(data["platform"].unique())
                        if "platform" in data.columns
                        else "N/A",
                        "has_attributes": "attributes" in data.columns,
                        "sample_attributes": list(
                            sample_row.get("attributes", {}).keys()
                        )[:5]
                        if "attributes" in sample_row
                        and isinstance(sample_row.get("attributes"), dict)
                        else "N/A",
                    },
                )

                # Fix platform field if missing
                if "platform" not in data.columns or data["platform"].isna().all():
                    data["platform"] = platform
                    self.logger.info(
                        f"📊 [CIR DEBUG] Added missing platform field: {platform}"
                    , extra={})

                # Add source tags
                data["_data_source"] = "compare"
                data["_doc_id"] = [
                    f"compare_{uuid.uuid4().hex[:8]}" for _ in range(len(data))
                ]

                self.logger.info(
                    f"✅ [CIR PARITY] Fetched {len(data)} compare version records"
                )
            else:
                self.logger.warning(f"⚠️ No compare version data found for {version}", extra={})

            return data

        except Exception as e:
            self.logger.error(f"Failed to fetch compare version data: {e}", extra={})
            return pd.DataFrame()

    def _fetch_base_statistical_data(
        self,
        version: str,
        version_date,
        window_days: int,
        partner: str,
        platform: str,
        feature: str,
        penetration_filters: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """Fetch base version data for statistical calculations (15-day window)."""
        try:
            # Convert version_date to datetime if it's a string
            if isinstance(version_date, str):
                end_date = pd.to_datetime(version_date)
            elif version_date:
                end_date = version_date
            else:
                end_date = datetime.now()

            # Calculate start date for statistical window
            start_date = end_date - timedelta(days=window_days)

            # Build query
            query = {
                "attributes.imageName": version,
                "metrics_date": {
                    "$gte": start_date.strftime("%Y-%m-%d 00:00:00"),
                    "$lte": end_date.strftime("%Y-%m-%d 23:59:59"),
                },
                "feature": feature,
            }

            if partner:
                query["attributes.partner"] = partner.lower()
            if platform:
                query["attributes.platform"] = platform.lower()

            # Fetch data using bulk_enhanced for parity with all_issues
            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],  # SINGLE VERSION ONLY - key for data separation
                start_date=start_date,
                end_date=end_date,
                feature=feature,
                partner=partner,
                platform=platform,  # CIR uses platform filter unlike all_issues
                penetration=penetration_filters if penetration_filters else None,
            )

            # Handle different return types from bulk_enhanced
            if isinstance(data, list):
                data = pd.DataFrame(data) if data else pd.DataFrame()
            elif data is None:
                data = pd.DataFrame()
            # If already DataFrame, use as-is

            if not data.empty:
                # Add source tags for traceability
                data["_data_source"] = "base_statistical"
                self.logger.info(
                    f"✅ [CIR PARITY] Fetched {len(data)} base statistical records ({window_days} days)"
                )
            else:
                self.logger.warning(f"⚠️ No base statistical data found for {version}", extra={})

            return data

        except Exception as e:
            self.logger.error(f"Failed to fetch base statistical data: {e}", extra={})
            return pd.DataFrame()

    def _validate_data_separation(
        self, base_data: pd.DataFrame, compare_data: pd.DataFrame
    ):
        """Validate that data sources are properly separated."""
        if not base_data.empty and "_doc_id" in base_data.columns:
            base_ids = set(base_data["_doc_id"].unique())
        else:
            base_ids = set()

        if not compare_data.empty and "_doc_id" in compare_data.columns:
            compare_ids = set(compare_data["_doc_id"].unique())
        else:
            compare_ids = set()

        # Check for overlap
        overlap = base_ids & compare_ids
        if overlap:
            self.logger.error(
                f"⚠️ [CIR PARITY] Data contamination detected! Overlapping IDs: {overlap}"
            , extra={})
        else:
            self.logger.info(
                f"✅ [CIR PARITY] Data separation validated - base: {len(base_ids)}, compare: {len(compare_ids)}"
            )

    def _build_ata_result(
        self,
        decision_result: List[Dict],
        vtc_entry: Dict,
        event: Dict,
        metrics_result: Dict,
    ) -> Dict[str, Any]:
        """Build ATA result document matching the expected schema."""
        try:
            # Determine xconf_group with Gate Wise awareness
            xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

            # Build attributes
            attributes = ATAResultSchema.build_attributes(
                vtc_entry=vtc_entry,
                base_total_count=vtc_entry.get("base_total_device_count", 0),
                compare_total_count=vtc_entry.get("compare_total_device_count", 0),
            )

            # Convert list of markers to dict format with standard schema fields
            parameters_dict = {}
            for marker in decision_result:
                marker_name = marker.get("code", "unknown")

                # Transform to standard schema fields
                base_count = int(marker.get("base_affected_count", 0))
                compare_count = int(marker.get("compare_affected_count", 0))

                # Calculate metrics_percentage (percentage change from base to compare)
                # This matches the expected schema where -100.0 means compare has no data
                if base_count > 0:
                    metrics_percentage = (
                        (compare_count - base_count) / base_count
                    ) * 100.0
                elif compare_count > 0:
                    metrics_percentage = 100.0  # Infinite increase
                else:
                    metrics_percentage = 0.0  # Both are zero

                metrics = {
                    # Use standard field names from ata_result_schema
                    "base_device_count": base_count,
                    "compare_device_count": compare_count,
                    "metrics_percentage": round(metrics_percentage, 4),
                    "base_percentage": round(
                        float(marker.get("base_percentage", 0.0)), 4
                    ),
                    "compare_percentage": round(
                        float(marker.get("compare_percentage", 0.0)), 4
                    ),
                    "base_moving_average": round(
                        float(
                            marker.get(
                                "base_moving_average", marker.get("moving_average", 0.0)
                            )
                        ),
                        4,
                    ),
                    "base_standard_deviation": round(
                        float(
                            marker.get(
                                "base_standard_deviation", marker.get("std_dev", 0.0)
                            )
                        ),
                        4,
                    ),
                    "moving_average": round(
                        float(marker.get("moving_average", 0.0)), 4
                    ),
                    "std_dev": round(float(marker.get("std_dev", 0.0)), 4),
                    "difference": round(float(marker.get("difference", 0.0)), 4),
                    "decision": marker.get("decision", "Go"),
                    "tickets": marker.get("tickets", "n/a"),
                    # Additional fields for compatibility
                    "impact_score": round(float(marker.get("impact_score", 0.0)), 2),
                }

                parameters_dict[marker_name] = {"metrics": metrics}

            # Parse compare date to datetime object
            compare_date = event.get("compare_date")
            if isinstance(compare_date, str):
                compare_date_obj = datetime.strptime(compare_date, "%Y-%m-%d")
            else:
                compare_date_obj = compare_date

            # Create sample daily metrics doc for schema compliance
            sample_doc = {
                "feature": "cir",
                "metrics_date": compare_date_obj,  # Pass datetime object
                "xconf_group": xconf_group,
                "rdk_type": event.get("platform", "rdkb"),
                "tenant_id": "comcast",
                "timestamp": int(datetime.now().timestamp() * 1000),
            }

            # Build final ATA result
            ata_result = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc=sample_doc,
                vtc_entry=vtc_entry,
                attributes=attributes,
                parameters=parameters_dict,
                analysis_date=compare_date,  # analysis_date can be string
            )

            if ata_result is None:
                self.logger.info(
                    "[CIR] Skipping result because schema filtering removed all parameters",
                    extra={
                        "vtc_id": str(vtc_entry.get("_id", "unknown")),
                        "run_id": vtc_entry.get("run_id"),
                    },
                )
                return None

            # Do not add metadata field - it's not in the required schema
            # The feature is already in the main document level

            return ata_result

        except Exception as e:
            self.logger.error(f"Failed to build ATA result: {e}", extra={})
            return self._build_error_result(vtc_entry, event, str(e))

    def _build_error_result(
        self, vtc_entry: Dict, event: Dict, error_msg: str
    ) -> Dict[str, Any]:
        """Build error result in ATA format."""
        return {
            "created_date": datetime.now(),
            "timestamp": int(datetime.now().timestamp() * 1000),
            "attributes": {
                "base_version": vtc_entry.get("base_version", ""),
                "compare_version": vtc_entry.get("compare_version", ""),
                "partner": event.get("partner", ""),
                "platform": event.get("platform", ""),
                "xconf_group": "unknown",
            },
            "parameters": {},
            "error": error_msg,  # Put error at top level, not in metadata
        }

    def process_vtc_entries(
        self, vtc_entries: List[Dict[str, Any]], parameters_dict: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries for CIR analysis.
        This is the main entry point when called from ata_main_service.

        Args:
            vtc_entries: List of VTC entries to process
            parameters_dict: Parameters including bulk_daily_metrics

        Returns:
            List of analysis results
        """
        all_results = []

        # Extract common parameters
        feature = parameters_dict.get("feature", "cir")
        platform = parameters_dict.get("platform")
        partner = parameters_dict.get("partner")

        self.logger.info(f"✅ [CIR PARITY] Processing {len(vtc_entries)} VTC entries")

        for vtc_entry in vtc_entries:
            try:
                # Create event from parameters and VTC entry
                event = {
                    "feature": feature,
                    "platform": platform or vtc_entry.get("platform"),
                    "partner": partner or vtc_entry.get("partner"),
                    "compare_date": vtc_entry.get("compare_date"),
                }

                # Get pipeline parameters from config
                pipeline_parameters = {}
                if self.pipeline_config:
                    pipeline_parameters = self.pipeline_config.get("parameters", {})

                # Execute workflow for this VTC
                result = self.execute_workflow(event, vtc_entry, pipeline_parameters)

                # Only add non-empty results (result is None when no markers found)
                if result is not None and not result.get("error"):
                    # Additional check: ensure parameters is not empty
                    if result.get("parameters"):
                        all_results.append(result)
                    else:
                        self.logger.info(
                            f"✅ [CIR PARITY] Skipping empty result for {vtc_entry.get('base_version')} vs {vtc_entry.get('compare_version')}"
                        )

            except Exception as e:
                self.logger.error(f"⚠️ [CIR PARITY] Failed to process VTC entry: {e}", extra={})
                error_result = self._build_error_result(vtc_entry, event, str(e))
                all_results.append(error_result)

        self.logger.info(
            f"✅ [CIR PARITY] Completed processing: {len(all_results)} results with data (from {len(vtc_entries)} VTC entries)"
        )
        return all_results
