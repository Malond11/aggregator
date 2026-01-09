"""
Crashes Decision Engine

Applies complex decision rules for crash analysis to determine
Go/No-Go deployment recommendations based on statistical thresholds and business rules.
Based on web_config pattern for consistency.
"""

from typing import Dict, List, Any, Optional, Tuple, Union
import statistics
import pandas as pd
import numpy as np

from shared.ATA.business_logic.base import BaseDecisionEngine
from src.utils.logger import logger as powertools_logger, log_operation


class CrashesDecisionEngine(BaseDecisionEngine):
    """
    Decision engine for crash analysis.
    
    This engine implements complex decision rules based on:
    - Base affected count thresholds
    - Statistical analysis (moving averages, standard deviations)
    - Comparison type handling (Date Wise vs Version Wise)
    - Multiple threshold conditions for different scenarios
    """
    
    def __init__(self, logger=None, **kwargs):
        """
        Initialize the Crashes decision engine.

        Args:
            logger: Logger instance for decision logging
            **kwargs: Additional configuration parameters
        """
        super().__init__()
        self.logger = logger or powertools_logger  # Use provided logger or PowerTools logger
        
    def make_decision(self, metrics_result=None, pipeline_parameters=None, **kwargs) -> Dict[str, Any]:
        """
        Calculate decision based on crashes metrics analysis.
        
        Args:
            metrics_result: Result from CrashesMetricsCalculator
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
            self.logger.info(f"Using configuration-driven parameters from crashes.json", extra={})
        
        return params
    
    def calculate_decision_for_all_markers(self, metrics_result: Dict, pipeline_parameters: Dict) -> Dict[str, Any]:
        """
        Calculate decisions for all crash signatures and error codes.
        
        Args:
            metrics_result: Result from metrics calculator
            pipeline_parameters: Pipeline configuration and VTC data
            
        Returns:
            Dictionary with decision results and metadata
        """
        try:
            self.logger.info("Starting crashes decision analysis", extra={})
            
            # Load parameters from configuration
            params = self._load_parameters_from_config(pipeline_parameters)
            
            # Check metrics status
            metrics_status = metrics_result.get("status", "")
            if metrics_status != "success":
                return {
                    "decision": "No Decision",
                    "parameters": {
                        "crashes": {
                            "status": metrics_status,
                            "message": metrics_result.get("message", "Unknown error")
                        }
                    }
                }
            
            metrics_data = metrics_result.get("data", [])
            
            # Handle both DataFrame and List return types
            is_empty = (isinstance(metrics_data, pd.DataFrame) and metrics_data.empty) or \
                       (isinstance(metrics_data, list) and len(metrics_data) == 0) or \
                       (metrics_data is None)
            if is_empty:
                return {
                    "decision": "No Decision",
                    "parameters": {
                        "crashes": {
                            "status": "no_data",
                            "message": "No metrics data available for decision"
                        }
                    }
                }
            
            # Determine decision mode for dynamic algorithm selection
            decision_mode = self._determine_decision_mode(pipeline_parameters)
            
            # Check if data contains hierarchical information
            if isinstance(metrics_data, pd.DataFrame):
                has_hierarchical = ('metric_path' in metrics_data.columns and 'hierarchy_level' in metrics_data.columns and 
                                   (metrics_data['hierarchy_level'] > 0).any())
            else:
                has_hierarchical = any(metric.get('metric_path') and metric.get('hierarchy_level', 0) > 0 
                                     for metric in metrics_data)
            
            if has_hierarchical:
                self.logger.info("Processing hierarchical crashes decisions", extra={})
                # Process hierarchical decisions using vectorized method
                decision_results, overall_decision = self._process_hierarchical_decisions_vectorized(
                    metrics_data, decision_mode, params
                )
            else:
                # Process flat decisions using vectorized operations
                decision_results, overall_decision = self._calculate_decisions_vectorized(
                    metrics_data, decision_mode, params
                )
            
            # Aggregate results - handle both DataFrame and list
            if isinstance(decision_results, pd.DataFrame):
                total_markers = len(decision_results)
                no_go_markers = (decision_results['decision'] == 'No Go').sum() if 'decision' in decision_results.columns else 0
            else:
                total_markers = len(decision_results)
                no_go_markers = sum(1 for result in decision_results if result.get("decision") == "No Go")
            
            # Convert DataFrame to list for schema compatibility
            if isinstance(decision_results, pd.DataFrame):
                marker_decisions = decision_results.to_dict('records')
            else:
                marker_decisions = decision_results
            
            # Extract No Go marker names for structured logging
            if isinstance(decision_results, pd.DataFrame):
                no_go_marker_list = decision_results[decision_results['decision'] == 'No Go']['marker'].tolist() if 'marker' in decision_results.columns else []
            else:
                no_go_marker_list = [result.get('marker', 'unknown') for result in decision_results if result.get('decision') == 'No Go']
            
            # Structured logging with extra fields (matches all_issues_error_compare golden standard)
            self.logger.info(
                f"Decision Summary: {no_go_markers} No Go markers out of {total_markers} total",
                extra={
                    "total_markers": total_markers,
                    "no_go_count": no_go_markers,
                    "no_go_markers": no_go_marker_list[:5],  # First 5 markers
                    "final_decision": overall_decision,
                    "decision_mode": decision_mode,
                    "feature": "crashes"
                }
            )
                
            # Build final result (web_config style nested structure)
            result = {
                "decision": overall_decision,
                "parameters": {
                    "crashes": {
                        "markers_analyzed": total_markers,
                        "no_go_markers": no_go_markers,
                        "marker_decisions": marker_decisions
                    }
                }
            }
            
            return result
            
        except Exception as e:
            self.logger.error(f"Error in crashes decision analysis: {str(e)}")
            return {
                "decision": "No Decision",
                "parameters": {
                    "crashes": {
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
            
            # ENHANCED DEBUGGING: Trace decision mode selection issue
            self.logger.debug(f"[CRASHES_DEBUG] Pipeline parameters keys: {list(pipeline_parameters.keys())}")
            
            if decision_modes:
                # Get VTC entry and release type
                vtc_entry = pipeline_parameters.get('vtc_entry', {})
                
                self.logger.debug(f"[CRASHES_DEBUG] VTC entry keys: {list(vtc_entry.keys()) if vtc_entry else 'NO VTC ENTRY'}")
                self.logger.debug(f"[CRASHES_DEBUG] VTC release_type value: {vtc_entry.get('release_type', 'NOT FOUND') if vtc_entry else 'NO VTC'}")
                
                release_type = vtc_entry.get('release_type', 'post')
                
                self.logger.debug(f"[CRASHES_DEBUG] Release type resolved to: {release_type}", extra={})
                self.logger.debug(f"[CRASHES_DEBUG] Available decision modes: {list(decision_modes.keys())}")
                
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
        Process decisions for hierarchical crashes metrics.
        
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
                
                # Extract root from metric path
                path_parts = metric_path.split('/')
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
                    decision_results.append(root_decision)
                    
                    if root_decision["decision"] == "No Go":
                        overall_decision = "No Go"
                
                # Process children
                for child in group['children']:
                    child_decision = self._calculate_marker_decision(child, decision_mode, params)
                    child_decision['metric_path'] = child.get('metric_path', '')
                    child_decision['hierarchy_level'] = child.get('hierarchy_level', 1)
                    child_decision['metric_level'] = child.get('hierarchy_level', 1)  # For workflow coordinator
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
    
    def _calculate_decisions_vectorized(self, metrics_data: Union[pd.DataFrame, List[Dict]], decision_mode: str,
                                        params: Dict[str, Any]) -> Tuple[pd.DataFrame, str]:
        """
        Calculate decisions for all metrics using vectorized pandas operations.
        
        OPTION 4: Now accepts DataFrame directly and returns DataFrame (no to_dict conversion).
        
        Args:
            metrics_data: DataFrame or List of metrics dictionaries
            decision_mode: Decision algorithm mode ('simplified' or '3sigma')
            params: Configuration parameters for thresholds
            
        Returns:
            Tuple of (decision_results DataFrame, overall_decision string)
        """
        # Handle empty input - check both DataFrame and list cases
        if metrics_data is None:
            return pd.DataFrame(), "Go"
        if isinstance(metrics_data, pd.DataFrame) and metrics_data.empty:
            return pd.DataFrame(), "Go"
        if isinstance(metrics_data, list) and not metrics_data:
            return pd.DataFrame(), "Go"
        
        try:
            # OPTION 4: Accept DataFrame directly or convert from list
            if isinstance(metrics_data, pd.DataFrame):
                df = metrics_data.copy()
            else:
                df = pd.DataFrame(metrics_data).copy()
            
            # Extract numeric columns with defaults using .loc to avoid chained assignment
            # Use proper default Series to avoid 'int has no fillna' error
            def safe_numeric_col(df, col, default=0):
                if col in df.columns:
                    return pd.to_numeric(df[col], errors='coerce').fillna(default)
                return pd.Series([default] * len(df), index=df.index)
            
            df.loc[:, '_base_affected_count'] = safe_numeric_col(df, 'base_affected_count', 0)
            df.loc[:, '_compare_metrics'] = safe_numeric_col(df, 'compare_metrics', 0)
            df.loc[:, '_base_metrics'] = safe_numeric_col(df, 'base_metrics', 0)
            df.loc[:, '_percentage_diff'] = safe_numeric_col(df, 'percentage_diff', 0)
            df.loc[:, '_moving_average'] = safe_numeric_col(df, 'moving_average', 0)
            df.loc[:, '_std_dev'] = safe_numeric_col(df, 'std_dev', 0)
            df.loc[:, '_compare_affected_count'] = safe_numeric_col(df, 'compare_affected_count', 0)
            
            # Get comparison type with default
            if 'comparison_type' in df.columns:
                df.loc[:, '_comparison_type'] = df['comparison_type'].fillna('Version Wise Comparison')
            else:
                df.loc[:, '_comparison_type'] = 'Version Wise Comparison'
            
            # Apply vectorized decision logic based on mode
            decisions, rules = (
                self._apply_simplified_decision_vectorized(df, params)
                if decision_mode == 'simplified'
                else self._apply_3sigma_decision_vectorized(df, params)
            )
            df.loc[:, '_decision'] = decisions
            df.loc[:, '_decision_rule'] = rules
            
            # Build result records vectorized
            result_df = self._build_decision_results_vectorized(df)
            
            # Overall decision: No Go if any marker is No Go
            overall_decision = "No Go" if (df['_decision'] == "No Go").any() else "Go"
            
            self.logger.info(f"Processed {len(result_df)} decisions with vectorized operations (returning DataFrame)")
            # OPTION 4: Return DataFrame directly - single conversion at pipeline end
            return result_df, overall_decision
            
        except Exception as e:
            self.logger.error(f"Error in vectorized decision calculation: {str(e)}")
            return pd.DataFrame(), "No Go"
    
    def _apply_simplified_decision_vectorized(self, df: pd.DataFrame, params: Dict[str, Any]) -> Tuple[pd.Series, pd.Series]:
        """Apply simplified decision logic vectorized using np.select."""
        ultra_low_threshold = params.get('ultra_low_threshold', 0.00021)
        
        # Define conditions in priority order
        conditions = [
            df['_compare_metrics'] < 0.05,  # Negligible rate
            (df['_base_affected_count'] == 0) & (df['_compare_metrics'] > 0),  # New crashes
            df['_compare_metrics'] < ultra_low_threshold,  # Ultra low
            df['_compare_metrics'] <= df['_base_metrics'],  # Compare lower
        ]
        
        decision_choices = ["Go", "No Go", "Go", "Go"]
        rule_choices = ["SIMPLIFIED_NEGLIGIBLE_RATE", "SIMPLIFIED_NEW_CRASH", 
                       "SIMPLIFIED_ULTRA_LOW", "SIMPLIFIED_COMPARE_LOWER"]
        
        decisions = np.select(conditions, decision_choices, default="No Go")
        rules = np.select(conditions, rule_choices, default="SIMPLIFIED_COMPARE_HIGHER")
        
        return pd.Series(decisions, index=df.index), pd.Series(rules, index=df.index)
    
    def _apply_3sigma_decision_vectorized(self, df: pd.DataFrame, params: Dict[str, Any]) -> Tuple[pd.Series, pd.Series]:
        """Apply 3-sigma decision logic vectorized using np.select."""
        # Calculate derived values
        has_historical = (df['_moving_average'] != 0.0) | (df['_std_dev'] != 0.0)
        sigma_threshold = (3 * df['_std_dev']) + df['_moving_average']
        percentage_change = np.where(
            df['_base_metrics'] > 0,
            ((df['_compare_metrics'] - df['_base_metrics']) / df['_base_metrics']) * 100,
            np.nan
        )
        is_date_wise = df['_comparison_type'] == "Date Wise Comparison"
        
        # Define conditions in SQL priority order
        conditions = [
            # Rule: Negligible rate (highest priority)
            df['_compare_metrics'] < 0.05,
            # Rule: New crashes (base zero)
            (df['_base_affected_count'] == 0) & (df['_compare_metrics'] > 0),
            # SQL Rule 1: Date Wise with 3-sigma breach and >100% increase
            (is_date_wise & has_historical & 
             ~np.isnan(percentage_change) &
             (sigma_threshold < df['_compare_metrics']) &
             (percentage_change > 100.0) &
             (df['_compare_metrics'] > 0.05)),
            # SQL Rule 2: Ultra low threshold
            df['_compare_metrics'] < 0.00021,
            # SQL Rule 3: Non-Date Wise with significant absolute increase
            (~is_date_wise & has_historical &
             ((df['_compare_metrics'] - df['_moving_average']) > 2) &
             (sigma_threshold < df['_compare_metrics'])),
        ]
        
        decision_choices = ["Go", "No Go", "No Go", "Go", "No Go"]
        rule_choices = ["SQL_NEGLIGIBLE_RATE", "BASE_ZERO_NEW_CRASHES", 
                       "SQL_RULE_1_DATE_WISE", "SQL_RULE_2_ULTRA_LOW", "SQL_RULE_3_NON_DATE_WISE"]
        
        decisions = np.select(conditions, decision_choices, default="Go")
        rules = np.select(conditions, rule_choices, default="SQL_RULE_4_DEFAULT")
        
        return pd.Series(decisions, index=df.index), pd.Series(rules, index=df.index)
    
    def _build_decision_results_vectorized(self, df: pd.DataFrame) -> pd.DataFrame:
        """Build decision result records from DataFrame."""
        # Helper to safely get string columns
        def safe_str_col(df, col, default=''):
            if col in df.columns:
                return df[col].fillna(default).astype(str)
            return pd.Series([default] * len(df), index=df.index)
        
        # Handle parameter extraction from metric_path
        metric_paths = safe_str_col(df, 'metric_path', '')
        path_tokens = metric_paths.str.split('/').str[-1].str.strip()
        
        # Get marker values
        markers = safe_str_col(df, 'marker', '')
        error_codes = safe_str_col(df, 'error_code', '')
        
        # Determine parameter: use path token if non-empty, else marker
        parameters = np.where(path_tokens.astype(bool), path_tokens, markers)
        
        # Build metric_path for results (if not present, construct from marker/error_code)
        result_metric_path = np.where(
            metric_paths.astype(bool),
            metric_paths,
            np.where(error_codes.astype(bool), markers + '/' + error_codes, markers)
        )
        
        # Build result DataFrame
        crash_sig = df['crash_signature'].fillna(markers) if 'crash_signature' in df.columns else markers
        result = pd.DataFrame({
            'marker': markers,
            'parameter': parameters,
            'error_code': error_codes,
            'crash_signature': crash_sig,
            'decision': df['_decision'],
            'decision_rule': df['_decision_rule'],
            'base_device_count': df['_base_affected_count'].astype(int),
            'compare_device_count': df['_compare_affected_count'].astype(int),
            'base_percentage': df['_base_metrics'].round(4),
            'compare_percentage': df['_compare_metrics'].round(4),
            'metrics_percentage': df['_percentage_diff'].round(4),
            'base_moving_average': df['_moving_average'].round(4),
            'base_standard_deviation': df['_std_dev'].round(4),
            'tickets': 'n/a',
            'moving_average': df['_moving_average'].round(4),
            'std_dev': df['_std_dev'].round(4),
            'difference': df['_percentage_diff'].round(4),
            'metric_path': result_metric_path,
        })
        
        # Add hierarchy_level and metric_level if present
        if 'hierarchy_level' in df.columns:
            result['hierarchy_level'] = df['hierarchy_level'].fillna(0).astype(int)
            result['metric_level'] = df['hierarchy_level'].fillna(0).astype(int)
        
        return result
    
    def _process_hierarchical_decisions_vectorized(self, metrics_data: Union[pd.DataFrame, List[Dict]], decision_mode: str,
                                                   params: Dict[str, Any]) -> Tuple[pd.DataFrame, str]:
        """
        Process hierarchical decisions using vectorized pandas operations.
        
        Args:
            metrics_data: DataFrame or List of metrics with hierarchical information
            decision_mode: Decision algorithm mode
            params: Configuration parameters
            
        Returns:
            Tuple of (decision_results DataFrame, overall_decision)
        """
        # Handle empty input - check both DataFrame and list cases
        if metrics_data is None:
            return pd.DataFrame(), "Go"
        if isinstance(metrics_data, pd.DataFrame) and metrics_data.empty:
            return pd.DataFrame(), "Go"
        if isinstance(metrics_data, list) and not metrics_data:
            return pd.DataFrame(), "Go"
        
        try:
            # Use the same vectorized calculation for all metrics
            decision_results, overall_decision = self._calculate_decisions_vectorized(
                metrics_data, decision_mode, params
            )
            
            self.logger.info(f"Processed {len(decision_results)} hierarchical decisions with vectorized operations")
            return decision_results, overall_decision
            
        except Exception as e:
            self.logger.error(f"Error processing hierarchical decisions vectorized: {str(e)}")
            return pd.DataFrame(), "No Go"
    
    def _calculate_marker_decision(self, metric: Dict, decision_mode: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Calculate decision for a single crash signature/error_code combination.
        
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
            crash_signature = metric.get('crash_signature', marker)  # Crashes-specific field

            parameter_value = metric.get('parameter')
            if parameter_value in (None, ''):
                metric_path = metric.get('metric_path', '')
                if isinstance(metric_path, str) and metric_path:
                    token = metric_path.split('/')[-1].strip()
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
            
            # Apply decision algorithm based on mode and capture rule ID
            decision_rule_id = None
            if decision_mode == 'simplified':
                decision, decision_rule_id = self._apply_simplified_decision_logic_with_rule(
                    base_affected_count, compare_metrics, base_metrics, params
                )
            else:  # 3sigma mode
                decision, decision_rule_id = self._apply_3sigma_decision_logic_with_rule(
                    base_affected_count, compare_metrics, base_metrics, percentage_diff,
                    moving_average, std_dev, comparison_type, params
                )
            
            # Map to schema-compliant field names (matching web_config pattern)
            decision_result = {
                "marker": marker,
                "parameter": parameter_value,
                "error_code": error_code,
                "crash_signature": crash_signature,  # Crashes-specific field
                "decision": decision,
                "decision_rule": decision_rule_id,  # Add rule ID for auditing
                # Schema-compliant metric fields
                "base_device_count": base_affected_count,
                "compare_device_count": metric.get('compare_affected_count', 0),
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
            
            # Include hierarchy_level if available (also as metric_level for compatibility)
            if 'hierarchy_level' in metric:
                decision_result['hierarchy_level'] = metric['hierarchy_level']
                decision_result['metric_level'] = metric['hierarchy_level']  # For workflow coordinator
            
            # Per-marker logging disabled for performance (causes timeout with thousands of markers)
            # self.logger.debug(f"Crash signature {crash_signature}/{error_code} decision: {decision} (rule: {decision_rule_id})")
            return decision_result
            
        except Exception as e:
            self.logger.error(f"Error calculating marker decision: {str(e)}")
            return {
                "marker": metric.get('marker', ''),
                "error_code": metric.get('error_code', ''),
                "crash_signature": metric.get('crash_signature', ''),
                "decision": "No Go",
                "decision_rule": "ERROR",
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
            # HIGHEST PRIORITY: Negligible crash rate check
            # If the compare metrics is less than 0.05%, consider it negligible and return Go
            if compare_metrics < 0.05:
                # Per-marker logging disabled for performance
                return "Go"

            # Rule 1: No Go if base affected count is zero (new crashes appearing)
            if base_affected_count == 0 and compare_metrics > 0:
                return "No Go"
            
            # Rule 2: Go if compare metrics is extremely low
            ultra_low_threshold = params['ultra_low_threshold']
            if compare_metrics < ultra_low_threshold:
                return "Go"
            
            # Rule 3: Simple comparison - Go if compare <= base
            if compare_metrics <= base_metrics:
                return "Go"
            else:
                return "No Go"
            
        except Exception as e:
            self.logger.error(f"Error in simplified decision logic: {str(e)}")
            return "No Go"
    
    def _apply_3sigma_decision_logic(self, base_affected_count: int, compare_metrics: float,
                                   base_metrics: float, percentage_diff: float,
                                   moving_average: float, std_dev: float,
                                   comparison_type: str, params: Dict[str, Any]) -> str:
        """
        Apply 3-sigma statistical decision logic that EXACTLY matches SQL for POST releases.
        This is a 1:1 port of the Athena SQL decision logic with Date Wise/Non-Date Wise gating.
        
        CORRECT SCALE DOCUMENTATION:
        - Metrics are in 0-100 scale (e.g., 5.0 means 5%)
        - Thresholds: 
          * 0.00021 = 0.00021% (ultra-low, ~21 in 10 million)
          * 0.05 = 0.05% (low threshold, 5 in 10,000)
          * 2 = 2% (absolute difference threshold in percentage points)
        
        Args:
            base_affected_count: Base version affected device count
            compare_metrics: Compare version crash percentage (0-100 scale)
            base_metrics: Base version crash percentage (0-100 scale)
            percentage_diff: Percentage difference (not used - calculated internally)
            moving_average: 15-day historical moving average (0-100 scale)
            std_dev: 15-day historical standard deviation (0-100 scale)
            comparison_type: Type of comparison ('Date Wise Comparison' or 'Non Date Wise Comparison')
            params: Configuration parameters (not used - SQL has hardcoded values)
            
        Returns:
            Decision string ('Go' or 'No Go')
        """
        try:
            # EXACT SQL LOGIC - DO NOT MODIFY WITHOUT UPDATING SQL

            # HIGHEST PRIORITY RULE: Negligible crash rate check
            # If the compare metrics is less than 0.05%, consider it negligible and return Go
            # This overrides all other rules including new crash detection
            if compare_metrics < 0.05:
                # Per-marker logging disabled for performance
                return "Go"

            # BASE ZERO RULE: No Go if base affected count is zero (new crashes appearing)
            # This matches SQL pattern and comes second after negligible check
            if base_affected_count == 0 and compare_metrics > 0:
                return "No Go"
            
            # Determine if we have real historical data (not just default values)
            # SQL: avg_crash_data.marker IS NOT NULL (i.e., the join found historical rows)
            # Python: Check that we have non-default statistical values
            has_historical_data = (
                moving_average is not None and 
                std_dev is not None and
                # At least one must be non-zero to indicate real historical data
                # (both could legitimately be 0 only if crash rate was exactly 0 for 15 days)
                (moving_average != 0.0 or std_dev != 0.0)
            )
            
            # Calculate 3-sigma threshold (SQL: 3 * base_version_std_data + base_version_avg_data)
            sigma_threshold = (3 * std_dev) + moving_average
            
            # Calculate percentage change safely (SQL: ((compare_metrics - base_metrics) / base_metrics) * 100)
            if base_metrics > 0:
                percentage_change = ((compare_metrics - base_metrics) / base_metrics) * 100
            else:
                # SQL would produce NULL or error on division by zero
                # We skip percentage-based rules when base is 0
                percentage_change = None
            
            # ============ SQL DECISION RULES IN EXACT ORDER ============
            
            # SQL RULE 1: Date Wise Comparison - Complex check with 3-sigma, 100% increase, and 0.05% threshold
            # SQL: WHEN comparison_type = 'Date Wise Comparison' AND avg_crash_data.marker IS NOT NULL 
            #      AND ((3 * std + avg) < compare) AND (((compare - base) / base) * 100 > 100.0) AND compare > 0.05
            # This rule ONLY applies to Date Wise Comparison
            if (comparison_type == "Date Wise Comparison" and
                has_historical_data and  # Must have historical data from join
                percentage_change is not None and  # Skip if base was 0 (would be NULL in SQL)
                sigma_threshold < compare_metrics and
                percentage_change > 100.0 and
                compare_metrics > 0.05):
                return "No Go"
            
            # SQL RULE 2: Ultra low threshold check
            # SQL: WHEN compare_metrics < 0.00021
            if compare_metrics < 0.00021:
                return "Go"
            
            # SQL RULE 3: Non-Date Wise - Absolute difference > 2% with 3-sigma exceeded
            # SQL: WHEN comparison_type != 'Date Wise Comparison' AND ((compare - avg) > 2) AND ((3 * std + avg) < compare)
            # This rule ONLY applies to Non-Date Wise Comparison
            if (comparison_type != "Date Wise Comparison" and
                has_historical_data and  # Must have historical data from join
                (compare_metrics - moving_average) > 2 and
                sigma_threshold < compare_metrics):
                return "No Go"
            
            # SQL RULE 4: Default to Go
            # SQL: ELSE 'Go'
            # Per-marker logging disabled for performance
            return "Go"
            
        except Exception as e:
            self.logger.error(f"Error in SQL-matched 3-sigma logic: {str(e)}")
            # Safe default on error - alert for review
            return "No Go"
    
    def _apply_simplified_decision_logic_with_rule(self, base_affected_count: int, compare_metrics: float,
                                                   base_metrics: float, params: Dict[str, Any]) -> tuple:
        """
        Wrapper for simplified logic that returns (decision, rule_id).
        """
        decision = self._apply_simplified_decision_logic(base_affected_count, compare_metrics, base_metrics, params)
        # Determine which rule was applied based on the decision logic
        if compare_metrics < 0.05:
            return (decision, "SIMPLIFIED_NEGLIGIBLE_RATE")
        elif base_affected_count == 0 and compare_metrics > 0:
            return (decision, "SIMPLIFIED_NEW_CRASH")
        elif compare_metrics < params['ultra_low_threshold']:
            return (decision, "SIMPLIFIED_ULTRA_LOW")
        elif compare_metrics <= base_metrics:
            return (decision, "SIMPLIFIED_COMPARE_LOWER")
        else:
            return (decision, "SIMPLIFIED_COMPARE_HIGHER")
    
    def _apply_3sigma_decision_logic_with_rule(self, base_affected_count: int, compare_metrics: float,
                                               base_metrics: float, percentage_diff: float,
                                               moving_average: float, std_dev: float,
                                               comparison_type: str, params: Dict[str, Any]) -> tuple:
        """
        Wrapper for 3-sigma logic that returns (decision, rule_id).
        This version exactly matches SQL with Date Wise/Non-Date Wise gating.
        """
        # HIGHEST PRIORITY: Negligible rate check
        if compare_metrics < 0.05:
            return ("Go", "SQL_NEGLIGIBLE_RATE")

        # BASE ZERO RULE: Check second
        if base_affected_count == 0 and compare_metrics > 0:
            return ("No Go", "BASE_ZERO_NEW_CRASHES")
        
        # Determine if we have real historical data
        has_historical_data = (
            moving_average is not None and 
            std_dev is not None and
            (moving_average != 0.0 or std_dev != 0.0)
        )
        
        # Calculate 3-sigma threshold
        sigma_threshold = (3 * std_dev) + moving_average
        
        # Calculate percentage change safely
        if base_metrics > 0:
            percentage_change = ((compare_metrics - base_metrics) / base_metrics) * 100
        else:
            percentage_change = None
        
        # Check rules in SQL order and return decision with rule ID
        
        # SQL RULE 1: Date Wise Comparison only
        if (comparison_type == "Date Wise Comparison" and
            has_historical_data and
            percentage_change is not None and
            sigma_threshold < compare_metrics and
            percentage_change > 100.0 and
            compare_metrics > 0.05):
            return ("No Go", "SQL_RULE_1_DATE_WISE")
        
        # SQL RULE 2: Ultra low threshold
        if compare_metrics < 0.00021:
            return ("Go", "SQL_RULE_2_ULTRA_LOW")
        
        # SQL RULE 3: Non-Date Wise Comparison only
        if (comparison_type != "Date Wise Comparison" and
            has_historical_data and
            (compare_metrics - moving_average) > 2 and
            sigma_threshold < compare_metrics):
            return ("No Go", "SQL_RULE_3_NON_DATE_WISE")
        
        # SQL RULE 4: Default
        return ("Go", "SQL_RULE_4_DEFAULT")