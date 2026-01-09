"""
Simplified Lambda Handler - ATA Analysis Only
Handles scheduled ATA analysis events with compare_date and feature parameters
"""
import os
import json
import sys
import time
import functools
import uuid
import datetime
from typing import Dict, Any, List, Optional, Union

# AWS Lambda Powertools Logger
try:
    from src.utils.logger import logger, correlation_paths, log_operation as log_op, metrics, is_debug_enabled, apply_cloudwatch_suppression
    POWERTOOLS_AVAILABLE = True
except ImportError:
    from utils.logger import logger, correlation_paths, log_operation as log_op, metrics, is_debug_enabled, apply_cloudwatch_suppression
    POWERTOOLS_AVAILABLE = True

# AWS Lambda Powertools Metrics
try:
    from aws_lambda_powertools import Metrics
    from aws_lambda_powertools.metrics import MetricUnit
    METRICS_AVAILABLE = True
except ImportError:
    # Fallback if Metrics not available
    METRICS_AVAILABLE = False
    class Metrics:
        def __init__(self, **kwargs):
            self.service = kwargs.get('service', 'ata-analysis')
        def add_metric(self, **kwargs):
            pass
        def add_dimension(self, **kwargs):
            pass
        def log_metrics(self, **kwargs):
            def decorator(func):
                return func
            return decorator
    class MetricUnit:
        Count = "Count"
        Seconds = "Seconds"
        Milliseconds = "Milliseconds"

# Initialize metrics with default service name
metrics = Metrics(service="ata-analysis", namespace="ATA")

# OpenTelemetry - Layer-exclusive mode
# OTEL is handled entirely by the Comcast otel-generic-lambda-LAYER when OTEL_LAYER_ENABLED=true.
# ATA does NOT initialize OTEL providers - it only logs normally and the layer exports to OTLP.
from shared.ATA.observability.generic_otel_config import (
    log_ata_operation, is_otel_layer_enabled
)

# OTEL context helpers (no-op if layer unavailable)
try:
    from otel_lambda import set_ata_context, clear_ata_context
    OTEL_CONTEXT_AVAILABLE = True
except Exception:  # pragma: no cover - layer not present in some environments
    def set_ata_context(**kwargs):
        return None
    def clear_ata_context():
        return None
    OTEL_CONTEXT_AVAILABLE = False

# Unified ATA context builder for consistent correlation fields
try:
    from shared.ATA.observability.ata_context_builder import build_ata_context
    CONTEXT_BUILDER_AVAILABLE = True
except ImportError:
    # Fallback if context builder not available
    def build_ata_context(*args, **kwargs):
        return {}
    CONTEXT_BUILDER_AVAILABLE = False

# =============================
# OTEL Layer Initialization (Fail-Closed)
# =============================
_otel_instance = None

def _initialize_otel_layer():
    """Initialize OTEL layer. Fail-closed: raises if enabled but unavailable."""
    global _otel_instance
    
    # PERF: Increase OTEL batch queue limits to handle high-volume features (e.g., all_issues_error_compare).
    # The default queue size is 2048, which overflows when processing ~22k markers in a burst, causing drops.
    # MEMORY WARNING: A queue of 50k records can consume ~200MB of RAM. Safe for this 10GB Lambda.
    os.environ.setdefault('OTEL_BLRP_MAX_QUEUE_SIZE', '100000')       # Hold up to 50k pending logs
    os.environ.setdefault('OTEL_BLRP_MAX_EXPORT_BATCH_SIZE', '1024') # Export larger batches (default 512)
    os.environ.setdefault('OTEL_BLRP_SCHEDULE_DELAY', '1000')        # Flush every 1s (default 5000ms)
    
    enabled = os.environ.get("OTEL_LAYER_ENABLED", "").lower() in ("1", "true")
    if not enabled:
        print("[OTEL] Disabled - OTEL_LAYER_ENABLED not set")
        return None
    
    # FAIL-CLOSED: If enabled, layer MUST work
    try:
        print("[OTEL] Importing otel_lambda...")
        from otel_lambda import OTEL_GENERIC_LAMBDA
        print("[OTEL] Import successful, initializing...")
        _otel_instance = OTEL_GENERIC_LAMBDA()
        print("[OTEL] Instance created, instrumenting...")
        _otel_instance.instrument()
        print("[OTEL] Layer initialized successfully")
        return _otel_instance
    except ImportError as e:
        import traceback
        raise RuntimeError(f"OTEL_LAYER_ENABLED=true but layer not available: {e}\n{traceback.format_exc()}")
    except Exception as e:
        import traceback
        raise RuntimeError(f"OTEL_LAYER_ENABLED=true but init failed ({type(e).__name__}): {e}\n{traceback.format_exc()}")

# Initialize at cold start
_otel_instance = _initialize_otel_layer()
otel_available = _otel_instance is not None

# =============================
# CloudWatch Suppression (AFTER OTEL init)
# =============================
# Re-apply suppression after OTEL layer initializes to catch all handlers
# Lambda runtime and OTEL layer add handlers that need to be configured
apply_cloudwatch_suppression()

# =============================
# Environment Setup
# =============================
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))

for path in [current_dir, parent_dir, project_root]:
    if path not in sys.path:
        sys.path.insert(0, path)

# =============================
# Local Application Imports
# =============================
try:
    # Try Lambda deployment structure first
    from src.utils.s3_ata_exporter import create_s3_ata_exporter
except ImportError:
    # Fallback to local development structure
    from utils.s3_ata_exporter import create_s3_ata_exporter

# ATA modules (these should work in both environments)
from shared.ATA.ata_main_service import create_ata_main_service
from shared.ATA.ata_result_schema import ATAResultSchema

# Date utilities for MongoDB queries (required for ATA production functionality)
try:
    from src.utils.date_utils import process_date_fields_in_query
except ImportError:
    from utils.date_utils import process_date_fields_in_query

# =============================
# Production Configuration
# =============================
production_ata_available = True
s3_ata_export_available = True


# =============================
# Decorators for cleaner code
# =============================
def log_operation(operation_name: str):
    """Decorator to log operation timing and status using Powertools Logger"""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            start_time = time.time()
            logger.info(f"🚀 {operation_name} - START")
            try:
                result = func(*args, **kwargs)
                duration = time.time() - start_time
                logger.info(f"✅ {operation_name} - SUCCESS", extra={"duration_seconds": duration})
                return result
            except Exception as e:
                duration = time.time() - start_time
                logger.error(f"❌ {operation_name} - ERROR", extra={"error": str(e), "duration_seconds": duration})
                raise
        return wrapper
    return decorator


# Simplified Lambda Application Class
# =============================
class ATALambdaApplication:
    """Simplified application class handling only ATA analysis operations"""
    
    def __init__(self):
        # Initialize data layer components for ATA operations
        from shared.ATA.data_layer.connection_manager import ConnectionManager
        from shared.ATA.data_layer.data_fetcher import DataFetcher
        
        # Use print instead of logger since service name isn't set yet during initialization
        print("🔧 INITIALIZING: Creating ConnectionManager")
        self.connection_manager = ConnectionManager()
        self.data_fetcher = DataFetcher(self.connection_manager)
    
    # =============================
    # VTC ATA Analysis Operations
    # =============================
    @log_operation("VTC ATA Analysis")
    def process_vtc_ata_analysis(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Process VTC-based ATA analysis with complete feature parity and comprehensive logging"""
        
        # Generate correlation ID for request tracing
        correlation_id = str(uuid.uuid4())
        start_time = datetime.datetime.utcnow()
        
        # Log start of analysis with Generic OTEL
        log_ata_operation(
            "INFO",
            "Starting VTC ATA analysis",
            correlation_id=correlation_id,
            feature=event.get('feature', 'unknown'),
            platform=event.get('platform', 'all'),
            partner=event.get('partner', 'all'),
            compare_date=event.get('compare_date', 'unknown'),
            store_results=event.get('store_results', True),
            event_type="vtc_ata_start"
        )
        
        log_op("🚀 VTC ATA EVENT START: Beginning VTC-based ATA analysis event processing", 
                 correlation_id=correlation_id)
        
        # Consolidated event log with structured data
        event_summary = {
            "event_type": "vtc_ata",
            "compare_date": event.get("compare_date"),
            "platform": event.get("platform"),
            "partner": event.get("partner"),
            "group": event.get("group"),
            "feature": event.get("feature"),
            "store_results": event.get("store_results", True),
            "correlation_id": correlation_id
        }
        # Remove None values for cleaner log
        event_summary = {k: v for k, v in event_summary.items() if v is not None}
        log_op("📋 Raw event received", **event_summary)
        
        if not production_ata_available:
            error_message = "VTC-based ATA analysis not available. Missing ATA main service."
            log_op(
                "Dependency check failed",
                details={"ata_main_service": production_ata_available},
                status="error"
            )
            return self._error_response(error_message, 500)
        
        log_op("✅ DEPENDENCY CHECK PASSED: All required modules available")
        
        # Extract and validate parameters
        log_op("🔧 STEP 1: Extracting parameters from event...")
        params = self._extract_ata_parameters(event)
        vtc_params = event.get('vtcParams', {})
        
        # Consolidated parameter summary
        param_summary = {
            "feature": params.get('feature'),  # Required parameter
            "platform": params.get('platform') or "all_platforms", 
            "compare_date": params.get('compare_date'),
            "partner": params.get('partner') or "all_partners",
            "group": params.get('group') or "all_groups",
            "store_results": params.get('store_results')
        }
        log_op("✅ STEP 1 SUCCESS: Parameter extraction completed", details=param_summary)
        
        # Validate required parameters
        log_op("🔧 STEP 2: Validating required parameters...")
        validation_errors = []
        
        if not params.get('compare_date'):
            validation_errors.append("Compare date is required")
        if not params.get('feature'):
            validation_errors.append("Feature is required")
            
        if validation_errors:
            error_message = f"Parameter validation failed: {', '.join(validation_errors)}"
            log_op(
                "STEP 2 FAILED: Parameter validation errors",
                details=validation_errors,
                status="error"
            )
            return self._error_response(error_message, 400)
        
        log_op("✅ STEP 2 SUCCESS: All required parameters validated", 
                                     details={"compare_date": params.get('compare_date'), "feature": params.get('feature')})
        
        try:
            # Create refactored ATA main service
            log_op("🔧 STEP 3: Creating ATA main service...")
            try:
                analyzer = create_ata_main_service()  # No need to pass handler with Generic OTEL
                log_op("✅ STEP 3 SUCCESS: ATA main service created successfully")
            except Exception as e:
                error_message = f"Failed to create ATA main service: {str(e)}"
                log_op(
                    "STEP 3 FAILED: ATA main service creation error",
                    details=str(e),
                    status="error"
                )
                return self._error_response(error_message, 500)
            
            # Run VTC-based ATA analysis
            log_op("🔧 STEP 4: Executing VTC-based ATA analysis...")
            # Consolidated analysis configuration log
            config = {
                "feature": params.get('feature'),  # Required parameter
                "platform": params.get('platform') or "None", 
                "compare_date": params.get('compare_date'),
                "store_results": params.get('store_results'),
                "partner_filter": params.get('partner') or "None",
                "group_filter": params.get('group') or "None",
                "correlation_id": correlation_id
            }
            log_op("📋 Analysis configuration", **config)
            
            # Track analysis execution time
            analysis_start_time = time.time()
            
            results = analyzer.run_production_ata_analysis(**params)
            
            # Log completion with performance metrics
            log_op("✅ STEP 4 SUCCESS: VTC-based ATA analysis completed")
            
            duration = time.time() - analysis_start_time
            logger.info("Analysis completed", extra={
                "duration_seconds": duration,
                "total_results": results.get('total_results', 0)
            })
            
            # Log completion with Generic OTEL
            log_ata_operation(
                "INFO",
                "VTC ATA analysis completed successfully",
                correlation_id=correlation_id,
                duration_seconds=duration,
                total_results=results.get('total_results', 0),
                status=results.get('status', 'unknown'),
                # Correlation fields for Grafana dashboard filtering
                feature=params.get('feature'),
                partner=params.get('partner') or 'all',
                platform=params.get('platform') or 'all',
                compare_date=params.get('compare_date'),
                run_id=correlation_id,
                event_type="vtc_ata_complete"
            )
            
            # Track key business and performance metrics
            if results:
                total_results = results.get('total_results', 0)
                vtc_count = len(vtc_params.get('vtc_entries', []))
                
                # Business metrics
                metrics.add_metric(name="AnalysisResults", unit=MetricUnit.Count, value=total_results)
                metrics.add_metric(name="VTCProcessed", unit=MetricUnit.Count, value=vtc_count)
                
                # Performance metrics
                metrics.add_metric(name="AnalysisDuration", unit=MetricUnit.Seconds, value=duration)
                
                # Database metrics
                database_stats = results.get('database_statistics', {})
                if database_stats:
                    metrics.add_metric(name="DatabaseQueries", unit=MetricUnit.Count, 
                                     value=database_stats.get('total_queries', 0))
                    metrics.add_metric(name="DatabaseDuration", unit=MetricUnit.Seconds, 
                                     value=database_stats.get('total_duration_seconds', 0))
                
                # Storage metrics
                storage_summary = results.get('storage_summary', {})
                if storage_summary:
                    stored_count = storage_summary.get('stored', 0)
                    metrics.add_metric(name="DocumentsStored", unit=MetricUnit.Count, value=stored_count)
                    
                    # Track storage failures
                    if storage_summary.get('failed', 0) > 0:
                        metrics.add_metric(name="StorageFailures", unit=MetricUnit.Count, 
                                         value=storage_summary.get('failed', 0))
                
                # Track analysis status
                if results.get('status') == 'error':
                    metrics.add_metric(name="AnalysisErrors", unit=MetricUnit.Count, value=1)
                else:
                    metrics.add_metric(name="AnalysisSuccess", unit=MetricUnit.Count, value=1)
            
            # Process and validate results
            log_op("🔧 STEP 5: Processing analysis results...")
            analysis_status = results.get('status', 'unknown')
            total_results = results.get('total_results', 0)
            stored_ids = results.get('stored_ids', [])
            
            log_op(
                "Analysis results summary",
                details={"status": analysis_status, "total_results": total_results, "stored_ids": stored_ids},
                # Structured numeric fields for Grafana dashboards
                ata_status=analysis_status,
                ata_total_results=total_results,
                ata_stored_count=len(stored_ids) if stored_ids else 0,
                # Correlation fields for Grafana dashboard filtering
                feature=params.get('feature'),
                partner=params.get('partner') or 'all',
                platform=params.get('platform') or 'all',
                compare_date=params.get('compare_date'),
                run_id=correlation_id,
                status="info"
            )
            
            # Check for schema validation issues in results
            if results.get('schema_validation_errors'):
                validation_errors = results.get('schema_validation_errors', [])
                log_op(
                    "Schema validation issues detected",
                    details={"errors": validation_errors},
                    status="warning"
                )
            
            if analysis_status == 'error':
                error_message = results.get('error', 'Unknown analysis error')
                error_traceback = results.get('traceback')
                log_op(
                    "Analysis returned error status",
                    details={"error": error_message, **({"traceback": error_traceback} if error_traceback else {})},
                    status="error"
                )
                
                # Check if it's a schema-related error
                if 'schema' in error_message.lower() or 'validation' in error_message.lower():
                    return self._error_response(f'Schema validation failed: {error_message}', 422)
                else:
                    return self._error_response(f'Analysis failed: {error_message}', 500)
            
            if total_results == 0:
                log_op(
                    "Analysis completed but returned 0 results",
                    details={
                        "possible_causes": [
                            "No VTC entries found for the specified criteria",
                            "No matching data in daily_metrics collection",
                            "Date/version/partner mismatch between VTC and daily_metrics",
                            "Schema validation failures excluding all results"
                        ]
                    },
                    status="warning"
                )
            else:
                log_op(
                    "Analysis results processed successfully",
                    details={"total_results": total_results},
                    status="success"
                )

            # S3 export is now handled by StorageManager in the ATA main service
            # Extract S3 export result from the storage_summary if available
            s3_export_result = results.get('storage_summary', {}).get('s3_export')
            if s3_export_result:
                log_op("ℹ️  STEP 5.5: S3 export handled by StorageManager", 
                                             details={"status": s3_export_result.get('status', 'unknown')})
            
            # Prepare response
            log_op("🔧 STEP 6: Preparing response...")
            # Extract database statistics from results
            database_stats = results.get('database_statistics', {})
            
            response_body = {
                'message': 'VTC-based ATA analysis completed',
                'analysis_type': 'vtc_based_ata',
                'schema_version': ATAResultSchema.SCHEMA_VERSION,
                'analysis_summary': {
                    'status': analysis_status,
                    'total_results': total_results,
                    'stored_document_ids': stored_ids
                },
                'duration_seconds': duration,
                'correlation_id': correlation_id,
                'database_statistics': database_stats
            }
            
            # Add full results if requested
            if vtc_params.get('include_full_results', False):
                response_body['full_results'] = results.get('results', [])
            else:
                response_body['full_results'] = []
            
            # Add schema validation info
            if results.get('schema_validation_errors'):
                response_body['schema_validation'] = {
                    'has_validation_errors': True,
                    'validation_errors': results.get('schema_validation_errors', []),
                    'excluded_results_count': results.get('excluded_results_count', 0)
                }
            else:
                response_body['schema_validation'] = {
                    'has_validation_errors': False,
                    'all_results_valid': True
                }
            
            # Add S3 export info with complete details
            if s3_export_result:
                response_body['s3_export'] = {
                    'status': s3_export_result.get('status', 'unknown'),
                    's3_uri': s3_export_result.get('s3_uri'),
                    'file_size': s3_export_result.get('file_size', 0),
                    'filename': s3_export_result.get('filename'),
                    'export_timestamp': s3_export_result.get('export_timestamp'),
                    'total_results_exported': s3_export_result.get('total_results', 0),
                    'store_results_requested': params.get('store_results', True)
                }
                
                # Add error details if export failed
                if s3_export_result.get('status') == 'error':
                    response_body['s3_export']['error_type'] = s3_export_result.get('error_type')
                    response_body['s3_export']['error_message'] = s3_export_result.get('error_message')
                elif s3_export_result.get('status') == 'skipped':
                    response_body['s3_export']['reason'] = s3_export_result.get('reason')
            else:
                # Determine why S3 export was not attempted
                if not params.get('store_results', True):
                    skip_reason = 'S3 export disabled - store_results not set to true in event'
                elif not s3_ata_export_available:
                    skip_reason = 'S3 export functionality not available'
                elif results.get('total_results', 0) == 0:
                    skip_reason = 'No results to export'
                else:
                    skip_reason = 'S3 export conditions not met'
                    
                response_body['s3_export'] = {
                    'status': 'not_attempted',
                    'reason': skip_reason,
                    'store_results_requested': params.get('store_results', True),
                    'results_available': results.get('total_results', 0) > 0,
                    's3_functionality_available': s3_ata_export_available
                }
            
            log_op("✅ STEP 6 SUCCESS: Response prepared")
            
            # Consolidated response summary log
            response_summary = {
                "status": analysis_status,
                "total_results": total_results,
                "stored_results": len(stored_ids),
                "store_results": params.get('store_results'),
                "include_full_results": vtc_params.get('include_full_results', False),
                "schema_version": ATAResultSchema.SCHEMA_VERSION,
                "database_queries": database_stats.get('total_queries', 0),
                "database_duration_seconds": database_stats.get('total_duration_seconds', 0)
            }
            
            # Add schema validation status
            if results.get('schema_validation_errors'):
                response_summary["schema_validation_errors"] = len(results.get('schema_validation_errors', []))
            else:
                response_summary["schema_validation"] = "all_valid"
            
            # Add S3 export status
            if s3_export_result is not None:
                s3_status = s3_export_result.get('status', 'unknown')
                response_summary["s3_export_status"] = s3_status
                if s3_status == 'success':
                    response_summary["s3_uri"] = s3_export_result.get('s3_uri', 'N/A')
                elif s3_status in ['skipped', 'error']:
                    response_summary["s3_reason"] = s3_export_result.get('reason') or s3_export_result.get('error_message', 'Unknown')
            elif params.get('store_results'):
                response_summary["s3_export_status"] = "not_attempted"
            else:
                response_summary["s3_export_status"] = "disabled"
            
            log_op(
                "Response summary",
                details=response_summary,
                # Structured numeric fields for Grafana dashboards
                ata_status=analysis_status,
                ata_total_results=total_results,
                ata_stored_results=len(stored_ids),
                ata_database_queries=database_stats.get('total_queries', 0),
                ata_database_duration_seconds=round(database_stats.get('total_duration_seconds', 0), 3),
                ata_s3_export_status=response_summary.get("s3_export_status", "unknown"),
                # Correlation fields for Grafana dashboard filtering
                # These fields enable filtering across all panels using the same variables
                feature=params.get('feature'),
                partner=params.get('partner') or 'all',
                platform=params.get('platform') or 'all',
                compare_date=params.get('compare_date'),
                run_id=correlation_id,  # Use correlation_id as run_id for this summary log
                status="info"
            )
            
            # Log final database performance statistics
            if database_stats:
                log_op(
                    "📊 DATABASE QUERY STATISTICS",
                    details={
                        "total_queries_executed": database_stats.get('total_queries', 0),
                        "total_query_duration_seconds": database_stats.get('total_duration_seconds', 0),
                        "average_query_ms": database_stats.get('average_query_ms', 0),
                        "queries_per_second": database_stats.get('queries_per_second', 0),
                        "optimization_effectiveness": f"{2}/{database_stats.get('total_queries', 0)} queries (expected/actual)"
                    },
                    status="info"
                )
            
            log_op("🎉 VTC ATA EVENT SUCCESS: VTC-based ATA analysis event completed successfully")
            
            # Log final success with Generic OTEL
            log_ata_operation(
                "INFO",
                "VTC ATA event completed successfully",
                correlation_id=correlation_id,
                total_results=results.get('total_results', 0),
                analysis_status=results.get('status', 'unknown'),
                duration_seconds=duration,
                # Correlation fields for Grafana dashboard filtering
                feature=params.get('feature'),
                partner=params.get('partner') or 'all',
                platform=params.get('platform') or 'all',
                compare_date=params.get('compare_date'),
                run_id=correlation_id,
                event_type="vtc_ata_success"
            )
            
            return self._success_response(response_body)
            
        except ValueError as ve:
            # Track schema validation errors
            metrics.add_metric(name="SchemaValidationErrors", unit=MetricUnit.Count, value=1)
            
            # Handle schema validation errors at the top level
            error_message = f"Schema validation error in VTC-based ATA analysis: {str(ve)}"
            log_op(
                "VTC ATA EVENT ERROR - SCHEMA VALIDATION",
                details=str(ve),
                status="error"
            )
            
            # Log error with Generic OTEL
            log_ata_operation(
                "ERROR",
                error_message,
                correlation_id=correlation_id,
                error_type="ValueError",
                error_details=str(ve),
                # Correlation fields for Grafana dashboard filtering
                feature=params.get('feature'),
                partner=params.get('partner') or 'all',
                platform=params.get('platform') or 'all',
                compare_date=params.get('compare_date'),
                run_id=correlation_id,
                event_type="vtc_ata_schema_error"
            )
            
            return self._error_response(error_message, 422)
        except Exception as e:
            # Track general analysis errors
            metrics.add_metric(name="AnalysisErrors", unit=MetricUnit.Count, value=1)
            metrics.add_dimension(name="ErrorType", value=type(e).__name__)
            
            error_message = f"Error in VTC-based ATA analysis: {str(e)}"
            log_op(
                "VTC ATA EVENT ERROR: Unexpected error during event processing",
                details=str(e),
                status="error"
            )
            import traceback
            log_op(
                "Full traceback",
                details=traceback.format_exc(),
                status="error"
            )
            
            # Log error with Generic OTEL
            log_ata_operation(
                "ERROR",
                error_message,
                correlation_id=correlation_id,
                error_type=type(e).__name__,
                error_details=str(e),
                # Correlation fields for Grafana dashboard filtering
                feature=params.get('feature'),
                partner=params.get('partner') or 'all',
                platform=params.get('platform') or 'all',
                compare_date=params.get('compare_date'),
                run_id=correlation_id,
                event_type="vtc_ata_error"
            )
            
            return self._error_response(error_message)
    
    def _extract_ata_parameters(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Extract ATA parameters from event"""
        vtc_params = event.get('vtcParams', {})
        
        
        extracted_params = {
            'feature': event.get('feature', vtc_params.get('feature')),
            'compare_date': event.get('compare_date', vtc_params.get('compare_date')),
            'platform': event.get('platform', vtc_params.get('platform')),
            'partner': event.get('partner', vtc_params.get('partner')),
            'group': event.get('group', vtc_params.get('group')),
            'store_results': event.get('store_results', vtc_params.get('store_results', True)),
            # Debug/profiling flags for performance analysis
            '_debug_max_vtcs': event.get('_debug_max_vtcs'),
            '_debug_profile': event.get('_debug_profile', False),
        }
        
        
        return extracted_params
    
    
    # =============================
    # Utility Methods
    # =============================
    def _success_response(self, body: Any) -> Dict[str, Any]:
        """Create standardized success response"""
        return {
            'statusCode': 200,
            'body': json.dumps(body, default=str)
        }
    
    def _error_response(self, message: str, status_code: int = 500) -> Dict[str, Any]:
        """Create standardized error response"""
        return {
            'statusCode': status_code,
            'body': json.dumps({
                'error': message,
                'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
            })
        }

# =============================
# Main Lambda Handler with AWS Powertools
# =============================
@metrics.log_metrics(capture_cold_start_metric=True)
@logger.inject_lambda_context(
    correlation_id_path=correlation_paths.API_GATEWAY_REST,
    log_event=os.environ.get("LOG_LAMBDA_EVENT", "false").lower() == "true",
    clear_state=True  # Clear logger state between invocations
)
def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Lambda handler supporting MongoDB queries and ATA analysis
    Handles:
    - MongoDB query events: {"queryMongoDB": true}
    - ATA analysis events: {"compare_date": "YYYY-MM-DD", "feature": "feature_name"}
    """
    start_perf = time.perf_counter()
    metrics.add_metric(name="Invocations", unit=MetricUnit.Count, value=1)
    success = False
    # IMMEDIATELY set service name to ensure all logs have correct service
    if event.get('queryMongoDB'):
        service_name = "ata-mongodb-query"
        feature = None
    else:
        feature = event.get('feature', 'unknown')
        service_name = f"ata-{feature}" if feature != 'unknown' else "ata-analysis"
    
    # Set service name IMMEDIATELY for all subsequent logs
    logger.structure_logs(append=True, service=service_name)
    metrics.service = service_name  # Update metrics service name too
    
    # Add dimensions for all metrics
    if feature and feature != 'unknown':
        metrics.add_dimension(name="Feature", value=feature)
    metrics.add_dimension(name="Environment", value=os.environ.get("ENVIRONMENT", "production"))
    
    # Now we can safely use logger with the correct service name
    print(f"🚀 LAMBDA HANDLER START: Beginning Lambda execution")
    print(f"📋 Event keys: {list(event.keys())}")
    print(f"🔧 OTEL Available: {otel_available}")

    # Generate run_id for this invocation (used for correlation)
    run_id = event.get('run_id') or str(uuid.uuid4())

    # Populate OTEL context using unified context builder
    # This ensures ALL correlation fields from the registry are included
    try:
        if CONTEXT_BUILDER_AVAILABLE:
            # Use unified context builder for complete correlation fields
            ata_context = build_ata_context(
                event=event,
                lambda_context=context,
                feature=feature,
                include_ecs=True,
                validate=False,  # Skip validation for production performance
            )
            # Override run_id with our generated one
            ata_context['run_id'] = run_id
            set_ata_context(**ata_context)
        else:
            # Fallback: manual context setting (legacy behavior)
            set_ata_context(
                feature=feature,
                partner=event.get('partner'),
                platform=event.get('platform'),
                compare_date=event.get('compare_date'),
                service_name=service_name,
                run_id=run_id,
                analysis_id=event.get('analysis_id'),
                lambda_request_id=context.aws_request_id if context else None,
            )
    except Exception as ctx_err:
        print(f"[OTEL] ata_context set warning: {ctx_err}")
    
    # Write ATA context beacon for platform extension
    # Extension reads this to correlate platform metrics with ATA runs
    try:
        ata_context_beacon = {
            "feature": feature,
            "partner": event.get('partner'),
            "platform": event.get('platform'),
            "compare_date": event.get('compare_date'),
            "run_id": run_id,
            "request_id": context.aws_request_id if context else None,
            "base_version": event.get('base_version'),
            "compare_version": event.get('compare_version'),
            "service_name": service_name,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        with open('/tmp/ata_context.json', 'w') as f:
            json.dump(ata_context_beacon, f)
    except Exception as beacon_err:
        print(f"[Context Beacon] Write warning: {beacon_err}")
    
    # Log Lambda start with Generic OTEL
    log_ata_operation(
        "INFO",
        "Lambda handler started",
        service_name=service_name,
        event_keys=list(event.keys()),
        lambda_request_id=context.aws_request_id if context else 'no-context',
        event_type="lambda_start"
    )
    
    logger.info(f"🚀 LAMBDA HANDLER START: Processing Lambda event for service: {service_name}")
    
    try:
        app = ATALambdaApplication()
        
        # Check for ATA analysis event (production events)
        if ('compare_date' in event and 'feature' in event) or 'vtcATA' in event or event.get('analysisType') == 'vtc_based':
            logger.info("🎯 EVENT TYPE DETECTED: VTC-based ATA analysis event")
            result = app.process_vtc_ata_analysis(event)
            success = True
            return result
        
        # Unsupported event type
        return app._error_response(
            'Unsupported event type. Supported events: {"compare_date": "YYYY-MM-DD", "feature": "feature_name"} for ATA analysis.',
            400
        )
    except Exception as e:
        # Track error metrics
        metrics.add_metric(name="LambdaErrors", unit=MetricUnit.Count, value=1)
        
        # Log Lambda error with Generic OTEL
        log_ata_operation(
            "ERROR",
            f"Lambda handler error: {str(e)}",
            service_name=service_name,
            error_type=type(e).__name__,
            lambda_request_id=context.aws_request_id if context else 'no-context',
            event_type="lambda_error"
        )
        raise
    finally:
        duration_ms = (time.perf_counter() - start_perf) * 1000.0
        metrics.add_metric(name="DurationMs", unit=MetricUnit.Milliseconds, value=duration_ms)
        if success:
            metrics.add_metric(name="Success", unit=MetricUnit.Count, value=1)

        # Emit structured Lambda health log for Grafana dashboards
        lambda_health = {
            "event.kind": "event",
            "event.category": ["observability"],
            "event.type": ["health"],
            "lambda.invocation_id": context.aws_request_id if context else "no-context",
            "lambda.function_name": getattr(context, "function_name", service_name),
            "lambda.memory_size": getattr(context, "memory_limit_in_mb", "unknown"),
            "lambda.remaining_ms": context.get_remaining_time_in_millis() if context else None,
            "lambda.duration_ms": round(duration_ms, 2),
            "lambda.result": "success" if success else "error",
            "lambda.feature": feature,  # Feature name for filtering in Grafana
        }
        if not success:
            lambda_health["lambda.error_type"] = "unknown"
        logger.info("Lambda health summary", extra=lambda_health)

        # Log Lambda completion
        print("🏁 LAMBDA HANDLER COMPLETE")
        log_ata_operation(
            "INFO",
            "Lambda handler completed",
            service_name=service_name,
            lambda_request_id=context.aws_request_id if context else 'no-context',
            event_type="lambda_complete"
        )

        # Clear OTEL context to avoid warm-start bleed
        try:
            clear_ata_context()
        except Exception as ctx_err:
            print(f"[OTEL] ata_context clear warning: {ctx_err}")
        
        # Clean up context beacon file to avoid stale context on warm starts
        try:
            import os as _os
            if _os.path.exists('/tmp/ata_context.json'):
                _os.remove('/tmp/ata_context.json')
        except Exception:
            pass  # Non-critical
        
        # Flush OTEL telemetry before Lambda freezes (if layer is active)
        if _otel_instance:
            try:
                _otel_instance.flush()
            except Exception as flush_err:
                print(f"[OTEL] Flush warning: {flush_err}")
