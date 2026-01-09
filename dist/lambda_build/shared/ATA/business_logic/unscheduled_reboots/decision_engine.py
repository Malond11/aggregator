"""
Decision Engine for Unscheduled Reboots Feature

Implements dual-mode decision logic following all_issues_error_compare patterns.
Supports both simplified (pre-release) and 3-sigma (production) analysis.
"""

from typing import Dict, Any, Optional, List
import logging
import math
from ...observability.performance_profiler import profile_operation
from src.utils.logger import logger as powertools_logger, log_operation


class UnscheduledRebootsDecisionEngine:
    """
    Dual-mode decision engine supporting both simplified and 3-sigma analysis.
    Follows all_issues_error_compare architecture for SQL parity.
    """
    
    def __init__(self, logger=None):
        """
        Initialize decision engine.

        Args:
            logger: Logger instance (defaults to PowerTools logger for OTEL compatibility)
        """
        # Use PowerTools logger as default for OTEL compatibility (matching all_issues_error_compare)
        self.logger = logger or powertools_logger
        self.decision_mode = None
        
    @profile_operation("decision_calculation", metadata={"component": "unscheduled_reboots_decision"})
    def calculate_decision_for_all_markers(self, metrics_result: Dict, 
                                          pipeline_parameters: Dict) -> Dict:
        """
        Process all markers with dynamic mode selection.
        
        CRITICAL: Returns parameters as DICT format for storage_manager compatibility.
        The coordinator will convert to proper ATA schema structure.
        
        Modes:
        - simplified: Pure comparison for pre-releases
        - 3sigma: Statistical analysis for production
        
        Args:
            metrics_result: Result from metrics calculator
            pipeline_parameters: Pipeline configuration and VTC metadata
            
        Returns:
            Dict with decision, parameters (as dict), and metadata
        """
        # Determine decision mode
        self._select_decision_mode(pipeline_parameters)
        
        # Extract metrics data
        if metrics_result.get('status') != 'success':
            return self._create_error_response(metrics_result)
        
        metrics_data = metrics_result.get('data', [])
        
        # Process each marker
        parameters_dict = {}  # CRITICAL: Use dict format for storage_manager
        overall_decision = 'Go'
        no_go_markers = []
        
        for marker_data in metrics_data:
            marker = marker_data.get('marker')

            # ZERO-COUNT FILTERING: Skip markers where both base and compare counts are zero
            base_count = int(marker_data.get('base_count', 0))
            compare_count = int(marker_data.get('compare_count', 0))

            if base_count == 0 and compare_count == 0:
                self.logger.debug(f"Skipping marker '{marker}' - both base and compare counts are zero", extra={})
                continue  # Skip this marker entirely

            decision = self._calculate_marker_decision(marker_data, pipeline_parameters)

            if decision['decision'] == 'No Go':
                overall_decision = 'No Go'
                no_go_markers.append(marker)

            # Store in dict format matching ATA schema standard
            # Get percentile values from metrics_calculator for both base and compare
            # New field mappings:
            # base_count_by_occurance: from base metrics_25_percentile
            # compare_count_by_occurance: from compare metrics_25_percentile
            # base_reboot_perc_by_occurance: from base metrics_50_percentile
            # compare_reboot_perc_by_occurance: from compare metrics_50_percentile

            # Handle NaN and None values properly
            base_count_by_occurance = marker_data.get('base_count_by_occurance', 0)
            if base_count_by_occurance is None or math.isnan(base_count_by_occurance):
                base_count_by_occurance = 0

            compare_count_by_occurance = marker_data.get('compare_count_by_occurance', 0)
            if compare_count_by_occurance is None or math.isnan(compare_count_by_occurance):
                compare_count_by_occurance = 0

            base_reboot_perc_by_occurance = marker_data.get('base_reboot_perc_by_occurance', 0.0)
            if base_reboot_perc_by_occurance is None or math.isnan(base_reboot_perc_by_occurance):
                base_reboot_perc_by_occurance = 0.0

            compare_reboot_perc_by_occurance = marker_data.get('compare_reboot_perc_by_occurance', 0.0)
            if compare_reboot_perc_by_occurance is None or math.isnan(compare_reboot_perc_by_occurance):
                compare_reboot_perc_by_occurance = 0.0

            # Get statistical values
            moving_avg_value = marker_data.get('moving_avg', 0.0)
            std_dev_value = marker_data.get('std_dev', 0.0)
            r_freq_diff_value = marker_data.get('r_freq_diff', 0.0)

            parameters_dict[marker] = {
                'metrics': {
                    # Device counts with correct field names (ensure integers)
                    'base_device_count': base_count,
                    'compare_device_count': compare_count,
                    # Percentages - ensure 4 decimal places
                    'base_percentage': round(float(marker_data.get('base_percentage', 0.0)), 4),
                    'compare_percentage': round(float(marker_data.get('compare_percentage', 0.0)), 4),
                    'metrics_percentage': round(float(r_freq_diff_value), 4),  # This is the r_freq_diff
                    # Statistical fields with correct schema names - ensure 4 decimal places
                    'base_moving_average': round(float(moving_avg_value), 4),
                    'base_standard_deviation': round(float(std_dev_value), 4),
                    # API compatibility fields (duplicates with different names) - ensure 4 decimal places
                    'moving_average': round(float(moving_avg_value), 4),
                    'std_dev': round(float(std_dev_value), 4),
                    'difference': round(float(r_freq_diff_value), 4),  # Duplicate of metrics_percentage
                    # Decision and standard fields
                    'decision': decision['decision'],
                    'tickets': 'n/a',  # Standard field for all features
                    # New percentile fields with requested naming (both base and compare) - ensure 4 decimal places
                    'base_count_by_occurance': int(base_count_by_occurance),  # From base metrics_25_percentile
                    'compare_count_by_occurance': int(compare_count_by_occurance),  # From compare metrics_25_percentile
                    'base_reboot_perc_by_occurance': round(float(base_reboot_perc_by_occurance), 4),  # From base metrics_50_percentile
                    'compare_reboot_perc_by_occurance': round(float(compare_reboot_perc_by_occurance), 4),  # From compare metrics_50_percentile
                    'impact_score': 0.0  # DEFAULT TO 0.0 - Only all_issues_error_compare uses real scores
                }
                # Note: 'reasoning' is not included in the schema output
            }
        
        # Log decision summary with structured OTEL attributes (matching all_issues_error_compare pattern)
        if no_go_markers:
            self.logger.info(
                f"Decision Summary: {len(no_go_markers)} No Go markers out of {len(parameters_dict)} total",
                extra={
                    "total_markers": len(parameters_dict),
                    "no_go_count": len(no_go_markers),
                    "no_go_markers": no_go_markers[:5],  # First 5 markers for ES
                    "final_decision": overall_decision,
                    "decision_mode": self.decision_mode,
                    "feature": "unscheduled_reboots"
                }
            )
        else:
            self.logger.debug(
                f"Decision Summary: All {len(parameters_dict)} markers passed (Go)",
                extra={
                    "total_markers": len(parameters_dict),
                    "final_decision": overall_decision,
                    "decision_mode": self.decision_mode,
                    "feature": "unscheduled_reboots"
                }
            )
        
        return {
            'decision': overall_decision,
            'parameters': parameters_dict,  # CRITICAL: Must be dict for storage_manager
            'metadata': {
                'analysis_type': 'unscheduled_reboots',
                'decision_mode': self.decision_mode,
                'total_markers': len(parameters_dict),
                'no_go_markers': len(no_go_markers),
                'no_go_marker_list': no_go_markers,
                'base_affected_count': sum(m.get('base_count', 0) for m in metrics_data),
                'compare_affected_count': sum(m.get('compare_count', 0) for m in metrics_data),
                'base_total_marker_count': sum(m.get('base_total_marker_count', 0) for m in metrics_data),
                'compare_total_marker_count': sum(m.get('compare_total_marker_count', 0) for m in metrics_data)
            }
        }
    
    def _select_decision_mode(self, pipeline_parameters: Dict):
        """Select decision mode based on VTC metadata."""
        vtc_entry = pipeline_parameters.get('vtc_entry', {})
        decision_modes = pipeline_parameters.get('decision_modes', {})
        
        release_type = vtc_entry.get('release_type', 'post')
        
        if release_type in decision_modes:
            mode_config = decision_modes[release_type]
        else:
            mode_config = decision_modes.get('default', {})
        
        self.decision_mode = mode_config.get('algorithm', 'simplified')
        
        self.logger.debug(f"Selected decision mode: {self.decision_mode} for release_type: {release_type}", extra={})
    
    def _calculate_marker_decision(self, marker_data: Dict, parameters: Dict) -> Dict:
        """
        Calculate decision for a single marker.
        Routes to appropriate decision method based on mode.
        """
        return self.calculate_decision(
            marker=marker_data.get('marker'),
            marker_data=marker_data,
            pipeline_parameters=parameters
        )
    
    @profile_operation("decision_calculation_single", metadata={"component": "unscheduled_reboots_decision"})
    def calculate_decision(self, 
                          marker: str,
                          marker_data: Dict = None,
                          pipeline_parameters: Dict = None,
                          **kwargs) -> Dict[str, Any]:
        """
        Calculate decision using the appropriate mode (simplified or 3-sigma).
        
        Args:
            marker: Reboot marker being analyzed
            marker_data: Dictionary containing marker-specific metrics
            pipeline_parameters: Pipeline configuration parameters
            **kwargs: Additional parameters for compatibility
            
        Returns:
            Decision dictionary with decision and reasoning
        """
        # Route to appropriate decision logic based on mode
        if self.decision_mode == '3sigma':
            return self._calculate_3sigma_decision(
                marker=marker,
                marker_data=marker_data,
                pipeline_parameters=pipeline_parameters,
                **kwargs
            )
        else:
            # Default to simplified mode
            return self._calculate_simplified_decision(
                marker=marker,
                marker_data=marker_data,
                pipeline_parameters=pipeline_parameters,
                **kwargs
            )
    
    def _calculate_simplified_decision(self,
                                      marker: str,
                                      marker_data: Dict = None,
                                      pipeline_parameters: Dict = None,
                                      **kwargs) -> Dict[str, Any]:
        """
        Calculate decision using simplified comparison logic.
        ONLY Decision Rule: if compare% <= base% → Go, else → No Go
        Used for pre-release analysis.
        """
        # Extract data
        if not marker_data:
            self.logger.warning(f"No data found for {marker} - defaulting to Go", extra={})
            return {'decision': 'Go', 'reasoning': 'No data available'}
        
        base_pct = marker_data.get('base_percentage', 0)
        compare_pct = marker_data.get('compare_percentage', 0)
        
        # Get thresholds
        config_params = pipeline_parameters.get('parameters', {}) if pipeline_parameters else {}
        ultra_low = config_params.get('ultra_low_threshold', 0.00021)

        # HIGHEST PRIORITY: Negligible threshold check
        if compare_pct < 0.05:
            return {
                'decision': 'Go',
                'reasoning': f'Negligible rate: {compare_pct:.6f}% < 0.05%'
            }

        # Rule 1: Ultra-low threshold
        if compare_pct < ultra_low:
            return {
                'decision': 'Go',
                'reasoning': f'Ultra-low compare percentage: {compare_pct:.6f}%'
            }
        
        # Rule 2: Simple comparison
        if compare_pct <= base_pct:
            return {
                'decision': 'Go',
                'reasoning': f'Compare ({compare_pct:.2f}%) <= Base ({base_pct:.2f}%)'
            }
        else:
            return {
                'decision': 'No Go',
                'reasoning': f'Compare ({compare_pct:.2f}%) > Base ({base_pct:.2f}%)'
            }
    
    def _calculate_3sigma_decision(self,
                                  marker: str,
                                  marker_data: Dict = None,
                                  pipeline_parameters: Dict = None,
                                  **kwargs) -> Dict[str, Any]:
        """
        Calculate decision using 3-sigma statistical approach.
        Complex rules from SQL for production release analysis.
        """
        # Validate data
        if not marker_data:
            self.logger.warning(f"No data found for {marker} - defaulting to Go", extra={})
            return {'decision': 'Go', 'reasoning': 'No data available'}
        
        # Extract values
        compare_pct = marker_data.get('compare_percentage', 0)
        base_pct = marker_data.get('base_percentage', 0)
        base_count = marker_data.get('base_count', 0)
        moving_avg = marker_data.get('moving_avg', 0)
        std_dev = marker_data.get('std_dev', 0)
        r_freq_diff = marker_data.get('r_freq_diff', 0)
        comparison_type = marker_data.get('comparison_type', 'Date Wise Comparison')
        
        # Load thresholds from configuration
        config_params = pipeline_parameters.get('parameters', {}) if pipeline_parameters else {}
        ultra_low = config_params.get('ultra_low_threshold', 0.00021)
        date_wise_min = config_params.get('date_wise_min_threshold', 0.05)
        percentage_diff_threshold = config_params.get('percentage_diff_threshold', 100)
        non_date_wise_diff = config_params.get('non_date_wise_diff_threshold', 2)
        sigma_multiplier = config_params.get('sigma_multiplier', 3)
        
        # Apply decision rules in order (matching SQL logic)

        # HIGHEST PRIORITY: Negligible threshold check
        if compare_pct < 0.05:
            return {
                'decision': 'Go',
                'reasoning': f'Negligible rate: {compare_pct:.6f}% < 0.05%'
            }

        # Rule 1: Base affected count = 0
        if base_count == 0 and compare_pct > 0:
            return {
                'decision': 'No Go',
                'reasoning': 'Base has no reboots but compare does (unreliable baseline)'
            }
        
        # Rule 2: Ultra-low threshold
        if compare_pct < ultra_low:
            return {
                'decision': 'Go',
                'reasoning': f'Ultra-low compare percentage: {compare_pct:.6f}%'
            }
        
        # Calculate 3-sigma threshold
        three_sigma_threshold = (sigma_multiplier * std_dev) + moving_avg
        
        # Rule 3: Date Wise Comparison (from SQL)
        if comparison_type == 'Date Wise Comparison':
            if (three_sigma_threshold < compare_pct and
                r_freq_diff > percentage_diff_threshold and
                compare_pct > date_wise_min):
                return {
                    'decision': 'No Go',
                    'reasoning': (
                        f'Date Wise: Exceeds 3-sigma ({three_sigma_threshold:.2f}%), '
                        f'R.Freq.Diff ({r_freq_diff:.1f}%) > {percentage_diff_threshold}%, '
                        f'Compare ({compare_pct:.2f}%) > {date_wise_min}%'
                    )
                }
        
        # Rule 4: Non-Date Wise Comparison (from SQL)
        if comparison_type != 'Date Wise Comparison':
            absolute_diff = compare_pct - moving_avg
            if (absolute_diff > non_date_wise_diff and
                three_sigma_threshold < compare_pct):
                return {
                    'decision': 'No Go',
                    'reasoning': (
                        f'Non-Date Wise: Absolute diff ({absolute_diff:.2f}) > {non_date_wise_diff}, '
                        f'Exceeds 3-sigma ({three_sigma_threshold:.2f}%)'
                    )
                }
        
        # Additional post-processing rules (similar to all_issues_error_compare)
        
        # Rule 5: Low R.Freq.Diff
        if r_freq_diff < 5:
            return {
                'decision': 'Go',
                'reasoning': f'Low relative difference: {r_freq_diff:.2f}%'
            }
        
        # Rule 6: Low compare percentage
        if compare_pct < 10:
            return {
                'decision': 'Go',
                'reasoning': f'Low compare percentage: {compare_pct:.2f}%'
            }
        
        # Rule 7: Both versions above threshold
        if base_pct > three_sigma_threshold and compare_pct > three_sigma_threshold:
            return {
                'decision': 'Go',
                'reasoning': 'Both versions exceed threshold (consistent behavior)'
            }
        
        # Default: Go
        return {
            'decision': 'Go',
            'reasoning': 'Within acceptable thresholds'
        }
    
    def _explain_simplified_decision(self, marker: str, decision: str, metrics: Dict) -> str:
        """
        Explain simplified decision logic.
        
        Args:
            marker: Reboot marker being analyzed
            decision: Decision made (Go/No Go)
            metrics: Metrics data for the marker
            
        Returns:
            Explanation string
        """
        base_pct = metrics.get('base_percentage', 0)
        compare_pct = metrics.get('compare_percentage', 0)
        
        # Calculate R.Freq.Diff for reporting
        if base_pct > 0:
            r_freq_diff = ((compare_pct - base_pct) / base_pct) * 100
        else:
            r_freq_diff = 0.0
        
        explanation = f"Simplified Decision for {marker}: {decision.upper()}\n"
        explanation += f"  Base Performance: {base_pct:.4f}%\n"
        explanation += f"  Compare Performance: {compare_pct:.4f}%\n"
        explanation += f"  R.Freq.Diff: {r_freq_diff:.4f}%\n"
        
        # Explain decision rule
        explanation += f"  Decisive Rule: simple_comparison\n"
        if decision.lower() == "go":
            explanation += f"  Reasoning: Compare ({compare_pct:.4f}%) <= Base ({base_pct:.4f}%)"
        else:
            explanation += f"  Reasoning: Compare ({compare_pct:.4f}%) > Base ({base_pct:.4f}%)"
        
        explanation += f"\n  Note: R.Freq.Diff ({r_freq_diff:.4f}%) calculated for reporting only"
        
        return explanation
    
    def _explain_3sigma_decision(self, marker: str, decision: str, metrics: Dict) -> str:
        """
        Explain 3-sigma decision logic.
        
        Args:
            marker: Reboot marker being analyzed
            decision: Decision made (Go/No Go)
            metrics: Metrics data for the marker
            
        Returns:
            Explanation string
        """
        base_pct = metrics.get('base_percentage', 0)
        compare_pct = metrics.get('compare_percentage', 0)
        moving_avg = metrics.get('moving_avg', 0)
        std_dev = metrics.get('std_dev', 0)
        
        # Calculate threshold and R.Freq.Diff
        threshold = (3.0 * std_dev) + moving_avg
        if base_pct > 0:
            r_freq_diff = ((compare_pct - base_pct) / base_pct) * 100
        else:
            r_freq_diff = 0.0
        
        explanation = f"3-Sigma Decision for {marker}: {decision.upper()}\n"
        explanation += f"  3-Sigma Threshold: {threshold:.4f}%\n"
        explanation += f"  Base Current Performance: {base_pct:.4f}%\n"
        explanation += f"  Compare Version Performance: {compare_pct:.4f}%\n"
        explanation += f"  R.Freq.Diff: {r_freq_diff:.4f}%\n"
        
        # SQL-compliant decision explanation
        sql_conditions_met = (
            threshold < compare_pct and
            abs(r_freq_diff) > 100.0 and
            compare_pct > 0.05
        )
        
        if sql_conditions_met:
            explanation += f"  Decisive Rule: sql_datewise_all_conditions_met\n"
            explanation += f"  Reasoning: ALL conditions met - 3-sigma breached ({threshold:.4f}% < {compare_pct:.4f}%), "
            explanation += f"R.Freq.Diff > 100% ({r_freq_diff:.4f}%), compare > 0.05% ({compare_pct:.4f}%)"
        else:
            explanation += f"  Decisive Rule: sql_datewise_conditions_not_met\n"
            missing_conditions = []
            if not (threshold < compare_pct):
                missing_conditions.append(f"3-sigma not breached ({threshold:.4f}% >= {compare_pct:.4f}%)")
            if not (abs(r_freq_diff) > 100.0):
                missing_conditions.append(f"R.Freq.Diff <= 100% ({r_freq_diff:.4f}%)")
            if not (compare_pct > 0.05):
                missing_conditions.append(f"compare <= 0.05% ({compare_pct:.4f}%)")
            explanation += f"  Reasoning: Missing conditions: {', '.join(missing_conditions)}"
        
        return explanation
    
    def _create_error_response(self, metrics_result: Dict) -> Dict:
        """
        Create error response with proper format.
        CRITICAL: Must return empty dict for parameters, not empty list.
        """
        return {
            'decision': 'No Data',
            'parameters': {},  # CRITICAL: Empty dict, not empty list
            'metadata': {
                'analysis_type': 'unscheduled_reboots',
                'decision_mode': self.decision_mode or 'unknown',
                'message': metrics_result.get('message', 'No data available'),
                'status': metrics_result.get('status', 'error')
            }
        }