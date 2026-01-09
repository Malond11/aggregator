#!/usr/bin/env python3
"""
Hierarchical structure reconstructor for crashes results

Reconstructs hierarchical structure from flat crashes analysis results,
supporting multi-level crash hierarchies (process -> crash_id -> error_detail).
Based on web_config pattern for simpler, cleaner reconstruction.
"""

from typing import Dict, List, Any, Optional, Union
from src.utils.logger import logger as powertools_logger
import numpy as np


class CrashesHierarchicalReconstructor:
    """Reconstructs hierarchical structure from flat crashes results"""
    
    def __init__(self, logger=None):
        self.logger = logger or powertools_logger
        
    def log(self, message: str, level: str = "info"):
        """Log message if logger available"""
        if self.logger:
            getattr(self.logger, level)(message)
        else:
            print(f"[{level.upper()}] {message}")
    
    def clean_numpy_types(self, obj: Any) -> Any:
        """Convert numpy types to Python native types for JSON serialization"""
        if isinstance(obj, (np.integer, np.int64)):
            return int(obj)
        elif isinstance(obj, (np.float64, np.floating)):
            return float(obj)
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        elif isinstance(obj, dict):
            return {k: self.clean_numpy_types(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self.clean_numpy_types(item) for item in obj]
        return obj

    def _normalize_parameter_value(self, value: Union[str, int, float]) -> Union[str, int, float]:
        """Normalize parameter tokens, converting numeric strings to integers."""
        if isinstance(value, str):
            token = value.strip()
            if token.isdigit():
                try:
                    return int(token)
                except ValueError:
                    return token
            return token
        return value
    
    def reconstruct_from_flat_parameters(self, flat_parameters: List[Dict]) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from flat parameter list
        
        Args:
            flat_parameters: List of flat parameters with metric_path and hierarchy_level
            
        Returns:
            Hierarchical parameters dictionary
        """
        self.log("[CRASHES] Starting hierarchical reconstruction from flat parameters")
        
        hierarchical = {}
        
        if not flat_parameters:
            self.log("[CRASHES] No parameters to reconstruct", "warning")
            return {}
        
        # Check if we have metric_path information
        has_metric_paths = any(param.get('metric_path') for param in flat_parameters)
        
        if not has_metric_paths:
            self.log("[CRASHES] No metric_path information found, using marker field", "warning")
            # Fall back to marker-based reconstruction
            return self._reconstruct_crashes_from_markers(flat_parameters)
        
        # Group parameters by their hierarchical structure
        for param in flat_parameters:
            metric_path = param.get('metric_path') or ''  # Null safety
            
            if not metric_path:
                continue
            
            path_parts = metric_path.split('/')
            
            # Build nested structure based on path
            self._insert_into_hierarchy(hierarchical, path_parts, param)
        
        self.log(f"[CRASHES] Reconstructed {len(hierarchical)} root parameters")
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
        
        root = path_parts[0]  # Process name
        
        # Initialize root if needed - only with metrics, no extra fields
        if root not in hierarchical:
            hierarchical[root] = {
                'parameter': self._normalize_parameter_value(root),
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
                normalized_part = self._normalize_parameter_value(part)
                level_name = self._get_level_name(i)
                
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
                    # Move to next level for deeper nesting
                    current_level = level_entry
    
    def _get_level_name(self, level: int) -> str:
        """Get the level name for a given hierarchy depth"""
        level_names = ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']
        if level <= len(level_names):
            return level_names[level - 1]
        return f'level{level}'
    
    def _extract_metrics(self, param: Dict) -> Dict[str, Any]:
        """
        Extract metrics from parameter data
        
        Args:
            param: Parameter data dictionary
            
        Returns:
            Metrics dictionary
        """
        # If metrics already exist as a dict, use them
        if 'metrics' in param and isinstance(param['metrics'], dict):
            return self.clean_numpy_types(param['metrics'])
        
        # Build metrics from individual fields
        metrics = {}
        
        # Map fields to schema-compliant names (matching subprocess pattern)
        field_mappings = {
            # Source field -> Schema field
            'base_affected_count': 'base_device_count',
            'base_device_count': 'base_device_count',
            'compare_affected_count': 'compare_device_count',
            'compare_device_count': 'compare_device_count',
            'base_metrics': 'base_percentage',
            'base_percentage': 'base_percentage',
            'compare_metrics': 'compare_percentage',
            'compare_percentage': 'compare_percentage',
            'percentage_diff': 'metrics_percentage',
            'metrics_percentage': 'metrics_percentage',
            'moving_average': 'base_moving_average',
            'base_moving_average': 'base_moving_average',
            'std_dev': 'base_standard_deviation',
            'base_standard_deviation': 'base_standard_deviation',
            'decision': 'decision',
            'tickets': 'tickets'
        }
        
        # Apply field mappings
        for source_field, target_field in field_mappings.items():
            if source_field in param:
                value = param[source_field]
                # Round numeric values to 4 decimal places
                if isinstance(value, (int, float)) and target_field not in ['base_device_count', 'compare_device_count']:
                    value = round(value, 4)
                metrics[target_field] = self.clean_numpy_types(value)
        
        # Ensure required fields have defaults
        if 'tickets' not in metrics:
            metrics['tickets'] = 'n/a'
        
        return metrics
    
    def _reconstruct_crashes_from_markers(self, flat_parameters: List[Dict]) -> Dict[str, Any]:
        """
        Reconstruct crashes hierarchy from marker names (fallback)
        
        Args:
            flat_parameters: List of parameters with 'marker' field
            
        Returns:
            Hierarchical parameters dictionary
        """
        self.log("[CRASHES] Reconstructing from marker field (fallback mode)", "debug")
        
        hierarchical = {}
        
        for param in flat_parameters:
            marker = param.get('marker', '')
            if not marker:
                continue
            
            # For crashes, marker is typically the crash signature
            # Create simple structure with marker as parameter
            hierarchical[marker] = {
                'parameter': marker,
                'metrics': self._extract_metrics(param)
            }
        
        return hierarchical
    
    def _create_synthetic_root(self, root_name: str, children: List[Dict]) -> Dict[str, Any]:
        """
        Create a synthetic root parameter by aggregating child metrics
        
        Args:
            root_name: Name of the root parameter
            children: List of child parameters
            
        Returns:
            Synthetic root parameter with aggregated metrics
        """
        if not children:
            return {
                'parameter': root_name,
                'metrics': {}
            }
        
        # Aggregate child metrics (conservative approach - use max values)
        aggregated = {
            'base_device_count': 0,
            'compare_device_count': 0,
            'base_percentage': 0.0,
            'compare_percentage': 0.0,
            'metrics_percentage': 0.0,
            'base_moving_average': 0.0,
            'base_standard_deviation': 0.0,
            'decision': 'Go',
            'tickets': 'n/a'
        }
        
        # Use maximum values for conservative decision
        for child in children:
            child_metrics = self._extract_metrics(child)
            
            # Sum device counts
            aggregated['base_device_count'] += child_metrics.get('base_device_count', 0)
            aggregated['compare_device_count'] += child_metrics.get('compare_device_count', 0)
            
            # Use max for percentages (conservative)
            aggregated['base_percentage'] = max(
                aggregated['base_percentage'],
                child_metrics.get('base_percentage', 0.0)
            )
            aggregated['compare_percentage'] = max(
                aggregated['compare_percentage'],
                child_metrics.get('compare_percentage', 0.0)
            )
            aggregated['metrics_percentage'] = max(
                aggregated['metrics_percentage'],
                child_metrics.get('metrics_percentage', 0.0)
            )
            
            # Average the statistical metrics
            aggregated['base_moving_average'] = max(
                aggregated['base_moving_average'],
                child_metrics.get('base_moving_average', 0.0)
            )
            aggregated['base_standard_deviation'] = max(
                aggregated['base_standard_deviation'],
                child_metrics.get('base_standard_deviation', 0.0)
            )
            
            # Conservative decision - No Go if any child is No Go
            if child_metrics.get('decision', 'Go').lower() == 'no go':
                aggregated['decision'] = 'No Go'
        
        return {
            'parameter': root_name,
            'metrics': aggregated
        }
    
    def _aggregate_child_metrics(self, children: List[Dict]) -> Dict[str, Any]:
        """
        Aggregate metrics from child parameters
        
        Args:
            children: List of child parameters with metrics
            
        Returns:
            Aggregated metrics dictionary
        """
        if not children:
            return {}
        
        # Similar to _create_synthetic_root but reusable
        return self._create_synthetic_root('', children)['metrics']
    
    def reconstruct_hierarchical_result(self, analysis_results: Dict) -> Dict[str, Any]:
        """
        Reconstruct complete hierarchical result from analysis output
        
        Args:
            analysis_results: Complete analysis results from decision engine
            
        Returns:
            Hierarchical result structure
        """
        if 'parameters' not in analysis_results:
            self.log("[CRASHES] No parameters in analysis results", "error")
            return analysis_results
        
        parameters = analysis_results.get('parameters', [])
        
        # Handle different parameter formats
        if isinstance(parameters, list):
            hierarchical_params = self.reconstruct_from_flat_parameters(parameters)
        elif isinstance(parameters, dict):
            # Already hierarchical
            hierarchical_params = parameters
        else:
            hierarchical_params = {}
        
        # Update the results with hierarchical parameters
        analysis_results['parameters'] = hierarchical_params
        
        return analysis_results


# Example usage
if __name__ == "__main__":
    # Test reconstruction
    reconstructor = CrashesHierarchicalReconstructor()
    
    # Sample flat data with crashes structure
    flat_data = [
        {
            'metric_path': 'crashes',
            'hierarchy_level': 0,
            'marker': 'crashes',
            'decision': 'Go',
            'base_device_count': 100,
            'compare_device_count': 120,
            'base_percentage': 1.5,
            'compare_percentage': 1.8
        },
        {
            'metric_path': 'crashes/process_1234',
            'hierarchy_level': 1,
            'marker': 'process_1234',
            'decision': 'Go',
            'base_device_count': 50,
            'compare_device_count': 60,
            'base_percentage': 0.8,
            'compare_percentage': 0.9
        },
        {
            'metric_path': 'crashes/process_5678',
            'hierarchy_level': 1,
            'marker': 'process_5678',
            'decision': 'No Go',
            'base_device_count': 30,
            'compare_device_count': 45,
            'base_percentage': 0.5,
            'compare_percentage': 0.7
        }
    ]
    
    # Reconstruct
    hierarchical = reconstructor.reconstruct_from_flat_parameters(flat_data)
    
    # Print result
    import json
    print("Reconstructed hierarchy:")
    print(json.dumps(hierarchical, indent=2))