"""
AAMP Error Workflow Coordinator

This module provides dedicated orchestration for the aamp_error feature,
following the all_issues_error_compare pattern for complete data separation.

Key responsibilities:
- Complete separation between base and compare data fetching
- Data source identifiers for traceability
- DataFrame validation throughout pipeline
- 15-day time window management for statistics
- Marker-level aggregation support
"""

from typing import Dict, Any, Optional, List, Tuple
import pandas as pd
from datetime import datetime, timedelta
import json
import uuid
import logging

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger, log_operation, set_vtc_context, clear_vtc_context
from shared.ATA.orchestration.penetration_utils import (
    normalize_penetration,
    is_combined_penetration,
    split_penetration,
    normalize_penetration_components,
    apply_gate_wise_override,
    resolve_xconf_group_from_vtc
)
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_results,
    aggregate_penetration_metrics
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver


class AAMPErrorWorkflowCoordinator:
    """
    Dedicated workflow coordinator for aamp_error feature.
    Ensures complete data separation between base and compare versions.
    """
    
    def __init__(self, connection_manager, service_registry):
        """
        Initialize aamp_error workflow coordinator.
        
        Args:
            connection_manager: Database connection manager
            service_registry: Service registry for dependency injection
        """
        self.connection_manager = connection_manager
        self.service_registry = service_registry
        
        # Use StructuredLogger for consistency
        self.logger = logger or powertools_logger
        
        self.data_fetcher = service_registry.get_service("data_fetcher")
        
        # Initialize schema transformer for data processing
        self.schema_transformer = SchemaTransformer()
        
        # Load aamp_error pipeline configuration
        self.pipeline_config = self._load_pipeline_config()
        
        # Initialize business logic modules
        self._initialize_business_logic()
        
        self.logger.info("AAMPErrorWorkflowCoordinator initialized with complete data separation", extra={})
    
    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load aamp_error pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/aamp_error.json"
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
                
                self.logger.info(
                    "AAMP Error pipeline configuration loaded",
                    extra={
                        "config_path": config_path,
                        "time_windows": time_windows,
                        "threshold": config.get('parameters', {}).get('percentage_threshold', 30),
                        "algorithm_pre": pre_config.get('algorithm', 'simplified'),
                        "algorithm_post": post_config.get('algorithm', '3sigma')
                    }
                )
                
                return config
                
        except FileNotFoundError:
            self.logger.warning(f"Configuration file not found: {config_path}, using defaults")
            # Return default configuration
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
                },
                "parameters": {
                    "percentage_threshold": 30.0
                }
            }
        except json.JSONDecodeError as e:
            self.logger.error(f"Error parsing configuration: {e}", extra={})
            raise
    
    def _initialize_business_logic(self):
        """Initialize business logic components."""
        try:
            # Import business logic modules
            from shared.ATA.business_logic.aamp_error.metrics_calculator import AAMPErrorMetricsCalculator
            from shared.ATA.business_logic.aamp_error.decision_engine import AAMPErrorDecisionEngine
            
            # Initialize with logger
            self.metrics_calculator = AAMPErrorMetricsCalculator(logger=self.logger)
            self.decision_engine = AAMPErrorDecisionEngine(logger=self.logger)
            
            self.logger.debug("AAMP Error business logic modules initialized", extra={})
            
        except ImportError as e:
            self.logger.error(f"Failed to import business logic modules: {e}", extra={})
            # Fall back to None, will be created when needed
            self.metrics_calculator = None
            self.decision_engine = None
    
    def process_single_vtc_entry(self, vtc_entry: Dict, parameters: Dict) -> Dict:
        """
        Process a single VTC entry with complete data separation.

            apply_gate_wise_override(vtc_entry)
        CRITICAL: Fetches base and compare data in completely separate queries
        to prevent any cross-version contamination.

        Args:
            vtc_entry: VTC entry containing version information
            parameters: Processing parameters including feature, partner, platform

        Returns:
            Dict with analysis results
        """
        # Add VTC context to all logs within this method
        set_vtc_context(vtc_entry)
        try:
            # Extract VTC metadata
            base_version = vtc_entry.get('base_version')
            compare_version = vtc_entry.get('compare_version')
            compare_date_str = vtc_entry.get('compare_date')
            partner = parameters.get('partner', vtc_entry.get('partner', ''))
            platform = parameters.get('platform', vtc_entry.get('platform', ''))

            # Extract and normalize penetrations
            base_penetration = vtc_entry.get('base_penetration', '')
            current_penetration = vtc_entry.get('current_penetration', '')

            # Resolve version-specific dates
            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)

            # Convert date strings to datetime
            if isinstance(compare_date_str, str):
                compare_date = datetime.strptime(compare_date_str, '%Y-%m-%d')
            else:
                compare_date = compare_date_str

            # Parse version-specific dates
            base_version_date = resolved_dates['base_version_date']
            compare_version_date = resolved_dates['compare_version_date']
            if isinstance(base_version_date, str):
                base_date = datetime.strptime(base_version_date, '%Y-%m-%d')
            else:
                base_date = base_version_date
            if isinstance(compare_version_date, str):
                compare_date_obj = datetime.strptime(compare_version_date, '%Y-%m-%d')
            else:
                compare_date_obj = compare_version_date
            
            # Determine time windows based on release type
            release_type = vtc_entry.get('release_type', 'post')
            time_windows = self._resolve_time_windows(release_type)

            # Fix 2: Date Window Adjustment for Combined Penetrations (Post-Release)
            # Adjust windows for combined penetrations to prevent data loss
            base_statistical_window = time_windows['statistical']
            if release_type == 'post' and base_penetration and is_combined_penetration(base_penetration):
                base_statistical_window = 1  # CRITICAL: Only 1 day for post-release combined penetrations
                self.logger.info(f"📊 Using 1-day window for post-release combined base penetration: {base_penetration}", extra={})

            compare_window = 1 if release_type == 'post' else time_windows['affected']
            if release_type == 'post' and current_penetration and is_combined_penetration(current_penetration):
                compare_window = 1  # CRITICAL: Only 1 day for post-release combined penetrations
                self.logger.info(f"📊 Using 1-day window for post-release combined compare penetration: {current_penetration}", extra={})
            
            self.logger.info(
                f"Processing AAMP Error VTC: base={base_version}, compare={compare_version}, "
                f"date={compare_date_str}, release_type={release_type}, "
                f"base_pen={base_penetration}, compare_pen={current_penetration}"
            )
            
            # CRITICAL: Separate data fetching for complete isolation
            # Fetch base version data with version-specific date and penetration support
            base_data = self._fetch_version_data(
                version=base_version,
                date=base_date,
                window_days=base_statistical_window,
                partner=partner,
                platform=platform,
                feature='aamp_error',
                penetration=base_penetration,
                vtc_entry=vtc_entry
            )

            # Fetch compare version data with version-specific date and penetration support
            compare_data = self._fetch_version_data(
                version=compare_version,
                date=compare_date_obj,
                window_days=compare_window,
                partner=partner,
                platform=platform,
                feature='aamp_error',
                penetration=current_penetration,
                vtc_entry=vtc_entry
            )
            
            # Add data source identifiers for traceability
            if not base_data.empty:
                base_data = self._add_data_source_identifiers(base_data, 'base')
            if not compare_data.empty:
                compare_data = self._add_data_source_identifiers(compare_data, 'compare')
            
            # Validate data separation
            if not self._validate_data_separation(base_data, compare_data):
                raise ValueError("Data separation validation failed - versions may be mixed")
            
            # Combine for processing (maintaining identifiers)
            if base_data.empty and compare_data.empty:
                self.logger.warning("No data found for either version", extra={})
                combined_data = pd.DataFrame()
            else:
                combined_data = pd.concat([base_data, compare_data], ignore_index=True)
            
            # Process through pipeline with resolved dates
            parameters_with_dates = {**parameters, 'resolved_dates': resolved_dates}
            result = self._process_through_pipeline(
                combined_data, vtc_entry, parameters_with_dates, time_windows
            )
            
            return result

        except Exception as e:
            self.logger.error(f"Error processing AAMP Error VTC: {str(e)}")
            raise
        finally:
            # Clean up VTC context to prevent bleeding into next VTC
            clear_vtc_context()

    def _normalize_penetration_for_query(self, penetration: str) -> Optional[str]:
        """
        Normalize penetration for database query.

        Args:
            penetration: Raw penetration string

        Returns:
            Normalized penetration or None
        """
        if not penetration or penetration.lower() in ['none', 'null', '']:
            return None
        return normalize_penetration(penetration)
    
    def _fetch_version_data(self, version: str, date: datetime, window_days: int,
                           partner: str, platform: str, feature: str,
                           penetration: str = None, vtc_entry: Dict[str, Any] = None) -> pd.DataFrame:
        """
        Fetch data for a specific version with time window and penetration support.

        Args:
            version: Firmware version to fetch
            date: Compare date
            window_days: Number of days to fetch
            partner: Partner filter
            platform: Platform filter
            feature: Feature name (aamp_error)
            penetration: Penetration filter (may be combined)
            vtc_entry: VTC entry for device counts

        Returns:
            DataFrame with version data
        """
        try:
            # Calculate date range
            end_date = date
            start_date = date - timedelta(days=window_days - 1)

            self.logger.debug(
                f"Fetching AAMP Error data: version={version}, "
                f"dates={start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}, "
                f"penetration={penetration}"
            )

            # Check if this is a combined penetration
            if penetration and is_combined_penetration(penetration):
                components = split_penetration(penetration)
                self.logger.info(f"📊 Fetching AAMP Error data for combined penetration: {penetration} → {components}", extra={})

                # Fetch data for each component
                component_results = []
                for component in components:
                    normalized_component = normalize_penetration(component)
                    self.logger.info(f"  Fetching component: {component} → {normalized_component}", extra={})

                    component_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                        versions=[version],
                        start_date=start_date,
                        end_date=end_date,
                        feature=feature,
                        partner=partner.lower() if partner else None,
                        platform=platform,
                        penetration=normalized_component
                    )

                    # Handle different return types
                    if isinstance(component_data, list):
                        component_data = pd.DataFrame(component_data) if component_data else pd.DataFrame()
                    elif component_data is None:
                        component_data = pd.DataFrame()

                    if not component_data.empty:
                        # Transform to legacy schema if needed
                        if 'parameters' in component_data.columns:
                            component_data = self.schema_transformer._transform_modern_to_legacy_schema(
                                component_data
                            )
                        component_results.append(component_data)

                # Aggregate using centralized function
                if component_results:
                    # Get VTC total device count
                    if 'base' in version.lower() or penetration == vtc_entry.get('base_penetration', ''):
                        total_devices = vtc_entry.get('base_total_device_count', 0) if vtc_entry else 0
                    else:
                        total_devices = vtc_entry.get('compare_total_device_count', 0) if vtc_entry else 0

                    # Aggregate with correct percentage calculation
                    data = aggregate_penetration_metrics(
                        component_dataframes=component_results,
                        vtc_total_devices=total_devices,
                        feature_name=feature
                    )
                    self.logger.info(f"✅ Aggregated {len(component_results)} components into {len(data)} rows")
                else:
                    data = pd.DataFrame()
                    self.logger.warning(f"No data found for any components of {penetration}", extra={})
            else:
                # Single penetration - existing logic with penetration support
                normalized_penetration = normalize_penetration(penetration) if penetration else None

                data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[version],  # SINGLE VERSION ONLY - ensures data separation
                    start_date=start_date,
                    end_date=end_date,
                    feature=feature,
                    partner=partner.lower() if partner else None,
                    platform=platform,
                    penetration=normalized_penetration
                )
            
            # The enhanced method returns data directly as DataFrame
            if data is None:
                self.logger.warning(f"No data returned for version '{version}'", extra={})
                return pd.DataFrame()
            elif isinstance(data, pd.DataFrame):
                self.logger.debug(f"Fetched {data.shape[0]} rows for version '{version}' (DataFrame format)")
                # Transform to legacy schema if needed
                if not data.empty and 'parameters' in data.columns:
                    # Modern schema, transform to legacy
                    data = self.schema_transformer._transform_modern_to_legacy_schema(
                        data
                    )
                return data
            elif isinstance(data, list):
                # Convert list to DataFrame if needed
                self.logger.debug(f"Fetched {len(data)} documents for version '{version}' (converting to DataFrame)")
                df = pd.DataFrame(data) if data else pd.DataFrame()
                # Transform if needed
                if not df.empty and 'parameters' in df.columns:
                    df = self.schema_transformer._transform_modern_to_legacy_schema(
                        df
                    )
                return df
            else:
                self.logger.warning(f"Unknown data format returned: {type(data)}")
                return pd.DataFrame()
            
        except Exception as e:
            self.logger.error(f"Error fetching version data: {e}", extra={})
            return pd.DataFrame()
    
    def _add_data_source_identifiers(self, df: pd.DataFrame, source: str) -> pd.DataFrame:
        """
        Add traceability identifiers to DataFrame.
        
        Args:
            df: DataFrame to add identifiers to
            source: Data source ('base' or 'compare')
            
        Returns:
            DataFrame with added identifiers
        """
        if df.empty:
            return df
            
        df = df.copy()
        df['_data_source'] = source
        df['_doc_id'] = df.apply(lambda x: f"{source}_{uuid.uuid4().hex[:8]}", axis=1)
        
        self.logger.debug(f"Added data source identifiers: source={source}, rows={len(df)}")
        
        return df
    
    def _validate_data_separation(self, base_df: pd.DataFrame, compare_df: pd.DataFrame) -> bool:
        """
        Ensure complete data separation between versions.
        
        Args:
            base_df: Base version DataFrame
            compare_df: Compare version DataFrame
            
        Returns:
            bool: True if data is properly separated
        """
        # Handle empty DataFrames
        if base_df.empty and compare_df.empty:
            return True
        
        # Check that data sources are properly tagged
        if not base_df.empty:
            if '_data_source' not in base_df.columns:
                self.logger.error("Base DataFrame missing _data_source column", extra={})
                return False
            if not all(base_df['_data_source'] == 'base'):
                self.logger.error("Base DataFrame contains mixed data sources", extra={})
                return False
        
        if not compare_df.empty:
            if '_data_source' not in compare_df.columns:
                self.logger.error("Compare DataFrame missing _data_source column", extra={})
                return False
            if not all(compare_df['_data_source'] == 'compare'):
                self.logger.error("Compare DataFrame contains mixed data sources", extra={})
                return False
        
        self.logger.debug("Data separation validation passed", extra={})
        return True
    
    def _resolve_time_windows(self, release_type: str) -> Dict:
        """
        Resolve time windows based on release type.
        
        Args:
            release_type: Type of release (pre/post)
            
        Returns:
            Dict with affected and statistical window days
        """
        decision_modes = self.pipeline_config.get('decision_modes', {})
        
        if release_type in decision_modes:
            mode_config = decision_modes[release_type]
        else:
            mode_config = decision_modes.get('default', decision_modes.get('post', {}))
        
        windows = {
            'affected': mode_config.get('affected_device_count_window', 1),
            'statistical': mode_config.get('statistical_analysis_window', 15)
        }
        
        self.logger.debug(
            f"Resolved time windows for release_type={release_type}: "
            f"affected={windows['affected']} days, statistical={windows['statistical']} days"
        )
        
        return windows
    
    def _process_through_pipeline(self, combined_data: pd.DataFrame, vtc_entry: Dict,
                                 parameters: Dict, time_windows: Dict) -> Dict:
        """
        Process combined data through the analysis pipeline.
        
        Args:
            combined_data: Combined DataFrame with base and compare data
            vtc_entry: VTC entry metadata
            parameters: Processing parameters
            time_windows: Time window configuration
            
        Returns:
            Dict with analysis results
        """
        try:
            # Ensure business logic modules are initialized
            if self.metrics_calculator is None or self.decision_engine is None:
                self._initialize_business_logic()
            
            # Prepare pipeline parameters
            pipeline_params = self.pipeline_config.get('parameters', {}).copy()
            pipeline_params.update({
                'affected_device_count_window': time_windows['affected'],
                'statistical_analysis_window': time_windows['statistical'],
                'decision_modes': self.pipeline_config.get('decision_modes', {}),
                'decision_mode_field': self.pipeline_config.get('decision_mode_field', 'release_type'),
                'vtc_entry': vtc_entry
            })
            
            # Extract resolved dates from parameters
            resolved_dates = parameters.get('resolved_dates', {})

            # Step 1: Calculate metrics with version-specific dates
            metrics_result = self.metrics_calculator.calculate_metrics(
                raw_data=combined_data,
                base_version=vtc_entry.get('base_version'),
                compare_version=vtc_entry.get('compare_version'),
                compare_date=vtc_entry.get('compare_date'),
                base_version_date=resolved_dates.get('base_version_date', vtc_entry.get('compare_date')),
                compare_version_date=resolved_dates.get('compare_version_date', vtc_entry.get('compare_date')),
                partner=parameters.get('partner'),
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_params
            )
            
            # Step 2: Apply decision rules
            decision_result = self.decision_engine.calculate_decision_for_all_markers(
                metrics_result=metrics_result,
                pipeline_parameters=pipeline_params
            )
            
            # Step 3: Build proper ATA result document using schema
            # Import the schema module
            from shared.ATA.ata_result_schema import ATAResultSchema
            from shared.ATA.orchestration.penetration_utils import normalize_penetration
            
            # Convert compare_date string to datetime object for proper schema handling
            compare_date = vtc_entry.get('compare_date')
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

            # Determine xconf_group - ALWAYS use base_penetration
            xconf_group = resolve_xconf_group_from_vtc(vtc_entry)
            
            # Create the full ATA result document with proper datetime and timestamp
            result_document = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc={
                    'feature': 'aamp_error',
                    'metrics_date': compare_date_obj,  # Pass datetime object, not string
                    'xconf_group': xconf_group,
                    'rdk_type': vtc_entry.get('platform', 'rdkb'),
                    'tenant_id': 'comcast',
                    'timestamp': int(datetime.now().timestamp() * 1000)  # Add timestamp field
                },
                vtc_entry=vtc_entry,
                attributes=attributes,
                parameters=decision_result.get('parameters', {}),
                analysis_date=compare_date  # analysis_date can be string
            )
            if result_document is None:
                self.logger.warning(
                    "AAMP Error: Skipping result document because parameters were empty after filtering",
                    extra={
                        "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                        "run_id": vtc_entry.get('run_id'),
                    },
                )
                return None

            return result_document
            
        except Exception as e:
            import traceback
            self.logger.error(f"Error processing through pipeline: {e}", extra={})
            self.logger.error(f"Full traceback: {traceback.format_exc()}")
            # Return None to indicate error - caller will handle appropriately
            return None
    
    def execute(self, parameters: Dict) -> Dict:
        """
        Execute the AAMP Error analysis workflow.
        
        This is the main entry point called by the orchestration layer.
        
        Args:
            parameters: Execution parameters including VTC entries
            
        Returns:
            Dict with complete analysis results
        """
        try:
            # Extract VTC entries
            vtc_entries = parameters.get('vtc_entries', [])
            
            if not vtc_entries:
                self.logger.warning("No VTC entries provided", extra={})
                return {
                    'decision': 'No Data',
                    'parameters': {},  # Empty dict for consistency
                    'metadata': {'message': 'No VTC entries to process'}
                }
            
            # Process first VTC entry (single VTC mode)
            # In production, this could be extended to process multiple VTCs
            vtc_entry = vtc_entries[0] if isinstance(vtc_entries, list) else vtc_entries
            
            result = self.process_single_vtc_entry(vtc_entry, parameters)
            
            return result
            
        except Exception as e:
            self.logger.error(f"Error executing AAMP Error workflow: {e}", extra={})
            raise
    
    def process_vtc_entries(self, vtc_entries: List[Dict], parameters: Dict) -> List[Dict]:
        """
        Process multiple VTC entries through the AAMP Error pipeline.
        
        This method is called by ata_main_service when feature == 'aamp_error'.
        It processes each VTC entry separately to ensure complete data isolation.
        
        Args:
            vtc_entries: List of VTC entries to process
            parameters: Processing parameters
            
        Returns:
            List of processed results with AAMP error analysis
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
        
        for vtc_entry in vtc_entries:
            try:
                result = self.process_single_vtc_entry(vtc_entry, parameters)
                if result:
                    results.append(result)
                    processing_stats["successful"] += 1
                    
                    # Collect marker statistics from result
                    if 'parameters' in result:
                        if isinstance(result['parameters'], list):
                            # Parameters is a list of markers
                            processing_stats["total_markers_processed"] += len(result['parameters'])
                            for marker_data in result['parameters']:
                                if isinstance(marker_data, dict):
                                    decision = marker_data.get('metrics', {}).get('decision', 'Go')
                                    processing_stats["decisions"][decision] = processing_stats["decisions"].get(decision, 0) + 1
                        elif isinstance(result['parameters'], dict):
                            # Parameters is a dict of markers
                            processing_stats["total_markers_processed"] += len(result['parameters'])
                            for marker_name, marker_data in result['parameters'].items():
                                if isinstance(marker_data, dict):
                                    decision = marker_data.get('metrics', {}).get('decision', 'Go')
                                    processing_stats["decisions"][decision] = processing_stats["decisions"].get(decision, 0) + 1
                else:
                    processing_stats["failed"] += 1
            except Exception as e:
                processing_stats["failed"] += 1
                processing_stats["skipped_reasons"][str(e)] = processing_stats["skipped_reasons"].get(str(e), 0) + 1
                self.logger.error(f"Error processing VTC entry: {e}", extra={})
        
        processing_time = (time.time() - overall_start) * 1000  # Convert to ms
        
        # Single consolidated log
        self.logger.info(
            f"AAMP Error Processing Summary: "
            f"vtc_entries_total={len(vtc_entries)}, "
            f"successful={processing_stats['successful']}, "
            f"failed={processing_stats['failed']}, "
            f"markers_analyzed={processing_stats['total_markers_processed']}, "
            f"go_decisions={processing_stats['decisions'].get('Go', 0)}, "
            f"no_go_decisions={processing_stats['decisions'].get('No Go', 0)}, "
            f"processing_time_ms={processing_time:.2f}"
        )
        
        return results