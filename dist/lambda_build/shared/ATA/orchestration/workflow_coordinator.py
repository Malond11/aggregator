"""
Central orchestration for ATA analysis workflow
Manages the entire analysis pipeline from start to finish

Key responsibilities:
- Coordinate data fetching, processing, and analysis
- Handle VTC entry processing loop
- Manage error handling and partial failures
- Provide progress tracking and status updates
"""

import asyncio
import json
import logging
import os
import pandas as pd
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Any, Optional, Tuple
import uuid

from .parameter_processor import ParameterProcessor
from .pipeline_engine import PipelineEngine
from .comparison_strategies import ComparisonStrategyFactory
from .service_registry import ServiceRegistry
from .storage_manager import StorageManager
from .penetration_utils import (
    normalize_penetration,
    is_combined_penetration,
    split_penetration,
    normalize_penetration_components,
    normalize_base_penetration_components,
    normalize_penetration_values,
    normalize_with_sub_type,
    get_component_filter_sequence,
    get_penetration_match_values,
    is_subtype_strict,
    normalize_xconf_value,
)
from .penetration_aggregator import aggregate_penetration_results, aggregate_penetration_metrics
from .vtc_processor import VTCProcessor
from .version_date_resolver import VersionDateResolver
from ..business_logic.legacy import DataProcessor, MetricsCalculator, DecisionEngine
from ..data_layer import ConnectionManager, DataFetcher, DataValidator
from .penetration_orchestrator import PenetrationOrchestrator, PenetrationContext
from src.utils.logger import log_operation, set_vtc_context, clear_vtc_context

@dataclass
class ProcessingSummary:
    """Aggregates statistics during workflow execution for consolidated logging."""
    
    # Configuration statistics
    successful_config_loads: int = 0
    fallback_config_loads: int = 0
    
    # Processing statistics
    total_vtc_entries: int = 0
    successful_vtc_entries: int = 0
    failed_vtc_entries: int = 0
    no_data_vtc_entries: int = 0
    
    # Optimization mode tracking
    single_day_optimizations: int = 0
    multi_day_analyses: int = 0
    
    # Data fetch aggregation
    total_queries: int = 0
    total_documents: int = 0
    total_duration_ms: float = 0.0
    
    # Data availability
    full_data_days: int = 0
    partial_data_days: int = 0
    no_data_days: int = 0
    
    # Error tracking
    vtc_errors: List[Dict[str, Any]] = field(default_factory=list)
    config_errors: List[str] = field(default_factory=list)

    # Penetration override tracking
    gate_wise_overrides: int = 0
    gate_wise_comparison_vtcs: int = 0
    
    def add_config_load(self, feature: str, success: bool, fallback: bool = False):
        """Track configuration loading results."""
        if success:
            if fallback:
                self.fallback_config_loads += 1
            else:
                self.successful_config_loads += 1
        else:
            self.config_errors.append(f"Failed to load config for feature: {feature}")
    
    def add_vtc_processing(self, vtc_id: str, success: bool, has_data: bool, error: str = None):
        """Track VTC entry processing results."""
        self.total_vtc_entries += 1
        if success:
            if has_data:
                self.successful_vtc_entries += 1
            else:
                self.no_data_vtc_entries += 1
        else:
            self.failed_vtc_entries += 1
            if error:
                self.vtc_errors.append({"vtc_id": vtc_id, "error": error})
    
    def add_optimization_mode(self, is_single_day: bool):
        """Track optimization mode usage."""
        if is_single_day:
            self.single_day_optimizations += 1
        else:
            self.multi_day_analyses += 1
    
    def add_data_fetch_stats(self, queries: int, documents: int, duration_ms: float,
                           full_days: int, partial_days: int, no_days: int):
        """Aggregate data fetch statistics."""
        self.total_queries += queries
        self.total_documents += documents
        self.total_duration_ms += duration_ms
        self.full_data_days += full_days
        self.partial_data_days += partial_days
        self.no_data_days += no_days

    def add_gate_wise_override(self):
        """Track Gate Wise penetration overrides applied during processing."""
        self.gate_wise_overrides += 1

    def add_gate_wise_comparison_vtc(self):
        """Track VTC entries with comparison_type 'Gate Wise Comparison'."""
        self.gate_wise_comparison_vtcs += 1
    
    def get_summary_dict(self) -> Dict[str, Any]:
        """Generate comprehensive summary for logging."""
        return {
            "workflow_statistics": {
                "total_vtc_entries": self.total_vtc_entries,
                "successful_entries": self.successful_vtc_entries,
                "no_data_entries": self.no_data_vtc_entries,
                "failed_entries": self.failed_vtc_entries
            },
            "configuration_loading": {
                "successful_loads": self.successful_config_loads,
                "fallback_loads": self.fallback_config_loads,
                "config_errors": len(self.config_errors)
            },
            "optimization_modes": {
                "single_day_optimizations": self.single_day_optimizations,
                "multi_day_analyses": self.multi_day_analyses
            },
            "data_fetch_performance": {
                "total_queries": self.total_queries,
                "total_documents": self.total_documents,
                "total_duration_seconds": round(self.total_duration_ms / 1000, 3),
                "avg_duration_per_query_ms": round(self.total_duration_ms / max(self.total_queries, 1), 1)
            },
            "data_availability": {
                "full_data_days": self.full_data_days,
                "partial_data_days": self.partial_data_days,
                "no_data_days": self.no_data_days,
                "total_days_queried": self.full_data_days + self.partial_data_days + self.no_data_days
            },
            "errors": {
                "vtc_processing_errors": len(self.vtc_errors),
                "configuration_errors": len(self.config_errors),
                "error_details": self.vtc_errors[:5] if self.vtc_errors else []  # First 5 errors for context
            },
            "penetration_overrides": {
                "gate_wise_overrides": self.gate_wise_overrides,
                "gate_wise_comparison_vtcs": self.gate_wise_comparison_vtcs
            }
        }

@dataclass
class AnalysisContext:
    """Context object to pass through the analysis pipeline"""
    parameters: Dict[str, Any]
    vtc_entries: List[Dict[str, Any]]
    results: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[Dict[str, Any]] = field(default_factory=list)
    state: Dict[str, Any] = field(default_factory=dict)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None

class WorkflowCoordinator:
    """Coordinates the ATA analysis workflow"""
    def __init__(self, connection_manager: Any, service_registry: Optional[ServiceRegistry] = None) -> None:
        self.connection_manager = connection_manager
        self.storage_manager = StorageManager(connection_manager)
        self.parameter_processor = ParameterProcessor()

        # Initialize service registry
        self.service_registry = service_registry or ServiceRegistry()

        # Register core services if not already registered
        if not self.service_registry.has_service("connection_manager"):
            self.service_registry.register_service("connection_manager", connection_manager)
        if not self.service_registry.has_service("data_fetcher"):
            self.service_registry.register_service("data_fetcher", DataFetcher(connection_manager))
        if not self.service_registry.has_service("data_validator"):
            self.service_registry.register_service("data_validator", DataValidator(connection_manager))

        # Get services from registry
        self.data_fetcher = self.service_registry.get_service("data_fetcher")
        self.data_validator = self.service_registry.get_service("data_validator")

        # Legacy components (for backward compatibility)
        self.data_processor = DataProcessor()
        self.metrics_calculator = None  # Will be created with proper time_window when needed
        self.decision_engine = DecisionEngine()
        # Removed hardcoded window_days - now fully configurable via JSON

        # Configure logger for AWS Lambda CloudWatch
        self.logger = logging.getLogger(__name__)
        self.logger.setLevel(logging.INFO)
        
        # Initialize processing summary for consolidated logging
        self.summary = ProcessingSummary()
        
        # Initialize thread pool executor for parallel processing
        self.executor = ThreadPoolExecutor(max_workers=8)
        
        # Initialize VTC processor
        self.vtc_processor = VTCProcessor(logger=self.logger)

        # Penetration orchestrator enables subtype-aware handling across features
        self.penetration_orchestrator: PenetrationOrchestrator = PenetrationOrchestrator(self.logger)
    
    def _get_metrics_calculator(self, time_window: int = 15):
        """
        Get or create MetricsCalculator with specified time window.
        
        Args:
            time_window: Analysis window size in days
            
        Returns:
            MetricsCalculator instance with proper time window
        """
        if self.metrics_calculator is None or self.metrics_calculator.window_days != time_window:
            self.metrics_calculator = MetricsCalculator(logger=self.logger, time_window=time_window)
            self.logger.info(f"Created MetricsCalculator with time_window: {time_window} days")
        return self.metrics_calculator


    def store_results(self, results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Store results in DocumentDB using StorageManager and return storage statistics."""
        return self.storage_manager.store_ata_results(results)

    def export_results_to_s3(self, results: List[Dict[str, Any]], parameters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Export results to S3 using StorageManager."""
        return self.storage_manager.export_to_s3(results, parameters)

    def extract_and_validate_parameters(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Extract and validate parameters from the event using ParameterProcessor."""
        params = self.parameter_processor.extract_parameters(event)
        self.parameter_processor.validate_parameters(params)
        return params

    async def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters: Dict[str, Any],
        context: Optional[AnalysisContext] = None
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Process VTC entries in parallel, applying data fetching, processing, metrics, and decision logic.
        Returns (results, errors).
        """
        loop = asyncio.get_event_loop()
        results = []
        errors = []
        tasks = []
        for vtc in vtc_entries:
            tasks.append(loop.run_in_executor(
                self.executor,
                self._process_single_vtc_entry,
                vtc,
                parameters
            ))
        completed, _ = await asyncio.wait(tasks)
        for fut in completed:
            try:
                res = fut.result()
                if res is None:
                    continue
                if isinstance(res, dict) and res.get('error'):
                    errors.append(res)
                else:
                    results.append(res)
            except Exception as e:
                errors.append({'error': str(e)})
        if context is not None:
            context.results.extend(results)
            context.errors.extend(errors)
        return results, errors

    def get_hierarchical_settings_for_feature(self, feature: str) -> Optional[Dict[str, Any]]:
        """Get hierarchical settings from feature configuration."""
        try:
            config = self._load_pipeline_configuration(feature)
            return config.get('hierarchical_settings')
        except Exception:
            return None
    
    def _load_pipeline_configuration(self, feature: str) -> Dict[str, Any]:
        """
        Load pipeline configuration for the given feature with fallback to legacy.

        Args:
            feature: The feature name to load configuration for

        Returns:
            Pipeline configuration dictionary

        Raises:
            ValueError: If no configuration can be loaded
        """
        config_filename = f"{feature}.json"
        # Get absolute path to feature configs directory
        current_dir = os.path.dirname(os.path.abspath(__file__))
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(current_dir)))
        config_path = os.path.join(project_root, "shared", "ATA", "configuration", "pipelines", config_filename)

        pipeline_config = None
        try:
            with open(config_path, 'r') as f:
                pipeline_config = json.load(f)
            self.summary.add_config_load(feature, success=True, fallback=False)
            return pipeline_config
        except FileNotFoundError:
            self.logger.warning(f"Config not found for feature '{feature}'. Falling back to legacy pipeline.")
        except json.JSONDecodeError as e:
            self.logger.error(f"Error parsing config for feature '{feature}': {e}. Falling back to legacy pipeline.")

        # Fallback to legacy configuration
        try:
            legacy_config_path = os.path.join(project_root, "shared", "ATA", "configuration", "pipelines", "legacy.json")
            with open(legacy_config_path, 'r') as f:
                pipeline_config = json.load(f)
            self.summary.add_config_load(feature, success=True, fallback=True)
            return pipeline_config
        except (FileNotFoundError, json.JSONDecodeError) as e:
            self.summary.add_config_load(feature, success=False, fallback=False)
            raise ValueError(f"Failed to load any pipeline configuration for feature: {feature}. Error: {e}")

    def _calculate_data_days(self, raw_data) -> int:
        """
        Calculate the number of unique data days from either DataFrame or list format.
        Ensures accurate data availability reporting for both flat and hierarchical schemas.
        
        Args:
            raw_data: Either a pandas DataFrame or list of documents
            
        Returns:
            Number of unique data days
        """
        if isinstance(raw_data, pd.DataFrame) and not raw_data.empty:
            # DataFrame format - handle both 'metrics_date' and 'insert_day' columns (metrics_date is standard)
            date_column = 'metrics_date' if 'metrics_date' in raw_data.columns else 'insert_day'
            return raw_data[date_column].dt.date.nunique()
        elif isinstance(raw_data, list) and len(raw_data) > 0:
            # List format (hierarchical documents) - extract unique dates
            dates = set()
            for doc in raw_data:
                if 'metrics_date' in doc:
                    # Extract date part from metrics_date (handle both datetime and string formats)
                    metrics_date = doc['metrics_date']
                    if isinstance(metrics_date, str):
                        # Handle "2025-07-16T00:00:00" format
                        date_part = metrics_date.split('T')[0]
                    else:
                        # Handle datetime objects
                        date_part = metrics_date.strftime('%Y-%m-%d') if hasattr(metrics_date, 'strftime') else str(metrics_date)
                    dates.add(date_part)
            return len(dates)
        else:
            # No data available
            return 0

    def _prepare_initial_context(self, vtc: Dict[str, Any], parameters: Dict[str, Any], pipeline_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Prepare the initial context for pipeline execution.

        Args:
            vtc: VTC entry data
            parameters: Analysis parameters
            pipeline_config: Pre-loaded pipeline configuration

        Returns:
            Initial context dictionary with all required data
        """
        # Debug logging at entry
        self.logger.debug(
            f"[SUBPROCESS DEBUG] Entering _prepare_initial_context - "
            f"Parameters type: {type(parameters)}, "
            f"Has 'feature' key: {'feature' in parameters if isinstance(parameters, dict) else 'N/A'}"
        )
        
        # Extract basic parameters
        try:
            feature = parameters.get('feature')
            self.logger.debug(f"[SUBPROCESS DEBUG] Successfully extracted feature: {feature}")
        except Exception as e:
            self.logger.error(
                f"[SUBPROCESS DEBUG] Error extracting feature from parameters: {e}, "
                f"Parameters type: {type(parameters)}, "
                f"Parameters value: {parameters}"
            )
            raise
        # Prioritize VTC platform over parameters, keep as-is to match database values
        platform = vtc.get('platform') or parameters.get('platform')
        partner = vtc.get('partner') or parameters.get('partner')
        
        # Extract penetration fields with fallback to group_name for backward compatibility
        base_penetration = vtc.get('base_penetration')
        current_penetration = vtc.get('current_penetration')
        comparison_type = vtc.get('comparison_type')

        if base_penetration is None or current_penetration is None:
            self.logger.warning("VTC entry missing penetration fields. Using group_name as fallback.")
            fallback_group = vtc.get('group_name', parameters.get('group')) or 'general_population'
            base_penetration = base_penetration or fallback_group
            current_penetration = current_penetration or fallback_group

        # Persist fallbacks on the VTC entry so downstream utilities see consistent values
        vtc['base_penetration'] = base_penetration
        vtc['current_penetration'] = current_penetration

        # Initialize comparison strategy (handles Gate Wise overrides and metadata)
        strategy = ComparisonStrategyFactory.get_strategy(comparison_type)
        strategy_metadata = strategy.get_comparison_metadata(vtc)
        strategy_prepared = False

        if strategy.prepare_vtc_entry(vtc):
            strategy_prepared = True
            self.summary.add_gate_wise_override()

        pen_context: PenetrationContext = self.penetration_orchestrator.prepare_penetration_context(
            vtc_entry=vtc,
            strategy_metadata=strategy_metadata,
        )

        base_filters = list(pen_context.base_filters or [])
        compare_filters = list(pen_context.compare_filters or [])
        sub_type_name = pen_context.sub_type_name

        if pen_context.base_penetration:
            base_penetration = pen_context.base_penetration
        if pen_context.compare_penetration:
            current_penetration = pen_context.compare_penetration

        # Legacy compatibility: store resolved filters on the VTC entry
        vtc['_resolved_base_penetrations'] = list(base_filters)
        vtc['_resolved_compare_penetrations'] = list(compare_filters)

        log_operation(
            "penetration_context_resolved",
            details={
                "feature": feature,
                "vtc_id": vtc.get('_id'),
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "sub_type": sub_type_name,
                "tag_name": pen_context.tag_name,
                "tag_active": pen_context.tag_active,
                "is_base_combined": pen_context.is_base_combined,
                "is_compare_combined": pen_context.is_compare_combined,
                "subtype_strict_mode": is_subtype_strict(),
            },
        )

        group = None
        if base_filters:
            group = base_filters[0]
        elif base_penetration:
            group = normalize_penetration(base_penetration)
            self.logger.debug(f"[XCONF_GROUP_FIX] Using base_penetration: {base_penetration} → {group}")
        else:
            group = vtc.get('group_name') or parameters.get('group')
        
        base_version = vtc.get('base_version')
        compare_version = vtc.get('compare_version')
        compare_date = vtc.get('compare_date')

        # Resolve version-specific dates
        resolved_dates = VersionDateResolver.resolve_dates(vtc)
        vtc_id = str(vtc.get('_id', 'unknown'))

        # Parse the target date and create analysis window
        # Handle both string and datetime objects from VTC entries
        if compare_date is None:
            # Use the compare_date from parameters if VTC doesn't have it
            param_compare_date = parameters.get('compare_date')
            if param_compare_date is None:
                raise ValueError(f"No compare_date found in VTC or parameters for VTC ID: {vtc.get('_id', 'unknown')}")
            compare_date = param_compare_date

        if isinstance(compare_date, str):
            target_date = datetime.strptime(compare_date, '%Y-%m-%d')
        else:
            # Already a datetime object (from DataFetcher date conversion fix)
            target_date = compare_date

        def _ensure_datetime(value, fallback):
            if value is None:
                return fallback
            if isinstance(value, datetime):
                return value
            if isinstance(value, str):
                return datetime.strptime(value.split('T')[0], '%Y-%m-%d')
            return fallback

        base_version_date_raw = resolved_dates.get('base_version_date')
        compare_version_date_raw = resolved_dates.get('compare_version_date')

        base_version_dt = _ensure_datetime(base_version_date_raw, target_date)
        compare_version_dt = _ensure_datetime(compare_version_date_raw, target_date)

        # Derive comparison windows from strategy and configuration
        release_type = vtc.get('release_type', parameters.get('release_type', 'post'))
        strategy_windows = strategy.get_data_windows(release_type, pipeline_config)
        affected_window = strategy_windows.get('affected', pipeline_config.get('time_window', 15))
        statistical_window = strategy_windows.get('statistical', pipeline_config.get('time_window', 15))
        time_window = max(pipeline_config.get('time_window', 15), affected_window, statistical_window)
        self.logger.debug(
            "Using strategy windows: affected=%s, statistical=%s (time_window=%s)",
            affected_window,
            statistical_window,
            time_window,
        )
        
        # Priority: Feature time_window overrides VTC dates for optimization
        # Get VTC's start_date and end_date for fallback
        vtc_start_date = vtc.get('start_date')
        vtc_end_date = vtc.get('end_date')
        
        if time_window == 0:
            # Single day analysis (e.g., CIR) - ALWAYS use single day, ignore VTC dates
            start_date = target_date
            end_date = target_date
            self.summary.add_optimization_mode(is_single_day=True)
        elif vtc_start_date is None or vtc_end_date is None:
            # Use feature-specific time window for multi-day features when VTC dates unavailable
            start_date = target_date - timedelta(days=time_window)
            end_date = target_date
            self.summary.add_optimization_mode(is_single_day=False)
            self.logger.info(f"Feature '{feature}' using {time_window}-day window: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}")
        else:
            # Use VTC's specified date range only if feature doesn't specify time_window
            start_date = vtc_start_date
            end_date = vtc_end_date
            if isinstance(start_date, str):
                # Convert string dates to datetime objects
                start_date = datetime.strptime(start_date, '%Y-%m-%d') if 'T' not in start_date else datetime.fromisoformat(start_date.replace('Z', '+00:00'))
                end_date = datetime.strptime(end_date, '%Y-%m-%d') if 'T' not in end_date else datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            self.summary.add_optimization_mode(is_single_day=False)
            self.logger.debug(f"Feature '{feature}' using VTC-specified date range: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}")

        # Ensure window covers base historical data
        if base_version_dt:
            historical_start = base_version_dt - timedelta(days=statistical_window)
            if historical_start < start_date:
                self.logger.debug(
                    "Extending start_date to cover base historical window: %s",
                    historical_start.strftime('%Y-%m-%d'),
                )
                start_date = historical_start

        # Ensure compare date is within window
        if compare_version_dt and compare_version_dt > end_date:
            end_date = compare_version_dt

        temporal_config = None
        if base_version_date_raw and compare_version_date_raw:
            base_date_str = base_version_date_raw if isinstance(base_version_date_raw, str) else base_version_dt.strftime('%Y-%m-%d')
            compare_date_str = compare_version_date_raw if isinstance(compare_version_date_raw, str) else compare_version_dt.strftime('%Y-%m-%d')
            temporal_config = strategy.should_use_compare_historical(base_date_str, compare_date_str)

            if temporal_config.get('use_compare_historical') and compare_version_dt:
                compare_hist_start = compare_version_dt - timedelta(days=statistical_window)
                if compare_hist_start < start_date:
                    self.logger.debug(
                        "Extending start_date for compare historical window: %s",
                        compare_hist_start.strftime('%Y-%m-%d'),
                    )
                    start_date = compare_hist_start

        # Fix 2: Date Window Adjustment for Combined Penetrations (Post-Release)
        # CRITICAL: For combined penetrations in post-release, we need special handling
        release_type = vtc.get('release_type', 'post')

        # Check if either base or compare penetration is combined
        has_combined_base = pen_context.is_base_combined if pen_context else bool(base_penetration and is_combined_penetration(base_penetration))
        has_combined_compare = pen_context.is_compare_combined if pen_context else bool(current_penetration and is_combined_penetration(current_penetration))

        if (has_combined_base or has_combined_compare) and release_type == 'post':
            # For post-release with combined penetrations, we need to be careful about the date window
            # The issue is that aggregated data from multiple components may have different dates
            # When filtered to 1 day later, all data could be lost

            # Get the pipeline configuration for this feature to check decision modes
            if pipeline_config and 'decision_modes' in pipeline_config:
                post_config = pipeline_config['decision_modes'].get('post', {})
                affected_window = post_config.get('affected_device_count_window', 1)

                if affected_window == 1 and time_window > 1:
                    # We have a mismatch: statistical window is larger but affected window is 1 day
                    # For combined penetrations, this causes data loss after aggregation
                    # Solution: Use version-specific dates and limit to 1 day for combined penetrations

                    base_version_date = resolved_dates.get('base_version_date')
                    compare_version_date = resolved_dates.get('compare_version_date')

                    # Log the adjustment
                    self.logger.info(
                        f"[COMBINED_PENETRATION_FIX] Adjusting date window for post-release combined penetrations:\n"
                        f"  Base penetration: {base_penetration} (combined: {has_combined_base})\n"
                        f"  Compare penetration: {current_penetration} (combined: {has_combined_compare})\n"
                        f"  Original window: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}\n"
                        f"  Adjustment: Will filter to version-specific dates to prevent data loss"
                    )

                    # Store the original window for statistical calculations
                    parameters['_original_start_date'] = start_date
                    parameters['_original_end_date'] = end_date
                    parameters['_combined_penetration_adjustment'] = True
                    parameters['_has_combined_base'] = has_combined_base
                    parameters['_has_combined_compare'] = has_combined_compare
                    parameters['_base_version_date'] = base_version_date
                    parameters['_compare_version_date'] = compare_version_date

        # Check if pre-fetched data is provided
        prefetched_data = parameters.get('_pre_fetched_data')
        skip_bulk_handling = parameters.get('_skip_data_fetch') and prefetched_data is not None

        if skip_bulk_handling:
            # Use pre-fetched data
            self.logger.info(f"Using pre-fetched data for VTC: {base_version} vs {compare_version}")
            raw_data = prefetched_data
            
            # Log data statistics
            if isinstance(raw_data, list):
                self.logger.info(f"Pre-fetched data contains {len(raw_data)} documents")
            else:
                self.logger.info(f"Pre-fetched data type: {type(raw_data)}")
            
            # Skip the rest of data fetching logic and jump to processing
            fetch_summary = {
                'performance': {
                    'queries': 0,
                    'documents': len(raw_data) if isinstance(raw_data, list) else 0,
                    'duration': '0s'
                },
                'data_availability': {
                    'full_data_days': time_window + 1,
                    'partial_data_days': 0,
                    'no_data_days': 0
                }
            }
        # Check if bulk data is provided (optimization path)
        bulk_daily_metrics = parameters.get('bulk_daily_metrics')

        # Enhanced debugging for bulk data availability
        self.logger.debug(f"BULK_DATA_DEBUG: VTC {base_version} vs {compare_version}")
        self.logger.debug(f"BULK_DATA_DEBUG: bulk_daily_metrics type: {type(bulk_daily_metrics)}")
        if bulk_daily_metrics is None:
            self.logger.warning(f"BULK_DATA_DEBUG: bulk_daily_metrics is None for VTC {base_version} vs {compare_version}")
        elif isinstance(bulk_daily_metrics, pd.DataFrame):
            self.logger.debug(f"BULK_DATA_DEBUG: DataFrame shape: {bulk_daily_metrics.shape}")
            if bulk_daily_metrics.empty:
                self.logger.warning(f"BULK_DATA_DEBUG: DataFrame is empty for VTC {base_version} vs {compare_version}")
        elif isinstance(bulk_daily_metrics, list):
            self.logger.debug(f"BULK_DATA_DEBUG: List length: {len(bulk_daily_metrics)}")
            if len(bulk_daily_metrics) == 0:
                self.logger.warning(f"BULK_DATA_DEBUG: List is empty for VTC {base_version} vs {compare_version}")

        # Check if bulk_daily_metrics has data based on its type
        has_bulk_data = False
        if bulk_daily_metrics is not None:
            if isinstance(bulk_daily_metrics, pd.DataFrame):
                has_bulk_data = not bulk_daily_metrics.empty
            elif isinstance(bulk_daily_metrics, list):
                has_bulk_data = len(bulk_daily_metrics) > 0
        
        if has_bulk_data:
            # Filter from pre-fetched bulk data instead of querying database
            self.logger.debug(f"Using bulk data optimization for VTC: {base_version} vs {compare_version}")
            
            # Detect schema type for bulk data filtering
            if isinstance(bulk_daily_metrics, pd.DataFrame):
                is_modern_schema = 'attributes' in bulk_daily_metrics.columns
            else:
                # For list format (hierarchical), check the first document
                is_modern_schema = len(bulk_daily_metrics) > 0 and 'attributes' in bulk_daily_metrics[0]
            self.logger.debug(f"Bulk data schema type: {'modern' if is_modern_schema else 'legacy'}")
            
            # Build filter conditions - handle compound versions
            versions_to_filter = []
            
            # Check if this is XfinityWifi_Tonnage feature to apply uppercase
            is_tonnage_feature = (feature == 'XfinityWifi_Tonnage')
            
            # Expand compound versions for filtering
            if base_version and " + " in base_version:
                components = [v.strip() for v in base_version.split(" + ")]
                # Apply uppercase ONLY for XfinityWifi_Tonnage
                if is_tonnage_feature:
                    components = [v.upper() for v in components]
                versions_to_filter.extend(components)
            elif base_version:
                # Apply uppercase ONLY for XfinityWifi_Tonnage
                version_to_add = base_version.upper() if is_tonnage_feature else base_version
                versions_to_filter.append(version_to_add)
                
            if compare_version and " + " in compare_version:
                components = [v.strip() for v in compare_version.split(" + ")]
                # Apply uppercase ONLY for XfinityWifi_Tonnage
                if is_tonnage_feature:
                    components = [v.upper() for v in components]
                versions_to_filter.extend(components)
            elif compare_version:
                # Apply uppercase ONLY for XfinityWifi_Tonnage
                version_to_add = compare_version.upper() if is_tonnage_feature else compare_version
                versions_to_filter.append(version_to_add)
            
            # Remove duplicates
            versions_to_filter = list(set(versions_to_filter))
            
            # Log if uppercase conversion was applied for XfinityWifi_Tonnage
            if is_tonnage_feature:
                self.logger.debug(f"Applied uppercase conversion for XfinityWifi_Tonnage versions during filtering: {versions_to_filter[:3]}...")
            
            # Handle both single and combined penetrations using subtype-aware filters
            penetration_candidates: List[str] = []
            penetration_candidates.extend(base_filters or [])
            penetration_candidates.extend(compare_filters or [])

            if not penetration_candidates:
                penetration_candidates.extend(normalize_penetration_values(base_penetration))
                penetration_candidates.extend(normalize_penetration_values(current_penetration))

            if not penetration_candidates:
                penetration_candidates.extend(
                    list(get_penetration_match_values(vtc, context='base', fallback=base_penetration))
                )
                penetration_candidates.extend(
                    list(get_penetration_match_values(vtc, context='compare', fallback=current_penetration))
                )

            expanded_candidates: List[str] = []
            for token in penetration_candidates:
                expanded_candidates.extend(
                    self.data_fetcher._expand_penetration_query_values(token)
                )

            raw_penetration_tokens = [
                token for token in (penetration_candidates + expanded_candidates) if token
            ]
            raw_penetration_tokens = list(dict.fromkeys(raw_penetration_tokens))

            penetrations_to_include = [
                normalize_xconf_value(token) for token in raw_penetration_tokens if token
            ]
            penetrations_to_include = [token for token in penetrations_to_include if token]
            penetrations_to_include = list(dict.fromkeys(penetrations_to_include))

            if penetrations_to_include:
                self.logger.debug(
                    "Filtering bulk data by penetrations",
                    extra={
                        "resolved_tokens": penetrations_to_include,
                        "raw_tokens": raw_penetration_tokens,
                    },
                )

            # Apply Fix 2 adjustment if needed for combined penetrations
            if parameters.get('_combined_penetration_adjustment'):
                # We need special filtering for combined penetrations in post-release
                # Filter data more carefully to prevent data loss
                self.logger.info(
                    "[COMBINED_PENETRATION_FIX] Applying adjusted filtering for combined penetrations"
                )

                # For combined penetrations, we need to handle base and compare separately
                # and use version-specific dates to prevent data loss
                base_version_date = parameters.get('_base_version_date')
                compare_version_date = parameters.get('_compare_version_date')

                # Convert to datetime if string
                if isinstance(base_version_date, str):
                    base_version_date = datetime.strptime(base_version_date, '%Y-%m-%d')
                if isinstance(compare_version_date, str):
                    compare_version_date = datetime.strptime(compare_version_date, '%Y-%m-%d')

                # Adjust date ranges for combined penetrations
                if parameters.get('_has_combined_base'):
                    # For base combined penetration, use only the base version date (1 day)
                    self.logger.debug(
                        f"[COMBINED_PENETRATION_FIX] Base penetration is combined - filtering to single day: {base_version_date.strftime('%Y-%m-%d')}"
                    )
                    # This will be applied in the filtering logic below
                    parameters['_base_date_override'] = base_version_date

                if parameters.get('_has_combined_compare'):
                    # For compare combined penetration, use only the compare version date (1 day)
                    self.logger.debug(
                        f"[COMBINED_PENETRATION_FIX] Compare penetration is combined - filtering to single day: {compare_version_date.strftime('%Y-%m-%d')}"
                    )
                    # This will be applied in the filtering logic below
                    parameters['_compare_date_override'] = compare_version_date

            # Handle filtering based on data format (DataFrame vs list)
            if isinstance(bulk_daily_metrics, pd.DataFrame):
                # DataFrame format - use mask-based filtering
                # Build filter mask based on schema type
                penetration_filter_applied = False
                pre_penetration_mask = None

                if (
                    'xconf_group' in bulk_daily_metrics.columns
                    and 'xconf_group_normalized' not in bulk_daily_metrics.columns
                ):
                    bulk_daily_metrics = bulk_daily_metrics.copy()
                    bulk_daily_metrics['xconf_group_normalized'] = bulk_daily_metrics['xconf_group'].apply(
                        normalize_xconf_value
                    )
                if is_modern_schema:
                    # Modern schema: extract imageName from attributes
                    image_names = bulk_daily_metrics['attributes'].apply(lambda x: x.get('imageName', '') if isinstance(x, dict) else '')
                    
                    # Determine the date column name (hierarchical data uses 'metrics_date')
                    date_column = 'metrics_date' if 'metrics_date' in bulk_daily_metrics.columns else 'insert_day'
                    
                    # Debug logging for date comparison
                    self.logger.debug(f"Date filtering (modern schema) - column: {date_column}, start_date: {start_date} (type: {type(start_date)}), end_date: {end_date} (type: {type(end_date)})")
                    if len(bulk_daily_metrics) > 0:
                        sample_date = pd.to_datetime(bulk_daily_metrics[date_column].iloc[0])
                        self.logger.debug(f"Sample data date: {sample_date} (type: {type(sample_date)})")
                    
                    # Handle case-insensitive version filtering for XfinityWifi_Tonnage
                    if feature == 'XfinityWifi_Tonnage':
                        # Case-insensitive filtering for XfinityWifi_Tonnage
                        upper_versions_to_filter = [v.upper() for v in versions_to_filter]
                        upper_image_names = image_names.str.upper()
                        version_mask = upper_image_names.isin(upper_versions_to_filter)
                        self.logger.debug(f"XfinityWifi_Tonnage: Using case-insensitive version filtering. Looking for: {upper_versions_to_filter[:3]}...")
                    else:
                        # Standard case-sensitive filtering for other features
                        version_mask = image_names.isin(versions_to_filter)

                    filter_mask = (
                        version_mask &
                        (pd.to_datetime(bulk_daily_metrics[date_column]).dt.tz_localize(None).dt.date >= start_date.date()) &
                        (pd.to_datetime(bulk_daily_metrics[date_column]).dt.tz_localize(None).dt.date <= end_date.date())
                    )
                    
                    # Apply additional filters for modern schema
                    if feature and 'feature' in bulk_daily_metrics.columns:
                        filter_mask &= (bulk_daily_metrics['feature'] == feature)
                    elif feature:
                        # Log when feature column is missing (data is already pre-filtered for correct feature)
                        self.logger.debug(f"[SUBPROCESS DEBUG] Skipping feature filter - 'feature' column not in DataFrame columns: {list(bulk_daily_metrics.columns)[:10]}...")
                    if partner and partner.strip():
                        # Extract partner from attributes
                        partners = bulk_daily_metrics['attributes'].apply(lambda x: x.get('partner', '').lower() if isinstance(x, dict) else '')
                        filter_mask &= (partners == partner.lower())

                    pre_penetration_mask = filter_mask.copy()
                else:
                    # Legacy schema: use existing column names
                    # Determine the date column name (hierarchical data uses 'metrics_date')
                    date_column = 'metrics_date' if 'metrics_date' in bulk_daily_metrics.columns else 'insert_day'
                    
                    # Handle case-insensitive version filtering for XfinityWifi_Tonnage
                    if feature == 'XfinityWifi_Tonnage':
                        # Case-insensitive filtering for XfinityWifi_Tonnage
                        upper_versions_to_filter = [v.upper() for v in versions_to_filter]
                        version_mask = bulk_daily_metrics['all_fields'].str.upper().isin(upper_versions_to_filter)
                        self.logger.debug(f"XfinityWifi_Tonnage: Using case-insensitive version filtering (legacy). Looking for: {upper_versions_to_filter[:3]}...")
                    else:
                        # Standard case-sensitive filtering for other features
                        version_mask = bulk_daily_metrics['all_fields'].isin(versions_to_filter)

                    filter_mask = (
                        version_mask &
                        (pd.to_datetime(bulk_daily_metrics[date_column]).dt.tz_localize(None).dt.date >= start_date.date()) &
                        (pd.to_datetime(bulk_daily_metrics[date_column]).dt.tz_localize(None).dt.date <= end_date.date())
                    )
                    
                    # Apply additional filters for legacy schema
                    if feature and 'feature' in bulk_daily_metrics.columns:
                        filter_mask &= (bulk_daily_metrics['feature'] == feature)
                    elif feature:
                        # Log when feature column is missing (data is already pre-filtered for correct feature)
                        self.logger.debug(f"[SUBPROCESS DEBUG] Skipping feature filter - 'feature' column not in DataFrame columns: {list(bulk_daily_metrics.columns)[:10]}...")
                    if partner and partner.strip():
                        filter_mask &= (bulk_daily_metrics['partner'] == partner.lower())

                    pre_penetration_mask = filter_mask.copy()
                
                # Filter by penetration groups
                if penetrations_to_include:
                    penetration_series = None
                    if 'xconf_group_normalized' in bulk_daily_metrics.columns:
                        penetration_series = bulk_daily_metrics['xconf_group_normalized']
                    elif 'xconf_group' in bulk_daily_metrics.columns:
                        penetration_series = bulk_daily_metrics['xconf_group'].astype(str).str.lower()

                    if penetration_series is not None:
                        filter_mask &= penetration_series.isin(penetrations_to_include)
                        penetration_filter_applied = True
                        self.logger.debug(f"Filtering by penetration groups: {penetrations_to_include}")
                    else:
                        # Log when xconf_group column is missing (data may already be pre-filtered)
                        self.logger.debug(
                            f"[PENETRATION DEBUG] Skipping xconf_group filter - 'xconf_group' column not in DataFrame columns: {list(bulk_daily_metrics.columns)[:10]}..."
                        )
                
                # Filter the data
                raw_data = bulk_daily_metrics[filter_mask].copy()

                no_penetration_fallback_features = {'performance_metrics'}

                if (
                    penetration_filter_applied
                    and len(raw_data) == 0
                    and (
                        'xconf_group_normalized' in bulk_daily_metrics.columns
                        or 'xconf_group' in bulk_daily_metrics.columns
                    )
                    and pre_penetration_mask is not None
                    and feature not in no_penetration_fallback_features
                ):
                    if 'xconf_group_normalized' in bulk_daily_metrics.columns:
                        available_groups = bulk_daily_metrics.loc[pre_penetration_mask, 'xconf_group_normalized'].dropna().unique()
                    else:
                        available_groups = bulk_daily_metrics.loc[pre_penetration_mask, 'xconf_group'].astype(str).str.lower().dropna().unique()
                    if (
                        len(available_groups) == 1
                        and available_groups[0] == 'general_population'
                        and 'general_population' not in penetrations_to_include
                    ):
                        if 'xconf_group_normalized' in bulk_daily_metrics.columns:
                            fallback_mask = pre_penetration_mask & (
                                bulk_daily_metrics['xconf_group_normalized'] == 'general_population'
                            )
                        else:
                            fallback_mask = pre_penetration_mask & (
                                bulk_daily_metrics['xconf_group'].astype(str).str.lower() == 'general_population'
                            )
                        raw_data = bulk_daily_metrics[fallback_mask].copy()
                        self.logger.warning(
                            "[PENETRATION FALLBACK] Using general_population rows due to missing targeted penetration data"
                        )
                
                # Enhanced logging for filtering results
                self.logger.debug(f"Filtered {len(raw_data)} rows from {len(bulk_daily_metrics)} total rows for VTC {base_version} vs {compare_version}")

                # For XfinityWifi_Tonnage, log additional debugging
                if feature == 'XfinityWifi_Tonnage':
                    self.logger.debug(f"XfinityWifi_Tonnage filter debug:")
                    self.logger.debug(f"  - versions_to_filter: {versions_to_filter[:3]}...")
                    self.logger.debug(f"  - date_range: {start_date} to {end_date}")
                    self.logger.debug(f"  - feature: {feature}, partner: {partner}")

                if len(raw_data) == 0 and len(bulk_daily_metrics) > 0:
                    # Log why filtering failed
                    self.logger.warning(f"FILTERING_FAILED: No data after filtering for VTC {base_version} vs {compare_version}")
                    self.logger.debug(f"Filter criteria - versions: {versions_to_filter[:3]}..., date_range: {start_date} to {end_date}, feature: {feature}, partner: {partner}")
                    if isinstance(bulk_daily_metrics, pd.DataFrame) and len(bulk_daily_metrics) > 0:
                        # Show sample row for debugging
                        sample_row = bulk_daily_metrics.iloc[0]
                        if is_modern_schema:
                            # For modern schema, attributes column contains a dict
                            # Use proper Series indexing instead of .get() which doesn't exist on Series
                            attrs = sample_row['attributes'] if 'attributes' in sample_row and isinstance(sample_row['attributes'], dict) else {}
                            # Access other columns directly from the Series
                            version_name = attrs.get('imageName', 'N/A') if attrs else 'N/A'
                            date_value = sample_row[date_column] if date_column in sample_row else 'N/A'
                            feature_value = sample_row['feature'] if 'feature' in sample_row else 'N/A'
                            self.logger.debug(f"Sample row - version: {version_name}, date: {date_value}, feature: {feature_value}")
                        else:
                            # For legacy schema, access columns directly from the Series
                            version_value = sample_row['all_fields'] if 'all_fields' in sample_row else 'N/A'
                            date_value = sample_row[date_column] if date_column in sample_row else 'N/A'
                            feature_value = sample_row['feature'] if 'feature' in sample_row else 'N/A'
                            self.logger.debug(f"Sample row - version: {version_value}, date: {date_value}, feature: {feature_value}")

                        # For XfinityWifi_Tonnage, also check unique versions in bulk data
                        if feature == 'XfinityWifi_Tonnage':
                            if is_modern_schema:
                                unique_versions = bulk_daily_metrics['attributes'].apply(lambda x: x.get('imageName', '') if isinstance(x, dict) else '').unique()
                            else:
                                unique_versions = bulk_daily_metrics['all_fields'].unique()
                            self.logger.debug(f"XfinityWifi_Tonnage: Available versions in bulk data: {list(unique_versions)[:5]}...")
                            self.logger.debug(f"XfinityWifi_Tonnage: Looking for: {versions_to_filter[:3]}...")
                
            else:
                # List format (hierarchical data) - use list comprehension filtering
                filtered_docs = []
                for doc in bulk_daily_metrics:
                    # Extract version from document
                    if is_modern_schema and 'attributes' in doc:
                        doc_version = doc['attributes'].get('imageName', '')
                    else:
                        doc_version = doc.get('all_fields', '')
                    
                    # Check version match
                    if doc_version not in versions_to_filter:
                        continue
                        
                    # Check date range
                    if 'metrics_date' in doc:
                        # Handle string date format
                        if isinstance(doc['metrics_date'], str):
                            doc_date = pd.to_datetime(doc['metrics_date'].split('T')[0])
                        else:
                            doc_date = pd.to_datetime(doc['metrics_date'])
                        
                        if doc_date < start_date or doc_date > end_date:
                            continue
                    else:
                        continue
                    
                    # Check feature filter
                    if feature and doc.get('feature') != feature:
                        continue
                    
                    # Check partner filter
                    if partner and partner.strip():
                        if is_modern_schema and 'attributes' in doc:
                            doc_partner = doc['attributes'].get('partner', '').lower()
                        else:
                            doc_partner = doc.get('partner', '').lower()
                        
                        if doc_partner != partner.lower():
                            continue
                    
                    # Check penetration filter
                    if penetrations_to_include:
                        # xconf_group is always at top level
                        doc_penetration = normalize_xconf_value(doc.get('xconf_group', ''))

                        if doc_penetration not in penetrations_to_include:
                            continue
                    
                    # Document passed all filters
                    filtered_docs.append(doc)
                
                # REMOVED: web_config now uses dedicated WebConfigWorkflowCoordinator
                # See shared/ATA/orchestration/web_config_workflow_coordinator.py
                # if len(filtered_docs) == 0 and feature == 'web_config' and penetrations_to_include:
                #     self.logger.warning(f"⚠️ NO MATCHING XCONF_GROUPS for web_config!")
                #     self.logger.warning(f"   Expected groups: {penetrations_to_include}")
                #     self.logger.warning(f"   Setting raw_data to None to trigger proper fetching in metrics_calculator")
                #     raw_data = None  # This will trigger metrics_calculator to fetch with proper filters
                # else:
                raw_data = filtered_docs
                self.logger.debug(f"Filtered {len(raw_data)} documents from {len(bulk_daily_metrics)} total documents")
            
            # Simulate fetch summary for consistency
            fetch_summary = {
                'performance': {
                    'queries': 0,  # No queries in bulk mode
                    'documents': len(raw_data) if raw_data is not None else 0,
                    'duration': '0.001s'  # Near-instant filtering
                },
                'data_availability': {
                    'full_data_days': self._calculate_data_days(raw_data) if raw_data is not None else 0,
                    'partial_data_days': 0,
                    'no_data_days': 0
                }
            }
        elif not has_bulk_data and not skip_bulk_handling:
            # Check if this is a worker context
            is_worker_context = parameters.get('_skip_data_fetch', False)
            
            if not is_worker_context:
                # Main orchestrator - bulk data is required
                self.logger.error(f"Bulk daily metrics not provided for VTC {base_version} vs {compare_version}")
                self.logger.warning(
                    f"N+1 QUERY PREVENTION: Individual fetch fallback has been removed. "
                    f"Bulk data must be provided via 'bulk_daily_metrics' parameter."
                )
                
                # Track in summary
                self.summary.add_vtc_processing(
                    vtc_id=str(vtc.get('_id', 'unknown')),
                    success=False,
                    has_data=False,
                    error="bulk_data_required"
                )
                
                return {
                    'error': 'Bulk data required but not provided',
                    'vtc_id': str(vtc.get('_id', 'unknown')),
                    'reason': 'System requires pre-fetched bulk data for processing. Individual fetch fallback has been removed to prevent N+1 queries.',
                    'required_parameter': 'bulk_daily_metrics',
                    'base_version': base_version,
                    'compare_version': compare_version,
                    'feature': feature,
                    'prevention_reason': 'N+1 query pattern prevention - forcing bulk data usage'
                }
            else:
                # Worker context - allow individual fetch
                self.logger.info(f"Worker context detected - fetching data for VTC {base_version} vs {compare_version}")
                
                # Generate date candidates list (same as bulk fetch)
                date_candidates = []
                current_date = start_date
                while current_date <= end_date:
                    date_candidates.append(current_date)  # Keep as datetime objects
                    current_date = current_date + timedelta(days=1)
                
                # Build query with datetime objects (not strings)
                query = {
                    'feature': feature,
                    'metrics_date': {'$in': date_candidates},  # DateTime objects for daily_metrics
                    'attributes.imageName': {'$in': [base_version, compare_version]}
                }
                
                # Add partner filter if specified
                if partner:
                    query['attributes.partner'] = partner.lower()  # Lowercase like bulk fetch
                
                # Get collection directly to bypass date processing
                # This ensures datetime objects remain as datetime for daily_metrics collection
                import os
                db_name = os.environ.get('RELEASE_HOUND_DB_NAME', 'release_hound_2_0')
                collection = self.connection_manager.get_collection(db_name, 'daily_metrics')
                
                self.logger.info(f"Worker executing direct collection query with {len(date_candidates)} dates")
                self.logger.debug(f"Worker query (datetime objects preserved): {query}")
                
                # Execute query directly without date processing
                raw_data = list(collection.find(query))
                
                if not raw_data:
                    self.logger.warning(f"No data found for worker VTC {base_version} vs {compare_version}")
                    self.summary.add_vtc_processing(
                        vtc_id=str(vtc.get('_id', 'unknown')),
                        success=True,
                        has_data=False,
                        error=None
                    )
                    return {
                        'error': 'No data found',
                        'vtc_id': str(vtc.get('_id', 'unknown')),
                        'reason': 'No daily_metrics data found for the specified versions and date range'
                    }
                
                self.logger.info(f"Worker fetched {len(raw_data)} documents for VTC {base_version} vs {compare_version}")
            
            # END OF BULK DATA CHECK

        # The following code block for individual fetch statistics has been removed
        # because we no longer support individual fetch to prevent N+1 queries
        
        # Since we removed individual fetch, we need to handle the data from bulk fetch
        # The raw_data should have already been set from the bulk data filtering above
        # REMOVED: web_config special case - now handled by WebConfigWorkflowCoordinator
        # if raw_data is None:
        #     # Special case for web_config: raw_data is None to trigger proper fetching
        #     self.logger.info(f"raw_data is None for feature '{feature}' - will be handled by metrics_calculator")
        #     # Don't return error here - let the pipeline continue with None
        #     # The metrics_calculator will handle the fetching
        if raw_data is None or len(raw_data) == 0:
            # Track in summary instead of immediate logging
            self.summary.add_vtc_processing(
                vtc_id=str(vtc.get('_id', 'unknown')),
                success=True,
                has_data=False,
                error=None
            )
            # Return standard error for all features
            return {'error': 'No data found', 'vtc_id': str(vtc.get('_id', 'unknown')), 
                   'reason': 'No daily_metrics data found for the specified versions and date range'}

        # Phase 3: Handle both flat and hierarchical data processing
        # REMOVED: web_config special case - now handled by WebConfigWorkflowCoordinator
        # if raw_data is None:
        #     # Special case for web_config when no matching xconf_groups found
        #     self.logger.info(f"📋 SCHEMA ROUTING: raw_data is None for {feature} - passing to metrics_calculator for proper fetching")
        #     # Skip schema detection and prepare context with None raw_data
        #     # The metrics_calculator will handle its own fetching
        # else:
        if raw_data is not None:
            # 🔍 SCHEMA ROUTING ANALYSIS: Log data type and routing decision
            data_type = type(raw_data).__name__
            data_shape = f"({len(raw_data)} items)" if hasattr(raw_data, '__len__') else "unknown"
            
            self.logger.debug(
                f"📋 SCHEMA ROUTING: Data type={data_type} {data_shape}, "
                f"VTC: {base_version} vs {compare_version}, "
                f"Feature: {feature}"
            )
            
            # 🏗️ DEBUG: Additional schema routing information
            self.logger.debug(f"🏗️ SCHEMA_ROUTING_DEBUG: raw_data type: {type(raw_data)}")
            self.logger.debug(f"🏗️ SCHEMA_ROUTING_DEBUG: isinstance(raw_data, list): {isinstance(raw_data, list)}")
            if hasattr(raw_data, 'columns'):
                self.logger.debug(f"🏗️ SCHEMA_ROUTING_DEBUG: DataFrame columns: {list(raw_data.columns)}")
            if isinstance(raw_data, list) and len(raw_data) > 0:
                self.logger.debug(f"🏗️ SCHEMA_ROUTING_DEBUG: First item keys: {list(raw_data[0].keys()) if isinstance(raw_data[0], dict) else 'not_dict'}")
        
        if raw_data is not None and isinstance(raw_data, list):
            # Hierarchical schema - raw documents returned
            self.logger.debug(f"🔄 HIERARCHICAL PATH: Raw documents detected, entering hierarchical processing")
            
            return self._prepare_hierarchical_context(
                raw_data,
                vtc,
                parameters,
                pipeline_config,
                target_date,
                start_date,
                end_date,
                resolved_dates,
                pen_context,
                penetration_context_payload,
                pipeline_penetration_payload,
                base_filters,
                compare_filters,
                sub_type_name,
            )
        else:
            # Flat schema - DataFrame returned (existing logic)
            self.logger.debug(f"🔄 FLAT PATH: DataFrame detected, entering flat processing")
            if hasattr(raw_data, 'shape'):
                shape_info = f"shape={raw_data.shape}"
            elif hasattr(raw_data, '__len__'):
                shape_info = f"length={len(raw_data)}"
            else:
                shape_info = "unknown_structure"
                
            self.logger.debug(
                f"📊 FLAT PATH: DataFrame detected ({shape_info}), using traditional flat processing. "
                f"Hierarchical processing skipped due to flat schema detection."
            )

            if isinstance(raw_data, pd.DataFrame) and (has_combined_base or has_combined_compare):
                self.logger.debug(
                    "[COMBINED_PENETRATION] Applying aggregation to average counts across component penetrations",
                    extra={
                        "base_combined": has_combined_base,
                        "compare_combined": has_combined_compare,
                        "sub_type": sub_type_name,
                    },
                )
                if has_combined_base:
                    raw_data = self._apply_combined_penetration_aggregation(
                        raw_data=raw_data,
                        vtc_entry=vtc,
                        feature=feature,
                        pen_context=pen_context,
                        role='base',
                    )
                if has_combined_compare:
                    raw_data = self._apply_combined_penetration_aggregation(
                        raw_data=raw_data,
                        vtc_entry=vtc,
                        feature=feature,
                        pen_context=pen_context,
                        role='compare',
                    )

        cached_time_window_resolutions = dict(parameters.get('_cached_time_window_resolutions', {}))
        decision_modes = pipeline_config.get('decision_modes', {})
        selected_mode = decision_modes.get(release_type, decision_modes.get('default', {}))
        cached_time_window_resolutions[vtc_id] = {
            "time_window": time_window,
            "affected_device_count_window": affected_window,
            "statistical_analysis_window": statistical_window,
            "algorithm": selected_mode.get('algorithm', 'unknown'),
            "release_type": release_type,
            "resolved_from": release_type if release_type in decision_modes else 'default'
        }

        penetration_context_payload: Dict[str, Any] = {}
        if pen_context and pen_context.raw_context:
            penetration_context_payload = dict(pen_context.raw_context)
        else:
            penetration_context_payload = {
                "effective_base_penetration": base_penetration,
                "effective_compare_penetration": current_penetration,
                "base_filters": list(base_filters),
                "compare_filters": list(compare_filters or base_filters),
                "sub_type_name": sub_type_name,
                "sub_type_active": bool(sub_type_name),
                "tag_name": pen_context.tag_name if pen_context else None,
                "tag_active": pen_context.tag_active if pen_context else False,
            }

        if pen_context:
            pipeline_penetration_payload = pen_context.to_pipeline_metadata()
        else:
            pipeline_penetration_payload = {
                'base': list(base_filters),
                'compare': list(compare_filters or base_filters),
                'context': penetration_context_payload,
            }

        penetration_context_payload = dict(pipeline_penetration_payload.get('context') or penetration_context_payload)

        base_component_sequence = get_component_filter_sequence(
            penetration_context_payload,
            key='base_component_sequence',
            fallback_penetration=penetration_context_payload.get('effective_base_penetration', base_penetration),
        )
        compare_component_sequence = get_component_filter_sequence(
            penetration_context_payload,
            key='compare_component_sequence',
            fallback_penetration=penetration_context_payload.get('effective_compare_penetration', current_penetration),
        )

        if pen_context:
            base_component_filters = pen_context.component_filters('base')
            compare_component_filters = pen_context.component_filters('compare')
            if base_component_filters:
                pipeline_penetration_payload['base_component_filters'] = base_component_filters
            if compare_component_filters:
                pipeline_penetration_payload['compare_component_filters'] = compare_component_filters

        log_operation(
            "penetration_filters_built",
            details={
                "feature": feature,
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "base_component_sequence": base_component_sequence,
                "compare_component_sequence": compare_component_sequence,
                "sub_type_applied": bool(sub_type_name),
                "subtype_strict_mode": is_subtype_strict(),
                "tag_name": pen_context.tag_name,
                "tag_active": pen_context.tag_active,
            },
        )

        parameters['penetration_filters_payload'] = pipeline_penetration_payload
        parameters['penetration_context'] = penetration_context_payload
        parameters['penetration_sub_type'] = sub_type_name
        parameters['penetration_sub_type_active'] = bool(sub_type_name)
        parameters['penetration_tag_type'] = pen_context.tag_name
        parameters['penetration_tag_active'] = pen_context.tag_active
        parameters['penetration_tag_type_v1'] = pen_context.tag_name
        parameters['penetration_tag_active_v1'] = pen_context.tag_active

        # Prepare initial context with all necessary data (for flat schema)
        initial_context = {
            # Core data
            "feature": feature,
            "vtc_entry": vtc,
            "raw_data": raw_data,
            "base_version": base_version,
            "compare_version": compare_version,
            "compare_date": compare_date,
            "base_version_date": resolved_dates.get('base_version_date', compare_date),
            "compare_version_date": resolved_dates.get('compare_version_date', compare_date),
            "partner": partner,
            "platform": platform,
            "group": group,
            "target_date": target_date,
            "start_date": start_date,
            "end_date": end_date,
            "penetration_context": penetration_context_payload,
            "penetration_filters_payload": pipeline_penetration_payload,
            "penetration_filters": pipeline_penetration_payload,
            "penetration_filters_base_tokens": list(base_filters),
            "penetration_filters_compare_tokens": list(compare_filters),
            "penetration_sub_type": sub_type_name,
            "penetration_sub_type_active": bool(sub_type_name),
            "penetration_tag_type": pen_context.tag_name,
            "penetration_tag_active": pen_context.tag_active,
            "base_component_sequence": base_component_sequence,
            "compare_component_sequence": compare_component_sequence,

            # Strategy metadata
            "comparison_strategy_metadata": strategy_metadata,
            "comparison_temporal_config": temporal_config,
            "comparison_windows": strategy_windows,

            # Additional VTC metadata
            "current_penetration": vtc.get('current_penetration', 'unknown'),
            "run_id": vtc.get('run_id', f"ata_{datetime.now().strftime('%Y%m%d_%H%M%S')}"),
            
            # Phase 2: Combined penetration processing information
            "base_penetration": base_penetration,
            "base_penetration_is_combined": has_combined_base,
            "current_penetration_is_combined": has_combined_compare,
            "base_penetration_components": list(pen_context.base_components if pen_context else (split_penetration(base_penetration) if base_penetration and has_combined_base else ([base_penetration] if base_penetration else []))),
            "current_penetration_components": list(pen_context.compare_components if pen_context else (split_penetration(current_penetration) if current_penetration and has_combined_compare else ([current_penetration] if current_penetration else []))),
            "normalized_base_components": normalize_base_penetration_components(
                base_penetration,
                current_penetration,
                comparison_type
            ) if (base_penetration or current_penetration) else [],
            "normalized_current_components": normalize_penetration_components(split_penetration(current_penetration)) if current_penetration and is_combined_penetration(current_penetration) else [normalize_penetration(current_penetration)] if current_penetration else [],
            
            # Cached time window resolutions (from pre-bulk analysis)
            "_cached_time_window_resolutions": cached_time_window_resolutions,

            # Fix 2: Combined penetration adjustment metadata
            "_combined_penetration_adjustment": parameters.get('_combined_penetration_adjustment', False),
            "_has_combined_base": parameters.get('_has_combined_base', False),
            "_has_combined_compare": parameters.get('_has_combined_compare', False),
            "_base_version_date": parameters.get('_base_version_date'),
            "_compare_version_date": parameters.get('_compare_version_date'),
            "_base_date_override": parameters.get('_base_date_override'),
            "_compare_date_override": parameters.get('_compare_date_override'),
            "_original_start_date": parameters.get('_original_start_date'),
            "_original_end_date": parameters.get('_original_end_date')
        }

        if strategy_prepared:
            initial_context["_comparison_strategy_prepared"] = True

        return initial_context

    def _apply_combined_penetration_aggregation(
        self,
        raw_data: pd.DataFrame,
        vtc_entry: Dict[str, Any],
        feature: Optional[str],
        pen_context: Optional[PenetrationContext],
        role: str = 'base',
    ) -> pd.DataFrame:
        """Average device counts across combined penetrations while preserving dates."""

        if raw_data is None or raw_data.empty or not isinstance(raw_data, pd.DataFrame):
            return raw_data

        if 'all_fields' not in raw_data.columns:
            return raw_data

        working_df = raw_data.copy()

        if 'xconf_group_normalized' not in working_df.columns and 'xconf_group' in working_df.columns:
            working_df['xconf_group_normalized'] = working_df['xconf_group'].apply(normalize_xconf_value)

        role_lower = (role or 'base').lower()
        if role_lower not in {'base', 'compare'}:
            return working_df

        version = vtc_entry.get('base_version') if role_lower == 'base' else vtc_entry.get('compare_version')
        if not version:
            return working_df

        total_devices = int(
            vtc_entry.get('base_total_device_count', 0)
            if role_lower == 'base'
            else vtc_entry.get('compare_total_device_count', 0)
        )

        if pen_context:
            raw_penetration = pen_context.base_penetration if role_lower == 'base' else pen_context.compare_penetration
            is_combined = pen_context.is_base_combined if role_lower == 'base' else pen_context.is_compare_combined
            components = list(pen_context.base_components or []) if role_lower == 'base' else list(pen_context.compare_components or [])
            sub_type_name = pen_context.sub_type_name
            filter_tokens = (
                list(pen_context.base_filters or []) if role_lower == 'base' else list(pen_context.compare_filters or [])
            )
        else:
            raw_penetration = vtc_entry.get('base_penetration') if role_lower == 'base' else vtc_entry.get('current_penetration')
            is_combined = bool(raw_penetration and is_combined_penetration(raw_penetration))
            components = split_penetration(raw_penetration) if is_combined else []
            sub_type_name = vtc_entry.get('sub_type_name')
            filter_tokens = normalize_with_sub_type(raw_penetration, sub_type_name) if raw_penetration else []

        if not is_combined or not components:
            return working_df

        component_filters_list: List[List[str]] = []
        for component in components:
            filters = normalize_with_sub_type(component, sub_type_name)
            if not filters:
                filters = normalize_penetration_values(component)
            normalized_filters = [normalize_xconf_value(token) for token in filters if token]
            if normalized_filters:
                component_filters_list.append(normalized_filters)

        if not component_filters_list:
            return working_df

        version_mask = working_df['all_fields'] == version
        version_data = working_df[version_mask]
        if version_data.empty:
            return working_df

        component_frames: List[pd.DataFrame] = []
        collected_groups: List[str] = []

        for normalized_filters in component_filters_list:
            component_df = version_data[
                version_data['xconf_group_normalized'].isin(normalized_filters)
            ]
            if component_df.empty:
                continue
            component_frames.append(component_df)
            collected_groups.extend(component_df['xconf_group_normalized'].tolist())

        if not component_frames:
            return working_df

        aggregated_df = aggregate_penetration_metrics(
            component_frames,
            vtc_total_devices=total_devices,
            marker_col=None,
            feature_name=feature,
        )

        if aggregated_df is None or aggregated_df.empty:
            return working_df

        aggregated_label = None
        if filter_tokens:
            aggregated_label = filter_tokens[0]
        elif raw_penetration:
            aggregated_label = raw_penetration
        elif component_filters_list:
            aggregated_label = component_filters_list[0][0]

        aggregated_df['all_fields'] = version
        aggregated_df['xconf_group'] = aggregated_label
        aggregated_df['xconf_group_normalized'] = normalize_xconf_value(aggregated_label)

        removal_mask = version_mask & working_df['xconf_group_normalized'].isin({token for token in collected_groups})
        working_df = working_df[~removal_mask]
        working_df = pd.concat([working_df, aggregated_df], ignore_index=True)

        return working_df.reset_index(drop=True)

    def _prepare_hierarchical_context(
        self,
        raw_docs: List[dict],
        vtc: Dict[str, Any],
        parameters: Dict[str, Any],
        pipeline_config: Dict[str, Any],
        target_date: datetime,
        start_date: datetime,
        end_date: datetime,
        resolved_dates: Dict[str, Any],
        pen_context: Optional[PenetrationContext] = None,
        penetration_context_payload: Optional[Dict[str, Any]] = None,
        pipeline_penetration_payload: Optional[Dict[str, Any]] = None,
        base_filters: Optional[List[str]] = None,
        compare_filters: Optional[List[str]] = None,
        sub_type_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Prepare initial context for hierarchical schema processing.
        
        Args:
            raw_docs: List of raw daily metrics documents with hierarchical structure
            vtc: VTC entry data
            parameters: Analysis parameters  
            pipeline_config: Pipeline configuration
            target_date: Target analysis date
            start_date: Analysis window start date
            end_date: Analysis window end date
            
        Returns:
            Initial context for hierarchical processing
        """
        from ..ata_result_schema import SchemaTransformer
        import logging
        
        # Extract basic parameters
        feature = parameters.get('feature')
        platform = vtc.get('platform') or parameters.get('platform')
        partner = vtc.get('partner') or parameters.get('partner')
        base_version = vtc.get('base_version')
        compare_version = vtc.get('compare_version')
        compare_date = vtc.get('compare_date')
        
        # Extract penetration fields
        base_penetration = vtc.get('base_penetration')
        current_penetration = vtc.get('current_penetration')

        resolved_base_filters = list(base_filters or (pen_context.base_filters if pen_context else []))
        resolved_compare_filters = list(compare_filters or (pen_context.compare_filters if pen_context else []))

        # Determine group using resolved filters to preserve subtype suffix
        if resolved_base_filters:
            group = resolved_base_filters[0]
        elif base_penetration:
            group = normalize_penetration(base_penetration)
            self.logger.debug(f"[XCONF_GROUP_FIX] Using base_penetration: {base_penetration} → {group}")
        else:
            group = vtc.get('group_name') or parameters.get('group')
        
        # Initialize schema transformer for hierarchical processing
        schema_transformer = SchemaTransformer()
        
        # 📊 EARLY SCHEMA ANALYSIS: Analyze hierarchy depth and complexity before processing
        self.logger.info("📊 HIERARCHICAL SCHEMA ANALYSIS: Starting early schema analysis...")
        schema_analysis = schema_transformer.analyze_schema_depth(raw_docs)
        
        # Log comprehensive schema statistics
        level_stats = schema_analysis['level_statistics']
        level_summary = []
        for level_name, stats in level_stats.items():
            if stats['count'] > 0:
                params_str = ', '.join(stats['parameters'][:3])  # Show first 3 params
                if len(stats['parameters']) > 3:
                    params_str += f" (+{len(stats['parameters'])-3} more)"
                level_summary.append(f"{level_name}: {stats['count']} metrics ({params_str})")
        
        if schema_analysis['schema_type'] == 'hierarchical':
            complexity_desc = "simple" if schema_analysis['complexity_score'] < 0.3 else "moderate" if schema_analysis['complexity_score'] < 0.7 else "complex"
            
            self.logger.info(
                f"📊 HIERARCHICAL SCHEMA DETECTED: "
                f"Max depth={schema_analysis['max_hierarchy_depth']}, "
                f"Total paths={schema_analysis['total_metric_paths']}, "
                f"Parameters={schema_analysis['total_parameters']}, "
                f"Complexity={complexity_desc} ({schema_analysis['complexity_score']:.2f})"
            )
            
            if level_summary:
                self.logger.info(f"📊 LEVEL BREAKDOWN: {' | '.join(level_summary)}")
            else:
                self.logger.info("📊 LEVEL BREAKDOWN: No nested levels found (flat hierarchical structure)")
                
            # Performance warning for very complex schemas
            if schema_analysis['complexity_score'] > 0.8:
                self.logger.warning(
                    f"⚠️  HIGH COMPLEXITY SCHEMA: Complexity score {schema_analysis['complexity_score']:.2f} "
                    f"may impact processing performance. Consider data optimization."
                )
        else:
            self.logger.info(f"📊 SCHEMA TYPE: {schema_analysis['schema_type']} (non-hierarchical)")
        
        # Step 1: Prune empty branches to optimize processing
        self.logger.info("Phase 3: Pruning empty branches from hierarchical data")
        pruned_docs = []
        for doc in raw_docs:
            doc_copy = doc.copy()
            if 'parameters' in doc_copy:
                doc_copy['parameters'] = schema_transformer.prune_empty_branches(
                    doc_copy['parameters'], 
                    min_device_count=0  # Keep all non-zero data
                )
            pruned_docs.append(doc_copy)
        
        # Step 2: Flatten hierarchical data for processing
        self.logger.info("Phase 3: Flattening hierarchical data structure")
        flattened_df = schema_transformer.flatten_hierarchical_data(pruned_docs)
        
        if len(flattened_df) == 0:
            self.logger.warning("No data after hierarchical flattening - returning empty result")
            return {'error': 'No data after hierarchical processing', 'vtc_id': str(vtc.get('_id', 'unknown'))}
        
        self.logger.info(f"Phase 3: Flattened {len(flattened_df)} metric paths from hierarchical data")
        
        # DEBUG: Check what levels we have in flattened data
        if len(flattened_df) > 0 and 'metric_level' in flattened_df.columns:
            level_counts = flattened_df['metric_level'].value_counts().sort_index()
            self.logger.info(f"DEBUG: Flattened data metric level distribution: {dict(level_counts)}")
            
            # Show levelone entries
            levelone_df = flattened_df[flattened_df['metric_level'] > 0]
            self.logger.info(f"DEBUG: Found {len(levelone_df)} levelone entries in flattened data")
            if len(levelone_df) > 0:
                for _, row in levelone_df.head(3).iterrows():
                    self.logger.info(f"  Levelone: {row['metric_path']} (device_reported: {row.get('device_reported', 0)})")
        
        # Prepare hierarchical context with flattened data
        hierarchical_context = {
            # Core data
            "feature": feature,
            "vtc_entry": vtc,
            "raw_data": flattened_df,  # Use flattened DataFrame for pipeline compatibility
            "raw_hierarchical_docs": pruned_docs,  # Keep original docs for result reconstruction
            "base_version": base_version,
            "compare_version": compare_version,
            "compare_date": compare_date,
            "base_version_date": resolved_dates.get('base_version_date', compare_date),
            "compare_version_date": resolved_dates.get('compare_version_date', compare_date),
            "partner": partner,
            "platform": platform,
            "group": group,
            "target_date": target_date,
            "start_date": start_date,
            "end_date": end_date,
            "penetration_context": penetration_context_payload or {},
            "penetration_filters_payload": pipeline_penetration_payload or {},
            "penetration_filters": pipeline_penetration_payload or {},
            "penetration_filters_base_tokens": resolved_base_filters,
            "penetration_filters_compare_tokens": resolved_compare_filters,
            "penetration_sub_type": sub_type_name or (pen_context.sub_type_name if pen_context else None),
            "penetration_sub_type_active": bool(
                sub_type_name or (pen_context.sub_type_name if pen_context else None)
            ),
            "base_component_sequence": (penetration_context_payload or {}).get('base_component_sequence', []),
            "compare_component_sequence": (penetration_context_payload or {}).get('compare_component_sequence', []),

            # Hierarchical processing metadata
            "processing_mode": "hierarchical",
            "schema_transformer": schema_transformer,
            "total_metric_paths": len(flattened_df['metric_path'].unique()),
            "max_hierarchy_level": int(flattened_df['metric_level'].max()) if len(flattened_df) > 0 else 0,
            
            # Additional VTC metadata
            "current_penetration": vtc.get('current_penetration', 'unknown'),
            "run_id": vtc.get('run_id', f"ata_{datetime.now().strftime('%Y%m%d_%H%M%S')}"),
            
            # Phase 2: Combined penetration processing information
            "base_penetration": base_penetration,
            "base_penetration_is_combined": is_combined_penetration(base_penetration) if base_penetration else False,
            "current_penetration_is_combined": is_combined_penetration(current_penetration) if current_penetration else False,
            
            # Cached time window resolutions (from pre-bulk analysis)
            "_cached_time_window_resolutions": parameters.get('_cached_time_window_resolutions', {})
        }
        
        self.logger.info(
            f"Phase 3: Prepared hierarchical context - "
            f"{hierarchical_context['total_metric_paths']} paths, "
            f"max level {hierarchical_context['max_hierarchy_level']}"
        )
        
        return hierarchical_context

    def _extract_hierarchical_results(self, final_context: Dict[str, Any], vtc: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract and format results from hierarchical processing.
        
        Args:
            final_context: Final context from hierarchical pipeline execution
            vtc: Original VTC entry
            
        Returns:
            Schema-compliant result document with hierarchical parameters
        """
        from shared.ATA.ata_result_schema import ATAResultSchema
        
        self.logger.info("Phase 3: Extracting hierarchical results")
        
        # Extract analysis results (flattened metric paths with decisions)
        analysis_results = final_context.get("final_analysis_results", {})
        
        # Get the schema transformer for result reconstruction
        schema_transformer = final_context.get("schema_transformer")
        if not schema_transformer:
            raise ValueError("Schema transformer not found in hierarchical context")
        
        # Extract key data from context
        target_date = final_context.get("target_date")
        base_version = final_context.get("base_version")
        compare_version = final_context.get("compare_version")
        feature = final_context.get("feature")
        platform = final_context.get("platform")
        group = final_context.get("group")
        raw_hierarchical_docs = final_context.get("raw_hierarchical_docs", [])
        
        # Direct device count extraction from VTC entry
        base_total_count = vtc.get('base_total_device_count', 0)
        compare_total_count = vtc.get('compare_total_device_count', 0)
        
        self.logger.debug(f"Hierarchical VTC counts - Base: {base_total_count}, Compare: {compare_total_count}")
        
        # Build attributes
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc,
            base_total_count=base_total_count,
            compare_total_count=compare_total_count
        )
        
        # Handle analysis results format (similar to flat processing)
        if isinstance(analysis_results, dict) and 'parameters' in analysis_results:
            # Extract parameters from decision engine result
            params = analysis_results.get('parameters', {})
            # REMOVED: web_config parameter extraction - now handled by WebConfigWorkflowCoordinator
            # if isinstance(params, dict) and 'web_config' in params:
            #     web_config_params = params['web_config']
            #     if isinstance(web_config_params, dict) and 'marker_decisions' in web_config_params:
            #         analysis_parameters = web_config_params['marker_decisions']
            #         self.logger.debug(f"Extracted {len(analysis_parameters)} marker decisions from web_config parameters")
            #     else:
            #         analysis_parameters = []
            #         self.logger.warning("No marker_decisions found in web_config parameters")
            # For crashes, extract the marker_decisions list
            if isinstance(params, dict) and 'crashes' in params:
                crashes_params = params['crashes']
                if isinstance(crashes_params, dict) and 'marker_decisions' in crashes_params:
                    analysis_parameters = crashes_params['marker_decisions']
                    self.logger.debug(f"Extracted {len(analysis_parameters)} marker decisions from crashes parameters")
                else:
                    analysis_parameters = []
                    self.logger.warning("No marker_decisions found in crashes parameters")
            else:
                analysis_parameters = params
        else:
            analysis_parameters = analysis_results
        
        self.logger.info(f"Phase 3: Building hierarchical parameters from {len(analysis_parameters) if isinstance(analysis_parameters, list) else type(analysis_parameters)} analysis results")
        
        # DEBUG: Log what parameters we have
        if isinstance(analysis_parameters, list) and len(analysis_parameters) > 0:
            self.logger.info(f"DEBUG: Analysis parameters breakdown:")
            root_count = sum(1 for p in analysis_parameters if p.get('metric_level', 0) == 0)
            levelone_count = sum(1 for p in analysis_parameters if p.get('metric_level', 0) > 0)
            no_level_count = sum(1 for p in analysis_parameters if 'metric_level' not in p)
            self.logger.info(f"  Root parameters (level 0): {root_count}")
            self.logger.info(f"  Levelone parameters (level >0): {levelone_count}")
            self.logger.info(f"  Parameters without metric_level: {no_level_count}")
            
            # Log first few parameters
            for i, param in enumerate(analysis_parameters[:5]):
                level = param.get('metric_level', 'MISSING')
                self.logger.info(f"  [{i}] {param.get('marker', 'N/A')} (level: {level}, has_metric_level: {'metric_level' in param})")
        
        # Convert flattened results back to hierarchical structure
        try:
            # FIXED: Type checking and conversion for hierarchical processing
            # The build_hierarchical_parameters method expects a pandas DataFrame, not a list
            import pandas as pd
            
            if isinstance(analysis_parameters, list):
                # Convert list to DataFrame with expected columns
                if analysis_parameters:
                    self.logger.debug(f"Phase 3: Converting {len(analysis_parameters)} list results to DataFrame")
                    results_df = pd.DataFrame(analysis_parameters)
                else:
                    self.logger.warning("Phase 3: Empty analysis_parameters list, creating empty DataFrame")
                    results_df = pd.DataFrame()
            elif hasattr(analysis_parameters, 'empty'):
                # Already a DataFrame
                self.logger.debug(f"Phase 3: Using existing DataFrame with {len(analysis_parameters)} rows")
                results_df = analysis_parameters
            else:
                # Unexpected type
                self.logger.error(f"Phase 3: Unexpected analysis_parameters type: {type(analysis_parameters)}")
                raise TypeError(f"Expected list or DataFrame, got {type(analysis_parameters)}")
            
            # Log DataFrame info for debugging
            if len(results_df) > 0:
                self.logger.debug(f"Phase 3: DataFrame columns: {list(results_df.columns)}")
                self.logger.debug(f"Phase 3: DataFrame shape: {results_df.shape}")
            
            # Check if feature has hierarchical processing enabled
            hierarchical_settings = self.get_hierarchical_settings_for_feature(feature)
            
            # Feature flag for unified hierarchical processor
            # Always use unified processor for speed_test to fix duplicate issues
            use_unified_processor = os.environ.get('USE_UNIFIED_HIERARCHICAL', 'false').lower() == 'true' or feature == 'speed_test'
            
            if hierarchical_settings and hierarchical_settings.get('enabled', False) and isinstance(analysis_parameters, list) and analysis_parameters:
                if use_unified_processor:
                    # Use new unified processor
                    from shared.ATA.orchestration.hierarchical_processor import get_hierarchical_processor
                    
                    self.logger.info(f"Using unified hierarchical processor for {feature} feature (feature flag enabled)")
                    processor = get_hierarchical_processor(feature, logger=self.logger)
                    
                    # Convert list to DataFrame if needed
                    if isinstance(analysis_parameters, list):
                        df = pd.DataFrame(analysis_parameters)
                    else:
                        df = analysis_parameters
                    
                    # Reconstruct hierarchical structure using unified processor
                    # Get VTC from context
                    vtc_from_context = final_context.get('vtc_entry', {})
                    hierarchical_result = processor.reconstruct_hierarchical_result(
                        df, vtc_from_context, feature=feature
                    )
                    hierarchical_parameters = hierarchical_result.get('parameters', {})
                    self.logger.info(f"Unified hierarchical processor created {len(hierarchical_parameters)} root parameters")
                else:
                    # Fallback to legacy processor during migration
                    self.logger.info(f"Using legacy hierarchical processor for {feature} feature (feature flag disabled)")
                    # Will fall through to schema_transformer below
                    hierarchical_parameters = None  # Signal to use legacy path
            else:
                hierarchical_parameters = None  # No hierarchical processing needed
            
            # Use legacy schema_transformer if not using unified processor
            if hierarchical_parameters is None:
                # For other features, use schema_transformer
                # For hierarchical processing, we need to reconstruct the hierarchy
                # The results_df contains flattened metric paths with decisions
                self.logger.debug("🏗️ DEBUG: About to call schema_transformer.build_hierarchical_parameters")
                self.logger.debug(f"🏗️ DEBUG: schema_transformer type: {type(schema_transformer)}")
                self.logger.debug(f"🏗️ DEBUG: vtc keys: {list(vtc.keys())}")
                hierarchical_parameters = schema_transformer.build_hierarchical_parameters(
                    results_df=results_df,
                    vtc_entry=vtc
                )
                self.logger.info(f"Phase 3: Successfully built {len(hierarchical_parameters)} hierarchical parameters")
        except Exception as e:
            self.logger.error(f"Phase 3: Error building hierarchical parameters: {e}")
            self.logger.warning("Phase 3: Attempting hierarchical-to-flat fallback conversion")
            
            try:
                # Safe fallback: Convert hierarchical results to flat format first
                if isinstance(analysis_parameters, list):
                    # If it's already a list, try to use it directly
                    hierarchical_parameters = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
                    self.logger.info("Phase 3: Successfully used flat parameter building as fallback")
                else:
                    # If it's not a list, create minimal flat structure
                    self.logger.warning("Phase 3: Creating minimal flat structure as emergency fallback")
                    hierarchical_parameters = {}
                    
            except Exception as fallback_error:
                self.logger.error(f"Phase 3: Fallback parameter building also failed: {fallback_error}")
                # Emergency fallback: return empty parameters dict to prevent complete failure
                hierarchical_parameters = {}
                self.logger.warning("Phase 3: Using empty parameters as emergency fallback to prevent pipeline failure")
        
        # Get sample document for schema fields
        if raw_hierarchical_docs:
            sample_doc = raw_hierarchical_docs[0]
        else:
            # Fallback sample document structure
            sample_doc = {
                'created_date': target_date,
                'timestamp': int(target_date.timestamp() * 1000),
                'rdk_type': platform or 'unknown',
                'xconf_group': group or 'unknown',
                'tenant_id': 'unknown',
                'feature': feature or 'unknown',
                'metrics_date': target_date
            }
        
        # Create the final schema-compliant document
        result_document = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc=sample_doc,
            vtc_entry=vtc,
            attributes=attributes,
            parameters=hierarchical_parameters,
            analysis_date=target_date.strftime('%Y-%m-%d')
        )
        
        if result_document is None:
            self.logger.warning(
                "Phase 3: Skipping hierarchical result document due to empty parameters",
                extra={
                    "vtc_id": str(vtc.get('_id', 'unknown')),
                    "run_id": vtc.get('run_id'),
                    "feature": feature,
                },
            )
            return None

        # Don't add overall_decision - not in schema
        # The decision is already in each parameter's metrics
        
        # Validate the document
        is_valid, validation_errors = ATAResultSchema.validate_result_document(result_document)
        if not is_valid:
            raise ValueError(f"Hierarchical schema validation failed: {validation_errors}")
        
        self.logger.info("Phase 3: Successfully created hierarchical result document")
        return result_document

    def _extract_and_format_results(self, final_context: Dict[str, Any], vtc: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract and format the final results from pipeline context into schema-compliant document.
        Enhanced to handle both flat and hierarchical processing modes.

        Args:
            final_context: Final context returned from pipeline execution
            vtc: Original VTC entry

        Returns:
            Schema-compliant result document
        """
        from shared.ATA.ata_result_schema import ATAResultSchema
        
        result_document = None

        # Handle no_data case - create a "No Decision" result
        if final_context.get("_metadata", {}).get("processing_mode") == "no_data":
            self.logger.info("Creating 'No Decision' result for no_data case")
            feature = final_context.get("feature")
            target_date = final_context.get("target_date")
            
            # Build minimal attributes
            attributes = ATAResultSchema.build_attributes(
                vtc_entry=vtc,
                base_total_count=vtc.get('base_total_device_count', 0),
                compare_total_count=vtc.get('compare_total_device_count', 0)
            )
            
            # Create minimal sample document
            sample_doc = {
                'created_date': target_date,
                'timestamp': int(target_date.timestamp() * 1000),
                'rdk_type': final_context.get("platform") or 'unknown',
                'xconf_group': final_context.get("group") or 'unknown',
                'tenant_id': 'unknown',
                'feature': feature or 'unknown',
                'metrics_date': target_date
            }
            
            # Create result document with empty parameters but proper structure
            result_document = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc=sample_doc,
                vtc_entry=vtc,
                attributes=attributes,
                parameters={},  # Empty parameters
                analysis_date=target_date.strftime('%Y-%m-%d')
            )
            
            if result_document is None:
                self.logger.info(
                    "No-data result skipped because parameters were empty after schema filtering",
                    extra={
                        "vtc_id": str(vtc.get('_id', 'unknown')),
                        "run_id": vtc.get('run_id'),
                        "feature": feature,
                    },
                )
                return None

            # Override decision to "No Decision"
            result_document['decision'] = 'No Decision'
            
            # Add metadata explaining no data
            result_document['metadata'] = {
                'analysis_type': feature,
                'status': 'no_data',
                'message': final_context.get("no_data_reason", "No metrics data available"),
                'processing_mode': 'no_data'
            }
            
            return result_document
        
        # Phase 3: Check if this is hierarchical processing
        processing_mode = final_context.get("processing_mode", "flat")
        if processing_mode == "hierarchical":
            return self._extract_hierarchical_results(final_context, vtc)
        
        # Continue with flat processing (existing logic)

        # Extract results from final context
        analysis_results = final_context.get("final_analysis_results", {})
        metrics_result = final_context.get("metrics_result", {})
        
        # Extract feature for debugging
        feature = final_context.get("feature")
        
        
        # Handle DecisionEngine output format (dict with 'parameters' list)
        if isinstance(analysis_results, dict) and 'parameters' in analysis_results:
            # Extract the parameters list from DecisionEngine output
            analysis_parameters = analysis_results.get('parameters', [])
            
        else:
            # Use as-is if already in expected format
            analysis_parameters = analysis_results
            

        # Extract key data from context
        target_date = final_context.get("target_date")
        base_version = final_context.get("base_version")
        compare_version = final_context.get("compare_version")
        feature = final_context.get("feature")
        platform = final_context.get("platform")
        group = final_context.get("group")
        raw_data = final_context.get("raw_data")

        # Direct device count extraction from VTC entry
        base_total_count = vtc.get('base_total_device_count', 0)
        compare_total_count = vtc.get('compare_total_device_count', 0)
        
        # Log the direct extraction
        self.logger.debug(
            f"Direct VTC counts - Base: {base_total_count}, Compare: {compare_total_count}"
        )

        if base_total_count == 0 or compare_total_count == 0:
            self.logger.warning(
                f"⚠️  Missing device counts from VTC: base={base_total_count}, compare={compare_total_count}, "
                f"vtc_id='{vtc.get('_id', 'unknown')}', base_version='{base_version}', compare_version='{compare_version}'"
            )

        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc,
            base_total_count=base_total_count,
            compare_total_count=compare_total_count
        )

        # HIERARCHICAL FIX: Pre-processing reconstruction for speed_test
        # Apply BEFORE build_parameters() to avoid flattening by ATAResultSchema
        self.logger.debug(f"🔧 HIERARCHICAL_FIX_DEBUG: feature={feature}, analysis_parameters type={type(analysis_parameters)}, is_list={isinstance(analysis_parameters, list)}")
        
        if feature == 'speed_test' and isinstance(analysis_parameters, list):
            # Enhanced detection for hierarchical data - check multiple indicators
            # Fix: Check for any metric_path existence, not just nested paths with '/'
            has_metric_paths = any(p.get('metric_path', '') != '' for p in analysis_parameters)
            has_speedtest_markers = any(
                'speedtest' in str(p.get('marker', '')).lower() or
                '%' in str(p.get('marker', '')) or  # Performance ranges like "90%+"
                any(keyword in str(p.get('marker', '')).lower() for keyword in ['ipv4', 'ipv6', 'cbr', 'e6k', 'vcmts', 'xer10', 'download', 'upload'])
                for p in analysis_parameters
            )
            
            # Check context and metadata for hierarchical indicators
            hierarchical_metadata = final_context.get('hierarchical_metadata', {})
            has_hierarchy_flag = hierarchical_metadata.get('has_hierarchy', False)
            
            # Also check metadata from decision engine results
            if isinstance(analysis_results, dict):
                result_metadata = analysis_results.get('metadata', {})
                has_hierarchy_flag = has_hierarchy_flag or result_metadata.get('has_hierarchical_structure', False)
            
            # Debug information
            debug_sample = analysis_parameters[:3] if analysis_parameters else []
            self.logger.debug(f"🔧 HIERARCHICAL_FIX: Pre-processing check - has_metric_paths={has_metric_paths}, has_speedtest_markers={has_speedtest_markers}, has_hierarchy_flag={has_hierarchy_flag}")
            self.logger.debug(f"🔧 HIERARCHICAL_FIX: Sample parameters: {debug_sample}")
            
            # Trigger hierarchical reconstruction if ANY indicator is present
            should_reconstruct = has_metric_paths or has_speedtest_markers or has_hierarchy_flag
            
            # Feature flag for unified hierarchical processor
            # Always use unified processor for speed_test to fix duplicate issues
            use_unified_processor = os.environ.get('USE_UNIFIED_HIERARCHICAL', 'false').lower() == 'true' or feature == 'speed_test'
            
            if should_reconstruct and use_unified_processor:
                self.logger.debug("🔧 HIERARCHICAL_FIX: Applying pre-processing reconstruction for speed_test (unified processor enabled)")
                try:
                    # Import and use the unified hierarchical processor
                    from shared.ATA.orchestration.hierarchical_processor import get_hierarchical_processor
                    processor = get_hierarchical_processor('speed_test', logger=self.logger)
                    
                    # Convert list to DataFrame if needed
                    if isinstance(analysis_parameters, list):
                        df = pd.DataFrame(analysis_parameters)
                    else:
                        df = analysis_parameters
                    
                    # Reconstruct using unified processor
                    hierarchical_result = processor.reconstruct_hierarchical_result(
                        df, vtc, feature='speed_test'
                    )
                    hierarchical_params = hierarchical_result.get('parameters', {})
                    
                    if hierarchical_params:
                        self.logger.debug(f"🔧 HIERARCHICAL_FIX: Successfully reconstructed {len(hierarchical_params)} hierarchical parameters")
                        # Skip ATAResultSchema.build_parameters() and use our hierarchical structure directly
                        parameters_obj = hierarchical_params
                        self.logger.debug(f"🔧 HIERARCHICAL_FIX: Using reconstructed hierarchical parameters, skipping build_parameters()")
                    else:
                        self.logger.warning("🔧 HIERARCHICAL_FIX: Reconstruction returned empty, falling back to build_parameters()")
                        parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
                except Exception as recon_e:
                    self.logger.error(f"🔧 HIERARCHICAL_FIX: Reconstruction failed: {recon_e}")
                    import traceback
                    self.logger.error(f"🔧 HIERARCHICAL_FIX: Traceback: {traceback.format_exc()}")
                    # Fall back to standard processing
                    parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
            elif should_reconstruct and not use_unified_processor:
                # Feature flag is off, use legacy hierarchical reconstruction
                self.logger.debug("🔧 HIERARCHICAL_FIX: Legacy hierarchical processing (unified processor disabled)")
                parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
            else:
                self.logger.debug("🔧 HIERARCHICAL_FIX: No hierarchical indicators found (metric_paths/speedtest_markers/hierarchy_flag), using standard build_parameters()")
                parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
        # REMOVED: web_config hierarchical support - now handled by WebConfigWorkflowCoordinator
        # elif feature == 'web_config' and isinstance(analysis_parameters, list):
        #     [web_config hierarchical reconstruction code removed - see WebConfigWorkflowCoordinator]
        elif feature == 'app_error' and isinstance(analysis_parameters, list):
            # App Error hierarchical support
            self.logger.info("🧩 APP_ERROR: Detected app_error feature, checking for hierarchical structure")
            
            # Check for hierarchical indicators
            has_metric_paths = any(p.get('metric_path', '') != '' for p in analysis_parameters)
            has_hierarchy_levels = any(p.get('hierarchy_level', 0) > 0 for p in analysis_parameters)
            
            # Check metadata for hierarchical indicators
            hierarchical_metadata = final_context.get('hierarchical_metadata', {})
            has_hierarchy_flag = hierarchical_metadata.get('has_hierarchy', False)
            
            # Also check metadata from decision engine results
            if isinstance(analysis_results, dict):
                result_metadata = analysis_results.get('metadata', {})
                has_hierarchy_flag = has_hierarchy_flag or result_metadata.get('has_hierarchical_structure', False)
            
            should_reconstruct = has_metric_paths or has_hierarchy_levels or has_hierarchy_flag
            
            self.logger.debug(
                f"🧩 APP_ERROR_CHECK: has_metric_paths={has_metric_paths}, "
                f"has_hierarchy_levels={has_hierarchy_levels}, has_hierarchy_flag={has_hierarchy_flag}, "
                f"should_reconstruct={should_reconstruct}"
            )
            
            if should_reconstruct:
                self.logger.info("🧩 APP_ERROR: Applying hierarchical reconstruction")
                try:
                    # Import and use the app_error hierarchical reconstructor
                    from shared.ATA.business_logic.app_errors.hierarchical_reconstructor import AppErrorHierarchicalReconstructor
                    reconstructor = AppErrorHierarchicalReconstructor(self.logger)
                    
                    # Reconstruct using app_error-specific logic
                    hierarchical_params = reconstructor.reconstruct_from_flat_parameters(analysis_parameters)
                    
                    if hierarchical_params:
                        self.logger.info(f"🧩 APP_ERROR: Successfully reconstructed {len(hierarchical_params)} hierarchical parameters")
                        # Skip ATAResultSchema.build_parameters() and use our hierarchical structure directly
                        parameters_obj = hierarchical_params
                        self.logger.debug("🧩 APP_ERROR: Using reconstructed hierarchical parameters, skipping build_parameters()")
                    else:
                        self.logger.warning("🧩 APP_ERROR: Reconstruction returned empty, falling back to build_parameters()")
                        parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
                except Exception as recon_e:
                    self.logger.error(f"🧩 APP_ERROR: Reconstruction failed: {recon_e}")
                    import traceback
                    self.logger.error(traceback.format_exc())
                    # Fallback to standard processing
                    parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
            else:
                # Standard flat processing
                parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
        elif feature == 'crashes' and isinstance(analysis_parameters, list):
            # CRITICAL FIX: Crashes hierarchical support
            # Check for hierarchical indicators
            has_metric_paths = any(p.get('metric_path', '') != '' for p in analysis_parameters)
            has_crashes_markers = any(
                'webconfig' in str(p.get('marker', '')).lower() or
                'crash' in str(p.get('marker', '')).lower() or
                'bluetoothd' in str(p.get('marker', '')).lower() or
                'wpewebprocess' in str(p.get('marker', '')).lower() or
                p.get('hierarchy_level', 0) > 0
                for p in analysis_parameters
            )
            
            # Check metadata for hierarchical indicators
            hierarchical_metadata = final_context.get('hierarchical_metadata', {})
            has_hierarchy_flag = hierarchical_metadata.get('has_hierarchy', False)
            
            # Also check metadata from decision engine results
            if isinstance(analysis_results, dict):
                result_metadata = analysis_results.get('metadata', {})
                has_hierarchy_flag = has_hierarchy_flag or result_metadata.get('has_hierarchical_structure', False)
            
            should_reconstruct = has_metric_paths or has_crashes_markers or has_hierarchy_flag
            
            self.logger.debug(f"🔧 CRASHES_HIERARCHICAL_CHECK: has_metric_paths={has_metric_paths}, has_crashes_markers={has_crashes_markers}, has_hierarchy_flag={has_hierarchy_flag}, should_reconstruct={should_reconstruct}")
            
            if should_reconstruct:
                self.logger.debug("🔧 HIERARCHICAL_FIX: Applying pre-processing reconstruction for crashes")
                try:
                    # Import and use the crashes hierarchical reconstructor
                    from shared.ATA.business_logic.crashes.hierarchical_reconstructor import CrashesHierarchicalReconstructor
                    reconstructor = CrashesHierarchicalReconstructor(self.logger)
                    
                    # Reconstruct using crashes-specific logic
                    hierarchical_params = reconstructor.reconstruct_from_flat_parameters(analysis_parameters)
                    
                    if hierarchical_params:
                        self.logger.debug(f"🔧 HIERARCHICAL_FIX: Successfully reconstructed {len(hierarchical_params)} hierarchical crashes parameters")
                        # Skip ATAResultSchema.build_parameters() and use our hierarchical structure directly
                        parameters_obj = hierarchical_params
                        self.logger.debug(f"🔧 HIERARCHICAL_FIX: Using reconstructed hierarchical parameters for crashes, skipping build_parameters()")
                    else:
                        self.logger.warning("🔧 HIERARCHICAL_FIX: Crashes reconstruction returned empty, falling back to build_parameters()")
                        parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
                except Exception as recon_e:
                    self.logger.error(f"🔧 HIERARCHICAL_FIX: Crashes reconstruction failed: {recon_e}")
                    import traceback
                    self.logger.error(f"🔧 HIERARCHICAL_FIX: Traceback: {traceback.format_exc()}")
                    # Fall back to standard processing
                    parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
            else:
                self.logger.debug("🔧 HIERARCHICAL_FIX: No hierarchical indicators found for crashes, using standard build_parameters()")
                parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)
        else:
            # Standard processing for other features (including subprocess)
            self.logger.debug(f"🔧 HIERARCHICAL_FIX: Not speed_test/crashes or not list, using standard build_parameters() - feature={feature}, type={type(analysis_parameters)}")


            parameters_obj = ATAResultSchema.build_parameters(analysis_parameters, feature_name=feature)

        # FIX FOR SPEED_TEST MIXED LEVELS: Apply reordering specifically for speed_test
        # This applies AFTER parameters_obj is built by ANY of the above paths
        self.logger.info(f"🔄 SPEED_TEST FIX DEBUG: feature='{feature}', type(parameters_obj)={type(parameters_obj)}")
        if feature == 'speed_test' and isinstance(parameters_obj, dict):
            self.logger.info("🔄 SPEED_TEST FIX: Checking for mixed hierarchical levels")

            # Check if any parameter has mixed levels (levelthree before leveltwo)
            has_mixed = False
            for param_name, param_data in parameters_obj.items():
                if isinstance(param_data, dict) and 'levelone' in param_data:
                    for level1_item in param_data.get('levelone', []):
                        if isinstance(level1_item, dict) and 'levelthree' in level1_item:
                            # Found levelthree directly under levelone (mixed!)
                            has_mixed = True
                            self.logger.info(f"🔄 SPEED_TEST FIX: Found mixed levels in parameter '{param_name}'")
                            break
                    if has_mixed:
                        break

            if has_mixed:
                self.logger.info("🔄 SPEED_TEST FIX: Applying semantic reordering to fix mixed levels")
                try:
                    from shared.ATA.schema.hierarchy_builder import HierarchyBuilder
                    hierarchy_builder = HierarchyBuilder(feature='speed_test')

                    # Apply reordering to fix the mixed levels
                    parameters_obj = hierarchy_builder.reorder_mixed_levels(parameters_obj)
                    self.logger.info("🔄 SPEED_TEST FIX: Successfully reordered mixed levels for speed_test")
                except Exception as reorder_e:
                    self.logger.error(f"🔄 SPEED_TEST FIX: Failed to reorder mixed levels: {reorder_e}")
            else:
                self.logger.debug("🔄 SPEED_TEST FIX: No mixed levels detected, keeping original structure")

        # Pass the analysis_results directly to build_parameters
        # The DecisionEngine in the pipeline has already calculated the decisions
        self.logger.debug(f"🏗️ CALLING_BUILD_PARAMS: analysis_results type={type(analysis_results)}")
        try:
            self.logger.debug(f"🏗️ BUILD_PARAMS_SUCCESS: returned {len(parameters_obj)} parameters")

        except Exception as e:
            self.logger.error(f"🏗️ BUILD_PARAMS_ERROR: {e}")
            import traceback
            self.logger.error(f"🏗️ BUILD_PARAMS_TRACEBACK: {traceback.format_exc()}")
            parameters_obj = {}

        # Get sample document for schema fields
        if isinstance(raw_data, pd.DataFrame) and not raw_data.empty:
            sample_doc = raw_data.iloc[0].to_dict()
        else:
            # Fallback sample document structure
            sample_doc = {
                'created_date': target_date,  # Keep as datetime object for BSON date compliance
                'timestamp': int(target_date.timestamp() * 1000),
                'rdk_type': platform or 'unknown',
                'xconf_group': group or 'unknown',
                'tenant_id': 'unknown',
                'feature': feature or 'unknown',
                'metrics_date': target_date  # Keep as datetime object for BSON date compliance
            }

        # Create the final schema-compliant document
        result_document = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc=sample_doc,
            vtc_entry=vtc,
            attributes=attributes,
            parameters=parameters_obj,
            analysis_date=target_date.strftime('%Y-%m-%d')
        )

        if result_document is None:
            self.logger.warning(
                "Skipping result document due to empty parameters after schema filtering",
                extra={
                    "vtc_id": str(vtc.get('_id', 'unknown')),
                    "run_id": vtc.get('run_id'),
                    "feature": feature,
                },
            )
            return None

        # Don't add overall_decision - not in schema
        # The decision is already in each parameter's metrics

        # Validate the document
        is_valid, validation_errors = ATAResultSchema.validate_result_document(result_document)
        if not is_valid:
            raise ValueError(f"Schema validation failed: {validation_errors}")

        return result_document

    def _process_single_vtc_entry(self, vtc: Dict[str, Any], parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process a single VTC entry using the configuration-driven pipeline architecture.
        Returns schema-compliant result document (with error key if failed).
        """
        try:
            # Comprehensive logging at entry
            vtc_id = vtc.get('_id', 'unknown')
            self.logger.debug(
                f"[SUBPROCESS DEBUG] Entering _process_single_vtc_entry for VTC {vtc_id}"
            )

            # Track Gate Wise Comparison VTCs for analytics
            comparison_type = vtc.get('comparison_type')
            if comparison_type and comparison_type.strip().lower() == 'gate wise comparison':
                self.summary.add_gate_wise_comparison_vtc()
                self.logger.debug(
                    f"[GATE_WISE_ANALYTICS] Found Gate Wise Comparison VTC: "
                    f"ID={vtc_id}, base_penetration='{vtc.get('base_penetration')}', "
                    f"current_penetration='{vtc.get('current_penetration')}'"
                )
            
            # Defensive check: ensure parameters is a dictionary
            if not isinstance(parameters, dict):
                self.logger.error(
                    f"CRITICAL: parameters is not a dictionary! "
                    f"Type: {type(parameters)}, Value: {parameters}, "
                    f"VTC ID: {vtc_id}"
                )
                # Create minimal parameters dict to allow processing to continue
                parameters = {
                    'feature': 'legacy',
                    'platform': vtc.get('platform'),
                    'partner': vtc.get('partner'),
                    'bulk_daily_metrics': None
                }
                self.logger.warning(
                    f"Created minimal parameters dict to continue processing. "
                    f"This indicates a bug in the calling code."
                )
            
            # Log parameters content with bulk_daily_metrics info
            self.logger.debug(
                f"[SUBPROCESS DEBUG] Parameters type: {type(parameters)}, "
                f"Keys: {list(parameters.keys()) if isinstance(parameters, dict) else 'N/A'}, "
                f"Has 'feature' key: {'feature' in parameters if isinstance(parameters, dict) else False}, "
                f"Has 'bulk_daily_metrics' key: {'bulk_daily_metrics' in parameters if isinstance(parameters, dict) else False}"
            )

            # Debug bulk_daily_metrics specifically
            if isinstance(parameters, dict) and 'bulk_daily_metrics' in parameters:
                bulk_data = parameters['bulk_daily_metrics']
                if bulk_data is None:
                    self.logger.warning(f"[SUBPROCESS DEBUG] bulk_daily_metrics is None in parameters for VTC {vtc_id}")
                elif isinstance(bulk_data, pd.DataFrame):
                    self.logger.debug(f"[SUBPROCESS DEBUG] bulk_daily_metrics is DataFrame with shape {bulk_data.shape}")
                elif isinstance(bulk_data, list):
                    self.logger.debug(f"[SUBPROCESS DEBUG] bulk_daily_metrics is list with {len(bulk_data)} items")
                else:
                    self.logger.warning(f"[SUBPROCESS DEBUG] bulk_daily_metrics has unexpected type: {type(bulk_data)}")
            else:
                self.logger.warning(f"[SUBPROCESS DEBUG] bulk_daily_metrics key missing from parameters for VTC {vtc_id}")
            
            # If feature is in parameters, log its value
            if isinstance(parameters, dict) and 'feature' in parameters:
                self.logger.debug(f"[SUBPROCESS DEBUG] Feature value: {parameters['feature']}")
            else:
                self.logger.warning(f"[SUBPROCESS DEBUG] 'feature' key is missing from parameters!")
            
            # Extract feature for configuration loading
            feature = parameters.get('feature', 'legacy')
            feature_marker = (
                parameters.get('feature_normalized')
                or (feature.lower().replace('-', '_').replace(' ', '_') if isinstance(feature, str) else 'unknown')
            )

            # Set VTC context for all subsequent logs (auto-injects run_id, feature, etc.)
            set_vtc_context(vtc, feature)

            if feature_marker == 'pa_events':
                raise ValueError(
                    "PaEvents must be processed via PaEventsWorkflowCoordinator; legacy "
                    "WorkflowCoordinator routing is disabled for this feature."
                )

            # Validate required fields early
            base_version = vtc.get('base_version')
            compare_version = vtc.get('compare_version')
            partner = vtc.get('partner') or parameters.get('partner')
            compare_date = vtc.get('compare_date')

            if not all([base_version, compare_version, partner, compare_date]):
                clear_vtc_context()
                return {'error': 'Missing required VTC fields', 'vtc': vtc}

            # 1. Load pipeline configuration with fallback
            pipeline_config = self._load_pipeline_configuration(feature)

            # 2. Prepare initial context
            initial_context = self._prepare_initial_context(vtc, parameters, pipeline_config)
            
            # Check if preparation returned an error (following working version pattern)
            if isinstance(initial_context, dict) and 'error' in initial_context:
                clear_vtc_context()
                return initial_context  # Return error immediately, don't run pipeline

            # 3. Register logger service for this VTC processing
            if not self.service_registry.has_service("logger"):
                self.service_registry.register_service("logger", self.logger)

            # 4. Instantiate and run PipelineEngine
            pipeline_engine = PipelineEngine(
                config=pipeline_config,
                service_registry=self.service_registry,
                logger=self.logger
            )


            # 5. Execute the pipeline
            final_context = pipeline_engine.run_pipeline(initial_context)

            # 6. Extract and format results
            result_document = self._extract_and_format_results(final_context, vtc)

            if result_document is None:
                self.summary.add_vtc_processing(
                    vtc_id=str(vtc.get('_id', 'unknown')),
                    success=True,
                    has_data=False,
                    error=None,
                )
                self.logger.info(
                    "VTC processing completed with no data after schema filtering; skipping result document",
                    extra={
                        "vtc_id": str(vtc.get('_id', 'unknown')),
                        "run_id": vtc.get('run_id'),
                        "feature": parameters.get('feature'),
                    },
                )
                return None

            # Track successful VTC processing in summary
            self.summary.add_vtc_processing(
                vtc_id=str(vtc.get('_id', 'unknown')),
                success=True,
                has_data=True,
                error=None
            )

            clear_vtc_context()
            return result_document

        except Exception as e:
            # Track failed VTC processing in summary
            vtc_id = str(vtc.get('_id', 'unknown'))
            self.summary.add_vtc_processing(
                vtc_id=vtc_id,
                success=False,
                has_data=False,
                error=str(e)
            )
            
            # Enhanced error logging for debugging
            self.logger.error(f"Error processing VTC entry {vtc.get('id') or vtc.get('_id')}: {str(e)}")
            self.logger.error(f"Error type: {type(e).__name__}")
            
            # Log parameters state at time of error
            if 'parameters' in locals():
                self.logger.error(
                    f"Parameters at error time - Type: {type(parameters)}, "
                    f"Is dict: {isinstance(parameters, dict)}, "
                    f"Keys: {list(parameters.keys()) if isinstance(parameters, dict) else 'N/A'}"
                )
                if isinstance(parameters, dict):
                    # Create a summary instead of logging massive bulk_daily_metrics
                    param_summary = {}
                    for key, value in parameters.items():
                        if key == 'bulk_daily_metrics':
                            if isinstance(value, list):
                                param_summary[key] = f"<list with {len(value)} documents>"
                            else:
                                param_summary[key] = f"<{type(value).__name__}>"
                        elif isinstance(value, (list, dict)) and len(str(value)) > 200:
                            # Truncate large values
                            param_summary[key] = f"<{type(value).__name__} - size: {len(value)}>"
                        else:
                            param_summary[key] = value
                    self.logger.error(f"Parameters summary: {param_summary}")
            
            # Full stack trace
            import traceback
            self.logger.error(f"Full stack trace:\n{traceback.format_exc()}")

            clear_vtc_context()
            return {'error': str(e), 'vtc': vtc}

    def track_workflow_state(self, context: AnalysisContext, state_update: Dict[str, Any]):
        """
        Update workflow state in the context (for progress tracking, etc.)
        """
        context.state.update(state_update)
        # Optionally persist state to DB or external tracker

    def handle_errors(self, errors: List[Dict[str, Any]], context: Optional[AnalysisContext] = None):
        """
        Handle errors from VTC processing. Log, aggregate, and optionally notify.
        """
        for err in errors:
            self.logger.error(f"ATA Orchestration Error: {err}")
        # Optionally aggregate and persist errors
        if context is not None:
            context.errors.extend(errors)
        # Optionally trigger notifications
        # self.send_notifications(errors)

    def send_notifications(self, errors: Optional[List[Dict[str, Any]]] = None, context: Optional[AnalysisContext] = None):
        """
        Stub for notification logic (email, Slack, etc.)
        """
        # Placeholder: integrate with NotificationManager or external service

    def run_workflow(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """
        Main entry point: orchestrate the full ATA analysis workflow.
        Enhanced to aggregate and log all parameter/data validation errors.
        """
        context = AnalysisContext(parameters={}, vtc_entries=[])
        context.start_time = datetime.now(timezone.utc)
        errors = []
        run_ids: List[str] = []
        try:
            # 1. Extract and validate parameters
            try:
                params = self.extract_and_validate_parameters(event)
                context.parameters = params
            except Exception as param_exc:
                error_msg = f"Parameter extraction/validation error: {str(param_exc)}"
                self.logger.error(error_msg)
                errors.append({'error': error_msg, 'type': 'parameter', 'details': str(param_exc)})
                context.end_time = datetime.now(timezone.utc)
                return {
                    'status': 'error',  # changed from 'failure' to 'error' for test compatibility
                    'errors': errors,
                    'start_time': context.start_time.isoformat(),
                    'end_time': context.end_time.isoformat()
                }
            # 2. Fetch VTC entries using correct data layer logic
            try:
                vtc_entries = self.data_fetcher.fetch_vtc_entries(
                    platform=params.get('platform'),
                    partner=params.get('partner'),
                    feature=params.get('feature'),
                    compare_date=params.get('compare_date'),
                    penetration=params.get('penetration'),
                    group=params.get('group')  # Keep for backward compatibility
                )
                context.vtc_entries = vtc_entries

                run_ids = [
                    str(entry.get('run_id')) if entry.get('run_id') is not None
                    else str(entry.get('_id', 'unknown'))
                    for entry in vtc_entries
                    if isinstance(entry, dict)
                ]
                params['run_ids'] = run_ids

                if run_ids:
                    self.logger.info(
                        "VTC entries fetched",
                        extra={
                            "run_ids": run_ids,
                            "run_id_count": len(run_ids),
                            "feature": params.get('feature'),
                        },
                    )
            except Exception as vtc_exc:
                error_msg = f"VTC entry fetch error: {str(vtc_exc)}"
                self.logger.error(error_msg)
                errors.append({'error': error_msg, 'type': 'vtc_fetch', 'details': str(vtc_exc)})
                context.end_time = datetime.now(timezone.utc)
                return {
                    'status': 'failure',
                    'errors': errors,
                    'start_time': context.start_time.isoformat(),
                    'end_time': context.end_time.isoformat()
                }
            # 3. Process VTC entries
            raw_feature = params.get('feature', 'unknown')

            if isinstance(raw_feature, str):
                feature_token = raw_feature.strip()
            elif isinstance(raw_feature, (list, tuple, set)):
                feature_token = next((str(item).strip() for item in raw_feature if item), 'unknown')
            elif raw_feature is None:
                feature_token = 'unknown'
            else:
                feature_token = str(raw_feature).strip()

            feature_normalized = feature_token.lower().replace('-', '_').replace(' ', '_')
            if feature_normalized in {'dataloadaverage', 'data_loadaverage', 'data-load-average'}:
                feature_normalized = 'data_load_average'
            elif feature_normalized in {'paevents', 'paeventsfeature', 'paeventsworkflow', 'paevents_coordinator'}:
                feature_normalized = 'pa_events'

            params['feature_raw'] = feature_token
            params['feature_normalized'] = feature_normalized

            if feature_normalized and feature_normalized != 'unknown':
                feature = feature_normalized
            else:
                feature = feature_token

            params['feature'] = feature
            run_ids = params.get('run_ids', [])
            run_id_extra = {"run_ids": run_ids, "run_id_count": len(run_ids)} if run_ids else None
            
            # Use dedicated coordinators for features that require data separation
            if feature_normalized == 'crashes':
                self.logger.info("CRASHES: Using dedicated CrashesWorkflowCoordinator", extra=run_id_extra)
                try:
                    from shared.ATA.orchestration.coordinators.crashes_workflow_coordinator import CrashesWorkflowCoordinator
                    crashes_coordinator = CrashesWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    results = crashes_coordinator.process_vtc_entries(vtc_entries, params)
                    vtc_errors = []
                except Exception as proc_exc:
                    error_msg = f"Crashes coordinator processing error: {str(proc_exc)}"
                    self.logger.error(error_msg)
                    errors.append({'error': error_msg, 'type': 'vtc_processing', 'details': str(proc_exc)})
                    results = []
                    vtc_errors = []
            elif feature_normalized == 'all_issues_error_compare':
                self.logger.info(
                    "ALL_ISSUES: Using dedicated AllIssuesErrorCompareWorkflowCoordinator for data separation",
                    extra=run_id_extra,
                )
                try:
                    from shared.ATA.orchestration.coordinators.all_issues_error_compare_workflow_coordinator import AllIssuesErrorCompareWorkflowCoordinator
                    all_issues_coordinator = AllIssuesErrorCompareWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    results = all_issues_coordinator.process_vtc_entries(vtc_entries, params)
                    vtc_errors = []
                except Exception as proc_exc:
                    error_msg = f"All Issues coordinator processing error: {str(proc_exc)}"
                    self.logger.error(error_msg)
                    errors.append({'error': error_msg, 'type': 'vtc_processing', 'details': str(proc_exc)})
                    results = []
                    vtc_errors = []
            elif feature_normalized == 'performance_metrics':
                self.logger.info(
                    "PERFORMANCE_METRICS: Using dedicated PerformanceMetricsWorkflowCoordinator",
                    extra=run_id_extra,
                )
                try:
                    from shared.ATA.orchestration.coordinators.performance_metrics_workflow_coordinator import PerformanceMetricsWorkflowCoordinator

                    perf_coordinator = PerformanceMetricsWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry,
                        workflow_coordinator=self,
                    )
                    results = perf_coordinator.process_vtc_entries(vtc_entries, params)
                    vtc_errors = []
                except Exception as proc_exc:
                    error_msg = f"Performance Metrics coordinator processing error: {str(proc_exc)}"
                    self.logger.error(error_msg)
                    errors.append({'error': error_msg, 'type': 'vtc_processing', 'details': str(proc_exc)})
                    results = []
                    vtc_errors = []
            elif feature_normalized == 'unscheduled_reboots':
                self.logger.info(
                    "UNSCHEDULED_REBOOTS: Using dedicated UnscheduledRebootsWorkflowCoordinator for data separation",
                    extra=run_id_extra,
                )
                try:
                    from shared.ATA.orchestration.coordinators.unscheduled_reboots_workflow_coordinator import UnscheduledRebootsWorkflowCoordinator
                    unscheduled_reboots_coordinator = UnscheduledRebootsWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    results = unscheduled_reboots_coordinator.process_vtc_entries(vtc_entries, params)
                    vtc_errors = []
                except Exception as proc_exc:
                    error_msg = f"Unscheduled Reboots coordinator processing error: {str(proc_exc)}"
                    self.logger.error(error_msg)
                    errors.append({'error': error_msg, 'type': 'vtc_processing', 'details': str(proc_exc)})
                    results = []
                    vtc_errors = []
            elif feature_normalized == 'post_tune_success_rate':
                self.logger.info(
                    "POST_TUNE_SUCCESS_RATE: Using dedicated PostTuneSuccessRateWorkflowCoordinator for data separation",
                    extra=run_id_extra,
                )
                try:
                    from shared.ATA.orchestration.coordinators.post_tune_success_rate_workflow_coordinator import PostTuneSuccessRateWorkflowCoordinator
                    post_tune_coordinator = PostTuneSuccessRateWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    results = post_tune_coordinator.process_vtc_entries(vtc_entries, params)
                    vtc_errors = []
                except Exception as proc_exc:
                    error_msg = f"Post Tune Success Rate coordinator processing error: {str(proc_exc)}"
                    self.logger.error(error_msg)
                    errors.append({'error': error_msg, 'type': 'vtc_processing', 'details': str(proc_exc)})
                    results = []
                    vtc_errors = []
            elif feature_normalized == 'data_load_average':
                self.logger.info(
                    "DATA_LOAD_AVERAGE: Using dedicated DataLoadAverageWorkflowCoordinator to preserve penetration context",
                    extra=run_id_extra,
                )
                try:
                    from shared.ATA.orchestration.coordinators.data_load_average_workflow_coordinator import (
                        DataLoadAverageWorkflowCoordinator,
                    )

                    data_load_average_coordinator = DataLoadAverageWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry,
                    )
                    results = data_load_average_coordinator.process_vtc_entries(vtc_entries, params)
                    vtc_errors = []
                except Exception as proc_exc:
                    error_msg = f"Data Load Average coordinator processing error: {str(proc_exc)}"
                    self.logger.error(error_msg)
                    errors.append({'error': error_msg, 'type': 'vtc_processing', 'details': str(proc_exc)})
                    results = []
                    vtc_errors = []
            elif feature_normalized == 'pa_events':
                self.logger.info(
                    "PA_EVENTS: Using dedicated PaEventsWorkflowCoordinator for strict penetration filtering",
                    extra=run_id_extra,
                )
                try:
                    from shared.ATA.orchestration.coordinators.pa_events_workflow_coordinator import (
                        PaEventsWorkflowCoordinator,
                    )

                    pa_events_coordinator = PaEventsWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry,
                    )
                    results = pa_events_coordinator.process_vtc_entries(vtc_entries, params)
                    vtc_errors = []
                except Exception as proc_exc:
                    error_msg = f"PA Events coordinator processing error: {str(proc_exc)}"
                    self.logger.error(error_msg)
                    errors.append({'error': error_msg, 'type': 'vtc_processing', 'details': str(proc_exc)})
                    results = []
                    vtc_errors = []
            else:
                # Traditional in-process parallel execution
                self.logger.info(
                    f"Using traditional in-process parallel execution for feature: {feature}",
                    extra=run_id_extra,
                )
                try:
                    results, vtc_errors = asyncio.run(self.process_vtc_entries(vtc_entries, params, context))
                    errors.extend(vtc_errors)
                except Exception as proc_exc:
                    error_msg = f"VTC processing error: {str(proc_exc)}"
                    self.logger.error(error_msg)
                    errors.append({'error': error_msg, 'type': 'vtc_processing', 'details': str(proc_exc)})
                    results = []
            # 4. Store results
            try:
                storage_stats = self.store_results(results)
            except Exception as store_exc:
                error_msg = f"Result storage error: {str(store_exc)}"
                self.logger.error(error_msg)
                errors.append({'error': error_msg, 'type': 'storage', 'details': str(store_exc)})
                storage_stats = None
            # 5. Export to S3 (optional)
            try:
                self.export_results_to_s3(results, params)
            except Exception as s3_exc:
                error_msg = f"S3 export error: {str(s3_exc)}"
                self.logger.error(error_msg)
                errors.append({'error': error_msg, 'type': 's3_export', 'details': str(s3_exc)})
            # 6. Track workflow state
            self.track_workflow_state(context, {'status': 'completed', 'result_count': len(results), 'error_count': len(errors)})
            # 7. Handle errors
            if errors:
                self.handle_errors(errors, context)
            # 8. Send notifications (stub)
            if errors:
                self.send_notifications(errors, context)
            context.end_time = datetime.now(timezone.utc)
            
            # Generate comprehensive workflow summary log
            final_summary = self.summary.get_summary_dict()
            if run_ids:
                final_summary["run_ids"] = run_ids
            final_summary.update({
                'workflow_execution': {
                    'duration_seconds': (context.end_time - context.start_time).total_seconds(),
                    'start_time': context.start_time.isoformat(),
                    'end_time': context.end_time.isoformat(),
                    'final_status': 'success' if not errors else 'partial_success'
                }
            })
            
            # Log comprehensive workflow summary (always logged at INFO level)
            # Extract VTC metrics as top-level OTEL attributes for ES/Grafana queries
            from src.utils.logger import logger, log_operation
            workflow_stats = final_summary.get("workflow_statistics", {})
            log_operation(
                "🎯 ATA WORKFLOW EXECUTION SUMMARY",
                details=final_summary,
                status="info",
                # Top-level attributes for ES/Grafana queries (only emit mapped fields)
                total_vtc_entries=workflow_stats.get("total_vtc_entries", 0)
            )
            
            return {
                'status': 'success' if not errors else 'partial_success',
                'results': results,
                'errors': errors,
                'storage_stats': storage_stats,
                'start_time': context.start_time.isoformat(),
                'end_time': context.end_time.isoformat(),
                'metrics': {
                    'duration_seconds': (context.end_time - context.start_time).total_seconds(),
                    'result_count': len(results),
                    'error_count': len(errors)
                }
            }
        except Exception as e:
            self.logger.exception("ATA Orchestration workflow failed")
            context.end_time = datetime.now(timezone.utc)
            errors.append({'error': str(e), 'type': 'unknown'})
            
            # Generate summary even for failed workflows
            final_summary = self.summary.get_summary_dict()
            if run_ids:
                final_summary["run_ids"] = run_ids
            final_summary.update({
                'workflow_execution': {
                    'duration_seconds': (context.end_time - context.start_time).total_seconds(),
                    'start_time': context.start_time.isoformat(),
                    'end_time': context.end_time.isoformat(),
                    'final_status': 'failure'
                }
            })
            
            # Log comprehensive workflow summary for failed workflows too
            # Extract VTC metrics as top-level OTEL attributes for ES/Grafana queries
            from src.utils.logger import logger, log_operation
            workflow_stats = final_summary.get("workflow_statistics", {})
            log_operation(
                "🎯 ATA WORKFLOW EXECUTION SUMMARY",
                details=final_summary,
                status="error",
                # Top-level attributes for ES/Grafana queries (only emit mapped fields)
                total_vtc_entries=workflow_stats.get("total_vtc_entries", 0)
            )
            
            return {
                'status': 'failure',
                'errors': errors,
                'start_time': context.start_time.isoformat(),
                'end_time': context.end_time.isoformat()
            }

    def _apply_decision_engine_to_parameters(self, parameters_dict: Dict[str, Any], 
                                           pipeline_parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Apply DecisionEngine to calculate actual decisions for all parameters.
        
        This fixes the critical issue where DecisionEngine was never called,
        causing all decisions to default to "Go" from the schema.
        
        Args:
            parameters_dict: Raw parameters with default decisions
            pipeline_parameters: Pipeline configuration parameters
            
        Returns:
            Updated parameters with calculated decisions
        """
        self.logger.debug("🔧 DECISION_ENGINE_FIX: Applying DecisionEngine to calculate actual decisions")
        
        # Debug: Check the structure of parameters_dict
        self.logger.debug(f"Parameters dict type: {type(parameters_dict)}")
        self.logger.debug(f"Parameters dict content: {parameters_dict}")
        
        def _assign_parameter_name(entry: Dict[str, Any], fallback: str = "") -> None:
            """Ensure a parameter node carries a non-empty name, using sensible fallbacks."""
            if not isinstance(entry, dict):
                return

            candidates: List[str] = []
            value = entry.get('parameter')
            if isinstance(value, str):
                candidates.append(value)
            if fallback:
                candidates.append(fallback)
            for key in ('marker', 'crash_signature', 'code'):
                candidate = entry.get(key)
                if isinstance(candidate, str):
                    candidates.append(candidate)
            metric_path = entry.get('metric_path')
            if isinstance(metric_path, str) and metric_path:
                candidates.append(metric_path.split('/')[-1])

            for candidate in candidates:
                if isinstance(candidate, str) and candidate.strip():
                    entry['parameter'] = candidate.strip()
                    break
            else:
                entry['parameter'] = fallback.strip() if isinstance(fallback, str) else fallback

            for level_key in ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']:
                children = entry.get(level_key)
                if isinstance(children, list):
                    for child in children:
                        if isinstance(child, dict):
                            child_fallback = child.get('parameter') or child.get('marker') or child.get('crash_signature')
                            if not child_fallback:
                                child_metric_path = child.get('metric_path')
                                if isinstance(child_metric_path, str) and child_metric_path:
                                    child_fallback = child_metric_path.split('/')[-1]
                            _assign_parameter_name(child, (child_fallback or '').strip())

        def _normalize_parameter_tree(params: Dict[str, Any]) -> None:
            if not isinstance(params, dict):
                return
            for key, node in params.items():
                _assign_parameter_name(node, key)

        _normalize_parameter_tree(parameters_dict)

        # Prepare the raw_details format expected by DecisionEngine
        raw_details = []
        
        # Handle dict format (parameters_dict should be a dict)
        if not isinstance(parameters_dict, dict):
            self.logger.error(f"Expected dict for parameters_dict, got {type(parameters_dict)}")
            return parameters_dict
        
        for param_name, param_data in parameters_dict.items():
            # Extract metrics from nested structure
            metrics = param_data.get('metrics', {})
            
            sanitized_name = param_data.get('parameter') or param_name

            # Build marker data structure for DecisionEngine
            marker_data = {
                'marker': sanitized_name,
                'base_metrics': metrics.get('base_percentage', 0.0),
                'compare_metrics': metrics.get('compare_percentage', 0.0),
                'base_moving_average': metrics.get('base_moving_average', 0.0),
                'base_standard_deviation': metrics.get('base_standard_deviation', 0.0),
                'std_dev': metrics.get('std_dev', 0.0),
                'base_current_percentage': metrics.get('base_percentage', 0.0),
                'compare_current_percentage': metrics.get('compare_percentage', 0.0),
                'base_total_device_count': metrics.get('base_device_count', 0),
                'compare_total_device_count': metrics.get('compare_device_count', 0),
                'difference': metrics.get('difference', 0.0)  # R.Freq.Diff
            }
            raw_details.append(marker_data)
        
        # Create metrics_result structure expected by DecisionEngine
        metrics_result = {
            'raw_details': raw_details
        }
        
        # Call DecisionEngine to calculate decisions
        decision_results = self.decision_engine.calculate_decision_for_all_markers(
            metrics_result=metrics_result,
            pipeline_parameters=pipeline_parameters
        )
        
        # Extract individual marker decisions
        marker_decisions = {}
        
        # Apply simplified decision logic directly to the raw_details we prepared
        for marker_data in raw_details:
            marker_name = marker_data.get('marker')
            if marker_name:
                # Get the actual percentage values from the original data structure
                base_pct = marker_data.get('base_metrics', 0.0)
                compare_pct = marker_data.get('compare_metrics', 0.0)
                r_freq_diff = abs(marker_data.get('difference', 0.0))  # Use absolute value for R.Freq.Diff
                
                # Apply simplified decision logic (user-requested)
                if r_freq_diff < 5.0:  # R.Freq.Diff < 5% → Go (preserve this rule)
                    decision = "Go"
                    reasoning = "freq_diff_under_5_percent"
                elif compare_pct < base_pct:  # Compare < Base → Go
                    decision = "Go" 
                    reasoning = "simple_comparison"
                else:  # Compare >= Base → No Go
                    decision = "No Go"
                    reasoning = "simple_comparison"
                
                marker_decisions[marker_name] = {
                    'decision': decision,
                    'reasoning': reasoning
                }
                
                # Debug logging for key decisions
                self.logger.debug(
                    f"🎯 DECISION_CALC: {marker_name} | "
                    f"Base: {base_pct:.4f}%, Compare: {compare_pct:.4f}%, R.Freq.Diff: {r_freq_diff:.2f}% | "
                    f"Decision: {decision} ({reasoning})"
                )
        
        # Update the parameters_dict with calculated decisions
        updated_parameters = {}
        for param_name, param_data in parameters_dict.items():
            updated_param = param_data.copy()
            if param_name in marker_decisions:
                # Update the decision in metrics
                if 'metrics' in updated_param:
                    updated_param['metrics']['decision'] = marker_decisions[param_name]['decision']
                    
                    # Log the decision change for debugging
                    old_decision = param_data.get('metrics', {}).get('decision', 'Unknown')
                    new_decision = marker_decisions[param_name]['decision']
                    base_pct = updated_param['metrics'].get('base_percentage', 0)
                    compare_pct = updated_param['metrics'].get('compare_percentage', 0)
                    
                    if old_decision != new_decision:
                        self.logger.debug(
                            f"🔄 DECISION_UPDATED: {param_name} | "
                            f"{old_decision} → {new_decision} | "
                            f"Base: {base_pct:.4f}%, Compare: {compare_pct:.4f}% | "
                            f"Reason: {marker_decisions[param_name]['reasoning']}"
                        )
            
            updated_parameters[param_name] = updated_param
        
        _normalize_parameter_tree(updated_parameters)

        # Log summary of decision changes
        total_params = len(parameters_dict)
        go_decisions = sum(1 for p in updated_parameters.values() 
                          if p.get('metrics', {}).get('decision') == 'Go')
        no_go_decisions = total_params - go_decisions
        
        self.logger.info(
            f"✅ DECISION_ENGINE_APPLIED: {total_params} parameters processed | "
            f"Go: {go_decisions}, No Go: {no_go_decisions}"
        )
        
        # Subprocess now uses its own dedicated coordinator (SubprocessWorkflowCoordinator)
        # All subprocess-specific reconstruction is handled there
        
        return updated_parameters
    
    
