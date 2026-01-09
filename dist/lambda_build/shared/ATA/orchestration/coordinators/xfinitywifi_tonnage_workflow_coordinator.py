#!/usr/bin/env python3
"""
XfinityWifi_Tonnage Workflow Coordinator

This module provides dedicated orchestration for the XfinityWifi_Tonnage feature,
achieving full parity with all_issues_error_compare for clean data separation and maintainability.

Key responsibilities:
- Separate base/compare data fetching to prevent contamination
- Respect time windows from configuration (pre-release: 60 days, post-release: 1 day)
- Add data source identifiers for traceability
- Validate data separation throughout the pipeline
- Handle datetime objects properly (not strings)
- Populate missing platform fields
"""

from typing import Dict, Any, Optional, List, Union
import pandas as pd
from datetime import datetime, timedelta
import json
import uuid

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger, log_operation
from shared.ATA.orchestration.penetration_utils import (
    normalize_penetration,
    is_combined_penetration,
    split_penetration,
    normalize_penetration_components,
    resolve_xconf_group_from_vtc
)
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_results,
    aggregate_penetration_metrics
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory


class XfinityWifiTonnageWorkflowCoordinator:
    """
    Dedicated workflow coordinator for XfinityWifi_Tonnage feature.
    Ensures complete data separation between base and compare versions.
    Achieves full parity with AllIssuesErrorCompareWorkflowCoordinator.
    """

    def __init__(self, connection_manager, service_registry):
        """
        Initialize XfinityWifi_Tonnage workflow coordinator.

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

        # Load XfinityWifi_Tonnage pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize business logic modules
        self._initialize_business_logic()

        self.logger.info("XfinityWifiTonnageWorkflowCoordinator initialized with data separation", extra={})

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load XfinityWifi_Tonnage pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/XfinityWifi_Tonnage.json"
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
            self.logger.error(f"Failed to load pipeline config: {e}", extra={})
            # Return default config
            return {
                "decision_modes": {
                    "pre": {"algorithm": "simplified", "affected_device_count_window": 60, "statistical_analysis_window": 15},
                    "post": {"algorithm": "3sigma", "affected_device_count_window": 1, "statistical_analysis_window": 15},
                    "default": {"algorithm": "simplified", "affected_device_count_window": 1, "statistical_analysis_window": 15}
                },
                "parameters": {}
            }

    def _initialize_business_logic(self):
        """Initialize business logic modules for XfinityWifi_Tonnage."""
        try:
            from shared.ATA.business_logic.XfinityWifi_Tonnage.metrics_calculator import XfinityWifiTonnageMetricsCalculator
            from shared.ATA.business_logic.XfinityWifi_Tonnage.decision_engine import XfinityWifiTonnageDecisionEngine

            self.metrics_calculator = XfinityWifiTonnageMetricsCalculator(logger=self.logger)
            self.decision_engine = XfinityWifiTonnageDecisionEngine(logger=self.logger)

            self.logger.info("Business logic modules initialized successfully", extra={})
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic modules: {e}", extra={})
            raise

    def _normalize_penetration_for_query(self, penetration: str) -> Union[str, List[str], None]:
        """
        Normalize penetration for database queries (matching all_issues_error_compare pattern).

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
            self.logger.debug(f"Combined penetration normalized: {penetration} → {normalized}", extra={})
            return normalized
        else:
            # Single penetration normalization
            normalized = normalize_penetration(penetration)
            self.logger.debug(f"Single penetration normalized: {penetration} → {normalized}", extra={})
            return normalized

    def process_vtc_entries(self, vtc_entries: List[Dict[str, Any]],
                          parameters_dict: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries and return analysis results.

        Args:
            vtc_entries: List of VTC entries to process
            parameters_dict: Parameters including bulk daily metrics

        Returns:
            List of analysis result documents
        """
        all_results = []

        for vtc_entry in vtc_entries:
            try:
                # Create event from parameters and VTC entry
                event = {
                    'feature': parameters_dict.get('feature', 'XfinityWifi_Tonnage'),
                    'platform': parameters_dict.get('platform') or vtc_entry.get('platform'),
                    'partner': parameters_dict.get('partner') or vtc_entry.get('partner'),
                    'compare_date': vtc_entry.get('compare_date')
                }

                # Execute workflow for this VTC
                result = self.execute_workflow(event, vtc_entry, self.pipeline_config.get('parameters', {}))

                # Add result if it's not None (matching all_issues_error_compare pattern)
                if result:
                    all_results.append(result)

            except Exception as e:
                self.logger.error(f"Failed to process VTC entry: {e}", extra={})
                error_result = self._build_error_result(vtc_entry, event, str(e))
                all_results.append(error_result)

        return all_results

    def execute_workflow(self, event: Dict[str, Any], vtc_entry: Dict[str, Any],
                        pipeline_parameters: Dict[str, Any] = None) -> Optional[Dict[str, Any]]:
        """
        Execute the XfinityWifi_Tonnage workflow with complete data separation.

        Args:
            event: Event parameters
            vtc_entry: VTC entry with version information
            pipeline_parameters: Pipeline configuration parameters

        Returns:
            Analysis result document or None if no data
        """
        pipeline_parameters = pipeline_parameters or {}
        event = event or {}

        comparison_type = vtc_entry.get('comparison_type', 'Date Wise Comparison')
        release_type = vtc_entry.get('release_type', 'post')
        run_id = vtc_entry.get('run_id', str(vtc_entry.get('_id', 'unknown')))

        strategy = ComparisonStrategyFactory.get_strategy(comparison_type)
        strategy_prepared = strategy.prepare_vtc_entry(vtc_entry)
        strategy_metadata = strategy.get_comparison_metadata(vtc_entry)
        strategy_windows = strategy.get_data_windows(release_type, self.pipeline_config)

        if strategy_prepared:
            self.logger.info(
                "[STRATEGY] %s override applied for run_id=%s",
                comparison_type,
                run_id
            )

        self.logger.info(
            "[XfinityWifi DEBUG] execute_workflow invoked",
            extra={
                "base_version": vtc_entry.get('base_version'),
                "compare_version": vtc_entry.get('compare_version'),
                "release_type": release_type,
                "compare_date": event.get('compare_date')
            }
        )

        compare_date_str = event.get('compare_date')
        compare_date = datetime.strptime(compare_date_str, "%Y-%m-%d") if isinstance(compare_date_str, str) else compare_date_str

        partner = event.get('partner') or vtc_entry.get('partner')
        partner_normalized = partner.lower() if partner else None
        platform = event.get('platform') or vtc_entry.get('platform')
        feature = event.get('feature', 'XfinityWifi_Tonnage')

        base_version = vtc_entry.get('base_version', '')
        compare_version = vtc_entry.get('compare_version', '')

        resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
        base_version_date = resolved_dates.get('base_version_date') or compare_date
        compare_version_date = resolved_dates.get('compare_version_date') or compare_date

        if isinstance(base_version_date, str):
            base_version_date = pd.to_datetime(base_version_date)
        if isinstance(compare_version_date, str):
            compare_version_date = pd.to_datetime(compare_version_date)

        base_penetration = vtc_entry.get('base_penetration', '')
        current_penetration = vtc_entry.get('current_penetration', '')

        temporal_config = None
        base_date_string = self._to_date_string(base_version_date)
        compare_date_string = self._to_date_string(compare_version_date)
        if base_date_string and compare_date_string:
            temporal_config = strategy.should_use_compare_historical(base_date_string, compare_date_string)
            if temporal_config.get('use_compare_historical'):
                self.logger.warning(
                    "[STRATEGY] Temporal asymmetry detected for run_id=%s: %s",
                    run_id,
                    temporal_config.get('warning', '')
                )

        time_windows = self._resolve_time_windows(release_type, pipeline_parameters, strategy_windows)
        affected_window = time_windows.get('affected', 1)
        statistical_window = time_windows.get('statistical', 15)

        self.logger.info(
            f"✅ XfinityWifi_Tonnage: Processing VTC - base='{base_version}' vs compare='{compare_version}'",
            extra={
                "release_type": release_type,
                "affected_window": affected_window,
                "statistical_window": statistical_window,
                "base_version_date": base_date_string,
                "compare_version_date": compare_date_string,
                "base_penetration": base_penetration,
                "current_penetration": current_penetration
            }
        )

        base_window = max(affected_window, statistical_window)
        compare_window = base_window

        if release_type == 'post' and base_penetration and is_combined_penetration(base_penetration):
            base_window = affected_window
            self.logger.info(
                "📊 Using %s-day window for post-release combined base penetration: %s",
                affected_window,
                base_penetration
            )

        if release_type == 'post' and current_penetration and is_combined_penetration(current_penetration):
            compare_window = affected_window
            self.logger.info(
                "📊 Using %s-day window for post-release combined compare penetration: %s",
                affected_window,
                current_penetration
            )

        base_data = self._fetch_version_data(
            version=base_version,
            version_date=base_version_date,
            window_days=base_window,
            feature=feature,
            partner=partner_normalized,
            platform=platform,
            data_source='base',
            penetration=base_penetration,
            vtc_entry=vtc_entry
        )

        compare_data = self._fetch_version_data(
            version=compare_version,
            version_date=compare_version_date,
            window_days=compare_window,
            feature=feature,
            partner=partner_normalized,
            platform=platform,
            data_source='compare',
            penetration=current_penetration,
            vtc_entry=vtc_entry
        )

        if not self._validate_separation(base_data, compare_data):
            self.logger.warning("⚠️ Data separation validation failed", extra={})

        if (base_data is None or len(base_data) == 0) and (compare_data is None or len(compare_data) == 0):
            self.logger.warning("No data found for either version", extra={})
            return None

        pipeline_params = self._build_pipeline_parameters(
            pipeline_parameters,
            time_windows,
            vtc_entry,
            strategy_metadata,
            temporal_config,
            strategy_windows,
            event
        )

        metrics_result = self.metrics_calculator.calculate_metrics_separated(
            base_data=base_data,
            compare_data=compare_data,
            base_version=base_version,
            compare_version=compare_version,
            base_version_date=base_version_date,
            compare_version_date=compare_version_date,
            compare_date=compare_date,
            partner=partner_normalized,
            platform=platform,
            vtc_entry=vtc_entry,
            pipeline_parameters=pipeline_params
        )

        decision_result = self.decision_engine.calculate_decision_for_all_markers(
            metrics_result=metrics_result,
            pipeline_parameters=pipeline_params
        )

        return self._build_result_document(
            decision_result=decision_result,
            vtc_entry=vtc_entry,
            event=event,
            metrics_result=metrics_result
        )

    @staticmethod
    def _to_date_string(value: Optional[Union[str, datetime]]) -> Optional[str]:
        if isinstance(value, pd.Timestamp):
            return value.strftime('%Y-%m-%d')
        if isinstance(value, datetime):
            return value.strftime('%Y-%m-%d')
        if isinstance(value, str):
            return value.split('T')[0]
        return None

    def _resolve_time_windows(
        self,
        release_type: str,
        parameters: Dict[str, Any],
        strategy_windows: Optional[Dict[str, int]] = None
    ) -> Dict[str, int]:
        if strategy_windows:
            affected = strategy_windows.get('affected')
            statistical = strategy_windows.get('statistical')
            if affected is not None and statistical is not None:
                return {
                    'affected': affected,
                    'statistical': statistical
                }

        decision_modes = self.pipeline_config.get('decision_modes', {})
        mode_config = decision_modes.get(release_type, decision_modes.get('default', {}))

        affected_window = mode_config.get('affected_device_count_window', mode_config.get('time_window', 1))
        statistical_window = mode_config.get('statistical_analysis_window', mode_config.get('time_window', 15))

        return {
            'affected': affected_window,
            'statistical': statistical_window
        }

    def _build_pipeline_parameters(
        self,
        base_parameters: Dict[str, Any],
        time_windows: Dict[str, int],
        vtc_entry: Dict[str, Any],
        strategy_metadata: Dict[str, Any],
        temporal_config: Optional[Dict[str, Any]],
        strategy_windows: Optional[Dict[str, int]],
        event: Dict[str, Any]
    ) -> Dict[str, Any]:
        config_parameters = self.pipeline_config.get('parameters', {})

        combined_parameters: Dict[str, Any] = dict(config_parameters)
        if isinstance(base_parameters.get('parameters'), dict):
            combined_parameters.update(base_parameters['parameters'])
        else:
            for key, value in base_parameters.items():
                if key not in {
                    'affected_device_count_window',
                    'statistical_analysis_window',
                    'comparison_strategy_metadata',
                    'comparison_temporal_config',
                    'comparison_windows',
                    'decision_modes',
                    'decision_mode_field',
                    'vtc_entry',
                    'feature',
                    'user_parameters',
                    'time_window',
                    '_cached_time_window_resolutions'
                }:
                    combined_parameters[key] = value

        pipeline_params = {
            'parameters': combined_parameters,
            'decision_modes': self.pipeline_config.get('decision_modes', {}),
            'decision_mode_field': self.pipeline_config.get('decision_mode_field', 'release_type'),
            'affected_device_count_window': time_windows.get('affected'),
            'statistical_analysis_window': time_windows.get('statistical'),
            'comparison_strategy_metadata': strategy_metadata,
            'comparison_temporal_config': temporal_config,
            'comparison_windows': strategy_windows,
            'comparison_type': vtc_entry.get('comparison_type', 'Date Wise Comparison'),
            'release_type': vtc_entry.get('release_type', 'post'),
            'vtc_entry': vtc_entry,
            'feature': 'XfinityWifi_Tonnage',
            'user_parameters': event
        }

        if time_windows.get('affected') is not None:
            pipeline_params['time_window'] = time_windows['affected']

        if '_cached_time_window_resolutions' in base_parameters:
            pipeline_params['_cached_time_window_resolutions'] = base_parameters['_cached_time_window_resolutions']

        return pipeline_params

    def _fetch_version_data(self, version: str, version_date: datetime, window_days: int,
                          feature: str, partner: Optional[str], platform: Optional[str],
                          data_source: str, penetration: Optional[str] = None,
                          vtc_entry: Optional[Dict[str, Any]] = None) -> Union[pd.DataFrame, List[dict], None]:
        """
        Fetch data for a specific version with proper tagging.

        Args:
            version: Version identifier
            version_date: Version deployment date
            window_days: Time window for data fetch
            feature: Feature name
            partner: Partner filter
            platform: Platform filter
            data_source: Data source tag ('base' or 'compare')
            penetration: Penetration value for filtering (optional)
            vtc_entry: VTC entry for context (optional)

        Returns:
            Tagged data (DataFrame, list, or None)
        """
        # Calculate date range
        start_date = version_date - timedelta(days=window_days)
        end_date = version_date

        # CRITICAL: XfinityWifi_Tonnage versions must be uppercase to match daily_metrics storage
        # VTC has mixed case (e.g., SCXI11BEI_037.025.00.8.1p25s1_PROD_sdy_XOE)
        # But daily_metrics stores them uppercase (e.g., SCXI11BEI_037.025.00.8.1P25S1_PROD_SDY_XOE)
        version_for_query = version.upper() if version else version

        self.logger.info(
            f"[XfinityWifi DEBUG] Fetching {data_source} data",
            extra={
                "original_version": version,
                "uppercase_version": version_for_query,
                "data_source": data_source,
                "start_date": start_date.strftime('%Y-%m-%d'),
                "end_date": end_date.strftime('%Y-%m-%d'),
                "feature": feature,
                "partner": partner,
                "platform": platform,
                "penetration": penetration
            }
        )

        # Check if this is a combined penetration
        if penetration and is_combined_penetration(penetration):
            components = split_penetration(penetration)
            self.logger.info(f"📊 Fetching {data_source} data for combined penetration: {penetration} → {components}", extra={})

            # Fetch data for each component
            component_results = []
            for component in components:
                normalized_component = normalize_penetration(component)
                self.logger.info(f"  Fetching component: {component} → {normalized_component}", extra={})

                component_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[version_for_query],
                    start_date=start_date,
                    end_date=end_date,
                    feature=feature,
                    partner=partner,
                    platform=platform,
                    penetration=normalized_component
                )

                # Handle different return types
                if isinstance(component_data, list):
                    component_data = pd.DataFrame(component_data) if component_data else pd.DataFrame()
                elif component_data is None:
                    component_data = pd.DataFrame()

                if not component_data.empty:
                    component_results.append(component_data)

            # Aggregate using centralized function
            if component_results:
                # Get VTC total device count based on data source
                if data_source == 'base':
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
            # Single penetration - existing logic
            # Normalize penetration for query (same as all_issues_error_compare)
            normalized_penetration = self._normalize_penetration_for_query(penetration)

            # Use bulk_enhanced for parity with all_issues
            # CRITICAL: Pass datetime objects, not strings!
            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version_for_query],  # Use uppercase version for XfinityWifi_Tonnage
                start_date=start_date,  # datetime object
                end_date=end_date,      # datetime object
                feature=feature,
                partner=partner,
                platform=platform,
                penetration=normalized_penetration  # Pass normalized penetration like all_issues
            )

        # Handle different return types
        if isinstance(data, list):
            # Tag list data
            for record in data:
                record['_data_source'] = data_source
                record['_doc_id'] = str(uuid.uuid4())

            # Check and populate missing platform
            if data and platform:
                for record in data:
                    if 'platform' not in record or record.get('platform') is None:
                        record['platform'] = platform

            self.logger.info(
                f"[XfinityWifi DEBUG] Fetched and tagged {data_source} data",
                extra={
                    "records_count": len(data),
                    "data_source": data_source,
                    "version_queried": version_for_query,
                    "sample_record": data[0] if data else None
                }
            )
            return data

        elif isinstance(data, pd.DataFrame) and not data.empty:
            # Tag DataFrame
            data['_data_source'] = data_source
            data['_doc_id'] = [str(uuid.uuid4()) for _ in range(len(data))]

            # Check and populate missing platform
            if 'platform' not in data.columns or data['platform'].isna().all():
                data['platform'] = platform
                self.logger.debug(f"Populated missing platform field with '{platform}'", extra={})

            self.logger.info(f"Tagged {len(data)} {data_source} records (DataFrame format)")
            return data

        elif data is None or (isinstance(data, pd.DataFrame) and data.empty):
            self.logger.warning(
                f"[XfinityWifi DEBUG] No data fetched for {data_source} version",
                extra={
                    "original_version": version,
                    "uppercase_version": version_for_query,
                    "data_source": data_source,
                    "date_range": f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}",
                    "feature": feature,
                    "partner": partner,
                    "platform": platform
                }
            )
            return pd.DataFrame() if isinstance(data, pd.DataFrame) else []

        else:
            self.logger.warning(f"Unexpected data type from fetcher: {type(data)}")
            return data

    def _validate_separation(self, base_data: Any, compare_data: Any) -> bool:
        """
        Validate that base and compare data are properly separated.

        Args:
            base_data: Base version data
            compare_data: Compare version data

        Returns:
            True if separation is valid
        """
        valid = True

        # Convert to DataFrame for validation if needed
        if isinstance(base_data, list):
            base_df = pd.DataFrame(base_data) if base_data else pd.DataFrame()
        else:
            base_df = base_data if isinstance(base_data, pd.DataFrame) else pd.DataFrame()

        if isinstance(compare_data, list):
            compare_df = pd.DataFrame(compare_data) if compare_data else pd.DataFrame()
        else:
            compare_df = compare_data if isinstance(compare_data, pd.DataFrame) else pd.DataFrame()

        # Check for unique doc IDs
        if not base_df.empty and '_doc_id' in base_df.columns:
            if not compare_df.empty and '_doc_id' in compare_df.columns:
                overlap = set(base_df['_doc_id']).intersection(set(compare_df['_doc_id']))
                if overlap:
                    self.logger.error(f"❌ Doc ID overlap detected: {len(overlap)} duplicates")
                    valid = False

        # Check data sources
        if not base_df.empty and '_data_source' in base_df.columns:
            base_sources = base_df['_data_source'].unique()
            if len(base_sources) != 1 or base_sources[0] != 'base':
                self.logger.error(f"❌ Base data has wrong sources: {list(base_sources)}")
                valid = False

        if not compare_df.empty and '_data_source' in compare_df.columns:
            compare_sources = compare_df['_data_source'].unique()
            if len(compare_sources) != 1 or compare_sources[0] != 'compare':
                self.logger.error(f"❌ Compare data has wrong sources: {list(compare_sources)}")
                valid = False

        if valid:
            self.logger.info("✅ Data separation validated successfully", extra={})

        return valid

    def _build_result_document(self, decision_result: Dict[str, Any], vtc_entry: Dict[str, Any],
                              event: Dict[str, Any], metrics_result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Build the final result document with ATA schema compliance.

        Args:
            decision_result: Decision engine output
            vtc_entry: VTC entry
            event: Event parameters
            metrics_result: Metrics calculator output

        Returns:
            ATA-compliant result document or None if empty
        """
        # Extract base info
        base_version = vtc_entry.get('base_version', '')
        compare_version = vtc_entry.get('compare_version', '')
        partner = event.get('partner', '')
        platform = event.get('platform', '')

        # Get xconf_group from VTC - no fallback to general_population
        xconf_group = resolve_xconf_group_from_vtc(vtc_entry)
        if not xconf_group:
            xconf_group = 'unknown'

        # Build attributes (matching all_issues pattern)
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get('base_total_device_count', 0),
            compare_total_count=vtc_entry.get('compare_total_device_count', 0)
        )

        # Get compare date as datetime
        compare_date = event.get('compare_date')
        compare_date_obj = datetime.strptime(compare_date, '%Y-%m-%d') if isinstance(compare_date, str) else compare_date

        # Create sample daily metrics doc (for schema builder) - matching all_issues pattern
        sample_daily_metrics_doc = {
            'feature': 'XfinityWifi_Tonnage',
            'metrics_date': compare_date_obj,  # Use compare_date for consistency across all documents
            'xconf_group': xconf_group,
            'rdk_type': vtc_entry.get('platform', 'rdkb'),
            'tenant_id': 'comcast',
            'timestamp': int(compare_date_obj.timestamp() * 1000),  # Use compare_date timestamp
            'created_date': compare_date_obj  # Use compare_date for consistency
        }

        # Build final document using ATAResultSchema (following all_issues_error_compare pattern)
        result_doc = ATAResultSchema.create_ata_result_document(
            attributes=attributes,
            parameters=decision_result.get('parameters', {}),  # Pass parameters directly from decision engine
            sample_daily_metrics_doc=sample_daily_metrics_doc,
            vtc_entry=vtc_entry
        )

        if result_doc is None:
            self.logger.info(
                "[XFINITYWIFI_TONNAGE] Skipping result due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                    "run_id": vtc_entry.get('run_id'),
                },
            )
            return None

        # Note: Decision is already included in each parameter's metrics,
        # so we don't need to add it at the document level

        return result_doc

    def _build_error_result(self, vtc_entry: Dict, event: Dict, error_msg: str) -> Dict[str, Any]:
        """
        Build error result document.

        Args:
            vtc_entry: VTC entry
            event: Event parameters
            error_msg: Error message

        Returns:
            Error result document
        """
        return {
            'created_date': datetime.now(),
            'timestamp': int(datetime.now().timestamp() * 1000),
            'attributes': {
                'base_version': vtc_entry.get('base_version', ''),
                'compare_version': vtc_entry.get('compare_version', ''),
                'partner': event.get('partner', ''),
                'platform': event.get('platform', ''),
                'xconf_group': 'unknown'
            },
            'parameters': {},
            'error': error_msg  # At document level, NOT in metadata
        }