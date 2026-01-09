"""
OTEL Status Checker - Easy way to verify OTEL layer configuration and export stats.

Usage in your code:
    from shared.ATA.observability.otel_status_checker import log_otel_status, get_export_stats

    # At startup
    log_otel_status()

    # After flush, get export stats
    stats = get_export_stats()
"""

import os
from typing import Dict, Any, Optional
from src.utils.logger import logger, log_operation


def log_otel_status() -> Dict[str, Any]:
    """
    Log the current OTEL layer configuration status.
    
    Call this early in Lambda to verify OTEL is configured.
    
    Returns:
        Dictionary with OTEL configuration status
    """
    layer_enabled = os.environ.get("OTEL_LAYER_ENABLED", "").lower() in ("1", "true")
    marker_export = os.environ.get("ENABLE_MARKER_OTEL_EXPORT", "").lower() in ("1", "true")
    
    status = {
        "layer_enabled": layer_enabled,
        "endpoint": os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "NOT SET"),
        "service_name": os.environ.get("OTEL_SERVICE_NAME", "NOT SET"),
        "namespace": os.environ.get("OTEL_SERVICE_NAMESPACE", "ata"),
        "version": os.environ.get("OTEL_SERVICE_VERSION", "dev"),
        "marker_export_enabled": marker_export,
        "environment": os.environ.get("ENVIRONMENT", "development"),
    }
    
    # Log the status
    log_operation(
        "OTEL_STATUS_CHECK",
        details={
            "layer_enabled": status["layer_enabled"],
            "endpoint": status["endpoint"],
            "service_name": status["service_name"],
            "marker_export": status["marker_export_enabled"],
        },
        status="info",
    )
    
    # Print human-readable status
    print("\n" + "=" * 70)
    print("OTEL LAYER CONFIGURATION STATUS")
    print("=" * 70)
    
    if not layer_enabled:
        print("⚠️  OTEL Layer is DISABLED (OTEL_LAYER_ENABLED not set)")
        print("   → Logs will only go to CloudWatch")
    elif status["endpoint"] == "NOT SET":
        print("❌ OTEL Layer ENABLED but endpoint missing!")
        print("   → Layer will fail to initialize (fail-closed)")
        print("   → Set OTEL_EXPORTER_OTLP_ENDPOINT")
    else:
        print("✅ OTEL Layer is ENABLED and configured")
        print(f"   Endpoint: {status['endpoint']}")
        print(f"   Service: {status['service_name']}")
        print(f"   Marker Export: {'ENABLED' if marker_export else 'DISABLED'}")
        print("   → Logs will be sent to Elasticsearch via OTLP")
    
    print("=" * 70 + "\n")
    
    return status


def get_export_stats() -> Dict[str, Any]:
    """
    Get OTEL export statistics from the layer.
    
    Call this after flush to see how many logs/spans were exported.
    
    Returns:
        Dictionary with export statistics or error info
    """
    try:
        # Try to get _otel_instance from app.py
        from src.app import _otel_instance
        
        if _otel_instance is None:
            return {
                "layer_active": False,
                "reason": "OTEL layer not initialized (OTEL_LAYER_ENABLED not set)",
            }
        
        stats = _otel_instance.get_export_stats()
        stats["layer_active"] = True
        
        # Print human-readable stats
        print("\n" + "=" * 70)
        print("OTEL EXPORT STATISTICS")
        print("=" * 70)
        
        log_stats = stats.get("logs", {})
        trace_stats = stats.get("traces", {})
        
        print(f"Logs exported:  {log_stats.get('total_logs_exported', 0)}")
        print(f"Log export time: {log_stats.get('total_export_time_ms', 0):.1f}ms")
        print(f"Spans exported: {trace_stats.get('total_spans_exported', 0)}")
        print(f"Span export time: {trace_stats.get('total_export_time_ms', 0):.1f}ms")
        
        print("=" * 70 + "\n")
        
        return stats
        
    except ImportError:
        return {
            "layer_active": False,
            "reason": "Could not import _otel_instance from src.app",
        }
    except Exception as e:
        logger.error(f"Error getting OTEL stats: {str(e)}")
        return {
            "error": str(e),
            "layer_active": False,
        }


def check_attribute_types(attributes: Dict[str, Any]) -> Dict[str, Any]:
    """
    Verify that attributes are OTEL-safe types.
    
    Use this to debug attribute type issues before logging.
    
    Args:
        attributes: Dictionary of attributes to check
        
    Returns:
        Dictionary with type validation results
    """
    result = {
        "total_attributes": len(attributes),
        "valid_attributes": 0,
        "invalid_attributes": [],
        "type_summary": {},
    }
    
    for key, value in attributes.items():
        # Track type
        value_type = type(value).__name__
        result["type_summary"][value_type] = result["type_summary"].get(value_type, 0) + 1
        
        # Check if valid for OTEL
        if value is None:
            result["invalid_attributes"].append({
                "key": key,
                "type": value_type,
                "reason": "None values not allowed in OTEL"
            })
        elif isinstance(value, dict):
            result["invalid_attributes"].append({
                "key": key,
                "type": value_type,
                "reason": "Dict should be converted to JSON string"
            })
        elif isinstance(value, (list, tuple)):
            # Check if all items are primitives
            if all(isinstance(item, (bool, int, float, str, bytes)) for item in value):
                result["valid_attributes"] += 1
            else:
                result["invalid_attributes"].append({
                    "key": key,
                    "type": value_type,
                    "reason": "List contains non-primitive items"
                })
        elif isinstance(value, (bool, int, float, str, bytes)):
            result["valid_attributes"] += 1
        else:
            result["invalid_attributes"].append({
                "key": key,
                "type": value_type,
                "reason": f"{value_type} is not a valid OTEL attribute type"
            })
    
    # Log results
    print("\n" + "=" * 70)
    print("ATTRIBUTE TYPE VALIDATION")
    print("=" * 70)
    print(f"Total attributes: {result['total_attributes']}")
    print(f"Valid: {result['valid_attributes']} ✅")
    print(f"Invalid: {len(result['invalid_attributes'])} ❌")
    
    if result["invalid_attributes"]:
        print("\nInvalid attributes:")
        for invalid in result["invalid_attributes"]:
            print(f"  - {invalid['key']}: {invalid['type']} ({invalid['reason']})")
    
    print("\nType summary:")
    for type_name, count in sorted(result["type_summary"].items()):
        print(f"  - {type_name}: {count}")
    
    print("=" * 70 + "\n")
    
    return result


# Example usage
if __name__ == "__main__":
    # Check OTEL layer status at startup
    log_otel_status()
    
    # Simulate some attribute validation
    test_attrs = {
        "operation": "test",
        "run_id": "run123",
        "sub_type": None,  # Invalid
        "tag_type": None,  # Invalid
        "details": {"key": "value"},  # Should be JSON string
        "filters": ["I1", "I2"],  # Valid list of primitives
        "count": 42,  # Valid
        "enabled": True,  # Valid
    }
    
    check_attribute_types(test_attrs)
    
    # Get export stats (after flush)
    get_export_stats()
