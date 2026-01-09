"""
Bootup Time Decision Engine

Implements decision logic for bootup time analysis with support for both
simplified and 3-sigma statistical approaches based on VTC metadata.

Decision Modes:
1. SIMPLIFIED MODE (for pre-releases):
   - Simple comparison: compare boot time <= base boot time → Go, else → No Go
   - Longer boot times are worse (increase = bad)
   - Uses 60-day analysis window

2. 3-SIGMA MODE (for production releases):
   - Statistical analysis with moving averages and standard deviations
   - Complex multi-condition rules based on SQL logic
   - Absolute difference threshold of 2 seconds
   - Uses 15-day analysis window
"""

from typing import Dict, Any, List, Optional
from shared.ATA.business_logic.base import BaseDecisionEngine

from src.utils.logger import logger as powertools_logger, log_operation


class BootupTimeDecisionEngine(BaseDecisionEngine):
    """
    Decision engine for bootup time analysis.
    
    Evaluates bootup performance metrics across 13 stages to determine
    if a firmware version is ready for deployment.
    """
    
    def __init__(self, logger=None):
        """
        Initialize the Bootup Time Decision Engine.
        
        Args:
            logger: Logger instance for structured logging
        """
        super().__init__()
        self.logger = logger or powertools_logger
        self.decision_mode = None  # Set dynamically based on VTC data
        
    def make_decision(self, **kwargs) -> Dict[str, Any]:
        """
        Base interface implementation that delegates to bootup time logic.
        
        Args:
            **kwargs: Keyword arguments including metrics_result and pipeline_parameters
            
        Returns:
            Decision result with flat parameters list
        """
        metrics_result = kwargs.get('metrics_result', {})
        pipeline_parameters = kwargs.get('pipeline_parameters', {})
        
        # Check metrics status first
        metrics_status = metrics_result.get("status", "")
        if metrics_status != "success":
            self.logger.warning(f"Metrics calculation status: {metrics_status}", extra={})
            return {
                "decision": "No Decision",
                "parameters": [{
                    "status": metrics_status,
                    "message": metrics_result.get("message", "Unknown error"),
                    "marker": "unknown"
                }],
                "metadata": {
                    "analysis_type": "bootup_time",
                    "implementation_status": metrics_status
                }
            }
        
        return self.calculate_decision_for_all_markers(metrics_result, pipeline_parameters)
    
    def calculate_decision_for_all_markers(self, metrics_result: Dict[str, Any], 
                                         pipeline_parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process all bootup markers with dynamic mode selection.
        
        Args:
            metrics_result: Output from BootupTimeMetricsCalculator
            pipeline_parameters: Configuration parameters from JSON config
            
        Returns:
            Dict with decision, parameters (flat list), and metadata
        """
        try:
            self.logger.info("Starting bootup time decision calculation", extra={})
            
            # Extract metrics data
            metrics_data = metrics_result.get("data", [])
            
            if not metrics_data:
                self.logger.info("No metrics data available for decision making", extra={})
                return {
                    "decision": "Go",
                    "parameters": [],  # DIRECT EMPTY LIST
                    "metadata": {
                        "analysis_type": "bootup_time",
                        "total_markers": 0,
                        "no_go_markers": 0
                    }
                }
            
            # Determine decision mode based on VTC data
            vtc_entry = pipeline_parameters.get("vtc_entry", {})
            decision_modes = pipeline_parameters.get("decision_modes", {})
            decision_mode_field = pipeline_parameters.get("decision_mode_field", "release_type")
            
            # Extract field value that determines decision mode
            field_value = vtc_entry.get(decision_mode_field, "").lower() if vtc_entry else ""
            
            # Resolve decision mode configuration
            mode_config = decision_modes.get(field_value, decision_modes.get("default", {}))
            
            # Handle enhanced format with algorithm and time_window
            if isinstance(mode_config, dict):
                self.decision_mode = mode_config.get("algorithm", "simplified")
                dynamic_time_window = mode_config.get("time_window")
                self.logger.debug(
                    f"Enhanced decision mode: {decision_mode_field}='{field_value}' → "
                    f"algorithm='{self.decision_mode}', time_window={dynamic_time_window}"
                )
            else:
                # Legacy format support
                self.decision_mode = mode_config or "simplified"
                dynamic_time_window = None
            
            # Load configuration parameters
            params = self._load_parameters_from_config(pipeline_parameters)
            
            # Process each marker
            decision_results = []
            overall_decision = "Go"
            
            for metric in metrics_data:
                marker_decision = self._evaluate_marker(metric, params, self.decision_mode)
                decision_results.append(marker_decision)
                
                if marker_decision['decision'] == "No Go":
                    overall_decision = "No Go"
            
            # Count No Go markers
            no_go_count = sum(1 for d in decision_results if d['decision'] == "No Go")
            
            # Collect No Go markers for structured logging
            no_go_markers = [d for d in decision_results if d['decision'] == "No Go"]
            
            # Prepare final result - parameters must be direct list (not nested)
            result = {
                "decision": overall_decision,
                "parameters": decision_results,  # DIRECT LIST - NOT NESTED
                "metadata": {
                    "analysis_type": "bootup_time",
                    "decision_mode": self.decision_mode,
                    "decision_mode_field": decision_mode_field,
                    "total_markers": len(decision_results),
                    "no_go_markers": no_go_count
                }
            }
            
            # Add decision mode field value if available
            if field_value:
                result["metadata"][decision_mode_field] = field_value
            
            # Add time window info if available
            if dynamic_time_window is not None:
                result["metadata"]["time_window_resolution"] = {
                    "resolved_time_window": dynamic_time_window,
                    "resolved_from": field_value if field_value else "default"
                }
            
            # Structured decision summary logging (INFO level for important summary)
            if no_go_markers:
                self.logger.info(
                    f"Decision Summary: {no_go_count} No Go markers out of {len(decision_results)} total",
                    extra={
                        "total_markers": len(decision_results),
                        "no_go_count": no_go_count,
                        "no_go_markers": [m.get("marker", "unknown") for m in no_go_markers[:5]],  # First 5 markers
                        "final_decision": overall_decision,
                        "decision_mode": self.decision_mode,
                        "feature": "bootup_time"
                    }
                )
            else:
                self.logger.info(
                    f"Decision Summary: All {len(decision_results)} markers passed (Go)",
                    extra={
                        "total_markers": len(decision_results),
                        "final_decision": overall_decision,
                        "decision_mode": self.decision_mode,
                        "feature": "bootup_time"
                    }
                )
            
            return result
            
        except Exception as e:
            self.logger.error(f"Error in decision calculation: {str(e)}")
            return {
                "decision": "Error",
                "parameters": [{
                    "error": str(e),
                    "marker": "unknown"
                }],
                "metadata": {
                    "analysis_type": "bootup_time",
                    "error": True
                }
            }
    
    def _load_parameters_from_config(self, pipeline_parameters: Dict) -> Dict[str, Any]:
        """
        Load decision parameters from pipeline configuration.
        
        Args:
            pipeline_parameters: Pipeline configuration
            
        Returns:
            Dictionary of parameters
        """
        config_params = pipeline_parameters.get('parameters', {})
        
        # Load all required parameters from configuration
        params = {
            'ultra_low_threshold': config_params.get('ultra_low_threshold', 0.00021),
            'date_wise_min_threshold': config_params.get('date_wise_min_threshold', 0.05),
            'percentage_diff_threshold': config_params.get('percentage_diff_threshold', 100),
            'absolute_diff_threshold': config_params.get('absolute_diff_threshold', 2),
            'sigma_multiplier': config_params.get('sigma_multiplier', 3),
            'mean_filter_threshold': config_params.get('mean_filter_threshold', 1000)
        }
        
        self.logger.info("Using configuration-driven parameters from JSON config", extra={})
        
        return params
    
    def _evaluate_marker(self, metric: Dict[str, Any], params: Dict[str, Any], 
                        decision_mode: str) -> Dict[str, Any]:
        """
        Evaluate a single bootup marker based on its metrics.
        
        Args:
            metric: Metrics for a single marker
            params: Configuration parameters
            decision_mode: Decision algorithm to use
            
        Returns:
            Decision result for the marker
        """
        marker = metric.get('marker', 'unknown')
        base_affected_count = metric.get('base_affected_count', 0)
        compare_affected_count = metric.get('compare_affected_count', 0)
        base_metrics = metric.get('base_metrics', 0)  # This is boot time in seconds
        compare_metrics = metric.get('compare_metrics', 0)  # This is boot time in seconds
        percentage_diff = metric.get('percentage_diff', 0)
        boot_time_diff = metric.get('boot_time_diff', 0)  # Absolute difference in seconds
        moving_average = metric.get('moving_average', 0)  # Average boot time in seconds
        std_dev = metric.get('std_dev', 0)  # Std dev in seconds
        comparison_type = metric.get('comparison_type', 'Version Wise Comparison')
        
        # Apply decision logic based on mode
        if decision_mode == "3sigma":
            decision = self._apply_3sigma_logic(
                base_affected_count, compare_metrics, percentage_diff,
                moving_average, std_dev, comparison_type, params
            )
        else:
            # Simplified mode
            decision = self._apply_simplified_logic(base_metrics, compare_metrics)
        
        
        # Build marker decision result following required format
        result = {
            'marker': marker,
            'decision': decision,
            'base_metrics': float(base_metrics),  # Boot time in seconds (as float) - keep at top level
            'compare_metrics': float(compare_metrics),  # Boot time in seconds (as float) - keep at top level
            'base_affected_count': base_affected_count,  # Also at top level
            'compare_affected_count': metric.get('compare_affected_count', 0),  # Also at top level
            'percentage_diff': float(percentage_diff),  # Also at top level
            'difference': float(percentage_diff),  # Also at top level for schema compatibility
            'metrics': {
                'base_metrics': float(base_metrics),  # Also in metrics for nested access
                'compare_metrics': float(compare_metrics),  # Also in metrics for nested access
                'base_device_count': base_affected_count,
                'compare_device_count': metric.get('compare_affected_count', 0),
                'percentage_diff': float(percentage_diff),
                'difference': float(percentage_diff),  # Add for schema compatibility
                'boot_time_diff': float(boot_time_diff),  # Difference in seconds
                'decision': decision
            }
        }
        
        # Add statistical data at top level (for schema compatibility)
        result['moving_average'] = float(moving_average)
        result['std_dev'] = float(std_dev)
        result['comparison_type'] = comparison_type
        
        # Also keep in metrics for nested access
        result['metrics'].update({
            'moving_average': float(moving_average),
            'std_dev': float(std_dev),
            'comparison_type': comparison_type
        })
        
        # Add device totals at top level
        result['base_total_devices'] = metric.get('base_total_devices', 0)
        result['compare_total_devices'] = metric.get('compare_total_devices', 0)
        
        # Add percentile data to metrics
        result['metrics'].update({
            'base_perc_50': float(metric.get('base_perc_50', 0)),
            'compare_perc_50': float(metric.get('compare_perc_50', 0)),
            'base_perc_90': float(metric.get('base_perc_90', 0)),
            'compare_perc_90': float(metric.get('compare_perc_90', 0))
        })
        
        return result
    
    def _apply_simplified_logic(self, base_metrics: float, compare_metrics: float) -> str:
        """
        Apply simplified decision logic for boot times.
        
        Rule: compare boot time <= base boot time → Go, else → No Go
        (Longer boot times are worse)
        
        Args:
            base_metrics: Base version boot time in seconds
            compare_metrics: Compare version boot time in seconds
            
        Returns:
            "Go" or "No Go"
        """
        if compare_metrics <= base_metrics:
            return "Go"
        else:
            return "No Go"
    
    def _apply_3sigma_logic(self, base_affected_count: int, compare_metrics: float,
                           percentage_diff: float, moving_average: float, std_dev: float,
                           comparison_type: str, params: Dict[str, Any]) -> str:
        """
        Apply 3-sigma statistical decision logic for boot times based on SQL analysis.
        
        Args:
            base_affected_count: Base version affected count
            compare_metrics: Compare version boot time in seconds
            percentage_diff: Percentage difference in boot times
            moving_average: Moving average boot time in seconds
            std_dev: Standard deviation of boot times in seconds
            comparison_type: Date Wise or Non-Date Wise comparison
            params: Configuration parameters
            
        Returns:
            "Go" or "No Go"
        """
        # Rule 1: If base_affected_count = 0 → No Go
        if base_affected_count == 0:
            return "No Go"
        
        # Rule 2: If compare boot time < ultra_low_threshold → Go
        # (Ultra fast boot times always pass)
        if compare_metrics < params['ultra_low_threshold']:
            return "Go"
        
        # Calculate 3-sigma threshold for boot times
        threshold = (params['sigma_multiplier'] * std_dev) + moving_average
        
        # Date Wise Comparison logic
        if comparison_type == 'Date Wise Comparison':
            # Check all three conditions for No Go
            # Boot time exceeds threshold AND percentage increase is high AND boot time is above minimum
            if (threshold < compare_metrics and 
                percentage_diff > params['percentage_diff_threshold'] and
                compare_metrics > params['date_wise_min_threshold']):
                return "No Go"
        else:
            # Non-Date Wise Comparison logic
            # Check both conditions for No Go
            # Boot time increase > 2 seconds AND exceeds statistical threshold
            if ((compare_metrics - moving_average) > params['absolute_diff_threshold'] and
                threshold < compare_metrics):
                return "No Go"
        
        # Default to Go
        return "Go"