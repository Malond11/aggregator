"""
Post Tune Success Rate Workflow Coordinator

This module implements the workflow coordination for post-tune success rate analysis,
achieving full parity with AllIssuesErrorCompareWorkflowCoordinator while maintaining
feature-specific logic.

Key Features:
- Complete data separation between base and compare versions
- Separate fetch functions per version (no blending)
- Data tagging with _data_source and _doc_id
- Version date resolution via VersionDateResolver
- Proper schema transformation for ATA compliance
- Enhanced logging for debugging

CRITICAL REQUIREMENTS:
- Uses fetch_daily_metrics_bulk_enhanced (NOT fetch_daily_metrics_data)
- Passes datetime objects to fetch methods (NOT strings)
- Populates missing platform fields
- Filters out empty results
- Transforms field names to ATA standard schema
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional, Union
import logging
import json
import uuid

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.penetration_utils import (
    normalize_penetration,
    normalize_penetration_components,
    is_combined_penetration,
    split_penetration,
    build_penetration_filter_sets,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.data_layer.connection_manager import ConnectionManager
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.business_logic.post_tune_success_rate.metrics_calculator import PostTuneSuccessRateMetricsCalculator
from shared.ATA.business_logic.post_tune_success_rate.decision_engine import PostTuneSuccessRateDecisionEngine
from src.utils.logger import logger as global_logger


class PostTuneSuccessRateWorkflowCoordinator:
    """
    Workflow coordinator for post-tune success rate analysis.

    Ensures complete data separation and implements full feature parity
    with AllIssuesErrorCompareWorkflowCoordinator.
    """

    def __init__(self, connection_manager: ConnectionManager, service_registry: Dict[str, Any]):
        """
        Initialize the workflow coordinator.

        Args:
            connection_manager: Database connection manager
            service_registry: Service registry for dependency injection
        """
        self.connection_manager = connection_manager
        self.service_registry = service_registry
        # Get logger from service registry using get_service method
        try:
            self.logger = service_registry.get_service('logger')
        except:
            # Fallback to global logger if not in registry
            self.logger = global_logger
        # Get or create data fetcher
        try:
            self.data_fetcher = service_registry.get_service("data_fetcher")
        except:
            # Create new data fetcher if not in registry
            self.data_fetcher = DataFetcher(connection_manager, self.logger)
        self.metrics_calculator = PostTuneSuccessRateMetricsCalculator(self.logger, self.data_fetcher)
        self.decision_engine = PostTuneSuccessRateDecisionEngine(self.logger)
        # Note: VersionDateResolver.resolve_dates is a static method, no need to instantiate
        self.schema_transformer = SchemaTransformer()

        # Load pipeline configuration
        self._load_pipeline_config()

        self.logger.info("PostTuneSuccessRateWorkflowCoordinator initialized with data separation", extra={})

    def _load_pipeline_config(self):
        """Load pipeline configuration for post-tune success rate."""
        try:
            import os
            config_path = os.path.join(
                os.path.dirname(__file__),
                '../../configuration/pipelines/post_tune_success_rate.json'
            )
            if os.path.exists(config_path):
                with open(config_path, 'r') as f:
                    self.pipeline_config = json.load(f)
                self.logger.info("Loaded post-tune success rate pipeline configuration", extra={})
            else:
                self.logger.warning(f"Pipeline config not found at {config_path}, using defaults")
                self.pipeline_config = {'parameters': {}}
        except Exception as e:
            self.logger.warning(f"Failed to load pipeline config: {e}, using defaults")
            self.pipeline_config = {'parameters': {}}

    def process_vtc_entries(self,
                          vtc_entries: List[Dict[str, Any]],
                          parameters_dict: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries for post-tune success rate analysis.

        Args:
            vtc_entries: List of VTC entries to process
            parameters_dict: Event parameters containing bulk data

        Returns:
            List of result documents
        """
        all_results = []

        # Extract bulk data from parameters_dict (matching other coordinators)
        bulk_data = parameters_dict.get('bulk_daily_metrics')

        for vtc_entry in vtc_entries:
            try:
                # Create event from parameters and VTC entry
                event = {
                    'feature': parameters_dict.get('feature', 'post_tune_success_rate'),
                    'platform': parameters_dict.get('platform') or vtc_entry.get('platform'),
                    'partner': parameters_dict.get('partner') or vtc_entry.get('partner'),
                    'compare_date': parameters_dict.get('compare_date') or vtc_entry.get('compare_date')
                }

                # Execute workflow for this VTC
                result = self.execute_workflow(event, vtc_entry, self.pipeline_config.get('parameters', {}), bulk_data)

                # Only add non-empty results
                if result is not None and result.get('parameters'):
                    all_results.append(result)
                else:
                    self.logger.info(f"Skipping empty result for {vtc_entry.get('base_version')} vs {vtc_entry.get('compare_version')}")

            except Exception as e:
                self.logger.error(f"Failed to process VTC entry: {e}", extra={})
                error_result = self._build_error_result(vtc_entry, event, str(e))
                all_results.append(error_result)

        return all_results

    def execute_workflow(self,
                       event: Dict[str, Any],
                       vtc_entry: Dict[str, Any],
                       pipeline_parameters: Dict[str, Any],
                       bulk_data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]] = None) -> Optional[Dict[str, Any]]:
        """
        Execute the complete workflow for a single VTC entry.

        Ensures complete data separation between base and compare versions.

        Args:
            event: Event parameters
            vtc_entry: VTC entry with version information
            pipeline_parameters: Pipeline configuration parameters

        Returns:
            Result document or None if no data
        """
        try:
            # Extract key parameters
            feature = event.get('feature', 'post_tune_success_rate')
            platform = event.get('platform') or vtc_entry.get('platform')
            partner = event.get('partner') or vtc_entry.get('partner')
            compare_date = event.get('compare_date')
            base_version = vtc_entry.get('base_version')
            compare_version = vtc_entry.get('compare_version')

            strategy_metadata = None
            if isinstance(pipeline_parameters, dict):
                strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata')

            # Resolve effective penetrations for Gate Wise runs
            penetration_context = self._resolve_penetration_filters(vtc_entry, strategy_metadata)
            effective_base_penetration = penetration_context.get('effective_base') or vtc_entry.get('base_penetration', '')
            effective_compare_penetration = penetration_context.get('effective_compare') or vtc_entry.get('current_penetration', '')

            normalized_base_pen = self._normalize_penetration_for_query(effective_base_penetration)
            normalized_current_pen = self._normalize_penetration_for_query(effective_compare_penetration)

            self.logger.info(
                "🔍 PENETRATION CONTEXT",
                extra={
                    "base_penetration": vtc_entry.get('base_penetration'),
                    "effective_base": effective_base_penetration,
                    "base_filters": penetration_context.get('base_filters'),
                    "current_penetration": vtc_entry.get('current_penetration'),
                    "effective_compare": effective_compare_penetration,
                    "compare_filters": penetration_context.get('compare_filters'),
                }
            )

            self.logger.info(f"📊 Processing post-tune success rate: {base_version} vs {compare_version}", extra={})

            # Resolve version-specific dates (static method)
            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)

            # Update pipeline parameters with resolved dates
            pipeline_parameters['resolved_dates'] = resolved_dates
            pipeline_parameters['base_version_date'] = resolved_dates.get('base_version_date') or resolved_dates.get('compare_date')
            pipeline_parameters['compare_version_date'] = resolved_dates.get('compare_version_date') or resolved_dates.get('compare_date')
            pipeline_parameters['penetration_filters'] = {
                'base': penetration_context.get('base_filters', []),
                'compare': penetration_context.get('compare_filters', []),
                'context': penetration_context,
            }
            pipeline_parameters['partner'] = partner

            # Fetch base version data (FILTER FROM BULK DATA)
            base_data = self._fetch_base_data(
                base_version,
                resolved_dates,
                feature,
                platform,
                partner,
                pipeline_parameters,
                vtc_entry,
                effective_base_penetration,
                bulk_data
            )

            # Fetch compare version data (FILTER FROM BULK DATA)
            compare_data = self._fetch_compare_data(
                compare_version,
                resolved_dates,
                feature,
                platform,
                partner,
                pipeline_parameters,
                vtc_entry,
                effective_compare_penetration,
                bulk_data
            )

            # Validate data separation
            if not self._validate_data_separation(base_data, compare_data):
                self.logger.error("⚠️ Data separation validation failed!", extra={})
                return None

            # Calculate metrics with separated data
            metrics_result = self.metrics_calculator.calculate_metrics_separated(
                base_data=base_data,
                compare_data=compare_data,
                base_version=base_version,
                compare_version=compare_version,
                compare_date=resolved_dates.get('compare_date'),
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
                platform=platform,
                partner=partner
            )

            # Check if metrics calculation was successful
            if metrics_result.get('status') != 'success':
                self.logger.warning(f"Metrics calculation failed: {metrics_result.get('message')}")
                return None

            # Apply decision logic
            decision_result = self.decision_engine.calculate_decision_for_all_markers(
                metrics_result,
                pipeline_parameters
            )

            # Build result document
            result = self._build_result_document(
                decision_result,
                vtc_entry,
                event,
                pipeline_parameters
            )

            # Filter out empty results
            if not result or not result.get('parameters'):
                self.logger.info("No parameters found in result, skipping", extra={})
                return None

            return result

        except Exception as e:
            self.logger.error(f"Workflow execution failed: {str(e)}")
            return self._build_error_result(vtc_entry, event, str(e))

    def _normalize_penetration_for_query(self, penetration: str) -> Union[str, List[str], None]:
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
            self.logger.debug(f"Combined penetration normalized: {penetration} → {normalized}", extra={})
            return normalized
        else:
            # Single penetration normalization
            normalized = normalize_penetration(penetration)
            self.logger.debug(f"Single penetration normalized: {penetration} → {normalized}", extra={})
            return normalized

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        strategy_metadata: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Resolve effective penetration filters for base and compare cohorts."""
        context = build_penetration_filter_sets(vtc_entry, strategy_metadata)

        base_filters = context.get("base_filters", []) or []
        compare_filters = context.get("compare_filters", base_filters) or base_filters

        return {
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "effective_base": context.get("effective_base_penetration"),
            "effective_compare": context.get("effective_compare_penetration"),
        }

    def _fetch_base_data(self,
                       base_version: str,
                       resolved_dates: Dict[str, Any],
                       feature: str,
                       platform: str,
                       partner: str,
                       pipeline_parameters: Dict[str, Any],
                       vtc_entry: Dict[str, Any],
                       penetration: Union[str, List[str], None] = None,
                       bulk_data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]] = None) -> pd.DataFrame:
        """
        Fetch data for base version only (no blending).

        Args:
            base_version: Base version identifier
            resolved_dates: Resolved version-specific dates
            feature: Feature name
            platform: Platform filter
            partner: Partner filter
            pipeline_parameters: Pipeline configuration
            vtc_entry: VTC entry

        Returns:
            DataFrame with base version data
        """
        # Calculate date range for base version
        base_date = resolved_dates.get('base_version_date') or resolved_dates.get('compare_date')
        if not base_date:
            self.logger.warning("No base date available", extra={})
            return pd.DataFrame()

        # Ensure base_date is datetime
        if isinstance(base_date, str):
            if not base_date:  # Handle empty string
                self.logger.warning("Empty base_date string", extra={})
                return pd.DataFrame()
            base_date = datetime.strptime(base_date, '%Y-%m-%d')

        # Get statistical window from pipeline parameters
        statistical_window = self._get_statistical_window(pipeline_parameters, vtc_entry)

        # Fix 2: Date Window Adjustment for Combined Penetrations (Post-Release)
        base_penetration = vtc_entry.get('base_penetration', '')
        release_type = vtc_entry.get('release_type', 'post')

        if release_type == 'post' and base_penetration and is_combined_penetration(base_penetration):
            # CRITICAL: Only fetch 1 day for post-release combined penetrations
            actual_window = 1
            self.logger.info(f"📊 Using 1-day window for post-release combined penetration: {base_penetration}", extra={})
        else:
            actual_window = statistical_window

        start_date = base_date - timedelta(days=actual_window - 1)
        end_date = base_date

        self.logger.info(f"Fetching BASE data: {base_version} from {start_date} to {end_date}", extra={})

        # FOLLOW ALL_ISSUES_ERROR_COMPARE PATTERN: Use direct data fetching (proven approach)
        # Skip bulk data filtering and use direct fetching for reliability
        if False and bulk_data is not None and not (isinstance(bulk_data, pd.DataFrame) and bulk_data.empty):
            self.logger.info(f"🎯 BULK DATA FILTERING: Using optimized bulk data filtering for BASE version {base_version}", extra={})
            self.logger.info(f"📊 BULK DATA STATS: Processing {len(bulk_data)} documents, type={type(bulk_data).__name__}")

            # Convert bulk data to DataFrame if it's a list
            if isinstance(bulk_data, list):
                bulk_df = pd.DataFrame(bulk_data) if bulk_data else pd.DataFrame()
                self.logger.info(f"🔄 CONVERTED: List to DataFrame with {len(bulk_df)} rows")
            else:
                bulk_df = bulk_data.copy()
                self.logger.info(f"📋 COPIED: DataFrame with {len(bulk_df)} rows")

            # Filter bulk data for base version and date range
            if not bulk_df.empty:
                # CRITICAL FIX: Ensure metrics_date is datetime for proper comparison
                if 'metrics_date' in bulk_df.columns:
                    bulk_df['metrics_date'] = pd.to_datetime(bulk_df['metrics_date'], errors='coerce')

                # Filter by version (using imageName attribute) - with robust error handling
                if 'attributes' in bulk_df.columns:
                    try:
                        # Extract imageName values first to debug
                        image_names = bulk_df['attributes'].apply(
                            lambda x: x.get('imageName', '') if isinstance(x, dict) else ''
                        )
                        version_filter = image_names == base_version

                        # Debug logging for version filter failures
                        if version_filter.sum() == 0:
                            unique_images = image_names.unique()
                            self.logger.warning(f"⚠️ BASE Version filter found 0 matches for '{base_version}'. Available versions: {list(unique_images)[:5]}")
                            # Sample a few image names to see format
                            sample_images = image_names.head(3).tolist()
                            self.logger.warning(f"   Sample image names: {sample_images}", extra={})
                        else:
                            self.logger.warning(f"✅ BASE Version filter found {version_filter.sum()} matches for '{base_version}'")

                    except Exception as e:
                        self.logger.warning(f"Error in version filtering: {e}, using False filter")
                        version_filter = pd.Series([False] * len(bulk_df), index=bulk_df.index)
                else:
                    version_filter = pd.Series([False] * len(bulk_df), index=bulk_df.index)

                # Filter by date range - with proper datetime comparison
                if 'metrics_date' in bulk_df.columns:
                    try:
                        date_filter = (
                            (bulk_df['metrics_date'] >= start_date) &
                            (bulk_df['metrics_date'] <= end_date)
                        )
                        # Handle any NaT values from failed datetime conversion
                        date_filter = date_filter.fillna(False)
                    except Exception as e:
                        self.logger.warning(f"Error in date filtering: {e}, using True filter")
                        date_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)
                else:
                    date_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)

                # Filter by feature
                if 'feature' in bulk_df.columns:
                    feature_filter = bulk_df['feature'] == feature
                else:
                    feature_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)

                # CRITICAL: Filter by penetration (xconf_group) - Handle missing xconf_group data
                if penetration is not None and 'xconf_group' in bulk_df.columns:
                    try:
                        # Check if xconf_group data is populated (not all None/NaN)
                        xconf_values = bulk_df['xconf_group'].dropna()
                        if len(xconf_values) == 0:
                            # All xconf_group values are None/NaN - skip penetration filtering
                            self.logger.warning(f"All xconf_group values are None - skipping penetration filtering for BASE", extra={})
                            penetration_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)
                        else:
                            # Apply normal penetration filtering
                            if isinstance(penetration, list):
                                # Multiple penetrations - use isin()
                                penetration_filter = bulk_df['xconf_group'].isin(penetration)
                            else:
                                # Single penetration - use equality
                                penetration_filter = bulk_df['xconf_group'] == penetration
                            self.logger.warning(f"🔍 BASE PENETRATION FILTER: penetration='{penetration}', matches={penetration_filter.sum()}")
                    except Exception as e:
                        self.logger.warning(f"Error in penetration filtering: {e}, using True filter")
                        penetration_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)
                else:
                    penetration_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)

                # CRITICAL FIX: Ensure all boolean series have matching indices before combining
                try:
                    # Reset index to ensure consistent boolean indexing
                    combined_filter = version_filter & date_filter & feature_filter & penetration_filter

                    # DEBUG: Log detailed filter analysis for our target version
                    if base_version in ["AX061AEI_6.6p31s1_PROD_sdy", "AX061AEI_6.4p6s1_PROD_sdy"]:
                        self.logger.warning(f"🔍 DETAILED FILTER DEBUG for {base_version}:", extra={})
                        self.logger.warning(f"   Version filter matches: {version_filter.sum()}")
                        self.logger.warning(f"   Date filter matches: {date_filter.sum()}")
                        self.logger.warning(f"   Feature filter matches: {feature_filter.sum()}")
                        self.logger.warning(f"   Penetration filter matches: {penetration_filter.sum()}")
                        self.logger.warning(f"   Combined filter matches: {combined_filter.sum()}")

                        # Show which records pass which filters
                        if version_filter.sum() > 0:
                            version_matches = bulk_df[version_filter]
                            self.logger.warning(f"   Records with matching version:", extra={})
                            for idx, row in version_matches.iterrows():
                                date_match = date_filter.iloc[idx] if idx < len(date_filter) else False
                                feature_match = feature_filter.iloc[idx] if idx < len(feature_filter) else False
                                pen_match = penetration_filter.iloc[idx] if idx < len(penetration_filter) else False
                                self.logger.warning(f"     Row {idx}: date={date_match}, feature={feature_match}, pen={pen_match}, date_val={row.get('metrics_date')}, xconf={row.get('xconf_group')}")

                    data = bulk_df[combined_filter].copy()
                except Exception as e:
                    self.logger.error(f"Error combining filters: {e}", extra={})
                    # Fallback: apply filters sequentially
                    temp_df = bulk_df[version_filter] if version_filter.any() else bulk_df.iloc[0:0]
                    if not temp_df.empty:
                        temp_df = temp_df[date_filter.reindex(temp_df.index, fill_value=False)]
                    if not temp_df.empty:
                        temp_df = temp_df[feature_filter.reindex(temp_df.index, fill_value=False)]
                    if not temp_df.empty:
                        temp_df = temp_df[penetration_filter.reindex(temp_df.index, fill_value=False)]
                    data = temp_df.copy()
                self.logger.info(f"✅ BULK FILTER RESULT: Found {len(data)} matching BASE records for {base_version}")
            else:
                data = pd.DataFrame()
                self.logger.warning(f"⚠️ BULK FILTER: Empty bulk DataFrame, no data to filter")
        else:
            # PRIMARY APPROACH: Direct data fetching for single version (all_issues_error_compare pattern)
            # Extract penetration from VTC entry if needed
            if not penetration and vtc_entry:
                base_penetration = vtc_entry.get('base_penetration', '')
                penetration = base_penetration  # Keep original for combined check
                self.logger.debug(f"🔍 BASE PENETRATION: {base_penetration}", extra={})

            # Check if this is a combined penetration
            if penetration and is_combined_penetration(penetration):
                components = split_penetration(penetration)
                self.logger.info(f"📊 Fetching BASE data for combined penetration: {penetration} → {components}", extra={})

                # Fetch data for each component
                component_results = []
                for component in components:
                    normalized_component = normalize_penetration(component)
                    self.logger.info(f"  Fetching component: {component} → {normalized_component}", extra={})

                    component_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                        versions=[base_version],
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
                    # Get VTC total device count for base
                    base_total_devices = vtc_entry.get('base_total_device_count', 0)

                    # Aggregate with correct percentage calculation
                    data = aggregate_penetration_metrics(
                        component_dataframes=component_results,
                        vtc_total_devices=base_total_devices,
                        feature_name=feature
                    )
                    self.logger.info(f"✅ Aggregated {len(component_results)} components into {len(data)} rows")
                else:
                    data = pd.DataFrame()
                    self.logger.warning(f"No data found for any components of {penetration}", extra={})
            else:
                # Single penetration - existing logic
                normalized_penetration = self._normalize_penetration_for_query(penetration) if penetration else None

                self.logger.info(f"✅ DIRECT FETCH: Using proven single-version fetch for {base_version}", extra={})
                data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[base_version],  # SINGLE VERSION ONLY - key for data separation
                    start_date=start_date,
                    end_date=end_date,
                    feature=feature,
                    partner=partner,
                    platform=platform,
                    penetration=normalized_penetration
                )

                # Handle different return types
                if isinstance(data, list):
                    data = pd.DataFrame(data) if data else pd.DataFrame()
                elif data is None:
                    data = pd.DataFrame()

        # Tag data and fix platform
        if not data.empty:
            data['_data_source'] = 'base'
            data['_doc_id'] = [str(uuid.uuid4()) for _ in range(len(data))]

            # Fix missing platform fields
            if 'platform' not in data.columns or data['platform'].isna().all():
                data['platform'] = platform

        self.logger.info(f"✅ Fetched {len(data)} base records for {base_version}")
        return data

    def _fetch_compare_data(self,
                          compare_version: str,
                          resolved_dates: Dict[str, Any],
                          feature: str,
                          platform: str,
                          partner: str,
                          pipeline_parameters: Dict[str, Any],
                          vtc_entry: Dict[str, Any],
                          penetration: Union[str, List[str], None] = None,
                          bulk_data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]] = None) -> pd.DataFrame:
        """
        Fetch data for compare version only (no blending).

        Args:
            compare_version: Compare version identifier
            resolved_dates: Resolved version-specific dates
            feature: Feature name
            platform: Platform filter
            partner: Partner filter
            pipeline_parameters: Pipeline configuration
            vtc_entry: VTC entry

        Returns:
            DataFrame with compare version data
        """
        # Calculate date range for compare version
        compare_date = resolved_dates.get('compare_version_date') or resolved_dates.get('compare_date')
        if not compare_date:
            self.logger.warning("No compare date available", extra={})
            return pd.DataFrame()

        # Ensure compare_date is datetime
        if isinstance(compare_date, str):
            if not compare_date:  # Handle empty string
                self.logger.warning("Empty compare_date string", extra={})
                return pd.DataFrame()
            compare_date = datetime.strptime(compare_date, '%Y-%m-%d')

        # Get affected window from pipeline parameters
        affected_window = self._get_affected_window(pipeline_parameters, vtc_entry)

        # Fix 2: Date Window Adjustment for Combined Penetrations (Post-Release)
        # Fix 3: PRE-release compare version ALWAYS needs SINGLE DAY for 1:1 mapping with daily_metrics
        compare_penetration = vtc_entry.get('current_penetration', '')
        release_type = vtc_entry.get('release_type', 'post')

        if release_type == 'pre':
            # PRE-release: Compare version ALWAYS needs SINGLE DAY
            actual_window = 1
            self.logger.info(f"PRE-release: Using SINGLE DAY for compare version (date: {compare_date})")
        elif release_type == 'post' and compare_penetration and is_combined_penetration(compare_penetration):
            # CRITICAL: Only fetch 1 day for post-release combined penetrations
            actual_window = 1
            self.logger.info(f"📊 Using 1-day window for post-release combined penetration: {compare_penetration}", extra={})
        else:
            actual_window = affected_window

        start_date = compare_date - timedelta(days=actual_window - 1)
        end_date = compare_date

        self.logger.info(f"Fetching COMPARE data: {compare_version} from {start_date} to {end_date}", extra={})

        # FOLLOW ALL_ISSUES_ERROR_COMPARE PATTERN: Use direct data fetching (proven approach)
        # Skip bulk data filtering and use direct fetching for reliability
        if False and bulk_data is not None and not (isinstance(bulk_data, pd.DataFrame) and bulk_data.empty):
            self.logger.info(f"🎯 BULK DATA FILTERING: Using optimized bulk data filtering for COMPARE version {compare_version}", extra={})
            self.logger.info(f"📊 BULK DATA STATS: Processing {len(bulk_data)} documents, type={type(bulk_data).__name__}")

            # Convert bulk data to DataFrame if it's a list
            if isinstance(bulk_data, list):
                bulk_df = pd.DataFrame(bulk_data) if bulk_data else pd.DataFrame()
                self.logger.info(f"🔄 CONVERTED: List to DataFrame with {len(bulk_df)} rows")
            else:
                bulk_df = bulk_data.copy()
                self.logger.info(f"📋 COPIED: DataFrame with {len(bulk_df)} rows")

            # Filter bulk data for compare version and date range
            if not bulk_df.empty:
                # CRITICAL FIX: Ensure metrics_date is datetime for proper comparison
                if 'metrics_date' in bulk_df.columns:
                    bulk_df['metrics_date'] = pd.to_datetime(bulk_df['metrics_date'], errors='coerce')

                # Filter by version (using imageName attribute) - with robust error handling
                if 'attributes' in bulk_df.columns:
                    try:
                        # Extract imageName values first to debug
                        image_names = bulk_df['attributes'].apply(
                            lambda x: x.get('imageName', '') if isinstance(x, dict) else ''
                        )
                        version_filter = image_names == compare_version

                        # Debug logging for version filter failures
                        if version_filter.sum() == 0:
                            unique_images = image_names.unique()
                            self.logger.warning(f"⚠️ COMPARE Version filter found 0 matches for '{compare_version}'. Available versions: {list(unique_images)[:5]}")
                            # Sample a few image names to see format
                            sample_images = image_names.head(3).tolist()
                            self.logger.warning(f"   Sample image names: {sample_images}", extra={})
                        else:
                            self.logger.warning(f"✅ COMPARE Version filter found {version_filter.sum()} matches for '{compare_version}'")

                    except Exception as e:
                        self.logger.warning(f"Error in version filtering: {e}, using False filter")
                        version_filter = pd.Series([False] * len(bulk_df), index=bulk_df.index)
                else:
                    version_filter = pd.Series([False] * len(bulk_df), index=bulk_df.index)

                # Filter by date range - with proper datetime comparison
                if 'metrics_date' in bulk_df.columns:
                    try:
                        date_filter = (
                            (bulk_df['metrics_date'] >= start_date) &
                            (bulk_df['metrics_date'] <= end_date)
                        )
                        # Handle any NaT values from failed datetime conversion
                        date_filter = date_filter.fillna(False)
                    except Exception as e:
                        self.logger.warning(f"Error in date filtering: {e}, using True filter")
                        date_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)
                else:
                    date_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)

                # Filter by feature
                if 'feature' in bulk_df.columns:
                    feature_filter = bulk_df['feature'] == feature
                else:
                    feature_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)

                # CRITICAL: Filter by penetration (xconf_group) - Handle missing xconf_group data
                if penetration is not None and 'xconf_group' in bulk_df.columns:
                    try:
                        # Check if xconf_group data is populated (not all None/NaN)
                        xconf_values = bulk_df['xconf_group'].dropna()
                        if len(xconf_values) == 0:
                            # All xconf_group values are None/NaN - skip penetration filtering
                            self.logger.warning(f"All xconf_group values are None - skipping penetration filtering for COMPARE", extra={})
                            penetration_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)
                        else:
                            # Apply normal penetration filtering
                            if isinstance(penetration, list):
                                # Multiple penetrations - use isin()
                                penetration_filter = bulk_df['xconf_group'].isin(penetration)
                            else:
                                # Single penetration - use equality
                                penetration_filter = bulk_df['xconf_group'] == penetration
                            self.logger.warning(f"🔍 COMPARE PENETRATION FILTER: penetration='{penetration}', matches={penetration_filter.sum()}")
                    except Exception as e:
                        self.logger.warning(f"Error in penetration filtering: {e}, using True filter")
                        penetration_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)
                else:
                    penetration_filter = pd.Series([True] * len(bulk_df), index=bulk_df.index)

                # CRITICAL FIX: Ensure all boolean series have matching indices before combining
                try:
                    # Reset index to ensure consistent boolean indexing
                    combined_filter = version_filter & date_filter & feature_filter & penetration_filter

                    # DEBUG: Log detailed filter analysis for our target version
                    if compare_version in ["AX061AEI_6.6p31s1_PROD_sdy", "AX061AEI_6.4p6s1_PROD_sdy"]:
                        self.logger.warning(f"🔍 DETAILED FILTER DEBUG for {compare_version}:", extra={})
                        self.logger.warning(f"   Version filter matches: {version_filter.sum()}")
                        self.logger.warning(f"   Date filter matches: {date_filter.sum()}")
                        self.logger.warning(f"   Feature filter matches: {feature_filter.sum()}")
                        self.logger.warning(f"   Penetration filter matches: {penetration_filter.sum()}")
                        self.logger.warning(f"   Combined filter matches: {combined_filter.sum()}")

                        # Show which records pass which filters
                        if version_filter.sum() > 0:
                            version_matches = bulk_df[version_filter]
                            self.logger.warning(f"   Records with matching version:", extra={})
                            for idx, row in version_matches.iterrows():
                                date_match = date_filter.iloc[idx] if idx < len(date_filter) else False
                                feature_match = feature_filter.iloc[idx] if idx < len(feature_filter) else False
                                pen_match = penetration_filter.iloc[idx] if idx < len(penetration_filter) else False
                                self.logger.warning(f"     Row {idx}: date={date_match}, feature={feature_match}, pen={pen_match}, date_val={row.get('metrics_date')}, xconf={row.get('xconf_group')}")

                    data = bulk_df[combined_filter].copy()
                except Exception as e:
                    self.logger.error(f"Error combining filters: {e}", extra={})
                    # Fallback: apply filters sequentially
                    temp_df = bulk_df[version_filter] if version_filter.any() else bulk_df.iloc[0:0]
                    if not temp_df.empty:
                        temp_df = temp_df[date_filter.reindex(temp_df.index, fill_value=False)]
                    if not temp_df.empty:
                        temp_df = temp_df[feature_filter.reindex(temp_df.index, fill_value=False)]
                    if not temp_df.empty:
                        temp_df = temp_df[penetration_filter.reindex(temp_df.index, fill_value=False)]
                    data = temp_df.copy()
                self.logger.info(f"✅ BULK FILTER RESULT: Found {len(data)} matching COMPARE records for {compare_version}")
            else:
                data = pd.DataFrame()
                self.logger.warning(f"⚠️ BULK FILTER: Empty bulk DataFrame, no data to filter")
        else:
            # PRIMARY APPROACH: Direct data fetching for single version (all_issues_error_compare pattern)
            # Extract penetration from VTC entry if needed
            if not penetration and vtc_entry:
                current_penetration = vtc_entry.get('current_penetration', '')
                penetration = current_penetration  # Keep original for combined check
                self.logger.debug(f"🔍 COMPARE PENETRATION: {current_penetration}", extra={})

            # Check if this is a combined penetration
            if penetration and is_combined_penetration(penetration):
                components = split_penetration(penetration)
                self.logger.info(f"📊 Fetching COMPARE data for combined penetration: {penetration} → {components}", extra={})

                # Fetch data for each component
                component_results = []
                for component in components:
                    normalized_component = normalize_penetration(component)
                    self.logger.info(f"  Fetching component: {component} → {normalized_component}", extra={})

                    component_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                        versions=[compare_version],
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
                    # Get VTC total device count for compare
                    compare_total_devices = vtc_entry.get('compare_total_device_count', 0)

                    # Aggregate with correct percentage calculation
                    data = aggregate_penetration_metrics(
                        component_dataframes=component_results,
                        vtc_total_devices=compare_total_devices,
                        feature_name=feature
                    )
                    self.logger.info(f"✅ Aggregated {len(component_results)} components into {len(data)} rows")
                else:
                    data = pd.DataFrame()
                    self.logger.warning(f"No data found for any components of {penetration}", extra={})
            else:
                # Single penetration - existing logic
                normalized_penetration = self._normalize_penetration_for_query(penetration) if penetration else None

                self.logger.info(f"✅ DIRECT FETCH: Using proven single-version fetch for {compare_version}", extra={})
                data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[compare_version],  # SINGLE VERSION ONLY - key for data separation
                    start_date=start_date,
                    end_date=end_date,
                    feature=feature,
                    partner=partner,
                    platform=platform,
                    penetration=normalized_penetration
                )

                # Handle different return types
                if isinstance(data, list):
                    data = pd.DataFrame(data) if data else pd.DataFrame()
                elif data is None:
                    data = pd.DataFrame()

        # Tag data and fix platform
        if not data.empty:
            data['_data_source'] = 'compare'
            data['_doc_id'] = [str(uuid.uuid4()) for _ in range(len(data))]

            # Fix missing platform fields
            if 'platform' not in data.columns or data['platform'].isna().all():
                data['platform'] = platform

        self.logger.info(f"✅ Fetched {len(data)} compare records for {compare_version}")
        return data

    def _validate_data_separation(self, base_data: pd.DataFrame, compare_data: pd.DataFrame) -> bool:
        """
        Validate that data is properly separated between base and compare.

        Args:
            base_data: Base version data
            compare_data: Compare version data

        Returns:
            True if validation passes
        """
        # Check for unique doc IDs
        if not base_data.empty and not compare_data.empty:
            if '_doc_id' in base_data.columns and '_doc_id' in compare_data.columns:
                base_ids = set(base_data['_doc_id'])
                compare_ids = set(compare_data['_doc_id'])
                if base_ids.intersection(compare_ids):
                    self.logger.error("Found overlapping _doc_id between base and compare!", extra={})
                    return False

        # Check data sources
        if not base_data.empty and '_data_source' in base_data.columns:
            if not all(base_data['_data_source'] == 'base'):
                self.logger.error("Base data contains non-base sources!", extra={})
                return False

        if not compare_data.empty and '_data_source' in compare_data.columns:
            if not all(compare_data['_data_source'] == 'compare'):
                self.logger.error("Compare data contains non-compare sources!", extra={})
                return False

        self.logger.debug("✅ Data separation validation passed", extra={})
        return True

    def _get_affected_window(self, pipeline_parameters: Dict[str, Any], vtc_entry: Dict[str, Any]) -> int:
        """Get affected window size from parameters."""
        release_type = vtc_entry.get('release_type', 'post')
        decision_modes = pipeline_parameters.get('decision_modes', {})

        if decision_modes:
            mode_config = decision_modes.get(release_type, decision_modes.get('default', {}))
            return mode_config.get('affected_device_count_window', 1)

        return pipeline_parameters.get('affected_device_count_window', 1)

    def _get_statistical_window(self, pipeline_parameters: Dict[str, Any], vtc_entry: Dict[str, Any]) -> int:
        """Get statistical window size from parameters."""
        release_type = vtc_entry.get('release_type', 'post')
        decision_modes = pipeline_parameters.get('decision_modes', {})

        if decision_modes:
            mode_config = decision_modes.get(release_type, decision_modes.get('default', {}))
            return mode_config.get('statistical_analysis_window', 15)

        return pipeline_parameters.get('statistical_analysis_window', 15)

    def _build_result_document(self,
                              decision_result: List[Dict[str, Any]],
                              vtc_entry: Dict[str, Any],
                              event: Dict[str, Any],
                              pipeline_parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Build the final result document with ATA schema compliance.

        CRITICAL: Transform field names to match ATA standard schema.

        Args:
            decision_result: Decision engine results
            vtc_entry: VTC entry
            event: Event parameters
            pipeline_parameters: Pipeline configuration

        Returns:
            Result document conforming to ATA schema
        """
        # Extract metadata
        base_version = vtc_entry.get('base_version', '')
        compare_version = vtc_entry.get('compare_version', '')
        partner = event.get('partner', '')
        platform = event.get('platform', '')
        xconf_group = normalize_penetration(vtc_entry.get('base_penetration', ''))

        # Build parameters with transformed field names
        parameters = {}
        for marker_data in decision_result:
            marker_name = marker_data.get('marker', '')
            if not marker_name:
                continue

            # CRITICAL: Transform to ATA standard schema field names
            metrics = {
                'base_device_count': int(marker_data.get('base_affected_count', 0)),
                'compare_device_count': int(marker_data.get('compare_affected_count', 0)),
                'base_percentage': round(float(marker_data.get('base_metrics', 0.0)), 4),
                'compare_percentage': round(float(marker_data.get('compare_metrics', 0.0)), 4),
                'metrics_percentage': round(float(marker_data.get('percentage_diff', 0.0)), 4),
                'difference': round(float(marker_data.get('difference', 0.0)), 4),
                'moving_average': round(float(marker_data.get('moving_average', 0.0)), 4),
                'std_dev': round(float(marker_data.get('std_dev', 0.0)), 4),
                'decision': marker_data.get('decision', 'Go'),
                'tickets': marker_data.get('tickets', 'n/a'),
                'impact_score': 0.0  # Post-tune success rate doesn't use impact scores
            }

            parameters[marker_name] = {'metrics': metrics}

        # Skip if no parameters
        if not parameters:
            return None

        # Use ATAResultSchema.create_ata_result_document() - IDENTICAL to all_issues_error_compare
        compare_date = event.get('compare_date') or vtc_entry.get('compare_date', '')

        # Convert compare_date string to datetime object for proper schema handling
        if isinstance(compare_date, str):
            if not compare_date:  # Handle empty string
                self.logger.warning("Empty compare_date in event/vtc_entry", extra={})
                return None
            compare_date_obj = datetime.strptime(compare_date, '%Y-%m-%d')
        else:
            compare_date_obj = compare_date

        # Build attributes for the result document
        from shared.ATA.ata_result_schema import ATAResultSchema
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get('base_total_device_count', 0),
            compare_total_count=vtc_entry.get('compare_total_device_count', 0)
        )

        # Create the full ATA result document with proper datetime and timestamp - IDENTICAL to all_issues_error_compare
        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                'feature': 'post_tune_success_rate',
                'metrics_date': compare_date_obj,  # Pass datetime object, not string
                'xconf_group': xconf_group,
                'rdk_type': vtc_entry.get('platform', 'rdkv'),
                'tenant_id': 'comcast',
                'timestamp': int(datetime.now().timestamp() * 1000)  # Add timestamp field
            },
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters=parameters,
            analysis_date=compare_date  # analysis_date can be string
        )

        if result is None:
            self.logger.info(
                "[POST_TUNE_SUCCESS_RATE] Skipping result due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                    "run_id": vtc_entry.get('run_id'),
                },
            )
            return None

        return result

    def _build_error_result(self, vtc_entry: Dict, event: Dict, error_msg: str) -> Dict[str, Any]:
        """Build error result document."""
        return {
            'created_date': datetime.now(),
            'timestamp': int(datetime.now().timestamp() * 1000),
            'attributes': {
                'base_version': vtc_entry.get('base_version', ''),
                'compare_version': vtc_entry.get('compare_version', ''),
                'partner': event.get('partner', ''),
                'platform': event.get('platform', ''),
                'xconf_group': 'unknown',
                'feature': 'post_tune_success_rate'
            },
            'parameters': {},
            'error': error_msg
        }