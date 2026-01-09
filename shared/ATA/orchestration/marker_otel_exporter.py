"""
Marker Export via OTEL Layer.

Exports ATA marker decision data via normal logging. When the OTEL layer is active,
the layer's LoggingHandler automatically captures these logs and exports to OTLP.

This module has NO direct OTEL API usage and NO requests dependency.
"""

import os
from datetime import datetime
from typing import Dict, List, Any, Optional

from src.utils.logger import logger


def export_results_via_otel(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Export ATA results via logging. Layer handles OTEL export.
    
    Each marker becomes a log record with VTC context and marker metrics.
    When layer is active, these logs are exported to OTLP and land in Elasticsearch.
    
    Args:
        results: List of ATA result documents
        
    Returns:
        Export statistics
    """
    # Gate 1: Explicit enable required
    if os.environ.get("ENABLE_MARKER_OTEL_EXPORT", "").lower() not in ("1", "true"):
        return {"status": "skipped", "reason": "ENABLE_MARKER_OTEL_EXPORT not set"}
    
    # Gate 2: Layer must be active
    if os.environ.get("OTEL_LAYER_ENABLED", "").lower() not in ("1", "true"):
        return {"status": "skipped", "reason": "OTEL layer not enabled"}
    
    if not results:
        return {"status": "skipped", "reason": "No results to export"}
    
    exported_count = 0
    errors = []
    
    try:
        for result in results:
            vtc_context = _extract_vtc_context(result)
            markers = _extract_markers(result)
            
            for marker in markers:
                try:
                    attrs = {
                        **vtc_context,
                        **marker,
                        "log_type": "marker_result",
                    }
                    # Filter out None values
                    attrs = {k: v for k, v in attrs.items() if v is not None}

                    # Build informative Body with marker details
                    marker_name = marker.get("marker_name", "unknown")
                    decision = marker.get("decision", "?")
                    reasoning = marker.get("reasoning", "")
                    feature = vtc_context.get("feature", "unknown")

                    # Format: [Go] rss_memory/mem_sm (compare_less_than_base)
                    if reasoning:
                        body = f"[{decision}] {feature}/{marker_name} ({reasoning})"
                    else:
                        body = f"[{decision}] {feature}/{marker_name}"

                    # Just log normally - layer's LoggingHandler exports to OTLP
                    logger.info(body, extra=attrs)
                    exported_count += 1
                except Exception as e:
                    errors.append(str(e))
                    if len(errors) <= 5:
                        logger.warning(f"Failed to emit marker result: {e}")
        
        logger.info(
            f"OTEL Marker Export: {exported_count} markers emitted",
            extra={
                "total_results": len(results),
                "exported_count": exported_count,
                "errors": len(errors),
                "destination": "OTEL via layer"
            }
        )
        
        return {
            "status": "success" if not errors else "partial",
            "exported_count": exported_count,
            "total_results": len(results),
            "errors": len(errors),
            "destination": "OTEL via layer"
        }
        
    except Exception as e:
        logger.error(f"OTEL Marker Export failed: {e}", exc_info=True)
        return {"status": "error", "error": str(e), "exported_count": exported_count}


def _extract_vtc_context(result: Dict[str, Any]) -> Dict[str, Any]:
    """Extract VTC context from a result document."""
    attrs = result.get("attributes", {}) or {}
    
    # Parse compare_date for @timestamp
    compare_date = result.get("metrics_date") or result.get("compare_date")
    timestamp = None
    if isinstance(compare_date, str):
        try:
            timestamp = datetime.fromisoformat(compare_date.replace("Z", "+00:00")).isoformat()
        except (ValueError, AttributeError):
            timestamp = compare_date
    elif isinstance(compare_date, datetime):
        timestamp = compare_date.isoformat()
    
    return {
        "run_id": result.get("run_id"),
        "feature": result.get("feature"),
        "partner": attrs.get("partner") or result.get("partner"),
        "platform": result.get("rdk_type") or attrs.get("model"),
        "base_version": attrs.get("base_version") or attrs.get("base_image_name") or result.get("base_version"),
        "compare_version": attrs.get("compare_version") or attrs.get("compare_image_name") or result.get("compare_version"),
        "compare_date": timestamp or str(compare_date) if compare_date else None,
        "release_type": result.get("release_type"),
        "comparison_type": result.get("comparison_type"),
        "penetration": result.get("xconf_group") or result.get("penetration"),
        "algorithm": result.get("algorithm"),
        "overall_decision": result.get("overall_decision"),
        "base_device_count_total": attrs.get("base_total_count"),
        "compare_device_count_total": attrs.get("compare_total_count"),
    }


def _extract_markers(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Extract marker data from a result document.
    
    Handles multiple result structures:
    - parameters dict with marker names as keys (all_issues_error_compare)
    - markers list (flat structure)
    - levelone/leveltwo/levelthree (hierarchical structure)
    """
    markers = []
    
    # Check for 'parameters' dict with marker names as keys
    if "parameters" in result and isinstance(result["parameters"], dict):
        params = result["parameters"]
        for marker_name, marker_data in params.items():
            if isinstance(marker_data, dict):
                # Merge marker_data with nested metrics for complete field extraction
                # decision/reasoning are at marker_data level, threshold is in decision_metrics
                decision_metrics = marker_data.get("metrics") or marker_data.get("decision_metrics") or {}
                merged = {**marker_data, **decision_metrics} if isinstance(decision_metrics, dict) else marker_data
                normalized = _normalize_marker(merged)
                normalized["marker_name"] = marker_name
                markers.append(normalized)
    
    # Check for 'markers' key (flat structure)
    elif "markers" in result and isinstance(result["markers"], list):
        for marker in result["markers"]:
            markers.append(_normalize_marker(marker))
    
    # Check for 'results' key with nested markers
    elif "results" in result and isinstance(result["results"], dict):
        _extract_nested_markers(result["results"], markers, [])
    
    # Check for 'levelone' key (hierarchical structure)
    elif "levelone" in result and isinstance(result["levelone"], list):
        for level1 in result["levelone"]:
            level1_name = level1.get("name", "unknown")
            
            if "leveltwo" in level1 and isinstance(level1["leveltwo"], list):
                for level2 in level1["leveltwo"]:
                    level2_name = level2.get("name", "unknown")
                    
                    if "levelthree" in level2 and isinstance(level2["levelthree"], list):
                        for marker in level2["levelthree"]:
                            marker_data = _normalize_marker(marker)
                            marker_data["hierarchy_level1"] = level1_name
                            marker_data["hierarchy_level2"] = level2_name
                            markers.append(marker_data)
                    else:
                        marker_data = _normalize_marker(level2)
                        marker_data["hierarchy_level1"] = level1_name
                        markers.append(marker_data)
            else:
                marker_data = _normalize_marker(level1)
                markers.append(marker_data)
    
    return markers


def _extract_nested_markers(obj: Any, markers: List, path: List[str]) -> None:
    """Recursively extract markers from nested structures."""
    if isinstance(obj, dict):
        if "decision" in obj or "metrics_percentage" in obj or "base_percentage" in obj:
            marker = _normalize_marker(obj)
            if path:
                marker["hierarchy_path"] = " > ".join(path)
            markers.append(marker)
        else:
            for key, value in obj.items():
                _extract_nested_markers(value, markers, path + [key])
    elif isinstance(obj, list):
        for item in obj:
            _extract_nested_markers(item, markers, path)


def _normalize_marker(marker: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize marker data for consistent export."""
    return {
        "marker_name": marker.get("name") or marker.get("marker") or marker.get("code", "unknown"),
        "decision": marker.get("decision", "unknown"),
        "reasoning": marker.get("reasoning"),
        "base_percentage": _safe_float(marker.get("base_percentage") or marker.get("b_count_perc") or marker.get("base_metrics")),
        "compare_percentage": _safe_float(marker.get("compare_percentage") or marker.get("latest_count_perc") or marker.get("compare_metrics")),
        "base_count": _safe_int(marker.get("base_count") or marker.get("b_count") or marker.get("base_affected_count")),
        "compare_count": _safe_int(marker.get("compare_count") or marker.get("latest_count") or marker.get("compare_affected_count")),
        "base_device_count": _safe_int(marker.get("base_device_count") or marker.get("b_device_count") or marker.get("base_total_device_count")),
        "compare_device_count": _safe_int(marker.get("compare_device_count") or marker.get("latest_device_count") or marker.get("compare_total_devices")),
        "threshold": _safe_float(marker.get("threshold") or marker.get("final_decision")),
        "std_dev": _safe_float(marker.get("std_dev") or marker.get("b_sd") or marker.get("base_standard_deviation")),
        "moving_average": _safe_float(marker.get("moving_average") or marker.get("base_moving_average")),
        "percentage_diff": _safe_float(marker.get("percentage_diff") or marker.get("diff_percentage") or marker.get("difference")),
        "frequency_diff": _safe_float(marker.get("frequency_diff")),
        "impact_score": _safe_float(marker.get("impact_score")),
    }


def _safe_float(value: Any) -> Optional[float]:
    """Safely convert value to float."""
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _safe_int(value: Any) -> Optional[int]:
    """Safely convert value to int."""
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None
