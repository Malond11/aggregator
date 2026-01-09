"""
Elasticsearch Exporter for ATA Results

Exports ATA analysis results to Elasticsearch for advanced search and visualization.
Each marker becomes a searchable document with full VTC context.
"""

"""
Elasticsearch Exporter for ATA Results (Legacy HTTP Method)

DEPRECATED: Use marker_otel_exporter.py for OTEL-based export instead.

This module is kept for backward compatibility and direct HTTP export to ES.
The requests library is lazy-imported to avoid import errors when not needed.
"""

import os
import json
from typing import List, Dict, Any, Optional
from datetime import datetime

from src.utils.logger import logger


class ElasticsearchExporter:
    """Exports ATA results to Elasticsearch for search and visualization."""
    
    def __init__(self):
        self.es_url = os.environ.get("ELASTICSEARCH_URL", "")
        self.enabled = bool(self.es_url)
        if not self.es_url:
            self.es_url = "http://localhost:9200"
        self.index_name = os.environ.get("ATA_RESULTS_INDEX", "ata-results")
        self.logger = logger
        self.logger.debug(f"ElasticsearchExporter initialized: enabled={self.enabled}, url={self.es_url}")
        
    def export_results(self, results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Export ATA results to Elasticsearch.
        
        Flattens hierarchical marker data into individual documents for searchability.
        Uses delete-before-insert strategy: deletes existing docs for each run_id
        before inserting new ones to prevent duplicates on re-runs.
        
        Args:
            results: List of ATA result documents
            
        Returns:
            Export statistics
        """
        if not self.enabled:
            return {"status": "disabled", "reason": "ELASTICSEARCH_URL not configured"}
        
        if not results:
            return {"status": "skipped", "reason": "No results to export"}
        
        try:
            # Collect unique run_ids for delete-before-insert
            run_ids = set(r.get("run_id") for r in results if r.get("run_id"))
            
            # Delete existing documents for these run_ids
            deleted_count = self._delete_by_run_ids(run_ids)
            
            # Flatten results into individual marker documents
            documents = self._flatten_results(results)
            
            if not documents:
                return {"status": "skipped", "reason": "No markers to export", "deleted": deleted_count}
            
            # Bulk index to Elasticsearch
            indexed_count = self._bulk_index(documents)
            
            self.logger.info(
                f"Elasticsearch Export: {indexed_count}/{len(documents)} markers indexed (deleted {deleted_count} old)",
                extra={"index": self.index_name, "total_results": len(results), "deleted": deleted_count}
            )
            
            return {
                "status": "success",
                "indexed_count": indexed_count,
                "deleted_count": deleted_count,
                "total_markers": len(documents),
                "total_results": len(results),
                "index": self.index_name
            }
            
        except Exception as e:
            self.logger.error(f"Elasticsearch Export failed: {e}", exc_info=True)
            return {"status": "error", "error": str(e)}
    
    def _delete_by_run_ids(self, run_ids: set) -> int:
        """
        Delete all documents matching the given run_ids.
        
        Args:
            run_ids: Set of run_id values to delete
            
        Returns:
            Number of deleted documents
        """
        import requests  # Lazy import to avoid import errors when not used
        
        if not run_ids:
            return 0
        
        try:
            # Check if index exists first
            response = requests.head(f"{self.es_url}/{self.index_name}", timeout=5)
            if response.status_code == 404:
                return 0  # Index doesn't exist yet
            
            # Build delete by query for all run_ids
            query = {
                "query": {
                    "terms": {
                        "run_id.keyword": list(run_ids)
                    }
                }
            }
            
            response = requests.post(
                f"{self.es_url}/{self.index_name}/_delete_by_query",
                headers={"Content-Type": "application/json"},
                json=query,
                timeout=60
            )
            
            if response.status_code in (200, 201):
                result = response.json()
                deleted = result.get("deleted", 0)
                if deleted > 0:
                    self.logger.debug(f"Deleted {deleted} existing markers for {len(run_ids)} run_ids")
                return deleted
            else:
                self.logger.warning(f"Delete by query failed: {response.status_code} - {response.text[:200]}")
                return 0
                
        except Exception as e:
            self.logger.warning(f"Error deleting existing markers: {e}")
            return 0
    
    def _flatten_results(self, results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Flatten hierarchical ATA results into individual marker documents.
        
        Each marker becomes a document with:
        - VTC context (run_id, versions, partner, platform, etc.)
        - Marker info (name, decision, metrics)
        - Timestamp for time-series analysis
        """
        documents = []
        
        for result in results:
            # Extract VTC context - check both top-level and attributes
            attrs = result.get("attributes", {})
            vtc_context = {
                "run_id": result.get("run_id"),
                "feature": result.get("feature"),
                "partner": attrs.get("partner") or result.get("partner"),
                "platform": result.get("rdk_type") or attrs.get("model"),
                "base_version": attrs.get("base_version") or attrs.get("base_image_name") or result.get("base_version"),
                "compare_version": attrs.get("compare_version") or attrs.get("compare_image_name") or result.get("compare_version"),
                "compare_date": result.get("metrics_date") or result.get("compare_date"),
                "release_type": result.get("release_type"),
                "comparison_type": result.get("comparison_type"),
                "penetration": result.get("xconf_group") or result.get("penetration"),
                "algorithm": result.get("algorithm"),
                "overall_decision": result.get("overall_decision"),
                "base_device_count_total": attrs.get("base_total_count"),
                "compare_device_count_total": attrs.get("compare_total_count"),
            }
            
            # Parse compare_date for @timestamp
            compare_date = result.get("compare_date")
            if isinstance(compare_date, str):
                try:
                    timestamp = datetime.fromisoformat(compare_date.replace("Z", "+00:00"))
                except:
                    timestamp = datetime.utcnow()
            elif isinstance(compare_date, datetime):
                timestamp = compare_date
            else:
                timestamp = datetime.utcnow()
            
            # Extract markers from the result
            markers = self._extract_markers(result)
            
            for marker in markers:
                doc = {
                    "@timestamp": timestamp.isoformat(),
                    **vtc_context,
                    **marker
                }
                documents.append(doc)
        
        return documents
    
    def _extract_markers(self, result: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Extract marker data from a result document.
        
        Handles multiple result structures:
        - parameters dict with marker names as keys (all_issues_error_compare)
        - markers list (flat structure)
        - levelone/leveltwo/levelthree (hierarchical structure)
        """
        markers = []
        
        # Check for 'parameters' dict with marker names as keys (all_issues_error_compare format)
        if "parameters" in result and isinstance(result["parameters"], dict):
            params = result["parameters"]
            for marker_name, marker_data in params.items():
                if isinstance(marker_data, dict):
                    # Marker data might be directly or nested under 'metrics'
                    metrics = marker_data.get("metrics", marker_data)
                    if isinstance(metrics, dict):
                        normalized = self._normalize_marker(metrics)
                        normalized["marker_name"] = marker_name
                        markers.append(normalized)
        
        # Check for 'markers' key (flat structure)
        elif "markers" in result and isinstance(result["markers"], list):
            for marker in result["markers"]:
                markers.append(self._normalize_marker(marker))
        
        # Check for 'results' key with nested markers
        elif "results" in result and isinstance(result["results"], dict):
            self._extract_nested_markers(result["results"], markers, [])
        
        # Check for 'levelone' key (hierarchical structure)
        elif "levelone" in result and isinstance(result["levelone"], list):
            for level1 in result["levelone"]:
                level1_name = level1.get("name", "unknown")
                
                # Check for leveltwo
                if "leveltwo" in level1 and isinstance(level1["leveltwo"], list):
                    for level2 in level1["leveltwo"]:
                        level2_name = level2.get("name", "unknown")
                        
                        # Check for levelthree (markers)
                        if "levelthree" in level2 and isinstance(level2["levelthree"], list):
                            for marker in level2["levelthree"]:
                                marker_data = self._normalize_marker(marker)
                                marker_data["hierarchy_level1"] = level1_name
                                marker_data["hierarchy_level2"] = level2_name
                                markers.append(marker_data)
                        else:
                            # Level2 is the marker
                            marker_data = self._normalize_marker(level2)
                            marker_data["hierarchy_level1"] = level1_name
                            markers.append(marker_data)
                else:
                    # Level1 is the marker
                    marker_data = self._normalize_marker(level1)
                    markers.append(marker_data)
        
        return markers
    
    def _extract_nested_markers(self, obj: Any, markers: List, path: List[str]):
        """Recursively extract markers from nested structures."""
        if isinstance(obj, dict):
            # Check if this looks like a marker (has decision or metrics)
            if "decision" in obj or "metrics_percentage" in obj or "base_percentage" in obj:
                marker = self._normalize_marker(obj)
                if path:
                    marker["hierarchy_path"] = " > ".join(path)
                markers.append(marker)
            else:
                for key, value in obj.items():
                    self._extract_nested_markers(value, markers, path + [key])
        elif isinstance(obj, list):
            for item in obj:
                self._extract_nested_markers(item, markers, path)
    
    def _normalize_marker(self, marker: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize marker data for consistent Elasticsearch indexing."""
        return {
            "marker_name": marker.get("name") or marker.get("marker") or marker.get("code", "unknown"),
            "decision": marker.get("decision", "unknown"),
            "base_percentage": self._safe_float(marker.get("base_percentage") or marker.get("b_count_perc")),
            "compare_percentage": self._safe_float(marker.get("compare_percentage") or marker.get("latest_count_perc")),
            "base_count": self._safe_int(marker.get("base_count") or marker.get("b_count")),
            "compare_count": self._safe_int(marker.get("compare_count") or marker.get("latest_count")),
            "base_device_count": self._safe_int(marker.get("base_device_count") or marker.get("b_device_count")),
            "compare_device_count": self._safe_int(marker.get("compare_device_count") or marker.get("latest_device_count")),
            "threshold": self._safe_float(marker.get("threshold") or marker.get("final_decision")),
            "std_dev": self._safe_float(marker.get("std_dev") or marker.get("b_sd")),
            "percentage_diff": self._safe_float(marker.get("percentage_diff") or marker.get("diff_percentage")),
            "frequency_diff": self._safe_float(marker.get("frequency_diff")),
            "impact_score": self._safe_float(marker.get("impact_score")),
        }
    
    def _safe_float(self, value: Any) -> Optional[float]:
        """Safely convert value to float."""
        if value is None:
            return None
        try:
            return float(value)
        except (ValueError, TypeError):
            return None
    
    def _safe_int(self, value: Any) -> Optional[int]:
        """Safely convert value to int."""
        if value is None:
            return None
        try:
            return int(value)
        except (ValueError, TypeError):
            return None
    
    def _bulk_index(self, documents: List[Dict[str, Any]]) -> int:
        """
        Bulk index documents to Elasticsearch.
        
        Returns count of successfully indexed documents.
        """
        import requests  # Lazy import to avoid import errors when not used
        
        if not documents:
            return 0
        
        # Build bulk request body
        bulk_body = []
        for doc in documents:
            # Index action
            bulk_body.append(json.dumps({"index": {"_index": self.index_name}}))
            bulk_body.append(json.dumps(doc, default=str))
        
        bulk_data = "\n".join(bulk_body) + "\n"
        
        # Send bulk request
        response = requests.post(
            f"{self.es_url}/_bulk",
            headers={"Content-Type": "application/x-ndjson"},
            data=bulk_data,
            timeout=30
        )
        
        if response.status_code not in (200, 201):
            raise Exception(f"Bulk index failed: {response.status_code} - {response.text[:500]}")
        
        result = response.json()
        
        # Count successful indexing
        indexed = sum(1 for item in result.get("items", []) 
                     if item.get("index", {}).get("status") in (200, 201))
        
        if result.get("errors"):
            error_items = [item for item in result.get("items", []) 
                         if item.get("index", {}).get("error")]
            if error_items:
                self.logger.warning(
                    f"Some documents failed to index: {len(error_items)} errors",
                    extra={"sample_error": error_items[0] if error_items else None}
                )
        
        return indexed


def export_results_to_elasticsearch(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Convenience function to export results to Elasticsearch (legacy HTTP method).
    
    DEPRECATED: Use export_results_via_otel() for unified logging pipeline.
    """
    exporter = ElasticsearchExporter()
    return exporter.export_results(results)


def export_results_via_otel(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Export ATA results via OTEL logging to unified ata-logs index.
    
    Routes marker decision data through the OTEL pipeline so it lands
    in the same index as operational logs with standardized Attributes.* fields.
    
    Args:
        results: List of ATA result documents
        
    Returns:
        Export statistics
    """
    from shared.ATA.observability.generic_otel_config import emit_marker_result
    
    if not results:
        return {"status": "skipped", "reason": "No results to export"}
    
    exporter = ElasticsearchExporter()
    exported_count = 0
    errors = []
    
    try:
        for result in results:
            # Extract VTC context using existing method
            vtc_context = _extract_vtc_context(result)
            
            # Extract markers using existing method  
            markers = exporter._extract_markers(result)
            
            for marker in markers:
                try:
                    emit_marker_result(marker, vtc_context)
                    exported_count += 1
                except Exception as e:
                    errors.append(str(e))
                    if len(errors) <= 5:
                        logger.warning(f"Failed to emit marker result: {e}")
        
        logger.info(
            f"OTEL Export: {exported_count} markers emitted to ata-logs",
            extra={
                "total_results": len(results),
                "exported_count": exported_count,
                "errors": len(errors),
                "destination": "ata-logs (via OTEL)"
            }
        )
        
        return {
            "status": "success" if not errors else "partial",
            "exported_count": exported_count,
            "total_results": len(results),
            "errors": len(errors),
            "destination": "ata-logs (via OTEL)"
        }
        
    except Exception as e:
        logger.error(f"OTEL Export failed: {e}", exc_info=True)
        return {"status": "error", "error": str(e), "exported_count": exported_count}


def _extract_vtc_context(result: Dict[str, Any]) -> Dict[str, Any]:
    """Extract VTC context from a result document for OTEL export."""
    attrs = result.get("attributes", {})
    return {
        "run_id": result.get("run_id"),
        "feature": result.get("feature"),
        "partner": attrs.get("partner") or result.get("partner"),
        "platform": result.get("rdk_type") or attrs.get("model"),
        "base_version": attrs.get("base_version") or attrs.get("base_image_name") or result.get("base_version"),
        "compare_version": attrs.get("compare_version") or attrs.get("compare_image_name") or result.get("compare_version"),
        "compare_date": result.get("metrics_date") or result.get("compare_date"),
        "release_type": result.get("release_type"),
        "comparison_type": result.get("comparison_type"),
        "penetration": result.get("xconf_group") or result.get("penetration"),
        "algorithm": result.get("algorithm"),
        "overall_decision": result.get("overall_decision"),
        "base_device_count_total": attrs.get("base_total_count"),
        "compare_device_count_total": attrs.get("compare_total_count"),
    }
