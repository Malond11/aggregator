"""
ata_main_service.py
Main entry point for the modular ATA production analysis pipeline.
Wires together all refactored modules for a clean, maintainable, and testable workflow.
Main collection to store results: automated_threshold_analysis
"""
import os
import uuid
import logging
import pandas as pd
from typing import Dict, Any, Optional, List, Tuple

from shared.ATA.data_layer.connection_manager import ConnectionManager
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.data_layer.data_validator import DataValidator
from shared.ATA.business_logic.legacy.data_processor import DataProcessor
from shared.ATA.business_logic.legacy.metrics_calculator import MetricsCalculator
from shared.ATA.business_logic.legacy.decision_engine import DecisionEngine
from shared.ATA.orchestration.workflow_coordinator import WorkflowCoordinator
from shared.ATA.orchestration.parameter_processor import ParameterProcessor
from shared.ATA.orchestration.storage_manager import StorageManager
from shared.ATA.orchestration.service_registry import ServiceRegistry
from shared.ATA.orchestration.vtc_processor import VTCProcessor
from shared.ATA.ata_result_schema import ATAResultSchema

# Use Generic OTEL configuration
# NOTE: OTEL initialization is handled by the layer in src/app.py at cold start.
# This module only uses logging functions - no custom OTEL init needed.
from shared.ATA.observability.generic_otel_config import (
    log_ata_operation, get_tracer
)
from shared.ATA.observability.performance_profiler import profile_operation, get_profiler
from src.utils.logger import logger, log_operation, is_debug_enabled

# Get tracer (returns None if layer not active, which is fine - tracing is optional)
tracer = get_tracer("ata-main-service")

class ATAMainService:
    """
    Main orchestrator for the ATA analysis pipeline.
    Delegates all logic to modular components for data, business, orchestration, and storage layers.
    """
    def __init__(self, connection_manager: Optional[ConnectionManager] = None, service_registry: Optional[ServiceRegistry] = None) -> None:
        # Support dependency injection for testing while maintaining backward compatibility
        # Connection_manager is optional for testing purposes
        self.connection_manager = connection_manager or ConnectionManager()

        # Initialize or use provided service registry
        self.service_registry = service_registry or ServiceRegistry()

        # Register core services
        self._register_core_services()

        # Get logger from service registry
        self.logger = self.service_registry.get_service("logger")

        # Create component instances using service registry
        self.data_fetcher = self.service_registry.get_service("data_fetcher")
        self.data_validator = self.service_registry.get_service("data_validator")

        # Legacy components (for backward compatibility during transition)
        self.data_processor = DataProcessor()
        self.metrics_calculator = MetricsCalculator()
        self.decision_engine = DecisionEngine()

        # Create remaining components
        self.parameter_processor = ParameterProcessor()
        self.storage_manager = StorageManager(self.connection_manager)
        self.schema = ATAResultSchema

        # Register additional services after creation
        self._register_additional_services()

        # Pass service registry to WorkflowCoordinator
        self.workflow_coordinator = WorkflowCoordinator(self.connection_manager, self.service_registry)

    def _register_core_services(self) -> None:
        """Register core services in the service registry."""
        # Register connection manager
        if not self.service_registry.has_service("connection_manager"):
            self.service_registry.register_service("connection_manager", self.connection_manager)

        # Register data layer services
        if not self.service_registry.has_service("data_fetcher"):
            self.service_registry.register_service("data_fetcher", DataFetcher(self.connection_manager))

        if not self.service_registry.has_service("data_validator"):
            self.service_registry.register_service("data_validator", DataValidator(self.connection_manager))

        # Register logger service using global logger for consistent logging
        if not self.service_registry.has_service("logger"):
            from src.utils.logger import logger, log_operation, is_debug_enabled
            self.service_registry.register_factory("logger", lambda: logger)

    def _register_additional_services(self) -> None:
        """Register services that depend on other components being created first."""
        # Register storage manager
        if not self.service_registry.has_service("storage_manager"):
            self.service_registry.register_service("storage_manager", self.storage_manager)

    @profile_operation("ata_main_pipeline", metadata={"component": "main_service"})
    def run_analysis(
        self,
        feature: str,
        platform: Optional[str] = None,
        partner: Optional[str] = None,
        group: Optional[str] = None,
        compare_date: Optional[str] = None,
        store_results: bool = True,
        export_to_s3: bool = True,
        _debug_max_vtcs: Optional[int] = None,
        _debug_profile: bool = False,
    ) -> Dict[str, Any]:
        """
        Run the complete ATA analysis pipeline using modular components.
        """
        # Generate correlation ID for request tracking
        correlation_id = str(uuid.uuid4())
        
        # Create a no-op span context if tracer is None
        class NoOpSpan:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def set_attribute(self, key, value):
                pass

        span_context = tracer.start_span("ata_main_service_analysis") if tracer else NoOpSpan()

        with span_context as span:
            if span:
                span.set_attribute("correlation_id", correlation_id)
                span.set_attribute("feature", feature)
                span.set_attribute("platform", platform or "all")
                span.set_attribute("partner", partner or "all")
                span.set_attribute("group", group or "all")
                span.set_attribute("compare_date", compare_date or "unknown")
                span.set_attribute("store_results", store_results)
                span.set_attribute("export_to_s3", export_to_s3)

            log_operation(
                "Starting ATA main service analysis",
                details={"correlation_id": correlation_id, "feature": feature, "platform": platform, "partner": partner, "group": group, "compare_date": compare_date},
                status="info"
            )
            try:
                # Step 1: Fetch VTC entries (now via DataFetcher)
                vtc_entries = self.data_fetcher.fetch_vtc_entries(
                platform=platform, partner=partner, feature=feature, compare_date=compare_date, group=group
                )
                if not vtc_entries:
                    error_details = {
                        "error": "No VTC entries found",
                        "query": {
                            "platform": platform, "partner": partner, "feature": feature, "compare_date": compare_date, "group": group
                        },
                        "vtc_entry_count": 0
                    }
                    log_operation(
                        "No VTC entries found for query",
                        details=error_details,
                        status="error"
                    )
                    return {"status": "error", **error_details, "results": []}

                run_ids = [
                    str(entry.get('run_id')) if entry.get('run_id') is not None else str(entry.get('_id', 'unknown'))
                    for entry in vtc_entries
                    if isinstance(entry, dict)
                ]
                log_operation(
                    "VTC entries fetched",
                    details={
                        "correlation_id": correlation_id,
                        "feature": feature,
                        "platform": platform,
                        "partner": partner,
                        "compare_date": compare_date,
                        "vtc_entry_count": len(vtc_entries),
                        "run_ids": run_ids,
                        "run_id_count": len(run_ids),
                    },
                    status="info",
                )

                # Step 1.5: Filter and validate VTC entries
                vtc_processor = VTCProcessor(logger=self.logger)
                original_count = len(vtc_entries)
                vtc_entries = vtc_processor.process_vtc_entries(vtc_entries)
                filtered_count = original_count - len(vtc_entries)

                if not vtc_entries:
                    error_details = {
                        "error": "No valid VTC entries after filtering",
                        "original_count": original_count,
                        "filtered_count": filtered_count,
                        "filtering_stats": vtc_processor.get_statistics()
                    }
                    log_operation(
                        "All VTC entries filtered out - no valid entries to process",
                        details=error_details,
                        status="error"
                    )
                    return {"status": "error", **error_details, "results": []}

                # Log successful filtering if any entries were removed
                if filtered_count > 0:
                    filtered_run_ids = [
                        str(entry.get('run_id')) if entry.get('run_id') is not None else str(entry.get('_id', 'unknown'))
                        for entry in vtc_entries
                        if isinstance(entry, dict)
                    ]
                    log_operation(
                        "VTC entries filtered",
                        details={
                            "original_count": original_count,
                            "valid_count": len(vtc_entries),
                            "filtered_count": filtered_count,
                            "run_ids": filtered_run_ids,
                            "run_id_count": len(filtered_run_ids),
                        },
                        status="info"
                    )

                # Step 2: Aggregate VTC requirements for bulk fetching
                vtc_requirements = self._aggregate_vtc_requirements(vtc_entries, feature)
                
                # Step 3: Load feature configuration and resolve dynamic time windows
                feature_config_path = f"shared/ATA/configuration/pipelines/{feature}.json"
                feature_config = None
                
                try:
                    import json
                    with open(feature_config_path, 'r') as f:
                        feature_config = json.load(f)
                except FileNotFoundError:
                    # Try legacy config as fallback
                    try:
                        legacy_config_path = "shared/ATA/configuration/pipelines/legacy.json"
                        with open(legacy_config_path, 'r') as f:
                            feature_config = json.load(f)
                        log_operation(
                            "FEATURE CONFIG: Using legacy fallback",
                            details={"feature": feature, "config_path": legacy_config_path},
                            status="info"
                        )
                    except:
                        # Use minimal default config
                        feature_config = {"time_window": 15}
                        log_operation(
                            "FEATURE CONFIG: Using default configuration",
                            details={"feature": feature, "time_window": 15},
                            status="warning"
                        )
                
                # Step 4: Pre-bulk dynamic time window resolution
                from .orchestration.pipeline_engine import PipelineEngine
                
                try:
                    # Resolve maximum time window needed for bulk fetch
                    time_window, cached_time_window_resolutions = PipelineEngine.resolve_bulk_fetch_time_window(
                        vtc_entries, feature_config
                    )
                    
                    # Log dynamic vs static time window resolution
                    decision_modes = feature_config.get("decision_modes", {})
                    static_time_window = feature_config.get('time_window', 15)
                    
                    if decision_modes and time_window != static_time_window:
                        log_operation(
                            "DYNAMIC TIME WINDOW RESOLUTION: Enhanced mode active",
                            details={
                                "feature": feature,
                                "static_time_window": static_time_window,
                                "resolved_time_window": time_window,
                                "resolution_source": "dynamic_vtc_analysis",
                                "config_path": feature_config_path
                            },
                            status="info",
                            total_vtc_entries=len(vtc_entries)
                        )
                    else:
                        log_operation(
                            "STATIC TIME WINDOW: Using configuration default",
                            details={
                                "feature": feature,
                                "time_window": time_window,
                                "resolution_source": "static_config",
                                "config_path": feature_config_path
                            },
                            status="info"
                        )
                        
                except Exception as resolution_error:
                    # Fallback to static time window on resolution error
                    time_window = feature_config.get('time_window', 15)
                    cached_time_window_resolutions = {}
                    log_operation(
                        "DYNAMIC TIME WINDOW RESOLUTION FAILED: Using static fallback",
                        details={
                            "feature": feature,
                            "fallback_time_window": time_window,
                            "error": str(resolution_error)
                        },
                        status="warning"
                    )
                
                # Step 5: Calculate date range based on compare_date and time_window
                from datetime import datetime, timedelta

                def _parse_vtc_date(value: Any) -> Optional[datetime]:
                    """Parse VTC date fields that may be strings or datetimes."""
                    if isinstance(value, datetime):
                        return value
                    if isinstance(value, str) and value:
                        try:
                            return datetime.strptime(value, '%Y-%m-%d')
                        except ValueError:
                            return None
                    return None
                # Use compare_date from parameters, or get from first VTC entry if not provided
                if not compare_date and vtc_entries:
                    # Get compare_date from first VTC entry
                    first_vtc_date = vtc_entries[0].get('compare_date')
                    if isinstance(first_vtc_date, datetime):
                        compare_date_dt = first_vtc_date
                    elif isinstance(first_vtc_date, str):
                        compare_date_dt = datetime.strptime(first_vtc_date, '%Y-%m-%d')
                    else:
                        raise ValueError("No valid compare_date found in parameters or VTC entries")
                elif compare_date:
                    # Handle both string and datetime objects
                    if isinstance(compare_date, str):
                        compare_date_dt = datetime.strptime(compare_date, '%Y-%m-%d')
                    else:
                        compare_date_dt = compare_date
                else:
                    raise ValueError("No compare_date provided and no VTC entries found")

                # Ensure pandas Timestamp for downstream normalize() usage
                if compare_date_dt is not None and not isinstance(compare_date_dt, pd.Timestamp):
                    compare_date_dt = pd.Timestamp(compare_date_dt)
                
                # Determine the earliest version-specific date required across all VTCs
                earliest_version_date: Optional[datetime] = None
                for vtc in vtc_entries:
                    resolved_dates = vtc.get('resolved_dates', {}) or {}
                    candidate_values = [
                        vtc.get('base_version_date'),
                        vtc.get('compare_version_date'),
                        resolved_dates.get('base_version_date'),
                        resolved_dates.get('compare_version_date')
                    ]
                    for candidate in candidate_values:
                        parsed_date = _parse_vtc_date(candidate)
                        if parsed_date is None:
                            continue
                        if earliest_version_date is None or parsed_date < earliest_version_date:
                            earliest_version_date = parsed_date

                # Step 5.5: Group VTCs by their time window requirements for optimized fetching
                vtc_groups = {}
                if cached_time_window_resolutions:
                    for vtc in vtc_entries:
                        vtc_id = str(vtc.get('_id', 'unknown'))
                        if vtc_id in cached_time_window_resolutions:
                            resolution = cached_time_window_resolutions[vtc_id]
                            # Safely get window values with fallback to time_window or default
                            affected_window = resolution.get('affected_device_count_window',
                                                            resolution.get('time_window', time_window))
                            statistical_window = resolution.get('statistical_analysis_window',
                                                              resolution.get('time_window', time_window))
                            window_needed = max(affected_window, statistical_window)

                            if window_needed not in vtc_groups:
                                vtc_groups[window_needed] = []
                            vtc_groups[window_needed].append(vtc)
                    
                    # Log the grouping if we have multiple groups
                    if len(vtc_groups) > 1:
                        log_operation(
                            "VTC GROUPING FOR OPTIMIZED BULK FETCH",
                            details={
                                "groups": {f"{window}days": len(vtcs) for window, vtcs in vtc_groups.items()},
                                "optimization": f"Running {len(vtc_groups)} queries instead of 1",
                                "feature": feature,
                                "total_vtcs": len(vtc_entries)
                            },
                            status="info"
                        )
                
                # Debug logging for time window resolution
                log_operation(
                    "TIME WINDOW DEBUG: Before bulk fetch",
                    details={
                        "resolved_time_window": time_window,
                        "cached_resolutions_count": len(cached_time_window_resolutions),
                        "feature": feature,
                        "compare_date": compare_date,
                        "sample_resolution": list(cached_time_window_resolutions.values())[0] if cached_time_window_resolutions else None
                    },
                    status="info"
                )
                
                # Step 6: Bulk fetch daily metrics - either grouped or single query
                bulk_daily_metrics = None
                start_date = None
                end_date = compare_date_dt

                if feature in (
                    'all_issues_error_compare',
                    'crashes',
                    'performance_metrics',
                    'pa_events',
                    'data_load_average',
                    'app_errors',
                    'pod_offline',
                    'cpu_info_video',
                    'rss_cpu',
                    'rss_memory',
                    'app_launch_failure',
                    'tickets',
                    'subprocess',
                ):
                    log_operation(
                        "BULK DAILY METRICS FETCH: Skipped for feature",
                        details={
                            "feature": feature,
                            "reason": "Coordinator performs per-VTC data fetch with strict penetration filtering",
                            "vtc_count": len(vtc_entries)
                        },
                        status="info"
                    )
                else:
                    # Check if we should use grouped fetching
                    if vtc_groups and len(vtc_groups) > 1:
                        # GROUPED BULK FETCH - Multiple queries by time window
                        bulk_daily_metrics = []
                        
                        for window_days, group_vtcs in sorted(vtc_groups.items()):
                            # Collect versions for this group
                            group_versions = set()
                            for vtc in group_vtcs:
                                if vtc.get('base_version'):
                                    group_versions.add(vtc['base_version'])
                                if vtc.get('compare_version'):
                                    group_versions.add(vtc['compare_version'])
                            
                            if not group_versions:
                                continue
                            
                            # Calculate date range for this group
                            if window_days == 0:
                                group_start_date = compare_date_dt
                            else:
                                group_start_date = compare_date_dt - timedelta(days=window_days)

                            if earliest_version_date and earliest_version_date < group_start_date:
                                group_start_date = earliest_version_date

                            if start_date is None or group_start_date < start_date:
                                start_date = group_start_date
                            
                            log_operation(
                                f"GROUPED BULK FETCH: Fetching {window_days}-day data",
                                details={
                                    "window_days": window_days,
                                    "vtc_count": len(group_vtcs),
                                    "unique_versions": len(group_versions),
                                    "date_range": f"{group_start_date.strftime('%Y-%m-%d')} to {compare_date_dt.strftime('%Y-%m-%d')}",
                                    "feature": feature
                                },
                                status="info"
                            )
                            
                            # Fetch data for this group
                            group_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                                versions=list(group_versions),
                                start_date=group_start_date,
                                end_date=compare_date_dt,
                                feature=feature,
                                platform=platform,
                                partner=partner,
                                group=group
                            )
                            
                            if group_data is not None:
                                if isinstance(group_data, pd.DataFrame):
                                    # For DataFrames, concatenate them
                                    if isinstance(bulk_daily_metrics, list):
                                        bulk_daily_metrics = group_data
                                    else:
                                        # CRITICAL: Remove duplicates before concatenation to prevent data corruption
                                        # Keep the maximum value (most complete data) when duplicates exist
                                        bulk_daily_metrics = pd.concat([bulk_daily_metrics, group_data], ignore_index=True)
                                        
                                        # Deduplicate based on key columns, keeping row with max count
                                        if 'metrics_date' in bulk_daily_metrics.columns:
                                            # Identify the count column (could be 'count' or 'device_reported')
                                            count_col = 'device_reported' if 'device_reported' in bulk_daily_metrics.columns else 'count'
                                            code_col = 'code' if 'code' in bulk_daily_metrics.columns else 'metric_path'
                                            version_col = 'version' if 'version' in bulk_daily_metrics.columns else 'all_fields'
                                            
                                            if count_col in bulk_daily_metrics.columns and code_col in bulk_daily_metrics.columns:
                                                # Sort by count descending to keep max values
                                                bulk_daily_metrics = bulk_daily_metrics.sort_values(by=count_col, ascending=False)
                                                # Drop duplicates keeping first (which is now the max due to sort)
                                                dedup_columns = ['metrics_date', code_col, version_col] if version_col in bulk_daily_metrics.columns else ['metrics_date', code_col]
                                                # CRITICAL FIX: Include partner in deduplication to preserve partner-specific data (fixes reflex and other features)
                                                if 'partner' in bulk_daily_metrics.columns:
                                                    dedup_columns.append('partner')
                                                if 'xconf_group' in bulk_daily_metrics.columns:
                                                    dedup_columns.append('xconf_group')
                                                elif 'attributes.xconf_group' in bulk_daily_metrics.columns:
                                                    dedup_columns.append('attributes.xconf_group')
                                                original_len = len(bulk_daily_metrics)
                                                bulk_daily_metrics = bulk_daily_metrics.drop_duplicates(subset=dedup_columns, keep='first')
                                                if original_len != len(bulk_daily_metrics):
                                                    self.logger.info(f"[DEDUPLICATION] Removed {original_len - len(bulk_daily_metrics)} duplicate records after grouped fetch concatenation")
                                else:
                                    # For lists, handle based on current type
                                    if isinstance(group_data, list):
                                        # Only call extend if bulk_daily_metrics is actually a list
                                        if isinstance(bulk_daily_metrics, list):
                                            bulk_daily_metrics.extend(group_data)
                                        elif isinstance(bulk_daily_metrics, pd.DataFrame):
                                            # bulk_daily_metrics is DataFrame, group_data is list
                                            # Try to convert list to DataFrame and concatenate
                                            self.logger.warning(
                                                f"[MIXED TYPE] Converting list ({len(group_data)} docs) to DataFrame for concatenation"
                                            )
                                            try:
                                                # Convert list to DataFrame - this should work if the list has the right structure
                                                group_df = pd.DataFrame(group_data)
                                                bulk_daily_metrics = pd.concat([bulk_daily_metrics, group_df], ignore_index=True)
                                            except Exception as e:
                                                self.logger.error(
                                                    f"[MIXED TYPE ERROR] Failed to convert list to DataFrame: {str(e)}. "
                                                    f"Keeping existing DataFrame with {len(bulk_daily_metrics)} rows."
                                                )
                        
                        if start_date is None:
                            start_date = compare_date_dt

                        log_operation(
                            "GROUPED BULK FETCH: All groups completed",
                            details={
                                "total_groups": len(vtc_groups),
                                "total_records": (
                                    len(bulk_daily_metrics) 
                                    if bulk_daily_metrics is not None and (
                                        isinstance(bulk_daily_metrics, list) or 
                                        (isinstance(bulk_daily_metrics, pd.DataFrame) and not bulk_daily_metrics.empty)
                                    ) 
                                    else 0
                                ),
                                "feature": feature
                            },
                            status="success"
                        )
                        
                    elif vtc_requirements['all_versions']:
                        # SINGLE BULK FETCH - Original behavior for single time window
                        if time_window == 0:
                            start_date = compare_date_dt
                            end_date = compare_date_dt
                        else:
                            start_date = compare_date_dt - timedelta(days=time_window)
                            end_date = compare_date_dt

                        if earliest_version_date and earliest_version_date < start_date:
                            start_date = earliest_version_date
                        
                        log_operation(
                            "BULK DAILY METRICS FETCH: Starting enhanced bulk data fetch for all VTCs with schema detection",
                            details={
                                "unique_versions_for_query": len(vtc_requirements['all_versions']),
                                "date_range": f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}",
                                "time_window": time_window,
                                "feature": feature,
                                "expected_optimization": f"{len(vtc_entries)}x reduction in database queries",
                                "vtc_processing": "Each VTC entry will be processed individually"
                            },
                            status="info"
                        )
                        
                        bulk_daily_metrics = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                            versions=list(vtc_requirements['all_versions']),
                            start_date=start_date,
                            end_date=end_date,
                            feature=feature,
                            platform=platform,
                            partner=partner,
                            group=group
                        )
                        
                        if bulk_daily_metrics is not None and len(bulk_daily_metrics) > 0:
                            # Handle both DataFrame and list returns from enhanced fetcher
                            if isinstance(bulk_daily_metrics, pd.DataFrame):
                                # DataFrame format (flat schema)
                                log_operation(
                                    "BULK DAILY METRICS FETCH: Completed successfully (DataFrame)",
                                    details={
                                        "unique_versions": bulk_daily_metrics['all_fields'].nunique() if 'all_fields' in bulk_daily_metrics else 0,
                                        "date_range_covered": f"{bulk_daily_metrics['insert_day'].min()} to {bulk_daily_metrics['insert_day'].max()}" if 'insert_day' in bulk_daily_metrics else "N/A",
                                        "memory_usage_mb": round(bulk_daily_metrics.memory_usage().sum() / 1024 / 1024, 2),
                                        "format": "dataframe"
                                    },
                                    status="success",
                                    # Top-level attribute for ES/Grafana queries
                                    total_daily_metrics=len(bulk_daily_metrics)
                                )
                            else:
                                # List format (hierarchical schema)
                                log_operation(
                                    "BULK DAILY METRICS FETCH: Completed successfully (Raw Documents)",
                                    details={
                                        "format": "raw_documents"
                                    },
                                    status="success",
                                    # Top-level attributes for ES/Grafana queries
                                    schema_type="hierarchical",
                                    total_daily_metrics=len(bulk_daily_metrics)
                                )
                            
                            # Add debug analysis for VTC to daily metrics matching
                            enable_debug = os.environ.get('ENABLE_VTC_DEBUG', 'false').lower() == 'true'
                            if not enable_debug and hasattr(self.logger, 'level'):
                                # Safely check logger level
                                try:
                                    logger_level = self.logger.level if isinstance(self.logger.level, int) else logging.INFO
                                    enable_debug = logger_level <= logging.DEBUG
                                except (TypeError, AttributeError):
                                    enable_debug = False

                            if enable_debug:
                                try:
                                    from shared.ATA.orchestration.debug_penetrations import VTCMatchAnalyzer
                                    analyzer = VTCMatchAnalyzer(self.logger)
                                    
                                    # Convert DataFrame to list if needed for analysis
                                    metrics_for_analysis = bulk_daily_metrics
                                    if isinstance(bulk_daily_metrics, pd.DataFrame):
                                        # Convert DataFrame to list of dicts for analysis
                                        metrics_for_analysis = bulk_daily_metrics.to_dict('records')
                                    
                                    # Run the analysis
                                    analyzer.analyze_vtc_matches(
                                        vtc_entries=vtc_entries,
                                        bulk_daily_metrics=metrics_for_analysis,
                                        feature=feature
                                    )
                                except Exception as e:
                                    self.logger.warning(f"[DEBUG] VTC match analysis failed: {str(e)}")
                        else:
                            log_operation(
                                "BULK DAILY METRICS FETCH: No data found",
                                details={"message": "Bulk fetch returned empty result"},
                                status="warning"
                            )
                            
                            # Early exit when no data is found to prevent timeouts
                            log_operation(
                                "EARLY EXIT: No daily metrics data found - skipping processing to prevent timeout",
                                details={
                                    "compare_date": compare_date,
                                    "date_range": f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}",
                                    "feature": feature,
                                    "partner": partner,
                                    "platform": platform,
                                    "unique_versions_queried": len(vtc_requirements['all_versions'])
                                },
                                status="info",
                                total_vtc_entries=len(vtc_entries)
                            )
                            
                            # Log with Generic OTEL
                            log_ata_operation(
                                "INFO",
                                "Processing skipped due to no data",
                                correlation_id=correlation_id,
                                feature=feature,
                                compare_date=compare_date,
                                documents_fetched=0,
                                event_type="early_exit_no_data"
                            )
                            
                            # Return success response with empty results
                            response = {
                                "status": "success",
                                "total_results": 0,
                                "results": [],
                                "stored_ids": [],
                                "schema_version": self.schema.SCHEMA_VERSION,
                                "processing_skipped": True,
                                "skip_reason": "No daily metrics data found for specified date range",
                                "metadata": {
                                    "compare_date": compare_date,
                                    "documents_fetched": 0,
                                    "date_range": f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}",
                                    "feature": feature,
                                    "partner": partner or "all",
                                    "platform": platform or "all",
                                    "unique_versions_queried": len(vtc_requirements['all_versions']),
                                    "message": "Processing skipped to prevent timeout - no daily metrics data available"
                                },
                                "storage_summary": {"status": "skipped", "reason": "no_data"},
                                "database_statistics": self.data_fetcher.get_query_statistics()
                            }
                            
                            # Update span with early exit info
                            span.set_attribute("early_exit", True)
                            span.set_attribute("skip_reason", "no_data")
                            span.set_attribute("documents_fetched", 0)
                            
                            log_operation(
                                "🎉 VTC ATA EVENT SUCCESS: Completed with no data (early exit)",
                                details={
                                    "processing_skipped": True,
                                    "reason": "No daily metrics data available"
                                },
                                status="success"
                            )
                            
                            return response
                
                if start_date is None:
                    start_date = compare_date_dt
                if end_date is None:
                    end_date = compare_date_dt

                # Check if data exists for the specific compare_date
                if bulk_daily_metrics is not None and len(bulk_daily_metrics) > 0:
                    compare_date_data_exists = False
                    
                    if isinstance(bulk_daily_metrics, pd.DataFrame):
                        # DataFrame format - check for compare_date in metrics_date column
                        if 'metrics_date' in bulk_daily_metrics.columns:
                            metrics_series = bulk_daily_metrics['metrics_date']
                            if not pd.api.types.is_datetime64_any_dtype(metrics_series):
                                metrics_series = pd.to_datetime(metrics_series, errors='coerce')

                            normalized_series = metrics_series.dt.normalize()
                            target_date = compare_date_dt.normalize()
                            compare_date_data = bulk_daily_metrics[
                                normalized_series == target_date
                            ]
                            compare_date_data_exists = len(compare_date_data) > 0
                    else:
                        # List format - check for compare_date in each document
                        for doc in bulk_daily_metrics:
                            doc_date = doc.get('metrics_date')
                            normalized_doc_date = None
                            if isinstance(doc_date, datetime):
                                normalized_doc_date = doc_date.date()
                            elif isinstance(doc_date, str):
                                try:
                                    parsed = datetime.fromisoformat(doc_date.replace('Z', '+00:00'))
                                except ValueError:
                                    try:
                                        parsed = datetime.strptime(doc_date, '%Y-%m-%d %H:%M:%S')
                                    except ValueError:
                                        parsed = None
                                if parsed:
                                    normalized_doc_date = parsed.date()
                                else:
                                    normalized_doc_date = doc_date.split(' ')[0]
                                    if normalized_doc_date == compare_date:
                                        compare_date_data_exists = True
                                        break

                            if normalized_doc_date and normalized_doc_date == compare_date_dt.date():
                                compare_date_data_exists = True
                                break
                    
                    if not compare_date_data_exists:
                        log_operation(
                            "COMPARE DATE EARLY EXIT: No data found for specific compare_date - skipping processing",
                            details={
                                "compare_date": compare_date,
                                "compare_date_dt": compare_date_dt.strftime('%Y-%m-%d'),
                                "total_historical_documents": len(bulk_daily_metrics),
                                "date_range": f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}",
                                "feature": feature,
                                "partner": partner,
                                "platform": platform,
                                "issue": "Historical data exists but no data for target compare_date",
                                "prevention": "Preventing incorrect analysis with historical data only"
                            },
                            status="info"
                        )
                        
                        # Log with Generic OTEL
                        log_ata_operation(
                            "INFO",
                            "Processing skipped due to no compare_date data",
                            correlation_id=correlation_id,
                            feature=feature,
                            compare_date=compare_date,
                            historical_documents=len(bulk_daily_metrics),
                            event_type="early_exit_no_compare_date_data"
                        )
                        
                        # Return success response with empty results
                        response = {
                            "status": "success",
                            "total_results": 0,
                            "results": [],
                            "stored_ids": [],
                            "schema_version": self.schema.SCHEMA_VERSION,
                            "processing_skipped": True,
                            "skip_reason": f"No daily metrics data found for specific compare_date: {compare_date}",
                            "metadata": {
                                "compare_date": compare_date,
                                "historical_documents_available": len(bulk_daily_metrics),
                                "date_range": f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}",
                                "feature": feature,
                                "partner": partner or "all",
                                "platform": platform or "all",
                                "unique_versions_queried": len(vtc_requirements['all_versions']),
                                "message": "Processing skipped - historical data exists but no data for target compare_date"
                            },
                            "storage_summary": {"status": "skipped", "reason": "no_compare_date_data"},
                            "database_statistics": self.data_fetcher.get_query_statistics()
                        }
                        
                        # Update span with early exit info
                        if span:
                            span.set_attribute("early_exit", True)
                            span.set_attribute("skip_reason", "no_compare_date_data")
                            span.set_attribute("historical_documents", len(bulk_daily_metrics))
                        
                        log_operation(
                            "🎉 VTC ATA EVENT SUCCESS: Completed with compare_date early exit",
                            details={
                                "processing_skipped": True,
                                "reason": f"No daily metrics data available for compare_date: {compare_date}",
                                "historical_data_available": True
                            },
                            status="success"
                        )
                        
                        return response
                
                # Memory safety check - handle both DataFrame and list formats
                if bulk_daily_metrics is not None and len(bulk_daily_metrics) > 0:
                    if isinstance(bulk_daily_metrics, pd.DataFrame):
                        memory_usage_mb = bulk_daily_metrics.memory_usage().sum() / 1024 / 1024
                        if memory_usage_mb > 2048:  # 2GB threshold
                            log_operation(
                                "MEMORY WARNING: Large dataset loaded",
                                details={
                                    "memory_usage_mb": round(memory_usage_mb, 2),
                                    "rows": len(bulk_daily_metrics),
                                    "recommendation": "Consider increasing Lambda memory or implementing chunking"
                                },
                                status="warning"
                            )
                    else:
                        # For list format, estimate memory usage
                        estimated_mb = len(bulk_daily_metrics) * 0.001  # Rough estimate
                        if estimated_mb > 2048:
                            log_operation(
                                "MEMORY WARNING: Large raw documents loaded",
                                details={
                                    "estimated_memory_mb": round(estimated_mb, 2),
                                    "documents": len(bulk_daily_metrics),
                                    "recommendation": "Consider increasing Lambda memory or implementing chunking"
                                },
                                status="warning"
                            )

                # VTC Documents Mapping - Complete overview of all VTC documents
                vtc_documents_map = {}
                for i, vtc_entry in enumerate(vtc_entries, 1):
                    vtc_documents_map[f"vtc_document_{i}"] = {
                        "base_version": vtc_entry.get('base_version', ''),
                        "compare_version": vtc_entry.get('compare_version', ''),
                        "partner": vtc_entry.get('partner', ''),
                        "platform": vtc_entry.get('platform', ''),
                        "compare_date": vtc_entry.get('compare_date', ''),
                        "xconf_group": vtc_entry.get('xconf_group', '')
                    }

                # Initialize parameters_dict for pipeline context
                parameters_dict = {
                    'feature': feature,
                    'platform': platform,
                    'bulk_daily_metrics': bulk_daily_metrics,  # Pass pre-fetched bulk data
                    '_cached_time_window_resolutions': cached_time_window_resolutions,  # Pass cached dynamic resolutions
                    # Debug/profiling flags for performance analysis
                    '_debug_max_vtcs': _debug_max_vtcs,
                    '_debug_profile': _debug_profile,
                }

                # Process VTC entries and track filtering statistics - ALL VTC entries are processed individually
                vtc_metadata = []
                filtering_stats = {
                    "total_vtc_entries": len(vtc_entries),
                    "empty_base_version": 0,
                    "empty_compare_version": 0,
                    "base_equals_compare": 0,
                    "valid_entries": 0,
                    "total_versions_collected": 0
                }
                base_equals_compare_examples = []
                empty_version_examples = []

                # Collect version strings for summary logging (reduce log volume)
                version_examples = []

                for vtc_entry in vtc_entries:
                    base_version = vtc_entry.get('base_version', '')
                    compare_version = vtc_entry.get('compare_version', '')
                    vtc_partner = vtc_entry.get('partner', '')
                    vtc_compare_date = vtc_entry.get('compare_date', '')
                    vtc_entry_platform = vtc_entry.get('platform', '')

                    # Collect first few examples for summary logging instead of per-entry logging
                    if len(version_examples) < 3 and (base_version or compare_version):
                        version_examples.append({
                            "base_version": base_version[:50] + "..." if len(base_version) > 50 else base_version,
                            "compare_version": compare_version[:50] + "..." if len(compare_version) > 50 else compare_version,
                            "partner": vtc_partner,
                            "platform": vtc_entry_platform
                        })

                    # Track filtering statistics
                    if not base_version:
                        filtering_stats["empty_base_version"] += 1
                        empty_version_examples.append({
                            "partner": vtc_partner,
                            "platform": vtc_entry_platform,
                            "issue": "empty_base_version",
                            "compare_version": compare_version[:30] + "..." if len(compare_version) > 30 else compare_version
                        })

                    if not compare_version:
                        filtering_stats["empty_compare_version"] += 1
                        empty_version_examples.append({
                            "partner": vtc_partner,
                            "platform": vtc_entry_platform,
                            "issue": "empty_compare_version",
                            "base_version": base_version[:30] + "..." if len(base_version) > 30 else base_version
                        })

                    if base_version and compare_version and base_version == compare_version:
                        filtering_stats["base_equals_compare"] += 1
                        base_equals_compare_examples.append({
                            "partner": vtc_partner,
                            "platform": vtc_entry_platform,
                            "version": base_version[:30] + "..." if len(base_version) > 30 else base_version
                        })

                    # Count valid versions (don't deduplicate - same version with different partners is valid)
                    versions_in_entry = 0
                    if base_version:
                        versions_in_entry += 1
                    if compare_version and compare_version != base_version:
                        versions_in_entry += 1

                    if versions_in_entry > 0:
                        filtering_stats["valid_entries"] += 1
                        filtering_stats["total_versions_collected"] += versions_in_entry

                    # Use individual VTC entry's platform for partner case handling
                    vtc_metadata.append({
                        'vtc_entry': vtc_entry,
                        'partner': vtc_partner if vtc_entry_platform == "rdkc" else (vtc_partner.lower() if vtc_partner else ''),
                        'platform': vtc_entry_platform,
                        'compare_date': vtc_compare_date,
                        'base_version': base_version,
                        'compare_version': compare_version,
                        'versions_count': versions_in_entry
                    })

                # Summary logging for VTC version patterns (instead of per-entry logging)
                
                # Always log VTC processing summary for visibility
                summary_details = {
                    **filtering_stats,
                    "filtered_count": filtering_stats["empty_base_version"] + 
                                    filtering_stats["empty_compare_version"] + 
                                    filtering_stats["base_equals_compare"],
                    "filter_rate": f"{((filtering_stats['empty_base_version'] + filtering_stats['empty_compare_version'] + filtering_stats['base_equals_compare']) / len(vtc_entries) * 100):.1f}%" if vtc_entries else "0%"
                }
                
                # Add examples only in DEBUG mode
                if is_debug_enabled():
                    summary_details["empty_version_examples"] = empty_version_examples[:5]
                    summary_details["base_equals_compare_examples"] = base_equals_compare_examples[:5]
                
                log_operation(
                    "VTC Processing Summary",
                    details=summary_details,
                    status="info"
                )

                # Process each VTC entry with simplified device count extraction
                all_results = []
                
                # Route subprocess to dedicated coordinator for clean separation
                if feature == 'subprocess':
                    log_operation(
                        "SUBPROCESS: Using dedicated SubprocessWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    
                    from shared.ATA.orchestration.coordinators.subprocess_workflow_coordinator import SubprocessWorkflowCoordinator
                    subprocess_coordinator = SubprocessWorkflowCoordinator(
                        self.connection_manager, 
                        self.service_registry
                    )
                    
                    # Process all VTCs through subprocess coordinator
                    all_results = subprocess_coordinator.process_vtc_entries(
                        vtc_entries, 
                        parameters_dict
                    )
                # Route onu_telemetry to dedicated coordinator for clean separation
                elif feature == 'home_fiber':
                    log_operation(
                        "home_fiber: Using dedicated HomeFiberWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.home_fiber_workflow_coordinator import HomeFiberWorkflowCoordinator
                    home_fiber_coordinator = HomeFiberWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = home_fiber_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                # Route web_config to dedicated coordinator for clean separation
                elif feature == 'web_config':
                    log_operation(
                        "WEB_CONFIG: Using dedicated WebConfigWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    
                    from shared.ATA.orchestration.coordinators.web_config_workflow_coordinator import WebConfigWorkflowCoordinator
                    web_config_coordinator = WebConfigWorkflowCoordinator(
                        self.connection_manager, 
                        self.service_registry
                    )
                    
                    # Process all VTCs through web_config coordinator
                    all_results = web_config_coordinator.process_vtc_entries(
                        vtc_entries, 
                        parameters_dict
                    )
                elif feature == 'crashes':
                    # ALWAYS use dedicated CrashesWorkflowCoordinator for clean data separation
                    log_operation(
                        "CRASHES: Using dedicated CrashesWorkflowCoordinator",
                        details={
                            "vtc_count": len(vtc_entries),
                            "feature": feature
                        },
                        status="info"
                    )
                    
                    from shared.ATA.orchestration.coordinators.crashes_workflow_coordinator import CrashesWorkflowCoordinator
                    crashes_coordinator = CrashesWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    
                    # DEBUG: Verify data before calling coordinator
                    self.logger.info(f"[CRASHES DEBUG] About to call process_vtc_entries with {len(vtc_entries)} VTCs")
                    self.logger.info(f"[CRASHES DEBUG] parameters_dict keys: {list(parameters_dict.keys()) if parameters_dict else 'None'}")
                    if 'bulk_daily_metrics' in parameters_dict:
                        bulk = parameters_dict['bulk_daily_metrics']
                        self.logger.info(f"[CRASHES DEBUG] bulk_daily_metrics type: {type(bulk)}, size: {len(bulk) if hasattr(bulk, '__len__') else 'N/A'}")
                    else:
                        self.logger.warning("[CRASHES DEBUG] bulk_daily_metrics NOT found in parameters_dict!")
                    
                    # Process all VTCs via dedicated coordinator
                    all_results = crashes_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'all_issues_error_compare':
                    # Use dedicated coordinator for data separation
                    log_operation(
                        "ALL_ISSUES: Using dedicated AllIssuesErrorCompareWorkflowCoordinator for data separation",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.all_issues_error_compare_workflow_coordinator import AllIssuesErrorCompareWorkflowCoordinator
                    all_issues_coordinator = AllIssuesErrorCompareWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = all_issues_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'performance_metrics':
                    log_operation(
                        "PERFORMANCE_METRICS: Using dedicated PerformanceMetricsWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.performance_metrics_workflow_coordinator import PerformanceMetricsWorkflowCoordinator

                    performance_coordinator = PerformanceMetricsWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry,
                        workflow_coordinator=self.workflow_coordinator,
                    )

                    all_results = performance_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict,
                    )
                elif feature == 'pa_events':
                    log_operation(
                        "PA_EVENTS: Using dedicated PaEventsWorkflowCoordinator for strict penetration filtering",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.pa_events_workflow_coordinator import PaEventsWorkflowCoordinator

                    pa_events_coordinator = PaEventsWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry,
                    )

                    all_results = pa_events_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict,
                    )
                elif feature == 'data_load_average':
                    log_operation(
                        "DATA_LOAD_AVERAGE: Using dedicated DataLoadAverageWorkflowCoordinator for PRE release support",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.data_load_average_workflow_coordinator import DataLoadAverageWorkflowCoordinator

                    data_load_average_coordinator = DataLoadAverageWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry,
                    )

                    all_results = data_load_average_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict,
                    )
                elif feature == 'XfinityWifi_Tonnage':
                    # Use dedicated coordinator for XfinityWifi_Tonnage with full all_issues parity
                    log_operation(
                        "XfinityWifi_Tonnage: Using dedicated XfinityWifiTonnageWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.xfinitywifi_tonnage_workflow_coordinator import XfinityWifiTonnageWorkflowCoordinator
                    xfinitywifi_coordinator = XfinityWifiTonnageWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = xfinitywifi_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'aamp_error':
                    # Use dedicated coordinator for AAMP error analysis with 30% threshold
                    log_operation(
                        "AAMP_ERROR: Using dedicated AAMPErrorWorkflowCoordinator for data separation",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    
                    from shared.ATA.orchestration.coordinators.aamp_error_workflow_coordinator import AAMPErrorWorkflowCoordinator
                    aamp_error_coordinator = AAMPErrorWorkflowCoordinator(
                        self.connection_manager, 
                        self.service_registry
                    )
                    
                    # Process all VTCs through dedicated coordinator
                    all_results = aamp_error_coordinator.process_vtc_entries(
                        vtc_entries, 
                        parameters_dict
                    )
                elif feature == 'app_errors':
                    # Use dedicated coordinator for App Error analysis with hierarchical support
                    log_operation(
                        "APP_ERRORS: Using dedicated AppErrorsWorkflowCoordinator for hierarchical processing",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    
                    from shared.ATA.orchestration.coordinators.app_errors_workflow_coordinator import AppErrorsWorkflowCoordinator
                    app_errors_coordinator = AppErrorsWorkflowCoordinator(
                        self.connection_manager, 
                        self.service_registry
                    )
                    
                    # Process all VTCs through dedicated coordinator
                    all_results = app_errors_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'pod_offline':
                    log_operation(
                        "POD_OFFLINE: Using dedicated PodOfflineWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.pod_offline_workflow_coordinator import PodOfflineWorkflowCoordinator

                    pod_offline_coordinator = PodOfflineWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    all_results = pod_offline_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'cpu_info_video':
                    log_operation(
                        "CPU_INFO_VIDEO: Using dedicated CpuInfoVideoWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.cpu_info_video_workflow_coordinator import CpuInfoVideoWorkflowCoordinator

                    cpu_info_video_coordinator = CpuInfoVideoWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    all_results = cpu_info_video_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'unscheduled_reboots':
                    # Use dedicated UnscheduledRebootsWorkflowCoordinator for PRE release type support
                    log_operation(
                        "Using UnscheduledRebootsWorkflowCoordinator for unscheduled_reboots",
                        details={
                            "vtc_count": len(vtc_entries),
                            "compare_date": compare_date,
                            "partner": partner
                        }
                    )

                    # Initialize the dedicated coordinator
                    from shared.ATA.orchestration.coordinators.unscheduled_reboots_workflow_coordinator import UnscheduledRebootsWorkflowCoordinator
                    unscheduled_reboots_coordinator = UnscheduledRebootsWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = unscheduled_reboots_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'cir':
                    # Use dedicated CirWorkflowCoordinator for data separation and parity
                    log_operation(
                        "CIR: Using dedicated CirWorkflowCoordinator with data separation",
                        details={
                            "vtc_count": len(vtc_entries),
                            "compare_date": compare_date,
                            "partner": partner,
                            "feature": feature
                        },
                        status="info"
                    )

                    # Initialize the dedicated coordinator
                    from shared.ATA.orchestration.coordinators.cir_workflow_coordinator import CirWorkflowCoordinator
                    cir_coordinator = CirWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = cir_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'storm_ready':
                    log_operation(
                        "storm_ready: Using dedicated StormReadyWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.storm_ready_workflow_coordinator import StormReadyWorkflowCoordinator
                    storm_ready_coordinator = StormReadyWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = storm_ready_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'post_tune_success_rate':
                    log_operation(
                        "🚀 BULK DATA FIX: Using dedicated PostTuneSuccessRateWorkflowCoordinator with bulk data optimization",
                        details={
                            "vtc_count": len(vtc_entries),
                            "feature": feature,
                            "bulk_data_documents": len(bulk_daily_metrics) if bulk_daily_metrics is not None else 0,
                            "bulk_data_type": type(bulk_daily_metrics).__name__,
                            "fix_version": "2025-09-22_bulk_data_integration"
                        },
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.post_tune_success_rate_workflow_coordinator import PostTuneSuccessRateWorkflowCoordinator
                    post_tune_success_rate_coordinator = PostTuneSuccessRateWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = post_tune_success_rate_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'tune_latency_time':
                    log_operation(
                        "tune_latency_time: Using dedicated TuneLatencyTimeWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.tune_latency_time_workflow_coordinator import TuneLatencyTimeWorkflowCoordinator
                    tune_latency_time_coordinator = TuneLatencyTimeWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = tune_latency_time_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'tune_metrics_success_rate':
                    log_operation(
                        "tune_metrics_success_rate: Using dedicated TuneMetricsSuccessRateWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.tune_metrics_success_rate_workflow_coordinator import TuneMetricsSuccessRateWorkflowCoordinator
                    tune_metrics_success_rate_coordinator = TuneMetricsSuccessRateWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = tune_metrics_success_rate_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'speed_test':
                    # Use dedicated SpeedTestWorkflowCoordinator for clean data separation and hierarchy
                    log_operation(
                        "SPEED_TEST: Using dedicated SpeedTestWorkflowCoordinator with hierarchical support",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.speed_test_workflow_coordinator import SpeedTestWorkflowCoordinator
                    speed_test_coordinator = SpeedTestWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through speed_test coordinator
                    all_results = speed_test_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'relay':
                    log_operation(
                        "relay: Using dedicated RelayWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.relay_workflow_coordinator import RelayWorkflowCoordinator
                    relay_coordinator = RelayWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = relay_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'kvs_cvr_gen_upload':
                    log_operation(
                        "kvs_cvr_gen_upload: Using dedicated kvs_cvr_gen_uploadWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.kvs_cvr_gen_upload_workflow_coordinator import kvs_cvr_gen_uploadWorkflowCoordinator
                    kvs_cvr_gen_upload_coordinator = kvs_cvr_gen_uploadWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = kvs_cvr_gen_upload_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'viper_cvr_gen_upload':
                    log_operation(
                        "viper_cvr_gen_upload: Using dedicated viper_cvr_gen_uploadWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.viper_cvr_gen_upload_workflow_coordinator import viper_cvr_gen_uploadWorkflowCoordinator
                    viper_cvr_gen_upload_coordinator = viper_cvr_gen_uploadWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = viper_cvr_gen_upload_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'kvs_cvr_success':
                    log_operation(
                        "kvs_cvr_success: Using dedicated kvs_cvr_successWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.kvs_cvr_success_workflow_coordinator import kvs_cvr_successWorkflowCoordinator
                    kvs_cvr_success_coordinator = kvs_cvr_successWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = kvs_cvr_success_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'viper_cvr_success':
                    log_operation(
                        "viper_cvr_success: Using dedicated viper_cvr_successWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.viper_cvr_success_workflow_coordinator import viper_cvr_successWorkflowCoordinator
                    viper_cvr_success_coordinator = viper_cvr_successWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = viper_cvr_success_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'kvs_cvr_error':
                    log_operation(
                        "kvs_cvr_error: Using dedicated kvs_cvr_errorWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.kvs_cvr_error_workflow_coordinator import kvs_cvr_errorWorkflowCoordinator
                    kvs_cvr_error_coordinator = kvs_cvr_errorWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = kvs_cvr_error_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'viper_cvr_error':
                    log_operation(
                        "viper_cvr_error: Using dedicated viper_cvr_errorWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.viper_cvr_error_workflow_coordinator import viper_cvr_errorWorkflowCoordinator
                    viper_cvr_error_coordinator = viper_cvr_errorWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = viper_cvr_error_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'kvs_smart_thumbnail_upload':
                    log_operation(
                        "kvs_smart_thumbnail_upload: Using dedicated kvs_smart_thumbnail_uploadWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.kvs_smart_thumbnail_upload_workflow_coordinator import kvs_smart_thumbnail_uploadWorkflowCoordinator
                    kvs_smart_thumbnail_upload_coordinator = kvs_smart_thumbnail_uploadWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = kvs_smart_thumbnail_upload_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'viper_smart_thumbnail_upload':
                    log_operation(
                        "viper_smart_thumbnail_upload: Using dedicated viper_smart_thumbnail_uploadWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.viper_smart_thumbnail_upload_workflow_coordinator import viper_smart_thumbnail_uploadWorkflowCoordinator
                    viper_smart_thumbnail_upload_coordinator = viper_smart_thumbnail_uploadWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = viper_smart_thumbnail_upload_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'qoe':
                    # Use dedicated coordinator for data separation
                    log_operation(
                        "qoe: Using dedicated qoeWorkflowCoordinator for data separation",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.qoe_workflow_coordinator import qoeWorkflowCoordinator
                    qoe_coordinator = qoeWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = qoe_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'rss_cpu':
                    # Use dedicated RssCpuWorkflowCoordinator following all_issues_error_compare golden pattern
                    log_operation(
                        "RSS_CPU: Using dedicated RssCpuWorkflowCoordinator with data separation",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.rss_cpu_workflow_coordinator import RssCpuWorkflowCoordinator
                    rss_cpu_coordinator = RssCpuWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = rss_cpu_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'rss_memory':
                    # Use dedicated RssMemoryWorkflowCoordinator following all_issues_error_compare golden pattern
                    log_operation(
                        "RSS_MEMORY: Using dedicated RssMemoryWorkflowCoordinator with data separation",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.rss_memory_workflow_coordinator import RssMemoryWorkflowCoordinator
                    rss_memory_coordinator = RssMemoryWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = rss_memory_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                elif feature == 'app_launch_failure':
                    # Use dedicated AppLaunchFailureWorkflowCoordinator following all_issues_error_compare golden pattern
                    log_operation(
                        "APP_LAUNCH_FAILURE: Using dedicated AppLaunchFailureWorkflowCoordinator with data separation",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.app_launch_failure_workflow_coordinator import AppLaunchFailureWorkflowCoordinator
                    app_launch_failure_coordinator = AppLaunchFailureWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = app_launch_failure_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )

                elif feature == 'tickets':
                    # Use dedicated TicketsWorkflowCoordinator following all_issues_error_compare golden pattern
                    log_operation(
                        "TICKETS: Using dedicated TicketsWorkflowCoordinator with data separation",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )

                    from shared.ATA.orchestration.coordinators.tickets_workflow_coordinator import TicketsWorkflowCoordinator
                    tickets_coordinator = TicketsWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )

                    # Process all VTCs through dedicated coordinator
                    all_results = tickets_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )

                else:
                    # Standard processing for all other features (UNCHANGED)
                    for vtc_entry in vtc_entries:
                        # Step 3: Fetch and validate data for this VTC entry
                        base_version = vtc_entry.get('base_version', '')
                        compare_version = vtc_entry.get('compare_version', '')
                        vtc_partner = vtc_entry.get('partner', '')
                        vtc_compare_date = vtc_entry.get('compare_date', '')

                        if not all([base_version, compare_version, vtc_partner, vtc_compare_date]):
                            log_operation(
                                "Skipping VTC entry with missing required fields",
                                details={"base_version": base_version, "compare_version": compare_version, "partner": vtc_partner, "compare_date": vtc_compare_date},
                                status="warning"
                            )
                            continue

                        # Step 4: Process parameters and calculate metrics with device count mapping
                        # Update parameters_dict with VTC-specific values
                        parameters_dict.update({
                            'partner': vtc_partner,
                            'group': group
                        })
                        
                        result = self.workflow_coordinator._process_single_vtc_entry(vtc_entry, parameters_dict)
                        if result and not result.get('error'):
                            all_results.append(result)


                # Step 5: Store results and export to S3 (consolidated operation)
                storage_summary = {"status": "skipped"}
                stored_ids = []

                if store_results and all_results:
                    export_metadata = {
                        "feature": feature or "",
                        "platform": platform or "",
                        "partner": partner or "",
                        "group": group or "",
                        "compare_date": compare_date or "",
                        "total_results": len(all_results)
                    }
                    storage_summary = self.storage_manager.store_and_export(
                        results=all_results,
                        parameters=export_metadata,
                        export_to_s3=export_to_s3
                    )
                    stored_ids = storage_summary.get('documentdb', {}).get('stored_ids', [])

                # Collect database query statistics
                database_stats = self.data_fetcher.get_query_statistics()
                
                # Log database performance summary
                log_operation(
                    "DATABASE PERFORMANCE SUMMARY",
                    details={
                        "total_queries": database_stats["total_queries"],
                        "total_duration_seconds": database_stats["total_duration_seconds"],
                        "average_query_ms": database_stats["average_query_ms"],
                        "vtc_entries_processed": len(vtc_entries),
                        "expected_queries_with_optimization": 2,  # 1 VTC + 1 bulk daily_metrics
                        "actual_vs_expected_ratio": f"{database_stats['total_queries']}x"
                    },
                    status="info"
                )
                
                # Apply HierarchyConsolidator and SmartHierarchyFixer to results before returning
                # This ensures both structural consolidation and semantic ordering are correct
                fixed_results = all_results.copy()

                # Only apply fix for hierarchical features
                if feature in ['speed_test', 'crashes', 'web_config', 'app_errors']:
                    if feature == 'crashes':
                        self.logger.info(
                            "🔍 Hierarchical processing skipped for crashes to preserve raw reconstructed slices"
                        )
                        fixed_results = all_results
                        response = {
                            "status": "success",
                            "total_results": len(all_results),
                            "results": fixed_results,
                            "stored_ids": stored_ids,
                            "schema_version": self.schema.SCHEMA_VERSION,
                            "storage_summary": storage_summary,
                            "database_statistics": database_stats
                        }

                        span.set_attribute("total_vtc_entries", len(vtc_entries) if 'vtc_entries' in locals() else 0)
                        span.set_attribute("total_results", len(all_results) if 'all_results' in locals() else 0)
                        span.set_attribute("analysis_status", "success")
                        span.set_attribute("total_database_queries", database_stats["total_queries"])

                        return response

                    self.logger.info(f"🔍 Applying hierarchical processing to {len(fixed_results)} {feature} results")

                    from shared.ATA.schema.smart_hierarchy_fixer import SmartHierarchyFixer
                    from shared.ATA.schema.hierarchy_consolidator import HierarchyConsolidator

                    consolidator = HierarchyConsolidator(logger=self.logger)
                    fixer = SmartHierarchyFixer(logger=self.logger)

                    consolidations_applied = 0
                    fixes_applied = 0
                    for i, result in enumerate(fixed_results):
                        if 'parameters' in result and isinstance(result['parameters'], dict):
                            # Debug: Log sample of original structure
                            if i == 0:  # Log first result for debugging
                                params = result.get('parameters', {})
                                for param_key, param_val in params.items():
                                    if isinstance(param_val, dict) and 'levelone' in param_val:
                                        levelone = param_val.get('levelone', [])
                                        if levelone and len(levelone) > 0:
                                            l1_item = levelone[0]
                                            l1_param = l1_item.get('parameter', 'N/A')
                                            self.logger.info(f"🔍 DEBUG BEFORE FIX: {param_key} → Level1: {l1_param}")

                                            if 'leveltwo' in l1_item:
                                                l2_items = l1_item.get('leveltwo', [])
                                                if l2_items and len(l2_items) > 0:
                                                    l2_param = l2_items[0].get('parameter', 'N/A')
                                                    self.logger.info(f"🔍 DEBUG BEFORE FIX: → Level2: {l2_param}")

                                                    if 'levelthree' in l2_items[0]:
                                                        l3_items = l2_items[0].get('levelthree', [])
                                                        if l3_items and len(l3_items) > 0:
                                                            l3_param = l3_items[0].get('parameter', 'N/A')
                                                            self.logger.info(f"🔍 DEBUG BEFORE FIX: → Level3: {l3_param}")

                            try:
                                original_params = result['parameters']

                                # Step 1: Consolidate duplicate entries
                                consolidated_params = consolidator.consolidate(original_params)
                                if consolidated_params != original_params:
                                    consolidations_applied += 1
                                    self.logger.debug(f"📋 Consolidated duplicates for result {i}")

                                # Step 2: Fix semantic ordering
                                fixed_params = fixer.detect_and_fix(consolidated_params)
                                if fixed_params != consolidated_params:
                                    fixes_applied += 1
                                    self.logger.debug(f"✅ Fixed semantic ordering for result {i}")

                                # Update result if any changes were made
                                if fixed_params != original_params:
                                    # Create a copy to avoid modifying original
                                    fixed_result = result.copy()
                                    fixed_result['parameters'] = fixed_params
                                    fixed_results[i] = fixed_result

                                    # Debug: Log sample of fixed structure
                                    if i == 0:  # Log first result after fix
                                        for param_key, param_val in fixed_params.items():
                                            if isinstance(param_val, dict) and 'levelone' in param_val:
                                                levelone = param_val.get('levelone', [])
                                                if levelone and len(levelone) > 0:
                                                    l1_item = levelone[0]
                                                    l1_param = l1_item.get('parameter', 'N/A')
                                                    self.logger.info(f"🔍 DEBUG AFTER FIX: {param_key} → Level1: {l1_param}")

                                                    if 'leveltwo' in l1_item:
                                                        l2_items = l1_item.get('leveltwo', [])
                                                        if l2_items and len(l2_items) > 0:
                                                            l2_param = l2_items[0].get('parameter', 'N/A')
                                                            self.logger.info(f"🔍 DEBUG AFTER FIX: → Level2: {l2_param}")

                                                            if 'levelthree' in l2_items[0]:
                                                                l3_items = l2_items[0].get('levelthree', [])
                                                                if l3_items and len(l3_items) > 0:
                                                                    l3_param = l3_items[0].get('parameter', 'N/A')
                                                                    self.logger.info(f"🔍 DEBUG AFTER FIX: → Level3: {l3_param}")
                                else:
                                    self.logger.debug(f"🔍 DEBUG: No fix needed for result {i}")

                            except Exception as e:
                                self.logger.error(f"🔍 DEBUG ERROR: Failed to fix hierarchy for result {i}: {e}")
                                import traceback
                                self.logger.error(f"🔍 DEBUG TRACEBACK: {traceback.format_exc()}")
                                # Keep original if fixing fails

                    self.logger.info(
                        f"✅ Hierarchical processing complete: "
                        f"Consolidated {consolidations_applied} duplicates, "
                        f"Fixed {fixes_applied} semantic issues in {len(fixed_results)} results"
                    )
                else:
                    self.logger.debug(f"Hierarchical processing skipped - feature '{feature}' is not hierarchical")

                response = {
                    "status": "success",
                    "total_results": len(all_results),
                    "results": fixed_results,  # Return fixed results
                    "stored_ids": stored_ids,
                    "schema_version": self.schema.SCHEMA_VERSION,
                    "storage_summary": storage_summary,
                    "database_statistics": database_stats
                }

                # Update span with results
                span.set_attribute("total_vtc_entries", len(vtc_entries) if 'vtc_entries' in locals() else 0)
                span.set_attribute("total_results", len(all_results) if 'all_results' in locals() else 0)
                span.set_attribute("analysis_status", "success")
                span.set_attribute("total_database_queries", database_stats["total_queries"])

                return response

            except Exception as e:
                # Update span with error
                span.set_attribute("analysis_status", "error")
                span.set_attribute("error_message", str(e))

                import traceback
                error_traceback = traceback.format_exc()

                # Enhanced error logging for type errors
                error_details = str(e)
                if "supported between" in error_details:
                    log_operation(
                        "TYPE ERROR TRACEBACK",
                        details={
                            "error": error_details,
                            "traceback_lines": error_traceback.split('\n')[-10:]  # Last 10 lines
                        },
                        status="error"
                    )

                log_operation(
                    "ATA main service analysis error",
                    details=error_details,
                    status="error"
                )
                return {"status": "error", "error": str(e), "traceback": error_traceback, "results": []}

    def run_production_ata_analysis(
        self,
        feature: str,
        platform: Optional[str] = None,
        partner: Optional[str] = None,
        group: Optional[str] = None,
        compare_date: Optional[str] = None,
        store_results: bool = True,
        export_to_s3: bool = True,
        _debug_max_vtcs: Optional[int] = None,
        _debug_profile: bool = False,
    ) -> Dict[str, Any]:
        """
        Main entry point for production ATA analysis.
        Delegates to run_analysis method with modular architecture.
        """
        return self.run_analysis(
            feature=feature,
            platform=platform,
            partner=partner,
            group=group,
            compare_date=compare_date,
            store_results=store_results,
            export_to_s3=export_to_s3,
            _debug_max_vtcs=_debug_max_vtcs,
            _debug_profile=_debug_profile,
        )

    def _aggregate_vtc_requirements(self, vtc_entries: List[Dict], feature: str = None) -> Dict[str, Any]:
        """
        Aggregate all unique versions from VTC entries for bulk fetching.
        This eliminates the N+1 query pattern by collecting all versions upfront.
        
        Args:
            vtc_entries: List of VTC entry dictionaries
            feature: Feature name (optional) - used for feature-specific processing
            
        Returns:
            Dictionary containing:
            - all_versions: Set of all unique versions (expanded from compound versions)
            - version_mapping: Maps individual versions to original compound versions
        """
        all_versions = set()
        version_mapping = {}  # Maps individual versions back to compound versions
        compound_version_count = 0
        total_versions_collected = 0
        
        for vtc_entry in vtc_entries:
            # Handle base version (including compound versions)
            base_version = vtc_entry.get('base_version', '')
            if base_version:
                total_versions_collected += 1
                
                # For XfinityWifi_Tonnage, convert to uppercase to match daily_metrics storage
                if feature == 'XfinityWifi_Tonnage':
                    base_version_for_query = base_version.upper()
                else:
                    base_version_for_query = base_version
                
                if " + " in base_version:
                    compound_version_count += 1
                    # Split compound version into individual versions
                    individual_versions = [v.strip() for v in base_version.split(" + ")]
                    # For XfinityWifi_Tonnage, convert each component to uppercase
                    if feature == 'XfinityWifi_Tonnage':
                        individual_versions = [v.upper() for v in individual_versions]
                    all_versions.update(individual_versions)
                    # Map each individual version back to the compound version
                    for individual_version in individual_versions:
                        if individual_version not in version_mapping:
                            version_mapping[individual_version] = []
                        version_mapping[individual_version].append(base_version)
                else:
                    all_versions.add(base_version_for_query)
                    if base_version_for_query not in version_mapping:
                        version_mapping[base_version_for_query] = []
                    version_mapping[base_version_for_query].append(base_version)
            
            # Handle compare version (including compound versions)
            compare_version = vtc_entry.get('compare_version', '')
            if compare_version:
                total_versions_collected += 1
                
                # For XfinityWifi_Tonnage, convert to uppercase to match daily_metrics storage
                if feature == 'XfinityWifi_Tonnage':
                    compare_version_for_query = compare_version.upper()
                else:
                    compare_version_for_query = compare_version
                
                if " + " in compare_version:
                    compound_version_count += 1
                    # Split compound version into individual versions
                    individual_versions = [v.strip() for v in compare_version.split(" + ")]
                    # For XfinityWifi_Tonnage, convert each component to uppercase
                    if feature == 'XfinityWifi_Tonnage':
                        individual_versions = [v.upper() for v in individual_versions]
                    all_versions.update(individual_versions)
                    # Map each individual version back to the compound version
                    for individual_version in individual_versions:
                        if individual_version not in version_mapping:
                            version_mapping[individual_version] = []
                        version_mapping[individual_version].append(compare_version)
                else:
                    all_versions.add(compare_version_for_query)
                    if compare_version_for_query not in version_mapping:
                        version_mapping[compare_version_for_query] = []
                    version_mapping[compare_version_for_query].append(compare_version)
        
        # Remove empty strings from versions
        all_versions.discard('')
        
        # Log aggregation results
        log_details = {
            "total_versions_from_vtc": total_versions_collected,
            "unique_versions_for_bulk_query": len(all_versions),
            "compound_versions_found": compound_version_count,
            "note": "All VTC entries will be processed individually"
        }

        # Add note about uppercase conversion for XfinityWifi_Tonnage
        if feature == 'XfinityWifi_Tonnage':
            log_details["uppercase_conversion"] = "Applied to all versions for XfinityWifi_Tonnage to match daily_metrics storage"

        log_operation(
            "VTC VERSION COLLECTION FOR BULK QUERY",
            details=log_details,
            status="info",
            total_vtc_entries=len(vtc_entries)
        )
        
        return {
            "all_versions": all_versions,
            "version_mapping": version_mapping
        }
    
    


# Enhanced factory function for external use
def create_ata_main_service(connection_manager: Optional[ConnectionManager] = None) -> ATAMainService:
    """
    Create ATA main service instance

    Args:
        connection_manager: Optional connection manager for dependency injection (used in testing)

    Returns:
        ATAMainService instance
    """
    return ATAMainService(connection_manager=connection_manager)
