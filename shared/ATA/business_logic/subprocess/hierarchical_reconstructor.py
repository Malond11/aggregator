#!/usr/bin/env python3
"""
Hierarchical structure reconstructor for subprocess results
Handles subprocess-specific nested metrics structure transformation
"""

from typing import Dict, List, Any, Tuple, Optional
import pandas as pd
import numpy as np
from src.utils.logger import logger as powertools_logger


class SubprocessHierarchicalReconstructor:
    """Reconstructs hierarchical structure for subprocess metrics"""

    def __init__(self, logger=None):
        self.logger = logger or powertools_logger

    def log(self, message: str, level: str = "info"):
        """Log message if logger available"""
        if self.logger:
            getattr(self.logger, level)(message)
        else:
            print(f"[{level.upper()}] {message}")

    def clean_numpy_types(self, obj: Any) -> Any:
        """Convert numpy types to native Python types for MongoDB compatibility"""
        if isinstance(obj, np.integer):
            return int(obj)
        elif isinstance(obj, np.floating):
            return float(obj)
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        elif isinstance(obj, dict):
            return {k: self.clean_numpy_types(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self.clean_numpy_types(item) for item in obj]
        return obj

    def transform_subprocess_to_hierarchical(
        self, subprocess_data: List[dict]
    ) -> List[dict]:
        """
        Transform subprocess schema to hierarchical format.

        Subprocess uses a nested structure with "marker" arrays:
        {
          "parameters": {
            "wpe_process_cpu": {
              "parameter": "wpe_process_cpu",
              "metrics": {
                "device_reported": 1,
                "total_reported": 2,
                "metrics_percentage": 5000.0,
                "metrics_average": 50.0
              },
              "marker": [
                {
                  "parameter": "WPEPROCESS_CPU 0 to 10",
                  "metrics": {
                    "device_reported": 1,
                    "total_reported": 2,
                    "metrics_percentage": 5000.0
                  }
                }
              ]
            }
          }
        }

        Transforms to hierarchical:
        {
          "parameters": {
            "wpe_process_cpu": {
              "metrics": {
                "device_reported": 1,  # Parent metrics from original
                "total_reported": 2,
                "metrics_percentage": 5000.0,
                "metrics_average": 50.0
              },
              "levelone": [
                {
                  "parameter": "WPEPROCESS_CPU 0 to 10",
                  "metrics": {
                    "device_reported": 1,
                    "total_reported": 2,
                    "metrics_percentage": 5000.0
                  }
                }
              ]
            }
          }
        }

        Args:
            subprocess_data: List of subprocess daily_metrics documents

        Returns:
            List of transformed documents with hierarchical structure
        """
        transformed_docs = []

        for doc in subprocess_data:
            if "parameters" not in doc:
                transformed_docs.append(doc)
                continue

            # Preserve all fields including identifiers
            transformed_doc = doc.copy()

            # Explicitly preserve data source identifiers if present
            if "_data_source" in doc:
                transformed_doc["_data_source"] = doc["_data_source"]
                self.log(f"Preserving _data_source: {doc['_data_source']}", "debug")
            if "_doc_id" in doc:
                transformed_doc["_doc_id"] = doc["_doc_id"]
                self.log(f"Preserving _doc_id: {doc['_doc_id']}", "debug")

            transformed_params = {}

            for param_name, param_data in doc["parameters"].items():
                if not isinstance(param_data, dict) or "metrics" not in param_data:
                    # Not a valid parameter, skip
                    continue

                # Check if this parameter has a "marker" array
                if "marker" in param_data and isinstance(param_data["marker"], list):
                    # This parameter has marker array with range breakdowns
                    levelone_items = []

                    for marker_item in param_data["marker"]:
                        if (
                            isinstance(marker_item, dict)
                            and "parameter" in marker_item
                            and "metrics" in marker_item
                        ):
                            levelone_items.append(
                                {
                                    "parameter": marker_item["parameter"],
                                    "metrics": marker_item["metrics"].copy(),
                                }
                            )

                    # Build transformed parameter with parent metrics and levelone
                    transformed_param = {
                        "metrics": param_data.get("metrics", {}).copy(),
                        "levelone": levelone_items,
                    }

                    self.logger.debug(
                        f"Transformed subprocess parameter '{param_name}' with {len(levelone_items)} marker ranges"
                    )
                else:
                    # Simple parameter without marker array
                    transformed_param = {
                        "metrics": param_data.get("metrics", {}).copy()
                    }
                    self.logger.debug(
                        f"Transformed subprocess parameter '{param_name}' as simple metric (no markers)"
                    )

                transformed_params[param_name] = transformed_param

            transformed_doc["parameters"] = transformed_params
            transformed_docs.append(transformed_doc)

        self.logger.info(
            f"Transformed {len(transformed_docs)} subprocess documents to hierarchical format"
        )
        return transformed_docs

    def reconstruct_from_flat_parameters(
        self, flat_parameters: List[Dict]
    ) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from flat parameter list

        Args:
            flat_parameters: List of flat parameters after analysis

        Returns:
            Hierarchical parameters dictionary for subprocess
        """
        self.log("Starting subprocess hierarchical reconstruction from flat parameters")

        hierarchical = {}

        # Check if we have metric_path information
        has_metric_paths = any(
            (param.get("metric_path") or "").count("/") > 0 for param in flat_parameters
        )

        if has_metric_paths:
            # Use metric_path based reconstruction
            return self._reconstruct_with_metric_paths(flat_parameters)
        else:
            # Use marker/name based reconstruction for subprocess
            return self._reconstruct_subprocess_from_markers(flat_parameters)

    def _reconstruct_with_metric_paths(
        self, flat_parameters: List[Dict]
    ) -> Dict[str, Any]:
        """Reconstruct using metric_path information"""
        hierarchical = {}

        # Group parameters by root path
        root_groups = {}
        for param in flat_parameters:
            metric_path = param.get("metric_path") or ""
            if not metric_path:
                self.log(
                    f"Warning: Parameter missing metric_path: {param.get('marker', 'Unknown')}",
                    "warning",
                )
                continue

            # Split path to get root and child
            path_parts = metric_path.split("/")
            root_param = path_parts[0]

            if root_param not in root_groups:
                root_groups[root_param] = {"root": None, "children": []}

            if len(path_parts) == 1:
                # This is the root parameter
                root_groups[root_param]["root"] = param
            else:
                # This is a child parameter (range)
                root_groups[root_param]["children"].append(param)

        # Build hierarchical structure
        for root_name, group in root_groups.items():
            root_data = group["root"]
            children = group["children"]

            if not root_data:
                self.log(
                    f"WARNING: No root data for {root_name} - creating synthetic root for subprocess",
                    "warning",
                )
                # For subprocess, we can create a synthetic root by aggregating children
                root_data = self._create_synthetic_subprocess_root(root_name, children)

            # Build parameter structure
            param_struct = {
                "parameter": root_name,
                "metrics": self._extract_metrics(root_data),
            }

            # Add children as levelone
            if children:
                param_struct["levelone"] = []
                for child in children:
                    child_path_parts = child.get("metric_path", "").split("/")
                    child_name = (
                        child_path_parts[1] if len(child_path_parts) > 1 else "Unknown"
                    )

                    child_struct = {
                        "parameter": child_name,
                        "metrics": self._extract_metrics(child),
                    }
                    param_struct["levelone"].append(child_struct)

            hierarchical[root_name] = param_struct

        self.log(
            f"Reconstructed {len(hierarchical)} hierarchical subprocess parameters"
        )
        return hierarchical

    def _reconstruct_subprocess_from_markers(
        self, flat_parameters: List[Dict]
    ) -> Dict[str, Any]:
        """Reconstruct subprocess hierarchy from marker names"""
        self.log("Reconstructing subprocess hierarchy from marker names", "debug")

        hierarchical = {}

        # Subprocess parameters follow patterns like:
        # "WPEPROCESS_CPU 0 to 10", "RECEIVER_MEMORY 0 to 95 MB", etc.
        # Group by base metric type

        parameter_groups = {}

        for param in flat_parameters:
            marker = param.get("marker", "")
            if not marker:
                continue

            # Determine base parameter from marker
            # Examples: "wpe_process_cpu", "receiver_mem", etc.
            base_param = self._extract_base_parameter(marker)
            range_name = self._extract_range_name(marker, base_param)

            # Initialize group if needed
            if base_param not in parameter_groups:
                parameter_groups[base_param] = {"root": None, "ranges": {}}

            # Store the parameter in the appropriate place
            if range_name:
                parameter_groups[base_param]["ranges"][range_name] = param
            else:
                parameter_groups[base_param]["root"] = param

        # Now reconstruct the hierarchical structure
        for base_param, group_data in parameter_groups.items():
            root_param = group_data["root"]
            range_params = group_data["ranges"]

            # If we don't have a root parameter, create synthetic one
            if not root_param and range_params:
                root_param = self._create_synthetic_subprocess_root(
                    base_param, list(range_params.values())
                )

            if not root_param:
                self.log(f"Warning: No data found for {base_param}", "warning")
                continue

            # Create the parameter structure
            param_struct = {
                "parameter": base_param,
                "metrics": self._extract_metrics(root_param),
            }

            # Add levelone entries for ranges
            if range_params:
                param_struct["levelone"] = []
                for range_name, range_param in range_params.items():
                    levelone_struct = {
                        "parameter": range_name,
                        "metrics": self._extract_metrics(range_param),
                    }
                    param_struct["levelone"].append(levelone_struct)

            hierarchical[base_param] = param_struct

        self.log(
            f"Reconstructed {len(hierarchical)} hierarchical subprocess parameters"
        )

        # Clean numpy types before returning
        return self.clean_numpy_types(hierarchical)

    def _extract_base_parameter(self, marker: str) -> str:
        """Extract base parameter name from subprocess marker

        Examples:
        "WPEPROCESS_CPU 0 to 10" -> "wpe_process_cpu"
        "RECEIVER_MEMORY 0 to 95 MB" -> "receiver_mem"
        """
        # Common patterns in subprocess markers
        if "WPEPROCESS_CPU" in marker:
            return "wpe_process_cpu"
        elif "RECEIVER_CPU" in marker:
            return "receiver_cpu"
        elif "RECEIVER_MEMORY" in marker:
            return "receiver_mem"
        elif "WPE_PROCESS_MEM" in marker:
            return "wpe_process_mem"

        # Fallback: extract base name before range specification
        import re

        # Pattern for "X to Y" ranges
        range_pattern = r"\s+\d+\s*to\s*\d+\s*\w*"
        base = re.sub(range_pattern, "", marker)

        # Pattern for "X+" ranges
        plus_pattern = r"\s+\d+\+\s*\w*"
        base = re.sub(plus_pattern, "", base)

        return base.strip().lower().replace(" ", "_")

    def _extract_range_name(self, marker: str, base_param: str) -> Optional[str]:
        """Extract range name from marker"""
        if not base_param or not marker.startswith(base_param):
            return None

        range_part = marker[len(base_param) :].strip()

        # If no range part or it's empty, try to extract from pattern
        if not range_part and self._is_range_based_marker(marker):
            # Try to extract the range pattern itself
            import re

            # Match patterns like "50 to 100 MB", "20+", etc.
            match = re.search(
                r"(\d+\s*to\s*\d+\s*\w*|\d+\+|less\s+than\s+\d+\s*\w*)", marker
            )
            if match:
                return match.group(1)

        return range_part if range_part else None

    def _is_range_based_marker(self, marker: str) -> bool:
        """Check if a marker represents a range-based metric

        Examples of range-based markers:
        - "WPEPROCESS_CPU 0 to 10"
        - "RECEIVER_MEMORY 0 to 95 MB"
        - "RECEIVER_MEMORY 150+ MB"
        """
        # Common patterns in subprocess range-based metrics
        range_patterns = [" to ", "+", " MB", "less than"]
        return any(pattern in marker for pattern in range_patterns)

    def _create_synthetic_subprocess_root(
        self, root_name: str, children: List[Dict]
    ) -> Dict:
        """
        Create synthetic root parameter for subprocess by aggregating children.

        For subprocess, ranges are complete coverage (e.g., 0-10, 10-20, 20+),
        so summing device counts is appropriate.
        """
        synthetic = {"marker": root_name, "metric_path": root_name, "metrics": {}}

        # Aggregate metrics from children
        base_count = sum(
            self._get_metric_value(c, "base_device_count", 0) for c in children
        )
        compare_count = sum(
            self._get_metric_value(c, "compare_device_count", 0) for c in children
        )

        synthetic["base_device_count"] = base_count
        synthetic["compare_device_count"] = compare_count

        # Calculate percentages if we have total device counts
        if children:
            first_child = children[0]
            base_total = self._get_metric_value(
                first_child, "base_total_device_count", 0
            )
            compare_total = self._get_metric_value(
                first_child, "compare_total_devices", 0
            )

            if base_total > 0:
                synthetic["base_percentage"] = (base_count / base_total) * 100
            else:
                synthetic["base_percentage"] = 0.0

            if compare_total > 0:
                synthetic["compare_percentage"] = (compare_count / compare_total) * 100
            else:
                synthetic["compare_percentage"] = 0.0

            # Calculate metrics_percentage as the difference percentage (standard ATA schema)
            if synthetic["base_percentage"] > 0:
                synthetic["metrics_percentage"] = (
                    (synthetic["compare_percentage"] - synthetic["base_percentage"])
                    / synthetic["base_percentage"]
                ) * 100
            else:
                synthetic["metrics_percentage"] = (
                    0.0 if synthetic["compare_percentage"] == 0 else 100.0
                )

            # Copy statistical fields from first child or aggregate
            synthetic["base_moving_average"] = self._get_metric_value(
                first_child, "base_moving_average", 0.0
            )
            synthetic["base_standard_deviation"] = self._get_metric_value(
                first_child, "base_standard_deviation", 0.0
            )
            synthetic["moving_average"] = self._get_metric_value(
                first_child, "moving_average", 0.0
            )
            synthetic["std_dev"] = self._get_metric_value(first_child, "std_dev", 0.0)

            # Calculate difference (relative frequency difference)
            if synthetic["base_percentage"] > 0:
                synthetic["difference"] = (
                    (synthetic["compare_percentage"] - synthetic["base_percentage"])
                    / synthetic["base_percentage"]
                ) * 100
            else:
                synthetic["difference"] = 0.0

            # Copy decision from first child or determine by aggregation
            synthetic["decision"] = self._get_metric_value(
                first_child, "decision", "Go"
            )

            # Conservative aggregation: any No Go -> overall No Go
            for child in children:
                if self._get_metric_value(child, "decision", "Go") == "No Go":
                    synthetic["decision"] = "No Go"
                    break

        return synthetic

    def _get_metric_value(self, param: Dict, field: str, default: Any) -> Any:
        """Get metric value from parameter, checking both direct and nested metrics"""
        # Check direct field
        if field in param:
            return param[field]

        # Check in metrics
        if "metrics" in param and isinstance(param["metrics"], dict):
            if field in param["metrics"]:
                return param["metrics"][field]

        return default

    def _extract_metrics(self, param_data: Dict) -> Dict[str, Any]:
        """Extract metrics from parameter data following standard ATA schema (no duplicates)"""
        # Start with metrics from param_data if available
        if "metrics" in param_data and isinstance(param_data["metrics"], dict):
            metrics = param_data["metrics"].copy()
        else:
            # Build metrics from available fields
            metrics = {}

        # Standard ATA fields only (no duplicates) - matching crashes feature
        # Integer fields
        int_fields = ["base_device_count", "compare_device_count"]
        for field in int_fields:
            if field in param_data:
                metrics[field] = int(param_data[field])
            elif field not in metrics:
                # Handle legacy field names for compatibility
                if field == "base_device_count" and "base_affected_count" in param_data:
                    metrics[field] = int(param_data["base_affected_count"])
                elif (
                    field == "compare_device_count"
                    and "compare_affected_count" in param_data
                ):
                    metrics[field] = int(param_data["compare_affected_count"])
                else:
                    metrics[field] = 0

        # Double/float fields - standard ATA schema only
        float_fields = [
            ("base_percentage", 0.0),
            ("compare_percentage", 0.0),
            ("metrics_percentage", 0.0),
            ("base_moving_average", 0.0),
            ("base_standard_deviation", 0.0),
            ("moving_average", 0.0),
            ("std_dev", 0.0),
            ("difference", 0.0),
        ]

        for field, default in float_fields:
            if field in param_data:
                metrics[field] = round(float(param_data[field]), 4)
            elif field not in metrics:
                # Handle legacy field names
                if field == "base_percentage" and "base_metrics" in param_data:
                    metrics[field] = round(float(param_data["base_metrics"]), 4)
                elif field == "compare_percentage" and "compare_metrics" in param_data:
                    metrics[field] = round(float(param_data["compare_metrics"]), 4)
                elif field == "metrics_percentage" and "difference" in param_data:
                    metrics[field] = round(float(param_data["difference"]), 4)
                else:
                    metrics[field] = float(default)

        # String fields
        if "decision" in param_data:
            metrics["decision"] = str(param_data["decision"])
        elif "decision" not in metrics:
            metrics["decision"] = "Go"

        metrics["tickets"] = metrics.get("tickets", "n/a")

        # Ensure all numeric values are properly typed
        for key, value in metrics.items():
            if key in int_fields and not isinstance(value, int):
                metrics[key] = int(value)
            elif key in [f[0] for f in float_fields] and not isinstance(value, float):
                metrics[key] = float(value)

        return self.clean_numpy_types(metrics)

    def reconstruct_from_decisions(self, flat_decisions: Dict) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure using generic pattern matching.
        Handles any subprocess metric pattern without hardcoded parent names.

        Args:
            flat_decisions: Dictionary with flat parameter names as keys
            Example: {"wpe_web_process_cpu/WEB_PROCESS_CPU 0 to 10": {...metrics...}}

        Returns:
            Hierarchical structure with process types as parents and ranges as children
        """
        hierarchical = {}
        parent_groups = {}

        self.log(f"Starting reconstruction for {len(flat_decisions)} decisions", "info")
        self.log(f"Decision keys: {list(flat_decisions.keys())[:10]}", "debug")

        # Generic pattern to detect parent-child relationships
        for param_name, metrics in flat_decisions.items():
            # Check if this appears to be a child (contains '/')
            if "/" in param_name:
                # This is a child marker with path separator
                parts = param_name.split("/", 1)
                parent_name = parts[0]
                range_name = parts[1]

                self.log(
                    f"Detected child marker: '{param_name}' -> parent: '{parent_name}', "
                    f"range: '{range_name}'",
                    "debug",
                )

                if parent_name not in parent_groups:
                    parent_groups[parent_name] = {
                        "parent_metrics": None,
                        "children": [],
                        "detected_as": "inferred_from_child",
                    }

                parent_groups[parent_name]["children"].append(
                    {
                        "range_name": range_name,
                        "metrics": metrics,
                        "full_path": param_name,
                    }
                )
            else:
                # Use pattern matching to detect potential parents
                is_potential_parent = False

                # Check if we already know about this parent from children
                if param_name in parent_groups:
                    is_potential_parent = True
                    parent_groups[param_name]["parent_metrics"] = metrics
                    parent_groups[param_name]["detected_as"] = "confirmed_parent"
                    self.log(f"Confirmed parent marker: '{param_name}'", "debug")
                else:
                    # Use pattern matching to detect potential parents
                    import re

                    parent_patterns = [
                        r".*_cpu$",  # Ends with _cpu
                        r".*_mem$",  # Ends with _mem
                        r".*_memory$",  # Ends with _memory
                        r".*process.*",  # Contains process
                        r".*streamer.*",  # Contains streamer
                        r".*receiver.*",  # Contains receiver
                    ]

                    for pattern in parent_patterns:
                        if re.match(pattern, param_name, re.IGNORECASE):
                            is_potential_parent = True
                            parent_groups[param_name] = {
                                "parent_metrics": metrics,
                                "children": [],
                                "detected_as": f"pattern_match:{pattern}",
                            }
                            self.log(
                                f"Pattern-matched parent: '{param_name}' (pattern: {pattern})",
                                "debug",
                            )
                            break

                if not is_potential_parent:
                    # Standalone metric (no children, doesn't match parent patterns)
                    hierarchical[param_name] = {
                        "metrics": self._extract_metrics(metrics)
                    }
                    self.log(f"Standalone metric: '{param_name}'", "debug")

        # Build hierarchical structure for grouped parameters
        for parent_name, group_data in parent_groups.items():
            if group_data["children"]:
                # Has children - create hierarchical structure
                # If no parent metrics, aggregate from children
                if group_data["parent_metrics"] is None:
                    self.log(
                        f"Aggregating parent metrics for '{parent_name}' from {len(group_data['children'])} children",
                        "debug",
                    )
                    parent_metrics = self._aggregate_parent_metrics_from_children(
                        group_data["children"]
                    )
                else:
                    parent_metrics = self._extract_metrics(group_data["parent_metrics"])

                hierarchical[parent_name] = {"metrics": parent_metrics, "levelone": []}

                # Add children with their metrics
                for child_info in group_data["children"]:
                    child_metrics = self._extract_metrics(child_info["metrics"])

                    # Log child metrics values for debugging
                    self.log(
                        f"Child '{child_info['range_name']}': "
                        f"base={child_metrics.get('base_device_count', 0)}, "
                        f"compare={child_metrics.get('compare_device_count', 0)}, "
                        f"decision={child_metrics.get('decision', 'Unknown')}",
                        "debug",
                    )

                    hierarchical[parent_name]["levelone"].append(
                        {
                            "parameter": child_info["range_name"],
                            "metrics": child_metrics,
                        }
                    )

                # Apply conservative decision if parent metrics were provided
                if group_data["parent_metrics"] is not None:
                    # Check if any child has No Go decision
                    any_no_go = any(
                        child.get("metrics", {}).get("decision") == "No Go"
                        for child in hierarchical[parent_name]["levelone"]
                    )
                    if any_no_go:
                        hierarchical[parent_name]["metrics"]["decision"] = "No Go"
            else:
                # No children but matched parent pattern - treat as standalone
                if group_data["parent_metrics"] is not None:
                    hierarchical[parent_name] = {
                        "metrics": self._extract_metrics(group_data["parent_metrics"])
                    }
                    self.log(f"Parent without children: '{parent_name}'", "debug")

        self.log(
            f"Reconstructed {len(flat_decisions)} decisions into {len(hierarchical)} parameters",
            "info",
        )
        return self.clean_numpy_types(hierarchical)

    def _aggregate_parent_metrics_from_children(
        self, children: List[Dict]
    ) -> Dict[str, Any]:
        """
        Aggregate parent metrics from child metrics.
        Used when parent row doesn't exist in flattened data.
        """
        parent_metrics = {
            "base_device_count": 0,
            "compare_device_count": 0,
            "base_affected_count": 0,
            "compare_affected_count": 0,
            "base_percentage": 100.0,
            "compare_percentage": 100.0,
            "metrics_percentage": 0.0,
            "base_moving_average": 0.0,
            "base_standard_deviation": 0.0,
            "decision": "Go",
            "tickets": "n/a",
            "moving_average": 0.0,
            "std_dev": 0.0,
            "difference": 0.0,
        }

        # Aggregate device counts
        for child_info in children:
            child_metrics = self._extract_metrics(child_info["metrics"])
            parent_metrics["base_device_count"] += child_metrics.get(
                "base_device_count", 0
            )
            parent_metrics["compare_device_count"] += child_metrics.get(
                "compare_device_count", 0
            )
            parent_metrics["base_affected_count"] += child_metrics.get(
                "base_affected_count", 0
            )
            parent_metrics["compare_affected_count"] += child_metrics.get(
                "compare_affected_count", 0
            )

            # Conservative decision: any No Go → overall No Go
            if child_metrics.get("decision") == "No Go":
                parent_metrics["decision"] = "No Go"

        # Calculate percentage difference if both counts exist
        base_count = parent_metrics["base_device_count"]
        compare_count = parent_metrics["compare_device_count"]
        if base_count > 0:
            parent_metrics["metrics_percentage"] = round(
                (compare_count / base_count) * 100, 2
            )
            parent_metrics["difference"] = round(
                ((compare_count - base_count) / base_count) * 100, 2
            )

        return parent_metrics

    def reconstruct_from_flat_parameters(
        self, flat_parameters: List[Dict]
    ) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from flat parameter list (for ATAResultSchema.build_parameters).

        Args:
            flat_parameters: List of parameter dictionaries with 'marker' field

        Returns:
            Hierarchical parameters dictionary
        """
        # Convert list to dict format expected by reconstruct_from_decisions
        flat_dict = {}
        for param in flat_parameters:
            marker = param.get("marker", "")
            if marker:
                flat_dict[marker] = param

        return self.reconstruct_from_decisions(flat_dict)

    def reconstruct_from_decision_result(self, decision_result: Dict) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from decision engine result

        Args:
            decision_result: Complete decision engine output

        Returns:
            Hierarchical parameters dictionary
        """
        if "parameters" not in decision_result:
            self.log("No parameters in decision result", "error")
            return {}

        parameters = decision_result["parameters"]

        # Handle different parameter formats
        if isinstance(parameters, list):
            return self.reconstruct_from_flat_parameters(parameters)
        elif isinstance(parameters, dict):
            # Already hierarchical?
            if self._is_hierarchical(parameters):
                return parameters
            else:
                # Convert dict to list format
                param_list = []
                for key, value in parameters.items():
                    if isinstance(value, dict):
                        param_list.append(
                            {
                                "marker": key,
                                "metric_path": key,
                                "metrics": value.get("metrics", {}),
                            }
                        )
                return self.reconstruct_from_flat_parameters(param_list)
        else:
            self.log(f"Unknown parameters format: {type(parameters)}", "error")
            return {}

    def _is_hierarchical(self, params: Dict) -> bool:
        """Check if parameters already have hierarchical structure"""
        for key, value in params.items():
            if isinstance(value, dict) and "levelone" in value:
                return True
        return False

    def validate_reconstruction(
        self, original: Any, reconstructed: Dict
    ) -> Tuple[bool, List[str]]:
        """
        Validate that reconstruction preserves all data

        Args:
            original: Original data (can be list of docs or dict)
            reconstructed: Reconstructed hierarchical data

        Returns:
            Tuple of (is_valid, list_of_issues)
        """
        issues = []

        # Count parameters at each level
        original_count = self._count_parameters(original)
        reconstructed_count = self._count_parameters(reconstructed)

        if original_count != reconstructed_count:
            issues.append(
                f"Parameter count mismatch: {original_count} vs {reconstructed_count}"
            )

        return len(issues) == 0, issues

    def _count_parameters(self, data: Any) -> int:
        """Count total parameters including nested ones"""
        count = 0

        if isinstance(data, dict):
            for key, value in data.items():
                count += 1
                if isinstance(value, dict) and "levelone" in value:
                    count += len(value["levelone"])
        elif isinstance(data, list):
            # For list of documents
            for doc in data:
                if isinstance(doc, dict) and "parameters" in doc:
                    count += self._count_parameters(doc["parameters"])
                else:
                    count += 1

        return count
