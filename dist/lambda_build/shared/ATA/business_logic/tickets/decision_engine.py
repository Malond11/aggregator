"""
Tickets Decision Engine

This module makes decisions based on tickets-specific analysis of customer support
ticket rates and service quality indicators. Implements decision logic similar to 
tickets.sql with 1% absolute difference threshold.
"""

from typing import Dict, Any, Optional, List

from src.utils.logger import logger as powertools_logger, log_operation
from ..base import BaseDecisionEngine


class TicketsDecisionEngine(BaseDecisionEngine):
    """Tickets-specific decision logic matching SQL implementation with 1% absolute difference threshold."""

    def __init__(self, logger = None):
        """
        Initialize TicketsDecisionEngine.

        Args:
            logger: Logger instance for tickets decision logging
        """
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger
    
    def make_tickets_decision(self, 
                         tickets_metrics: Dict[str, Any], 
                         pipeline_parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Make tickets-specific decision based on customer support ticket rate metrics.
        
        Key difference from truckroll: Uses 1% absolute difference threshold vs 5% relative change.
        
        Args:
            tickets_metrics: Tickets metrics from TicketsMetricsCalculator
            pipeline_parameters: Tickets-specific parameters from config
            
        Returns:
            Dict containing decision result
        """
        
        # Extract tickets parameters
        tickets_threshold = pipeline_parameters.get("TICKETS_THRESHOLD", 1)
        
        # Handle nested structure: the pipeline passes {"tickets_metrics": {...}}
        if "tickets_metrics" in tickets_metrics:
            # Extract the actual metrics from nested structure
            actual_metrics = tickets_metrics["tickets_metrics"]
        else:
            # Direct metrics object
            actual_metrics = tickets_metrics
        
        # Check metrics status
        metrics_status = actual_metrics.get("status", "")
        if metrics_status != "success":
            self.logger.warning(f"Cannot make tickets decision due to metrics status: {metrics_status}", extra={})
            return {
                "decision": "No Decision",
                "parameters": {
                    "tickets_analysis": {
                        "status": "error",
                        "message": f"Cannot make decision due to metrics status: {metrics_status}",
                        "metrics_received": tickets_metrics
                    }
                },
                "metadata": {
                    "analysis_type": "tickets",
                    "threshold": tickets_threshold,
                    "calculation_method": "absolute_difference",
                    "implementation_status": "error"
                }
            }
        
        # Get tickets data from metrics
        tickets_data = actual_metrics.get("data", [])
        if not tickets_data:
            self.logger.warning("No tickets data available for decision making", extra={})
            return {
                "decision": "No Decision",
                "parameters": {
                    "tickets_analysis": {
                        "status": "no_data",
                        "message": "No tickets data available for decision making",
                    }
                },
                "metadata": {
                    "analysis_type": "tickets",
                    "threshold": tickets_threshold,
                    "calculation_method": "absolute_difference",
                    "implementation_status": "no_data"
                }
            }
        
        # Apply decision logic similar to SQL CASE statement for tickets
        # CASE WHEN difference > 1 THEN 'No Go' ELSE 'Go' END
        results = []
        for entry in tickets_data:
            difference = entry.get("difference")
            if difference is None:
                decision = "No Decision"
                self.logger.warning(f"Missing difference value for entry: {entry}", extra={})
            elif difference > tickets_threshold:  # Tickets uses > not >= for No Go
                decision = "No Go"
            else:
                decision = "Go"
                
            # Create result entry with decision
            result_entry = entry.copy()
            result_entry["decision"] = decision
            results.append(result_entry)
        
        # Count decisions
        go_count = sum(1 for r in results if r.get("decision") == "Go")
        no_go_count = sum(1 for r in results if r.get("decision") == "No Go")
        no_decision_count = sum(1 for r in results if r.get("decision") == "No Decision")
        
        # Determine overall decision (majority rule, with No Go taking precedence)
        if no_go_count > 0:
            overall_decision = "No Go"
        elif go_count > 0:
            overall_decision = "Go" 
        else:
            overall_decision = "No Decision"
            
        self.logger.info(
            f"Tickets decision: {overall_decision} based on {len(results)} entries. "
            f"Go: {go_count}, No Go: {no_go_count}, No Decision: {no_decision_count}. "
            f"Threshold: {tickets_threshold}% absolute difference"
        )
        
        # Structured decision summary logging
        no_go_markers = [r.get('marker', r.get('code', 'unknown')) for r in results if r.get('decision') == 'No Go']
        self.logger.info(
            f"Decision Summary: {len(no_go_markers)} No Go markers out of {len(results)} total",
            extra={
                "total_markers": len(results),
                "no_go_count": len(no_go_markers),
                "no_go_markers": no_go_markers[:5],
                "final_decision": overall_decision,
                "decision_mode": "simplified",
                "feature": "tickets"
            }
        )
        
        return {
            "decision": overall_decision,
            "parameters": {
                "tickets_analysis": {
                    "status": "success",
                    "calculation_method": "absolute_difference",
                    "threshold_description": f"No Go if difference > {tickets_threshold}%, Go if difference <= {tickets_threshold}%",
                    "decision_counts": {
                        "go": go_count,
                        "no_go": no_go_count,
                        "no_decision": no_decision_count
                    },
                    "results": results
                }
            },
            "metadata": {
                "analysis_type": "tickets",
                "threshold": tickets_threshold,
                "calculation_method": "absolute_difference",
                "implementation_status": "complete",
                "total_entries": len(results)
            }
        }
    
    def make_decision(self, **kwargs) -> Dict[str, Any]:
        """
        Base interface implementation.
        
        Args:
            **kwargs: Keyword arguments
            
        Returns:
            Dict containing decision result (calls make_tickets_decision)
        """
        return self.make_tickets_decision(
            tickets_metrics=kwargs.get("tickets_metrics", {}),
            pipeline_parameters=kwargs.get("pipeline_parameters", {})
        )
    
    def calculate_decision_for_all_markers(self, metrics_result: Any,
                                           comparison_type: str = None,
                                           pipeline_parameters: Dict[str, Any] = None,
                                           vtc_entry: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Calculate decisions for all markers/error codes in tickets analysis.

        This method is called by the pipeline and expects metrics_result to be
        a list of processed tickets data entries.

        Args:
            metrics_result: List of tickets metrics from TicketsMetricsCalculator
            comparison_type: Type of comparison (not used by tickets)
            pipeline_parameters: Pipeline parameters including TICKETS_THRESHOLD
            vtc_entry: VTC entry data (available for decision context if needed)

        Returns:
            Dict containing decision results in pipeline format
        """
        if pipeline_parameters is None:
            pipeline_parameters = {}
        
        # Extract tickets parameters
        tickets_threshold = pipeline_parameters.get("TICKETS_THRESHOLD", 1)
        
        metrics_status = None
        metrics_message = None

        if isinstance(metrics_result, dict):
            metrics_status = metrics_result.get("status")
            metrics_message = metrics_result.get("message")
            metrics_list = metrics_result.get("data", [])
        elif isinstance(metrics_result, list):
            metrics_list = metrics_result
        else:
            self.logger.error(f"Expected list or dict of metrics, got {type(metrics_result)}")
            return {
                "decision": "No Decision",
                "parameters": [],
                "metadata": {
                    "analysis_type": "tickets",
                    "threshold": tickets_threshold,
                    "implementation_status": "error"
                }
            }

        if metrics_status and metrics_status != "success":
            self.logger.warning(
                f"Tickets metrics status '{metrics_status}' prevents decision making: {metrics_message}"
            , extra={})
            return {
                "decision": "No Decision",
                "parameters": {
                    "tickets_analysis": {
                        "status": metrics_status,
                        "message": metrics_message or "Tickets metrics did not complete successfully",
                        "results": metrics_list
                    }
                },
                "metadata": {
                    "analysis_type": "tickets",
                    "threshold": tickets_threshold,
                    "calculation_method": "absolute_difference",
                    "implementation_status": metrics_status
                }
            }
        
        # Apply decision logic to each entry
        results = []
        for entry in metrics_list:
            difference = entry.get("difference")
            if difference is None:
                decision = "No Decision"
                self.logger.warning(f"Missing difference value for entry: {entry}", extra={})
            elif difference > tickets_threshold:  # Tickets uses > not >= for No Go
                decision = "No Go"
            else:
                decision = "Go"
            
            # Add decision to the entry
            result_entry = entry.copy()
            result_entry["decision"] = decision
            results.append(result_entry)
        
        # Count decisions
        go_count = sum(1 for r in results if r.get("decision") == "Go")
        no_go_count = sum(1 for r in results if r.get("decision") == "No Go")
        no_decision_count = sum(1 for r in results if r.get("decision") == "No Decision")
        
        # Determine overall decision
        if no_go_count > 0:
            overall_decision = "No Go"
        elif go_count > 0:
            overall_decision = "Go"
        else:
            overall_decision = "No Decision"
        
        self.logger.info(
            f"Tickets decision: {overall_decision} based on {len(results)} entries. "
            f"Go: {go_count}, No Go: {no_go_count}, No Decision: {no_decision_count}. "
            f"Threshold: {tickets_threshold}% absolute difference"
        )
        
        # Return in the same format as legacy decision engine
        return {
            "decision": overall_decision,
            "parameters": results,  # Return the list directly, not nested
            "metadata": {
                "analysis_type": "tickets",
                "threshold": tickets_threshold,
                "calculation_method": "absolute_difference",
                "implementation_status": "complete",
                "total_entries": len(results),
                "decision_counts": {
                    "go": go_count,
                    "no_go": no_go_count,
                    "no_decision": no_decision_count
                }
            }
        }