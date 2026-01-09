"""
Production logger for ATA system using AWS Lambda PowerTools.
PowerTools is provided via Lambda Layer in production.
All logs are bridged to OTLP when OTEL is configured.

CloudWatch Suppression:
    When OTEL is the primary logging destination, CloudWatch log volume can be
    reduced by setting CLOUDWATCH_LOG_LEVEL to a higher level (e.g., WARNING).
    This configures the stdout StreamHandler to only emit WARNING+ logs while
    OTEL layer captures all logs (including DEBUG/INFO) for Elasticsearch.
    
    Environment Variables:
        LOG_LEVEL: Base logger level - controls what OTEL sees (default: INFO)
        CLOUDWATCH_LOG_LEVEL: stdout handler level - controls CloudWatch (default: same as LOG_LEVEL)
    
    Fallback: Set CLOUDWATCH_LOG_LEVEL=DEBUG to restore full CloudWatch logging if OTEL breaks.
"""
import os
import json
import logging
from typing import Optional, Any, Dict
from functools import wraps

# OTEL bridge - import emit function (lazy to avoid circular imports)
_otel_emit = None
# Shared context for VTC fields - accessible by both logger and OTEL bridge
_shared_vtc_context: Dict[str, Any] = {}

def _get_otel_emit():
    """Lazy load OTEL emit function to avoid circular imports."""
    global _otel_emit
    if _otel_emit is None:
        try:
            from shared.ATA.observability.generic_otel_config import emit_otel_log
            _otel_emit = emit_otel_log
        except ImportError:
            _otel_emit = lambda *args, **kwargs: None
    return _otel_emit

def _get_shared_context() -> Dict[str, Any]:
    """Get the shared VTC context for OTEL bridge."""
    return _shared_vtc_context.copy()


# =============================================================================
# ECS 8.17 Compliance Constants and Helpers
# =============================================================================

# Map PowerTools levels to ECS log.level values
ECS_LOG_LEVELS = {
    'INFO': 'info',
    'ERROR': 'error',
    'WARNING': 'warning', 
    'DEBUG': 'debug'
}

# Core ECS fields for all log emissions
ECS_CORE_FIELDS = {
    'ecs.version': '8.17',
    'event.kind': 'event',
    'event.category': ['process', 'analysis'],
    'event.dataset': 'ata',
    'event.module': 'automated_threshold_analysis'
}

def _add_ecs_fields(log_data: Dict[str, Any]) -> Dict[str, Any]:
    """Add required ECS fields to log data."""
    ecs_data = ECS_CORE_FIELDS.copy()
    
    # Add event categorization based on log level if present
    if 'level' in log_data:
        level = log_data['level'].lower()
        ecs_data.update({
            'event.type': [level],
            'event.outcome': 'success' if level in ['info', 'debug'] else 'failure'
        })
    
    # Add service fields if not already present
    ecs_data.setdefault('service.type', 'analysis')
    ecs_data.setdefault('service.environment', os.environ.get('ENVIRONMENT', 'development'))
    ecs_data.setdefault('service.version', '1.0.0')
    
    # Merge with existing log data
    return {**ecs_data, **log_data}

def _map_log_level_to_ecs(level: str) -> str:
    """Map PowerTools log levels to ECS log.level values."""
    return ECS_LOG_LEVELS.get(level, 'info')

# =============================================================================
# Sanitization Helpers - Convert non-JSON-serializable types to strings
# =============================================================================

def _sanitize_value(value: Any) -> Any:
    """
    Convert non-JSON-serializable types to strings for safe logging.
    
    Handles: MongoDB ObjectId, datetime, bytes, nested dicts/lists.
    """
    if value is None:
        return value
    # Handle MongoDB ObjectId (check by class name to avoid import dependency)
    if hasattr(value, '__class__') and value.__class__.__name__ == 'ObjectId':
        return str(value)
    # Handle datetime objects
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    # Handle bytes
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    # Handle nested dicts recursively
    if isinstance(value, dict):
        return {k: _sanitize_value(v) for k, v in value.items()}
    # Handle lists/tuples recursively
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item) for item in value]
    # Handle sets
    if isinstance(value, set):
        return [_sanitize_value(item) for item in value]
    return value


def _sanitize_dict(d: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Sanitize all values in a dict for safe logging.
    
    Returns empty dict if input is None or not a dict.
    """
    if not d or not isinstance(d, dict):
        return {}
    return {k: _sanitize_value(v) for k, v in d.items()}


# Try to import PowerTools (available via Lambda Layer in production)
try:
    from aws_lambda_powertools import Logger
    from aws_lambda_powertools.logging import correlation_paths
    from aws_lambda_powertools.metrics import Metrics
    POWERTOOLS_AVAILABLE = True
except ImportError:
    POWERTOOLS_AVAILABLE = False
    # Create mock classes for local development
    class Logger:
        """Mock Logger for local development without PowerTools."""
        def __init__(self, **kwargs):
            self.level = kwargs.get('level', 'INFO')
            self.service = kwargs.get('service', 'ata-analysis')
            self.sample_rate = kwargs.get('sample_rate', 0.1)
            self._persistent_keys = {}  # Store context keys

        def info(self, message: str, *args, extra: dict = None, **kwargs):
            self._emit('INFO', message, args, extra, kwargs)

        def error(self, message: str, *args, extra: dict = None, exc_info=None, **kwargs):
            self._emit('ERROR', message, args, extra, kwargs, exc_info)

        def warning(self, message: str, *args, extra: dict = None, **kwargs):
            self._emit('WARNING', message, args, extra, kwargs)

        def debug(self, message: str, *args, extra: dict = None, **kwargs):
            if self.level == 'DEBUG':
                self._emit('DEBUG', message, args, extra, kwargs)

        def _emit(self, level: str, message: str, args: tuple, extra: dict, 
                  context: dict, exc_info=None):
            # Format message with args if provided (printf-style)
            try:
                formatted_msg = message % args if args else message
            except (TypeError, ValueError):
                formatted_msg = message
            
            # Sanitize all inputs
            safe_extra = _sanitize_dict(extra)
            safe_context = _sanitize_dict(context)
            safe_persistent = _sanitize_dict(self._persistent_keys)
            
            # Build log entry with ECS fields
            log_entry = {
                'log.level': _map_log_level_to_ecs(level),  # ECS standard field
                'log.logger': self.service,                  # ECS logger name
                'service.name': self.service,                # ECS service name
                'message': formatted_msg,
                **safe_persistent,
                **safe_extra,
                **safe_context
            }
            
            # Add ECS core fields
            log_entry = _add_ecs_fields(log_entry)
            
            if exc_info:
                import traceback
                log_entry['traceback'] = traceback.format_exc()
            print(json.dumps(log_entry, default=str))
            
            # Bridge to OTEL - include shared VTC context
            otel_emit = _get_otel_emit()
            otel_attrs = _get_shared_context()
            otel_attrs.update(safe_persistent)
            otel_attrs.update(safe_extra)
            otel_attrs.update(safe_context)
            otel_emit(level, formatted_msg, otel_attrs)

        def inject_lambda_context(self, **kwargs):
            """Mock decorator for Lambda context injection."""
            def decorator(func):
                return func
            return decorator

        def set_correlation_id(self, correlation_id: str):
            """Mock method for setting correlation ID."""
            pass

        def append_keys(self, **kwargs):
            """Mock method for appending persistent keys."""
            self._persistent_keys.update(_sanitize_dict(kwargs))

        def remove_keys(self, keys: list):
            """Mock method for removing persistent keys."""
            for key in keys:
                self._persistent_keys.pop(key, None)
    
    # Mock correlation_paths for local development
    class correlation_paths:
        API_GATEWAY_REST = None
    
    # Mock Metrics for local development
    class Metrics:
        def __init__(self, **kwargs):
            pass
        def log_metrics(self, **kwargs):
            def decorator(func):
                return func
            return decorator


class OTELBridgedLogger:
    """
    Wrapper that bridges PowerTools logger to OTLP.
    
    Supports both printf-style args and keyword args:
      - logger.info("Message %s %s", arg1, arg2)
      - logger.info("Message", extra={"key": "value"})
    """
    
    def __init__(self, base_logger):
        self._logger = base_logger
    
    def __getattr__(self, name):
        return getattr(self._logger, name)
    
    def _bridge_to_otel(self, level: str, message: str, extra: dict = None):
        """Bridge log to OTLP with sanitized attributes and ECS fields."""
        otel_emit = _get_otel_emit()
        # Start with shared VTC context (run_id, versions, etc.)
        attrs = _get_shared_context()
        
        # Add ECS fields
        attrs['log.level'] = _map_log_level_to_ecs(level)
        attrs['log.logger'] = self._logger.service
        attrs['service.name'] = self._logger.service
        
        # Layer in extra parameters (already sanitized by caller)
        if extra:
            # Filter out None values - OTEL doesn't allow them as attributes
            filtered_extra = {k: v for k, v in extra.items() if v is not None}
            attrs.update(filtered_extra)
            
        # Add ECS core fields
        attrs = _add_ecs_fields(attrs)
        
        otel_emit(level, message, attrs)
    
    def info(self, message: str, *args, extra: dict = None, **kwargs):
        safe_extra = _sanitize_dict(extra)
        safe_kwargs = _sanitize_dict(kwargs)
        self._logger.info(message, *args, extra=safe_extra, **safe_kwargs)
        # Format message for OTEL if args provided
        try:
            formatted_msg = message % args if args else message
        except (TypeError, ValueError):
            formatted_msg = message
        merged_attrs = {**safe_kwargs, **safe_extra}
        self._bridge_to_otel("INFO", formatted_msg, merged_attrs)
    
    def error(self, message: str, *args, extra: dict = None, exc_info=None, **kwargs):
        safe_extra = _sanitize_dict(extra)
        safe_kwargs = _sanitize_dict(kwargs)
        self._logger.error(message, *args, extra=safe_extra, exc_info=exc_info, **safe_kwargs)
        try:
            formatted_msg = message % args if args else message
        except (TypeError, ValueError):
            formatted_msg = message
        merged_attrs = {**safe_kwargs, **safe_extra}
        self._bridge_to_otel("ERROR", formatted_msg, merged_attrs)
    
    def warning(self, message: str, *args, extra: dict = None, **kwargs):
        safe_extra = _sanitize_dict(extra)
        safe_kwargs = _sanitize_dict(kwargs)
        self._logger.warning(message, *args, extra=safe_extra, **safe_kwargs)
        try:
            formatted_msg = message % args if args else message
        except (TypeError, ValueError):
            formatted_msg = message
        merged_attrs = {**safe_kwargs, **safe_extra}
        self._bridge_to_otel("WARNING", formatted_msg, merged_attrs)
    
    def debug(self, message: str, *args, extra: dict = None, **kwargs):
        safe_extra = _sanitize_dict(extra)
        safe_kwargs = _sanitize_dict(kwargs)
        self._logger.debug(message, *args, extra=safe_extra, **safe_kwargs)
        try:
            formatted_msg = message % args if args else message
        except (TypeError, ValueError):
            formatted_msg = message
        merged_attrs = {**safe_kwargs, **safe_extra}
        self._bridge_to_otel("DEBUG", formatted_msg, merged_attrs)


# Create production logger instance - reused across warm starts
# LOG_LEVEL controls what the base logger allows through (OTEL sees this level and above)
# sample_rate=1.0 ensures all logs are captured (no random sampling)
_base_logger = Logger(
    service=os.environ.get("SERVICE_NAME", "ata-analysis"),
    level=os.environ.get("LOG_LEVEL", "INFO"),
    sample_rate=1.0  # No sampling - all logs go to OTEL/ES
)

# =============================================================================
# CloudWatch Suppression Configuration
# =============================================================================
# Configure stdout handler to suppress INFO/DEBUG from CloudWatch while OTEL
# captures all logs for Elasticsearch. This reduces CloudWatch costs by ~70-80%.
#
# CLOUDWATCH_LOG_LEVEL: Controls what goes to stdout (and thus CloudWatch)
#   - Default: Same as LOG_LEVEL (backward compatible)
#   - Production with OTEL: Set to WARNING to suppress INFO/DEBUG from CloudWatch
#   - Fallback: Set to DEBUG to restore full CloudWatch logging if OTEL breaks

def _validate_log_level(level_name: str, env_var_name: str = "LOG_LEVEL") -> str:
    """
    Validate log level name and warn if invalid.
    
    Returns validated uppercase level name, or "INFO" as fallback.
    """
    valid_levels = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
    upper_level = level_name.upper()
    
    if upper_level not in valid_levels:
        print(f"[WARN] Invalid {env_var_name}='{level_name}'. Valid: {', '.join(valid_levels)}. Defaulting to INFO.")
        return "INFO"
    return upper_level

_cw_level_name = _validate_log_level(
    os.environ.get("CLOUDWATCH_LOG_LEVEL", os.environ.get("LOG_LEVEL", "INFO")),
    "CLOUDWATCH_LOG_LEVEL"
)
_cw_level_numeric = getattr(logging, _cw_level_name, logging.INFO)


class CloudWatchSuppressionFilter(logging.Filter):
    """
    Filter that blocks logs below CLOUDWATCH_LOG_LEVEL from StreamHandlers.
    
    This filter is added to StreamHandlers to prevent DEBUG/INFO logs from
    going to CloudWatch while OTEL captures them for Elasticsearch.
    """
    def __init__(self, min_level: int):
        super().__init__()
        self.min_level = min_level
    
    def filter(self, record: logging.LogRecord) -> bool:
        """Return True to allow log, False to suppress."""
        return record.levelno >= self.min_level


# Global filter instance - reused across all handlers
_suppression_filter = CloudWatchSuppressionFilter(_cw_level_numeric)
_suppression_applied = False


def apply_cloudwatch_suppression() -> None:
    """
    Apply CloudWatch suppression to ALL StreamHandlers on ALL loggers.
    
    This function should be called AFTER OTEL layer initialization to ensure
    all handlers (including those added by Lambda runtime and OTEL) are configured.
    
    Safe to call multiple times - uses a flag to avoid duplicate filters.
    """
    global _suppression_applied
    
    if not _layer_enabled:
        return  # No suppression if OTEL layer not enabled
    
    if _suppression_applied:
        return  # Already applied
    
    try:
        # Configure ALL StreamHandlers across all loggers
        # This catches handlers added by Lambda runtime, OTEL layer, PowerTools, etc.
        
        # 1. Root logger handlers
        root_logger = logging.getLogger()
        for handler in root_logger.handlers:
            if isinstance(handler, logging.StreamHandler):
                handler.addFilter(_suppression_filter)
        
        # 2. PowerTools logger handlers (if available)
        if POWERTOOLS_AVAILABLE:
            for attr in ['_logger', 'logger']:
                if hasattr(_base_logger, attr):
                    underlying = getattr(_base_logger, attr)
                    if hasattr(underlying, 'handlers'):
                        for handler in underlying.handlers:
                            if isinstance(handler, logging.StreamHandler):
                                handler.addFilter(_suppression_filter)
        
        # 3. Suppress third-party loggers at logger level (blocks everywhere)
        _third_party_loggers = [
            'pymongo', 'pymongo.command', 'pymongo.connection', 
            'pymongo.serverSelection', 'pymongo.logger', 'mongo_client',
            'botocore', 'boto3', 'urllib3',
            'opentelemetry', 'opentelemetry.sdk', 'opentelemetry.exporter',
        ]
        for logger_name in _third_party_loggers:
            logging.getLogger(logger_name).setLevel(logging.WARNING)
        
        # 4. Suppress internal ATA loggers at logger level too
        # This is aggressive but necessary since handler filtering isn't reliable
        # OTEL layer captures logs at a lower level, so it should still see them
        _ata_loggers = [
            'shared', 'shared.ATA', 
            'shared.ATA.orchestration', 'shared.ATA.data_layer',
            'shared.ATA.business_logic', 'shared.ATA.schema',
            'shared.ATA.observability',
        ]
        for logger_name in _ata_loggers:
            logging.getLogger(logger_name).setLevel(_cw_level_numeric)
        
        _suppression_applied = True
        
    except Exception as e:
        print(f"[WARN] CloudWatch suppression failed: {e}")

# Only use OTELBridgedLogger when layer is NOT active
# When layer is active, LoggingHandler handles OTEL export - no bridge needed (prevents duplicates)
_layer_enabled = os.environ.get("OTEL_LAYER_ENABLED", "").lower() in ("1", "true")

# Apply initial CloudWatch suppression at module load time
# This catches some handlers, but apply_cloudwatch_suppression() should be called
# AFTER OTEL layer initialization to catch all handlers
if POWERTOOLS_AVAILABLE and _layer_enabled:
    apply_cloudwatch_suppression()

if POWERTOOLS_AVAILABLE and not _layer_enabled:
    # Layer NOT active: use bridge for custom OTEL emission (local dev fallback without layer)
    logger = OTELBridgedLogger(_base_logger)
else:
    # Layer active OR no Powertools: use base logger directly
    # Layer's LoggingHandler will capture and export logs automatically
    logger = _base_logger

# Create metrics instance for CloudWatch metrics
metrics = Metrics(
    service=os.environ.get("SERVICE_NAME", "ata-analysis"),
    namespace="ATA"
)


# Helper function for operational logging (replaces log_operation)
def log_operation(operation: str, details: Optional[Any] = None, 
                  result: Optional[Any] = None, status: str = "info", **kwargs):
    """
    Log operational events with structured context.
    Replaces StructuredLogger.log_operation pattern.
    """
    # PowerTools doesn't accept arbitrary kwargs, so we put them in extra
    extra = {"operation": operation}
    if details is not None:
        extra["details"] = _sanitize_value(details)
    if result is not None:
        extra["result"] = _sanitize_value(result)
    
    # Add any additional kwargs to extra dict, filtering out reserved LogRecord keys and None values
    if kwargs:
        reserved = {
            'module', 'name', 'msg', 'args', 'levelname', 'levelno', 'pathname',
            'filename', 'lineno', 'funcName', 'created', 'msecs', 'relativeCreated',
            'thread', 'threadName', 'process', 'processName', 'stack_info',
        }
        for k, v in kwargs.items():
            # Skip reserved keys and None values (OTEL doesn't allow None attributes)
            if k not in reserved and v is not None:
                extra[k] = _sanitize_value(v)
    
    # Map status to logger method
    log_method = getattr(logger, status.lower(), logger.info)

    try:
        log_method(operation, extra=extra)
    except KeyError as exc:
        # Surface offending keys to aid debugging reserved-field collisions
        print("Logging KeyError due to extra keys:", list(extra.keys()))
        raise exc


def is_debug_enabled() -> bool:
    """Check if DEBUG logging is enabled."""
    return os.environ.get('LOG_LEVEL', 'INFO').upper() == 'DEBUG'


def is_cloudwatch_suppressed() -> bool:
    """
    Check if CloudWatch logging is suppressed (INFO/DEBUG filtered out).
    
    Returns True if CLOUDWATCH_LOG_LEVEL is set higher than INFO.
    """
    return _cw_level_name in ("WARNING", "ERROR", "CRITICAL")


def get_cloudwatch_log_level() -> str:
    """Get the current (validated) CloudWatch log level setting."""
    return _cw_level_name


# =============================================================================
# VTC Context Management Functions
# =============================================================================

def set_vtc_context(vtc_entry: Dict[str, Any], feature: str = "unknown") -> None:
    """
    Add VTC context to all subsequent log messages.

    This uses the unified ATA context builder to ensure all correlation fields
    from the attribute registry are included. Updates shared context for OTEL bridge
    and uses PowerTools' append_keys() for automatic context injection.

    Args:
        vtc_entry: VTC entry dictionary containing run_id, versions, dates, etc.
        feature: Feature name for context building (defaults to "unknown")
    """
    global _shared_vtc_context

    if not vtc_entry:
        return

    # Try to use unified context builder for complete correlation fields
    try:
        from shared.ATA.observability.ata_context_builder import build_vtc_context
        context = build_vtc_context(vtc_entry, feature=feature, include_ecs=False)
    except ImportError:
        # Fallback to legacy context building
        run_id = vtc_entry.get('run_id') or vtc_entry.get('_id', 'unknown')
        context = {
            'run_id': _sanitize_value(run_id),
            'base_version': str(vtc_entry.get('base_version', 'unknown')),
            'compare_version': str(vtc_entry.get('compare_version', 'unknown')),
            'compare_date': str(vtc_entry.get('compare_date', 'unknown')),
            'partner': str(vtc_entry.get('partner', 'unknown')),
            'platform': str(vtc_entry.get('platform', 'unknown')),
            'release_type': str(vtc_entry.get('release_type', 'unknown')),
            'comparison_type': str(vtc_entry.get('comparison_type', 'unknown')),
            'base_penetration': str(vtc_entry.get('base_penetration', 'unknown')),
            'current_penetration': str(vtc_entry.get('current_penetration', 'unknown')),
        }

    # Update shared context for OTEL bridge
    _shared_vtc_context.update(context)

    # Use PowerTools' append_keys for automatic context injection
    # Note: When OTEL LoggingInstrumentor is active, logger._logger may not have append_keys
    try:
        if POWERTOOLS_AVAILABLE and hasattr(logger, '_logger') and hasattr(logger._logger, 'append_keys'):
            logger._logger.append_keys(**context)
        elif hasattr(logger, 'append_keys'):
            logger.append_keys(**context)
        else:
            # For local development without PowerTools, store in logger instance
            if not hasattr(logger, '_vtc_context'):
                logger._vtc_context = {}
            logger._vtc_context.update(context)
    except (AttributeError, TypeError):
        # Fallback if OTEL instrumentation breaks append_keys
        if not hasattr(logger, '_vtc_context'):
            logger._vtc_context = {}
        logger._vtc_context.update(context)


def clear_vtc_context() -> None:
    """
    Remove VTC context from logger.

    Call this after processing a VTC entry to prevent context bleeding
    into subsequent VTC processing. Also clears shared context for OTEL bridge.
    """
    global _shared_vtc_context
    
    context_keys = [
        'run_id', 'base_version', 'compare_version', 'compare_date',
        'partner', 'platform', 'release_type', 'comparison_type',
        'base_penetration', 'current_penetration'
    ]

    # Clear shared context for OTEL bridge
    _shared_vtc_context.clear()

    # Note: When OTEL LoggingInstrumentor is active, logger._logger may not have remove_keys
    try:
        if POWERTOOLS_AVAILABLE and hasattr(logger, '_logger') and hasattr(logger._logger, 'remove_keys'):
            logger._logger.remove_keys(context_keys)
        elif hasattr(logger, 'remove_keys'):
            logger.remove_keys(context_keys)
        else:
            # For local development
            if hasattr(logger, '_vtc_context'):
                for key in context_keys:
                    logger._vtc_context.pop(key, None)
    except (AttributeError, TypeError):
        # Fallback if OTEL instrumentation breaks remove_keys
        if hasattr(logger, '_vtc_context'):
            for key in context_keys:
                logger._vtc_context.pop(key, None)


# Context Manager for VTC Logging
from contextlib import contextmanager

@contextmanager
def vtc_logging_context(vtc_entry: Dict[str, Any]):
    """
    Context manager for VTC-scoped logging.

    Automatically adds VTC context to all logs within the context
    and cleans up when exiting.

    Usage:
        with vtc_logging_context(vtc_entry):
            logger.info("Processing VTC")  # Automatically includes run_id, versions, etc.
            # ... processing logic ...

    Args:
        vtc_entry: VTC entry dictionary
    """
    set_vtc_context(vtc_entry)
    try:
        yield
    finally:
        clear_vtc_context()


# Export clean interface
__all__ = [
    'logger',
    'metrics',
    'log_operation',
    'is_debug_enabled',
    'is_cloudwatch_suppressed',
    'get_cloudwatch_log_level',
    'apply_cloudwatch_suppression',
    'correlation_paths',
    'POWERTOOLS_AVAILABLE',
    'set_vtc_context',
    'clear_vtc_context',
    'vtc_logging_context',
    '_sanitize_value',
    '_sanitize_dict',
]
