"""
Web Config Decision Engine

Applies complex decision rules for web configuration failure analysis to determine
Go/No-Go deployment recommendations based on statistical thresholds and business rules.
"""

from typing import Dict, List, Any, Optional, Tuple
import statistics
import json
import ast

from shared.ATA.business_logic.base import BaseDecisionEngine
from src.utils.logger import logger as powertools_logger, log_operation


class WebConfigDecisionEngine(BaseDecisionEngine):
    """
    Decision engine for web configuration failure analysis.
    
    This engine implements complex decision rules based on:
    - Base affected count thresholds
    - Statistical analysis (moving averages, standard deviations)
    - Comparison type handling (Date Wise vs Version Wise)
    - Multiple threshold conditions for different scenarios
    """
    
    def __init__(self, logger):
        """
        Initialize the Web Config decision engine.
        
        Args:
            logger: Structured logger instance
        """
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger

    def _extract_path_parts(self, metric: Dict[str, Any]) -> List[str]:
        """Extract path parts, preferring metric_path_components over naive split."""
        raw_value = metric.get('metric_path_components')
        if raw_value is not None:
            if isinstance(raw_value, (list, tuple)):
                source = raw_value
            elif isinstance(raw_value, str):
                stripped = raw_value.strip()
                if stripped:
                    try:
                        parsed = json.loads(stripped)
                    except json.JSONDecodeError:
                        try:
                            parsed = ast.literal_eval(stripped)
                        except Exception:
                            parsed = None
                    if isinstance(parsed, (list, tuple)):
                        source = parsed
                    else:
                        source = None
                else:
                    source = None
            else:
                source = None
            if source:
                tokens = [str(v).strip() for v in source if v is not None and str(v).strip()]
                if tokens:
                    return tokens

        metric_path = metric.get('metric_path', '')
        if isinstance(metric_path, str) and metric_path:
            return [p.strip() for p in metric_path.split('/') if p.strip()]
        return []

    def make_decision(self, metrics_result=None, pipeline_parameters=None, **kwargs) -> Dict[str, Any]:
        """
        Calculate decision based on web config metrics analysis.
        
        Args:
            metrics_result: Result from WebConfigMetricsCalculator
            pipeline_parameters: Pipeline configuration and VTC data
            **kwargs: Additional parameters for compatibility
            
        Returns:
            Decision result dictionary
        """
        # Handle both bundled and individual parameter patterns
        if metrics_result is None:
            metrics_result = kwargs.get('metrics_result', {})
        if pipeline_parameters is None:
            pipeline_parameters = kwargs.get('pipeline_parameters', {})
        
        return self.calculate_decision_for_all_markers(metrics_result, pipeline_parameters)
    
    def _load_parameters_from_config(self, pipeline_parameters: Dict) -> Dict[str, Any]:
        """
        Load decision parameters from pipeline configuration.
        
        Args:
            pipeline_parameters: Pipeline configuration containing parameters
            
        Returns:
            Dictionary of loaded parameters from configuration
        """
        config_params = pipeline_parameters.get('parameters', {})
        
        # Load parameters from config (no fallbacks - configuration is required)
        params = {
            'ultra_low_threshold': config_params['ultra_low_threshold'],
            'date_wise_min_threshold': config_params['date_wise_min_threshold'],
            'percentage_diff_threshold': config_params['percentage_diff_threshold'],
            'non_date_wise_diff_threshold': config_params['non_date_wise_diff_threshold'],
            'sigma_multiplier': config_params['sigma_multiplier'],
            'min_device_count': config_params['min_device_count']
        }
        
        # Log parameter sources for transparency
        if hasattr(self.logger, 'debug'):
            self.logger.debug(f"Loaded decision parameters: {params}", extra={})
        
        if hasattr(self.logger, 'info'):
            self.logger.info(f"Using configuration-driven parameters from web_config.json", extra={})
        
        return params
    
    def calculate_decision_for_all_markers(self, metrics_result: Dict, pipeline_parameters: Dict) -> Dict[str, Any]:
        """
        Calculate decisions for all web config markers and error codes.
        
        Args:
            metrics_result: Result from metrics calculator
            pipeline_parameters: Pipeline configuration and VTC data
            
        Returns:
            Dictionary with decision results and metadata
        """
        try:
            self.logger.info("Starting web config decision analysis", extra={})
            
            # Load parameters from configuration
            params = self._load_parameters_from_config(pipeline_parameters)
            
            # Check metrics status
            metrics_status = metrics_result.get("status", "")
            if metrics_status != "success":
                return {
                    "decision": "No Decision",
                    "parameters": {
                        "web_config": {
                            "status": metrics_status,
                            "message": metrics_result.get("message", "Unknown error")
                        }
                    }
                }
            
            metrics_data = metrics_result.get("data", [])
            
            if not metrics_data:
                return {
                    "decision": "No Decision",
                    "parameters": {
                        "web_config": {
                            "status": "no_data",
                            "message": "No metrics data available for decision"
                        }
                    }
                }
            
            # Determine decision mode for dynamic algorithm selection
            decision_mode = self._determine_decision_mode(pipeline_parameters)
            
            # Check if data contains hierarchical information
            has_hierarchical = any(metric.get('metric_path') and metric.get('hierarchy_level', 0) > 0 
                                 for metric in metrics_data)
            
            if has_hierarchical:
                self.logger.info("Processing hierarchical web config decisions", extra={})
                # Process hierarchical decisions
                decision_results, overall_decision = self._process_hierarchical_decisions(
                    metrics_data, decision_mode, params
                )
            else:
                # Process flat decisions (existing logic)
                decision_results = []
                overall_decision = "Go"  # Default to Go
                
                for metric in metrics_data:
                    marker_decision = self._calculate_marker_decision(metric, decision_mode, params)
                    decision_results.append(marker_decision)
                    
                    # Overall decision is No Go if any marker is No Go
                    if marker_decision["decision"] == "No Go":
                        overall_decision = "No Go"
            
            # Aggregate results
            total_markers = len(decision_results)
            no_go_markers = sum(1 for result in decision_results if result["decision"] == "No Go")
            no_go_marker_list = [r.get("marker", r.get("metric_path", "unknown")) for r in decision_results if r["decision"] == "No Go"]
            
            # Log summary with structured data
            self.logger.info(
                f"Decision Summary: {no_go_markers} No Go markers out of {total_markers} total",
                extra={
                    "total_markers": total_markers,
                    "no_go_count": no_go_markers,
                    "no_go_markers": no_go_marker_list[:5],
                    "final_decision": overall_decision,
                    "decision_mode": getattr(self, 'decision_mode', decision_mode),
                    "feature": "web_config"
                }
            )
            
            # Build final result
            result = {
                "decision": overall_decision,
                "parameters": {
                    "web_config": {
                        "markers_analyzed": total_markers,
                        "no_go_markers": no_go_markers,
                        "marker_decisions": decision_results
                    }
                }
            }
            
            return result
            
        except Exception as e:
            self.logger.error(f"Error in web config decision analysis: {str(e)}")
            return {
                "decision": "No Decision",
                "parameters": {
                    "web_config": {
                        "status": "error",
                        "message": f"Decision analysis failed: {str(e)}"
                    }
                }
            }
    
    def _determine_decision_mode(self, pipeline_parameters: Dict) -> str:
        """
        Determine the decision mode based on VTC metadata and configuration.
        
        Args:
            pipeline_parameters: Pipeline configuration and VTC data
            
        Returns:
            Decision mode ('simplified' or '3sigma')
        """
        try:
            # Check for decision modes configuration
            decision_modes = pipeline_parameters.get('decision_modes', {})
            
            if decision_modes:
                # Get VTC entry and release type
                vtc_entry = pipeline_parameters.get('vtc_entry', {})
                release_type = vtc_entry.get('release_type', 'post')
                
                if hasattr(self.logger, 'debug'):
                    self.logger.debug(f"VTC release_type: {release_type}", extra={})
                
                # Determine algorithm based on release type
                if release_type in decision_modes:
                    mode_config = decision_modes[release_type]
                    algorithm = mode_config.get('algorithm', 'simplified')
                    if hasattr(self.logger, 'debug'):
                        self.logger.debug(f"Selected algorithm: {algorithm} for release_type: {release_type}", extra={})
                    return algorithm
                else:
                    # Use default mode
                    default_config = decision_modes.get('default', {})
                    algorithm = default_config.get('algorithm', 'simplified')
                    if hasattr(self.logger, 'debug'):
                        self.logger.debug(f"Using default algorithm: {algorithm}", extra={})
                    return algorithm
            
            # Default to simplified mode
            if hasattr(self.logger, 'debug'):
                self.logger.debug("No decision modes configuration found, using simplified mode", extra={})
            return 'simplified'
            
        except Exception as e:
            if hasattr(self.logger, 'error'):
                self.logger.error(f"Error determining decision mode: {str(e)}")
            return 'simplified'
    
    def _process_hierarchical_decisions(self, metrics_data: List[Dict], decision_mode: str, 
                                      params: Dict[str, Any]) -> Tuple[List[Dict], str]:
        """
        Process decisions for hierarchical web config metrics.
        
        Args:
            metrics_data: List of metrics with hierarchical information
            decision_mode: Decision algorithm mode
            params: Configuration parameters
            
        Returns:
            Tuple of (decision_results, overall_decision)
        """
        try:
            # Group metrics by root parameter (level 0)
            root_groups = {}
            
            for metric in metrics_data:
                metric_path = metric.get('metric_path', '')
                hierarchy_level = metric.get('hierarchy_level', 0)
                
                # Extract root from metric path (using components when available)
                path_parts = self._extract_path_parts(metric)
                root = path_parts[0] if path_parts else 'unknown'
                
                if root not in root_groups:
                    root_groups[root] = {
                        'root': None,
                        'children': []
                    }
                
                if hierarchy_level == 0:
                    root_groups[root]['root'] = metric
                else:
                    root_groups[root]['children'].append(metric)
            
            # Process each root group
            decision_results = []
            overall_decision = "Go"
            
            for root_name, group in root_groups.items():
                # Process root decision
                if group['root']:
                    root_decision = self._calculate_marker_decision(group['root'], decision_mode, params)
                    root_decision['metric_path'] = group['root'].get('metric_path', '')
                    root_decision['hierarchy_level'] = 0
                    root_decision['metric_level'] = 0  # For workflow coordinator
                    # Propagate metric_path_components for hierarchical reconstruction
                    if 'metric_path_components' in group['root']:
                        root_decision['metric_path_components'] = group['root']['metric_path_components']
                    decision_results.append(root_decision)
                    
                    if root_decision["decision"] == "No Go":
                        overall_decision = "No Go"
                
                # Process children
                for child in group['children']:
                    child_decision = self._calculate_marker_decision(child, decision_mode, params)
                    child_decision['metric_path'] = child.get('metric_path', '')
                    child_decision['hierarchy_level'] = child.get('hierarchy_level', 1)
                    child_decision['metric_level'] = child.get('hierarchy_level', 1)  # For workflow coordinator
                    # Propagate metric_path_components for hierarchical reconstruction
                    if 'metric_path_components' in child:
                        child_decision['metric_path_components'] = child['metric_path_components']
                    decision_results.append(child_decision)
                    
                    # Conservative aggregation: any No Go at any level → overall No Go
                    if child_decision["decision"] == "No Go":
                        overall_decision = "No Go"
            
            self.logger.info(f"Processed {len(decision_results)} hierarchical decisions")
            return decision_results, overall_decision
            
        except Exception as e:
            self.logger.error(f"Error processing hierarchical decisions: {str(e)}")
            # Return safe defaults on error
            return [], "No Go"
    
    def _calculate_marker_decision(self, metric: Dict, decision_mode: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Calculate decision for a single marker/error_code combination.
        
        Args:
            metric: Metric data for the marker
            decision_mode: Decision algorithm mode
            params: Configuration parameters for thresholds
            
        Returns:
            Decision result for this marker
        """
        try:
            marker = metric.get('marker', '')
            error_code = metric.get('error_code', '')
            
            parameter_value = metric.get('parameter')
            if parameter_value in (None, ''):
                path_parts = self._extract_path_parts(metric)
                if path_parts:
                    token = path_parts[-1].strip()
                    if token:
                        parameter_value = int(token) if token.isdigit() else token
            if parameter_value in (None, ''):
                parameter_value = marker

            # Extract key metrics
            base_affected_count = metric.get('base_affected_count', 0)
            compare_metrics = metric.get('compare_metrics', 0)
            base_metrics = metric.get('base_metrics', 0)
            percentage_diff = metric.get('percentage_diff', 0)
            moving_average = metric.get('moving_average', 0)
            std_dev = metric.get('std_dev', 0)
            comparison_type = metric.get('comparison_type', 'Version Wise Comparison')
            
            # Apply decision algorithm based on mode
            if decision_mode == 'simplified':
                decision = self._apply_simplified_decision_logic(
                    base_affected_count, compare_metrics, base_metrics, params
                )
            else:  # 3sigma mode
                decision = self._apply_3sigma_decision_logic(
                    base_affected_count, compare_metrics, base_metrics, percentage_diff,
                    moving_average, std_dev, comparison_type, params
                )
            
            base_total_reported = metric.get('base_total_reported', metric.get('base_version_total_devices', 0))
            compare_total_reported = metric.get('compare_total_reported', metric.get('compare_version_total_devices', 0))

            # Map to schema-compliant field names
            decision_result = {
                "marker": marker,
                "parameter": parameter_value,
                "error_code": error_code,
                "decision": decision,
                # Schema-compliant metric fields
                "base_device_count": base_affected_count,
                "compare_device_count": metric.get('compare_affected_count', 0),
                "base_total_reported": base_total_reported,
                "compare_total_reported": compare_total_reported,
                "base_percentage": round(base_metrics, 4),
                "compare_percentage": round(compare_metrics, 4),
                "metrics_percentage": round(percentage_diff, 4),
                "base_moving_average": round(moving_average, 4),
                "base_standard_deviation": round(std_dev, 4),
                "tickets": "n/a",
                # API compatibility fields (required for proper display)
                "moving_average": round(moving_average, 4),
                "std_dev": round(std_dev, 4),
                "difference": round(percentage_diff, 4)
            }
            
            # Include metric_path if available (for hierarchical data)
            if 'metric_path' in metric:
                decision_result['metric_path'] = metric['metric_path']
            else:
                # For flat data, construct metric_path from marker and error_code
                if error_code:
                    decision_result['metric_path'] = f"{marker}/{error_code}"
                else:
                    decision_result['metric_path'] = marker
            
            # CRITICAL: Propagate metric_path_components to preserve slash-containing parameter names
            if 'metric_path_components' in metric:
                decision_result['metric_path_components'] = metric['metric_path_components']
            
            # Include hierarchy_level if available (also as metric_level for compatibility)
            if 'hierarchy_level' in metric:
                decision_result['hierarchy_level'] = metric['hierarchy_level']
                decision_result['metric_level'] = metric['hierarchy_level']  # For workflow coordinator
            
            self.logger.debug(f"Marker {marker}/{error_code} decision: {decision}", extra={})
            return decision_result
            
        except Exception as e:
            self.logger.error(f"Error calculating marker decision: {str(e)}")
            return {
                "marker": metric.get('marker', ''),
                "error_code": metric.get('error_code', ''),
                "decision": "No Go",
                "error": str(e)
            }
    
    def _apply_simplified_decision_logic(self, base_affected_count: int, compare_metrics: float,
                                       base_metrics: float, params: Dict[str, Any]) -> str:
        """
        Apply simplified decision logic for pre-releases.

        Args:
            base_affected_count: Base version affected device count
            compare_metrics: Compare version metrics percentage
            base_metrics: Base version metrics percentage
            params: Configuration parameters for thresholds

        Returns:
            Decision string ('Go' or 'No Go')
        """
        try:
            # HIGHEST PRIORITY: Negligible threshold check
            if compare_metrics < 0.05:
                self.logger.debug(f"Simplified decision: Go (negligible rate {compare_metrics:.6f}% < 0.05%)")
                return "Go"

            # Rule 1: No Go if base affected count is zero
            if base_affected_count == 0:
                self.logger.debug("Simplified decision: No Go (base_affected_count = 0)", extra={})
                return "No Go"
            
            # Rule 2: Go if compare metrics is extremely low
            ultra_low_threshold = params['ultra_low_threshold']
            if compare_metrics < ultra_low_threshold:
                self.logger.debug(f"Simplified decision: Go (compare_metrics {compare_metrics} < {ultra_low_threshold})")
                return "Go"
            
            # Rule 3: Simple comparison - Go if compare <= base
            if compare_metrics <= base_metrics:
                self.logger.debug(f"Simplified decision: Go (compare_metrics {compare_metrics} <= base_metrics {base_metrics})")
                return "Go"
            else:
                self.logger.debug(f"Simplified decision: No Go (compare_metrics {compare_metrics} > base_metrics {base_metrics})")
                return "No Go"
            
        except Exception as e:
            self.logger.error(f"Error in simplified decision logic: {str(e)}")
            return "No Go"
    
    def _apply_3sigma_decision_logic(self, base_affected_count: int, compare_metrics: float,
                                   base_metrics: float, percentage_diff: float,
                                   moving_average: float, std_dev: float,
                                   comparison_type: str, params: Dict[str, Any]) -> str:
        """
        Apply 3-sigma statistical decision logic for production releases.

        Args:
            base_affected_count: Base version affected device count
            compare_metrics: Compare version metrics percentage
            base_metrics: Base version metrics percentage
            percentage_diff: Percentage difference between versions
            moving_average: Historical moving average
            std_dev: Historical standard deviation
            comparison_type: Type of comparison (Date Wise or Version Wise)
            params: Configuration parameters for thresholds

        Returns:
            Decision string ('Go' or 'No Go')
        """
        try:
            # HIGHEST PRIORITY: Negligible threshold check
            if compare_metrics < 0.05:
                self.logger.debug(f"3-sigma decision: Go (negligible rate {compare_metrics:.6f}% < 0.05%)")
                return "Go"

            # Rule 1: No Go if base affected count is zero
            if base_affected_count == 0:
                self.logger.debug("3-sigma decision: No Go (base_affected_count = 0)", extra={})
                return "No Go"
            
            # Rule 2: Go if compare metrics is extremely low
            ultra_low_threshold = params['ultra_low_threshold']
            if compare_metrics < ultra_low_threshold:
                self.logger.debug(f"3-sigma decision: Go (compare_metrics {compare_metrics} < {ultra_low_threshold})")
                return "Go"
            
            # Calculate 3-sigma threshold
            sigma_multiplier = params['sigma_multiplier']
            sigma_threshold = (sigma_multiplier * std_dev) + moving_average
            
            # Rule 3: Date Wise Comparison logic
            if comparison_type == 'Date Wise Comparison':
                percentage_diff_threshold = params['percentage_diff_threshold']
                date_wise_min_threshold = params['date_wise_min_threshold']
                
                if (sigma_threshold < compare_metrics and 
                    percentage_diff > percentage_diff_threshold and 
                    compare_metrics > date_wise_min_threshold):
                    
                    self.logger.debug(f"3-sigma decision: No Go (Date Wise - sigma_threshold {sigma_threshold} < compare_metrics {compare_metrics}, percentage_diff {percentage_diff} > {percentage_diff_threshold}, compare_metrics {compare_metrics} > {date_wise_min_threshold})")
                    return "No Go"
            
            # Rule 4: Non-Date Wise Comparison logic
            else:
                non_date_wise_diff_threshold = params['non_date_wise_diff_threshold']
                
                if ((compare_metrics - moving_average) > non_date_wise_diff_threshold and
                    sigma_threshold < compare_metrics):
                    
                    self.logger.debug(f"3-sigma decision: No Go (Non-Date Wise - diff {compare_metrics - moving_average} > {non_date_wise_diff_threshold}, sigma_threshold {sigma_threshold} < compare_metrics {compare_metrics})")
                    return "No Go"
            
            # Rule 5: Default to Go if no No Go conditions are met
            self.logger.debug("3-sigma decision: Go (no No Go conditions met)", extra={})
            return "Go"
            
        except Exception as e:
            self.logger.error(f"Error in 3-sigma decision logic: {str(e)}")
            return "No Go"