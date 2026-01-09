#!/usr/bin/env python3
"""
Tune Metrics Success Rate Workflow Coordinator

This module implements the workflow coordination for tune metrics success rate analysis,
following the exact implementation of post_tune_success_rate_workflow_coordinator while
maintaining the unique decision engine for this feature.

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
    is_combined_penetration,
    split_penetration,
    normalize_penetration_components,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.data_layer.connection_manager import ConnectionManager
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.business_logic.tune_metrics_success_rate.metrics_calculator import TuneMetricsSuccessRateMetricsCalculator
from shared.ATA.business_logic.tune_metrics_success_rate.decision_engine import TuneMetricsSuccessRateDecisionEngine
from src.utils.logger import logger as global_logger
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator


class TuneMetricsSuccessRateWorkflowCoordinator:
    """
    Workflow coordinator for tune metrics success rate analysis.

    Ensures complete data separation and implements full feature parity
    with PostTuneSuccessRateWorkflowCoordinator.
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
        self.metrics_calculator = TuneMetricsSuccessRateMetricsCalculator(self.logger, self.data_fetcher)
        self.decision_engine = TuneMetricsSuccessRateDecisionEngine(self.logger)
        # Note: VersionDateResolver.resolve_dates is a static method, no need to instantiate
        self.schema_transformer = SchemaTransformer()
        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

        # Load pipeline configuration
        self._load_pipeline_config()

        self.logger.info("TuneMetricsSuccessRateWorkflowCoordinator initialized with data separation", extra={})

    def _load_pipeline_config(self):
        """Load pipeline configuration for tune metrics success rate."""
        try:
            import os
            config_path = os.path.join(
                os.path.dirname(__file__),
                '../../configuration/pipelines/tune_metrics_success_rate.json'
            )
            if os.path.exists(config_path):
                with open(config_path, 'r') as f:
                    self.pipeline_config = json.load(f)
                self.logger.info("Loaded tune metrics success rate pipeline configuration", extra={})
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
        Process multiple VTC entries for tune metrics success rate analysis.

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
                    'feature': parameters_dict.get('feature', 'tune_metrics_success_rate'),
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

    def process_single_vtc_entry(self,
                                vtc_entry: Dict[str, Any],
                                event: Dict[str, Any],
                                pipeline_parameters: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Process a single VTC entry - wrapper for backward compatibility.

        Args:
            vtc_entry: VTC entry to process
            event: Event parameters
            pipeline_parameters: Pipeline configuration parameters

        Returns:
            Result document or None
        """
        return self.execute_workflow(event, vtc_entry, pipeline_parameters, None)

    def execute_workflow(
        self,
        event: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        pipeline_parameters: Dict[str, Any],
        bulk_data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]] = None,
    ) -> Optional[Dict[str, Any]]:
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
            feature = event.get('feature', 'tune_metrics_success_rate')
            platform = event.get('platform') or vtc_entry.get('platform')
            partner = event.get('partner') or vtc_entry.get('partner')
            compare_date = event.get('compare_date')
            base_version = vtc_entry.get('base_version')
            compare_version = vtc_entry.get('compare_version')

            strategy_metadata = None
            if isinstance(pipeline_parameters, dict):
                strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata')

            penetration_context = self._resolve_penetration_context(
                vtc_entry,
                strategy_metadata=strategy_metadata,
            )

            effective_base_penetration = penetration_context.get('effective_base') or vtc_entry.get('base_penetration', '')
            effective_compare_penetration = penetration_context.get('effective_compare') or vtc_entry.get('current_penetration', '')
            base_filters = penetration_context.get('base_filters', [])
            compare_filters = penetration_context.get('compare_filters', base_filters)

            self.logger.info(
                "🔍 PENETRATION CONTEXT",
                extra={
                    "base_penetration": vtc_entry.get('base_penetration'),
                    "effective_base": effective_base_penetration,
                    "base_filters": base_filters,
                    "current_penetration": vtc_entry.get('current_penetration'),
                    "effective_compare": effective_compare_penetration,
                    "compare_filters": compare_filters,
                    "sub_type": penetration_context.get('sub_type_name'),
                    "tag_name": penetration_context.get('tag_name'),
                    "tag_active": penetration_context.get('tag_active'),
                },
            )

            self.logger.info(
                "📊 Processing tune metrics success rate",
                extra={
                    "base_version": base_version,
                    "compare_version": compare_version,
                },
            )

            # Resolve version-specific dates (static method)
            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)

            # Update pipeline parameters with resolved dates
            pipeline_parameters = dict(pipeline_parameters or {})
            pipeline_parameters['resolved_dates'] = resolved_dates
            pipeline_parameters['vtc_entry'] = vtc_entry  # Add VTC entry for decision engine
            pipeline_parameters['base_version_date'] = resolved_dates.get('base_version_date') or resolved_dates.get('compare_date')
            pipeline_parameters['compare_version_date'] = resolved_dates.get('compare_version_date') or resolved_dates.get('compare_date')
            pipeline_parameters['penetration_filters'] = {
                'base': base_filters,
                'compare': compare_filters,
                'context': penetration_context,
            }
            pipeline_parameters['penetration_filters_payload'] = penetration_context.get('pipeline_payload')
            pipeline_parameters['penetration_sub_type'] = penetration_context.get('sub_type_name')
            pipeline_parameters['penetration_sub_type_active'] = penetration_context.get('sub_type_active')
            pipeline_parameters['penetration_sub_type_token_count'] = penetration_context.get('sub_type_token_count')
            pipeline_parameters['penetration_sub_type_tokens'] = penetration_context.get('sub_type_tokens')
            pipeline_parameters['penetration_sub_type_tokens_truncated'] = penetration_context.get('sub_type_tokens_truncated')
            pipeline_parameters['penetration_filters_base_tokens'] = penetration_context.get('base_components')
            pipeline_parameters['penetration_filters_compare_tokens'] = penetration_context.get('compare_components')
            pipeline_parameters['penetration_tag_type'] = penetration_context.get('tag_name')
            pipeline_parameters['penetration_tag_active'] = penetration_context.get('tag_active')
            pipeline_parameters['penetration_tag_type_v1'] = penetration_context.get('tag_name')
            pipeline_parameters['penetration_tag_active_v1'] = penetration_context.get('tag_active')

            # Fetch base version data
            base_data = self._fetch_base_data(
                base_version,
                resolved_dates,
                feature,
                platform,
                partner,
                pipeline_parameters,
                vtc_entry,
                penetration_context,
                bulk_data,
            )

            # Fetch compare version data
            compare_data = self._fetch_compare_data(
                compare_version,
                resolved_dates,
                feature,
                platform,
                partner,
                pipeline_parameters,
                vtc_entry,
                penetration_context,
                bulk_data,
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
                platform=platform
            )

            # Check if metrics calculation was successful
            if metrics_result.get('status') != 'success':
                self.logger.warning(f"Metrics calculation failed: {metrics_result.get('message')}")
                return None

            # Apply decision logic using TuneMetricsSuccessRate decision engine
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

    def _resolve_penetration_context(
        self,
        vtc_entry: Dict[str, Any],
        strategy_metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Resolve penetration filters, component sequences, and subtype metadata."""

        pen_context = self.penetration_orchestrator.prepare_penetration_context(
            vtc_entry or {},
            strategy_metadata=strategy_metadata,
        )

        raw_context: Dict[str, Any] = dict(pen_context.raw_context or {})

        base_filters = list(pen_context.base_filters or [])
        compare_filters = list(pen_context.compare_filters or base_filters)

        vtc_entry["_resolved_base_penetrations"] = base_filters
        vtc_entry["_resolved_compare_penetrations"] = compare_filters

        sub_type_tokens = raw_context.get("sub_type_tokens", [])
        sub_type_token_count = raw_context.get("sub_type_token_count", len(sub_type_tokens))
        sub_type_tokens_truncated = raw_context.get("sub_type_tokens_truncated", False)
        sub_type_name = pen_context.sub_type_name
        sub_type_active = raw_context.get("sub_type_active", bool(sub_type_name))

        return {
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "effective_base": raw_context.get("effective_base_penetration") or pen_context.base_penetration,
            "effective_compare": raw_context.get("effective_compare_penetration") or pen_context.compare_penetration,
            "base_components": list(pen_context.base_components or []),
            "compare_components": list(pen_context.compare_components or []),
            "sub_type_name": sub_type_name,
            "sub_type_active": sub_type_active,
            "sub_type_token_count": sub_type_token_count,
            "sub_type_tokens": sub_type_tokens,
            "sub_type_tokens_truncated": sub_type_tokens_truncated,
            "tag_name": pen_context.tag_name,
            "tag_active": pen_context.tag_active,
            "pipeline_payload": pen_context.pipeline_parameters,
            "raw_context": raw_context,
        }

    def _normalize_penetration_for_query(self, penetration: Optional[Union[str, List[str]]]) -> Union[str, List[str], None]:
        """Normalize penetration or component token for data fetches."""
        if not penetration:
            return None

        if isinstance(penetration, list):
            return [normalize_penetration(token) for token in penetration]

        if is_combined_penetration(penetration):
            components = split_penetration(penetration)
            return normalize_penetration_components(components)

        return normalize_penetration(penetration)

    def _fetch_base_data(
        self,
        base_version: str,
        resolved_dates: Dict[str, Any],
        feature: str,
        platform: str,
        partner: str,
        pipeline_parameters: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        penetration_context: Dict[str, Any],
        bulk_data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]] = None,
    ) -> pd.DataFrame:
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
        base_penetration_vtc = vtc_entry.get('base_penetration', '')
        release_type = vtc_entry.get('release_type', 'post')

        if release_type == 'post' and base_penetration_vtc and is_combined_penetration(base_penetration_vtc):
            # CRITICAL: Only fetch 1 day for post-release combined penetrations
            actual_window = 1
            self.logger.info(f"📊 Using 1-day window for post-release combined penetration: {base_penetration_vtc}", extra={})
        else:
            actual_window = statistical_window

        start_date = base_date - timedelta(days=actual_window - 1)
        end_date = base_date

        self.logger.info(f"Fetching BASE data: {base_version} from {start_date} to {end_date}", extra={})

        base_filters = list(penetration_context.get('base_filters', []) or [])
        base_components = list(penetration_context.get('base_components', []) or [])
        sub_type = penetration_context.get('sub_type_name')
        tag_type = (
            penetration_context.get('tag_name')
            if penetration_context.get('tag_active')
            else None
        )
        run_id = pipeline_parameters.get('run_id') if isinstance(pipeline_parameters, dict) else None
        vtc_id = str(vtc_entry.get('_id') or vtc_entry.get('vtc_id') or base_version)

        data = pd.DataFrame()

        if base_components:
            self.logger.info(
                "📊 Fetching BASE data for combined penetration",
                extra={
                    'components': base_components,
                    'sub_type': sub_type,
                    'base_version': base_version,
                },
            )

            def _fetch_component(component_filters: List[str], component_label: str) -> pd.DataFrame:
                filters_to_use = component_filters
                if isinstance(filters_to_use, list) and len(filters_to_use) == 1:
                    filters_to_use = filters_to_use[0]

                result = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[base_version],
                    start_date=start_date,
                    end_date=end_date,
                    feature=feature,
                    partner=partner,
                    platform=platform,
                    penetration=filters_to_use,
                )

                if isinstance(result, list):
                    return pd.DataFrame(result) if result else pd.DataFrame()

                return result if isinstance(result, pd.DataFrame) else pd.DataFrame()

            component_results = self.penetration_orchestrator.iterate_penetration_components(
                components=base_components,
                sub_type=sub_type,
                fetch_callback=_fetch_component,
                run_id=run_id,
                vtc_id=vtc_id,
                context='base',
                tag_type=tag_type,
            )

            if component_results:
                base_total_devices = vtc_entry.get('base_total_device_count', 0)
                data = aggregate_penetration_metrics(
                    component_dataframes=component_results,
                    vtc_total_devices=base_total_devices,
                    feature_name=feature,
                )
            else:
                self.logger.warning("No base component data returned for combined penetration", extra={})
        else:
            filters_to_use = base_filters or penetration_context.get('effective_base')
            normalized_filters = self._normalize_penetration_for_query(filters_to_use)

            self.logger.info(
                "✅ DIRECT FETCH: Using single-penetration fetch for base",
                extra={
                    'filters': normalized_filters,
                    'base_version': base_version,
                },
            )

            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[base_version],
                start_date=start_date,
                end_date=end_date,
                feature=feature,
                partner=partner,
                platform=platform,
                penetration=normalized_filters,
            )

            if isinstance(data, list):
                data = pd.DataFrame(data) if data else pd.DataFrame()
            elif not isinstance(data, pd.DataFrame):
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

    def _fetch_compare_data(
        self,
        compare_version: str,
        resolved_dates: Dict[str, Any],
        feature: str,
        platform: str,
        partner: str,
        pipeline_parameters: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        penetration_context: Dict[str, Any],
        bulk_data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]] = None,
    ) -> pd.DataFrame:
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
        compare_penetration_vtc = vtc_entry.get('current_penetration', '')
        release_type = vtc_entry.get('release_type', 'post')

        if release_type == 'pre':
            # PRE-release: Compare version ALWAYS needs SINGLE DAY
            actual_window = 1
            self.logger.info(f"PRE-release: Using SINGLE DAY for compare version (date: {compare_date})")
        elif release_type == 'post' and compare_penetration_vtc and is_combined_penetration(compare_penetration_vtc):
            # CRITICAL: Only fetch 1 day for post-release combined penetrations
            actual_window = 1
            self.logger.info(f"📊 Using 1-day window for post-release combined penetration: {compare_penetration_vtc}", extra={})
        else:
            actual_window = affected_window

        start_date = compare_date - timedelta(days=actual_window - 1)
        end_date = compare_date

        self.logger.info(f"Fetching COMPARE data: {compare_version} from {start_date} to {end_date}", extra={})

        compare_filters = list(penetration_context.get('compare_filters', []) or [])
        compare_components = list(penetration_context.get('compare_components', []) or [])
        sub_type = penetration_context.get('sub_type_name')
        tag_type = (
            penetration_context.get('tag_name')
            if penetration_context.get('tag_active')
            else None
        )
        run_id = pipeline_parameters.get('run_id') if isinstance(pipeline_parameters, dict) else None
        vtc_id = str(vtc_entry.get('_id') or vtc_entry.get('vtc_id') or compare_version)

        data = pd.DataFrame()

        if compare_components:
            self.logger.info(
                "📊 Fetching COMPARE data for combined penetration",
                extra={
                    'components': compare_components,
                    'sub_type': sub_type,
                    'compare_version': compare_version,
                },
            )

            def _fetch_component(component_filters: List[str], component_label: str) -> pd.DataFrame:
                filters_to_use = component_filters
                if isinstance(filters_to_use, list) and len(filters_to_use) == 1:
                    filters_to_use = filters_to_use[0]

                result = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                    versions=[compare_version],
                    start_date=start_date,
                    end_date=end_date,
                    feature=feature,
                    partner=partner,
                    platform=platform,
                    penetration=filters_to_use,
                )

                if isinstance(result, list):
                    return pd.DataFrame(result) if result else pd.DataFrame()

                return result if isinstance(result, pd.DataFrame) else pd.DataFrame()

            component_results = self.penetration_orchestrator.iterate_penetration_components(
                components=compare_components,
                sub_type=sub_type,
                fetch_callback=_fetch_component,
                run_id=run_id,
                vtc_id=vtc_id,
                context='compare',
                tag_type=tag_type,
            )

            if component_results:
                compare_total_devices = vtc_entry.get('compare_total_device_count', 0)
                data = aggregate_penetration_metrics(
                    component_dataframes=component_results,
                    vtc_total_devices=compare_total_devices,
                    feature_name=feature,
                )
            else:
                self.logger.warning("No compare component data returned for combined penetration", extra={})
        else:
            filters_to_use = compare_filters or penetration_context.get('effective_compare')
            normalized_filters = self._normalize_penetration_for_query(filters_to_use)

            self.logger.info(
                "✅ DIRECT FETCH: Using single-penetration fetch for compare",
                extra={
                    'filters': normalized_filters,
                    'compare_version': compare_version,
                },
            )

            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[compare_version],
                start_date=start_date,
                end_date=end_date,
                feature=feature,
                partner=partner,
                platform=platform,
                penetration=normalized_filters,
            )

            if isinstance(data, list):
                data = pd.DataFrame(data) if data else pd.DataFrame()
            elif not isinstance(data, pd.DataFrame):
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
        resolved_base_filters = vtc_entry.get('_resolved_base_penetrations') or []
        xconf_group = resolved_base_filters[0] if resolved_base_filters else normalize_penetration(vtc_entry.get('base_penetration', ''))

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
                'impact_score': 0.0  # Tune metrics success rate doesn't use impact scores
            }

            parameters[marker_name] = {'metrics': metrics}

        # Skip if no parameters
        if not parameters:
            return None

        # Use ATAResultSchema.create_ata_result_document() - IDENTICAL to post_tune_success_rate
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

        # Create the full ATA result document with proper datetime and timestamp
        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                'feature': 'tune_metrics_success_rate',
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
                "[TUNE_METRICS_SUCCESS_RATE] Skipping result due to empty parameters",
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
                'feature': 'tune_metrics_success_rate'
            },
            'parameters': {},
            'error': error_msg
        }