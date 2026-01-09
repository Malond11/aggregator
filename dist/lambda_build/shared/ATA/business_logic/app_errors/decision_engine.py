"""
App Error Decision Engine

Applies decision rules for hierarchical app_error analysis with
multi-level aggregation and conservative decision bubbling.
"""

from src.utils.logger import logger as powertools_logger, log_operation
from typing import Dict, List, Any, Optional, Tuple

from shared.ATA.business_logic.base import BaseDecisionEngine


class AppErrorDecisionEngine(BaseDecisionEngine):
    """
    Decision engine for hierarchical app_error analysis.
    
    Implements:
    - Multi-level decision processing
    - Conservative aggregation (any No Go = overall No Go)
    - Dynamic algorithm selection (simplified vs 3-sigma)
    - Complex threshold logic from SQL
    """
    
    def __init__(self, logger):
        """Initialize the AppError decision engine."""
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger or powertools_logger
        
    def make_decision(self, metrics_result=None, pipeline_parameters=None, **kwargs) -> Dict[str, Any]:
        """
        Calculate decision based on hierarchical metrics analysis.
        """
        if metrics_result is None:
            metrics_result = kwargs.get('metrics_result', {})
        if pipeline_parameters is None:
            pipeline_parameters = kwargs.get('pipeline_parameters', {})
        
        return self.calculate_hierarchical_decisions(metrics_result, pipeline_parameters)
    
    def calculate_hierarchical_decisions(self, metrics_result: Dict, 
                                        pipeline_parameters: Dict) -> Dict[str, Any]:
        """
        Calculate decisions for all hierarchy levels with conservative aggregation.
        """
        try:
            self.logger.info("[APP_ERROR_DECISION] Starting hierarchical decision analysis", extra={})
            
            # Load parameters from configuration
            params = self._load_parameters_from_config(pipeline_parameters)
            
            # Check metrics status
            if metrics_result.get("status") != "success":
                return self._create_no_decision_result(metrics_result)
            
            metrics_data = metrics_result.get("data", [])
            
            if not metrics_data:
                return self._create_no_data_result()
            
            # Determine decision mode
            decision_mode = self._determine_decision_mode(pipeline_parameters)
            
            # Check for hierarchical data
            has_hierarchical = any(
                metric.get('hierarchy_level', 0) > 0 
                for metric in metrics_data
            )
            
            if has_hierarchical:
                self.logger.info("[APP_ERROR_DECISION] Processing hierarchical decisions", extra={})
                decision_results, overall_decision = self._process_hierarchical_decisions(
                    metrics_data, decision_mode, params
                )
            else:
                # Flat processing
                decision_results, overall_decision = self._process_flat_decisions(
                    metrics_data, decision_mode, params
                )
            
            # Build final result
            total_markers = len(decision_results)
            no_go_markers = sum(1 for r in decision_results if r["decision"] == "No Go")
            
            self.logger.info(
                f"[APP_ERROR_DECISION] Overall: {overall_decision} "
                f"({no_go_markers}/{total_markers} No Go)"
            )
            
            # Structured decision summary for OTEL
            no_go_marker_list = [r.get("marker", r.get("metric_path", "unknown")) for r in decision_results if r["decision"] == "No Go"]
            self.logger.info(
                f"Decision Summary: {no_go_markers} No Go markers out of {total_markers} total",
                extra={
                    "total_markers": total_markers,
                    "no_go_count": no_go_markers,
                    "no_go_markers": no_go_marker_list[:5],
                    "final_decision": overall_decision,
                    "decision_mode": decision_mode,
                    "feature": "app_errors"
                }
            )
            
            result = {
                "decision": overall_decision,
                "parameters": {
                    "app_errors": {
                        "markers_analyzed": total_markers,
                        "no_go_markers": no_go_markers,
                        "marker_decisions": decision_results
                    }
                },
                "metadata": {
                    "analysis_type": "app_errors",
                    "decision_mode": decision_mode,
                    "has_hierarchical_structure": has_hierarchical,
                    "thresholds": {
                        "affected_count": params['affected_count_threshold'],
                        "percentage_increase": params['percentage_increase_threshold'],
                        "compare_metrics_min": params['compare_metrics_min_threshold']
                    }
                }
            }
            
            return result
            
        except Exception as e:
            self.logger.error(f"[APP_ERROR_DECISION] Error in analysis: {e}", extra={})
            return self._create_error_result(str(e))
    
    def _process_hierarchical_decisions(self, metrics_data: List[Dict],
                                       decision_mode: str,
                                       params: Dict) -> Tuple[List[Dict], str]:
        """
        Process decisions for hierarchical data with level-by-level analysis.
        
        Returns: (decision_results, overall_decision)
        """
        decision_results = []
        hierarchical_decisions = {}
        
        # Group metrics by hierarchy level
        levels = {}
        for metric in metrics_data:
            level = metric.get('hierarchy_level', 0)
            if level not in levels:
                levels[level] = []
            levels[level].append(metric)
        
        self.logger.info(f"[APP_ERROR_DECISION] Processing {len(levels)} hierarchy levels")
        
        # Process each level
        for level in sorted(levels.keys()):
            level_metrics = levels[level]
            
            for metric in level_metrics:
                # Calculate decision for this metric
                marker_decision = self._calculate_single_decision(
                    metric, decision_mode, params
                )
                
                # Store for aggregation
                metric_path = metric.get('metric_path', '')
                hierarchical_decisions[metric_path] = marker_decision
                
                decision_results.append(marker_decision)
        
        # Conservative aggregation: Any No Go = Overall No Go
        overall_decision = "Go"
        no_go_paths = []
        
        for path, decision_data in hierarchical_decisions.items():
            if decision_data["decision"] == "No Go":
                overall_decision = "No Go"
                no_go_paths.append(path)
                # Propagate No Go up the hierarchy
                self._propagate_no_go_up_hierarchy(path, hierarchical_decisions)
        
        if no_go_paths:
            self.logger.info(f"[APP_ERROR_DECISION] No Go paths: {no_go_paths}", extra={})
        
        return decision_results, overall_decision
    
    def _process_flat_decisions(self, metrics_data: List[Dict],
                               decision_mode: str,
                               params: Dict) -> Tuple[List[Dict], str]:
        """Process decisions for flat data."""
        decision_results = []
        overall_decision = "Go"
        
        for metric in metrics_data:
            marker_decision = self._calculate_single_decision(
                metric, decision_mode, params
            )
            decision_results.append(marker_decision)
            
            if marker_decision["decision"] == "No Go":
                overall_decision = "No Go"
        
        return decision_results, overall_decision
    
    def _calculate_single_decision(self, metric: Dict, decision_mode: str, 
                                  params: Dict) -> Dict:
        """
        Calculate decision for a single metric/marker.
        
        Implements the complex SQL logic:
        WHEN (compare_affected_count > 2)
            AND ((compare_metrics - base_metrics) / base_metrics * 100 > 30)
            AND (compare_metrics > 0.02)
        THEN 'No Go'
        """
        base_count = metric.get('base_affected_count', 0)
        compare_count = metric.get('compare_affected_count', 0)
        base_percentage = metric.get('base_metrics', 0)
        compare_percentage = metric.get('compare_metrics', 0)
        percentage_diff = metric.get('percentage_diff', 0)
        moving_average = metric.get('moving_average', 0)
        std_dev = metric.get('std_dev', 0)
        
        # Apply the complex SQL decision logic
        decision = self._apply_app_error_logic(
            compare_count, compare_percentage, percentage_diff, params
        )
        
        return {
            "metric_path": metric.get('metric_path', ''),
            "error_code": metric.get('error_code', ''),
            "hierarchy_level": metric.get('hierarchy_level', 0),
            "decision": decision,
            "base_device_count": base_count,
            "compare_device_count": compare_count,
            "base_percentage": round(base_percentage, 4),
            "compare_percentage": round(compare_percentage, 4),
            "percentage_diff": round(percentage_diff, 4),
            "moving_average": moving_average,
            "std_dev": std_dev,
            "difference": round(percentage_diff, 4),  # Add difference field for schema compliance
            "tickets": "n/a"  # Add tickets field for schema compliance
        }
    
    def _apply_app_error_logic(self, compare_count: int, compare_percentage: float,
                              percentage_diff: float, params: Dict) -> str:
        """
        Apply the app_error specific decision logic from SQL.
        
        SQL Logic:
        WHEN (compare_affected_count > 2)
            AND ((compare_metrics - base_metrics) / base_metrics * 100 > 30)
            AND (compare_metrics > 0.02)
        THEN 'No Go'
        ELSE 'Go'
        """
        # Extract thresholds
        affected_count_threshold = params.get('affected_count_threshold', 2)
        percentage_increase_threshold = params.get('percentage_increase_threshold', 30.0)
        compare_metrics_min_threshold = params.get('compare_metrics_min_threshold', 0.02)
        
        # Check all three conditions
        condition1 = compare_count > affected_count_threshold
        condition2 = percentage_diff > percentage_increase_threshold
        condition3 = compare_percentage > compare_metrics_min_threshold
        
        # All three conditions must be true for No Go
        if condition1 and condition2 and condition3:
            self.logger.debug(
                f"[APP_ERROR_DECISION] No Go: count={compare_count}>{affected_count_threshold}, "
                f"diff={percentage_diff:.2f}%>{percentage_increase_threshold}%, "
                f"compare={compare_percentage:.4f}>{compare_metrics_min_threshold}"
            )
            return "No Go"
        else:
            return "Go"
    
    def _propagate_no_go_up_hierarchy(self, metric_path: str, 
                                     hierarchical_decisions: Dict):
        """
        Propagate No Go decisions up the hierarchy tree.
        
        If a child path is No Go, parent paths should also be No Go.
        """
        path_parts = metric_path.split('/')
        
        # Build parent paths and mark them as No Go
        for i in range(1, len(path_parts)):
            parent_path = '/'.join(path_parts[:i])
            if parent_path in hierarchical_decisions:
                if hierarchical_decisions[parent_path]["decision"] != "No Go":
                    self.logger.debug(
                        f"[APP_ERROR_DECISION] Propagating No Go from {metric_path} to {parent_path}"
                    , extra={})
                    hierarchical_decisions[parent_path]["decision"] = "No Go"
    
    def _determine_decision_mode(self, pipeline_parameters: Dict) -> str:
        """Determine decision mode based on release type."""
        try:
            decision_modes = pipeline_parameters.get('decision_modes', {})
            vtc_entry = pipeline_parameters.get('vtc_entry', {})
            release_type = vtc_entry.get('release_type', 'post')
            
            mode_config = decision_modes.get(release_type, decision_modes.get('default', {}))
            return mode_config.get('algorithm', 'simplified')
            
        except Exception:
            return 'simplified'
    
    def _load_parameters_from_config(self, pipeline_parameters: Dict) -> Dict[str, Any]:
        """Load decision parameters from pipeline configuration."""
        config_params = pipeline_parameters.get('parameters', {})
        
        return {
            'affected_count_threshold': config_params.get('affected_count_threshold', 2),
            'percentage_increase_threshold': config_params.get('percentage_increase_threshold', 30.0),
            'compare_metrics_min_threshold': config_params.get('compare_metrics_min_threshold', 0.02),
            'ultra_low_threshold': config_params.get('ultra_low_threshold', 0.00021),
            'sigma_multiplier': config_params.get('sigma_multiplier', 3),
            'min_device_count': config_params.get('min_device_count', 10)
        }
    
    def _create_no_decision_result(self, metrics_result: Dict) -> Dict[str, Any]:
        """Create result when metrics calculation failed."""
        return {
            "decision": "No Decision",
            "parameters": {"app_errors": {"markers_analyzed": 0, "no_go_markers": 0}},
            "metadata": {
                "analysis_type": "app_errors",
                "error": metrics_result.get("message", "Metrics calculation failed")
            }
        }
    
    def _create_no_data_result(self) -> Dict[str, Any]:
        """Create result when no data available."""
        return {
            "decision": "No Data",
            "parameters": {"app_errors": {"markers_analyzed": 0, "no_go_markers": 0}},
            "metadata": {
                "analysis_type": "app_errors",
                "error": "No metrics data available"
            }
        }
    
    def _create_error_result(self, error_message: str) -> Dict[str, Any]:
        """Create result for error cases."""
        return {
            "decision": "Error",
            "parameters": {"app_errors": {"markers_analyzed": 0, "no_go_markers": 0}},
            "metadata": {
                "analysis_type": "app_errors",
                "error": error_message
            }
        }