"""
Tune Latency Time Decision Engine Module

This module implements the decision logic for tune latency time analysis.
It uses a binary decision system (Go/No Go) based on absolute differences
in tune latency times between firmware versions.
"""

from typing import Dict, List, Any, Optional
from src.utils.logger import logger as powertools_logger

from shared.ATA.business_logic.base import BaseDecisionEngine


class TuneLatencyTimeDecisionEngine(BaseDecisionEngine):
    """
    Decision engine for tune latency time analysis.
    
    This engine implements:
    - Binary decision logic (Go/No Go)
    - Absolute difference calculation (compare - base)
    - Dynamic algorithm selection (simplified vs 3-sigma)
    - Configuration-driven thresholds
    """
    
    def __init__(self, logger):
        """Initialize the decision engine with logger."""
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger or powertools_logger
        self.logger.info("TuneLatencyTimeDecisionEngine initialized", extra={})
    
    def make_decision(self, **kwargs) -> Dict[str, Any]:
        """
        Base interface implementation that delegates to feature logic.
        
        Args:
            **kwargs: Contains metrics_result and pipeline_parameters
            
        Returns:
            Decision result dictionary
        """
        metrics_result = kwargs.get('metrics_result', {})
        pipeline_parameters = kwargs.get('pipeline_parameters', {})
        
        return self.calculate_decision_for_all_markers(metrics_result, pipeline_parameters)
    
    def calculate_decision_for_all_markers(self, metrics_result: Dict[str, Any],
                                         pipeline_parameters: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Calculate decisions for all tune latency markers.
        
        Args:
            metrics_result: Result from metrics calculator
            pipeline_parameters: Pipeline configuration parameters
            
        Returns:
            List of dictionaries, each containing decision data for a marker
        """
        # Check metrics status first
        metrics_status = metrics_result.get("status", "")
        if metrics_status != "success":
            self.logger.warning(
                "Tune Latency Time metrics status '%s' prevents decision calculation: %s",
                metrics_status,
                metrics_result.get("message")
            )
            # Return empty list on error to maintain consistent return type
            return []
        
        # Load parameters from configuration
        params = self._load_parameters_from_config(pipeline_parameters)
        
        # Detect dynamic configuration
        decision_modes = pipeline_parameters.get('decision_modes', {})
        vtc_entry = pipeline_parameters.get('vtc_entry', {})
        release_type = vtc_entry.get('release_type', 'post')
        
        # Determine algorithm to use
        algorithm = 'simplified'  # Default
        if decision_modes and release_type in decision_modes:
            algorithm = decision_modes[release_type].get('algorithm', 'simplified')
        elif decision_modes and 'default' in decision_modes:
            algorithm = decision_modes['default'].get('algorithm', 'simplified')
        
        self.logger.debug(f"Selected algorithm '{algorithm}' for release_type '{release_type}'", extra={})
        
        # Get metrics data
        metrics_data = metrics_result.get("data", [])
        
        if not metrics_data:
            # Return empty list when no metrics data
            return []
        
        # Calculate decision for each marker
        marker_decisions = []
        no_go_count = 0
        
        for marker_data in metrics_data:
            if algorithm == 'simplified':
                decision_result = self._apply_simplified_decision_logic(marker_data, params)
            else:
                decision_result = self._apply_3sigma_decision_logic(marker_data, params)
            
            marker_decisions.append(decision_result)
            
            if decision_result['decision'] == 'No Go':
                no_go_count += 1
        
        # Binary overall decision logic
        if no_go_count > 0:
            overall_decision = "No Go"
        else:
            overall_decision = "Go"
        
        # Log structured decision summary with OTEL attributes
        no_go_markers = [m.get('marker', 'unknown') for m in marker_decisions if m.get('decision') == 'No Go']
        if no_go_markers:
            self.logger.info(
                f"Decision Summary: {no_go_count} No Go markers out of {len(marker_decisions)} total",
                extra={
                    "total_markers": len(marker_decisions),
                    "no_go_count": no_go_count,
                    "no_go_markers": no_go_markers[:5],
                    "final_decision": overall_decision,
                    "decision_mode": algorithm,
                    "feature": "tune_latency_time"
                }
            )
        else:
            self.logger.debug(
                f"Decision Summary: All {len(marker_decisions)} markers passed (Go)",
                extra={
                    "total_markers": len(marker_decisions),
                    "final_decision": overall_decision,
                    "decision_mode": algorithm,
                    "feature": "tune_latency_time"
                }
            )
        
        # Add overall metadata to each marker decision for context
        for marker_decision in marker_decisions:
            marker_decision['overall_decision'] = overall_decision
            marker_decision['metadata'] = {
                "analysis_type": "tune_latency_time",
                "decision_mode": algorithm,
                "release_type": release_type,
                "total_markers": len(marker_decisions),
                "no_go_markers": no_go_count
            }
        
        # Return the list of marker decisions directly
        # This matches the expected format for other features
        return marker_decisions
    
    def _apply_simplified_decision_logic(self, marker_data: Dict[str, Any],
                                       params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Apply simplified decision logic for pre-releases.
        
        Uses binary thresholds without statistical analysis.
        
        Args:
            marker_data: Metrics data for a single marker
            params: Configuration parameters
            
        Returns:
            Decision result for the marker
        """
        marker = marker_data.get('marker', '')
        base_metrics = marker_data.get('base_metrics', 0.0)
        compare_metrics = marker_data.get('compare_metrics', 0.0)
        
        # Calculate absolute difference
        difference = compare_metrics - base_metrics
        
        # Use investigation_threshold as the binary decision boundary
        # Note: For tune latency, higher values are worse (more latency)
        threshold = params['investigation_threshold']
        
        # Binary decision: increased latency is unfavorable
        if difference <= threshold:
            decision = "Go"
            decision_reason = f"difference ({difference:.4f}) <= {threshold}"
        else:
            decision = "No Go"
            decision_reason = f"difference ({difference:.4f}) > {threshold}"
        
        # Use simple difference (already calculated above as compare - base)
        # No percentage calculation needed - just use the absolute difference
        percentage_diff = difference
        
        self.logger.info(f"Simplified decision for {marker}: {decision} - {decision_reason}", extra={})
        
        result = marker_data.copy()
        result.update({
            "decision": decision,
            "algorithm": "simplified",
            "difference": round(difference, 4),  # Simple subtraction
            "percentage_diff": round(difference, 4),  # Same simple subtraction
            "decision_reason": decision_reason,
            # ADD device counts to pass through to ATAResultSchema
            "base_affected_count": marker_data.get('base_affected_count', 0),
            "compare_affected_count": marker_data.get('compare_affected_count', 0)
        })
        
        return result
    
    def _apply_3sigma_decision_logic(self, marker_data: Dict[str, Any],
                                   params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Apply hardened decision logic for post-releases.
        
        Uses a single strict threshold: if compare_metrics > 0.2, it's No Go.
        
        Args:
            marker_data: Metrics data for a single marker
            params: Configuration parameters
            
        Returns:
            Decision result for the marker
        """
        marker = marker_data.get('marker', '')
        base_metrics = marker_data.get('base_metrics', 0.0)
        compare_metrics = marker_data.get('compare_metrics', 0.0)
        moving_average = marker_data.get('moving_average', 0.0)
        std_dev = marker_data.get('std_dev', 0.0)
        
        # Calculate absolute difference
        difference = compare_metrics - base_metrics
        
        # Calculate 3-sigma threshold (for informational purposes only)
        sigma_multiplier = params.get('sigma_multiplier', 3)
        three_sigma_threshold = (sigma_multiplier * std_dev) + moving_average
        
        # Hardened post-release logic: single condition
        # If difference (compare - base) > 0.2, it's No Go - no exceptions
        threshold = 0.2
        
        # Use simple difference (already calculated above as compare - base)
        # No percentage calculation needed - just use the absolute difference
        percentage_diff = difference
        
        # Single hardened decision condition for post-release
        if difference > threshold:
            decision = "No Go"
            decision_reason = f"difference ({difference:.4f}) > {threshold}"
        else:
            decision = "Go"
            decision_reason = f"difference ({difference:.4f}) <= {threshold}"
        
        self.logger.info(f"3-sigma decision for {marker}: {decision} - {decision_reason}", extra={})
        
        result = marker_data.copy()
        result.update({
            "decision": decision,
            "algorithm": "3sigma",
            "difference": round(difference, 4),  # Simple subtraction
            "percentage_diff": round(difference, 4),  # Same simple subtraction
            "three_sigma_threshold": round(three_sigma_threshold, 4),
            "decision_reason": decision_reason,
            # ADD device counts to pass through to ATAResultSchema
            "base_affected_count": marker_data.get('base_affected_count', 0),
            "compare_affected_count": marker_data.get('compare_affected_count', 0)
        })
        
        return result
    
    def _load_parameters_from_config(self, pipeline_parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Load decision parameters from pipeline configuration.
        
        Args:
            pipeline_parameters: Pipeline configuration
            
        Returns:
            Dict containing decision parameters
        """
        config_params = pipeline_parameters.get('parameters', {})
        
        # Load parameters from config with defaults for safety
        params = {
            'go_threshold': config_params.get('go_threshold', 0.1),
            'investigation_threshold': config_params.get('investigation_threshold', 0.2),
            'sigma_multiplier': config_params.get('sigma_multiplier', 3)
        }
        
        self.logger.info("Using configuration-driven parameters from JSON config", extra={})
        self.logger.debug(f"Loaded parameters: {params}", extra={})
        
        return params