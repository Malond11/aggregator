"""
ATA Decision Engine - Unified Implementation with Dynamic Mode Selection
Supports both simplified and 3-sigma statistical approaches based on configuration.

DECISION MODES:
1. SIMPLIFIED MODE (default for pre-releases):
   - ONLY Decision Rule: if compare_version% < base_version% → Go, else → No Go
   - R.Freq.Diff is calculated for reporting purposes only (not used in decision)

2. 3-SIGMA MODE (for production releases):
   - Complex statistical approach with 15-day rolling window
   - Formula: final_decision = 3 * std_dev + moving_average
   - Multiple post-processing rules for edge cases

Mode selection is based on VTC release_type field and configuration.
"""

from ...observability.performance_profiler import profile_operation
import logging
import os
from typing import Dict, Tuple, Any, Optional

from src.utils.logger import logger as powertools_logger, log_operation

class DecisionEngine:
    """
    Unified ATA Decision Engine with dynamic mode selection.
    
    Supports two decision modes:
    1. simplified: Pure comparison logic (compare% < base% → Go)
    2. 3sigma: Complex statistical analysis with 15-day rolling window
    
    Mode is selected based on VTC release_type and configuration.
    """
    
    def __init__(self, logger: Optional[logging.Logger] = None) -> None:
        """
        Initialize DecisionEngine with injected dependencies.
        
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
        min_compare_percentage_threshold = pipeline_parameters.get("CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD", 10.0)  # For reporting only
        min_device_threshold = pipeline_parameters.get("CONFIG_ATA_MIN_DEVICE_THRESHOLD", 10)
        
        self.logger.debug(
            f"Processing decision for all markers with parameters: "
            f"std_multiplier={std_multiplier}, "
            f"min_compare_percentage_threshold={min_compare_percentage_threshold}, "
            f"min_device_threshold={min_device_threshold}"
        )
        
        # Process each marker in raw_details
        raw_details = metrics_result.get("raw_details", [])
        final_decision = "Go"
        decisions = {}
        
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
                    freq_diff_threshold=5.0,
                    min_compare_percentage_threshold=min_compare_percentage_threshold,
                    min_device_threshold=min_device_threshold
                )
                
                decisions[marker_name] = decision
                if decision["decision"] == "No Go":
                    final_decision = "No Go"
                
                # Update the marker_data with decision information
                updated_marker_data = marker_data.copy()
                updated_marker_data.update({
                    'decision': decision["decision"],
                    'reasoning': decision["reasoning"],
                    'decision_metrics': decision["metrics"]
                })
                
                # Debug logging for marker update
                if marker_name == "SYS_ERROR_LAN_WCNACK":
                    self.logger.info(
                        f"🔄 MARKER_UPDATE: {marker_name} | "
                        f"decision_calculated={decision['decision']} | "
                        f"updated_marker_decision={updated_marker_data['decision']}"
                    , extra={})
                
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
                    freq_diff_threshold=5.0,
                    min_compare_percentage_threshold=min_compare_percentage_threshold,
                    min_device_threshold=min_device_threshold
                )
                
                decisions[marker_name] = decision
                if decision["decision"] == "No Go":
                    final_decision = "No Go"
                
                # Update the marker_data with decision information
                raw_details[marker_name].update({
                    'decision': decision["decision"],
                    'reasoning': decision["reasoning"],
                    'decision_metrics': decision["metrics"]
                })
        
        # Debug: log the final structure being returned
        self.logger.debug(
            f"🎭 DECISION_ENGINE_RETURN: returning {len(raw_details)} parameters | "
            f"final_decision={final_decision} | "
            f"sample_parameter={raw_details[0]['marker'] if raw_details else 'none'}"
        )
        
        # Format result according to ATAResultSchema
        metadata = {
            "decision_mode": self.decision_mode,
            "decision_mode_field": decision_mode_field,
            "freq_diff_threshold": 5.0,
            "analysis_type": "3sigma_statistical" if self.decision_mode == "3sigma" else "simple_comparison",
            "decision_logic": "3sigma_with_rules" if self.decision_mode == "3sigma" else "compare_less_than_base",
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
            
        return {
            "decision": final_decision,
            "parameters": raw_details,  # Already contains per-marker metrics
            "metadata": metadata
        }
        
    @profile_operation("decision_calculation", metadata={"component": "decision_engine"})
    def calculate_decision(self, 
                          marker: str,
                          marker_data: Dict = None,
                          std_multiplier: float = 3.0,
                          freq_diff_threshold: float = 5.0,
                          min_compare_percentage_threshold: float = 10.0,
                          min_device_threshold: int = 10,
                          compare_metrics: float = None,
                          base_metrics: float = None,
                          rolling_metrics: Dict = None,
                          compare_total_device_count: int = None,
                          difference: float = None,
                          **kwargs) -> Dict[str, Any]:
        """
        Calculate ATA decision using the appropriate mode (simplified or 3-sigma)
        
        Args:
            marker: Error code being analyzed
            marker_data: Dictionary containing marker-specific metrics and stats
            std_multiplier: Standard deviation multiplier for 3-sigma mode
            freq_diff_threshold: R.Freq.Diff threshold (for reporting only - not used in decisions)
            min_compare_percentage_threshold: Min percentage threshold (for reporting only - not used in decisions)
            min_device_threshold: Minimum device count threshold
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
                freq_diff_threshold=freq_diff_threshold,
                min_compare_percentage_threshold=min_compare_percentage_threshold,
                min_device_threshold=min_device_threshold,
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
        Calculate decision using simplified comparison logic.
        ONLY Decision Rule: if compare% <= base% → Go, else → No Go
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
        
        # Extract required values for simplified calculation
        base_current = base_metrics or data.get('base_metrics', 0.0) or data.get('base_current_percentage', 0.0)  # current base version percentage
        compare_percentage = compare_metrics or data.get('compare_metrics', 0.0) or data.get('compare_current_percentage', 0.0)  # compare version percentage
        
        # Debug logging to see what values we're getting
        if marker == "SYS_ERROR_LAN_WCNACK":  # Only log for our test case
            self.logger.info(
                f"🔍 DECISION_DEBUG: {marker} | "
                f"base_metrics_param={base_metrics}, compare_metrics_param={compare_metrics} | "
                f"data_base_metrics={data.get('base_metrics')}, data_compare_metrics={data.get('compare_metrics')} | "
                f"final_base_current={base_current}, final_compare_percentage={compare_percentage}"
            )
        
        
        # SIMPLIFIED DECISION LOGIC: Compare version vs Base version
        # ONLY Decision Rule: if compare% <= base% → Go, else → No Go
        # Special case: if both are 0, consider it Go (no change)
        if base_current == 0.0 and compare_percentage == 0.0:
            concluded_decision = 'go'
            rule_applied = "both_zero_no_change"
        else:
            concluded_decision = 'go' if compare_percentage <= base_current else 'no_go'
            rule_applied = "simple_comparison"
        
        # Debug logging to show decision calculation
        if marker == "SYS_ERROR_LAN_WCNACK":  # Only log for our test case
            self.logger.info(
                f"🎯 DECISION_CALC: {marker} | "
                f"compare_percentage ({compare_percentage}) <= base_current ({base_current}) = {compare_percentage <= base_current} | "
                f"Decision: {concluded_decision}"
            )
        
        # Calculate R.Freq.Diff for reporting purposes only (not used in decision)
        if base_current > 0:
            r_freq_diff = ((compare_percentage - base_current) / base_current) * 100
        else:
            r_freq_diff = 0.0
        
        
        # Format final decision
        formatted_decision = self._format_decision(concluded_decision)
        
        # Debug logging for final result
        if marker == "SYS_ERROR_LAN_WCNACK":
            self.logger.info(
                f"📋 DECISION_RESULT: {marker} | "
                f"raw_decision={concluded_decision} → formatted_decision={formatted_decision}"
            , extra={})
        
        # Return structured decision result
        return {
            "decision": formatted_decision,
            "reasoning": rule_applied,
            "metrics": {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "compare_less_than_base"
            }
        }
    
    def _calculate_3sigma_decision(self,
                                  marker: str,
                                  marker_data: Dict = None,
                                  std_multiplier: float = 3.0,
                                  freq_diff_threshold: float = 5.0,  # For reporting only
                                  min_compare_percentage_threshold: float = 10.0,  # For reporting only
                                  min_device_threshold: int = 10,
                                  compare_metrics: float = None,
                                  base_metrics: float = None,
                                  rolling_metrics: Dict = None,
                                  compare_total_device_count: int = None,
                                  **kwargs) -> Dict[str, Any]:
        """
        Calculate decision using 3-sigma statistical logic.
        Implements the exact decision logic from the original ata_logic.py
        
        Core Formula: final_decision = 3 * std_dev + moving_average
        Decision Logic: go if final_decision > current_base else no_go
        
        SQL-Compliant Decision Logic:
        Implements ONLY the decision paths from SQL specification.
        NO artificial post-processing rules for 100% SQL parity.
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
        
        # Extract required values for 3-sigma calculation
        base_moving_average = data.get('base_moving_average', 0.0)  # percentage
        base_std_dev = data.get('base_standard_deviation', 0.0)     # percentage - but need raw for formula
        base_current = base_metrics or data.get('base_metrics', 0.0) or data.get('base_current_percentage', 0.0)
        compare_percentage = compare_metrics or data.get('compare_metrics', 0.0) or data.get('compare_current_percentage', 0.0)
        
        # Get raw standard deviation for the original formula
        # The original formula uses raw std dev directly (mixed-unit calculation)
        raw_std_dev = data.get('std_dev', 0.0)  # raw standard deviation count
        
        # Apply 3-sigma formula (exact from backup/ata_logic.py line 92)
        # final_decision = 3 * b_sd[code] + b_count_perc
        # This intentionally mixes raw standard deviation counts with percentage
        final_decision_threshold = (std_multiplier * raw_std_dev) + base_moving_average
        
        # Primary decision logic (exact from backup/ata_logic.py line 93)
        # Compare current BASE performance against its historical threshold
        primary_decision = 'go' if final_decision_threshold > base_current else 'no_go'
        
        # Calculate R.Freq.Diff using relative percentage change
        if base_current > 0:
            r_freq_diff = ((compare_percentage - base_current) / base_current) * 100
        else:
            r_freq_diff = 0.0
        
        # SQL-COMPLIANT DECISION LOGIC - NO ARTIFICIAL POST-PROCESSING RULES
        # Follow ONLY the primary 3-sigma decision for 100% SQL parity
        concluded_decision = primary_decision
        rule_applied = "sql_compliant_3sigma"
            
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
                "base_std_dev": base_std_dev,
                "decision_logic": "3sigma_statistical"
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
        """Evaluate overall Go/No-Go based on all parameters (unchanged from previous)"""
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
                "freq_diff_threshold": 5.0,  # For reporting only
                "min_compare_percentage_threshold": 10.0,  # For reporting only  
                "min_device_threshold": 10,
                "formula": "final_decision = (std_multiplier * std_percentage) + moving_average_percentage",
                "primary_rule": "go if final_decision > current_base_percentage else no_go",
                "sql_compliant": "true - no artificial post-processing rules"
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
        
        explanation = f"Simplified ATA Decision for {marker}: {decision.upper()}\n"
        explanation += f"  Base Current Performance: {base_current:.4f}%\n"
        explanation += f"  Compare Version Performance: {compare_metrics:.4f}%\n"
        explanation += f"  R.Freq.Diff: {r_freq_diff:.4f}%\n"
        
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
        
        explanation = f"3-Sigma ATA Decision for {marker}: {decision.upper()}\n"
        explanation += f"  3-Sigma Threshold: {threshold:.4f}%\n"
        explanation += f"  Base Current Performance: {base_current:.4f}%\n"
        explanation += f"  Compare Version Performance: {compare_metrics:.4f}%\n"
        explanation += f"  R.Freq.Diff: {r_freq_diff:.4f}%\n"
        
        # SQL-COMPLIANT EXPLANATION - NO ARTIFICIAL RULES
        explanation += f"  Decisive Rule: sql_compliant_3sigma\n"
        if decision.lower() == "go":
            explanation += f"  Reasoning: Base performance ({base_current:.4f}%) is within 3-sigma threshold ({threshold:.4f}%)"
        else:
            explanation += f"  Reasoning: Base performance ({base_current:.4f}%) exceeds 3-sigma threshold ({threshold:.4f}%)"
        explanation += f"\n  R.Freq.Diff: {r_freq_diff:.4f}% (for reporting only, not used in decision)"
        
        return explanation