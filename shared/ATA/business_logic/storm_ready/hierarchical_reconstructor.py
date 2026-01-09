#!/usr/bin/env python3
"""
Hierarchical Reconstructor for Storm Ready Feature.

This module handles the reconstruction of hierarchical storm ready data,
transforming flat analysis results back into the nested structure.
"""

from typing import Dict, List, Any, Optional
import logging
import numpy as np
from src.utils.logger import logger as powertools_logger


class StormReadyHierarchicalReconstructor:
    """
    Reconstructs hierarchical structure for storm ready analysis results.

    Storm ready data has a levelone hierarchy:
    - Root level: WAN Failover, Gateway Failover, etc.
    - Level one: Success, Failure, Flips
    """

    def __init__(self, logger: Optional[logging.Logger] = None):
        """Initialize the hierarchical reconstructor."""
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

    def reconstruct_from_flat_parameters(
        self,
        flat_parameters: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from flat storm ready results.

        Args:
            flat_parameters: List of flat marker results with metric_path

        Returns:
            Dictionary with reconstructed hierarchical structure:
            {
                "WAN Failover": {
                    "parameter": "WAN Failover",
                    "metrics": {...},
                    "levelone": [
                        {
                            "parameter": "Success",
                            "metrics": {...}
                        },
                        {
                            "parameter": "Failure",
                            "metrics": {...}
                        }
                    ]
                }
            }
        """
        self.log(f"[StormReadyReconstructor] Starting hierarchical reconstruction")

        if not flat_parameters:
            self.log("No parameters to reconstruct", "warning")
            return {}

        self.log(f"Reconstructing hierarchy for {len(flat_parameters)} storm ready markers")

        # Check if we have metric_path information
        has_metric_paths = any(param.get('metric_path') for param in flat_parameters)

        if not has_metric_paths:
            self.log("No metric_path information, returning flat structure", "warning")
            return self._create_flat_structure(flat_parameters)

        # Group results by root parameter
        hierarchical = {}

        for param in flat_parameters:
            # Parse the metric path (e.g., "WAN Failover/Success")
            metric_path = param.get('metric_path', '')

            if not metric_path:
                continue

            # Handle both hierarchical paths and flat markers
            if '/' in metric_path:
                path_parts = metric_path.split('/')
            else:
                # Flat structure - treat as single-level
                path_parts = [metric_path]

            # Build nested structure based on path
            self._insert_into_hierarchy(hierarchical, path_parts, param)

        self.log(f"[StormReadyReconstructor] Reconstructed {len(hierarchical)} root parameters")
        return hierarchical

    def _insert_into_hierarchy(self, hierarchical: Dict, path_parts: List[str],
                               param: Dict):
        """
        Insert a parameter into the hierarchical structure.

        Creates nested structure like:
        {
            "WAN Failover": {
                "parameter": "WAN Failover",
                "metrics": {...},
                "levelone": [
                    {
                        "parameter": "Success",
                        "metrics": {...}
                    },
                    {
                        "parameter": "Failure",
                        "metrics": {...}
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
            # Build nested structure for levelone
            current_level = hierarchical[root]

            # Storm ready only has levelone (no deeper levels)
            level_name = 'levelone'

            # Initialize level array if needed
            if level_name not in current_level:
                current_level[level_name] = []

            # Get the levelone parameter name
            levelone_param = path_parts[1]

            # Find or create entry at this level
            level_entry = None
            for entry in current_level[level_name]:
                if entry.get('parameter') == levelone_param:
                    level_entry = entry
                    break

            if not level_entry:
                level_entry = {
                    'parameter': levelone_param,
                    'metrics': {}
                }
                current_level[level_name].append(level_entry)

            # Add metrics to the levelone entry
            level_entry['metrics'] = self._extract_metrics(param)

        # After adding all levelone, aggregate to root
        if root in hierarchical and 'levelone' in hierarchical[root]:
            levelone_entries = hierarchical[root]['levelone']
            if levelone_entries:
                # Aggregate metrics from levelone to root
                aggregated_metrics = self._aggregate_levelone_metrics(levelone_entries)
                root_metrics = hierarchical[root].setdefault('metrics', {})

                for key, value in aggregated_metrics.items():
                    if key not in root_metrics or not root_metrics.get(key):
                        root_metrics[key] = value

    def _extract_metrics(self, param: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract and format metrics from parameter data.

        Maps fields to schema-compliant names.
        """
        if 'metrics' in param and isinstance(param['metrics'], dict):
            return self.clean_numpy_types(param['metrics'])

        # Build metrics from individual fields
        metrics = {}

        # Field mappings for schema compliance
        # ONLY include fields that are allowed in the final schema
        field_mappings = {
            'base_affected_count': 'base_device_count',
            'base_device_count': 'base_device_count',
            'compare_affected_count': 'compare_device_count',
            'compare_device_count': 'compare_device_count',
            'base_metrics': 'base_percentage',
            'base_percentage': 'base_percentage',
            'compare_metrics': 'compare_percentage',
            'compare_percentage': 'compare_percentage',
            'metrics_percentage': 'metrics_percentage',
            'base_moving_average': 'base_moving_average',
            'base_standard_deviation': 'base_standard_deviation',
            'moving_average': 'moving_average',
            'std_dev': 'std_dev',
            'decision': 'decision',
            'tickets': 'tickets',
            'difference': 'difference'
            # REMOVED: 'reason' and 'comparison_type' - not allowed in schema
        }

        # Apply field mappings
        for source_field, target_field in field_mappings.items():
            if source_field in param:
                value = param[source_field]
                # Round numeric values
                if isinstance(value, (int, float)) and 'count' not in target_field:
                    value = round(value, 4)
                metrics[target_field] = self.clean_numpy_types(value)

        # Ensure required fields have defaults
        if 'tickets' not in metrics:
            metrics['tickets'] = 'n/a'

        # Ensure numeric fields are present with defaults
        numeric_defaults = {
            'metrics_percentage': 0.0,
            'base_moving_average': 0.0,
            'base_standard_deviation': 0.0,
            'moving_average': 0.0,
            'std_dev': 0.0,
            'difference': 0.0
        }

        for field, default_value in numeric_defaults.items():
            if field not in metrics:
                metrics[field] = default_value

        return metrics

    def _aggregate_levelone_metrics(
        self,
        levelone_entries: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Aggregate metrics from levelone entries to create root metrics.

        Storm ready specific logic:
        - Sum device counts from all levelone
        - Aggregate decisions (any No Go → No Go)
        - Calculate overall percentage change
        """
        if not levelone_entries:
            return {}

        # Sum metrics from all levelone entries
        total_base_count = 0
        total_compare_count = 0
        decisions = []

        for entry in levelone_entries:
            metrics = entry.get('metrics', {})
            total_base_count += metrics.get('base_device_count', 0)
            total_compare_count += metrics.get('compare_device_count', 0)
            decisions.append(metrics.get('decision', 'UNSET'))

        # Calculate percentage change
        if total_base_count > 0:
            metrics_percentage = ((total_compare_count - total_base_count) / total_base_count) * 100
        else:
            metrics_percentage = 0.0 if total_compare_count == 0 else 100.0

        # Aggregate decision
        no_go_count = decisions.count('No Go')
        go_count = decisions.count('Go')
        unset_count = decisions.count('UNSET')

        if no_go_count > 0:
            aggregated_decision = 'No Go'  # Any failure means overall failure
        elif go_count == len(decisions):
            aggregated_decision = 'Go'  # All success means overall success
        elif unset_count == len(decisions):
            aggregated_decision = 'UNSET'  # All unset
        else:
            aggregated_decision = 'Requires Investigation'  # Mixed results

        self.log(
            f"Aggregated decision from {len(decisions)} levelone: {aggregated_decision} "
            f"(Go={go_count}, No Go={no_go_count}, UNSET={unset_count})",
            "debug"
        )

        return {
            'base_device_count': total_base_count,
            'compare_device_count': total_compare_count,
            'metrics_percentage': round(metrics_percentage, 4),
            'base_moving_average': 0.0,
            'base_standard_deviation': 0.0,
            'moving_average': 0.0,
            'std_dev': 0.0,
            'difference': round(metrics_percentage, 4),
            'decision': aggregated_decision,
            'tickets': 'n/a'
        }

    def _create_flat_structure(self, flat_parameters: List[Dict]) -> Dict[str, Any]:
        """
        Create a simple flat structure when no hierarchy is present.

        This is used for non-hierarchical storm ready data.
        """
        result = {}

        for param in flat_parameters:
            marker = param.get('metric_path', param.get('parameter', 'unknown'))
            result[marker] = {
                'parameter': marker,
                'metrics': self._extract_metrics(param)
            }

        return result

    def flatten_hierarchical_data(
        self,
        hierarchical_data: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Flatten hierarchical storm ready data for analysis.

        Converts nested structure to flat list with metric_path.
        """

        flat_results = []

        for doc in hierarchical_data:
            if 'parameters' not in doc:
                continue

            for param_name, param_data in doc['parameters'].items():
                if not isinstance(param_data, dict):
                    continue

                # Check if this has levelone data
                if 'levelone' in param_data and param_data['levelone']:
                    # Process hierarchical data
                    for levelone in param_data['levelone']:
                        if not isinstance(levelone, dict):
                            continue

                        metric_path = f"{param_name}/{levelone.get('parameter', 'unknown')}"

                        flat_entry = {
                            'metric_path': metric_path,
                            'metrics_date': doc.get('metrics_date'),
                            'version': doc.get('attributes', {}).get('imageName', ''),
                            'partner': doc.get('attributes', {}).get('partner', ''),
                            'platform': doc.get('rdk_type', 'rdkb'),
                            'xconf_group': doc.get('xconf_group', 'unknown')
                        }

                        # Add metrics
                        if 'metrics' in levelone:
                            metrics = levelone['metrics']
                            flat_entry.update({
                                'device_reported': metrics.get('device_reported', 0),
                                'total_reported': metrics.get('total_reported', 0),
                                'metrics_percentage': metrics.get('metrics_percentage', 0.0),
                                'metrics_average': metrics.get('metrics_average', 0.0)
                            })

                        flat_results.append(flat_entry)

                else:
                    # Flat data (no levelone)
                    flat_entry = {
                        'metric_path': param_name,
                        'metrics_date': doc.get('metrics_date'),
                        'version': doc.get('attributes', {}).get('imageName', ''),
                        'partner': doc.get('attributes', {}).get('partner', ''),
                        'platform': doc.get('rdk_type', 'rdkb'),
                        'xconf_group': doc.get('xconf_group', 'unknown')
                    }

                    # Add metrics from root level
                    if 'metrics' in param_data:
                        metrics = param_data['metrics']
                        flat_entry.update({
                            'device_reported': metrics.get('device_reported', 0),
                            'total_reported': metrics.get('total_reported', 0),
                            'metrics_percentage': metrics.get('metrics_percentage', 0.0),
                            'metrics_average': metrics.get('metrics_average', 0.0)
                        })

                    flat_results.append(flat_entry)

        self.logger.info(f"Flattened {len(hierarchical_data)} docs to {len(flat_results)} markers")

        return flat_results