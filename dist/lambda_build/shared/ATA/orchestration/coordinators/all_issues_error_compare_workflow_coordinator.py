#!/usr/bin/env python3
"""
All Issues Error Compare Workflow Coordinator

This module provides dedicated orchestration for the all_issues_error_compare feature,
following the crashes pattern for clean data separation and maintainability.

Key responsibilities:
- Separate base/compare data fetching to prevent contamination
- Respect time windows from configuration (pre-release: 15 days, post-release: 1 day)
- Add data source identifiers for traceability
- Validate data separation throughout the pipeline
"""

from typing import Dict, Any, Optional, List, Union
import pandas as pd
from datetime import datetime, timedelta
import json
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger
from shared.ATA.orchestration.penetration_utils import (
    apply_gate_wise_override,
    resolve_xconf_group_from_vtc,
    tag_dataframe_with_version_info,
    determine_version_type,
    normalize_xconf_value,
)
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_metrics
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator


class AllIssuesErrorCompareWorkflowCoordinator:
    """
    Dedicated workflow coordinator for all_issues_error_compare feature.
    Ensures complete data separation between base and compare versions.
    """
    
    def __init__(self, connection_manager, service_registry):
        """
        Initialize all_issues_error_compare workflow coordinator.
        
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
        
        # Load all_issues_error_compare pipeline configuration
        self.pipeline_config = self._load_pipeline_config()
        
        # Initialize business logic modules
        self._initialize_business_logic()

        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

        # Initialize ThreadPoolExecutor for parallel VTC processing (8 workers optimal for Lambda)
        self.executor = ThreadPoolExecutor(max_workers=8)

        self.logger.info(
            "AllIssuesErrorCompareWorkflowCoordinator initialized with parallel processing (8 workers)",
            extra={}
        )
    
    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load all_issues_error_compare pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/all_issues_error_compare.json"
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
                            "affected_days": pre_config.get('affected_device_count_window', 15),
                            "statistical_days": pre_config.get('statistical_analysis_window', 15)
                        },
                        "post_release": {
                            "affected_days": post_config.get('affected_device_count_window', 1),
                            "statistical_days": post_config.get('statistical_analysis_window', 15)
                        }
                    }
                
                # Single consolidated configuration log
                self.logger.info(
                    "Pipeline configuration loaded",
                    extra={
                        "config_path": config_path,
                        "time_windows": time_windows,
                        "algorithm_pre": config.get('decision_modes', {}).get('pre', {}).get('algorithm', 'simplified'),
                        "algorithm_post": config.get('decision_modes', {}).get('post', {}).get('algorithm', '3sigma')
                    }
                )
                
                return config
        except Exception as e:
            self.logger.error(f"Failed to load all_issues_error_compare pipeline config: {e}", extra={})
            # Return default configuration if loading fails
            return {
                "decision_modes": {
                    "pre": {
                        "algorithm": "simplified",
                        "affected_device_count_window": 15,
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
        """Initialize business logic modules for all_issues_error_compare."""
        try:
            # Import metrics calculator
            from shared.ATA.business_logic.all_issues_error_compare.metrics_calculator import AllIssuesErrorCompareMetricsCalculator
            self.metrics_calculator = AllIssuesErrorCompareMetricsCalculator(logger=self.logger)
            
            # Import decision engine
            from shared.ATA.business_logic.all_issues_error_compare.decision_engine import AllIssuesErrorCompareDecisionEngine
            self.decision_engine = AllIssuesErrorCompareDecisionEngine(self.logger)
            
            self.logger.info("Business logic modules initialized for all_issues_error_compare", extra={})
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic modules: {e}", extra={})
            raise
    
    def _fetch_all_issues_data(
        self,
        version_date: str,
        partner: str,
        version: str,
        penetration: Union[str, List[str], None],
        time_window: int,
        run_id: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Fetch all_issues_error_compare data for a SINGLE version only.
        This ensures complete data separation between base and compare versions.
        Returns DataFrame for flat schema data.

        Args:
            version_date: Version-specific date for analysis
            partner: Partner name
            version: Single firmware version to fetch
            penetration: Normalized penetration(s) for filtering
            time_window: Number of days to fetch
            run_id: Optional run identifier for log correlation

        Returns:
            DataFrame with all issues data for the specified version only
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
                "Fetching all_issues data for version",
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
                feature='all_issues_error_compare',
                partner=partner,
                platform=None,  # all_issues doesn't filter by platform
                penetration=penetration,
                run_id=run_id,
            )
            
            # For flat schema, data_fetcher returns DataFrame
            if data is None:
                self.logger.warning(
                    f"No data returned for version '{version}'",
                    extra={"run_id": run_id},
                )
                return pd.DataFrame()
            elif isinstance(data, pd.DataFrame):
                self.logger.debug(
                    f"Fetched {data.shape[0]} rows for version '{version}' (DataFrame format - flat schema)",
                    extra={"run_id": run_id},
                )
                return data
            elif isinstance(data, list):
                # Convert list to DataFrame if needed
                self.logger.debug(
                    f"Fetched {len(data)} documents for version '{version}' (converting to DataFrame)",
                    extra={"run_id": run_id},
                )
                return pd.DataFrame(data) if data else pd.DataFrame()
            else:
                self.logger.warning(
                    f"Unknown data format returned: {type(data)}",
                    extra={"run_id": run_id},
                )
                return pd.DataFrame()
                
        except Exception as e:
            self.logger.error(
                f"Error fetching all_issues data for version '{version}': {e}",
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
            
        # Ensure metrics_date column is datetime
        if 'metrics_date' in df.columns:
            df['metrics_date'] = pd.to_datetime(df['metrics_date'])
        elif 'insert_day' in df.columns:
            # Fallback to insert_day if metrics_date not available
            df['insert_day'] = pd.to_datetime(df['insert_day'])
            date_col = 'insert_day'
        else:
            self.logger.warning("No date column found in DataFrame", extra={})
            return df
            
        date_col = 'metrics_date' if 'metrics_date' in df.columns else 'insert_day'
        
        # Filter based on window
        if window_days == 1:
            # For single day, exact match
            filtered = df[df[date_col].dt.date == reference_date_obj.date()]
        else:
            # For multiple days, use range
            start_date = reference_date_obj - timedelta(days=window_days - 1)
            filtered = df[(df[date_col].dt.date >= start_date.date()) &
                         (df[date_col].dt.date <= reference_date_obj.date())]
        
        self.logger.debug(f"Filtered data from {len(df)} to {len(filtered)} rows for {window_days}-day window")
        return filtered.copy()  # Return a copy to avoid SettingWithCopyWarning
    
    def _execute_all_issues_pipeline(
        self,
        base_raw_df: pd.DataFrame,
        compare_raw_df: pd.DataFrame,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
        penetration_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Execute the all_issues_error_compare pipeline with separated DataFrames.
        For flat schema, no transformation is needed.
        
        Args:
            base_raw_df: Base version DataFrame (already separated)
            compare_raw_df: Compare version DataFrame (already separated)
            vtc_entry: VTC entry being processed
            parameters: Pipeline parameters
            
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
            
            # Filter data to appropriate windows for affected counts using version-specific dates
            if release_type == 'pre':
                # For pre-release, use affected_window (15 days) for averaging
                base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, affected_window)
                compare_affected_df = self._filter_by_date_window(compare_raw_df, compare_version_date, affected_window)
            else:
                # For post-release, use single day for affected counts
                base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, 1)
                compare_affected_df = self._filter_by_date_window(compare_raw_df, compare_version_date, 1)

            # Statistical data - only base version needs historical, compare doesn't
            base_statistical_df = self._filter_by_date_window(base_raw_df, base_version_date, statistical_window)
            # Compare version doesn't need statistical data (3-sigma only uses base stats)
            compare_statistical_df = pd.DataFrame()  # Empty since not needed
            
            # Single consolidated log for data filtering
            self.logger.debug(
                f"Pipeline data filtered",
                extra={
                    "release_type": release_type,
                    "affected_window": affected_window,
                    "statistical_window": statistical_window,
                    "base_affected_rows": len(base_affected_df),
                    "base_statistical_rows": len(base_statistical_df),
                    "compare_affected_rows": len(compare_affected_df),
                    "compare_statistical_rows": len(compare_statistical_df)
                }
            )
            
            # For flat schema (all_issues_error_compare), no transformation is needed
            # The DataFrames are already in the correct format for the metrics calculator
            self.logger.debug("Using flat schema DataFrames directly - no transformation needed", extra={})
            
            # Prepare parameters for metrics calculator
            pipeline_parameters_local = pipeline_parameters if 'pipeline_parameters' in locals() else self.pipeline_config.get('parameters', {}).copy()
            calc_params = {
                'base_raw_data': base_affected_df,  # Separated base DataFrame for affected counts
                'compare_raw_data': compare_affected_df,  # Separated compare DataFrame for affected counts
                'base_statistical_data': base_statistical_df,  # Base DataFrame for statistical calculations
                'base_version': base_version,
                'compare_version': compare_version,
                'base_version_date': base_version_date,  # Version-specific date for base
                'compare_version_date': compare_version_date,  # Version-specific date for compare
                'compare_date': compare_date,  # Keep for backward compatibility
                'partner': partner,
                'vtc_entry': vtc_entry,
                'pipeline_parameters': pipeline_parameters_local,
                'release_type': release_type,
                'affected_window_days': affected_window,
                'statistical_window_days': statistical_window
            }
            
            # Call metrics calculator with separated DataFrames
            metrics_result = self.metrics_calculator.calculate_metrics_separated(**calc_params)
            
            if not metrics_result or not metrics_result.get('raw_details'):
                self.logger.warning(f"No metrics calculated for VTC", extra={})
                return None
                
            # Apply decision rules - include VTC entry for proper mode selection
            pipeline_params = self.pipeline_config.get('parameters', {}).copy()
            pipeline_params['vtc_entry'] = {
                'release_type': vtc_entry.get('release_type'),
                '_id': vtc_entry.get('_id'),
                'comparison_type': vtc_entry.get('comparison_type', 'Date Wise Comparison')
            }
            
            decision_result = self.decision_engine.calculate_decision_for_all_markers(
                metrics_result,
                pipeline_params
            )

            # Filter out internal-only fields from parameters before storage
            # These fields can be used internally but are not needed in final results
            parameters = decision_result.get('parameters', {})
            filtered_parameters = {}
            fields_to_exclude = {'total_marker_count', 'markers_perc'}

            for marker_name, marker_data in parameters.items():
                filtered_marker_data = marker_data.copy()
                if 'metrics' in filtered_marker_data:
                    filtered_metrics = {
                        k: v for k, v in filtered_marker_data['metrics'].items()
                        if k not in fields_to_exclude
                    }
                    filtered_marker_data['metrics'] = filtered_metrics
                filtered_parameters[marker_name] = filtered_marker_data

            # Convert compare_date string to datetime object for proper schema handling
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

            # Create the full ATA result document with proper datetime and timestamp
            result_document = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc={
                    'feature': 'all_issues_error_compare',
                    'metrics_date': compare_date_obj,  # Pass datetime object, not string
                    'xconf_group': xconf_group,
                    'rdk_type': vtc_entry.get('platform', 'rdkb'),
                    'tenant_id': 'comcast',
                    'timestamp': int(datetime.now().timestamp() * 1000)  # Add timestamp field
                },
                vtc_entry=vtc_entry,
                attributes=attributes,
                parameters=filtered_parameters,  # Use filtered parameters without internal fields
                analysis_date=compare_date  # analysis_date can be string
            )
            if result_document is None:
                self.logger.info(
                    "[ALL_ISSUES] Skipping result document because parameters were empty after filtering",
                    extra={
                        "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                        "run_id": vtc_entry.get('run_id'),
                    },
                )
                return None
            
            # Note: Decision is already included in each parameter's metrics,
            # so we don't need to add it at the document level
            
            return result_document
            
        except Exception as e:
            self.logger.error(f"Error executing all_issues pipeline: {e}", exc_info=True)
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
        try:
            vtc_id = str(vtc_entry.get('_id', 'unknown'))
            run_id = vtc_entry.get('run_id', vtc_id)

            apply_gate_wise_override(vtc_entry)
            self.logger.info(
                "Processing VTC with data separation",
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
            
            # Ensure penetration orchestrator is available for subtype handling
            if not hasattr(self, "penetration_orchestrator") or self.penetration_orchestrator is None:
                self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

            # Extract penetration metadata and resolve subtype-aware filter sets
            strategy_metadata = parameters.get("strategy_metadata") if isinstance(parameters, dict) else None
            pen_context = self.penetration_orchestrator.prepare_penetration_context(
                vtc_entry,
                strategy_metadata=strategy_metadata,
            )

            pipeline_parameters = self.pipeline_config.get('parameters', {}).copy()
            pipeline_parameters['penetration_filters'] = pen_context.pipeline_parameters
            pipeline_parameters['penetration_tag_type'] = pen_context.tag_name
            pipeline_parameters['penetration_tag_active'] = pen_context.tag_active
            pipeline_parameters['penetration_tag_type_v1'] = pen_context.tag_name
            pipeline_parameters['penetration_tag_active_v1'] = pen_context.tag_active

            base_fetch_filters = pen_context.base_fetch_filters
            compare_fetch_filters = pen_context.compare_fetch_filters
            
            # Get time windows from configuration
            decision_modes = self.pipeline_config.get('decision_modes', {})
            mode_config = decision_modes.get(release_type, decision_modes.get('post', {}))
            statistical_window = mode_config.get('statistical_analysis_window', 15)
            affected_window = mode_config.get('affected_device_count_window', 1 if release_type == 'post' else 15)

            base_combined_fetch_window = 1 if release_type == 'post' else affected_window
            base_single_fetch_window = statistical_window
            compare_window = 1 if release_type == 'post' else affected_window

            if pen_context.is_base_combined:
                self.logger.info(
                    f"Processing combined base penetration: {pen_context.base_penetration}",
                    extra={"run_id": run_id, "vtc_id": vtc_id},
                )
                def _fetch_base_component(filters: List[str], component_label: str) -> pd.DataFrame:
                    component_data = self._fetch_all_issues_data(
                        base_version_date,
                        partner,
                        base_version,
                        filters,
                        base_combined_fetch_window,
                        run_id=run_id,
                    )

                    if component_data is None or component_data.empty:
                        return pd.DataFrame()

                    version_hint = determine_version_type(base_version, vtc_entry)
                    return tag_dataframe_with_version_info(
                        component_data,
                        vtc_entry,
                        data_source=f"all_issues_component_{component_label}",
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
                        feature_name='all_issues_error_compare',
                    )
                    base_raw_df['_original_penetration'] = pen_context.base_penetration
                    self.logger.debug(
                        "Base aggregation complete",
                        extra={"run_id": run_id, "vtc_id": vtc_id, "rows": len(base_raw_df)},
                    )
                else:
                    base_raw_df = pd.DataFrame()
            else:
                self.logger.debug(
                    "Processing single base penetration",
                    extra={"run_id": run_id, "vtc_id": vtc_id, "penetration": pen_context.base_penetration},
                )
                base_raw_df = self._fetch_all_issues_data(
                    base_version_date,
                    partner,
                    base_version,
                    base_fetch_filters,
                    base_single_fetch_window,
                    run_id=run_id,
                )

            if pen_context.is_compare_combined:
                self.logger.debug(
                    f"Processing combined compare penetration: {pen_context.compare_penetration}",
                    extra={"run_id": run_id, "vtc_id": vtc_id},
                )
                def _fetch_compare_component(filters: List[str], component_label: str) -> pd.DataFrame:
                    component_data = self._fetch_all_issues_data(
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
                        data_source=f"all_issues_component_{component_label}",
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
                        feature_name='all_issues_error_compare',
                    )
                    compare_raw_df['_original_penetration'] = pen_context.compare_penetration
                    self.logger.debug(
                        "Compare aggregation complete",
                        extra={"run_id": run_id, "vtc_id": vtc_id, "rows": len(compare_raw_df)},
                    )
                else:
                    compare_raw_df = pd.DataFrame()
            else:
                compare_raw_df = self._fetch_all_issues_data(
                    compare_version_date,
                    partner,
                    compare_version,
                    compare_fetch_filters,
                    compare_window,
                    run_id=run_id,
                )

            base_raw_df = self._add_data_source_identifiers(base_raw_df, 'base')
            compare_raw_df = self._add_data_source_identifiers(compare_raw_df, 'compare')
            
            # Validate data separation (using DataFrames)
            if not self._validate_data_separation(base_raw_df, compare_raw_df):
                self.logger.error(
                    "Data separation validation failed",
                    extra={"run_id": run_id, "vtc_id": vtc_id},
                )
                return None
            
            # Single consolidated log for data fetching
            self.logger.info(
                f"Data fetched and validated",
                extra={
                    "run_id": run_id,
                    "vtc_id": vtc_id,
                    "base_version": base_version,
                    "base_rows": len(base_raw_df),
                    "base_penetration": pen_context.base_penetration,
                    "compare_version": compare_version,
                    "compare_rows": len(compare_raw_df),
                    "compare_penetration": pen_context.compare_penetration,
                    "base_filters": pen_context.base_filters,
                    "compare_filters": pen_context.compare_filters,
                    "penetration_tag_type": pen_context.tag_name,
                    "penetration_tag_active": pen_context.tag_active,
                    "window_days": statistical_window,
                    "data_separation_valid": True,
                }
            )
            # Execute pipeline with separated DataFrames
            result = self._execute_all_issues_pipeline(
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
    
    def process_vtc_entries(self, vtc_entries: List[Dict[str, Any]],
                           parameters: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries in parallel using ThreadPoolExecutor.

        Args:
            vtc_entries: List of VTC entries to process
            parameters: Processing parameters

        Returns:
            List of processed results
        """
        results = []
        processing_stats = {"successful": 0, "failed": 0}

        import time
        overall_start = time.time()

        # Early exit if no VTC entries
        if not vtc_entries:
            self.logger.warning("No VTC entries to process", extra={})
            return results

        self.logger.info(
            f"Starting PARALLEL processing of {len(vtc_entries)} VTC entries (8 workers)",
            extra={}
        )

        shared_parameters = dict(parameters or {})
        # Ensure no residual bulk dataset parameter is reused; per-VTC fetching is authoritative.
        shared_parameters.pop("bulk_daily_metrics", None)

        # Submit all VTC processing tasks to thread pool
        futures = {}
        for i, vtc_entry in enumerate(vtc_entries, 1):
            vtc_id = vtc_entry.get("_id", f"unknown_{i}")
            future = self.executor.submit(
                self.process_single_vtc_entry, vtc_entry, dict(shared_parameters)
            )
            futures[future] = {"index": i, "vtc_id": vtc_id, "vtc_entry": vtc_entry}

        self.logger.info(f"Submitted {len(futures)} VTC processing tasks to thread pool", extra={})

        # Collect results as they complete
        for future in as_completed(futures):
            task_info = futures[future]
            vtc_id = task_info["vtc_id"]
            index = task_info["index"]

            try:
                result = future.result()
                if result:
                    results.append(result)
                    processing_stats["successful"] += 1
                else:
                    processing_stats["failed"] += 1
            except Exception as e:
                processing_stats["failed"] += 1
                self.logger.error(
                    f"VTC {index}/{len(vtc_entries)} failed (vtc_id={vtc_id}): {e}",
                    exc_info=True
                )

        processing_time = (time.time() - overall_start) * 1000  # Convert to ms

        # Processing summary log
        self.logger.info(
            f"AllIssuesErrorCompare PARALLEL Processing Complete",
            extra={
                "vtc_entries_total": len(vtc_entries),
                "vtc_entries_successful": processing_stats["successful"],
                "vtc_entries_failed": processing_stats["failed"],
                "processing_time_ms": round(processing_time, 2),
                "parallel_workers": 8
            }
        )
        return results