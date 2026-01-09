#!/usr/bin/env python3
"""
Hierarchical structure reconstructor for web_config results

Reconstructs hierarchical structure from flat web_config analysis results,
supporting multi-level telemetry error hierarchies.
"""

from typing import Dict, List, Any, Optional, Union
import re
import json
import ast
from statistics import mean


class WebConfigHierarchicalReconstructor:
    """Reconstructs hierarchical structure from flat web_config results"""
    LEVEL_NAMES = ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']
    
    def __init__(self):
        from src.utils.logger import logger
        self.logger = logger or powertools_logger
    def _normalize_parameter_value(self, value, fallback: str = "") -> str:
        if value is None:
            return fallback
        if isinstance(value, str):
            token = value.strip()
        else:
            token = str(value).strip()
        if not token or token.lower() == "nan":
            return fallback
        return token

    def _coerce_component_list(self, raw_value: Any) -> List[str]:
        """Safely convert stored metric_path_components into a normalized list of strings."""
        if raw_value is None:
            return []

        values: List[str] = []

        if isinstance(raw_value, (list, tuple)):
            source = raw_value
        elif isinstance(raw_value, str):
            stripped = raw_value.strip()
            if not stripped:
                return []
            parsed = None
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
                return []
        else:
            return []

        for item in source:
            token = self._normalize_parameter_value(item)
            if token:
                values.append(token)

        return values

    def _extract_path_parts(self, param: Dict[str, Any]) -> List[str]:
        """Extract path parts, preferring metric_path_components over naive split."""
        components = self._coerce_component_list(param.get('metric_path_components'))
        if components:
            return components

        metric_path = param.get('metric_path')
        if isinstance(metric_path, str) and metric_path:
            tokens = [self._normalize_parameter_value(part) for part in metric_path.split('/')]
            return [token for token in tokens if token]

        return []

    def log(self, message: str, level: str = "info"):
        """Log message if logger available"""
        if self.logger:
            getattr(self.logger, level)(message)
        else:
            print(f"[{level.upper()}] {message}")
    
    def reconstruct_from_flat_parameters(self, flat_parameters: List[Dict]) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from flat parameter list
        
        Args:
            flat_parameters: List of flat parameters with metric_path and hierarchy_level
            
        Returns:
            Hierarchical parameters dictionary
        """
        self.log("Starting hierarchical reconstruction from flat parameters")
        
        hierarchical = {}
        
        # Check if we have metric_path information
        has_metric_paths = any(param.get('metric_path') for param in flat_parameters)
        
        if not has_metric_paths:
            self.log("No metric_path information found, cannot reconstruct hierarchy", "warning")
            return {}
        
        # Group parameters by their hierarchical structure
        for param in flat_parameters:
            metric_path = param.get('metric_path') or ''  # Null safety: ensure metric_path is always a string
            hierarchy_level = param.get('hierarchy_level', 0)
            
            if not metric_path:
                continue
            
            # Use metric_path_components if available to preserve slash-containing parameter names
            path_parts = self._extract_path_parts(param)
            if not path_parts:
                path_parts = metric_path.split('/')
            
            # Build nested structure based on path
            self._insert_into_hierarchy(hierarchical, path_parts, param)
        
        if hierarchical:
            self._recompute_hierarchy_metrics(hierarchical)
        
        self.log(f"Reconstructed {len(hierarchical)} root parameters")
        return hierarchical
    
    def _insert_into_hierarchy(self, hierarchical: Dict, path_parts: List[str], param: Dict):
        """
        Insert a parameter into the hierarchical structure
        
        Args:
            hierarchical: The hierarchical dictionary being built
            path_parts: Split metric path components
            param: The parameter data to insert
        """
        if not path_parts:
            return
        
        root = path_parts[0]
        normalized_root = self._normalize_parameter_value(root)
        
        # Initialize root if needed - include normalized parameter
        if root not in hierarchical:
            hierarchical[root] = {
                'parameter': normalized_root,
                'metrics': {}
            }
        
        # If this is a root parameter (no children)
        if len(path_parts) == 1:
            # Update root metrics
            hierarchical[root]['metrics'] = self._extract_metrics(param)
        else:
            # This has children - build nested structure
            current_level = hierarchical[root]
            
            # Navigate/create the hierarchy
            for i, part in enumerate(path_parts[1:], 1):
                level_name = self._get_level_name(i)
                normalized_part = self._normalize_parameter_value(part)
                
                # Initialize level array if needed
                if level_name not in current_level:
                    current_level[level_name] = []
                
                # Find or create entry at this level
                level_entry = None
                for entry in current_level[level_name]:
                    if entry.get('parameter') == normalized_part:
                        level_entry = entry
                        break
                
                if not level_entry:
                    level_entry = {
                        'parameter': normalized_part,
                        'metrics': {}
                    }
                    current_level[level_name].append(level_entry)
                
                # If this is the final part, add the metrics
                if i == len(path_parts) - 1:
                    level_entry['metrics'] = self._extract_metrics(param)
                else:
                    # Move to next level
                    current_level = level_entry
    
    def _get_level_name(self, level: int) -> str:
        """Get the level name for a given hierarchy depth"""
        level_names = self.LEVEL_NAMES
        if level <= len(level_names):
            return level_names[level - 1]
        return f'level{level}'
    
    def _extract_metrics(self, param_data: Dict) -> Dict[str, Any]:
        """
        Extract metrics from parameter data
        
        Args:
            param_data: Parameter data dictionary
            
        Returns:
            Metrics dictionary
        """
        # If metrics already exist as a dict, use them
        if 'metrics' in param_data and isinstance(param_data['metrics'], dict):
            return param_data['metrics']
        
        # Build metrics from individual fields
        metrics = {}
        
        # Map fields to schema-compliant names
        field_mappings = {
            # Source field -> Schema field
            'base_affected_count': 'base_device_count',
            'base_device_count': 'base_device_count',
            'compare_affected_count': 'compare_device_count', 
            'compare_device_count': 'compare_device_count',
            'base_total_reported': 'base_total_reported',
            'compare_total_reported': 'compare_total_reported',
            'base_metrics': 'base_percentage',
            'base_percentage': 'base_percentage',
            'compare_metrics': 'compare_percentage',
            'compare_percentage': 'compare_percentage',
            'percentage_diff': 'metrics_percentage',
            'metrics_percentage': 'metrics_percentage',
            'difference': 'difference',
            'moving_average': 'base_moving_average',
            'base_moving_average': 'base_moving_average',
            'std_dev': 'base_standard_deviation',
            'base_standard_deviation': 'base_standard_deviation',
            'decision': 'decision',
            'tickets': 'tickets'
        }
        
        # Apply field mappings to temporary dict
        temp_metrics = {}
        for source_field, target_field in field_mappings.items():
            if source_field in param_data:
                value = param_data[source_field]
                # Round numeric values to 4 decimal places
                if isinstance(value, (int, float)) and target_field not in ['base_device_count', 'compare_device_count', 'base_total_reported', 'compare_total_reported']:
                    value = round(value, 4)
                temp_metrics[target_field] = value
        
        # Ensure required fields have defaults
        if 'tickets' not in temp_metrics:
            temp_metrics['tickets'] = 'n/a'
        temp_metrics.setdefault('impact_score', 0.0)
        if 'difference' not in temp_metrics and 'metrics_percentage' in temp_metrics:
            temp_metrics['difference'] = temp_metrics['metrics_percentage']
        
        # Build ordered metrics dict with consistent key order
        ordered_metrics = {}
        key_order = [
            'base_device_count', 'compare_device_count',
            'base_total_reported', 'compare_total_reported',
            'base_percentage', 'compare_percentage',
            'metrics_percentage', 'difference',
            'base_moving_average', 'base_standard_deviation',
            'decision', 'tickets', 'impact_score'
        ]
        for key in key_order:
            if key in temp_metrics:
                ordered_metrics[key] = temp_metrics[key]
        # Add any remaining keys not in the order list
        for key, value in temp_metrics.items():
            if key not in ordered_metrics:
                ordered_metrics[key] = value
        
        return ordered_metrics

    def _recompute_hierarchy_metrics(self, hierarchical: Dict[str, Any]) -> None:
        for node in hierarchical.values():
            self._recompute_node_metrics(node)

    def _recompute_node_metrics(self, node: Dict[str, Any]) -> Dict[str, float]:
        metrics = dict(node.get('metrics') or {})
        child_summaries = []

        for level_name in self.LEVEL_NAMES:
            for child in node.get(level_name, []):
                child_summary = self._recompute_node_metrics(child)
                child_summaries.append(child_summary)

        if child_summaries:
            base_device = sum(summary.get('base_device_count', 0) for summary in child_summaries)
            compare_device = sum(summary.get('compare_device_count', 0) for summary in child_summaries)
            base_percentages = [summary.get('base_percentage') for summary in child_summaries if summary.get('base_percentage') is not None]
            compare_percentages = [summary.get('compare_percentage') for summary in child_summaries if summary.get('compare_percentage') is not None]
            # For total_reported, use max from children (it's the denominator, should be consistent)
            base_total_reported_values = [summary.get('base_total_reported', 0) for summary in child_summaries if summary.get('base_total_reported')]
            compare_total_reported_values = [summary.get('compare_total_reported', 0) for summary in child_summaries if summary.get('compare_total_reported')]
            # Aggregate statistical fields from children
            moving_avg_values = [summary.get('base_moving_average') for summary in child_summaries if summary.get('base_moving_average') is not None]
            std_dev_values = [summary.get('base_standard_deviation') for summary in child_summaries if summary.get('base_standard_deviation') is not None]
            # Decision: "No Go" if any child is "No Go", otherwise "Go"
            child_decisions = [summary.get('decision', 'Go') for summary in child_summaries]

            base_percentage = round(mean(base_percentages), 4) if base_percentages else self._get_metric_value(metrics, ['base_percentage', 'base_metrics'], 0.0)
            compare_percentage = round(mean(compare_percentages), 4) if compare_percentages else self._get_metric_value(metrics, ['compare_percentage', 'compare_metrics'], 0.0)
            base_total_reported = max(base_total_reported_values) if base_total_reported_values else self._get_metric_value(metrics, ['base_total_reported'], 0)
            compare_total_reported = max(compare_total_reported_values) if compare_total_reported_values else self._get_metric_value(metrics, ['compare_total_reported'], 0)
            base_moving_average = round(mean(moving_avg_values), 4) if moving_avg_values else self._get_metric_value(metrics, ['base_moving_average', 'moving_average'], 0.0)
            base_standard_deviation = round(max(std_dev_values), 4) if std_dev_values else self._get_metric_value(metrics, ['base_standard_deviation', 'std_dev'], 0.0)
            decision = 'No Go' if any(d == 'No Go' for d in child_decisions) else self._get_metric_value_str(metrics, ['decision'], 'Go')

            metrics_percentage = round(compare_percentage - base_percentage, 4)
            metrics['metrics_percentage'] = metrics_percentage
        else:
            base_device = self._get_metric_value(metrics, ['base_device_count', 'base_affected_count'], 0.0)
            compare_device = self._get_metric_value(metrics, ['compare_device_count', 'compare_affected_count'], 0.0)
            base_percentage = self._get_metric_value(metrics, ['base_percentage', 'base_metrics'], 0.0)
            compare_percentage = self._get_metric_value(metrics, ['compare_percentage', 'compare_metrics'], 0.0)
            base_total_reported = self._get_metric_value(metrics, ['base_total_reported'], 0)
            compare_total_reported = self._get_metric_value(metrics, ['compare_total_reported'], 0)
            base_moving_average = self._get_metric_value(metrics, ['base_moving_average', 'moving_average'], 0.0)
            base_standard_deviation = self._get_metric_value(metrics, ['base_standard_deviation', 'std_dev'], 0.0)
            decision = self._get_metric_value_str(metrics, ['decision'], 'Go')
            metrics.setdefault('metrics_percentage', round(compare_percentage - base_percentage, 4))

        # Build metrics dict with consistent key order
        difference = round(self._calculate_difference(base_percentage, compare_percentage), 4)
        ordered_metrics = {
            'base_device_count': int(round(base_device)),
            'compare_device_count': int(round(compare_device)),
            'base_total_reported': int(round(base_total_reported)),
            'compare_total_reported': int(round(compare_total_reported)),
            'base_percentage': round(base_percentage, 4),
            'compare_percentage': round(compare_percentage, 4),
            'metrics_percentage': metrics.get('metrics_percentage', round(compare_percentage - base_percentage, 4)),
            'difference': difference,
            'base_moving_average': round(base_moving_average, 4),
            'base_standard_deviation': round(base_standard_deviation, 4),
            'decision': decision,
            'tickets': metrics.get('tickets', 'n/a'),
            'impact_score': metrics.get('impact_score', 0.0),
        }

        node['metrics'] = ordered_metrics
        metrics = ordered_metrics

        return {
            'base_device_count': metrics['base_device_count'],
            'compare_device_count': metrics['compare_device_count'],
            'base_total_reported': metrics['base_total_reported'],
            'compare_total_reported': metrics['compare_total_reported'],
            'base_percentage': metrics['base_percentage'],
            'compare_percentage': metrics['compare_percentage'],
            'base_moving_average': metrics['base_moving_average'],
            'base_standard_deviation': metrics['base_standard_deviation'],
            'decision': metrics['decision'],
        }

    @staticmethod
    def _get_metric_value(metrics: Dict[str, Any], keys: List[str], default: float) -> float:
        for key in keys:
            value = metrics.get(key)
            if value is not None:
                return float(value)
        return float(default)

    @staticmethod
    def _get_metric_value_str(metrics: Dict[str, Any], keys: List[str], default: str) -> str:
        for key in keys:
            value = metrics.get(key)
            if value is not None:
                return str(value)
        return default

    @staticmethod
    def _calculate_difference(base_percentage: float, compare_percentage: float) -> float:
        epsilon = 1e-12
        if abs(base_percentage) <= epsilon:
            return 0.0 if abs(compare_percentage) <= epsilon else -9999.0
        return ((compare_percentage - base_percentage) / base_percentage) * 100
    
    def reconstruct_from_decision_result(self, decision_result: Dict) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from decision engine result
        
        Args:
            decision_result: Complete decision engine output
            
        Returns:
            Hierarchical parameters dictionary
        """
        if 'parameters' not in decision_result:
            self.log("No parameters in decision result", "error")
            return {}
        
        parameters = decision_result.get('parameters', {})
        
        # Handle web_config specific structure
        if 'web_config' in parameters:
            web_config_data = parameters['web_config']
            
            # Extract marker_decisions which contains the flat list
            marker_decisions = web_config_data.get('marker_decisions', [])
            
            if marker_decisions:
                return self.reconstruct_from_flat_parameters(marker_decisions)
        
        return {}
    
    def validate_reconstruction(self, original: List[Dict], reconstructed: Dict) -> bool:
        """
        Validate that reconstruction preserves all data
        
        Args:
            original: Original flat parameter list
            reconstructed: Reconstructed hierarchical data
            
        Returns:
            True if valid, False otherwise
        """
        try:
            # Count original parameters
            original_count = len(original)
            
            # Count reconstructed parameters
            reconstructed_count = self._count_parameters(reconstructed)
            
            if original_count != reconstructed_count:
                self.log(f"Parameter count mismatch: {original_count} vs {reconstructed_count}", "warning")
                return False
            
            # Verify all metric paths are preserved
            original_paths = set(param.get('metric_path', '') for param in original if param.get('metric_path'))
            reconstructed_paths = set(self._extract_all_paths(reconstructed))
            
            if original_paths != reconstructed_paths:
                missing = original_paths - reconstructed_paths
                extra = reconstructed_paths - original_paths
                if missing:
                    self.log(f"Missing paths: {missing}", "warning")
                if extra:
                    self.log(f"Extra paths: {extra}", "warning")
                return False
            
            return True
            
        except Exception as e:
            self.log(f"Error validating reconstruction: {str(e)}", "error")
            return False
    
    def _count_parameters(self, hierarchical: Dict, prefix: str = "") -> int:
        """Count total parameters in hierarchical structure"""
        count = 0
        
        for key, value in hierarchical.items():
            if isinstance(value, dict) and 'parameter' in value:
                # This is a parameter node
                count += 1
                
                # Check for nested levels
                for level_name in ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']:
                    if level_name in value and isinstance(value[level_name], list):
                        for item in value[level_name]:
                            count += self._count_parameters({item['parameter']: item}, 
                                                           f"{prefix}/{value['parameter']}")
        
        return count
    
    def _extract_all_paths(self, hierarchical: Dict, prefix: str = "") -> List[str]:
        """Extract all metric paths from hierarchical structure"""
        paths = []
        
        for key, value in hierarchical.items():
            if isinstance(value, dict) and 'parameter' in value:
                current_path = f"{prefix}/{value['parameter']}" if prefix else value['parameter']
                paths.append(current_path)
                
                # Extract from nested levels
                for level_name in ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']:
                    if level_name in value and isinstance(value[level_name], list):
                        for item in value[level_name]:
                            child_paths = self._extract_all_paths({item['parameter']: item}, current_path)
                            paths.extend(child_paths)
        
        return paths


# Example usage
if __name__ == "__main__":
    # Test reconstruction
    reconstructor = WebConfigHierarchicalReconstructor()
    
    # Sample flat data
    flat_data = [
        {
            'metric_path': 'telemetry',
            'hierarchy_level': 0,
            'marker': 'telemetry',
            'error_code': '',
            'decision': 'Go',
            'base_metrics': 1.5,
            'compare_metrics': 1.2
        },
        {
            'metric_path': 'telemetry/301',
            'hierarchy_level': 1,
            'marker': 'telemetry',
            'error_code': '301',
            'decision': 'Go',
            'base_metrics': 0.8,
            'compare_metrics': 0.7
        },
        {
            'metric_path': 'telemetry/301/telemetry2_0#BlobExecutionTimedout',
            'hierarchy_level': 2,
            'marker': 'telemetry',
            'error_code': '301/telemetry2_0#BlobExecutionTimedout',
            'decision': 'No Go',
            'base_metrics': 0.5,
            'compare_metrics': 0.9
        }
    ]
    
    # Reconstruct
    hierarchical = reconstructor.reconstruct_from_flat_parameters(flat_data)
    
    # Validate
    is_valid = reconstructor.validate_reconstruction(flat_data, hierarchical)
    
    # Print result
    import json
    print("Reconstructed hierarchy:")
    print(json.dumps(hierarchical, indent=2))
    print(f"\nValidation: {'PASSED' if is_valid else 'FAILED'}")