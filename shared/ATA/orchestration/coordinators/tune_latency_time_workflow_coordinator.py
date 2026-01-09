#!/usr/bin/env python3
"""
Tune Latency Time Workflow Coordinator

This module provides dedicated orchestration for the tune_latency_time feature,
following the all_issues_error_compare pattern for clean data separation and maintainability.

Key responsibilities:
- Separate base/compare data fetching to prevent contamination
- Respect time windows from configuration (pre-release: 60 days, post-release: 1 day)
- Add data source identifiers for traceability
- Validate data separation throughout the pipeline
- Ensure ATA schema compliance in output format
"""

from typing import Dict, Any, Optional, List, Union
import pandas as pd
from datetime import datetime, timedelta
import json
import uuid

from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger, log_operation
from shared.ATA.orchestration.penetration_utils import (
    normalize_xconf_value,
    get_component_filter_sequence,
    tag_dataframe_with_version_info,
    is_subtype_strict,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory


class TuneLatencyTimeWorkflowCoordinator:
    """
    Dedicated workflow coordinator for tune_latency_time feature.
    Ensures complete data separation between base and compare versions.
    """

    def __init__(self, connection_manager, service_registry):
        """
        Initialize tune_latency_time workflow coordinator.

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

        # Load tune_latency_time pipeline configuration
        self.pipeline_config = self._load_pipeline_config()

        # Initialize business logic modules
        self._initialize_business_logic()

        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

        self.logger.info("TuneLatencyTimeWorkflowCoordinator initialized with data separation", extra={})

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load tune_latency_time pipeline configuration."""
        # First try the regular config, then fall back to backup
        config_paths = [
            "shared/ATA/configuration/pipelines/tune_latency_time.json",
            "shared/ATA/configuration/pipelines/tune_latency_time.json.backup"
        ]

        for config_path in config_paths:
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
            except FileNotFoundError:
                continue
            except Exception as e:
                self.logger.error(f"Failed to load tune_latency_time pipeline config from {config_path}: {e}", extra={})

        # Return default configuration if loading fails
        self.logger.warning("Using default configuration for tune_latency_time", extra={})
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
            },
            "parameters": {
                "go_threshold": 0.1,
                "investigation_threshold": 0.2,
                "sigma_multiplier": 3,
                "tune_markers": [
                    "QAM LINEAR",
                    "QAM MDVR",
                    "IP LINEAR",
                    "INSTANT VOD",
                    "IP VOD",
                    "IP EAS",
                    "IP CDVR"
                ]
            }
        }

    def _initialize_business_logic(self):
        """Initialize business logic modules for tune_latency_time."""
        try:
            # Import metrics calculator
            from shared.ATA.business_logic.tune_latency_time.metrics_calculator import TuneLatencyTimeMetricsCalculator
            self.metrics_calculator = TuneLatencyTimeMetricsCalculator(
                logger=self.logger,
                data_fetcher=self.data_fetcher
            )

            # Import decision engine
            from shared.ATA.business_logic.tune_latency_time.decision_engine import TuneLatencyTimeDecisionEngine
            self.decision_engine = TuneLatencyTimeDecisionEngine(self.logger)

            self.logger.info("Business logic modules initialized for tune_latency_time", extra={})
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic modules: {e}", extra={})
            raise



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
            bulk_data: Optional bulk daily metrics data for optimization

        Returns:
            Result document or None if no data
        """
        try:
            pipeline_config_input = pipeline_parameters or {}
            if not pipeline_config_input or 'decision_modes' not in pipeline_config_input:
                pipeline_config_input = self.pipeline_config or {}

            config_parameters = pipeline_config_input.get('parameters', {}) or {}
            decision_modes = pipeline_config_input.get('decision_modes', {}) or {}
            decision_mode_field = pipeline_config_input.get('decision_mode_field', 'release_type')

            # Extract key parameters
            feature = event.get('feature', 'tune_latency_time')
            platform = event.get('platform') or vtc_entry.get('platform')
            partner = event.get('partner') or vtc_entry.get('partner')
            compare_date = event.get('compare_date')
            base_version = vtc_entry.get('base_version')
            compare_version = vtc_entry.get('compare_version')

            # Extract raw penetrations for logging/window logic
            base_penetration = vtc_entry.get('base_penetration', '')
            current_penetration = vtc_entry.get('current_penetration', '')

            self.logger.info(f"📊 Processing tune latency time: {base_version} vs {compare_version}", extra={})

            comparison_type = vtc_entry.get('comparison_type', 'Date Wise Comparison')
            release_type = vtc_entry.get('release_type', 'post')
            run_id = vtc_entry.get('run_id', str(vtc_entry.get('_id', 'unknown')))

            strategy = ComparisonStrategyFactory.get_strategy(comparison_type)
            strategy_prepared = strategy.prepare_vtc_entry(vtc_entry)
            strategy_metadata = strategy.get_comparison_metadata(vtc_entry)
            strategy_windows = strategy.get_data_windows(release_type, self.pipeline_config)

            if strategy_prepared:
                self.logger.info(
                    f"[STRATEGY] {comparison_type} override applied for run_id={run_id}"
                , extra={})

            # Resolve version-specific dates (static method)
            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
            base_version_date = resolved_dates.get('base_version_date') or compare_date
            compare_version_date = resolved_dates.get('compare_version_date') or compare_date

            temporal_config = None
            base_date_str = self._to_date_string(base_version_date)
            compare_date_str = self._to_date_string(compare_version_date)
            if base_date_str and compare_date_str:
                temporal_config = strategy.should_use_compare_historical(base_date_str, compare_date_str)
                if temporal_config.get('use_compare_historical'):
                    warning_detail = temporal_config.get('warning', '')
                    self.logger.warning(
                        f"[STRATEGY] Temporal asymmetry detected for run_id={run_id}: {warning_detail}"
                    , extra={})

            time_windows = self._resolve_time_windows(
                release_type,
                vtc_entry,
                strategy_windows,
                pipeline_config_input
            )

            enriched_pipeline_parameters = self._build_pipeline_parameters(
                config_parameters,
                time_windows,
                vtc_entry,
                strategy_metadata,
                temporal_config,
                strategy_windows,
                decision_modes,
                decision_mode_field,
            )

            enriched_pipeline_parameters['resolved_dates'] = resolved_dates
            pipeline_parameters = enriched_pipeline_parameters

            penetration_details = self._resolve_penetration_context(
                vtc_entry,
                strategy_metadata,
            )

            sanitized_filters = penetration_details.get('sanitized', {})
            pipeline_payload = penetration_details.get('pipeline_payload', {})
            raw_penetration_context = penetration_details.get('raw_context', {})

            base_filters = sanitized_filters.get('base_filters', [])
            compare_filters = sanitized_filters.get('compare_filters', [])
            base_component_sequence = sanitized_filters.get('base_component_filters', [])
            compare_component_sequence = sanitized_filters.get('compare_component_filters', [])

            pipeline_parameters['penetration_filters'] = pipeline_payload
            pipeline_parameters['penetration_filters_payload'] = pipeline_payload
            pipeline_parameters['penetration_filters_metadata'] = sanitized_filters
            pipeline_parameters['penetration_filters_context'] = raw_penetration_context
            pipeline_parameters['penetration_metadata'] = sanitized_filters
            pipeline_parameters['penetration_sub_type'] = sanitized_filters.get('sub_type')
            pipeline_parameters['penetration_sub_type_active'] = sanitized_filters.get('sub_type_active')
            pipeline_parameters['penetration_sub_type_token_count'] = sanitized_filters.get('sub_type_token_count')
            pipeline_parameters['penetration_sub_type_tokens'] = sanitized_filters.get('sub_type_tokens')
            pipeline_parameters['penetration_sub_type_tokens_truncated'] = sanitized_filters.get('sub_type_tokens_truncated')

            # Fetch base version data (FILTER FROM BULK DATA if available)
            base_data = self._fetch_base_data(
                base_version,
                resolved_dates,
                feature,
                platform,
                partner,
                pipeline_parameters,
                vtc_entry,
                base_filters,
                base_component_sequence,
                bulk_data
            )

            # Fetch compare version data (FILTER FROM BULK DATA if available)
            compare_data = self._fetch_compare_data(
                compare_version,
                resolved_dates,
                feature,
                platform,
                partner,
                pipeline_parameters,
                vtc_entry,
                compare_filters,
                compare_component_sequence,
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
                platform=platform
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

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters_dict: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Process each VTC entry for tune latency time analysis.

        Args:
            vtc_entries: Collection of VTC entries slated for analysis.
            parameters_dict: Event-scoped parameters (may include bulk data).

        Returns:
            List of ATA result documents generated for the provided VTCs.
        """

        all_results = []

        # Extract bulk data from parameters_dict (matching other coordinators)
        bulk_data = parameters_dict.get('bulk_daily_metrics')

        for vtc_entry in vtc_entries:
            try:
                # Create event from parameters and VTC entry
                event = {
                    'feature': parameters_dict.get('feature', 'tune_latency_time'),
                    'platform': parameters_dict.get('platform') or vtc_entry.get('platform'),
                    'partner': parameters_dict.get('partner') or vtc_entry.get('partner'),
                    'compare_date': parameters_dict.get('compare_date') or vtc_entry.get('compare_date')
                }

                # Execute workflow for this VTC
                result = self.execute_workflow(event, vtc_entry, self.pipeline_config, bulk_data)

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

    def _resolve_penetration_context(
        self,
        vtc_entry: Dict[str, Any],
        strategy_metadata: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        pen_context = self.penetration_orchestrator.prepare_penetration_context(
            vtc_entry,
            strategy_metadata=strategy_metadata,
        )

        raw_context = dict(pen_context.raw_context or {})

        base_sequence = get_component_filter_sequence(
            raw_context,
            "base_component_filters",
            fallback_penetration=pen_context.base_penetration,
        )
        compare_sequence = get_component_filter_sequence(
            raw_context,
            "compare_component_filters",
            fallback_penetration=pen_context.compare_penetration,
        )

        sanitized_filters = {
            "base_filters": list(pen_context.base_filters),
            "compare_filters": list(pen_context.compare_filters),
            "effective_base": raw_context.get("effective_base_penetration"),
            "effective_compare": raw_context.get("effective_compare_penetration"),
            "sub_type": pen_context.sub_type_name,
            "sub_type_active": raw_context.get(
                "sub_type_active", bool(pen_context.sub_type_name)
            ),
            "sub_type_token_count": raw_context.get("sub_type_token_count", 0),
            "sub_type_tokens": raw_context.get("sub_type_tokens", []),
            "sub_type_tokens_truncated": raw_context.get(
                "sub_type_tokens_truncated", False
            ),
            "base_component_filters": base_sequence,
            "compare_component_filters": compare_sequence,
            "is_base_combined": pen_context.is_base_combined,
            "is_compare_combined": pen_context.is_compare_combined,
            "base_penetration": pen_context.base_penetration,
            "compare_penetration": pen_context.compare_penetration,
        }

        vtc_entry.setdefault("_penetration_context", {}).update(sanitized_filters)

        try:
            log_operation(
                "penetration_context_resolved",
                details={
                    "feature": "tune_latency_time",
                    "run_id": vtc_entry.get("run_id"),
                    "base_filters": sanitized_filters["base_filters"],
                    "compare_filters": sanitized_filters["compare_filters"],
                    "effective_base": sanitized_filters["effective_base"],
                    "effective_compare": sanitized_filters["effective_compare"],
                    "sub_type": sanitized_filters["sub_type"],
                    "sub_type_active": sanitized_filters["sub_type_active"],
                    "subtype_strict_mode": is_subtype_strict(),
                    "is_base_combined": sanitized_filters["is_base_combined"],
                    "is_compare_combined": sanitized_filters["is_compare_combined"],
                },
                status="info",
            )
        except Exception as exc:
            self.logger.debug(
                f"[tune_latency_time.penetration_context_resolved] logging failed: {exc}"
            , extra={})

        try:
            log_operation(
                "penetration_filters_built",
                details={
                    "feature": "tune_latency_time",
                    "run_id": vtc_entry.get("run_id"),
                    "sub_type": sanitized_filters["sub_type"],
                    "sub_type_active": sanitized_filters["sub_type_active"],
                    "sub_type_token_count": sanitized_filters["sub_type_token_count"],
                    "sub_type_tokens_truncated": sanitized_filters[
                        "sub_type_tokens_truncated"
                    ],
                    "sub_type_tokens": sanitized_filters["sub_type_tokens"],
                    "base_filters": sanitized_filters["base_filters"],
                    "compare_filters": sanitized_filters["compare_filters"],
                    "base_component_filters": base_sequence,
                    "compare_component_filters": compare_sequence,
                },
                status="info",
            )
        except Exception as exc:
            self.logger.debug(
                f"[tune_latency_time.penetration_filters_built] logging failed: {exc}"
            , extra={})

        return {
            "sanitized": sanitized_filters,
            "pipeline_payload": pen_context.pipeline_parameters,
            "raw_context": raw_context,
        }

    def _fetch_base_data(self,
                       base_version: str,
                       resolved_dates: Dict[str, Any],
                       feature: str,
                       platform: str,
                       partner: str,
                       pipeline_parameters: Dict[str, Any],
                       vtc_entry: Dict[str, Any],
                       penetration_filters: Optional[List[str]] = None,
                       component_sequence: Optional[List[Dict[str, Any]]] = None,
                       bulk_data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]] = None) -> pd.DataFrame:
        base_date = resolved_dates.get('base_version_date') or resolved_dates.get('compare_date')
        if not base_date:
            self.logger.warning("No base date available", extra={})
            return pd.DataFrame()

        if isinstance(base_date, str):
            if not base_date:
                self.logger.warning("Empty base_date string", extra={})
                return pd.DataFrame()
            base_date = datetime.strptime(base_date, '%Y-%m-%d')

        statistical_window = self._get_statistical_window(pipeline_parameters, vtc_entry)
        release_type = vtc_entry.get('release_type', 'post')
        is_combined = bool(component_sequence and len(component_sequence) > 1)
        if not is_combined and isinstance(vtc_entry, dict):
            ctx = vtc_entry.get('_penetration_context') or {}
            is_combined = bool(ctx.get('is_base_combined'))

        if release_type == 'post' and is_combined:
            actual_window = 1
            self.logger.info("📊 Using 1-day window for post-release combined penetration (base)", extra={})
        else:
            actual_window = statistical_window

        return self._fetch_version_dataset(
            version=base_version,
            version_date=base_date,
            window_days=actual_window,
            partner=partner,
            platform=platform,
            feature=feature,
            penetration_filters=penetration_filters,
            component_sequence=component_sequence,
            vtc_entry=vtc_entry,
            vtc_total_devices=vtc_entry.get('base_total_device_count', 0),
            role_label='base',
        )

    def _fetch_compare_data(self,
                          compare_version: str,
                          resolved_dates: Dict[str, Any],
                          feature: str,
                          platform: str,
                          partner: str,
                          pipeline_parameters: Dict[str, Any],
                          vtc_entry: Dict[str, Any],
                          penetration_filters: Optional[List[str]] = None,
                          component_sequence: Optional[List[Dict[str, Any]]] = None,
                          bulk_data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]] = None) -> pd.DataFrame:
        compare_date = resolved_dates.get('compare_version_date') or resolved_dates.get('compare_date')
        if not compare_date:
            self.logger.warning("No compare date available", extra={})
            return pd.DataFrame()

        if isinstance(compare_date, str):
            if not compare_date:
                self.logger.warning("Empty compare_date string", extra={})
                return pd.DataFrame()
            compare_date = datetime.strptime(compare_date, '%Y-%m-%d')

        affected_window = self._get_affected_window(pipeline_parameters, vtc_entry)
        release_type = vtc_entry.get('release_type', 'post')
        is_combined = bool(component_sequence and len(component_sequence) > 1)
        if not is_combined and isinstance(vtc_entry, dict):
            ctx = vtc_entry.get('_penetration_context') or {}
            is_combined = bool(ctx.get('is_compare_combined'))

        if release_type == 'pre':
            actual_window = 1
            self.logger.info("PRE-release: Using SINGLE DAY for compare version", extra={})
        elif release_type == 'post' and is_combined:
            actual_window = 1
            self.logger.info("📊 Using 1-day window for post-release combined penetration (compare)", extra={})
        else:
            actual_window = affected_window

        return self._fetch_version_dataset(
            version=compare_version,
            version_date=compare_date,
            window_days=actual_window,
            partner=partner,
            platform=platform,
            feature=feature,
            penetration_filters=penetration_filters,
            component_sequence=component_sequence,
            vtc_entry=vtc_entry,
            vtc_total_devices=vtc_entry.get('compare_total_device_count', 0),
            role_label='compare',
        )

    def _fetch_version_dataset(
        self,
        version: str,
        version_date: Union[str, datetime],
        window_days: int,
        partner: Optional[str],
        platform: Optional[str],
        feature: str,
        penetration_filters: Optional[List[str]] = None,
        component_sequence: Optional[List[Dict[str, Any]]] = None,
        vtc_entry: Optional[Dict[str, Any]] = None,
        vtc_total_devices: Optional[int] = None,
        role_label: str = 'base',
    ) -> pd.DataFrame:
        if not version:
            return pd.DataFrame()

        resolved_date: Optional[datetime]
        if isinstance(version_date, datetime):
            resolved_date = version_date
        elif isinstance(version_date, str) and version_date:
            resolved_date = datetime.strptime(version_date, '%Y-%m-%d')
        else:
            resolved_date = None

        if not resolved_date:
            self.logger.warning(
                f"Invalid version_date provided for {role_label}",
                extra={'version': version}
            )
            return pd.DataFrame()

        window_value = max(int(window_days or 1), 1)
        end_date = resolved_date
        start_date = end_date - timedelta(days=window_value - 1)

        self.logger.info(
            f"Fetching {role_label.upper()} data",
            extra={
                'feature': feature,
                'version': version,
                'start_date': start_date.strftime('%Y-%m-%d'),
                'end_date': end_date.strftime('%Y-%m-%d'),
                'window_days': window_value,
                'filters': penetration_filters,
            }
        )

        component_sequence = component_sequence or []
        penetration_filters = penetration_filters or []

        def _fetch_component(filters: List[str]) -> pd.DataFrame:
            raw = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],
                start_date=start_date,
                end_date=end_date,
                feature=feature,
                partner=partner,
                platform=platform,
                penetration=filters or None,
            )
            frame = self._coerce_to_dataframe(raw)
            if frame.empty:
                return frame

            decorated = self._decorate_version_dataframe(frame, vtc_entry, role_label)
            decorated.loc[:, '_penetration_filters'] = [filters] * len(decorated)
            return decorated

        if component_sequence:
            component_frames: List[pd.DataFrame] = []
            for index, component in enumerate(component_sequence):
                filters = list(component.get('filters') or [])
                if not filters:
                    continue

                component_label = (
                    component.get('label')
                    or component.get('normalized')
                    or component.get('raw')
                    or f'component_{index}'
                )

                frame = _fetch_component(filters)
                if frame.empty:
                    continue

                frame.loc[:, '_penetration_token'] = component_label
                component_frames.append(frame)

            if not component_frames:
                return pd.DataFrame()

            total_devices = int(vtc_total_devices or 0)
            if len(component_frames) > 1 and total_devices > 0:
                aggregated = aggregate_penetration_metrics(
                    component_dataframes=component_frames,
                    vtc_total_devices=total_devices,
                    feature_name=feature,
                )

                if aggregated is not None and not aggregated.empty:
                    aggregated = self._decorate_version_dataframe(aggregated, vtc_entry, role_label)
                    if isinstance(penetration_filters, (set, tuple)):
                        filters_value = list(penetration_filters)
                    elif isinstance(penetration_filters, list):
                        filters_value = penetration_filters
                    elif penetration_filters:
                        filters_value = [penetration_filters]
                    else:
                        filters_value = []

                    aggregated.loc[:, '_penetration_filters'] = pd.Series(
                        (list(filters_value) for _ in range(len(aggregated))),
                        index=aggregated.index,
                        dtype=object,
                    )
                    penetration_token = None
                    if isinstance(vtc_entry, dict):
                        penetration_token = (
                            vtc_entry.get('base_penetration')
                            if role_label == 'base'
                            else vtc_entry.get('current_penetration')
                        )
                    aggregated.loc[:, '_penetration_token'] = penetration_token
                    return aggregated

            combined = pd.concat(component_frames, ignore_index=True)
            return self._decorate_version_dataframe(combined, vtc_entry, role_label)

        filters_to_use = penetration_filters if penetration_filters else None
        single_frame = _fetch_component(filters_to_use or [])
        if single_frame.empty and filters_to_use:
            single_frame = _fetch_component([])

        if not single_frame.empty:
            penetration_token = None
            if isinstance(vtc_entry, dict):
                penetration_token = (
                    vtc_entry.get('base_penetration')
                    if role_label == 'base'
                    else vtc_entry.get('current_penetration')
                )
            single_frame.loc[:, '_penetration_token'] = penetration_token

        return single_frame

    @staticmethod
    def _coerce_to_dataframe(
        raw: Optional[Union[pd.DataFrame, List[Dict[str, Any]], Dict[str, Any]]]
    ) -> pd.DataFrame:
        if raw is None:
            return pd.DataFrame()
        if isinstance(raw, pd.DataFrame):
            return raw.copy()
        if isinstance(raw, list):
            return pd.DataFrame(raw) if raw else pd.DataFrame()
        if isinstance(raw, dict):
            return pd.DataFrame([raw])
        return pd.DataFrame(raw)

    def _decorate_version_dataframe(
        self,
        dataframe: pd.DataFrame,
        vtc_entry: Optional[Dict[str, Any]],
        role_label: str,
    ) -> pd.DataFrame:
        if dataframe is None or dataframe.empty:
            return pd.DataFrame() if dataframe is None else dataframe.copy()

        tagged = tag_dataframe_with_version_info(
            dataframe,
            vtc_entry,
            data_source=role_label,
            version_hint=role_label,
            run_id=vtc_entry.get('run_id') if isinstance(vtc_entry, dict) else None,
        )

        tagged = tagged.copy()

        if 'xconf_group' in tagged.columns:
            tagged.loc[:, 'xconf_group_normalized'] = tagged['xconf_group'].apply(normalize_xconf_value)
        elif 'xconf_group_normalized' not in tagged.columns:
            tagged.loc[:, 'xconf_group_normalized'] = None

        if '_doc_id' not in tagged.columns:
            tagged.loc[:, '_doc_id'] = [str(uuid.uuid4()) for _ in range(len(tagged))]
        else:
            missing_mask = tagged['_doc_id'].isna() | (tagged['_doc_id'].astype(str) == '')
            if missing_mask.any():
                replacements = [str(uuid.uuid4()) for _ in range(int(missing_mask.sum()))]
                tagged.loc[missing_mask, '_doc_id'] = replacements

        return tagged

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

    def _resolve_time_windows(self,
                              release_type: str,
                              vtc_entry: Dict[str, Any],
                              strategy_windows: Optional[Dict[str, int]],
                              pipeline_config: Dict[str, Any]) -> Dict[str, int]:
        """Resolve time windows with strategy override support."""
        affected = (strategy_windows or {}).get('affected') if strategy_windows else None
        statistical = (strategy_windows or {}).get('statistical') if strategy_windows else None

        if affected is None:
            affected = self._get_affected_window(pipeline_config, vtc_entry)
        if statistical is None:
            statistical = self._get_statistical_window(pipeline_config, vtc_entry)

        return {
            'affected': affected,
            'statistical': statistical
        }

    def _build_pipeline_parameters(self,
                                   config_parameters: Dict[str, Any],
                                   time_windows: Dict[str, int],
                                   vtc_entry: Dict[str, Any],
                                   strategy_metadata: Dict[str, Any],
                                   temporal_config: Optional[Dict[str, Any]],
                                   strategy_windows: Optional[Dict[str, int]],
                                   decision_modes: Dict[str, Any],
                                   decision_mode_field: str) -> Dict[str, Any]:
        """Assemble pipeline parameters with strategy metadata."""
        pipeline_parameters = {
            'parameters': config_parameters,
            'decision_modes': decision_modes,
            'decision_mode_field': decision_mode_field,
            'affected_device_count_window': time_windows.get('affected'),
            'statistical_analysis_window': time_windows.get('statistical'),
            'comparison_strategy_metadata': strategy_metadata,
            'comparison_temporal_config': temporal_config,
            'comparison_windows': strategy_windows,
            'comparison_type': vtc_entry.get('comparison_type', 'Date Wise Comparison'),
            'release_type': vtc_entry.get('release_type', 'post'),
            'vtc_entry': vtc_entry
        }

        if time_windows.get('affected') is not None:
            pipeline_parameters['time_window'] = time_windows['affected']

        return pipeline_parameters

    @staticmethod
    def _to_date_string(value: Optional[Union[str, datetime]]) -> Optional[str]:
        """Normalize date inputs to YYYY-MM-DD string."""
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.strftime('%Y-%m-%d')
        if isinstance(value, str):
            return value.split('T')[0] if value else None
        return None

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
        xconf_group = normalize_xconf_value(vtc_entry.get('base_penetration', ''))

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
                'impact_score': 0.0  # Tune latency doesn't use impact scores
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
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get('base_total_device_count', 0),
            compare_total_count=vtc_entry.get('compare_total_device_count', 0)
        )

        # Create the full ATA result document with proper datetime and timestamp
        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                'feature': 'tune_latency_time',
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
                "[TUNE_LATENCY_TIME] Skipping result due to empty parameters",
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
                'feature': 'tune_latency_time'
            },
            'parameters': {},
            'error': error_msg
        }