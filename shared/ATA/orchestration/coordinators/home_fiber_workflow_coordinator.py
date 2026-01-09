"""
Storm Ready Workflow Coordinator with full data separation.

This coordinator implements complete data separation between base and compare versions,
following the all_issues_error_compare pattern exactly.
"""

import json
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Union
import pandas as pd
import uuid

from src.utils.logger import logger as powertools_logger
from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.penetration_utils import (
    is_combined_penetration,
    apply_gate_wise_override,
    resolve_xconf_group_from_vtc,
    get_component_filter_sequence,
    normalize_xconf_value,
    is_subtype_strict,
    tag_dataframe_with_version_info,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator


class HomeFiberWorkflowCoordinator:
    """
    Workflow coordinator for storm ready feature with complete data separation.

    Key features:
    - Separate fetch functions per version (no blending)
    - Data source tagging (_data_source, _doc_id)
    - Version date resolution with fallback
    - Platform field fixing
    - Empty result filtering
    - Schema-compliant output
    """

    def __init__(self, connection_manager, service_registry):
        """Initialize the Storm Ready workflow coordinator."""
        self.connection_manager = connection_manager
        self.service_registry = service_registry
        self.logger = service_registry.get_service('logger') or powertools_logger
        self.data_fetcher = service_registry.get_service('data_fetcher')

        # Load pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize components
        from shared.ATA.business_logic.home_fiber import (
            HomeFiberMetricsCalculator,
            HomeFiberDecisionEngine,
            HomeFiberHierarchicalReconstructor
        )
        self.metrics_calculator = HomeFiberMetricsCalculator(self.data_fetcher, self.logger)
        self.decision_engine = HomeFiberDecisionEngine(self.logger)
        self.reconstructor = HomeFiberHierarchicalReconstructor(self.logger)

        self.schema_transformer = SchemaTransformer()

        # Initialize penetration orchestrator for subtype support
        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load pipeline configuration for storm ready."""
        try:
            import os
            config_path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                'configuration', 'pipelines', 'home_fiber.json'
            )

            if os.path.exists(config_path):
                with open(config_path, 'r') as f:
                    return json.load(f)
            else:
                self.logger.warning(f"Pipeline config not found at {config_path}, using defaults")
                return self._get_default_config()
        except Exception as e:
            self.logger.error(f"Failed to load pipeline config: {e}", extra={})
            return self._get_default_config()

    def _get_default_config(self) -> Dict[str, Any]:
        """Get default configuration if file not found."""
        return {
            "feature_name": "home_fiber",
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
            },
            "parameters": {}
        }

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters_dict: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries for storm ready analysis.

        Args:
            vtc_entries: List of VTC entries to process
            parameters_dict: Event parameters

        Returns:
            List of result documents
        """

        all_results = []

        for vtc_entry in vtc_entries:
            try:
                # Create event from parameters and VTC entry
                event = {
                    'feature': parameters_dict.get('feature', 'home_fiber'),
                    'platform': parameters_dict.get('platform') or vtc_entry.get('platform'),
                    'partner': parameters_dict.get('partner') or vtc_entry.get('partner'),
                    'compare_date': vtc_entry.get('compare_date')
                }

                # Execute workflow for this VTC
                result = self.execute_workflow(
                    event,
                    vtc_entry,
                    self.pipeline_config.get('parameters', {})
                )

                # Only add non-empty results
                if result is not None and result.get('parameters'):
                    all_results.append(result)
                else:
                    self.logger.info(
                        f"Skipping empty result for {vtc_entry.get('base_version')} vs "
                        f"{vtc_entry.get('compare_version')}"
                    )

            except Exception as e:
                self.logger.error(f"Failed to process VTC entry: {e}", extra={})
                error_result = self._build_error_result(vtc_entry, event, str(e))
                if error_result is not None:
                    all_results.append(error_result)

        return all_results

    def execute_workflow(
        self,
        event: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        pipeline_parameters: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        Execute the storm ready workflow with complete data separation.

        Args:
            event: Event parameters
            vtc_entry: VTC entry with version information
            pipeline_parameters: Pipeline configuration parameters

        Returns:
            Result document or None if no data
        """
        apply_gate_wise_override(vtc_entry)

        self.logger.info(
            f"🚀 [HOME_FIBER] Starting workflow for {vtc_entry.get('base_version')} vs "
            f"{vtc_entry.get('compare_version')}"
        )

        # Extract parameters
        feature = event.get('feature', 'home_fiber')
        platform = event.get('platform', vtc_entry.get('platform', 'unknown'))
        partner = event.get('partner', vtc_entry.get('partner', 'unknown'))
        compare_date_str = event.get('compare_date')

        # Parse dates
        compare_date = pd.to_datetime(compare_date_str) if compare_date_str else None
        if not compare_date:
            self.logger.error("No compare_date available", extra={})
            return None

        # Get version information
        base_version = vtc_entry.get('base_version')
        compare_version = vtc_entry.get('compare_version')
        release_type = vtc_entry.get('release_type', 'post')

        # Get device counts
        base_total_devices = vtc_entry.get('base_total_device_count', 0)
        compare_total_devices = vtc_entry.get('compare_total_device_count', 0)

        # Resolve version-specific dates
        resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)

        # Parse date strings to datetime objects
        base_version_date = pd.to_datetime(resolved_dates['base_version_date']) if resolved_dates['base_version_date'] else compare_date
        compare_version_date = pd.to_datetime(resolved_dates['compare_version_date']) if resolved_dates['compare_version_date'] else compare_date

        # Get time windows based on release type
        decision_mode = self.pipeline_config.get('decision_modes', {}).get(
            release_type,
            self.pipeline_config.get('decision_modes', {}).get('post', {})
        )
        affected_window_days = decision_mode.get('affected_device_count_window', 1)
        statistical_window_days = decision_mode.get('statistical_analysis_window', 15)

        # Resolve penetration context for Gate Wise comparisons using orchestrator
        pen_context = self.penetration_orchestrator.prepare_penetration_context(
            vtc_entry=vtc_entry,
            strategy_metadata=None,
        )

        raw_penetration_context = dict(pen_context.raw_context or {})

        # Extract penetration filters and metadata
        base_filters = list(pen_context.base_filters)
        compare_filters = list(pen_context.compare_filters)
        sub_type_name = pen_context.sub_type_name
        effective_base_penetration = pen_context.base_penetration
        effective_compare_penetration = pen_context.compare_penetration

        # Get component filter sequences for logging
        base_component_sequence = get_component_filter_sequence(
            raw_penetration_context,
            "base_component_filters",
            fallback_penetration=effective_base_penetration,
        )
        compare_component_sequence = get_component_filter_sequence(
            raw_penetration_context,
            "compare_component_filters",
            fallback_penetration=effective_compare_penetration,
        )

        # Log penetration context resolution
        self.logger.info(
            "Penetration context resolved",
            extra={
                "base_penetration": effective_base_penetration,
                "compare_penetration": effective_compare_penetration,
                "sub_type_name": sub_type_name,
                "tag_name": pen_context.tag_name,
                "tag_active": pen_context.tag_active,
                "is_base_combined": pen_context.is_base_combined,
                "is_compare_combined": pen_context.is_compare_combined,
                "base_components": pen_context.base_components,
                "compare_components": pen_context.compare_components,
                "subtype_strict_mode": is_subtype_strict(),
            }
        )

        # Log penetration filters built
        self.logger.info(
            "Penetration filters built for home_fiber",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "base_component_sequence": base_component_sequence,
                "compare_component_sequence": compare_component_sequence,
                "sub_type_applied": bool(sub_type_name),
                "tag_name": pen_context.tag_name,
                "tag_active": pen_context.tag_active,
            }
        )

        # Fix 2: Date Window Adjustment for Combined Penetrations (Post-Release)
        # Fix 3: PRE-release compare version ALWAYS needs SINGLE DAY for 1:1 mapping with daily_metrics
        # Determine fetch windows based on release type and penetration type
        if release_type == 'post' and pen_context.is_base_combined:
            base_window = affected_window_days  # CRITICAL: Only 1 day for post-release combined
        else:
            base_window = max(affected_window_days, statistical_window_days)

        if release_type == 'pre':
            # PRE-release: Compare version ALWAYS needs SINGLE DAY
            compare_window = 1
            self.logger.info(f"PRE-release: Using SINGLE DAY for compare version (date: {compare_version_date})")
        elif release_type == 'post' and pen_context.is_compare_combined:
            compare_window = affected_window_days  # CRITICAL: Only 1 day for post-release combined
        else:
            compare_window = max(affected_window_days, statistical_window_days)

        # CRITICAL: Fetch data separately for each version with penetration support
        base_data = self._fetch_version_data(
            version=base_version,
            feature=feature,
            partner=partner,
            platform=platform,
            reference_date=base_version_date,
            window_days=base_window,
            data_source='base',
            pen_context=pen_context,
            vtc_entry=vtc_entry,
            run_id=vtc_entry.get('_id', 'home_fiber')
        )

        compare_data = self._fetch_version_data(
            version=compare_version,
            feature=feature,
            partner=partner,
            platform=platform,
            reference_date=compare_version_date,
            window_days=compare_window,
            data_source='compare',
            pen_context=pen_context,
            vtc_entry=vtc_entry,
            run_id=vtc_entry.get('_id', 'home_fiber')
        )

        runtime_pipeline_params = dict(pipeline_parameters) if pipeline_parameters else {}
        runtime_pipeline_params['comparison_type'] = vtc_entry.get('comparison_type', runtime_pipeline_params.get('comparison_type'))

        # Build comprehensive penetration filter payload with subtype metadata
        runtime_pipeline_params['penetration_filters'] = {
            'base': base_filters,
            'compare': compare_filters,
            'context': {
                'base_filters': base_filters,
                'compare_filters': compare_filters,
                'effective_base_penetration': raw_penetration_context.get('effective_base_penetration'),
                'effective_compare_penetration': raw_penetration_context.get('effective_compare_penetration'),
                'sub_type_name': sub_type_name,
                'tag_name': pen_context.tag_name,
                'tag_active': pen_context.tag_active,
            }
        }

        # Add subtype metadata to pipeline parameters
        runtime_pipeline_params['subtype_strict_mode'] = is_subtype_strict()
        runtime_pipeline_params['sub_type_name'] = sub_type_name
        runtime_pipeline_params['penetration_filters_built'] = True
        runtime_pipeline_params['base_component_sequence'] = base_component_sequence
        runtime_pipeline_params['compare_component_sequence'] = compare_component_sequence
        runtime_pipeline_params['resolved_dates'] = {
            'base_version_date': base_version_date.strftime('%Y-%m-%d') if isinstance(base_version_date, pd.Timestamp) else None,
            'compare_version_date': compare_version_date.strftime('%Y-%m-%d') if isinstance(compare_version_date, pd.Timestamp) else None,
        }
        runtime_pipeline_params['penetration_tag_type'] = pen_context.tag_name
        runtime_pipeline_params['penetration_tag_active'] = pen_context.tag_active
        runtime_pipeline_params['penetration_tag_type_v1'] = pen_context.tag_name
        runtime_pipeline_params['penetration_tag_active_v1'] = pen_context.tag_active
        runtime_pipeline_params['partner'] = partner
        if (
            'comparison_temporal_config' not in runtime_pipeline_params
            and pipeline_parameters
            and pipeline_parameters.get('comparison_temporal_config')
        ):
            runtime_pipeline_params['comparison_temporal_config'] = pipeline_parameters.get('comparison_temporal_config')

        # Check if we have data
        if self._is_empty_data(base_data) and self._is_empty_data(compare_data):
            self.logger.warning("No data found for either version", extra={})
            return None

        # Calculate metrics with separation
        metrics = self.metrics_calculator.calculate_metrics_separated(
            base_data=base_data,
            compare_data=compare_data,
            base_total_device_count=base_total_devices,
            compare_total_device_count=compare_total_devices,
            release_type=release_type,
            affected_window_days=affected_window_days,
            statistical_window_days=statistical_window_days,
            compare_date=compare_date,
            base_version_date=base_version_date,
            compare_version_date=compare_version_date,
            pipeline_parameters=runtime_pipeline_params,
            partner=partner,
            vtc_entry=vtc_entry,
        )

        if not metrics:
            status = self.metrics_calculator.get_latest_status()
            message = self.metrics_calculator.get_latest_message()
            if status == 'no_data':
                return self._build_no_data_result(
                    vtc_entry,
                    event,
                    base_version_date,
                    compare_version_date,
                    message,
                    affected_window_days,
                    statistical_window_days,
                )
            self.logger.warning("No metrics calculated", extra={})
            return None

        # Apply decision engine
        decision_results = self.decision_engine.calculate_decision_for_all_markers(
            metrics,
            {'release_type': release_type}
        )

        # Build result document with parsed dates
        resolved_with_datetime = {
            'compare_date': compare_date,
            'base_version_date': base_version_date,
            'compare_version_date': compare_version_date
        }
        result = self._build_result_document(
            vtc_entry,
            event,
            decision_results,
            resolved_with_datetime
        )

        if result is None:
            self.logger.info(
                "[HOME_FIBER] Skipping VTC result because schema filtering removed all parameters",
                extra={
                    "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                    "run_id": vtc_entry.get('run_id'),
                },
            )
            return None

        result['status'] = self.metrics_calculator.get_latest_status() or 'success'

        return result

    def _build_no_data_result(
        self,
        vtc_entry: Dict[str, Any],
        event: Dict[str, Any],
        base_version_date: Optional[pd.Timestamp],
        compare_version_date: Optional[pd.Timestamp],
        message: Optional[str],
        affected_window_days: int,
        statistical_window_days: int,
    ) -> Dict[str, Any]:
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get('base_total_device_count', 0),
            compare_total_count=vtc_entry.get('compare_total_device_count', 0)
        )

        xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                'feature': 'home_fiber',
                'metrics_date': event.get('compare_date'),
                'xconf_group': xconf_group,
                'rdk_type': event.get('platform', 'rdkb'),
                'tenant_id': 'default_tenant',
            },
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters={},
            analysis_date=event.get('compare_date'),
        )

        if result is None:
            self.logger.info(
                "[HOME_FIBER] Skipping no-data result due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                    "run_id": vtc_entry.get('run_id'),
                },
            )
            return None

        result['status'] = 'no_data'
        result['parameters'] = {}

        if message:
            result['message'] = message

        return result

    def _fetch_version_data(
        self,
        version: str,
        feature: str,
        partner: str,
        platform: str,
        reference_date: datetime,
        window_days: int,
        data_source: str,
        pen_context,
        vtc_entry: Dict[str, Any],
        run_id: Optional[str] = None
    ) -> pd.DataFrame:
        """
        Fetch data for a single version using PenetrationOrchestrator callback pattern.

        CRITICAL: Each fetch is constrained to a single version only.
        """

        if not reference_date:
            return pd.DataFrame()

        canonical_source = 'base' if str(data_source).lower() == 'base' else (
            'compare' if str(data_source).lower() == 'compare' else str(data_source).lower()
        )

        def _apply_canonical_metadata(df: pd.DataFrame, context_label: Optional[str] = None) -> pd.DataFrame:
            """Ensure _data_source is canonical and apply optional context tagging."""
            if df is None:
                return df

            result = df.copy()

            result['_data_source'] = canonical_source

            if context_label:
                if '_source_context' not in result.columns:
                    result['_source_context'] = context_label
                else:
                    result['_source_context'] = result['_source_context'].where(
                        result['_source_context'].notna(),
                        context_label,
                    )
            else:
                if '_source_context' not in result.columns:
                    result['_source_context'] = canonical_source
                else:
                    result['_source_context'] = result['_source_context'].fillna(canonical_source)

            return result

        # Calculate date range
        start_date = reference_date - timedelta(days=window_days)
        end_date = reference_date

        # Get filters based on data source
        if data_source == 'base':
            filters = pen_context.base_fetch_filters
            is_combined = pen_context.is_base_combined
            components = pen_context.base_components
            sub_type = pen_context.sub_type_name
            total_devices = vtc_entry.get('base_total_device_count', 0)
        else:
            filters = pen_context.compare_fetch_filters
            is_combined = pen_context.is_compare_combined
            components = pen_context.compare_components
            sub_type = pen_context.sub_type_name
            total_devices = vtc_entry.get('compare_total_device_count', 0)
        tag_type = pen_context.tag_name

        # Create fetch callback for component iteration
        def _fetch_callback(component_filters: List[str], component_label: str) -> pd.DataFrame:
            """Callback to fetch data for a single component."""
            normalized_filters = list(component_filters or [])

            self.logger.info(
                f"📥 [HOME_FIBER] Fetching {data_source} component data",
                extra={
                    "version": version,
                    "start": start_date.strftime('%Y-%m-%d'),
                    "end": end_date.strftime('%Y-%m-%d'),
                    "component_label": component_label,
                    "component_filters": normalized_filters,
                    "tag_type": tag_type,
                }
            )

            dataset = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],
                start_date=start_date,
                end_date=end_date,
                feature=feature,
                partner=partner,
                platform=platform,
                penetration=normalized_filters or None,
            )

            if dataset is None:
                return pd.DataFrame()

            if isinstance(dataset, list):
                component_frame = pd.DataFrame(dataset)
            elif isinstance(dataset, pd.DataFrame):
                component_frame = dataset.copy()
            else:
                component_frame = pd.DataFrame(dataset)

            if component_frame.empty:
                return component_frame

            component_context = f"{feature}_{data_source}_component_{component_label}" if component_label else f"{feature}_{data_source}"

            tagged = tag_dataframe_with_version_info(
                component_frame,
                vtc_entry,
                data_source=data_source,
                version_hint=data_source,
                run_id=run_id,
            )

            tagged = _apply_canonical_metadata(tagged, component_context)

            if "xconf_group" not in tagged.columns and component_label:
                tagged["xconf_group"] = component_label
            if "xconf_group_normalized" not in tagged.columns and "xconf_group" in tagged.columns:
                tagged["xconf_group_normalized"] = tagged["xconf_group"].apply(
                    lambda value: "" if pd.isna(value) else normalize_xconf_value(value)
                )

            tagged["_requested_penetration_filters"] = [list(normalized_filters)] * len(tagged)

            return tagged

        # Fetch data using callback pattern
        if is_combined:
            self.logger.info(
                f"📥 [HOME_FIBER] Fetching {data_source} data for combined penetration",
                extra={
                    "components": components,
                    "version": version,
                    "sub_type": sub_type,
                    "tag_type": tag_type,
                }
            )

            # Use orchestrator to iterate through components
            component_results = self.penetration_orchestrator.iterate_penetration_components(
                components=components,
                sub_type=sub_type,
                fetch_callback=_fetch_callback,
                run_id=run_id or "home_fiber",
                vtc_id=vtc_entry.get('_id', 'unknown'),
                context=data_source,
                tag_type=tag_type,
            )

            # Aggregate results
            if component_results:
                data = aggregate_penetration_metrics(
                    component_dataframes=component_results,
                    vtc_total_devices=total_devices,
                    feature_name=feature,
                )
                if not data.empty:
                    aggregated_context = f"{feature}_{data_source}_combined"
                    data = _apply_canonical_metadata(data, aggregated_context)
                    data["_requested_window_days"] = window_days
                    if filters:
                        data["_requested_penetration_filters"] = [list(filters)] * len(data)
            else:
                data = pd.DataFrame()
        else:
            # Single penetration - use callback directly
            self.logger.info(
                f"📥 [HOME_FIBER] Fetching {data_source} data",
                extra={
                    "version": version,
                    "start": start_date.strftime('%Y-%m-%d'),
                    "end": end_date.strftime('%Y-%m-%d'),
                    "filters": filters
                }
            )

            data = _fetch_callback(filters or [], filters[0] if filters else data_source)

            context_label = None
            if not data.empty:
                existing_context = data.get("_source_context") if hasattr(data, "get") else None
                if existing_context is None:
                    context_label = f"{feature}_{data_source}"
            else:
                context_label = f"{feature}_{data_source}_empty"

            if data.empty and filters:
                normalized_tokens = [str(token).lower() for token in filters]
                if "general_population" not in normalized_tokens:
                    self.logger.warning(
                        "[HOME_FIBER] No data for penetration filters %s, retrying with general_population fallback",
                        filters,
                    )
                    data = _fetch_callback(["general_population"], "general_population")

            data = _apply_canonical_metadata(data, context_label)

        # Tag data with version info and normalized columns
        if not data.empty:
            data = tag_dataframe_with_version_info(
                data,
                vtc_entry,
                data_source=data_source,
                version_hint=data_source,
                run_id=run_id,
            )

            data = _apply_canonical_metadata(data)

            data["_requested_window_days"] = window_days
            if filters:
                data["_requested_penetration_filters"] = [list(filters)] * len(data)

            # Fix platform field if missing
            if 'platform' not in data.columns or data['platform'].isna().all():
                data['platform'] = platform
                self.logger.info(f"Fixed missing platform field with: {platform}", extra={})

            # Enhanced logging
            if 'parameters' in data.columns:
                sample_row = data.iloc[0]
                self.logger.info(
                    f"📊 [home_fiber DEBUG] Data fetched successfully",
                    extra={
                        "records_count": len(data),
                        "columns": list(data.columns),
                        "has_parameters": 'parameters' in data.columns,
                        "sample_parameters": list(sample_row.get('parameters', {}).keys())
                            if isinstance(sample_row.get('parameters'), dict) else "N/A",
                        "platforms_in_data": list(data['platform'].unique())
                            if 'platform' in data.columns else "N/A",
                        "data_source": data_source
                    }
                )
        else:
            # For empty DataFrame, still add required columns
            data = _apply_canonical_metadata(data, f"{feature}_{data_source}_empty")
            data['_doc_id'] = []
            data['platform'] = []

        return data

    def _is_empty_data(self, data: Union[pd.DataFrame, List, None]) -> bool:
        """Check if data is empty, handling different types."""
        if data is None:
            return True
        if isinstance(data, pd.DataFrame):
            return data.empty
        if isinstance(data, list):
            return len(data) == 0
        return True

    def _build_result_document(
        self,
        vtc_entry: Dict[str, Any],
        event: Dict[str, Any],
        markers: List[Dict[str, Any]],
        resolved_dates: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Build schema-compliant result document with hierarchical structure support.

        CRITICAL: Transform field names to match ATA standard schema.
        """

        # Add metric_path to each marker for hierarchical reconstruction
        for marker in markers:
            # Use 'code' field as metric_path if not already set
            if 'metric_path' not in marker:
                marker['metric_path'] = marker.get('code', '')

        # Use hierarchical reconstructor to build nested structure
        parameters = self.reconstructor.reconstruct_from_flat_parameters(markers)

        # Build attributes using ATAResultSchema
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get('base_total_device_count', 0),
            compare_total_count=vtc_entry.get('compare_total_device_count', 0)
        )

        # Determine xconf_group from base_penetration
        xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

        # Create final document using ATAResultSchema for proper schema compliance
        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                'feature': 'home_fiber',
                'metrics_date': resolved_dates.get('compare_date'),
                'xconf_group': xconf_group,
                'rdk_type': event.get('platform', 'rdkb'),  # Use platform as rdk_type
                'tenant_id': 'default_tenant'
            },
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters=parameters,
            analysis_date=resolved_dates.get('compare_date')
        )

        if result is None:
            self.logger.warning(
                "[HOME_FIBER] Result document skipped due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                    "run_id": vtc_entry.get('run_id'),
                },
            )
            return None

        return result

    def _build_error_result(self, vtc_entry: Dict, event: Dict, error_msg: str) -> Dict[str, Any]:
        """Build error result document."""
        # Build attributes using ATAResultSchema
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get('base_total_device_count', 0),
            compare_total_count=vtc_entry.get('compare_total_device_count', 0)
        )

        # Determine xconf_group from base_penetration
        xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

        # Create error result document using ATAResultSchema
        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                'feature': 'home_fiber',
                'metrics_date': event.get('compare_date'),
                'xconf_group': xconf_group,
                'rdk_type': event.get('platform', 'rdkb'),
                'tenant_id': 'default_tenant'
            },
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters={},
            analysis_date=event.get('compare_date')
        )

        if result is None:
            self.logger.error(
                "[HOME_FIBER] Failed to build error result because parameters were empty",
                extra={
                    "vtc_id": str(vtc_entry.get('_id', 'unknown')),
                    "run_id": vtc_entry.get('run_id'),
                    "error": error_msg,
                },
            )
            return None

        # Add error message
        result['error'] = error_msg

        return result