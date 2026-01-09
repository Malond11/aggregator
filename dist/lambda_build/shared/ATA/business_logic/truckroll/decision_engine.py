"""
Truckroll Decision Engine

This module makes decisions based on truckroll-specific analysis of technician dispatch
rates and operational cost indicators. Implements decision logic similar to 
truckroll.sql with 5% relative percentage change threshold.
"""

from typing import Dict, Any, Optional, List

from src.utils.logger import logger, log_operation
from ..base import BaseDecisionEngine


class TruckrollDecisionEngine(BaseDecisionEngine):
    """Truckroll-specific decision logic matching SQL implementation with 5% relative percentage change threshold."""
    
    def __init__(self, logger: None = None):
        """
        Initialize TruckrollDecisionEngine.
        
        Args:
            logger: Logger instance for truckroll decision logging
        """
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger or powertools_logger
    
    def make_truckroll_decision(self, 
                         truckroll_metrics: Dict[str, Any], 
                         pipeline_parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Make truckroll-specific decision based on technician dispatch rate metrics.
        
        Key difference from tickets: Uses 5% relative percentage change threshold vs 1% absolute difference.
        
        Args:
            truckroll_metrics: Truckroll metrics from TruckrollMetricsCalculator
            pipeline_parameters: Truckroll-specific parameters from config
            
        Returns:
            Dict containing decision result
        """
        
        # Extract truckroll parameters
        truckroll_threshold = pipeline_parameters.get("TRUCKROLL_THRESHOLD", 5)
        
        # Handle nested structure: the pipeline passes {"truckroll_metrics": {...}}
        if "truckroll_metrics" in truckroll_metrics:
            # Extract the actual metrics from nested structure
            actual_metrics = truckroll_metrics["truckroll_metrics"]
        else:
            # Direct metrics object
            actual_metrics = truckroll_metrics
        
        # Check metrics status
        metrics_status = actual_metrics.get("status", "")
        if metrics_status != "success":
            self.logger.warning(f"Cannot make truckroll decision due to metrics status: {metrics_status}", extra={})
            return {
                "decision": "No Decision",
                "parameters": {
                    "truckroll_analysis": {
                        "status": "error",
                        "message": f"Cannot make decision due to metrics status: {metrics_status}",
                        "metrics_received": truckroll_metrics
                    }
                },
                "metadata": {
                    "analysis_type": "truckroll",
                    "threshold": truckroll_threshold,
                    "calculation_method": "relative_percentage_change",
                    "implementation_status": "error"
                }
            }
        
        # Get truckroll data from metrics
        truckroll_data = actual_metrics.get("data", [])
        if not truckroll_data:
            self.logger.warning("No truckroll data available for decision making", extra={})
            return {
                "decision": "No Decision",
                "parameters": {
                    "truckroll_analysis": {
                        "status": "no_data",
                        "message": "No truckroll data available for decision making",
                    }
                },
                "metadata": {
                    "analysis_type": "truckroll",
                    "threshold": truckroll_threshold,
                    "calculation_method": "relative_percentage_change",
                    "implementation_status": "no_data"
                }
            }
        
        # Apply decision logic similar to SQL CASE statement for truckroll
        # CASE WHEN difference > 5 THEN 'No Go' ELSE 'Go' END
        results = []
        for entry in truckroll_data:
            difference = entry.get("difference")
            if difference is None:
                decision = "No Decision"
                self.logger.warning(f"Missing difference value for entry: {entry}", extra={})
            elif difference > truckroll_threshold:  # Truckroll uses > not >= for No Go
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
            
        # Structured decision summary logging for OTEL
        self.logger.info(
            f"Truckroll Decision Summary: {no_go_count} No Go out of {len(results)} total entries",
            extra={
                "total_markers": len(results),
                "no_go_count": no_go_count,
                "go_count": go_count,
                "no_decision_count": no_decision_count,
                "final_decision": overall_decision,
                "threshold": truckroll_threshold,
                "feature": "truckroll"
            }
        )
        
        return {
            "decision": overall_decision,
            "parameters": {
                "truckroll_analysis": {
                    "status": "success",
                    "calculation_method": "relative_percentage_change",
                    "threshold_description": f"No Go if difference > {truckroll_threshold}%, Go if difference <= {truckroll_threshold}%",
                    "decision_counts": {
                        "go": go_count,
                        "no_go": no_go_count,
                        "no_decision": no_decision_count
                    },
                    "results": results
                }
            },
            "metadata": {
                "analysis_type": "truckroll",
                "threshold": truckroll_threshold,
                "calculation_method": "relative_percentage_change",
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
            Dict containing decision result (calls make_truckroll_decision)
        """
        return self.make_truckroll_decision(
            truckroll_metrics=kwargs.get("truckroll_metrics", {}),
            pipeline_parameters=kwargs.get("pipeline_parameters", {})
        )
    
    def calculate_decision_for_all_markers(self, metrics_result: Any, 
                                           comparison_type: str = None,
                                           pipeline_parameters: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Calculate decisions for all markers/error codes in truckroll analysis.
        
        This method is called by the pipeline and expects metrics_result to be
        a list of processed truckroll data entries.
        
        Args:
            metrics_result: List of truckroll metrics from TruckrollMetricsCalculator
            comparison_type: Type of comparison (not used by truckroll)
            pipeline_parameters: Pipeline parameters including TRUCKROLL_THRESHOLD
            
        Returns:
            Dict containing decision results in pipeline format
        """
        if pipeline_parameters is None:
            pipeline_parameters = {}
        
        # Extract truckroll parameters
        truckroll_threshold = pipeline_parameters.get("TRUCKROLL_THRESHOLD", 5)
        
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
                    "analysis_type": "truckroll",
                    "threshold": truckroll_threshold,
                    "implementation_status": "error"
                }
            }

        if metrics_status and metrics_status != "success":
            self.logger.warning(
                f"Truckroll metrics status '{metrics_status}' prevents decision making: {metrics_message}"
            , extra={})
            return {
                "decision": "No Decision",
                "parameters": {
                    "truckroll_analysis": {
                        "status": metrics_status,
                        "message": metrics_message or "Truckroll metrics did not complete successfully",
                        "results": metrics_list
                    }
                },
                "metadata": {
                    "analysis_type": "truckroll",
                    "threshold": truckroll_threshold,
                    "calculation_method": "relative_percentage_change",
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
            elif difference > truckroll_threshold:  # Truckroll uses > not >= for No Go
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
            f"Truckroll decision: {overall_decision} based on {len(results)} entries. "
            f"Go: {go_count}, No Go: {no_go_count}, No Decision: {no_decision_count}. "
            f"Threshold: {truckroll_threshold}% relative percentage change"
        )
        
        # Return in the same format as legacy decision engine
        return {
            "decision": overall_decision,
            "parameters": results,  # Return the list directly, not nested
            "metadata": {
                "analysis_type": "truckroll",
                "threshold": truckroll_threshold,
                "calculation_method": "relative_percentage_change",
                "implementation_status": "complete",
                "total_entries": len(results),
                "decision_counts": {
                    "go": go_count,
                    "no_go": no_go_count,
                    "no_decision": no_decision_count
                }
            }
        }