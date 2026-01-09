"""
Post Tune Success Rate Decision Engine Module

This module implements the decision logic for post-tune success rate analysis.
It uses inverse logic where drops in success rate are favorable (indicating better
performance), with binary decision system (Go/No Go).
"""

from typing import Dict, List, Any, Optional
from src.utils.logger import logger as powertools_logger

from shared.ATA.business_logic.base import BaseDecisionEngine


class PostTuneSuccessRateDecisionEngine(BaseDecisionEngine):
    """
    Decision engine for post-tune success rate analysis.
    
    This engine implements:
    - Inverse decision logic (drops in success rate are favorable)
    - Binary decision system (Go/No Go)
    - Dynamic algorithm selection (simplified vs 3-sigma)
    - Configuration-driven thresholds
    """
    
    def __init__(self, logger):
        """Initialize the decision engine with logger."""
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger or powertools_logger
        self.logger.info("PostTuneSuccessRateDecisionEngine initialized", extra={})
    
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
        Calculate decisions for all post-tune success rate markers.
        
        Args:
            metrics_result: Result from metrics calculator
            pipeline_parameters: Pipeline configuration parameters
            
        Returns:
            List of dictionaries, each containing decision data for a marker
        """
        # Check metrics status first
        metrics_status = metrics_result.get("status", "")
        if metrics_status != "success":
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
        
        # Structured decision summary logging
        no_go_markers = [m.get('marker', 'unknown') for m in marker_decisions if m.get('decision') == 'No Go']
        self.logger.info(
            f"Decision Summary: {len(no_go_markers)} No Go markers out of {len(marker_decisions)} total",
            extra={
                "total_markers": len(marker_decisions),
                "no_go_count": len(no_go_markers),
                "no_go_markers": no_go_markers[:5],
                "final_decision": overall_decision,
                "decision_mode": algorithm,
                "feature": "post_tune_success_rate"
            }
        )
        
        # Add overall metadata to each marker decision for context
        for marker_decision in marker_decisions:
            marker_decision['overall_decision'] = overall_decision
            marker_decision['metadata'] = {
                "analysis_type": "post_tune_success_rate",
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
        
        Uses inverse logic where drops in success rate are favorable.
        Binary decision system: Go or No Go only.
        
        Args:
            marker_data: Metrics data for a single marker
            params: Configuration parameters
            
        Returns:
            Decision result for the marker
        """
        marker = marker_data.get('marker', '')
        base_metrics = marker_data.get('base_metrics', 0.0)
        compare_metrics = marker_data.get('compare_metrics', 0.0)
        
        # Calculate difference (not absolute)
        difference = compare_metrics - base_metrics
        
        # Use investigation_threshold as the binary decision boundary
        # Note: investigation_threshold is more conservative (-0.2) than go_threshold (-0.1)
        threshold = params['investigation_threshold']  # -0.2
        
        # Binary decision: drops in success rate are favorable
        if difference > threshold:  # > -0.2
            decision = "Go"
        else:  # <= -0.2
            decision = "No Go"
        
        # Calculate percentage difference for reporting
        if base_metrics != 0:
            percentage_diff = ((compare_metrics - base_metrics) / base_metrics) * 100
        else:
            percentage_diff = 0.0
        
        return {
            'marker': marker,
            'decision': decision,
            'base_metrics': base_metrics,
            'compare_metrics': compare_metrics,
            'difference': round(percentage_diff, 4),  # Changed to percentage_diff for consistency
            'percentage_diff': round(percentage_diff, 4),
            # ADD device counts to pass through to ATAResultSchema
            'base_affected_count': marker_data.get('base_device_count', 0),
            'compare_affected_count': marker_data.get('compare_device_count', 0),
            # ADD statistical fields (must be exposed at top level for ATAResultSchema)
            'moving_average': marker_data.get('moving_average', 0.0),
            'std_dev': marker_data.get('standard_deviation', 0.0),  # Use 'std_dev' key to match ATAResultSchema
            'algorithm': 'simplified'
        }
    
    def _apply_3sigma_decision_logic(self, marker_data: Dict[str, Any],
                                   params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Apply hardened decision logic for post-releases.
        
        Uses a single strict threshold: if difference (base - compare) > 0.2, it's No Go.
        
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
        standard_deviation = marker_data.get('standard_deviation', 0.0)
        
        # Hardened post-release logic: difference = base_metrics - compare_metrics
        difference = base_metrics - compare_metrics
        
        # Calculate percentage difference for reporting
        if base_metrics != 0:
            percentage_diff = ((compare_metrics - base_metrics) / base_metrics) * 100
        else:
            percentage_diff = 0.0
        
        # Calculate 3-sigma threshold (for informational purposes only)
        sigma_multiplier = params['sigma_multiplier']
        three_sigma_threshold = moving_average - (sigma_multiplier * standard_deviation)
        
        # Hardened post-release logic: single condition
        # If difference (base - compare) > 0.2, it's No Go - no exceptions
        threshold = 0.2
        
        # Single hardened decision condition for post-release
        if difference > threshold:
            decision = "No Go"
            decision_reason = f"difference (base - compare = {difference:.4f}) > {threshold}"
        else:
            decision = "Go"
            decision_reason = f"difference (base - compare = {difference:.4f}) <= {threshold}"
        
        return {
            'marker': marker,
            'decision': decision,
            'base_metrics': base_metrics,
            'compare_metrics': compare_metrics,
            'difference': round(percentage_diff, 4),  # Changed to percentage_diff for consistency
            'percentage_diff': round(percentage_diff, 4),
            # ADD device counts to pass through to ATAResultSchema
            'base_affected_count': marker_data.get('base_device_count', 0),
            'compare_affected_count': marker_data.get('compare_device_count', 0),
            'algorithm': '3sigma',
            'moving_average': round(moving_average, 4),
            'std_dev': round(standard_deviation, 4),  # Use 'std_dev' key to match ATAResultSchema
            'three_sigma_threshold': round(three_sigma_threshold, 4),
            'decision_reason': decision_reason
        }
    
    def _load_parameters_from_config(self, pipeline_parameters: Dict) -> Dict[str, Any]:
        """
        Load decision parameters from pipeline configuration.

        Args:
            pipeline_parameters: Pipeline configuration

        Returns:
            Dict containing decision parameters
        """
        # Try to get parameters from nested structure or directly
        if 'parameters' in pipeline_parameters:
            config_params = pipeline_parameters.get('parameters', {})
        else:
            # Parameters might be passed directly without nesting
            config_params = pipeline_parameters

        # Load parameters from config with defaults for safety
        params = {
            'go_threshold': config_params.get('go_threshold', -0.1),
            'investigation_threshold': config_params.get('investigation_threshold', -0.2),
            'sigma_multiplier': config_params.get('sigma_multiplier', 3),
            'min_device_count': config_params.get('min_device_count', 100),
            'success_markers': config_params.get('success_markers', [
                "QAM_LINEAR", "QAM_MDVR", "IP_LINEAR",
                "INSTANT_VOD", "IP_VOD", "IP_EAS", "IP_CDVR"
            ])
        }

        # Log parameter loading for transparency
        self.logger.info("Using configuration-driven parameters for post tune success rate decision engine", extra={})
        self.logger.debug(f"Loaded parameters: go_threshold={params['go_threshold']}, "
                         f"investigation_threshold={params['investigation_threshold']}, "
                         f"sigma_multiplier={params['sigma_multiplier']}")

        return params