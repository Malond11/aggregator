"""
WiFi Blaster Decision Engine - SQL Compliant Implementation

This module implements decision logic that is 1:1 with the SQL CASE statement.
All field names and logic match exactly with wifi_blaster.sql.
"""

from typing import Dict, Any, List, Optional, Tuple
from src.utils.logger import logger as powertools_logger


class WifiBlasterDecisionEngine:
    """
    Decision engine for WiFi Blaster analysis.

    Implements modified decision logic:
    - base_affected_count = 0 → 'No Go'
    - marker IN ('moca', 'ethernet') → '' (empty string)
    - marker = 'great' AND percentage_diff > 0 → 'Go'
    - marker = 'great' AND percentage_diff < 0 → 'No Go'
    - marker = 'great' AND percentage_diff = 0 → 'Go'
    - percentage_diff > 0 → 'No Go'
    - percentage_diff < 0 → 'Go'
    - percentage_diff = 0 → 'Go' (no change is good)
    """

    def __init__(self, logger: Optional[Any] = None):
        """Initialize with optional logger."""
        self.logger = logger or powertools_logger
        self.decision_mode = None

    def calculate_decision_for_all_markers(self,
                                          metrics_result: Dict[str, Any],
                                          pipeline_parameters: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Calculate SQL-compliant decisions for all markers.

        Args:
            metrics_result: Output from metrics calculator with raw_details
            pipeline_parameters: Configuration with decision_modes

        Returns:
            Dict with overall decision, parameter decisions, and metadata
        """
        if pipeline_parameters is None:
            pipeline_parameters = {}

        # Extract metrics data
        if isinstance(metrics_result, dict):
            if "metrics_result" in metrics_result:
                actual_metrics = metrics_result["metrics_result"]
            else:
                actual_metrics = metrics_result
        else:
            self.logger.error(f"Invalid metrics_result type: {type(metrics_result)}")
            return self._create_error_response("Invalid metrics result format")

        # Get raw details (contains the marker data)
        raw_details = actual_metrics.get("raw_details", [])
        if not raw_details:
            self.logger.warning("No raw details found in metrics result", extra={})
            return self._create_no_data_response()

        # Get configuration
        vtc_entry = actual_metrics.get("vtc_entry", {})
        decision_modes = pipeline_parameters.get("decision_modes", {})
        decision_mode_field = pipeline_parameters.get("decision_mode_field", "release_type")
        parameters = pipeline_parameters.get("parameters", {})

        # Determine decision mode
        release_type = vtc_entry.get(decision_mode_field, "default")
        mode_config = decision_modes.get(release_type, decision_modes.get("default", {}))

        # Extract algorithm and time window
        if isinstance(mode_config, dict):
            self.decision_mode = mode_config.get("algorithm", "simplified")
            time_window = mode_config.get("time_window", mode_config.get("affected_device_count_window", 15))
        else:
            self.decision_mode = "simplified"
            time_window = 15

        self.logger.info(f"WiFi Blaster Decision Engine - Mode: {self.decision_mode}, Release: {release_type}")

        # Process each marker
        parameter_decisions = []
        no_go_count = 0

        for entry in raw_details:
            # Apply SQL-compliant decision logic
            if self.decision_mode == "3sigma":
                decision, reasoning, metrics = self._calculate_3sigma_decision(entry, parameters)
            else:
                decision, reasoning, metrics = self._calculate_simplified_decision(entry)

            # Count No Go decisions (ignore empty strings)
            if decision == "No Go":
                no_go_count += 1

            # Build parameter decision entry with SQL-exact fields and rounding
            param_decision = {
                "marker": entry.get("marker", "unknown"),
                "decision": decision,  # Can be "Go", "No Go", or "" (empty string)
                "reasoning": reasoning,
                "decision_metrics": metrics,
                "base_affected_count": entry.get("base_affected_count", 0),
                "compare_affected_count": entry.get("compare_affected_count", 0),
                # SQL rounds to 4 decimals
                "base_metrics": round(entry.get("base_metrics", 0.0), 4),
                "compare_metrics": round(entry.get("compare_metrics", 0.0), 4),
                "percentage_diff": round(entry.get("percentage_diff", entry.get("difference", 0.0)), 4),
                # Include difference field for schema compatibility (same value as percentage_diff)
                "difference": round(entry.get("difference", 0.0), 4),
                # SQL includes these total device fields
                "base_version_total_devices": entry.get("base_version_total_devices", 0),
                "compare_version_total_devices": entry.get("compare_version_total_devices", 0)
            }

            # Add statistical fields if present (SQL field names with rounding)
            if "moving_average" in entry:
                param_decision["moving_average"] = round(entry["moving_average"], 4)
            if "std_dev" in entry:
                param_decision["std_dev"] = round(entry["std_dev"], 4)

            parameter_decisions.append(param_decision)

        # Get platform from vtc_entry or metrics
        platform = vtc_entry.get("platform", actual_metrics.get("platform", ""))

        # Add platform to each parameter decision (SQL includes it)
        for param in parameter_decisions:
            param["platform"] = platform

        # Calculate overall decision (note: SQL doesn't define this, it's per-marker only)
        overall_decision = self.evaluate_overall_decision(parameter_decisions)

        # Structured decision summary logging for OTEL
        if no_go_count > 0:
            no_go_markers = [p["marker"] for p in parameter_decisions if p["decision"] == "No Go"][:5]
            self.logger.info(
                f"WiFi Blaster Decision Summary: {no_go_count} No Go markers out of {len(parameter_decisions)} total",
                extra={
                    "total_markers": len(parameter_decisions),
                    "no_go_count": no_go_count,
                    "no_go_markers": no_go_markers,
                    "final_decision": overall_decision,
                    "decision_mode": self.decision_mode,
                    "feature": "wifi_blaster"
                }
            )
        else:
            self.logger.info(
                f"WiFi Blaster Decision Summary: All {len(parameter_decisions)} markers passed (Go)",
                extra={
                    "total_markers": len(parameter_decisions),
                    "no_go_count": 0,
                    "final_decision": overall_decision,
                    "decision_mode": self.decision_mode,
                    "feature": "wifi_blaster"
                }
            )

        # Return structure matching SQL output format
        return {
            "decision": overall_decision,  # Note: SQL doesn't have overall decision
            "parameters": parameter_decisions,
            "metadata": {
                "decision_mode": self.decision_mode,
                "decision_mode_field": decision_mode_field,
                "release_type": release_type,
                "analysis_type": "simple_comparison" if self.decision_mode == "simplified" else "3sigma_statistical",
                "decision_logic": "sql_compliant_exact",
                "total_markers": len(parameter_decisions),
                "no_go_markers": no_go_count,
                "time_window": time_window,
                "platform": platform
            }
        }

    def _calculate_simplified_decision(self, entry: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """
        SQL-compliant simplified decision logic.

        Uses SQL field names and exact CASE logic.
        """
        # Use SQL field names
        base_metrics = entry.get("base_metrics", 0.0)
        compare_metrics = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        percentage_diff = entry.get("percentage_diff", entry.get("difference", 0.0))  # SQL name
        marker = entry.get("marker", "unknown").lower()

        # HIGHEST PRIORITY: Negligible threshold check
        if compare_metrics < 0.05:
            return "Go", "negligible_rate", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "decision_logic": f"negligible_rate_{compare_metrics:.6f}_less_than_0.05"
            }

        # SQL Rule 1: base_affected_count = 0 → 'No Go'
        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "decision_logic": "sql_case_when_base_zero"
            }

        # SQL Rule 2: marker IN ('moca', 'ethernet') → ''
        if marker in ['moca', 'ethernet']:
            return "", "marker_excluded", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "decision_logic": "sql_case_when_excluded_marker"
            }

        # SQL Rules 3-4: 'great' marker (inverted logic)
        if marker == 'great':
            if percentage_diff > 0:
                return "Go", "great_marker_positive_change", {
                    "base_metrics": base_metrics,
                    "compare_metrics": compare_metrics,
                    "percentage_diff": percentage_diff,
                    "decision_logic": "sql_case_when_great_positive"
                }
            elif percentage_diff < 0:
                return "No Go", "great_marker_negative_change", {
                    "base_metrics": base_metrics,
                    "compare_metrics": compare_metrics,
                    "percentage_diff": percentage_diff,
                    "decision_logic": "sql_case_when_great_negative"
                }
            else:
                # percentage_diff = 0 → 'Go' (no change is good)
                return "Go", "great_marker_no_change", {
                    "base_metrics": base_metrics,
                    "compare_metrics": compare_metrics,
                    "percentage_diff": percentage_diff,
                    "decision_logic": "zero_diff_go"
                }

        # SQL Rules 5-6: Normal markers
        if percentage_diff > 0:
            return "No Go", "percentage_diff_positive", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "decision_logic": "sql_case_when_positive_diff"
            }
        elif percentage_diff < 0:
            return "Go", "percentage_diff_negative", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "decision_logic": "sql_case_when_negative_diff"
            }
        else:
            # percentage_diff = 0 → 'Go' (no change is good)
            return "Go", "percentage_diff_zero", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "decision_logic": "zero_diff_go"
            }

    def _calculate_3sigma_decision(self, entry: Dict[str, Any], parameters: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """
        SQL-compliant decision with statistical fields for information only.

        Uses SQL field names and follows exact CASE logic.
        Statistical fields are included but do not affect decision.
        """
        # Use SQL field names
        base_metrics = entry.get("base_metrics", 0.0)
        compare_metrics = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        percentage_diff = entry.get("percentage_diff", entry.get("difference", 0.0))  # SQL name
        moving_average = entry.get("moving_average", entry.get("base_moving_average", 0.0))  # SQL name
        std_dev = entry.get("std_dev", entry.get("base_standard_deviation", 0.0))  # SQL name
        marker = entry.get("marker", "unknown").lower()

        # Statistical threshold (informational only)
        sigma_multiplier = parameters.get("sigma_multiplier", parameters.get("CONFIG_ATA_STD_MULTIPLIER", 3))
        threshold = (sigma_multiplier * std_dev) + moving_average

        # HIGHEST PRIORITY: Negligible threshold check
        if compare_metrics < 0.05:
            return "Go", "negligible_rate", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "moving_average": moving_average,
                "std_dev": std_dev,
                "threshold": threshold,
                "decision_logic": f"negligible_rate_{compare_metrics:.6f}_less_than_0.05"
            }

        # Apply exact SQL CASE logic (statistical fields don't affect decision)

        # SQL Rule 1: base_affected_count = 0 → 'No Go'
        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "moving_average": moving_average,
                "std_dev": std_dev,
                "threshold": threshold,
                "decision_logic": "sql_case_when_base_zero"
            }

        # SQL Rule 2: marker IN ('moca', 'ethernet') → ''
        if marker in ['moca', 'ethernet']:
            return "", "marker_excluded", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "moving_average": moving_average,
                "std_dev": std_dev,
                "threshold": threshold,
                "decision_logic": "sql_case_when_excluded_marker"
            }

        # SQL Rules 3-4: 'great' marker (inverted logic)
        if marker == 'great':
            if percentage_diff > 0:
                return "Go", "great_marker_positive_change", {
                    "base_metrics": base_metrics,
                    "compare_metrics": compare_metrics,
                    "percentage_diff": percentage_diff,
                    "moving_average": moving_average,
                    "std_dev": std_dev,
                    "threshold": threshold,
                    "decision_logic": "sql_case_when_great_positive"
                }
            elif percentage_diff < 0:
                return "No Go", "great_marker_negative_change", {
                    "base_metrics": base_metrics,
                    "compare_metrics": compare_metrics,
                    "percentage_diff": percentage_diff,
                    "moving_average": moving_average,
                    "std_dev": std_dev,
                    "threshold": threshold,
                    "decision_logic": "sql_case_when_great_negative"
                }
            else:
                # percentage_diff = 0 → 'Go' (no change is good)
                return "Go", "great_marker_no_change", {
                    "base_metrics": base_metrics,
                    "compare_metrics": compare_metrics,
                    "percentage_diff": percentage_diff,
                    "moving_average": moving_average,
                    "std_dev": std_dev,
                    "threshold": threshold,
                    "decision_logic": "zero_diff_go"
                }

        # SQL Rules 5-6: Normal markers
        if percentage_diff > 0:
            return "No Go", "percentage_diff_positive", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "moving_average": moving_average,
                "std_dev": std_dev,
                "threshold": threshold,
                "decision_logic": "sql_case_when_positive_diff"
            }
        elif percentage_diff < 0:
            return "Go", "percentage_diff_negative", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "moving_average": moving_average,
                "std_dev": std_dev,
                "threshold": threshold,
                "decision_logic": "sql_case_when_negative_diff"
            }
        else:
            # percentage_diff = 0 → 'Go' (no change is good)
            return "Go", "percentage_diff_zero", {
                "base_metrics": base_metrics,
                "compare_metrics": compare_metrics,
                "percentage_diff": percentage_diff,
                "moving_average": moving_average,
                "std_dev": std_dev,
                "threshold": threshold,
                "decision_logic": "zero_diff_go"
            }

    def evaluate_overall_decision(self, parameter_decisions: List[Dict[str, Any]]) -> str:
        """
        SQL-compliant overall decision aggregation.

        Ignores empty string decisions (neutral/excluded).
        Conservative: Any "No Go" → Overall "No Go"
        """
        if not parameter_decisions:
            return "Go"

        # Filter out empty string decisions (SQL neutrality)
        valid_decisions = [
            param for param in parameter_decisions
            if param.get("decision") and param.get("decision") != ""
        ]

        # If no valid decisions, default to Go
        if not valid_decisions:
            self.logger.debug("No valid decisions after filtering empty strings", extra={})
            return "Go"

        # Conservative: any No Go means overall No Go
        for param in valid_decisions:
            if param.get("decision") == "No Go":
                self.logger.debug(f"Found No Go for marker: {param.get('marker')}")
                return "No Go"

        return "Go"

    def _create_error_response(self, error_message: str) -> Dict[str, Any]:
        """Create error response with SQL-compliant structure."""
        return {
            "decision": "No Go",
            "parameters": [],
            "metadata": {
                "error": error_message,
                "decision_mode": self.decision_mode or "unknown",
                "analysis_type": "error",
                "total_markers": 0,
                "no_go_markers": 0
            }
        }

    def _create_no_data_response(self) -> Dict[str, Any]:
        """Create no-data response with SQL-compliant structure."""
        return {
            "decision": "Go",
            "parameters": [{
                "marker": "NO_DATA",
                "decision": "Go",
                "reasoning": "no_data_available",
                "decision_metrics": {},
                "base_affected_count": 0,
                "compare_affected_count": 0,
                "base_metrics": 0.0,
                "compare_metrics": 0.0,
                "percentage_diff": 0.0
            }],
            "metadata": {
                "decision_mode": self.decision_mode or "unknown",
                "analysis_type": "no_data",
                "total_markers": 1,
                "no_go_markers": 0
            }
        }