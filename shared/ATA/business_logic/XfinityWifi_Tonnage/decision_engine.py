"""
XfinityWifi_Tonnage Decision Engine - Unified Implementation with Dynamic Mode Selection

Implements identical analysis logic to all_issues_error_compare.
Supports both simplified and 3-sigma statistical approaches based on configuration.

DECISION MODES:
1. SIMPLIFIED MODE (default for pre-releases):
   - ONLY Decision Rule: if compare_version% < base_version% → Go, else → No Go
   - R.Freq.Diff is calculated for reporting purposes only (not used in decision)

2. 3-SIGMA MODE (for production releases):
   - Complex statistical approach with 15-day rolling window
   - Formula: final_decision = 3 * std_dev_percentage + moving_average_percentage
   - Both values MUST be in percentage units (0-100 scale)
   - Multiple post-processing rules for edge cases

Mode selection is based on VTC release_type field and configuration.
"""

from ...observability.performance_profiler import profile_operation
import logging
import os
from typing import Dict, Tuple, Any, Optional

from src.utils.logger import logger as powertools_logger, log_operation


class XfinityWifiTonnageDecisionEngine:
    """
    Unified XfinityWifi_Tonnage Decision Engine with dynamic mode selection.

    Supports two decision modes:
    1. simplified: Pure comparison logic (compare% < base% → Go)
    2. 3sigma: Complex statistical analysis with 15-day rolling window

    Mode is selected based on VTC release_type and configuration.
    """

    def __init__(self, logger: Optional[logging.Logger] = None) -> None:
        """
        Initialize XfinityWifiTonnageDecisionEngine with injected dependencies.

        Args:
            logger: Logger instance for decision logging
        """
        self.logger = logger or powertools_logger
        self.decision_mode = None  # Will be set dynamically based on VTC data

    def calculate_decision_for_all_markers(self,
                                          metrics_result: Dict[str, Any],
                                          pipeline_parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process all markers in metrics_result with dynamic mode selection.

        Args:
            metrics_result: Output from MetricsCalculator.calculate_metrics
            pipeline_parameters: Configuration parameters from JSON config

        Returns:
            Dict with structure matching ATAResultSchema
        """

        # Determine decision mode based on VTC data and configuration
        vtc_entry = pipeline_parameters.get("vtc_entry", {})
        decision_modes = pipeline_parameters.get("decision_modes", {"pre": "simplified", "post": "3sigma", "default": "simplified"})
        decision_mode_field = pipeline_parameters.get("decision_mode_field", "release_type")

        # Extract the field value that determines the decision mode
        field_value = vtc_entry.get(decision_mode_field, "").lower() if vtc_entry else ""

        # Handle enhanced decision_modes configuration format
        mode_config = None
        dynamic_time_window = None

        if field_value and field_value in decision_modes:
            mode_config = decision_modes.get(field_value)
        else:
            mode_config = decision_modes.get("default")

        # Extract algorithm and time_window from configuration
        if isinstance(mode_config, dict):
            # Enhanced format: {"algorithm": "simplified", "time_window": 60}
            self.decision_mode = mode_config.get("algorithm", "simplified")
            dynamic_time_window = mode_config.get("time_window")
            resolved_from = field_value if field_value in decision_modes else "default"

            self.logger.debug(
                f"🎯 ENHANCED_DECISION_MODE_SELECTION: {decision_mode_field}='{field_value}' → "
                f"algorithm='{self.decision_mode}', time_window={dynamic_time_window} | "
                f"resolved_from='{resolved_from}' | vtc_id={vtc_entry.get('_id', 'unknown')}"
            )
        else:
            # Legacy format: simple string (backward compatibility)
            self.decision_mode = mode_config or "simplified"
            self.logger.debug(
                f"🎯 LEGACY_DECISION_MODE: Using legacy format → mode='{self.decision_mode}' | "
                f"vtc_id={vtc_entry.get('_id', 'unknown')}"
            )

        # Extract parameters from pipeline_parameters instead of env vars
        std_multiplier = pipeline_parameters.get("CONFIG_ATA_STD_MULTIPLIER", 3.0)
        min_device_threshold = pipeline_parameters.get("CONFIG_ATA_MIN_DEVICE_THRESHOLD", 10)
        date_wise_min_threshold = pipeline_parameters.get("date_wise_min_threshold", 0.05)

        self.logger.debug(
            f"Processing decision for all markers with parameters: "
            f"std_multiplier={std_multiplier}, "
            f"min_device_threshold={min_device_threshold}, "
            f"date_wise_min_threshold={date_wise_min_threshold}"
        )

        # Process each marker in raw_details
        raw_details = metrics_result.get("raw_details", [])
        final_decision = "Go"
        decisions = {}
        release_type_value = "post"
        if isinstance(vtc_entry, dict):
            release_type_value = vtc_entry.get(decision_mode_field, vtc_entry.get("release_type", "post")) or "post"
        release_type_value = str(release_type_value).lower()

        # Handle both list and dict formats for backward compatibility
        if isinstance(raw_details, list):
            # New format: list of marker dictionaries
            updated_raw_details = []
            for marker_data in raw_details:
                marker_name = marker_data.get("marker")
                if not marker_name:
                    continue

                decision = self.calculate_decision(
                    marker=marker_name,
                    marker_data=marker_data,
                    std_multiplier=std_multiplier,
                    min_device_threshold=min_device_threshold,
                    date_wise_min_threshold=date_wise_min_threshold,
                    percentage_diff_threshold=pipeline_parameters.get("percentage_diff_threshold", 100.0),
                    release_type=release_type_value,
                )

                decisions[marker_name] = decision
                if decision["decision"] == "No Go":
                    final_decision = "No Go"

                # Update the marker_data with decision information
                updated_marker_data = marker_data.copy()
                updated_marker_data.update({
                    'decision': decision["decision"],
                    'reasoning': decision["reasoning"],
                    'decision_metrics': decision["metrics"],
                })

                updated_raw_details.append(updated_marker_data)

            # Update raw_details with decision information
            raw_details = updated_raw_details
        else:
            # Legacy format: dict of marker_name -> marker_data
            for marker_name, marker_data in raw_details.items():
                decision = self.calculate_decision(
                    marker=marker_name,
                    marker_data=marker_data,
                    std_multiplier=std_multiplier,
                    min_device_threshold=min_device_threshold,
                    date_wise_min_threshold=date_wise_min_threshold,
                    percentage_diff_threshold=pipeline_parameters.get("percentage_diff_threshold", 100.0),
                    release_type=release_type_value,
                )

                decisions[marker_name] = decision
                if decision["decision"] == "No Go":
                    final_decision = "No Go"

                # Update the marker_data with decision information
                raw_details[marker_name].update({
                    'decision': decision["decision"],
                    'reasoning': decision["reasoning"],
                    'decision_metrics': decision["metrics"],
                })

        # Collect No Go markers for summary logging
        no_go_markers = []
        for marker_name, decision in decisions.items():
            if decision.get("decision") == "No Go":
                no_go_markers.append({
                    "marker": marker_name,
                    "reason": decision.get("reasoning", "unknown")
                })

        # Log summary of decisions (INFO level for important summary, individual markers already at DEBUG)
        if no_go_markers:
            self.logger.info(
                f"XfinityWifi_Tonnage Decision Summary: {len(no_go_markers)} No Go markers out of {len(raw_details)} total",
                extra={
                    "total_markers": len(raw_details),
                    "no_go_count": len(no_go_markers),
                    "no_go_markers": [m["marker"] for m in no_go_markers[:5]],  # First 5 markers
                    "final_decision": final_decision,
                    "decision_mode": self.decision_mode
                }
            )
        else:
            self.logger.debug(
                f"XfinityWifi_Tonnage Decision Summary: All {len(raw_details)} markers passed (Go)",
                extra={
                    "total_markers": len(raw_details),
                    "final_decision": final_decision,
                    "decision_mode": self.decision_mode
                }
            )

        # Format result according to ATAResultSchema
        metadata = {
            "decision_mode": self.decision_mode,
            "decision_mode_field": decision_mode_field,
            "analysis_type": "3sigma_statistical" if self.decision_mode == "3sigma" else "simple_comparison",
            "decision_logic": "sql_compliant" if self.decision_mode == "3sigma" else "compare_less_than_base",
            "total_markers": len(raw_details),
            "no_go_markers": len([d for d in decisions.values() if d.get("decision") == "No Go"])
        }

        # Add the field value if it's available
        if field_value:
            metadata[decision_mode_field] = field_value

        # Add time window resolution details if available
        if dynamic_time_window is not None:
            metadata["time_window_resolution"] = {
                "resolved_time_window": dynamic_time_window,
                "resolved_from": resolved_from if isinstance(mode_config, dict) else "legacy"
            }

        # Convert list format to dict with proper ATA schema
        parameters_dict = {}
        if isinstance(raw_details, list):
            # Convert list to dict with marker names as keys and proper field mapping
            for marker_data in raw_details:
                marker_name = marker_data.get("marker")
                if marker_name:
                    # Transform to ATA schema format with correct field names
                    parameters_dict[marker_name] = {
                        "metrics": {
                            # Correct field names for ATA schema
                            "base_device_count": marker_data.get("base_affected_count", 0),
                            "compare_device_count": marker_data.get("compare_affected_count", 0),
                            "metrics_percentage": round(marker_data.get("difference", 0.0), 4),
                            "base_percentage": round(marker_data.get("base_metrics", 0.0), 4),
                            "compare_percentage": round(marker_data.get("compare_metrics", 0.0), 4),
                            "base_moving_average": round(marker_data.get("base_moving_average", 0.0), 4),
                            "base_standard_deviation": round(marker_data.get("base_standard_deviation", 0.0), 4),
                            # API compatibility fields
                            "moving_average": round(marker_data.get("moving_average", 0.0), 4),
                            "std_dev": round(marker_data.get("std_dev", 0.0), 4),
                            "difference": round(marker_data.get("difference", 0.0), 5),
                            "difference_raw": round(marker_data.get("difference_raw", 0.0), 5),
                            # Decision and metadata
                            "decision": marker_data.get("decision", "No Decision"),
                            "tickets": "n/a"
                        }
                    }
                    # Copy percentile fields if present
                    percentile_keys = [
                        "base_25_percentile","base_50_percentile","base_75_percentile",
                        "base_90_percentile","base_95_percentile","base_99_percentile",
                        "compare_25_percentile","compare_50_percentile","compare_75_percentile",
                        "compare_90_percentile","compare_95_percentile","compare_99_percentile",
                    ]
                    for k in percentile_keys:
                        if k in marker_data:
                            parameters_dict[marker_name]["metrics"][k] = round(float(marker_data.get(k, 0.0)), 4)
        else:
            # Already in dict format (legacy case)
            parameters_dict = raw_details

        return {
            "decision": final_decision,
            "parameters": parameters_dict,  # Now always a dict
            "metadata": metadata
        }

    @profile_operation("decision_calculation", metadata={"component": "decision_engine"})
    def calculate_decision(self,
                          marker: str,
                          marker_data: Dict = None,
                          std_multiplier: float = 3.0,
                          min_device_threshold: int = 10,
                          date_wise_min_threshold: float = 0.05,
                          percentage_diff_threshold: float = 100.0,
                          compare_metrics: float = None,
                          base_metrics: float = None,
                          rolling_metrics: Dict = None,
                          compare_total_device_count: int = None,
                          difference: float = None,
                          **kwargs) -> Dict[str, Any]:
        """
        Calculate XfinityWifi_Tonnage decision using the appropriate mode (simplified or 3-sigma)

        Args:
            marker: Error code being analyzed
            marker_data: Dictionary containing marker-specific metrics and stats
            std_multiplier: Standard deviation multiplier for 3-sigma mode
            min_device_threshold: Minimum device count threshold
            date_wise_min_threshold: SQL Date Wise minimum threshold (0.05%)
            percentage_diff_threshold: SQL Date Wise R.Freq.Diff threshold (100%)
            compare_metrics: Compare version percentage (backward compatibility)
            base_metrics: Base version current percentage (backward compatibility)
            rolling_metrics: Dictionary containing base version stats (backward compatibility)
            compare_total_device_count: Total devices for compare version
            difference: Difference metric
            **kwargs: Additional parameters for compatibility

        Returns:
            Decision dictionary with decision, reasoning, and metrics
        """

        # Route to appropriate decision logic based on mode
        if self.decision_mode == "3sigma":
            return self._calculate_3sigma_decision(
                marker=marker,
                marker_data=marker_data,
                std_multiplier=std_multiplier,
                min_device_threshold=min_device_threshold,
                date_wise_min_threshold=date_wise_min_threshold,
                percentage_diff_threshold=percentage_diff_threshold,
                compare_metrics=compare_metrics,
                base_metrics=base_metrics,
                rolling_metrics=rolling_metrics,
                compare_total_device_count=compare_total_device_count,
                difference=difference,
                **kwargs
            )
        else:
            # Default to simplified mode
            return self._calculate_simplified_decision(
                marker=marker,
                marker_data=marker_data,
                compare_metrics=compare_metrics,
                base_metrics=base_metrics,
                rolling_metrics=rolling_metrics,
                **kwargs
            )

    def _calculate_simplified_decision(self,
                                     marker: str,
                                     marker_data: Dict = None,
                                     compare_metrics: float = None,
                                     base_metrics: float = None,
                                     rolling_metrics: Dict = None,
                                     **kwargs) -> Dict[str, Any]:
        """
        Calculate decision using XfinityWifi_Tonnage specific logic.
        Decision Rule: if |difference| < 5.0 → Go, else → No Go
        Where difference = 100 * (avg_per_device_compare - avg_per_device_base)
        """

        # Use marker_data if provided, otherwise fall back to rolling_metrics for compatibility
        if marker_data:
            data = marker_data
        elif rolling_metrics and marker in rolling_metrics:
            data = rolling_metrics[marker]
        else:
            self.logger.warning(f"No data found for {marker} - defaulting to Go", extra={})
            return {
                "decision": "Go",
                "reasoning": "no_data_available",
                "metrics": {}
            }

        release_type = str(kwargs.get("release_type", "post") or "post").lower()

        base_current = base_metrics or data.get('base_metrics', 0.0) or data.get('base_current_percentage', 0.0)
        compare_percentage = compare_metrics or data.get('compare_metrics', 0.0) or data.get('compare_current_percentage', 0.0)
        difference_scaled = data.get('difference', 0.0)
        difference_raw = data.get('difference_raw')
        if difference_raw is None:
            difference_raw = abs(difference_scaled) / 100 if difference_scaled is not None else 0.0

        if release_type != "post":
            if compare_percentage < 0.05:
                return {
                    "decision": "Go",
                    "reasoning": "compare_below_minimum_threshold",
                    "metrics": {
                        "base_metrics": base_current,
                        "compare_metrics": compare_percentage,
                        "difference": difference_scaled,
                        "difference_raw": difference_raw,
                        "minimum_threshold": 0.05,
                        "decision_logic": "priority_minimum_threshold"
                    }
                }

            base_affected_count = data.get('base_affected_count', None)
            if base_affected_count == 0:
                return {
                    "decision": "No Go",
                    "reasoning": "base_affected_count_zero",
                    "metrics": {
                        "base_affected_count": base_affected_count,
                        "compare_percentage": compare_percentage,
                        "difference": difference_scaled,
                        "difference_raw": difference_raw,
                    }
                }

            if base_current == 0.0 and compare_percentage == 0.0:
                concluded_decision = 'go'
                rule_applied = "both_zero_no_change"
            elif compare_percentage > base_current and compare_percentage > 0.05:
                concluded_decision = 'no_go'
                rule_applied = "simplified_both_conditions_met"
            else:
                concluded_decision = 'go'
                rule_applied = "simplified_conditions_not_met"

            if base_current > 0:
                r_freq_diff = ((compare_percentage - base_current) / base_current) * 100
            else:
                r_freq_diff = 0.0

            formatted_decision = self._format_decision(concluded_decision)

            return {
                "decision": formatted_decision,
                "reasoning": rule_applied,
                "metrics": {
                    "base_metrics": base_current,
                    "compare_metrics": compare_percentage,
                    "difference": difference_scaled,
                    "difference_raw": difference_raw,
                    "r_freq_diff": r_freq_diff,
                    "decision_logic": "compare_less_than_base"
                }
            }

        DEGRADATION_THRESHOLD = 25.0

        if difference_raw > DEGRADATION_THRESHOLD:
            concluded_decision = 'no_go'
            rule_applied = "sql_compliant_threshold_exceeded"
        else:
            concluded_decision = 'go'
            rule_applied = "sql_compliant_within_threshold"

        formatted_decision = self._format_decision(concluded_decision)

        return {
            "decision": formatted_decision,
            "reasoning": rule_applied,
            "metrics": {
                "base_metrics": base_current,
                "compare_metrics": compare_percentage,
                "difference": difference_scaled,
                "difference_raw": difference_raw,
                "threshold": DEGRADATION_THRESHOLD,
                "decision_logic": "improvement_always_go_degradation_threshold"
            }
        }

    def _calculate_3sigma_decision(self,
                                  marker: str,
                                  marker_data: Dict = None,
                                  std_multiplier: float = 3.0,
                                  min_device_threshold: int = 10,
                                  date_wise_min_threshold: float = 0.05,
                                  percentage_diff_threshold: float = 100.0,
                                  compare_metrics: float = None,
                                  base_metrics: float = None,
                                  rolling_metrics: Dict = None,
                                  compare_total_device_count: int = None,
                                  **kwargs) -> Dict[str, Any]:
        """
        Calculate decision using 3-sigma statistical logic with SQL parity.

        CRITICAL: This implementation matches SQL exactly.

        SQL Decision Order:
        1. base_affected_count = 0 → No Go
        2. Date Wise Comparison checks → No Go (if ALL conditions met)
        3. compare_metrics < 0.00021 → Go
        4. Non-Date Wise Comparison → No Go (if conditions met)
        5. ELSE → Go

        Core Formula: final_decision = 3 * std_dev_percentage + moving_average_percentage

        IMPORTANT: All values (std_dev, moving_average) MUST be in percentage units
        """

        # Use marker_data if provided, otherwise fall back to rolling_metrics for compatibility
        if marker_data:
            data = marker_data
        elif rolling_metrics and marker in rolling_metrics:
            data = rolling_metrics[marker]
        else:
            self.logger.warning(f"No data found for {marker} - defaulting to Go", extra={})
            return {
                "decision": "Go",
                "reasoning": "no_data_available",
                "metrics": {}
            }

        # Extract required values first
        base_moving_average = data.get('base_moving_average', 0.0)  # percentage
        base_std_dev_percentage = data.get('base_standard_deviation', 0.0)  # percentage
        base_current = base_metrics or data.get('base_metrics', 0.0) or data.get('base_current_percentage', 0.0)
        compare_percentage = compare_metrics or data.get('compare_metrics', 0.0) or data.get('compare_current_percentage', 0.0)

        # PRIORITY CHECK: If compare percentage < 0.05%, it's automatically Go
        # This takes precedence over ALL other rules including base_affected_count = 0
        if compare_percentage < date_wise_min_threshold:
            self.logger.debug(
                f"🟢 AUTO_GO: {marker} | compare_percentage={compare_percentage:.4f}% < {date_wise_min_threshold}% threshold | "
                f"Negligible percentage always returns Go regardless of other conditions"
            , extra={})
            return {
                "decision": "Go",
                "reasoning": "compare_below_minimum_threshold",
                "metrics": {
                    "compare_percentage": compare_percentage,
                    "date_wise_min_threshold": date_wise_min_threshold,
                    "decision_logic": "priority_minimum_threshold"
                }
            }

        # SQL Line 19: if base_affected_count == 0, decision is 'No Go'
        # (Now only applies if compare >= 0.05%)
        base_affected_count = data.get('base_affected_count', None)
        if base_affected_count == 0:
            return {
                "decision": "No Go",
                "reasoning": "base_affected_count_zero",
                "metrics": {
                    "base_affected_count": base_affected_count,
                    "compare_percentage": compare_percentage
                }
            }

        # Get comparison type (defaults to Date Wise Comparison)
        comparison_type = data.get('comparison_type', 'Date Wise Comparison')

        # Validate percentage-based standard deviation is available
        if 'base_standard_deviation' not in data:
            self.logger.warning(
                f"Missing base_standard_deviation for {marker}, falling back to zero. "
                f"Available fields: {list(data.keys())}"
            )
            base_std_dev_percentage = 0.0

        # Apply 3-sigma formula with consistent percentage units
        # SQL: ((3 * base_version_std_data) + base_version_avg_data)
        final_decision_threshold = (std_multiplier * base_std_dev_percentage) + base_moving_average

        # Debug logging to show the calculation
        self.logger.debug(
            f"XfinityWifi_Tonnage 3-Sigma calculation for {marker}: "
            f"threshold = ({std_multiplier} * {base_std_dev_percentage:.4f}%) + {base_moving_average:.4f}% = {final_decision_threshold:.4f}%"
        )

        # Determine if 3-sigma threshold is breached
        threshold_breached = final_decision_threshold < compare_percentage

        # Calculate R.Freq.Diff using relative percentage change
        # SQL: (((compare_metrics - base_metrics) / base_metrics) * 100)
        if base_current > 0:
            r_freq_diff = ((compare_percentage - base_current) / base_current) * 100
        else:
            r_freq_diff = 0.0

        # SQL Date Wise Comparison logic
        # WHEN (comparison_type = 'Date Wise Comparison')
        #      AND (3-sigma breached)
        #      AND (r_freq_diff > 50) -- Changed from 100% to 50% per POST release requirements
        #      AND (compare > 0.05)
        # THEN 'No Go'
        if comparison_type == 'Date Wise Comparison':
            # Use 50% threshold instead of 100% for POST releases
            post_threshold = 50.0  # Changed from 100% to 50% for XfinityWifi_Tonnage
            sql_datewise_conditions_met = (
                threshold_breached and
                r_freq_diff > post_threshold and  # NO abs() - only positive increases > 50%
                compare_percentage > date_wise_min_threshold
            )

            if sql_datewise_conditions_met:
                # All SQL conditions met - path to "No Go" in Date Wise Comparison
                concluded_decision = 'no_go'
                rule_applied = "sql_datewise_all_conditions_met"
                self.logger.debug(
                    f"🎯 XfinityWifi_Tonnage SQL_DATEWISE_NO_GO: {marker} | "
                    f"threshold_breached={threshold_breached}, "
                    f"r_freq_diff={r_freq_diff:.2f}% > {post_threshold}%, "
                    f"compare={compare_percentage:.4f}% > {date_wise_min_threshold}"
                )
                # Return early for Date Wise No Go
                return {
                    "decision": self._format_decision(concluded_decision),
                    "reasoning": rule_applied,
                    "metrics": {
                        "threshold": final_decision_threshold,
                        "base_current": base_current,
                        "compare_percentage": compare_percentage,
                        "r_freq_diff": r_freq_diff,
                        "std_multiplier": std_multiplier,
                        "base_moving_average": base_moving_average,
                        "base_std_dev": base_std_dev_percentage,
                        "decision_logic": "3sigma_statistical",
                        "comparison_type": comparison_type
                    }
                }

        # SQL: Ultra-low threshold check AFTER Date Wise
        # WHEN compare_metrics < 0.00021 THEN 'Go'
        ultra_low_threshold = kwargs.get('ultra_low_threshold', 0.00021)
        if compare_percentage < ultra_low_threshold:
            return {
                "decision": "Go",
                "reasoning": "ultra_low_compare_metrics",
                "metrics": {
                    "compare_percentage": compare_percentage,
                    "ultra_low_threshold": ultra_low_threshold,
                    "comparison_type": comparison_type
                }
            }

        # SQL Non-Date Wise Comparison logic (PRE-RELEASE LOGIC)
        # WHEN (comparison_type != 'Date Wise Comparison')
        #      AND ((compare_metrics - base_version_avg_data) > 2)
        #      AND (3-sigma breached)
        # THEN 'No Go'
        if comparison_type != 'Date Wise Comparison':
            non_datewise_conditions_met = (
                (compare_percentage - base_moving_average) > 2 and
                threshold_breached
            )

            if non_datewise_conditions_met:
                concluded_decision = 'no_go'
                rule_applied = "sql_non_datewise_conditions_met"
                self.logger.debug(
                    f"📊 XfinityWifi_Tonnage SQL_NON_DATEWISE_NO_GO: {marker} | "
                    f"(compare - avg) = {compare_percentage - base_moving_average:.4f} > 2, "
                    f"threshold_breached={threshold_breached}"
                )
            else:
                concluded_decision = 'go'
                rule_applied = "sql_non_datewise_conditions_not_met"
                self.logger.debug(
                    f"✅ XfinityWifi_Tonnage SQL_NON_DATEWISE_GO: {marker} | Conditions not met"
                , extra={})
        else:
            # Date Wise but conditions not met - DEFAULT to "Go" per SQL ELSE clause
            concluded_decision = 'go'
            rule_applied = "sql_datewise_conditions_not_met"
            self.logger.debug(
                f"🛡️ XfinityWifi_Tonnage SQL_DATEWISE_GO: {marker} | Missing required conditions: "
                f"threshold_breached={threshold_breached}, "
                f"r_freq_diff_above_50={r_freq_diff > 50.0}, "
                f"compare_above_0.05={compare_percentage > date_wise_min_threshold}"
            )

        # Additional safety rule: minimum device count (only applies if threshold > 0)
        if min_device_threshold > 0 and compare_total_device_count and compare_total_device_count < min_device_threshold:
            concluded_decision = 'go'
            rule_applied = "min_device_count_safety"

        # Return structured decision result
        return {
            "decision": self._format_decision(concluded_decision),
            "reasoning": rule_applied,
            "metrics": {
                "threshold": final_decision_threshold,
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "std_multiplier": std_multiplier,
                "base_moving_average": base_moving_average,
                "base_std_dev": base_std_dev_percentage,
                "decision_logic": "3sigma_statistical",
                "comparison_type": comparison_type
            }
        }

    def _format_decision(self, decision: str) -> str:
        """
        Format decision string to standardized format

        Args:
            decision: Raw decision string ('go', 'no_go', etc.)

        Returns:
            Formatted decision: 'Go' or 'No Go'
        """
        decision_lower = decision.lower().strip()
        if decision_lower in ['go', 'go_']:
            return 'Go'
        elif decision_lower in ['no_go', 'no-go', 'nogo']:
            return 'No Go'
        else:
            # Fallback - capitalize first letter
            return decision.title()

    def evaluate_overall_decision(self, parameter_decisions: Dict[str, str]):
        """Evaluate overall Go/No-Go based on all parameters"""
        if not parameter_decisions:
            return "Go", {"reason": "No parameter decisions provided"}
        if any(dec == "No Go" for dec in parameter_decisions.values()):
            return "No Go", {"reason": "At least one parameter is No Go"}
        return "Go", {"reason": "All parameters are Go"}

    def get_decision_thresholds(self) -> Dict[str, float]:
        """Return current decision thresholds/configuration based on active mode"""
        if self.decision_mode == "3sigma":
            return {
                "mode": "3sigma",
                "std_multiplier": 3.0,
                "date_wise_min_threshold": 0.05,
                "percentage_diff_threshold": 50.0,  # Changed to 50% for XfinityWifi_Tonnage
                "min_device_threshold": 10,
                "formula": "final_decision = (std_multiplier * std_dev_percentage) + moving_average_percentage",
                "primary_rule": "sql_compliant_datewise_logic"
            }
        else:
            return {
                "mode": "simplified",
                "formula": "simple_comparison",
                "only_rule": "go if compare_percentage < base_percentage else no_go",
                "r_freq_diff_usage": "reporting_only"
            }

    def explain_decision(self, marker: str, decision: str, metrics: Dict) -> str:
        """
        Provide human-readable explanation of decision based on active mode

        Args:
            marker: Error code
            decision: Decision result
            metrics: Metrics dictionary with decision context

        Returns:
            Formatted explanation string
        """

        if self.decision_mode == "3sigma":
            return self._explain_3sigma_decision(marker, decision, metrics)
        else:
            return self._explain_simplified_decision(marker, decision, metrics)

    def _explain_simplified_decision(self, marker: str, decision: str, metrics: Dict) -> str:
        """Explain simplified decision logic"""
        base_current = metrics.get('base_metrics', 0)
        compare_metrics = metrics.get('compare_metrics', 0)

        # Calculate R.Freq.Diff using current base performance
        if base_current > 0:
            r_freq_diff = ((compare_metrics - base_current) / base_current) * 100
        else:
            r_freq_diff = 0.0

        explanation = f"XfinityWifi_Tonnage Simplified Decision for {marker}: {decision.upper()}\n"
        explanation += f"  Base Current Performance: {base_current:.4f}%\n"
        explanation += f"  Compare Version Performance: {compare_metrics:.4f}%\n"
        explanation += f"  R.Freq.Diff: {r_freq_diff:.4f}%\n"

        # Check if >100% rule was applied
        if abs(r_freq_diff) > 100.0:
            explanation += f"  Decisive Rule: percentage_diff_exceeds_100\n"
            explanation += f"  Reasoning: Percentage difference ({r_freq_diff:.4f}%) exceeds 100% threshold - AUTOMATIC NO GO"
        else:
            # Apply simple comparison rule
            explanation += f"  Decisive Rule: simple_comparison\n"
            if decision.lower() == "go":
                explanation += f"  Reasoning: Compare performance ({compare_metrics:.4f}%) < Base performance ({base_current:.4f}%)"
            else:
                explanation += f"  Reasoning: Compare performance ({compare_metrics:.4f}%) >= Base performance ({base_current:.4f}%)"

        explanation += f"\n  Note: R.Freq.Diff ({r_freq_diff:.4f}%) calculated for reporting only"

        return explanation

    def _explain_3sigma_decision(self, marker: str, decision: str, metrics: Dict) -> str:
        """Explain 3-sigma decision logic"""
        base_current = metrics.get('base_metrics', 0)
        compare_metrics = metrics.get('compare_metrics', 0)
        rolling_data = metrics.get('rolling_metrics', {}).get(marker, {})
        base_avg = rolling_data.get('base_moving_average', 0)
        base_std = rolling_data.get('base_standard_deviation', 0)

        # Calculate threshold
        threshold = (3.0 * base_std) + base_avg
        # Calculate R.Freq.Diff
        if base_current > 0:
            r_freq_diff = ((compare_metrics - base_current) / base_current) * 100
        else:
            r_freq_diff = 0.0

        explanation = f"XfinityWifi_Tonnage 3-Sigma Decision for {marker}: {decision.upper()}\n"
        explanation += f"  3-Sigma Threshold: {threshold:.4f}%\n"
        explanation += f"  Base Current Performance: {base_current:.4f}%\n"
        explanation += f"  Compare Version Performance: {compare_metrics:.4f}%\n"
        explanation += f"  R.Freq.Diff: {r_freq_diff:.4f}%\n"

        # SQL-compliant decision explanation (using 50% threshold for XfinityWifi_Tonnage)
        sql_conditions_met = (
            threshold < compare_metrics and
            r_freq_diff > 50.0 and  # Changed to 50% for XfinityWifi_Tonnage
            compare_metrics > 0.05
        )

        if sql_conditions_met:
            explanation += f"  Decisive Rule: sql_datewise_all_conditions_met\n"
            explanation += f"  Reasoning: ALL SQL Date Wise conditions met - 3-sigma breached ({threshold:.4f}% < {compare_metrics:.4f}%), R.Freq.Diff > 50% ({r_freq_diff:.4f}%), compare > 0.05% ({compare_metrics:.4f}%)"
        else:
            explanation += f"  Decisive Rule: sql_datewise_conditions_not_met\n"
            missing_conditions = []
            if not (threshold < compare_metrics):
                missing_conditions.append(f"3-sigma not breached ({threshold:.4f}% >= {compare_metrics:.4f}%)")
            if not (r_freq_diff > 50.0):  # Changed to 50% for XfinityWifi_Tonnage
                missing_conditions.append(f"R.Freq.Diff <= 50% ({r_freq_diff:.4f}%)")
            if not (compare_metrics > 0.05):
                missing_conditions.append(f"compare <= 0.05% ({compare_metrics:.4f}%)")
            explanation += f"  Reasoning: Missing SQL conditions: {', '.join(missing_conditions)}"

        return explanation
