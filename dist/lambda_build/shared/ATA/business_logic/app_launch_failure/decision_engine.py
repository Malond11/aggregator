"""
App Launch Failure Decision Engine

This module implements the decision logic for app launch failure analysis,
supporting both simplified and 3-sigma statistical approaches based on release type.
"""

from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime
from src.utils.logger import logger as powertools_logger


class AppLaunchFailureDecisionEngine:
    """
    Handles decision-making for app launch failure analysis with dynamic mode selection.
    
    Supports two decision modes:
    1. Simplified: Direct comparison (compare% <= base% → Go)
    2. 3-sigma: Statistical analysis with post-processing rules
    """
    
    def __init__(self, logger: Optional[Any] = None):
        """
        Initialize AppLaunchFailureDecisionEngine.
        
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
            metrics_result: Output from AppLaunchFailureCalculator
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
            self.logger.error(f"App Launch Failure: Invalid metrics_result type: {type(metrics_result)}")
            return self._create_error_response("Invalid metrics result format")
        
        # Extract raw details from metrics
        raw_details = actual_metrics.get("raw_details", [])
        if not raw_details:
            self.logger.warning("App Launch Failure: No raw details found in metrics result", extra={})
            return self._create_no_data_response()
        
        # Process VTC entry for decision mode selection
        vtc_entry = actual_metrics.get("vtc_entry", {})
        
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
        
        self.logger.info(f"App Launch Failure: Using decision mode '{self.decision_mode}' for release_type '{release_type}'", extra={})
        
        # Process each marker
        parameter_decisions = []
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
            
            # Always include statistical fields (they're calculated regardless of mode)
            param_decision["base_moving_average"] = entry.get("base_moving_average", 0.0)
            param_decision["base_standard_deviation"] = entry.get("base_standard_deviation", 0.0)
            param_decision["moving_average"] = entry.get("moving_average", 0.0)
            param_decision["std_dev"] = entry.get("std_dev", 0.0)
            
            parameter_decisions.append(param_decision)
        
        # Determine overall decision
        overall_decision = self.evaluate_overall_decision(parameter_decisions)
        
        # Count decisions
        no_go_count = sum(1 for p in parameter_decisions if p["decision"] == "No Go")
        
        # Structured decision summary logging for OTEL
        if no_go_count > 0:
            no_go_markers = [p["marker"] for p in parameter_decisions if p["decision"] == "No Go"][:5]
            self.logger.info(
                f"App Launch Failure Decision Summary: {no_go_count} No Go markers out of {len(parameter_decisions)} total",
                extra={
                    "total_markers": len(parameter_decisions),
                    "no_go_count": no_go_count,
                    "no_go_markers": no_go_markers,
                    "final_decision": overall_decision,
                    "decision_mode": self.decision_mode,
                    "feature": "app_launch_failure"
                }
            )
        else:
            self.logger.info(
                f"App Launch Failure Decision Summary: All {len(parameter_decisions)} markers passed (Go)",
                extra={
                    "total_markers": len(parameter_decisions),
                    "no_go_count": 0,
                    "final_decision": overall_decision,
                    "decision_mode": self.decision_mode,
                    "feature": "app_launch_failure"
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
            f"App Launch Failure Simplified Decision - {marker}: "
            f"base={base_current:.4f}%, compare={compare_percentage:.4f}%, "
            f"r_freq_diff={r_freq_diff:.2f}% → {decision}"
        )
        
        return decision, reasoning, decision_metrics
    
    def _calculate_3sigma_decision(self, entry: Dict[str, Any], parameters: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """
        Calculate decision using 3-sigma statistical analysis with post-processing rules.
        
        Core formula: threshold = (3 * std_dev) + moving_average
        Primary rule: threshold < compare% → No Go, else → Go
        
        Post-processing rules:
        1. R.Freq.Diff < 5% → Go
        2. Compare% ≤ 0.05% → Go (noise filter)
        3. Both versions > threshold → Go
        4. R.Freq.Diff > 100% AND compare% > 0.05 → No Go
        5. Ultra-low threshold: compare% ≤ 0.00021 → Go
        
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
        r_freq_diff = entry.get("difference", 0.0)  # Default to 0.0 if not present
        base_moving_average = entry.get("base_moving_average", 0.0)
        base_standard_deviation = entry.get("base_standard_deviation", 0.0)
        
        # Extract thresholds
        std_multiplier = parameters.get("STD_MULTIPLIER", 3)
        ultra_low_threshold = parameters.get("THRESHOLD_PRIMARY_AFF_COUNT_VALUE", 0.00021)
        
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
        
        # Get comparison type from VTC entry (Date Wise Comparison for POST releases)
        vtc_entry = entry.get("vtc_entry", {})
        comparison_type = vtc_entry.get("comparison_type", "Date Wise Comparison")
        
        # Primary 3-sigma decision - matching SQL logic exactly
        if comparison_type == "Date Wise Comparison":
            # For Date Wise (POST): ALL three conditions must be true for No Go
            # This matches SQL lines 122-126
            # When base=0, r_freq_diff is 0.0, so condition fails and we get Go
            if (threshold < compare_percentage and 
                r_freq_diff > 100.0 and 
                compare_percentage > 0.05):
                primary_decision = "No Go"
                primary_reasoning = "date_wise_compound_threshold_exceeded"
            else:
                primary_decision = "Go"
                primary_reasoning = "within_acceptable_limits"
        else:
            # Non-Date Wise Comparison - simple threshold check
            if threshold < compare_percentage:
                primary_decision = "No Go"
                primary_reasoning = "threshold_exceeded"
            else:
                primary_decision = "Go"
                primary_reasoning = "within_threshold"
        
        # Apply post-processing rules
        final_decision = primary_decision
        final_reasoning = primary_reasoning
        
        # For Date Wise Comparison, only apply SQL-compliant rules
        if comparison_type == "Date Wise Comparison":
            # Ultra-low threshold: SQL uses strict < 0.00021
            if compare_percentage < ultra_low_threshold:
                final_decision = "Go"
                final_reasoning = "ultra_low_threshold"
            # Note: compare <= 0.05 leads to Go in SQL (falls through to ELSE 'Go')
            # This is already handled by the primary decision logic since it requires > 0.05 for No Go
        else:
            # For non-Date Wise comparisons, keep original post-processing rules
            # Rule 1: Low population noise filter (0.05% minimum threshold)
            if compare_percentage <= 0.05:
                final_decision = "Go"
                final_reasoning = "low_population_noise_filter"
            
            # Rule 3: Both versions above threshold
            elif base_current > threshold and compare_percentage > threshold:
                final_decision = "Go"
                final_reasoning = "both_above_threshold"
            
            # Rule 4: Large increase with significant percentage
            elif r_freq_diff > 100 and compare_percentage > 0.05:
                final_decision = "No Go"
                final_reasoning = "large_increase_significant_percentage"
            
            # Rule 5: Ultra-low threshold
            elif compare_percentage < ultra_low_threshold:
                final_decision = "Go"
                final_reasoning = "ultra_low_threshold"
        
        decision_metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "base_moving_average": base_moving_average,
            "base_standard_deviation": base_standard_deviation,
            "threshold": threshold,
            "comparison_type": comparison_type,
            "decision_logic": "date_wise_3sigma" if comparison_type == "Date Wise Comparison" else "3sigma_statistical",
            "primary_decision": primary_decision,
            "post_processing_applied": final_reasoning != primary_reasoning
        }
        
        # Log decision
        marker = entry.get("marker", "unknown")
        self.logger.debug(
            f"App Launch Failure 3-Sigma Decision - {marker}: "
            f"threshold={threshold:.4f}%, compare={compare_percentage:.4f}%, "
            f"primary={primary_decision}, final={final_decision} ({final_reasoning})"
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
            self.logger.warning(f"App Launch Failure: Unknown decision format: {decision}", extra={})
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
                "STD_MULTIPLIER": 3,
                "THRESHOLD_PRIMARY_AFF_COUNT_VALUE": 0.00021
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
            "compare_less_than_or_equal_base": f"{marker} shows improvement or no change in app launch failure metrics",
            "compare_greater_than_base": f"{marker} shows degradation in app launch failure metrics",
            "base_zero_no_go_rule": f"{marker} has no baseline data for comparison",
            "threshold_exceeded": f"{marker} exceeds statistical threshold limits",
            "within_threshold": f"{marker} is within acceptable statistical limits",
            "low_population_noise_filter": f"{marker} has low population impact (≤ 0.05% - noise filter)",
            "both_above_threshold": f"{marker} shows both versions performing above threshold",
            "large_increase_significant_percentage": f"{marker} shows significant app launch failure degradation",
            "ultra_low_threshold": f"{marker} has negligible impact",
            "no_data_available": "No app launch failure data available for analysis"
        }
        
        return explanations.get(reasoning, f"{marker} decision: {decision}")