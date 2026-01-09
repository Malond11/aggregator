"""
Simplified OTEL configuration - Layer-exclusive mode.

OTEL is handled entirely by the Comcast otel-generic-lambda-LAYER.
ATA does NOT initialize OTEL providers - it only logs normally and the layer exports to OTLP.

When OTEL_LAYER_ENABLED=true:
  - Layer handles TracerProvider, LoggerProvider, MeterProvider
  - Layer's LoggingHandler captures Python logs and exports to OTLP
  - ATA just logs via Powertools logger with extra={} attributes

When OTEL_LAYER_ENABLED=false (or unset):
  - No OTEL export
  - CloudWatch logs via Powertools only
"""

import os
import json
from typing import Any, Dict, Optional, Tuple, Set

from src.utils.logger import logger as powertools_logger

_TIER1_FIELDS = (
    "feature",
    "partner",
    "platform",
    "compare_date",
    "version",
    "base_version",
    "compare_version",
    "operation",
    "status",
    "correlation_id",
    "run_id",
)

# =============================================================================
# Marker Result Field Lists - Must match existing ES mapping field names
# Note: Fields with dot notation (e.g., lambda.function_name) must match
# the exact field names in observability/logz-oaas-release-hound-app-mappings.component
# =============================================================================

# Correlation fields that should be included in every marker result
# Field names here MUST match the existing ES mapping exactly
_MARKER_CORRELATION_FIELDS: Set[str] = {
    # Core correlation (underscore names)
    "run_id", "feature", "partner", "platform", "compare_date",
    # Version correlation
    "base_version", "compare_version", "base_image_name", "compare_image_name",
    "release_type", "comparison_type", "penetration",
    # Lambda context - MUST use dot notation to match existing ES mapping
    "lambda.duration_ms", "lambda.invocation_id", "lambda.function_name",
    "lambda.memory_size", "lambda.remaining_ms", "lambda.result", "lambda.error_type",
    # Device counts
    "base_device_count_total", "compare_device_count_total",
    # Analysis metadata
    "algorithm", "operation", "status",
    # ECS fields - MUST use dot notation to match existing ES mapping
    "service.name", "service.type", "service.version", "service.namespace",
    "service.environment", "deployment.environment", "log.level",
    "event.kind", "event.category", "event.type", "event.dataset", "event.module",
}

# Marker metric fields
_MARKER_METRIC_FIELDS: Set[str] = {
    "marker_name", "decision", "base_percentage", "compare_percentage",
    "base_count", "compare_count", "base_device_count", "compare_device_count",
    "threshold", "std_dev", "percentage_diff", "frequency_diff", "impact_score",
}


def is_otel_layer_enabled() -> bool:
    """Check if OTEL layer is enabled via environment variable."""
    return os.environ.get("OTEL_LAYER_ENABLED", "").lower() in ("1", "true")


def _sanitize_value_for_otel(value: Any) -> Optional[Any]:
    """Convert values to OTEL-safe primitives (or None to drop)."""
    if value is None:
        return None
    if isinstance(value, (bool, int, float, str, bytes)):
        return value
    if isinstance(value, dict):
        try:
            return json.dumps(value, default=str)
        except Exception:
            return str(value)
    if isinstance(value, (list, tuple)):
        cleaned = [_sanitize_value_for_otel(v) for v in value]
        return [v for v in cleaned if v is not None]
    return str(value)


def _sanitize_extra(extra: Dict[str, Any]) -> Dict[str, Any]:
    """Sanitize a dict of attributes for OTEL-safe logging."""
    sanitized: Dict[str, Any] = {}
    for key, value in extra.items():
        cleaned = _sanitize_value_for_otel(value)
        if cleaned is not None:
            sanitized[key] = cleaned
    return sanitized


def log_ata_operation(level: str, message: str, **kwargs: Any) -> None:
    """
    Log an ATA operation via PowerTools.
    
    When layer is active, LoggingHandler automatically exports to OTLP.
    No manual OTEL API usage needed.
    """
    extra = _sanitize_extra({k: v for k, v in kwargs.items() if v is not None})
    
    level = (level or "INFO").upper()
    log_fn = getattr(powertools_logger, level.lower(), powertools_logger.info)
    log_fn(message, extra=extra)


def emit_marker_result(marker_data: Dict[str, Any], vtc_context: Dict[str, Any]) -> None:
    """
    Emit a single ATA marker result as a log record with ALL correlation fields.

    When layer is active, this log is automatically exported to OTLP
    and lands in Elasticsearch with the marker attributes.

    The emitted log includes a flat JSON structure with:
    - All correlation fields (run_id, versions, partner, platform, etc.)
    - All marker metrics (decision, percentages, counts, etc.)
    - ECS standard fields for compliance

    This structure enables easy correlation in Grafana dashboards - all key
    filtering fields are available in a single flat JSON.

    Args:
        marker_data: Normalized marker metrics (marker_name, decision, percentages, etc.)
        vtc_context: VTC context with all correlation fields (run_id, feature, versions, etc.)
                     Should be built via ata_context_builder.build_vtc_context() or
                     include all fields from the attribute registry.
    """
    # Gate: Only emit if marker export is explicitly enabled
    if os.environ.get("ENABLE_MARKER_OTEL_EXPORT", "").lower() not in ("1", "true"):
        return

    # Gate: Only emit if layer is active
    if not is_otel_layer_enabled():
        return

    # Build attributes dict, pulling all available correlation fields from vtc_context
    # This ensures any new fields added to the context builder are automatically included
    attrs: Dict[str, Any] = {}

    # Add all correlation fields from vtc_context (if present)
    # This includes run_id, feature, partner, platform, versions, release_type, etc.
    for key in _MARKER_CORRELATION_FIELDS:
        if key in vtc_context and vtc_context[key] is not None:
            attrs[key] = vtc_context[key]

    # Add marker metric fields from marker_data
    for key in _MARKER_METRIC_FIELDS:
        if key in marker_data and marker_data[key] is not None:
            attrs[key] = marker_data[key]

    # Also check for any additional context fields not in our predefined lists
    # This allows feature-specific attributes to be included automatically
    for key, value in vtc_context.items():
        if key not in attrs and value is not None:
            # Include feature-specific attributes
            attrs[key] = value

    # Log type identifier for filtering in Elasticsearch/Grafana
    attrs["log_type"] = "marker_result"

    # Filter out None values and ensure OTEL-safe primitives
    attrs = _sanitize_extra(attrs)

    # Just log normally - layer's LoggingHandler exports to OTLP
    powertools_logger.info("ATA marker result", extra=attrs)


def get_tracer(name: str = "ata-analysis") -> Optional[Any]:
    """
    Return tracer from layer if available.
    
    When layer is active, returns a tracer attached to the layer's TracerProvider.
    When layer is not active, returns None.
    """
    if not is_otel_layer_enabled():
        return None
    
    try:
        from opentelemetry import trace
        return trace.get_tracer(name)
    except ImportError:
        return None
    except Exception:
        return None


# =============================================================================
# Backward Compatibility Stubs (No-ops)
# =============================================================================

def initialize_generic_otel() -> Tuple[Optional[Any], bool]:
    """
    No-op stub for backward compatibility.
    
    Layer initialization is handled in src/app.py at cold start.
    This function just returns the current layer status.
    """
    return None, is_otel_layer_enabled()


def get_generic_otel_components() -> Tuple[Optional[Any], bool]:
    """No-op stub for backward compatibility."""
    return None, is_otel_layer_enabled()


def shutdown_otel() -> None:
    """
    No-op stub for backward compatibility.
    
    Flush is handled in lambda_handler's finally block via _otel_instance.flush().
    Shutdown is not called - layer manages provider lifecycle.
    """
    pass


def emit_otel_log(level: str, message: str, extra: Optional[Dict[str, Any]] = None) -> None:
    """
    No-op stub for backward compatibility.
    
    When layer is active, logs are automatically exported via LoggingHandler.
    No manual OTEL log emission needed.
    """
    pass
