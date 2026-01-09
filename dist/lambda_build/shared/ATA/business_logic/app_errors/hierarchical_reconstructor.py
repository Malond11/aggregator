#!/usr/bin/env python3
"""
Hierarchical structure reconstructor for app_error results

Reconstructs nested hierarchical structure from flat analysis results,
supporting multi-level hierarchies (app → error_type → error_detail).
"""

from typing import Dict, List, Any, Optional
from src.utils.logger import logger as powertools_logger
import numpy as np


class AppErrorHierarchicalReconstructor:
    """Reconstructs hierarchical structure from flat app_error results"""
    
    def __init__(self, logger=None):
        self.logger = logger or powertools_logger
        
    def log(self, message: str, level: str = "info"):
        """Log message if logger available"""
        if self.logger:
            getattr(self.logger, level)(message)
    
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
    
    def reconstruct_from_flat_parameters(self, flat_parameters: List[Dict]) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from flat parameter list.
        
        Args:
            flat_parameters: List of flat parameters with metric_path and hierarchy_level
            
        Returns:
            Hierarchical parameters dictionary with nested structure:
            {
                "app_name": {
                    "parameter": "app_name",
                    "metrics": {...},
                    "levelone": [
                        {
                            "parameter": "error_type",
                            "metrics": {...},
                            "leveltwo": [
                                {
                                    "parameter": "error_detail",
                                    "metrics": {...}
                                }
                            ]
                        }
                    ]
                }
            }
        """
        self.log(f"[AppErrorReconstructor] Starting hierarchical reconstruction")
        
        if not flat_parameters:
            self.log("No parameters to reconstruct", "warning")
            return {}
        
        hierarchical = {}
        
        # Check if we have metric_path information
        has_metric_paths = any(param.get('metric_path') for param in flat_parameters)
        
        if not has_metric_paths:
            self.log("No metric_path information, returning flat structure", "warning")
            return self._create_flat_structure(flat_parameters)
        
        # Group parameters by their hierarchical structure
        for param in flat_parameters:
            metric_path = param.get('metric_path', '')
            
            if not metric_path:
                continue
            
            # Handle both hierarchical paths and flat error codes
            if '/' in metric_path:
                path_parts = metric_path.split('/')
            else:
                # Flat structure - treat as single-level
                path_parts = [metric_path]
            
            # Build nested structure based on path
            self._insert_into_hierarchy(hierarchical, path_parts, param)
        
        self.log(f"[AppErrorReconstructor] Reconstructed {len(hierarchical)} root parameters")
        return hierarchical
    
    def _insert_into_hierarchy(self, hierarchical: Dict, path_parts: List[str], 
                              param: Dict):
        """
        Insert a parameter into the hierarchical structure.
        
        Creates nested structure like:
        {
            "app_name": {
                "parameter": "app_name",
                "metrics": {...},
                "levelone": [
                    {
                        "parameter": "error_type_1",
                        "metrics": {...},
                        "leveltwo": [
                            {
                                "parameter": "error_detail_1",
                                "metrics": {...}
                            }
                        ]
                    }
                ]
            }
        }
        """
        if not path_parts:
            return
        
        root = path_parts[0]
        
        # Initialize root if needed
        if root not in hierarchical:
            hierarchical[root] = {
                'parameter': root,
                'metrics': {}
            }
        
        # If this is a root parameter (no children)
        if len(path_parts) == 1:
            hierarchical[root]['metrics'] = self._extract_metrics(param)
        else:
            # Build nested structure
            current_level = hierarchical[root]
            
            # Navigate/create the hierarchy
            for i, part in enumerate(path_parts[1:], 1):
                level_name = self._get_level_name(i)
                
                # Initialize level array if needed
                if level_name not in current_level:
                    current_level[level_name] = []
                
                # Find or create entry at this level
                level_entry = None
                for entry in current_level[level_name]:
                    if entry.get('parameter') == part:
                        level_entry = entry
                        break
                
                if not level_entry:
                    level_entry = {
                        'parameter': part,
                        'metrics': {}
                    }
                    current_level[level_name].append(level_entry)
                
                # If this is the final part, add metrics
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
        Extract and format metrics from parameter data.
        
        Maps fields to schema-compliant names.
        """
        if 'metrics' in param and isinstance(param['metrics'], dict):
            return self.clean_numpy_types(param['metrics'])
        
        # Build metrics from individual fields
        metrics = {}
        
        # Field mappings for schema compliance
        field_mappings = {
            'base_affected_count': 'base_device_count',
            'base_device_count': 'base_device_count',
            'compare_affected_count': 'compare_device_count',
            'compare_device_count': 'compare_device_count',
            'base_metrics': 'base_percentage',
            'base_percentage': 'base_percentage',
            'compare_metrics': 'compare_percentage',
            'compare_percentage': 'compare_percentage',
            'percentage_diff': 'percentage_diff',
            'moving_average': 'moving_average',
            'std_dev': 'std_dev',
            'decision': 'decision',
            'difference': 'difference',
            'tickets': 'tickets'
        }
        
        # Apply field mappings
        for source_field, target_field in field_mappings.items():
            if source_field in param:
                value = param[source_field]
                # Round numeric values
                if isinstance(value, (int, float)) and 'count' not in target_field:
                    value = round(value, 4)
                metrics[target_field] = self.clean_numpy_types(value)
        
        # Don't include error_code in metrics - it's redundant with parameter name

        return metrics
    
    def _create_flat_structure(self, flat_parameters: List[Dict]) -> Dict[str, Any]:
        """
        Create a simple flat structure when no hierarchy is present.
        
        This is used for non-hierarchical app error data.
        """
        result = {}
        
        for param in flat_parameters:
            error_code = param.get('error_code', param.get('parameter', 'unknown'))
            result[error_code] = {
                'parameter': 'app_errors',
                'metrics': self._extract_metrics(param)
            }
        
        return result
    
    def reconstruct_for_storage(self, decision_results: Dict[str, Any]) -> Dict[str, Any]:
        """
        Reconstruct the decision results for storage in the proper hierarchical format.
        
        This method is specifically for preparing results for database storage.
        """
        if not decision_results:
            return {}
        
        # Check if we have the app_errors structure
        if 'parameters' in decision_results and 'app_errors' in decision_results['parameters']:
            app_error_params = decision_results['parameters']['app_errors']
            
            if 'marker_decisions' in app_error_params:
                # Reconstruct from flat marker decisions
                hierarchical_params = self.reconstruct_from_flat_parameters(
                    app_error_params['marker_decisions']
                )
                
                # Preserve the overall structure but update parameters
                decision_results['parameters'] = hierarchical_params
                
                # Add summary statistics at root level
                decision_results['summary'] = {
                    'markers_analyzed': app_error_params.get('markers_analyzed', 0),
                    'no_go_markers': app_error_params.get('no_go_markers', 0)
                }
        
        return decision_results