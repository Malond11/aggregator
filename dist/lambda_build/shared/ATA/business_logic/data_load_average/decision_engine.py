"""
Data Load Average Decision Engine

This module implements the decision logic for system load average analysis.
It determines Go/No-Go decisions based on load distribution changes between versions.
"""

from typing import Dict, List, Any, Optional

from shared.ATA.business_logic.base import BaseDecisionEngine
from src.utils.logger import logger as powertools_logger, log_operation


class DataLoadAverageDecisionEngine(BaseDecisionEngine):
    """
    Decision engine for data load average analysis.

    Implements SQL-matched decision logic:
    - percentage_diff >= 10% → No Go
    - percentage_diff < 10% → Go
    - Same logic for both pre and post release types
    - Conservative aggregation across load ranges (any No Go → overall No Go)
    """
    
    def __init__(self, logger):
        """Initialize the decision engine with logger."""
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger
        
    def make_decision(self, **kwargs) -> Dict[str, Any]:
        """
        Base interface implementation that delegates to feature logic.
        
        Args:
            metrics_result: Result from metrics calculator
            pipeline_parameters: Pipeline configuration
            
        Returns:
            Decision result with flat parameters list
        """
        metrics_result = kwargs.get('metrics_result', {})
        pipeline_parameters = kwargs.get('pipeline_parameters', {})
        
        return self.calculate_decision_for_all_markers(metrics_result, pipeline_parameters)
    
    def calculate_decision_for_all_markers(self, metrics_result: Dict,
                                         pipeline_parameters: Dict) -> Dict[str, Any]:
        """
        Calculate decisions for all load range categories using SQL-matched logic.

        SQL Decision Logic:
        - percentage_diff >= 10% → No Go
        - percentage_diff < 10% → Go

        Args:
            metrics_result: Metrics calculation results
            pipeline_parameters: Pipeline configuration with thresholds

        Returns:
            Decision result with overall decision and per-range decisions
        """
        try:
            # Check metrics status
            metrics_status = metrics_result.get("status", "")
            if metrics_status != "success":
                return self._create_error_response(
                    status=metrics_status,
                    message=metrics_result.get("message", "Unknown error")
                )

            # Load parameters from configuration
            params = self._load_parameters_from_config(pipeline_parameters)

            # Get metrics data
            metrics_data = metrics_result.get("data", [])
            if not metrics_data:
                return self._create_error_response(
                    status="no_data",
                    message="No metrics data available for decision"
                )

            # Use simplified SQL logic for all cases (no algorithm detection needed)
            self.logger.info("Using simplified SQL-matched logic for data load average decision", extra={})

            # Process each load range
            decisions = []
            no_go_count = 0

            for metric in metrics_data:
                decision_result = self._sql_decision_logic(metric, params)
                decisions.append(decision_result)
                if decision_result['decision'] == 'No Go':
                    no_go_count += 1

            # Overall decision: conservative aggregation
            overall_decision = 'No Go' if no_go_count > 0 else 'Go'

            # Log structured decision summary for OTEL compliance
            if no_go_count > 0:
                no_go_markers = [d['marker'] for d in decisions if d.get('decision') == 'No Go']
                self.logger.info(
                    f"Decision Summary: {no_go_count} No Go markers out of {len(decisions)} total",
                    extra={
                        "total_markers": len(decisions),
                        "no_go_count": no_go_count,
                        "no_go_markers": no_go_markers[:5],  # First 5 markers
                        "final_decision": overall_decision,
                        "feature": "data_load_average"
                    }
                )
            else:
                self.logger.info(
                    f"Decision Summary: All {len(decisions)} markers passed (Go)",
                    extra={
                        "total_markers": len(decisions),
                        "final_decision": overall_decision,
                        "feature": "data_load_average"
                    }
                )

            return {
                "decision": overall_decision,
                "parameters": decisions,
                "metadata": {
                    "analysis_type": "data_load_average",
                    "decision_mode": "sql_matched",
                    "algorithm": "simplified",
                    "total_markers": len(decisions),
                    "no_go_markers": no_go_count,
                    "threshold": params['percentage_diff_threshold']
                }
            }

        except Exception as e:
            self.logger.error(f"Error in data load average decision calculation: {str(e)}")
            return self._create_error_response(
                status="error",
                message=f"Decision calculation error: {str(e)}"
            )
    
    def _load_parameters_from_config(self, pipeline_parameters: Dict) -> Dict[str, Any]:
        """Load decision parameters from pipeline configuration."""
        config_params = pipeline_parameters.get('parameters', {})

        # Load threshold parameter (only one needed for SQL logic)
        params = {
            'percentage_diff_threshold': config_params.get('percentage_diff_threshold', 10)
        }

        self.logger.debug(f"Using configuration parameters: {params}", extra={})

        return params

    def _sql_decision_logic(self, metric: Dict, params: Dict) -> Dict[str, Any]:
        """
        SQL-matched decision logic (same for pre and post releases).

        SQL Logic:
        CASE
            WHEN b.percentage_diff >= 10 THEN 'No Go'
            WHEN b.percentage_diff < 10 THEN 'Go'
        END as decision

        Args:
            metric: Load range metrics data
            params: Configuration parameters with threshold

        Returns:
            Decision result with marker, decision, and metrics
        """
        marker = metric.get('marker', 'Unknown')
        percentage_diff = float(metric.get('percentage_diff', 0.0))
        base_device_count = int(metric.get('base_device_count', 0))
        compare_device_count = int(metric.get('compare_device_count', 0))
        base_percentage = float(metric.get('base_percentage', 0.0))
        compare_percentage = float(metric.get('compare_percentage', 0.0))
        moving_average = float(metric.get('moving_average', metric.get('base_moving_average', 0.0)))
        standard_deviation = float(metric.get('standard_deviation', metric.get('std_dev', 0.0)))
        threshold = params['percentage_diff_threshold']

        # SQL-matched logic: direct comparison without abs()
        if percentage_diff >= threshold:
            decision = 'No Go'
            reason = f"percentage_diff {percentage_diff:.2f}% >= {threshold}% threshold"
        else:
            decision = 'Go'
            reason = f"percentage_diff {percentage_diff:.2f}% < {threshold}% threshold"

        self.logger.debug(f"{marker}: {decision} - {reason}", extra={})

        return {
            "marker": marker,
            "decision": decision,
            "percentage_diff": round(percentage_diff, 4),
            "difference": round(percentage_diff, 4),
            "metrics_percentage": round(percentage_diff, 4),
            "base_device_count": base_device_count,
            "compare_device_count": compare_device_count,
            "base_percentage": round(base_percentage, 4),
            "compare_percentage": round(compare_percentage, 4),
            "moving_average": round(moving_average, 4),
            "standard_deviation": round(standard_deviation, 4),
            "metrics": {
                "base_device_count": base_device_count,
                "compare_device_count": compare_device_count,
                "base_percentage": round(base_percentage, 4),
                "compare_percentage": round(compare_percentage, 4),
                "percentage_diff": round(percentage_diff, 4),
                "moving_average": round(moving_average, 4),
                "standard_deviation": round(standard_deviation, 4),
                "difference": round(percentage_diff, 4),
                "decision": decision,
                "threshold": threshold,
                "reason": reason
            }
        }
    
    def _create_error_response(self, status: str, message: str) -> Dict[str, Any]:
        """Create standardized error response."""
        return {
            "decision": "No Decision",
            "parameters": [{
                "error": message,
                "status": status
            }],
            "metadata": {
                "analysis_type": "data_load_average",
                "algorithm": "error",
                "decision_mode": "error",
                "implementation_status": status,
                "message": message
            }
        }