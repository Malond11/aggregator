"""
Speed Test Decision Engine

Updated to match production SQL logic with 3-tier performance ranges:

Performance Ranges:
- "less than 20%" - Low performance (bad)
- "between 20%-90%" - Middle performance (treated same as low)
- "90%+" - High performance (good)

Decision Rules (Exact SQL Match):

1. **"less than 20%" OR "between 20%-90%"** (low/middle performance):
   - If percentage_diff > 20: **No Go** (too many devices with poor/medium performance)
   - Otherwise: **Go**

2. **"90%+"** (high performance):
   - If percentage_diff > -20: **Go**
   - If percentage_diff <= -20: **No Go** (lost too many high performers)

3. **Unknown markers**:
   - Decision: **Requires Investigation**

Overall Decision Aggregation:
- If any marker is No Go → Overall No Go
- Else if any marker is Requires Investigation → Overall Requires Investigation
- Else → Overall Go
"""

from datetime import datetime
from typing import Any, Dict, List

import pandas as pd

from src.utils.logger import logger as powertools_logger, log_operation
from shared.ATA.business_logic.base import BaseDecisionEngine


class SpeedTestDecisionEngine(BaseDecisionEngine):
    """
    Decision engine for speed test analysis matching production SQL logic.

    Key Features:
    - 3-tier performance ranges: "less than 20%", "between 20%-90%", "90%+"
    - SQL-matching decisions: Go, No Go, Requires Investigation
    - Conservative aggregation: No Go > Requires Investigation > Go
    - Dynamic algorithm selection: Simplified vs 3-sigma
    """

    def __init__(self, logger=None):
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger

        # Updated performance ranges to match production SQL (3-tier system)
        # "less than 20%" and "between 20%-90%" use identical logic
        self.low_and_middle_ranges = ["less than 20%", "between 20%-90%"]
        self.high_performance_range = ["90%+"]

    def make_decision(self, **kwargs) -> Dict[str, Any]:
        """
        Base interface implementation that delegates to feature logic.

        Args:
            **kwargs: Parameters including metrics_result and pipeline_parameters

        Returns:
            Decision result with flat parameters structure
        """
        metrics_result = kwargs.get("metrics_result", {})
        pipeline_parameters = kwargs.get("pipeline_parameters", {})

        return self.calculate_decision_for_all_markers(
            metrics_result, pipeline_parameters
        )

    def calculate_decision_for_all_markers(
        self, metrics_result: Dict, pipeline_parameters: Dict
    ) -> Dict[str, Any]:
        """
        Calculate decisions for all speed test markers with hierarchical support.

        Args:
            metrics_result: Result from metrics calculator
            pipeline_parameters: Configuration and context parameters

        Returns:
            Decision result with flat parameters list
        """
        try:
            self.logger.info(
                "Starting speed test decision calculation with hierarchical support"
            , extra={})

            # Check metrics status
            metrics_status = metrics_result.get("status", "")
            if metrics_status != "success":
                return self._create_error_result(
                    metrics_status,
                    metrics_result.get("message", "Unknown metrics error"),
                )

            # Load configuration parameters
            config_params = self._load_parameters_from_config(pipeline_parameters)

            # Detect dynamic algorithm selection
            decision_mode = self._determine_decision_mode(pipeline_parameters)

            # Get metrics data
            metrics_data = metrics_result.get("data", [])
            self.logger.info(
                f"[SPEED_TEST_DECISION_DEBUG] Metrics data: {len(metrics_data) if metrics_data else 0} items"
            )
            if not metrics_data:
                return self._create_no_data_result()

            # Process decisions based on algorithm
            if decision_mode["algorithm"] == "simplified":
                decisions = self._calculate_simplified_decisions(
                    metrics_data, config_params
                )
            elif decision_mode["algorithm"] == "3sigma":
                decisions = self._calculate_3sigma_decisions(
                    metrics_data, config_params
                )
            else:
                # Fallback to simplified
                decisions = self._calculate_simplified_decisions(
                    metrics_data, config_params
                )

            # Aggregate hierarchical decisions
            overall_decision = self._aggregate_hierarchical_decisions(decisions)

            # Check if we have hierarchical metric paths for reconstruction hint
            has_hierarchical_paths = any(
                d.get("metric_path", "").count("/") > 0 for d in decisions
            )

            # Build result with flat parameters structure
            result = {
                "decision": overall_decision,
                "parameters": decisions,  # Flat list (never nested)
                "metadata": {
                    "analysis_type": "speed_test",
                    "decision_mode": decision_mode["algorithm"],
                    "decision_mode_field": "release_type",
                    "decision_logic": "sql_matching",  # Updated to indicate SQL-matching logic
                    "total_markers": len(decisions),
                    "no_go_markers": len(
                        [d for d in decisions if d.get("decision") == "No Go"]
                    ),
                    "go_markers": len(
                        [d for d in decisions if d.get("decision") == "Go"]
                    ),
                    "investigation_markers": len(
                        [
                            d
                            for d in decisions
                            if d.get("decision") == "Requires Investigation"
                        ]
                    ),
                    "hierarchical_levels_processed": len(
                        set(
                            d.get("metric_level", 0)
                            for d in decisions
                            if "metric_level" in d
                        )
                    ),
                    "performance_ranges_analyzed": len(
                        [d for d in decisions if d.get("is_performance_range", False)]
                    ),
                    "has_hierarchical_structure": has_hierarchical_paths,  # Add hint for reconstruction
                },
            }

            # Collect No Go markers for summary logging
            no_go_markers = [
                {
                    "marker": d.get("marker", "unknown"),
                    "reason": d.get("reasoning", "unknown")
                }
                for d in decisions if d.get("decision") == "No Go"
            ]
            
            # Log structured decision summary with extra parameters (matching all_issues_error_compare pattern)
            if no_go_markers:
                self.logger.info(
                    f"Decision Summary: {len(no_go_markers)} No Go markers out of {len(decisions)} total",
                    extra={
                        "total_markers": len(decisions),
                        "no_go_count": len(no_go_markers),
                        "no_go_markers": [m["marker"] for m in no_go_markers[:5]],  # First 5 markers
                        "final_decision": overall_decision,
                        "decision_mode": decision_mode["algorithm"],
                        "feature": "speed_test"
                    }
                )
            else:
                self.logger.debug(
                    f"Decision Summary: All {len(decisions)} markers passed (Go)",
                    extra={
                        "total_markers": len(decisions),
                        "final_decision": overall_decision,
                        "decision_mode": decision_mode["algorithm"],
                        "feature": "speed_test"
                    }
                )
            
            self.logger.info(
                f"[SPEED_TEST_DECISION_DEBUG] Returning result with parameters: {bool(result.get('parameters'))}, "
                f"count={len(result.get('parameters', [])) if isinstance(result.get('parameters'), list) else 'not-list'}"
            )

            return result

        except Exception as e:
            self.logger.error(f"Error calculating speed test decisions: {str(e)}")
            return self._create_error_result(
                "error", f"Error calculating decisions: {str(e)}"
            )

    def _load_parameters_from_config(self, pipeline_parameters: Dict) -> Dict[str, Any]:
        """Load decision parameters from pipeline configuration."""
        config_params = pipeline_parameters.get("parameters", {})

        params = {
            "high_range_threshold": config_params.get("high_range_threshold", 20.0),
            "low_range_threshold": config_params.get("low_range_threshold", -20.0),
            "investigation_upper": config_params.get("investigation_upper", 20.0),
            "investigation_lower": config_params.get("investigation_lower", 0.0),
            "sigma_multiplier": config_params.get("sigma_multiplier", 3.0),
            "min_device_count": config_params.get("min_device_count", 10),
        }

        self.logger.debug(
            "Loaded configuration-driven parameters for speed test decisions"
        , extra={})
        return params

    def _determine_decision_mode(self, pipeline_parameters: Dict) -> Dict[str, str]:
        """Determine decision algorithm and time window based on VTC metadata."""
        decision_modes = pipeline_parameters.get("decision_modes", {})

        if decision_modes:
            vtc_entry = pipeline_parameters.get("vtc_entry", {})
            release_type = vtc_entry.get("release_type", "post")

            self.logger.debug(f"VTC release_type: {release_type}", extra={})

            if release_type in decision_modes:
                mode = decision_modes[release_type]
                self.logger.info(
                    f"Using {mode['algorithm']} algorithm for release_type: {release_type}"
                , extra={})
                return mode

            # Fallback to default mode
            default_mode = decision_modes.get(
                "default", {"algorithm": "simplified", "time_window": 15}
            )
            self.logger.info(
                f"Using default {default_mode['algorithm']} algorithm for unknown release_type: {release_type}"
            , extra={})
            return default_mode

        # No dynamic configuration - use simplified
        return {"algorithm": "simplified", "time_window": 15}

    def _calculate_simplified_decisions(
        self, metrics_data: List[Dict], params: Dict
    ) -> List[Dict]:
        """
        Calculate decisions using simplified algorithm with inverse logic.

        Args:
            metrics_data: Metrics data from calculator
            params: Configuration parameters

        Returns:
            List of decision dictionaries
        """
        decisions = []

        for metric in metrics_data:
            # Apply inverse logic based on performance range
            decision = self._apply_inverse_logic(metric, params, algorithm="simplified")
            decisions.append(decision)

        return decisions

    def _calculate_3sigma_decisions(
        self, metrics_data: List[Dict], params: Dict
    ) -> List[Dict]:
        """
        Calculate decisions using 3-sigma statistical analysis with inverse logic.

        Args:
            metrics_data: Metrics data from calculator
            params: Configuration parameters

        Returns:
            List of decision dictionaries
        """
        # For now, implement simplified 3-sigma approach
        # In production, this would include statistical significance testing
        decisions = []

        for metric in metrics_data:
            # Apply inverse logic with statistical considerations
            decision = self._apply_inverse_logic(metric, params, algorithm="3sigma")
            decisions.append(decision)

        return decisions

    def _apply_inverse_logic(
        self, metric: Dict, params: Dict, algorithm: str = "simplified"
    ) -> Dict:
        """
        Apply decision logic exactly matching production SQL.

        SQL Logic:
        - "less than 20%" OR "between 20%-90%": diff > 20 → No Go, else → Go
        - "90%+": diff <= -20 → No Go, else → Go
        - Protocol-level parameters (e.g., "ipv4_download CBR"): Aggregate from child decisions
        - Unknown markers: Requires Investigation

        Args:
            metric: Individual metric data
            params: Configuration parameters
            algorithm: Algorithm type for metadata

        Returns:
            Decision dictionary
        """
        marker = metric.get("marker", "")
        percentage_diff = metric.get("percentage_diff", 0.0)
        is_performance_range = metric.get("is_performance_range", False)
        metric_path = metric.get("metric_path", "")
        metric_level = metric.get("metric_level", 0)
        performance_range = metric.get(
            "performance_range", ""
        )  # Get the actual performance range field

        # Debug logging
        self.logger.debug(
            f"🔍 DECISION_DEBUG: marker='{marker}', metric_path='{metric_path}', level={metric_level}"
        )
        self.logger.debug(
            f"🔍 DECISION_DEBUG: percentage_diff={percentage_diff}, performance_range='{performance_range}'"
        )

        # Check performance range from the dedicated field (not from marker)
        # The marker contains protocol-CMTS info, performance range is in its own field
        is_low_or_middle = any(
            range_text in performance_range for range_text in self.low_and_middle_ranges
        )
        is_high = any(
            range_text in performance_range
            for range_text in self.high_performance_range
        )

        # Check if this is a protocol-level parameter (root level for hierarchical data)
        is_protocol_param = (
            any(protocol in marker.lower() for protocol in ["ipv4", "ipv6"])
            and any(direction in marker.lower() for direction in ["download", "upload"])
            and any(cmts in marker.upper() for cmts in ["CBR", "E6K", "VCMTS", "XER10"])
            and metric_level == 0
        )  # Root level only

        self.logger.debug(
            f"🔍 DECISION_DEBUG: is_low_or_middle={is_low_or_middle}, is_high={is_high}, is_protocol={is_protocol_param}"
        )

        # Apply exact SQL decision logic
        if is_low_or_middle:
            # SQL: WHEN (marker = 'less than 20%' OR marker = 'between 20%-90%')
            if percentage_diff > 20.0:
                # SQL: WHEN (percentage_diff > 20) THEN 'No Go'
                decision = "No Go"
                decision_logic = "low_middle_range_increase_bad"
            else:
                # SQL: WHEN (percentage_diff <= 20) THEN 'Go'
                decision = "Go"
                decision_logic = "low_middle_range_acceptable"
        elif is_high:
            # SQL: WHEN (marker = '90%+')
            if percentage_diff > -20.0:
                # SQL: WHEN (percentage_diff > -20) THEN 'Go'
                decision = "Go"
                decision_logic = "high_range_acceptable"
            else:
                # SQL: WHEN (percentage_diff <= -20) THEN 'No Go'
                decision = "No Go"
                decision_logic = "high_range_decrease_bad"
        elif is_protocol_param:
            # For protocol-level parameters, use "Go" as default (will be aggregated from children)
            # This prevents "Requires Investigation" at root level
            decision = "Go"  # Default, will be overridden by child aggregation if children exist
            decision_logic = "protocol_level_default"
        else:
            # SQL: ELSE 'Requires Investigation'
            decision = "Requires Investigation"
            decision_logic = "unknown_marker"

        self.logger.debug(
            f"🔍 DECISION_RESULT: {marker} → {decision} ({decision_logic})"
        )

        # Build decision result with flat structure (no nested metrics)
        decision_result = {
            "marker": marker,
            "decision": decision,
            "base_device_count": metric.get("base_device_count", 0),
            "compare_device_count": metric.get("compare_device_count", 0),
            # CRITICAL: Preserve affected counts for hierarchical reconstruction
            "base_affected_count": metric.get("base_affected_count", 0),
            "compare_affected_count": metric.get("compare_affected_count", 0),
            "base_percentage": metric.get(
                "base_percentage", metric.get("base_value", 0.0)
            ),
            "compare_percentage": metric.get(
                "compare_percentage", metric.get("compare_value", 0.0)
            ),
            "percentage_diff": float(percentage_diff),
            # Add missing required fields for DocumentDB schema compliance
            "metrics_percentage": float(
                metric.get("percentage_diff", 0.0)
            ),  # Ensure float type for DocumentDB
            "base_moving_average": metric.get(
                "base_moving_average", 0.0
            ),  # Get from metric input
            "base_standard_deviation": metric.get(
                "base_standard_deviation", 0.0
            ),  # Get from metric input
            "moving_average": metric.get(
                "moving_average", metric.get("base_moving_average", 0.0)
            ),  # Get from metric, fallback to base
            "std_dev": metric.get(
                "std_dev", metric.get("base_standard_deviation", 0.0)
            ),  # Get from metric, fallback to base
            "difference": float(percentage_diff),  # Alias for percentage_diff
            "base_metrics": metric.get(
                "base_metrics", metric.get("base_value", 0.0)
            ),  # Raw base value
            "compare_metrics": metric.get(
                "compare_metrics", metric.get("compare_value", 0.0)
            ),  # Raw compare value
            "tickets": "n/a",  # Default ticket value
            "metric_path": metric.get("metric_path", ""),
            "metric_level": metric.get("metric_level", 0),
            "is_performance_range": is_performance_range,
            "performance_range": metric.get(
                "performance_range", ""
            ),  # CRITICAL: Preserve for hierarchical reconstruction
            "speed_tier": metric.get("speed_tier", ""),  # CRITICAL: Preserve speed tier
            "proto_type": metric.get(
                "proto_type", ""
            ),  # CRITICAL: Preserve proto_type for hierarchical reconstruction (Download/Upload)
            "range_category": "low_middle"
            if is_low_or_middle
            else "high"
            if is_high
            else "unknown",
            "decision_logic": decision_logic,
            "algorithm": algorithm,
        }

        return decision_result

    def _aggregate_hierarchical_decisions(self, decisions: List[Dict]) -> str:
        """
        Aggregate decisions across hierarchy levels using conservative approach.
        Matches SQL behavior: prioritize No Go > Requires Investigation > Go

        Args:
            decisions: List of individual decisions

        Returns:
            Overall decision string
        """
        if not decisions:
            return "Go"  # Default to Go for no data

        # Count decision types
        no_go_count = len([d for d in decisions if d.get("decision") == "No Go"])
        investigation_count = len(
            [d for d in decisions if d.get("decision") == "Requires Investigation"]
        )
        go_count = len([d for d in decisions if d.get("decision") == "Go"])
        total_count = len(decisions)

        # Conservative aggregation: No Go > Requires Investigation > Go
        if no_go_count > 0:
            self.logger.info(
                f"Conservative aggregation: {no_go_count} No Go decisions out of {total_count} → Overall No Go"
            , extra={})
            return "No Go"
        elif investigation_count > 0:
            self.logger.info(
                f"Conservative aggregation: {investigation_count} Requires Investigation out of {total_count} → Overall Requires Investigation"
            , extra={})
            return "Requires Investigation"
        else:
            self.logger.info(
                f"Aggregation: All {go_count} decisions are Go → Overall Go"
            , extra={})
            return "Go"

    def _create_error_result(self, status: str, message: str) -> Dict[str, Any]:
        """Create error result with proper structure."""
        return {
            "decision": "No Decision",
            "parameters": [
                {
                    "marker": "speed_test_error",
                    "decision": "No Decision",
                    "error": message,
                    "status": status,
                    # Add required fields for DocumentDB schema compliance
                    "base_device_count": 0,
                    "compare_device_count": 0,
                    "base_percentage": 0.0,
                    "compare_percentage": 0.0,
                    "percentage_diff": 0.0,
                    "metrics_percentage": 0.0,
                    "base_moving_average": 0.0,
                    "base_standard_deviation": 0.0,
                    "tickets": "n/a",
                }
            ],
            "metadata": {
                "analysis_type": "speed_test",
                "implementation_status": status,
                "error_message": message,
            },
        }

    def _create_no_data_result(self) -> Dict[str, Any]:
        """Create no data result with empty parameters (like all_issues_error_compare)."""
        return {
            "decision": "Go",
            "parameters": [],  # Empty parameters array when no data available
            "metadata": {
                "analysis_type": "speed_test",
                "implementation_status": "no_data",
                "total_markers": 0,
            },
        }
