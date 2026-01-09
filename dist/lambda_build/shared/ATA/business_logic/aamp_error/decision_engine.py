"""
AAMP Error Decision Engine

Implements dual-mode decision logic for AAMP error analysis with a unique 30% threshold.
Follows all_issues_error_compare architecture for SQL parity.

Key Features:
- 30% relative change threshold (NOT the standard 5%)
- Dual-mode support (simplified and 3sigma)
- SQL parity with AAMP error query
- Flat parameters output structure
- Impact score placeholder for future enhancement
"""

from typing import Dict, Any, Optional
import logging

from src.utils.logger import logger as powertools_logger, log_operation
from ...observability.performance_profiler import profile_operation


class AAMPErrorDecisionEngine:
    """
    Dual-mode decision engine for AAMP errors with 30% threshold.
    
    CRITICAL: Uses 30% threshold for relative percentage change,
    not the standard 5% used by most other features.
    """
    
    # AAMP-specific threshold
    AAMP_THRESHOLD = 30.0  # Percentage relative change threshold
    
    def __init__(self, logger: Optional[logging.Logger] = None) -> None:
        """
        Initialize AAMPErrorDecisionEngine.
        
        Args:
            logger: Logger instance for decision logging
        """
        self.logger = logger or powertools_logger
        self.decision_mode = None  # Will be set dynamically based on VTC data
    
    @profile_operation("aamp_error_decision", metadata={"component": "decision_engine"})
    def calculate_decision_for_all_markers(self, 
                                          metrics_result: Dict[str, Any], 
                                          pipeline_parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process all markers with dynamic mode selection.
        
        Applies the 30% threshold rule from SQL:
        CASE WHEN (percentage_diff < 30) THEN 'Go' ELSE 'No Go' END
        
        Args:
            metrics_result: Output from MetricsCalculator.calculate_metrics
            pipeline_parameters: Configuration parameters from JSON config
            
        Returns:
            Dict with structure matching ATAResultSchema
        """
        
        # Determine decision mode based on VTC data and configuration
        vtc_entry = pipeline_parameters.get("vtc_entry", {})
        decision_modes = pipeline_parameters.get("decision_modes", {})
        decision_mode_field = pipeline_parameters.get("decision_mode_field", "release_type")
        
        # Extract the field value that determines the decision mode
        field_value = vtc_entry.get(decision_mode_field, "").lower() if vtc_entry else ""
        
        # Handle decision mode configuration
        mode_config = None
        if field_value and field_value in decision_modes:
            mode_config = decision_modes.get(field_value)
        else:
            mode_config = decision_modes.get("default", decision_modes.get("post", {}))
        
        # Extract algorithm from configuration
        if isinstance(mode_config, dict):
            self.decision_mode = mode_config.get("algorithm", "simplified")
        else:
            self.decision_mode = mode_config or "simplified"
        
        self.logger.debug(
            f"AAMP Error decision mode: {self.decision_mode} "
            f"(release_type={field_value}, threshold={self.AAMP_THRESHOLD}%)"
        )
        
        # Extract threshold from parameters (allow override, but default to 30%)
        threshold = pipeline_parameters.get("percentage_threshold", self.AAMP_THRESHOLD)
        
        # Validate metrics result
        if metrics_result.get('status') != 'success':
            return self._create_error_response(metrics_result)
        
        # Extract metrics data
        metrics_data = metrics_result.get('data', [])
        
        if not metrics_data:
            self.logger.warning("No metrics data to process", extra={})
            return {
                'decision': 'No Data',
                'parameters': {},  # Empty dict for consistency
                'metadata': {
                    'analysis_type': 'aamp_error',
                    'decision_mode': self.decision_mode,
                    'threshold': threshold,
                    'message': 'No error markers found'
                }
            }
        
        # Process each marker
        results = []
        overall_decision = 'Go'
        no_go_count = 0
        
        for marker_data in metrics_data:
            decision = self._calculate_marker_decision(marker_data, threshold)
            
            if decision['decision'] == 'No Go':
                overall_decision = 'No Go'
                no_go_count += 1
            
            # Format for output (flat structure)
            result = {
                'marker': marker_data.get('marker'),
                'metrics': {
                    # Device counts (from metrics calculator)
                    'base_device_count': marker_data.get('base_device_count', 0),
                    'compare_device_count': marker_data.get('compare_device_count', 0),
                    # Percentages
                    'base_percentage': round(marker_data.get('base_percentage', 0), 4),
                    'compare_percentage': round(marker_data.get('compare_percentage', 0), 4),
                    'metrics_percentage': round(marker_data.get('r_freq_diff', 0), 4),  # This is the difference
                    # Statistical fields with correct schema names
                    'base_moving_average': round(marker_data.get('moving_avg', 0), 4),
                    'base_standard_deviation': round(marker_data.get('std_dev', 0), 4),
                    # API compatibility fields (duplicates with different names)
                    'moving_average': round(marker_data.get('moving_avg', 0), 4),
                    'std_dev': round(marker_data.get('std_dev', 0), 4),
                    'difference': round(marker_data.get('r_freq_diff', 0), 4),
                    # Decision and other fields
                    'decision': decision['decision'],
                    'tickets': 'n/a',  # Standard field for all features
                    'impact_score': 0.0  # Default 0.0 - impact scores only used for all_issues_error_compare
                }
            }
            results.append(result)
        
        # Convert list to dict format for storage_manager compatibility
        # This follows the same pattern as all_issues_error_compare
        # IMPORTANT: Only include 'metrics' object per ATA schema requirements
        parameters_dict = {}
        for result in results:
            marker_name = result.get('marker')
            if marker_name:
                # Transform to dict with marker name as key
                # Schema requires ONLY the metrics object at parameter level
                parameters_dict[marker_name] = {
                    'metrics': result.get('metrics', {})
                }
        
        # Log decision summary
        self.logger.info(
            f"AAMP Error decision complete: overall={overall_decision}, "
            f"markers={len(results)}, no_go={no_go_count}, threshold={threshold}%"
        )
        
        return {
            'decision': overall_decision,
            'parameters': parameters_dict,  # Now a dict format for storage_manager compatibility
            'metadata': {
                'analysis_type': 'aamp_error',
                'decision_mode': self.decision_mode,
                'threshold': threshold,
                'total_markers': len(results),
                'no_go_markers': no_go_count
            }
        }
    
    def _calculate_marker_decision(self, marker_data: Dict, threshold: float) -> Dict:
        """
        Calculate decision for a single marker using 30% threshold.
        
        SQL Logic: CASE WHEN (percentage_diff < 30) THEN 'Go' ELSE 'No Go' END
        
        Args:
            marker_data: Metrics for a single marker
            threshold: Percentage threshold (default 30%)
            
        Returns:
            Dict with decision and reasoning
        """
        if self.decision_mode == 'simplified':
            return self._simplified_decision(marker_data, threshold)
        elif self.decision_mode == '3sigma':
            return self._statistical_decision(marker_data, threshold)
        else:
            # Default to simplified
            return self._simplified_decision(marker_data, threshold)
    
    def _simplified_decision(self, marker_data: Dict, threshold: float) -> Dict:
        """
        PRE-RELEASE: Simplified decision using all_issues_error_compare logic.

        Decision precedence (first match wins):
        1. compare_percentage < 0.05% → Go (ultra-low threshold)
        2. base_affected_count == 0 (and compare ≥ 0.05%) → No Go
        3. Both base and compare == 0.0% → Go (no change)
        4. If compare% > base% AND compare% > 0.05% → No Go
        5. Otherwise → Go

        Note: The 30% threshold is NOT used in PRE-release mode.

        Args:
            marker_data: Metrics for a single marker
            threshold: Percentage threshold (not used for PRE-release)

        Returns:
            Dict with decision and reasoning
        """
        # Extract key metrics
        base_pct = marker_data.get('base_percentage', 0.0)
        compare_pct = marker_data.get('compare_percentage', 0.0)
        base_affected_count = marker_data.get('base_device_count', 0)
        r_freq_diff = marker_data.get('r_freq_diff', 0)

        # Rule 1: PRIORITY CHECK - If compare < 0.05%, it's automatically Go
        if compare_pct < 0.05:
            return {
                'decision': 'Go',
                'reasoning': 'compare_below_minimum_threshold (< 0.05%)'
            }

        # Rule 2: If base_affected_count == 0 (and compare >= 0.05%), it's No Go
        if base_affected_count == 0:
            return {
                'decision': 'No Go',
                'reasoning': 'base_affected_count_zero'
            }

        # Rule 3: If both are 0, consider it Go (no change)
        if base_pct == 0.0 and compare_pct == 0.0:
            return {
                'decision': 'Go',
                'reasoning': 'both_zero_no_change'
            }

        # Rule 4: No Go if BOTH conditions are true:
        # - compare% > base% (degradation)
        # - compare% > 0.05% (above ultra-low threshold)
        if compare_pct > base_pct and compare_pct > 0.05:
            return {
                'decision': 'No Go',
                'reasoning': 'simplified_both_conditions_met (compare > base AND compare > 0.05%)'
            }

        # Rule 5: Default - Either no degradation OR ultra-low percentage
        return {
            'decision': 'Go',
            'reasoning': 'simplified_conditions_not_met'
        }
    
    def _statistical_decision(self, marker_data: Dict, threshold: float) -> Dict:
        """
        POST-RELEASE: Statistical decision - SIMPLIFIED TO MATCH SQL.

        SQL-COMPLIANT LOGIC for AAMP errors:
        CASE WHEN (((compare_metrics - base_metrics) / base_metrics) * 100) < 30
        THEN 'Go' ELSE 'No Go' END

        This is the EXACT SQL logic - just check if relative change < 30%.
        No abs(), no extra conditions, no statistical analysis.

        Args:
            marker_data: Metrics for a single marker
            threshold: Percentage threshold (30% for AAMP)

        Returns:
            Dict with decision and reasoning
        """
        base_pct = marker_data.get('base_percentage', 0.0)
        compare_pct = marker_data.get('compare_percentage', 0.0)
        base_device_count = marker_data.get('base_device_count', 0)
        compare_device_count = marker_data.get('compare_device_count', 0)

        # Guardrails for zero base population: treat new regressions as No Go
        if base_device_count == 0:
            if compare_device_count > 0 or compare_pct > 0:
                return {
                    'decision': 'No Go',
                    'reasoning': 'base_affected_count_zero_post_release'
                }
            return {
                'decision': 'Go',
                'reasoning': 'base_and_compare_counts_zero'
            }

        # Calculate relative percentage change (no abs())
        r_freq_diff = marker_data.get('r_freq_diff')
        if r_freq_diff is None:
            if base_pct > 0:
                r_freq_diff = ((compare_pct - base_pct) / base_pct) * 100
            else:
                r_freq_diff = (compare_pct - base_pct) * 100 if compare_pct > 0 else 0.0

        if r_freq_diff < threshold:
            return {
                'decision': 'Go',
                'reasoning': f'SQL-compliant: Relative change ({r_freq_diff:.2f}%) < threshold ({threshold}%)'
            }
        return {
            'decision': 'No Go',
            'reasoning': f'SQL-compliant: Relative change ({r_freq_diff:.2f}%) >= threshold ({threshold}%)'
        }
    
    def _create_error_response(self, metrics_result: Dict) -> Dict:
        """
        Create error response when metrics calculation failed.
        
        Args:
            metrics_result: Failed metrics result
            
        Returns:
            Dict with error information
        """
        return {
            'decision': 'Error',
            'parameters': {},  # Empty dict for consistency
            'metadata': {
                'analysis_type': 'aamp_error',
                'error': metrics_result.get('message', 'Metrics calculation failed'),
                'status': metrics_result.get('status', 'error')
            }
        }