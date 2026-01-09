"""
Peering Success Decision Engine

This module implements the decision logic for peering success analysis,
supporting both simplified and 3-sigma statistical approaches based on release type.
"""

from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime
from src.utils.logger import logger as powertools_logger


class PeeringDecisionEngine:
    """
    Handles decision-making for peering success analysis with dynamic mode selection.
    
    Supports two decision modes:
    1. Simplified: Direct comparison (compare% <= base% → Go)
    2. 3-sigma: Statistical analysis with post-processing rules
    """
    
    def __init__(self, logger: Optional[Any] = None):
        """
        Initialize PeeringDecisionEngine.
        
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
            metrics_result: Output from PeeringSuccessCalculator
            pipeline_parameters: Configuration parameters including decision modes
            
        Returns:
            Dict with overall decision, list of parameter decisions, and metadata
        """
        if pipeline_parameters is None:
            pipeline_parameters = {}
        
        metrics_status = metrics_result.get("status") if isinstance(metrics_result, dict) else None
        if metrics_status and metrics_status != "success":
            message = metrics_result.get("message") if isinstance(metrics_result, dict) else "Metrics calculation failed"
            self.logger.warning(
                f"Peering Success metrics status '{metrics_status}' prevents decision making: {message}"
            , extra={})
            return {
                "decision": "No Decision",
                "parameters": {
                    "peering_success_analysis": {
                        "status": metrics_status,
                        "message": message,
                        "results": metrics_result.get("data", []) if isinstance(metrics_result, dict) else []
                    }
                },
                "metadata": {
                    "analysis_type": "peering_success",
                    "implementation_status": metrics_status
                }
            }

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
            self.logger.error(f"Peering Success: Invalid metrics_result type: {type(metrics_result)}")
            return self._create_error_response("Invalid metrics result format")
        
        # Extract raw details from metrics
        raw_details = actual_metrics.get("raw_details", [])
        if not raw_details:
            self.logger.warning("Peering Success: No raw details found in metrics result", extra={})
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
        
        self.logger.info(f"Peering Success: Using decision mode '{self.decision_mode}' for release_type '{release_type}'", extra={})
        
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
        self.logger.info(
            f"Decision Summary: {no_go_count} No Go markers out of {len(parameter_decisions)} total",
            extra={
                "total_markers": len(parameter_decisions),
                "no_go_count": no_go_count,
                "final_decision": overall_decision,
                "feature": "peering_success"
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
        Simple comparison logic for PRE releases:
        1. Base zero → No Go
        2. Compare ≤ Base → Go
        3. Compare > Base → No Go
        
        Note: For Peering Success, we want HIGHER percentages (success rate),
        so the logic is inverted from error features:
        - Compare ≥ Base → Go (maintained or improved success)
        - Compare < Base → No Go (degraded success)
        
        Args:
            entry: Marker data with base and compare metrics
            
        Returns:
            Tuple of (decision, reasoning, decision_metrics)
        """
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)
        
        # Rule 1: Base zero check
        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "base_zero_automatic_no_go"
            }
        
        # Rule 2: Simple comparison (inverted for success metric)
        # For success rates: higher is better
        if compare_percentage >= base_current:
            decision = "Go"
            reasoning = "compare_greater_than_or_equal_base"
        else:
            decision = "No Go"
            reasoning = "compare_less_than_base"
        
        decision_metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "decision_logic": "simple_comparison_success"
        }
        
        # Log decision
        marker = entry.get("marker", "unknown")
        self.logger.debug(
            f"Peering Success Simplified Decision - {marker}: "
            f"base={base_current:.4f}%, compare={compare_percentage:.4f}%, "
            f"r_freq_diff={r_freq_diff:.2f}% → {decision}"
        )
        
        return decision, reasoning, decision_metrics
    
    def _calculate_3sigma_decision(self, entry: Dict[str, Any], parameters: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """
        3-sigma statistical analysis for POST releases.
        
        For Peering Success (a success metric), the logic is inverted:
        - We want to detect significant DECREASES in success rate
        - All THREE conditions must be true for No Go:
           1. Threshold breached: compare% < (avg - 3*std)
           2. 50% decrease: success rate dropped by more than half
           3. Significance: compare% < 95% (below acceptable success threshold)
        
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
        # For success metrics, we have different thresholds
        min_acceptable_success = 95.0  # Minimum acceptable success rate
        
        # Rule 1: Base zero check
        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "base_zero_automatic_no_go",
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation
            }
        
        # Rule 2: Ultra-high success (near 100% is always good)
        if compare_percentage >= 99.9:
            return "Go", "ultra_high_success", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "ultra_high_success",
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation
            }
        
        # Calculate 3-sigma threshold (lower bound for success metric)
        threshold = base_moving_average - (std_multiplier * base_standard_deviation)
        
        # Rule 3: Check all three conditions for No Go
        # For success metric, we check if it dropped below threshold
        threshold_breached = compare_percentage < threshold
        
        # Calculate percentage decrease from base
        if base_current > 0:
            percentage_decrease = ((base_current - compare_percentage) / base_current) * 100
        else:
            percentage_decrease = 0
        
        # Success dropped by more than 50%
        significant_drop = percentage_decrease > 50.0
        
        # Below minimum acceptable success rate
        below_minimum = compare_percentage < min_acceptable_success
        
        # All three conditions must be true for No Go
        if threshold_breached and significant_drop and below_minimum:
            final_decision = "No Go"
            final_reasoning = "threshold_breached_with_significant_drop"
        else:
            final_decision = "Go"
            final_reasoning = "within_acceptable_limits"
        
        decision_metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "base_moving_average": base_moving_average,
            "base_standard_deviation": base_standard_deviation,
            "threshold": threshold,
            "threshold_breached": threshold_breached,
            "percentage_decrease": percentage_decrease,
            "significant_drop": significant_drop,
            "below_minimum": below_minimum,
            "decision_logic": "3sigma_statistical_success"
        }
        
        # Log decision
        marker = entry.get("marker", "unknown")
        self.logger.debug(
            f"Peering Success 3-Sigma Decision - {marker}: "
            f"threshold={threshold:.4f}%, compare={compare_percentage:.4f}%, "
            f"conditions=[threshold:{threshold_breached}, dropped:{significant_drop}, below_min:{below_minimum}] "
            f"→ {final_decision}"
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
            self.logger.warning(f"Peering Success: Unknown decision format: {decision}", extra={})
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
                "percentage_diff_threshold": 100,
                "date_wise_min_threshold": 0.05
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
            "compare_less_than_or_equal_base": f"{marker} shows improvement or no change in peering success metrics",
            "compare_greater_than_base": f"{marker} shows degradation in peering success metrics",
            "base_zero_no_go_rule": f"{marker} has no baseline data for comparison",
            "threshold_exceeded": f"{marker} exceeds statistical threshold limits",
            "within_threshold": f"{marker} is within acceptable statistical limits",
            "low_population_noise_filter": f"{marker} has low population impact (≤ 0.05% - noise filter)",
            "both_above_threshold": f"{marker} shows both versions performing above threshold",
            "large_increase_significant_percentage": f"{marker} shows significant peering success degradation",
            "ultra_low_threshold": f"{marker} has negligible impact",
            "no_data_available": "No peering success data available for analysis"
        }
        
        return explanations.get(reasoning, f"{marker} decision: {decision}")