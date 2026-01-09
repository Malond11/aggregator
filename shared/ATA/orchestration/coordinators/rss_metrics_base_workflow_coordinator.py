#!/usr/bin/env python3
"""
RSS Metrics Base Workflow Coordinator

Abstract base class for RSS CPU and RSS Memory feature coordinators.
Follows the all_issues_error_compare golden pattern for clean data separation.

Key responsibilities:
- Separate base/compare data fetching to prevent contamination
- Respect time windows from configuration (pre-release: 60 days, post-release: 1 day)
- Add data source identifiers for traceability
- Validate data separation throughout the pipeline
- Full PenetrationOrchestrator integration for combined penetrations
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, List, Union, Type
import pandas as pd
from datetime import datetime, timedelta
import json
import uuid

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger, set_vtc_context, clear_vtc_context
from shared.ATA.orchestration.penetration_utils import (
    apply_gate_wise_override,
    resolve_xconf_group_from_vtc,
    tag_dataframe_with_version_info,
    determine_version_type,
    normalize_xconf_value,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator


class RssMetricsBaseWorkflowCoordinator(ABC):
    """
    Abstract base coordinator for RSS CPU and RSS Memory features.
    Ensures complete data separation between base and compare versions.

    Subclasses must implement:
    - feature_name: Return 'rss_cpu' or 'rss_memory'
    - metrics_calculator_class: Return the appropriate metrics calculator class
    - decision_engine_class: Return the appropriate decision engine class
    """

    @property
    @abstractmethod
    def feature_name(self) -> str:
        """Return the feature name ('rss_cpu' or 'rss_memory')"""
        pass

    @property
    @abstractmethod
    def metrics_calculator_class(self) -> Type:
        """Return the metrics calculator class for this feature"""
        pass

    @property
    @abstractmethod
    def decision_engine_class(self) -> Type:
        """Return the decision engine class for this feature"""
        pass

    def __init__(self, connection_manager, service_registry):
        """
        Initialize RSS metrics workflow coordinator.

        Args:
            connection_manager: Database connection manager
            service_registry: Service registry for dependency injection
        """
        self.connection_manager = connection_manager
        self.service_registry = service_registry
        self.logger = logger or powertools_logger
        self.data_fetcher = service_registry.get_service("data_fetcher")

        # Initialize schema transformer for data processing
        self.schema_transformer = SchemaTransformer()

        # Load feature-specific pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize business logic modules
        self._initialize_business_logic()

        # Initialize penetration orchestrator
        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

        self.logger.info(
            f"{self.feature_name.upper()} WorkflowCoordinator initialized with data separation",
            extra={"feature": self.feature_name}
        )

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load feature-specific pipeline configuration."""
        config_path = f"shared/ATA/configuration/pipelines/{self.feature_name}.json"
        try:
            with open(config_path, 'r') as f:
                config = json.load(f)

                # Extract time windows from configuration
                time_windows = {}
                if 'decision_modes' in config:
                    pre_config = config['decision_modes'].get('pre', {})
                    post_config = config['decision_modes'].get('post', {})

                    time_windows = {
                        "pre_release": {
                            "affected_days": pre_config.get('affected_device_count_window', 60),
                            "statistical_days": pre_config.get('statistical_analysis_window', 15)
                        },
                        "post_release": {
                            "affected_days": post_config.get('affected_device_count_window', 1),
                            "statistical_days": post_config.get('statistical_analysis_window', 15)
                        }
                    }

                self.logger.info(
                    f"Pipeline configuration loaded for {self.feature_name}",
                    extra={
                        "config_path": config_path,
                        "time_windows": time_windows,
                        "algorithm_pre": config.get('decision_modes', {}).get('pre', {}).get('algorithm', 'simplified'),
                        "algorithm_post": config.get('decision_modes', {}).get('post', {}).get('algorithm', '3sigma')
                    }
                )

                return config
        except Exception as e:
            self.logger.error(f"Failed to load {self.feature_name} pipeline config: {e}", extra={})
            # Return default configuration if loading fails
            return {
                "decision_modes": {
                    "pre": {
                        "algorithm": "simplified",
                        "affected_device_count_window": 60,
                        "statistical_analysis_window": 15
                    },
                    "post": {
                        "algorithm": "3sigma",
                        "affected_device_count_window": 1,
                        "statistical_analysis_window": 15
                    }
                }
            }

    def _initialize_business_logic(self):
        """Initialize business logic modules for the feature."""
        try:
            # Instantiate the metrics calculator
            self.metrics_calculator = self.metrics_calculator_class(logger=self.logger)

            # Instantiate the decision engine
            self.decision_engine = self.decision_engine_class(self.logger)

            self.logger.info(f"Business logic modules initialized for {self.feature_name}", extra={})
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic modules: {e}", extra={})
            raise

    def _fetch_rss_data(
        self,
        version_date: str,
        partner: str,
        version: str,
        penetration: Union[str, List[str], None],
        time_window: int,
        run_id: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Fetch RSS data for a SINGLE version only.
        This ensures complete data separation between base and compare versions.

        Args:
            version_date: Version-specific date for analysis
            partner: Partner name
            version: Single firmware version to fetch
            penetration: Normalized penetration(s) for filtering
            time_window: Number of days to fetch
            run_id: Optional run identifier for log correlation

        Returns:
            DataFrame with RSS data for the specified version only
        """
        try:
            # Parse version date
            if isinstance(version_date, str):
                version_date_obj = datetime.strptime(version_date, '%Y-%m-%d')
            else:
                version_date_obj = version_date

            # Calculate date range based on time window
            start_date = version_date_obj - timedelta(days=time_window - 1)

            self.logger.debug(
                f"Fetching {self.feature_name} data for version",
                extra={
                    "run_id": run_id,
                    "version": version,
                    "start_date": start_date.strftime('%Y-%m-%d'),
                    "end_date": version_date_obj.strftime('%Y-%m-%d'),
                    "window_days": time_window,
                    "penetration": penetration,
                },
            )

            # Use fetch_daily_metrics_bulk_enhanced for single version
            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],  # SINGLE VERSION ONLY - key for data separation
                start_date=start_date,
                end_date=version_date_obj,
                feature=self.feature_name,
                partner=partner,
                platform=None,
                penetration=penetration,
                run_id=run_id,
            )

            if data is None:
                self.logger.warning(
                    f"No data returned for version '{version}'",
                    extra={"run_id": run_id, "feature": self.feature_name},
                )
                return pd.DataFrame()
            elif isinstance(data, pd.DataFrame):
                self.logger.debug(
                    f"Fetched {data.shape[0]} rows for version '{version}'",
                    extra={"run_id": run_id, "feature": self.feature_name},
                )
                return data
            elif isinstance(data, list):
                self.logger.debug(
                    f"Fetched {len(data)} documents for version '{version}' (converting to DataFrame)",
                    extra={"run_id": run_id, "feature": self.feature_name},
                )
                return pd.DataFrame(data) if data else pd.DataFrame()
            else:
                self.logger.warning(
                    f"Unknown data format returned: {type(data)}",
                    extra={"run_id": run_id, "feature": self.feature_name},
                )
                return pd.DataFrame()

        except Exception as e:
            self.logger.error(
                f"Error fetching {self.feature_name} data for version '{version}': {e}",
                extra={"run_id": run_id},
                exc_info=True,
            )
            return pd.DataFrame()

    def _add_data_source_identifiers(self, df: pd.DataFrame, source_type: str) -> pd.DataFrame:
        """
        Add unique identifiers to track data source and prevent contamination.

        Args:
            df: DataFrame with data
            source_type: 'base' or 'compare' to identify the source

        Returns:
            DataFrame with added identifiers
        """
        if df.empty:
            return df

        # Add source identifier column
        df = df.copy()
        df['_data_source'] = source_type
        # Add unique document IDs
        df['_doc_id'] = [f"{source_type}_{uuid.uuid4().hex[:8]}" for _ in range(len(df))]

        self.logger.debug(f"Added identifiers to {len(df)} {source_type} rows")
        return df

    def _validate_data_separation(self, base_df: pd.DataFrame, compare_df: pd.DataFrame) -> bool:
        """
        Validate that base and compare data are completely separated.

        Args:
            base_df: Base version DataFrame
            compare_df: Compare version DataFrame

        Returns:
            True if data is properly separated, False otherwise
        """
        if base_df.empty or compare_df.empty:
            return True  # Empty data is considered valid

        # Check for _data_source fields
        if '_data_source' in base_df.columns:
            base_sources = set(base_df['_data_source'].unique())
            if base_sources != {'base'}:
                self.logger.error(f"Base data contains unexpected sources: {base_sources}", extra={})
                return False

        if '_data_source' in compare_df.columns:
            compare_sources = set(compare_df['_data_source'].unique())
            if compare_sources != {'compare'}:
                self.logger.error(f"Compare data contains unexpected sources: {compare_sources}", extra={})
                return False

        # Check for overlapping doc_ids
        if '_doc_id' in base_df.columns and '_doc_id' in compare_df.columns:
            base_ids = set(base_df['_doc_id'].unique())
            compare_ids = set(compare_df['_doc_id'].unique())

            overlap = base_ids & compare_ids
            if overlap:
                self.logger.error(f"Found {len(overlap)} overlapping document IDs between base and compare data")
                return False

        self.logger.debug("Data separation validation passed", extra={})
        return True

    def _filter_by_date_window(self, df: pd.DataFrame, reference_date: str, window_days: int) -> pd.DataFrame:
        """
        Filter DataFrame to specific date window for affected count calculations.

        Args:
            df: DataFrame with data
            reference_date: Reference date for filtering (version-specific)
            window_days: Number of days to include

        Returns:
            Filtered DataFrame
        """
        if df.empty or window_days <= 0:
            return df

        # Parse reference date
        if isinstance(reference_date, str):
            reference_date_obj = pd.to_datetime(reference_date)
        else:
            reference_date_obj = pd.to_datetime(reference_date)

        # Determine date column
        if 'metrics_date' in df.columns:
            date_col = 'metrics_date'
            df = df.copy()
            df[date_col] = pd.to_datetime(df[date_col])
        elif 'insert_day' in df.columns:
            date_col = 'insert_day'
            df = df.copy()
            df[date_col] = pd.to_datetime(df[date_col])
        else:
            self.logger.warning("No date column found in DataFrame", extra={})
            return df

        # Filter based on window
        if window_days == 1:
            # For single day, exact match
            filtered = df[df[date_col].dt.date == reference_date_obj.date()]
        else:
            # For multiple days, use range
            start_date = reference_date_obj - timedelta(days=window_days - 1)
            filtered = df[
                (df[date_col].dt.date >= start_date.date()) &
                (df[date_col].dt.date <= reference_date_obj.date())
            ]

        self.logger.debug(
            f"Filtered data from {len(df)} to {len(filtered)} rows for {window_days}-day window",
            extra={"feature": self.feature_name}
        )
        return filtered.copy()

    def _execute_rss_pipeline(
        self,
        base_raw_df: pd.DataFrame,
        compare_raw_df: pd.DataFrame,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
        penetration_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Execute the RSS pipeline with separated DataFrames.

        Args:
            base_raw_df: Base version DataFrame (already separated)
            compare_raw_df: Compare version DataFrame (already separated)
            vtc_entry: VTC entry being processed
            parameters: Pipeline parameters
            penetration_context: Optional penetration context for filtering

        Returns:
            Analysis results or None if processing fails
        """
        try:
            # Extract key information
            base_version = vtc_entry.get('base_version', '')
            compare_version = vtc_entry.get('compare_version', '')
            compare_date = vtc_entry.get('compare_date', '')
            partner = vtc_entry.get('partner', '')
            release_type = vtc_entry.get('release_type', 'post')

            # Resolve version-specific dates
            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
            base_version_date = resolved_dates['base_version_date']
            compare_version_date = resolved_dates['compare_version_date']

            # Get time windows from configuration
            decision_modes = self.pipeline_config.get('decision_modes', {})
            mode_config = decision_modes.get(release_type, decision_modes.get('post', {}))

            affected_window = mode_config.get('affected_device_count_window', 1)
            statistical_window = mode_config.get('statistical_analysis_window', 15)

            # Filter data to appropriate windows for affected counts
            if release_type == 'pre':
                # For pre-release, use affected_window (60 days) for averaging
                base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, affected_window)
                compare_affected_df = self._filter_by_date_window(compare_raw_df, compare_version_date, affected_window)
            else:
                # For post-release, use single day for affected counts
                base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, 1)
                compare_affected_df = self._filter_by_date_window(compare_raw_df, compare_version_date, 1)

            # Statistical data - only base version needs historical
            base_statistical_df = self._filter_by_date_window(base_raw_df, base_version_date, statistical_window)

            self.logger.debug(
                "Pipeline data filtered",
                extra={
                    "feature": self.feature_name,
                    "release_type": release_type,
                    "affected_window": affected_window,
                    "statistical_window": statistical_window,
                    "base_affected_rows": len(base_affected_df),
                    "base_statistical_rows": len(base_statistical_df),
                    "compare_affected_rows": len(compare_affected_df),
                }
            )

            # Prepare parameters for metrics calculator
            pipeline_parameters = self.pipeline_config.get('parameters', {}).copy()
            pipeline_parameters['affected_device_count_window'] = affected_window
            pipeline_parameters['statistical_analysis_window'] = statistical_window

            # Add penetration context if available
            if penetration_context:
                pipeline_parameters['penetration_filters'] = penetration_context

            calc_params = {
                'base_raw_data': base_affected_df,
                'compare_raw_data': compare_affected_df,
                'base_statistical_data': base_statistical_df,
                'base_version': base_version,
                'compare_version': compare_version,
                'base_version_date': base_version_date,
                'compare_version_date': compare_version_date,
                'compare_date': compare_date,
                'partner': partner,
                'vtc_entry': vtc_entry,
                'pipeline_parameters': pipeline_parameters,
                'release_type': release_type,
                'affected_window_days': affected_window,
                'statistical_window_days': statistical_window,
            }

            # Call metrics calculator with separated DataFrames
            metrics_result = self.metrics_calculator.calculate_metrics_separated(**calc_params)

            if not metrics_result or not metrics_result.get('raw_details'):
                self.logger.warning(f"No metrics calculated for VTC", extra={})
                return None

            # Apply decision rules
            decision_params = self.pipeline_config.get('parameters', {}).copy()
            decision_params['vtc_entry'] = {
                'release_type': vtc_entry.get('release_type'),
                '_id': vtc_entry.get('_id'),
                'comparison_type': vtc_entry.get('comparison_type', 'Date Wise Comparison')
            }

            decision_result = self.decision_engine.calculate_decision_for_all_markers(
                metrics_result,
                decision_params
            )

            # Transform decision engine output to expected ATA schema format
            # The decision engine returns list of flat dicts, but create_ata_result_document
            # expects dict with marker names as keys, each having a 'metrics' sub-key
            result_parameters = decision_result.get('parameters', [])
            filtered_parameters = {}
            fields_to_exclude = {'total_marker_count', 'markers_perc'}

            # Handle both list format (from decision engine) and dict format
            if isinstance(result_parameters, list):
                # Decision engine returns list of dicts with 'marker' field
                # Transform to ATA schema format: {marker_name: {"metrics": {...}}}
                for marker_data in result_parameters:
                    marker_name = marker_data.get('marker', 'unknown')

                    # Transform flat marker_data to nested 'metrics' structure
                    # This matches the format expected by create_ata_result_document
                    metrics_dict = {
                        # Core fields required by schema filtering (base_device_count/compare_device_count)
                        "base_device_count": marker_data.get("base_affected_count", 0),
                        "compare_device_count": marker_data.get("compare_affected_count", 0),
                        # Percentage fields
                        "base_percentage": round(marker_data.get("base_metrics", 0.0), 4),
                        "compare_percentage": round(marker_data.get("compare_metrics", 0.0), 4),
                        "metrics_percentage": round(marker_data.get("difference", 0.0), 4),
                        "difference": round(marker_data.get("difference", 0.0), 4),
                        # Statistical fields
                        "base_moving_average": round(marker_data.get("base_moving_average", 0.0), 4),
                        "base_standard_deviation": round(marker_data.get("base_standard_deviation", 0.0), 4),
                        "moving_average": round(marker_data.get("moving_average", 0.0), 4),
                        "std_dev": round(marker_data.get("std_dev", 0.0), 4),
                        # Decision fields
                        "decision": marker_data.get("decision", "No Decision"),
                        "reason": marker_data.get("reasoning", "unspecified_reason"),
                        # Device counts
                        "base_total_device_count": marker_data.get("base_total_device_count", 0),
                        "compare_total_devices": marker_data.get("compare_total_devices", 0),
                        # Placeholder fields
                        "tickets": "n/a",
                    }

                    # Extract threshold from nested decision_metrics for OTEL export
                    decision_metrics = marker_data.get("decision_metrics", {})
                    if isinstance(decision_metrics, dict) and "threshold" in decision_metrics:
                        metrics_dict["threshold"] = round(decision_metrics.get("threshold", 0.0), 4)

                    # Add percentile fields if present
                    percentile_keys = [
                        "base_25_percentile", "base_50_percentile", "base_75_percentile",
                        "base_90_percentile", "base_95_percentile", "base_99_percentile",
                        "compare_25_percentile", "compare_50_percentile", "compare_75_percentile",
                        "compare_90_percentile", "compare_95_percentile", "compare_99_percentile",
                    ]
                    for key in percentile_keys:
                        if key in marker_data:
                            metrics_dict[key] = marker_data[key]

                    # Filter out excluded fields
                    metrics_dict = {
                        k: v for k, v in metrics_dict.items()
                        if k not in fields_to_exclude
                    }

                    filtered_parameters[marker_name] = {"metrics": metrics_dict}

            elif isinstance(result_parameters, dict):
                # Already in dict format - check if it has metrics sub-key
                for marker_name, marker_data in result_parameters.items():
                    if 'metrics' in marker_data:
                        # Already has metrics sub-key
                        filtered_marker_data = marker_data.copy()
                        filtered_metrics = {
                            k: v for k, v in filtered_marker_data['metrics'].items()
                            if k not in fields_to_exclude
                        }
                        filtered_marker_data['metrics'] = filtered_metrics
                        filtered_parameters[marker_name] = filtered_marker_data
                    else:
                        # Flat format - wrap in metrics
                        metrics_dict = {
                            "base_device_count": marker_data.get("base_affected_count", 0),
                            "compare_device_count": marker_data.get("compare_affected_count", 0),
                            "base_percentage": round(marker_data.get("base_metrics", 0.0), 4),
                            "compare_percentage": round(marker_data.get("compare_metrics", 0.0), 4),
                            "decision": marker_data.get("decision", "No Decision"),
                        }
                        metrics_dict = {
                            k: v for k, v in metrics_dict.items()
                            if k not in fields_to_exclude
                        }
                        filtered_parameters[marker_name] = {"metrics": metrics_dict}

            # Convert compare_date string to datetime object
            if isinstance(compare_date, str):
                compare_date_obj = datetime.strptime(compare_date, '%Y-%m-%d')
            else:
                compare_date_obj = compare_date

            # Build attributes for the result document
            attributes = ATAResultSchema.build_attributes(
                vtc_entry=vtc_entry,
                base_total_count=vtc_entry.get('base_total_device_count', 0),
                compare_total_count=vtc_entry.get('compare_total_device_count', 0)
            )

            # Determine xconf_group with subtype-aware context
            penetration_context = penetration_context or {}
            context_filters = penetration_context.get("base_filters") or vtc_entry.get("_resolved_base_penetrations") or []
            xconf_group = context_filters[0] if context_filters else resolve_xconf_group_from_vtc(vtc_entry)

            # Create the full ATA result document
            result_document = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc={
                    'feature': self.feature_name,
                    'metrics_date': compare_date_obj,
                    'xconf_group': xconf_group,
                    'rdk_type': vtc_entry.get('platform', 'rdkb'),
                    'tenant_id': 'comcast',
                    'timestamp': int(datetime.now().timestamp() * 1000)
                },
                vtc_entry=vtc_entry,
                attributes=attributes,
                parameters=filtered_parameters,
                analysis_date=compare_date
            )

            if result_document is None:
                self.logger.info(
                    f"[{self.feature_name.upper()}] Skipping result document because parameters were empty",
                    extra={
                        "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                        "run_id": vtc_entry.get('run_id'),
                    },
                )
                return None

            return result_document

        except Exception as e:
            self.logger.error(f"Error executing {self.feature_name} pipeline: {e}", exc_info=True)
            return None

    def process_single_vtc_entry(
        self,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Process a single VTC entry with complete data separation.

        Args:
            vtc_entry: VTC entry to process
            parameters: Processing parameters

        Returns:
            Processed result or None if processing fails
        """
        vtc_id = str(vtc_entry.get('_id', 'unknown'))
        run_id = vtc_entry.get('run_id', vtc_id)

        try:
            # Set VTC context for all logs within this processing
            set_vtc_context(vtc_entry)

            apply_gate_wise_override(vtc_entry)
            self.logger.info(
                f"[{self.feature_name.upper()}] Processing VTC with data separation",
                extra={"run_id": run_id, "vtc_id": vtc_id},
            )

            # Extract versions and metadata
            base_version = vtc_entry.get('base_version', '')
            compare_version = vtc_entry.get('compare_version', '')
            compare_date = vtc_entry.get('compare_date', '')
            partner = vtc_entry.get('partner', '')
            release_type = vtc_entry.get('release_type', 'post')

            # Resolve version-specific dates
            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
            base_version_date = resolved_dates['base_version_date']
            compare_version_date = resolved_dates['compare_version_date']

            if not all([base_version, compare_version, compare_date]):
                self.logger.warning(
                    "Missing required fields in VTC entry",
                    extra={"run_id": run_id, "vtc_id": vtc_id},
                )
                return None

            # Prepare penetration context
            strategy_metadata = parameters.get("strategy_metadata") if isinstance(parameters, dict) else None
            pen_context = self.penetration_orchestrator.prepare_penetration_context(
                vtc_entry,
                strategy_metadata=strategy_metadata,
            )

            pipeline_parameters = self.pipeline_config.get('parameters', {}).copy()
            pipeline_parameters['penetration_filters'] = pen_context.pipeline_parameters
            pipeline_parameters['penetration_tag_type'] = pen_context.tag_name
            pipeline_parameters['penetration_tag_active'] = pen_context.tag_active

            base_fetch_filters = pen_context.base_fetch_filters
            compare_fetch_filters = pen_context.compare_fetch_filters

            # Get time windows from configuration
            decision_modes = self.pipeline_config.get('decision_modes', {})
            mode_config = decision_modes.get(release_type, decision_modes.get('post', {}))
            statistical_window = mode_config.get('statistical_analysis_window', 15)
            affected_window = mode_config.get('affected_device_count_window', 1 if release_type == 'post' else 60)

            # Calculate fetch windows - CRITICAL FORMULA
            # base_fetch_window = max(statistical_window, affected_window)
            base_fetch_window = max(statistical_window, affected_window)
            compare_window = affected_window

            self.logger.info(
                f"[{self.feature_name.upper()}] Fetch windows calculated",
                extra={
                    "run_id": run_id,
                    "vtc_id": vtc_id,
                    "release_type": release_type,
                    "base_fetch_window": base_fetch_window,
                    "compare_window": compare_window,
                    "statistical_window": statistical_window,
                    "affected_window": affected_window,
                },
            )

            # --- FETCH BASE DATA ---
            if pen_context.is_base_combined:
                self.logger.info(
                    f"[{self.feature_name.upper()}] Processing combined base penetration: {pen_context.base_penetration}",
                    extra={"run_id": run_id, "vtc_id": vtc_id},
                )

                def _fetch_base_component(filters: List[str], component_label: str) -> pd.DataFrame:
                    component_data = self._fetch_rss_data(
                        base_version_date,
                        partner,
                        base_version,
                        filters,
                        base_fetch_window,
                        run_id=run_id,
                    )

                    if component_data is None or component_data.empty:
                        return pd.DataFrame()

                    version_hint = determine_version_type(base_version, vtc_entry)
                    return tag_dataframe_with_version_info(
                        component_data,
                        vtc_entry,
                        data_source=f"{self.feature_name}_component_{component_label}",
                        version_hint=version_hint,
                    )

                component_results = self.penetration_orchestrator.iterate_penetration_components(
                    components=pen_context.base_components,
                    sub_type=pen_context.sub_type_name,
                    fetch_callback=_fetch_base_component,
                    run_id=run_id,
                    vtc_id=vtc_id,
                    context="base",
                    tag_type=pen_context.tag_name if pen_context.tag_active else None,
                )

                if component_results:
                    base_raw_df = aggregate_penetration_metrics(
                        component_dataframes=component_results,
                        vtc_total_devices=vtc_entry.get('base_total_device_count', 0),
                        feature_name=self.feature_name,
                    )
                    base_raw_df['_original_penetration'] = pen_context.base_penetration
                else:
                    base_raw_df = pd.DataFrame()
            else:
                base_raw_df = self._fetch_rss_data(
                    base_version_date,
                    partner,
                    base_version,
                    base_fetch_filters,
                    base_fetch_window,
                    run_id=run_id,
                )

            self.logger.info(
                f"[BASE] Fetched {len(base_raw_df)} rows for version '{base_version}'",
                extra={"run_id": run_id, "vtc_id": vtc_id, "feature": self.feature_name},
            )

            # --- FETCH COMPARE DATA ---
            if pen_context.is_compare_combined:
                self.logger.info(
                    f"[{self.feature_name.upper()}] Processing combined compare penetration: {pen_context.compare_penetration}",
                    extra={"run_id": run_id, "vtc_id": vtc_id},
                )

                def _fetch_compare_component(filters: List[str], component_label: str) -> pd.DataFrame:
                    component_data = self._fetch_rss_data(
                        compare_version_date,
                        partner,
                        compare_version,
                        filters,
                        compare_window,
                        run_id=run_id,
                    )

                    if component_data is None or component_data.empty:
                        return pd.DataFrame()

                    version_hint = determine_version_type(compare_version, vtc_entry)
                    return tag_dataframe_with_version_info(
                        component_data,
                        vtc_entry,
                        data_source=f"{self.feature_name}_component_{component_label}",
                        version_hint=version_hint,
                    )

                component_results = self.penetration_orchestrator.iterate_penetration_components(
                    components=pen_context.compare_components,
                    sub_type=pen_context.sub_type_name,
                    fetch_callback=_fetch_compare_component,
                    run_id=run_id,
                    vtc_id=vtc_id,
                    context="compare",
                    tag_type=pen_context.tag_name if pen_context.tag_active else None,
                )

                if component_results:
                    compare_raw_df = aggregate_penetration_metrics(
                        component_dataframes=component_results,
                        vtc_total_devices=vtc_entry.get('compare_total_device_count', 0),
                        feature_name=self.feature_name,
                    )
                    compare_raw_df['_original_penetration'] = pen_context.compare_penetration
                else:
                    compare_raw_df = pd.DataFrame()
            else:
                compare_raw_df = self._fetch_rss_data(
                    compare_version_date,
                    partner,
                    compare_version,
                    compare_fetch_filters,
                    compare_window,
                    run_id=run_id,
                )

            self.logger.info(
                f"[COMPARE] Fetched {len(compare_raw_df)} rows for version '{compare_version}'",
                extra={"run_id": run_id, "vtc_id": vtc_id, "feature": self.feature_name},
            )

            # Add data source identifiers
            base_raw_df = self._add_data_source_identifiers(base_raw_df, 'base')
            compare_raw_df = self._add_data_source_identifiers(compare_raw_df, 'compare')

            # Validate data separation
            if not self._validate_data_separation(base_raw_df, compare_raw_df):
                self.logger.error(
                    "Data separation validation failed",
                    extra={"run_id": run_id, "vtc_id": vtc_id},
                )
                return None

            self.logger.info(
                f"Data fetched and validated for {self.feature_name}",
                extra={
                    "run_id": run_id,
                    "vtc_id": vtc_id,
                    "base_version": base_version,
                    "base_rows": len(base_raw_df),
                    "compare_version": compare_version,
                    "compare_rows": len(compare_raw_df),
                    "data_separation_valid": True,
                }
            )

            # Execute pipeline with separated DataFrames
            result = self._execute_rss_pipeline(
                base_raw_df,
                compare_raw_df,
                vtc_entry,
                parameters,
                pen_context.raw_context,
            )

            return result

        except Exception as e:
            self.logger.error(
                f"Error processing VTC entry: {e}",
                extra={"run_id": run_id, "vtc_id": vtc_id},
                exc_info=True,
            )
            return None
        finally:
            # Clear VTC context to prevent bleeding into next VTC
            clear_vtc_context()

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries through the RSS pipeline.

        Args:
            vtc_entries: List of VTC entries to process
            parameters: Processing parameters

        Returns:
            List of processed results
        """
        results = []
        processing_stats = {
            "successful": 0,
            "failed": 0,
            "total_markers_processed": 0,
            "decisions": {"Go": 0, "No Go": 0},
            "skipped_reasons": {}
        }

        import time
        overall_start = time.time()

        shared_parameters = dict(parameters or {})
        # Ensure no residual bulk dataset parameter is reused
        shared_parameters.pop("bulk_daily_metrics", None)

        for vtc_entry in vtc_entries:
            try:
                result = self.process_single_vtc_entry(vtc_entry, dict(shared_parameters))
                if result:
                    results.append(result)
                    processing_stats["successful"] += 1

                    # Collect marker statistics from result
                    if 'parameters' in result:
                        processing_stats["total_markers_processed"] += len(result['parameters'])
                        for marker_name, marker_data in result['parameters'].items():
                            decision = marker_data.get('metrics', {}).get('decision', 'Go')
                            processing_stats["decisions"][decision] = processing_stats["decisions"].get(decision, 0) + 1
                else:
                    processing_stats["failed"] += 1
            except Exception as e:
                processing_stats["failed"] += 1
                error_key = str(e)[:100]  # Truncate error message
                processing_stats["skipped_reasons"][error_key] = processing_stats["skipped_reasons"].get(error_key, 0) + 1

        processing_time = (time.time() - overall_start) * 1000  # Convert to ms

        self.logger.info(
            f"{self.feature_name.upper()} Processing Summary",
            extra={
                "feature": self.feature_name,
                "vtc_entries_total": len(vtc_entries),
                "vtc_entries_successful": processing_stats["successful"],
                "vtc_entries_failed": processing_stats["failed"],
                "total_markers_analyzed": processing_stats["total_markers_processed"],
                "marker_decisions": processing_stats["decisions"],
                "processing_time_ms": round(processing_time, 2),
                "avg_time_per_vtc_ms": round(processing_time / len(vtc_entries), 2) if vtc_entries else 0,
                "success_rate": f"{(processing_stats['successful']/len(vtc_entries)*100):.1f}%" if vtc_entries else "0%"
            }
        )

        return results
