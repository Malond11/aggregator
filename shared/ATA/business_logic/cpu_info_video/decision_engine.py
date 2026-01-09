"""
CPU Info Video Decision Engine

This module implements the decision logic for CPU and video performance analysis,
supporting both simplified and 3-sigma statistical approaches based on release type.
"""

from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime
from src.utils.logger import logger as powertools_logger


class CpuInfoVideoDecisionEngine:
    """
    Handles decision-making for CPU and video performance analysis with dynamic mode selection.
    
    Supports two decision modes:
    1. Simplified: Direct comparison (compare% <= base% → Go)
    2. 3-sigma: Statistical analysis with post-processing rules
    """
    
    def __init__(self, logger: Optional[Any] = None):
        """
        Initialize CpuInfoVideoDecisionEngine.
        
        Args:
            logger: Logger instance for decision engine logging
        """
        self.logger = logger or powertools_logger
        self.decision_mode = None  # Will be set dynamically based on VTC data
    
    def calculate_decision_for_all_markers(self, 
                                         metrics_result: Dict[str, Any], 
                                         pipeline_parameters: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Calculate decisions for all markers in the metrics result.
        
        This is the main entry point that processes all error markers and determines
        Go/No-Go decisions based on the configured mode (simplified or 3-sigma).
        
        Args:
            metrics_result: Output from CpuInfoVideoMetricsCalculator
            pipeline_parameters: Configuration parameters including decision modes
            
        Returns:
            Dict with overall decision, list of parameter decisions, and metadata
        """
        if pipeline_parameters is None:
            pipeline_parameters = {}
        
        # Extract parameters from pipeline configuration
        # Pipeline parameters contains the full config including decision_modes
        parameters = pipeline_parameters.get("parameters", {})
        
        # Handle metrics result - support both direct and nested formats
        if isinstance(metrics_result, dict):
            if "metrics_result" in metrics_result:
                # Nested format from pipeline
                actual_metrics = metrics_result["metrics_result"]
            else:
                # Direct format
                actual_metrics = metrics_result
        else:
            self.logger.error(f"CPU Info Video: Invalid metrics_result type: {type(metrics_result)}")
            return self._create_error_response("Invalid metrics result format")
        
        # Process VTC entry for decision mode selection
        vtc_entry = pipeline_parameters.get("vtc_entry") or actual_metrics.get("vtc_entry", {})
        # Decision modes are at the top level of pipeline_parameters, not in parameters
        decision_modes = pipeline_parameters.get("decision_modes", {})
        decision_mode_field = pipeline_parameters.get("decision_mode_field", "release_type")
        
        self.logger.debug(f"Parameters keys: {list(parameters.keys())}")
        self.logger.debug(f"Decision modes from parameters: {decision_modes}", extra={})
        
        # Determine decision mode from VTC data
        release_type = vtc_entry.get(decision_mode_field, "default")
        
        # Debug logging
        self.logger.debug(f"Decision mode selection - field: {decision_mode_field}, release_type: {release_type}")
        self.logger.debug(f"Available decision modes: {list(decision_modes.keys())}")
        
        mode_config = decision_modes.get(release_type, decision_modes.get("default", {"algorithm": "simplified", "time_window": 15}))
        
        self.logger.debug(f"Mode config for {release_type}: {mode_config}", extra={})
        
        # Handle enhanced configuration format
        if isinstance(mode_config, dict):
            self.decision_mode = mode_config.get("algorithm", "simplified")
            time_window = mode_config.get("time_window", 15)
        else:
            self.decision_mode = mode_config
            time_window = 15
        
        self.logger.info(f"CPU Info Video: Using decision mode '{self.decision_mode}' for release_type '{release_type}'", extra={})

        # Extract raw details from metrics
        raw_details = actual_metrics.get("raw_details", [])
        if not raw_details:
            self.logger.warning("CPU Info Video: No raw details found in metrics result", extra={})
            return self._create_no_data_response()
        
        # Process each marker
        parameter_decisions = []
        percentile_keys = [
            "base_25_percentile",
            "base_50_percentile",
            "base_75_percentile",
            "base_90_percentile",
            "base_95_percentile",
            "base_99_percentile",
            "compare_25_percentile",
            "compare_50_percentile",
            "compare_75_percentile",
            "compare_90_percentile",
            "compare_95_percentile",
            "compare_99_percentile",
        ]
        for entry in raw_details:
            marker = entry.get("marker", "unknown")
            
            # Calculate decision based on mode
            if self.decision_mode == "3sigma":
                decision, reasoning, decision_metrics = self._calculate_3sigma_decision(entry, parameters)
            else:
                decision, reasoning, decision_metrics = self._calculate_simplified_decision(entry)
            
            # Build parameter decision entry
            param_decision = {
                "marker": marker,
                "decision": self._format_decision(decision),
                "reasoning": reasoning,
                "decision_metrics": decision_metrics,
                "base_version": entry.get("base_version", ""),
                "compare_version": entry.get("compare_version", ""),
                "base_affected_count": entry.get("base_affected_count", 0),
                "compare_affected_count": entry.get("compare_affected_count", 0),
                "base_total_device_count": entry.get("base_total_device_count", 0),
                "compare_total_devices": entry.get("compare_total_devices", 0),
                "base_metrics": entry.get("base_metrics", 0.0),
                "compare_metrics": entry.get("compare_metrics", 0.0),
                "difference": entry.get("difference", 0.0)
            }

            # Always propagate statistical fields so schema can keep
            # moving_average/base_moving_average and std_dev/base_standard_deviation in sync
            base_moving_average = entry.get(
                "base_moving_average", entry.get("moving_average", 0.0)
            )
            base_standard_deviation = entry.get(
                "base_standard_deviation", entry.get("std_dev", 0.0)
            )

            param_decision["base_moving_average"] = base_moving_average
            param_decision["base_standard_deviation"] = base_standard_deviation
            param_decision["moving_average"] = entry.get(
                "moving_average", base_moving_average
            )
            param_decision["std_dev"] = entry.get("std_dev", base_standard_deviation)
            for key in percentile_keys:
                if key in entry:
                    param_decision[key] = entry[key]
            
            parameter_decisions.append(param_decision)
        
        # Determine overall decision
        overall_decision = self.evaluate_overall_decision(parameter_decisions)
        
        # Count decisions
        no_go_count = sum(1 for p in parameter_decisions if p["decision"] == "No Go")
        
        # Structured decision summary logging
        no_go_markers = [p["marker"] for p in parameter_decisions if p.get("decision") == "No Go"]
        self.logger.info(
            f"Decision Summary: {len(no_go_markers)} No Go markers out of {len(parameter_decisions)} total",
            extra={
                "total_markers": len(parameter_decisions),
                "no_go_count": len(no_go_markers),
                "no_go_markers": no_go_markers[:5],
                "final_decision": overall_decision,
                "decision_mode": self.decision_mode,
                "feature": "cpu_info_video"
            }
        )
        
        # Build response
        return {
            "decision": overall_decision,
            "parameters": parameter_decisions,
            "metadata": {
                "decision_mode": self.decision_mode,
                "algorithm": self.decision_mode,  # Added for test compatibility
                "decision_mode_field": decision_mode_field,
                "release_type": release_type,
                "analysis_type": "simple_comparison" if self.decision_mode == "simplified" else "3sigma_statistical",
                "decision_logic": "compare_less_than_base" if self.decision_mode == "simplified" else "3sigma_with_rules",
                "total_markers": len(parameter_decisions),
                "no_go_markers": no_go_count,
                "time_window": time_window if isinstance(mode_config, dict) else None
            }
        }
    
    def _calculate_simplified_decision(self, entry: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """
        Calculate decision using simplified comparison logic.
        
        Core rule: compare% <= base% → Go, else → No Go
        
        Args:
            entry: Marker data with base and compare metrics
            
        Returns:
            Tuple of (decision, reasoning, decision_metrics)
        """
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)
        
        # Special case: base_affected_count is 0
        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "base_zero_automatic_no_go"
            }
        
        # Core simplified decision
        if compare_percentage <= base_current:
            decision = "Go"
            reasoning = "compare_less_than_or_equal_base"
        else:
            decision = "No Go"
            reasoning = "compare_greater_than_base"
        
        decision_metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "decision_logic": "compare_less_than_base"
        }
        
        # Log decision
        marker = entry.get("marker", "unknown")
        self.logger.debug(
            f"CPU Info Video Simplified Decision - {marker}: "
            f"base={base_current:.4f}%, compare={compare_percentage:.4f}%, "
            f"r_freq_diff={r_freq_diff:.2f}% → {decision}"
        )
        
        return decision, reasoning, decision_metrics
    
    def _calculate_3sigma_decision(self, entry: Dict[str, Any], parameters: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """
        Calculate decision using 3-sigma statistical analysis matching SQL logic.

        SQL-Matched Logic (Date Wise Comparison):
        - Go if compare_metrics < 0.05% (negligible rate - HIGHEST PRIORITY)
        - No Go if base_affected_count = 0 and compare > 0
        - No Go if ALL three conditions are met:
          1. (3σ + μ) < compare_metrics (threshold exceeded)
          2. ((compare - base) / base * 100) > 100% (more than 100% increase)
          3. compare_metrics > 0.05% (significant absolute value)
        - Go if compare_metrics < 0.00021% (ultra-low threshold override)
        - Otherwise Go

        Args:
            entry: Marker data with statistical metrics
            parameters: Configuration parameters with thresholds

        Returns:
            Tuple of (decision, reasoning, decision_metrics)
        """
        # Extract metrics
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)
        base_moving_average = entry.get("base_moving_average", 0.0)
        base_standard_deviation = entry.get("base_standard_deviation", 0.0)

        # Extract thresholds
        std_multiplier = parameters.get("CONFIG_ATA_STD_MULTIPLIER", 3.0)
        ultra_low_threshold = parameters.get("ultra_low_threshold", 0.00021)
        negligible_threshold = parameters.get("negligible_threshold", 0.05)

        # HIGHEST PRIORITY: Negligible threshold check (matches unscheduled_reboots behavior)
        if compare_percentage < negligible_threshold:
            return "Go", "negligible_rate", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "negligible_rate_override",
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation,
                "negligible_threshold": negligible_threshold
            }

        # Special case: base_affected_count is 0
        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "base_zero_automatic_no_go",
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation
            }

        # Calculate 3-sigma threshold
        threshold = (std_multiplier * base_standard_deviation) + base_moving_average

        # SQL-matched primary decision: ALL three conditions required for No Go
        threshold_exceeded = threshold < compare_percentage
        large_increase = r_freq_diff > 100.0
        significant_value = compare_percentage > 0.05

        if threshold_exceeded and large_increase and significant_value:
            primary_decision = "No Go"
            primary_reasoning = "sql_all_conditions_met"
        else:
            primary_decision = "Go"
            primary_reasoning = "sql_conditions_not_met"

        # Apply post-processing rules to match SQL
        final_decision = primary_decision
        final_reasoning = primary_reasoning

        # Only override: Ultra-low threshold (SQL line 8)
        if compare_percentage <= ultra_low_threshold:
            final_decision = "Go"
            final_reasoning = "ultra_low_threshold"

        decision_metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "base_moving_average": base_moving_average,
            "base_standard_deviation": base_standard_deviation,
            "threshold": threshold,
            "decision_logic": "sql_date_wise_match",
            "threshold_exceeded": threshold_exceeded,
            "large_increase": large_increase,
            "significant_value": significant_value,
            "all_conditions_met": threshold_exceeded and large_increase and significant_value,
            "primary_decision": primary_decision,
            "post_processing_applied": final_reasoning != primary_reasoning
        }

        # Log decision
        marker = entry.get("marker", "unknown")
        self.logger.debug(
            f"CPU Info Video 3-Sigma Decision (SQL-matched) - {marker}: "
            f"threshold={threshold:.4f}%, compare={compare_percentage:.4f}%, "
            f"conditions: thresh_exceeded={threshold_exceeded}, large_inc={large_increase}, sig_val={significant_value}, "
            f"final={final_decision} ({final_reasoning})"
        )

        return final_decision, final_reasoning, decision_metrics
    
    def evaluate_overall_decision(self, parameter_decisions: List[Dict[str, Any]]) -> str:
        """
        Determine overall decision based on all parameter decisions.
        
        Conservative approach: Any "No Go" → Overall "No Go"
        
        Args:
            parameter_decisions: List of individual parameter decisions
            
        Returns:
            "Go" or "No Go"
        """
        if not parameter_decisions:
            return "Go"
        
        # Conservative: any No Go means overall No Go
        for param in parameter_decisions:
            if param.get("decision") == "No Go":
                return "No Go"
        
        return "Go"
    
    def _format_decision(self, decision: str) -> str:
        """
        Standardize decision format to "Go" or "No Go".
        
        Args:
            decision: Raw decision string
            
        Returns:
            Standardized "Go" or "No Go"
        """
        if not decision:
            return "No Go"
        
        decision_lower = str(decision).lower().strip()
        
        if decision_lower in ["go", "pass", "success", "yes", "true", "1"]:
            return "Go"
        elif decision_lower in ["no go", "no-go", "nogo", "fail", "failure", "no", "false", "0"]:
            return "No Go"
        else:
            self.logger.warning(f"CPU Info Video: Unknown decision format: {decision}", extra={})
            return "No Go"
    
    def _create_error_response(self, error_message: str) -> Dict[str, Any]:
        """Create standardized error response."""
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
        """Create standardized no-data response."""
        return {
            "decision": "Go",
            "parameters": [{
                "marker": "NO_DATA",
                "decision": "Go",
                "reasoning": "no_data_available",
                "decision_metrics": {}
            }],
            "metadata": {
                "decision_mode": self.decision_mode or "simplified",
                "analysis_type": "no_data",
                "total_markers": 0,
                "no_go_markers": 0
            }
        }
    
    def get_decision_thresholds(self) -> Dict[str, Any]:
        """
        Get configuration thresholds for current decision mode.

        Returns:
            Dict with threshold values
        """
        if self.decision_mode == "3sigma":
            return {
                "CONFIG_ATA_STD_MULTIPLIER": 3.0,
                "ultra_low_threshold": 0.00021,
                "negligible_threshold": 0.05,
                "significant_value_threshold": 0.05,
                "large_increase_threshold": 100.0
            }
        else:
            return {
                "decision_rule": "compare <= base"
            }
    
    def explain_decision(self, marker: str, decision: str, reasoning: str) -> str:
        """
        Provide human-readable explanation for a decision.

        Args:
            marker: Error marker code
            decision: Go/No Go decision
            reasoning: Internal reasoning code

        Returns:
            Human-readable explanation
        """
        explanations = {
            "compare_less_than_or_equal_base": f"{marker} shows improvement or no change in CPU/video metrics",
            "compare_greater_than_base": f"{marker} shows degradation in CPU/video metrics",
            "base_zero_no_go_rule": f"{marker} has no baseline data for comparison",
            "sql_all_conditions_met": f"{marker} meets all SQL criteria for No Go (threshold exceeded + >100% increase + >0.05% value)",
            "sql_conditions_not_met": f"{marker} does not meet all SQL criteria for No Go",
            "ultra_low_threshold": f"{marker} has negligible impact (≤ 0.00021%)",
            "negligible_rate": f"{marker} has negligible rate (< 0.05%)",
            "no_data_available": "No CPU/video performance data available for analysis"
        }

        return explanations.get(reasoning, f"{marker} decision: {decision}")
