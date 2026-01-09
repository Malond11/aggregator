#!/usr/bin/env python3
"""
Unified Hierarchical Processor for ATA System

This module provides a single source of truth for processing hierarchical data across all ATA features.
It handles multiple schema formats and provides consistent output regardless of input structure.

Key Features:
- Automatic schema detection (Type 1: nested levels, Type 2: sibling levels)
- Unified flattening for all schema types
- Reconstruction to standard ATA format
- No fallback logic - fail fast on unknown schemas
- Feature-agnostic design
"""

from typing import Dict, List, Any, Optional, Tuple, Union
from enum import Enum
import pandas as pd
from dataclasses import dataclass
import numpy as np
from datetime import datetime

from src.utils.logger import logger, log_operation


class SchemaType(Enum):
    """Enumeration of supported schema types for hierarchical data."""
    FLAT = "flat"
    NESTED_LEVELS = "nested_levels"  # Type 1: levels inside metrics
    SIBLING_LEVELS = "sibling_levels"  # Type 2: levels as siblings to metrics
    UNKNOWN = "unknown"


class HierarchicalProcessingError(Exception):
    """Custom exception for hierarchical processing failures."""
    pass


class UnifiedHierarchicalProcessor:
    """
    Unified processor for handling hierarchical data across all ATA features.
    
    This processor automatically detects schema types and provides consistent
    processing regardless of input format. Output always conforms to ATA_new_schema.json
    with levels as siblings to metrics.
    """
    
    def __init__(self, logger: None = None):
        """
        Initialize the unified hierarchical processor.
        
        Args:
            logger: Optional logger instance for structured logging
        """
        self.logger = logger
        self.level_names = ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']
        self.required_metric_fields = {
            'base_device_count': int,
            'compare_device_count': int,
            'metrics_percentage': float,
            'base_percentage': float,
            'compare_percentage': float,
            'base_moving_average': float,
            'base_standard_deviation': float,
            'decision': str,
            'tickets': str,
            # Additional fields for API compatibility (required by ATAResultSchema)
            'moving_average': float,
            'std_dev': float,
            'difference': float
        }

    @staticmethod
    def _normalize_parameter_value(value: Any) -> str:
        """Normalize parameter tokens to trimmed strings for consistent serialization."""
        if value is None:
            return ""
        if isinstance(value, str):
            token = value.strip()
        else:
            token = str(value).strip()
        if not token or token.lower() == "nan":
            return ""
        return token
    
    def detect_schema_type(self, parameters: Dict[str, Any]) -> SchemaType:
        """
        Automatically detect which schema type the daily_metrics document uses.
        
        This is critical for proper processing of hierarchical data.
        NO FALLBACK LOGIC - If schema is unknown, FAIL FAST!
        
        Args:
            parameters: Parameters dict from daily_metrics document
            
        Returns:
            SchemaType enum indicating the detected schema type
        """
        # Check sample parameter
        for param_key, param_value in parameters.items():
            if isinstance(param_value, dict) and 'metrics' in param_value:
                metrics = param_value['metrics']
                
                # Type 1: Check if levels are INSIDE metrics object
                # Example: metrics.levelone exists
                if isinstance(metrics, dict):
                    for level_name in self.level_names:
                        if level_name in metrics:
                            self.logger.info(
                                f"Detected NESTED_LEVELS schema - found '{level_name}' inside metrics",
                                extra={
                                    "schema_type": "NESTED_LEVELS",
                                    "parameter": param_key,
                                    "level_found": level_name
                                }
                            )
                            return SchemaType.NESTED_LEVELS
                
                # Type 2: Check if levels are OUTSIDE metrics (siblings)
                # Example: param_value.levelone exists (not inside metrics)
                for level_name in self.level_names:
                    if level_name in param_value and level_name not in metrics:
                        self.logger.info(
                            f"Detected SIBLING_LEVELS schema - found '{level_name}' as sibling to metrics",
                            extra={
                                "schema_type": "SIBLING_LEVELS", 
                                "parameter": param_key,
                                "level_found": level_name
                            }
                        )
                        return SchemaType.SIBLING_LEVELS
                
                # No hierarchical levels found - flat schema
                return SchemaType.FLAT
        
        # Could not determine schema type
        self.logger.error(
            "Unable to detect schema type from parameters",
            extra={"parameters_keys": list(parameters.keys())}
        )
        return SchemaType.UNKNOWN
    
    def flatten_hierarchical_data(self, daily_metrics_docs: List[Dict], feature: str = None) -> pd.DataFrame:
        """
        Main entry point for flattening hierarchical data.
        
        Automatically detects schema type and routes to appropriate flattening method.
        NO FALLBACK - fails fast if schema type is unknown.
        
        Args:
            daily_metrics_docs: List of daily_metrics documents to flatten
            feature: Optional feature name for logging context
            
        Returns:
            Flattened DataFrame with metric_path and metric_level columns
            
        Raises:
            HierarchicalProcessingError: If schema type cannot be detected
        """
        if not daily_metrics_docs:
            return pd.DataFrame()
        
        all_rows = []
        
        for doc in daily_metrics_docs:
            doc_id = doc.get('_id', 'unknown')
            parameters = doc.get('parameters', {})
            
            # Detect schema type
            schema_type = self.detect_schema_type(parameters)
            
            if schema_type == SchemaType.UNKNOWN:
                # NO FALLBACK - FAIL IMMEDIATELY
                raise HierarchicalProcessingError(
                    f"CRITICAL: Unknown schema type detected for document {doc_id}. "
                    f"Cannot proceed with hierarchical processing. "
                    f"Check if daily_metrics schema has changed!"
                )
            
            # Extract base document info
            base_info = {
                'doc_id': str(doc_id),
                'feature': feature or doc.get('feature', 'unknown'),
                'insert_day': doc.get('insert_day'),
                'metrics_date': doc.get('metrics_date'),
                'version': doc.get('version'),
                'partner': doc.get('partner'),
                'platform': doc.get('platform', doc.get('rdk_type')),
                'region': doc.get('region'),
                'cmts_type': doc.get('cmts_type'),
                'division': doc.get('division'),
                'model': doc.get('model')
            }
            
            # Route to appropriate flattening method
            if schema_type == SchemaType.NESTED_LEVELS:
                self._flatten_nested_levels(parameters, base_info, all_rows)
            elif schema_type == SchemaType.SIBLING_LEVELS:
                self._flatten_sibling_levels(parameters, base_info, all_rows)
            else:  # FLAT
                self._flatten_flat_schema(parameters, base_info, all_rows)
        
        # Convert to DataFrame
        df = pd.DataFrame(all_rows)
        
        # Ensure required columns exist
        if 'metric_path' not in df.columns:
            df['metric_path'] = df.get('parameter', 'unknown')
        if 'metric_level' not in df.columns:
            df['metric_level'] = 0
        
        # Calculate level_count: max depth of hierarchy (0-indexed metric_level + 1 for human-readable)
        max_level = int(df['metric_level'].max()) if not df.empty and 'metric_level' in df.columns else 0
        hierarchy_level_count = max_level + 1  # Convert 0-indexed to count

        self.logger.info(
            f"Flattened {len(daily_metrics_docs)} documents into {len(df)} rows",
            extra={
                "feature": feature,
                "documents_count": len(daily_metrics_docs),
                "rows_count": len(df),
                "unique_metrics": df['metric_path'].nunique() if not df.empty else 0,
                # Top-level attribute for ES/Grafana queries
                "level_count": hierarchy_level_count
            }
        )
        
        return df
    
    def _flatten_nested_levels(self, parameters: Dict, base_info: Dict, rows: List[Dict]) -> None:
        """
        Flatten Type 1 schema where levelone/leveltwo are INSIDE metrics.
        
        Example input:
        {
            "metric_name": {
                "metrics": {
                    "device_reported": 100,
                    "levelone": [{          # <-- Inside metrics
                        "parameter": "sub1",
                        "metrics": {
                            "device_reported": 50,
                            "leveltwo": [...]   # <-- Nested inside
                        }
                    }]
                }
            }
        }
        """
        for param_key, param_value in parameters.items():
            if isinstance(param_value, dict) and 'metrics' in param_value:
                metrics = param_value['metrics']
                
                # Add root level
                row = base_info.copy()
                row.update({
                    'parameter': param_key,
                    'metric_path': param_key,
                    'metric_level': 0,
                    'device_reported': metrics.get('device_reported', 0),
                    'affected_count': metrics.get('affected_count', 0),
                    'total_count': metrics.get('total_count', 0)
                })
                # Include any additional metrics fields
                for k, v in metrics.items():
                    if k not in ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']:
                        row[k] = v
                rows.append(row)
                
                # Process nested levels INSIDE metrics
                for level_idx, level_name in enumerate(self.level_names):
                    if level_name in metrics and isinstance(metrics[level_name], list):
                        self._process_nested_level(
                            metrics[level_name], 
                            param_key, 
                            base_info,
                            rows, 
                            level=level_idx + 1
                        )
    
    def _process_nested_level(self, level_array: List[Dict], parent_path: str, 
                             base_info: Dict, rows: List[Dict], level: int) -> None:
        """Recursively process nested levels for Type 1 schema."""
        for item in level_array:
            if isinstance(item, dict) and 'parameter' in item and 'metrics' in item:
                sub_param = item['parameter']
                sub_metrics = item['metrics']
                metric_path = f"{parent_path}/{sub_param}"
                
                # Add this level's row
                row = base_info.copy()
                row.update({
                    'parameter': sub_param,
                    'metric_path': metric_path,
                    'metric_level': level,
                    'device_reported': sub_metrics.get('device_reported', 0),
                    'affected_count': sub_metrics.get('affected_count', 0),
                    'total_count': sub_metrics.get('total_count', 0)
                })
                # Include any additional metrics fields
                for k, v in sub_metrics.items():
                    if k not in self.level_names:
                        row[k] = v
                rows.append(row)
                
                # Process deeper levels if they exist INSIDE metrics
                for next_level_idx, next_level_name in enumerate(self.level_names[level:], start=level):
                    if next_level_name in sub_metrics and isinstance(sub_metrics[next_level_name], list):
                        self._process_nested_level(
                            sub_metrics[next_level_name],
                            metric_path,
                            base_info,
                            rows,
                            level=next_level_idx + 1
                        )
                        break  # Only process the first found level
    
    def _flatten_sibling_levels(self, parameters: Dict, base_info: Dict, rows: List[Dict]) -> None:
        """
        Flatten Type 2 schema where levelone/leveltwo are SIBLINGS to metrics.
        
        Example input:
        {
            "metric_name": {
                "metrics": {
                    "device_reported": 100
                },
                "levelone": [{              # <-- Sibling to metrics
                    "parameter": "sub1",
                    "metrics": {
                        "device_reported": 50
                    },
                    "leveltwo": [...]       # <-- Also sibling structure
                }]
            }
        }
        """
        for param_key, param_value in parameters.items():
            if isinstance(param_value, dict):
                # Process metrics at root
                if 'metrics' in param_value:
                    metrics = param_value['metrics']
                    row = base_info.copy()
                    row.update({
                        'parameter': param_key,
                        'metric_path': param_key,
                        'metric_level': 0,
                        'device_reported': metrics.get('device_reported', 0),
                        'affected_count': metrics.get('affected_count', 0),
                        'total_count': metrics.get('total_count', 0)
                    })
                    # Include any additional metrics fields
                    for k, v in metrics.items():
                        if k not in self.level_names:
                            row[k] = v
                    rows.append(row)
                
                # Process sibling levels OUTSIDE metrics
                for level_idx, level_name in enumerate(self.level_names):
                    if level_name in param_value and isinstance(param_value[level_name], list):
                        self._process_sibling_level(
                            param_value[level_name],
                            param_key,
                            base_info,
                            rows,
                            level=level_idx + 1,
                            level_idx=level_idx
                        )
    
    def _process_sibling_level(self, level_array: List[Dict], parent_path: str,
                              base_info: Dict, rows: List[Dict], level: int, level_idx: int) -> None:
        """Recursively process sibling levels for Type 2 schema."""
        for item in level_array:
            if isinstance(item, dict) and 'parameter' in item and 'metrics' in item:
                sub_param = item['parameter']
                sub_metrics = item['metrics']
                metric_path = f"{parent_path}/{sub_param}"
                
                # Add this level's row
                row = base_info.copy()
                row.update({
                    'parameter': sub_param,
                    'metric_path': metric_path,
                    'metric_level': level,
                    'device_reported': sub_metrics.get('device_reported', 0),
                    'affected_count': sub_metrics.get('affected_count', 0),
                    'total_count': sub_metrics.get('total_count', 0)
                })
                # Include any additional metrics fields
                for k, v in sub_metrics.items():
                    if k not in self.level_names:
                        row[k] = v
                rows.append(row)
                
                # Process deeper levels if they exist as SIBLINGS
                for next_level_idx, next_level_name in enumerate(self.level_names[level_idx + 1:], start=level_idx + 1):
                    if next_level_name in item and isinstance(item[next_level_name], list):
                        self._process_sibling_level(
                            item[next_level_name],
                            metric_path,
                            base_info,
                            rows,
                            level=next_level_idx + 1,
                            level_idx=next_level_idx
                        )
                        break  # Only process the first found level
    
    def _flatten_flat_schema(self, parameters: Dict, base_info: Dict, rows: List[Dict]) -> None:
        """Handle non-hierarchical flat schema."""
        for param_key, param_value in parameters.items():
            if isinstance(param_value, dict) and 'metrics' in param_value:
                metrics = param_value['metrics']
                row = base_info.copy()
                row.update({
                    'parameter': param_key,
                    'metric_path': param_key,
                    'metric_level': 0,
                    'device_reported': metrics.get('device_reported', 0),
                    'affected_count': metrics.get('affected_count', 0),
                    'total_count': metrics.get('total_count', 0)
                })
                # Include all metrics fields
                for k, v in metrics.items():
                    if k not in self.level_names:
                        row[k] = v
                rows.append(row)
    
    def reconstruct_hierarchical_result(self,
                                       flat_results: Union[pd.DataFrame, List[Dict]],
                                       vtc_entry: Dict,
                                       feature: str = None) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from flat results using an indexed assembly
        strategy that preserves ordering while avoiding quadratic prefix scans.
        
        Args:
            flat_results: Flattened analysis results (DataFrame or list of dicts)
            vtc_entry: VTC entry with metadata
            feature: Optional feature name for context
            
        Returns:
            Hierarchical result structure with levels as siblings to metrics
        """
        if isinstance(flat_results, pd.DataFrame):
            df = flat_results.copy()
        else:
            df = pd.DataFrame(flat_results)

        if df.empty:
            return {"parameters": {}}

        # Ensure required structural columns exist
        if 'metric_path' not in df.columns:
            df.loc[:, 'metric_path'] = df.get('parameter', '')
        df.loc[:, 'metric_path'] = df['metric_path'].fillna('').astype(str)
        metric_path_nan_mask = df['metric_path'] == 'nan'
        if metric_path_nan_mask.any():
            df.loc[metric_path_nan_mask, 'metric_path'] = ''

        if 'metric_level' not in df.columns:
            df.loc[:, 'metric_level'] = 0
        df.loc[:, 'metric_level'] = (
            pd.to_numeric(df['metric_level'], errors='coerce').fillna(0).astype(int)
        )

        if 'parameter' not in df.columns:
            df.loc[:, 'parameter'] = ''
        df.loc[:, 'parameter'] = df['parameter'].where(df['parameter'].notna(), '')
        df.loc[:, 'parameter'] = df['parameter'].apply(self._normalize_parameter_value)

        # Compute parent path using vectorized string splitting
        split_parts = df['metric_path'].str.rsplit('/', n=1)
        df.loc[:, 'parent_path'] = split_parts.str[0]
        no_parent_mask = ~df['metric_path'].str.contains('/') | (df['parent_path'] == df['metric_path'])
        if no_parent_mask.any():
            df.loc[no_parent_mask, 'parent_path'] = ''

        # Fill missing parameter names with the final segment of metric_path
        fallback_names = split_parts.str[-1].fillna('')
        fallback_names = fallback_names.apply(self._normalize_parameter_value)
        parameter_missing_mask = df['parameter'].eq('')
        if parameter_missing_mask.any():
            df.loc[parameter_missing_mask, 'parameter'] = fallback_names.loc[parameter_missing_mask]

        rows = df.to_dict('records')

        node_by_path: Dict[str, Dict[str, Any]] = {}
        parameter_by_path: Dict[str, str] = {}
        parent_by_path: Dict[str, str] = {}
        level_by_path: Dict[str, int] = {}
        root_paths: List[str] = []

        for row in rows:
            metric_path = row.get('metric_path', '') or ''
            if not metric_path:
                if self.logger:
                    self.logger.warning(
                        "Skipping row without metric_path during reconstruction",
                        extra={"feature": feature, "vtc_id": vtc_entry.get('_id')}
                    )
                continue

            if metric_path in node_by_path and self.logger:
                self.logger.debug(
                    "Duplicate metric_path encountered; overwriting node",
                    extra={"metric_path": metric_path, "feature": feature}
                )

            node_by_path[metric_path] = {"metrics": self._extract_metrics(row)}
            parameter_name = self._normalize_parameter_value(row.get('parameter'))
            if not parameter_name:
                parameter_name = self._normalize_parameter_value(metric_path.split('/')[-1])
            parameter_by_path[metric_path] = parameter_name
            parent_by_path[metric_path] = row.get('parent_path', '') or ''
            level = int(row.get('metric_level', 0))
            level_by_path[metric_path] = level

            if level == 0 and metric_path not in root_paths:
                root_paths.append(metric_path)

        if not node_by_path:
            return {"parameters": {}}

        # Attach children starting from the deepest level to preserve nested structure
        non_root_levels = sorted({lvl for lvl in level_by_path.values() if lvl > 0}, reverse=True)

        for level in non_root_levels:
            for metric_path, node in node_by_path.items():
                if level_by_path.get(metric_path) != level:
                    continue

                parent_path = parent_by_path.get(metric_path, '')
                if not parent_path:
                    if self.logger:
                        self.logger.warning(
                            "Missing parent path for non-root metric",
                            extra={
                                "metric_path": metric_path,
                                "metric_level": level,
                                "feature": feature,
                                "vtc_id": vtc_entry.get('_id')
                            }
                        )
                    continue

                parent_node = node_by_path.get(parent_path)
                if parent_node is None:
                    if self.logger:
                        self.logger.warning(
                            "Parent node not found during reconstruction",
                            extra={
                                "metric_path": metric_path,
                                "parent_path": parent_path,
                                "feature": feature,
                                "vtc_id": vtc_entry.get('_id')
                            }
                        )
                    continue

                if level > len(self.level_names):
                    if self.logger:
                        self.logger.warning(
                            "Encountered metric_level beyond supported depth",
                            extra={
                                "metric_path": metric_path,
                                "metric_level": level,
                                "feature": feature,
                                "vtc_id": vtc_entry.get('_id')
                            }
                        )
                    continue

                level_name = self.level_names[level - 1]
                child_param = parameter_by_path.get(metric_path)
                if not child_param:
                    child_param = self._normalize_parameter_value(metric_path.split('/')[-1])
                child_entry: Dict[str, Any] = {
                    "parameter": child_param,
                    "metrics": node["metrics"],
                }

                for sibling_level in self.level_names:
                    if sibling_level in node:
                        child_entry[sibling_level] = node[sibling_level]

                parent_node.setdefault(level_name, []).append(child_entry)

        # Gather root level nodes in their original order
        hierarchical_params: Dict[str, Any] = {}
        for metric_path in root_paths:
            root_node = node_by_path.get(metric_path)
            if not root_node:
                continue
            param_name = parameter_by_path.get(metric_path)
            if not param_name:
                param_name = self._normalize_parameter_value(metric_path)
            existing_param = self._normalize_parameter_value(root_node.get('parameter'))
            target_param = existing_param or param_name
            if root_node.get('parameter') != target_param:
                root_node = root_node.copy()
                root_node['parameter'] = target_param
            dict_key = param_name or target_param or metric_path
            hierarchical_params[dict_key] = root_node

        # Validate output schema before returning
        is_valid, errors = self.validate_output_schema({"parameters": hierarchical_params})
        if not is_valid:
            if self.logger:
                self.logger.error(
                    "Output schema validation failed",
                    extra={
                        "feature": feature,
                        "vtc_id": vtc_entry.get('_id'),
                        "errors": errors
                    }
                )
            raise HierarchicalProcessingError(
                f"Output schema validation failed: {'; '.join(errors)}"
            )

        return {"parameters": hierarchical_params}
    
    def _extract_metrics(self, result: Dict) -> Dict[str, Any]:
        """
        Extract and normalize metrics fields from a result row.
        
        Ensures all required fields are present with correct types.
        """
        metrics = {}
        
        # Map common field variations
        field_mappings = {
            'base_device_count': ['base_device_count', 'base_affected_count', 'base_count'],
            'compare_device_count': ['compare_device_count', 'compare_affected_count', 'compare_count'],
            'metrics_percentage': ['metrics_percentage', 'percentage_diff', 'frequency_difference'],
            'base_percentage': ['base_percentage', 'base_frequency'],
            'compare_percentage': ['compare_percentage', 'compare_frequency'],
            'base_moving_average': ['base_moving_average', 'moving_average'],
            'base_standard_deviation': ['base_standard_deviation', 'standard_deviation'],
            'decision': ['decision', 'result'],
            'tickets': ['tickets', 'ticket'],
            # Additional API compatibility fields
            'moving_average': ['moving_average', 'base_moving_average'],
            'std_dev': ['std_dev', 'base_standard_deviation', 'standard_deviation'],
            'difference': ['difference', 'percentage_diff', 'metrics_percentage']
        }
        
        # Extract mapped fields
        for standard_field, variations in field_mappings.items():
            value = None
            for variation in variations:
                if variation in result:
                    value = result[variation]
                    break
            
            # Apply type conversions and defaults
            expected_type = self.required_metric_fields[standard_field]
            if value is not None:
                if expected_type == int:
                    metrics[standard_field] = int(value) if not pd.isna(value) else 0
                elif expected_type == float:
                    float_value = float(value) if not pd.isna(value) else 0.0
                    # Round to 4 decimal places for all float fields except device counts
                    if standard_field not in ['base_device_count', 'compare_device_count']:
                        float_value = round(float_value, 4)
                    metrics[standard_field] = float_value
                else:  # str
                    metrics[standard_field] = str(value)
            else:
                # Apply defaults
                if expected_type == int:
                    metrics[standard_field] = 0
                elif expected_type == float:
                    metrics[standard_field] = 0.0
                else:  # str
                    metrics[standard_field] = "n/a" if standard_field == "tickets" else "Unknown"
        
        # Only return the required fields per ATA_new_schema.json
        # Do NOT include any additional fields
        
        return metrics
    
    def prune_empty_branches(self, hierarchical_data: Dict[str, Any], 
                           min_device_count: int = 0) -> Dict[str, Any]:
        """
        Remove branches with device_count below threshold.
        
        Args:
            hierarchical_data: Hierarchical result structure
            min_device_count: Minimum device count to keep branch
            
        Returns:
            Pruned hierarchical structure
        """
        if "parameters" not in hierarchical_data:
            return hierarchical_data
        
        pruned_params = {}
        
        for param_name, param_data in hierarchical_data["parameters"].items():
            pruned_node = self._prune_node(param_data, min_device_count)
            if pruned_node is not None:
                pruned_params[param_name] = pruned_node
        
        return {"parameters": pruned_params}
    
    def _prune_node(self, node: Dict[str, Any], min_device_count: int) -> Optional[Dict[str, Any]]:
        """Recursively prune a node and its children."""
        if "metrics" not in node:
            return None
        
        # Check if this node meets threshold
        base_count = node["metrics"].get("base_device_count", 0)
        compare_count = node["metrics"].get("compare_device_count", 0)
        
        if base_count < min_device_count and compare_count < min_device_count:
            return None
        
        # Prune children at each level
        pruned_node = {"metrics": node["metrics"].copy()}
        
        for level_name in self.level_names:
            if level_name in node:
                pruned_children = []
                for child in node[level_name]:
                    pruned_child = self._prune_node(child, min_device_count)
                    if pruned_child is not None:
                        pruned_children.append(pruned_child)
                
                if pruned_children:
                    pruned_node[level_name] = pruned_children
        
        return pruned_node
    
    def validate_output_schema(self, output: Dict) -> Tuple[bool, List[str]]:
        """
        Validate output matches ATA_new_schema.json requirements.
        
        Returns:
            Tuple of (is_valid, list_of_errors)
        """
        errors = []
        
        if "parameters" not in output:
            errors.append("Missing 'parameters' at root level")
            return False, errors
        
        for param_name, param_data in output["parameters"].items():
            errors.extend(self._validate_node(param_data, f"parameters.{param_name}"))
        
        return len(errors) == 0, errors
    
    def _validate_node(self, node: Dict[str, Any], path: str) -> List[str]:
        """Validate a single node and its children."""
        errors = []
        
        # 1. Check metrics exists and is at correct level
        if 'metrics' not in node:
            errors.append(f"{path}: Missing 'metrics' object")
            return errors  # Can't validate further without metrics
        
        metrics = node['metrics']
        
        # 2. Verify levels are SIBLINGS, not inside metrics
        for level_name in self.level_names:
            if level_name in metrics:
                errors.append(
                    f"{path}: CRITICAL ERROR - {level_name} found INSIDE metrics! "
                    f"Must be sibling to metrics per ATA_new_schema.json"
                )
        
        # 3. Check required fields with correct types
        for field, expected_type in self.required_metric_fields.items():
            if field not in metrics:
                errors.append(f"{path}.metrics: Missing required field '{field}'")
            elif not isinstance(metrics[field], expected_type):
                errors.append(
                    f"{path}.metrics.{field}: Wrong type. "
                    f"Expected {expected_type.__name__}, got {type(metrics[field]).__name__}"
                )
        
        # 4. Recursively validate children
        for level_name in self.level_names:
            if level_name in node:
                if not isinstance(node[level_name], list):
                    errors.append(f"{path}.{level_name}: Must be an array")
                else:
                    for idx, child in enumerate(node[level_name]):
                        if "parameter" not in child:
                            errors.append(f"{path}.{level_name}[{idx}]: Missing 'parameter' field")
                        child_path = f"{path}.{level_name}[{idx}]"
                        errors.extend(self._validate_node(child, child_path))
        
        return errors
    
    def validate_hierarchical_structure(self, hierarchical_data: Dict[str, Any], 
                                      max_depth: int = 5) -> Tuple[bool, List[str]]:
        """
        Validate overall hierarchical structure integrity.
        
        Args:
            hierarchical_data: Hierarchical data to validate
            max_depth: Maximum allowed nesting depth
            
        Returns:
            Tuple of (is_valid, list_of_errors)
        """
        errors = []
        
        if "parameters" not in hierarchical_data:
            errors.append("Missing 'parameters' at root level")
            return False, errors
        
        for param_name, param_data in hierarchical_data["parameters"].items():
            depth_errors = self._check_depth(param_data, param_name, 0, max_depth)
            errors.extend(depth_errors)
        
        return len(errors) == 0, errors
    
    def _check_depth(self, node: Dict[str, Any], path: str, 
                    current_depth: int, max_depth: int) -> List[str]:
        """Check nesting depth doesn't exceed maximum."""
        errors = []
        
        if current_depth > max_depth:
            errors.append(f"{path}: Exceeds maximum depth of {max_depth}")
            return errors
        
        # Check children at next level
        for level_idx, level_name in enumerate(self.level_names):
            if level_name in node and current_depth + 1 <= max_depth:
                for idx, child in enumerate(node[level_name]):
                    child_path = f"{path}.{level_name}[{idx}]"
                    errors.extend(
                        self._check_depth(child, child_path, current_depth + 1, max_depth)
                    )
        
        return errors


# Feature-specific processor classes
class WebConfigHierarchicalProcessor(UnifiedHierarchicalProcessor):
    """Web config specific hierarchical processing."""
    
    def process_telemetry_errors(self, flat_results: pd.DataFrame) -> pd.DataFrame:
        """Add any web_config specific processing if needed."""
        # Currently no special processing needed
        return flat_results


class SpeedTestHierarchicalProcessor(UnifiedHierarchicalProcessor):
    """Speed test specific hierarchical processing."""

    def process_regional_metrics(self, flat_results: pd.DataFrame) -> pd.DataFrame:
        """Add any speed_test specific processing if needed."""
        # Currently no special processing needed
        return flat_results

    def reconstruct_hierarchical_result(self,
                                       flat_results: Union[pd.DataFrame, List[Dict]],
                                       vtc_entry: Dict,
                                       feature: str = None) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure for speed_test using universal schema modules.

        This overrides the default method to use HierarchyBuilder, SmartHierarchyFixer,
        and HierarchyConsolidator for proper speed_test hierarchy without duplicates.

        Args:
            flat_results: Flattened analysis results (DataFrame or list of dicts)
            vtc_entry: VTC entry with metadata
            feature: Optional feature name for context

        Returns:
            Hierarchical result structure with levels as siblings to metrics
        """
        # Convert DataFrame to list of dicts if needed
        if isinstance(flat_results, pd.DataFrame):
            results_list = flat_results.to_dict('records')
        else:
            results_list = flat_results

        if not results_list:
            return {"parameters": {}}

        # Use our universal schema modules for speed_test
        from shared.ATA.schema.hierarchy_builder import HierarchyBuilder
        from shared.ATA.schema.smart_hierarchy_fixer import SmartHierarchyFixer
        from shared.ATA.schema.hierarchy_consolidator import HierarchyConsolidator

        # Build hierarchy using HierarchyBuilder
        builder = HierarchyBuilder(feature='speed_test')
        hierarchical_params = builder.build_hierarchy(results_list)

        if hierarchical_params:
            # Apply smart hierarchy fixer for semantic ordering
            fixer = SmartHierarchyFixer(logger=self.logger)
            fixed_params = fixer.detect_and_fix(hierarchical_params)

            # Apply hierarchy consolidator to remove duplicates
            consolidator = HierarchyConsolidator(logger=self.logger)
            hierarchical_params = consolidator.consolidate(fixed_params)

            if self.logger:
                self.logger.info(f"✅ Speed_test: Applied universal schema processing (builder → fixer → consolidator)")

        # Return in expected format
        return {
            "parameters": hierarchical_params or {}
        }


class CrashesHierarchicalProcessor(UnifiedHierarchicalProcessor):
    """Crashes specific hierarchical processing."""
    
    def process_crash_categories(self, flat_results: pd.DataFrame) -> pd.DataFrame:
        """Add any crashes specific processing if needed."""
        # Currently no special processing needed
        return flat_results


# SubprocessHierarchicalProcessor has been removed
# Subprocess now uses its own dedicated SubprocessWorkflowCoordinator
# which directly integrates with SubprocessHierarchicalReconstructor


def get_hierarchical_processor(feature: str, logger: None = None) -> UnifiedHierarchicalProcessor:
    """
    Factory function to get appropriate hierarchical processor for a feature.
    
    Args:
        feature: Feature name (web_config, speed_test, crashes, etc.)
        logger: Optional logger instance
        
    Returns:
        Appropriate hierarchical processor instance
    
    Note: subprocess feature now uses SubprocessWorkflowCoordinator directly
          and does not use this hierarchical processor system.
    """
    processors = {
        'web_config': WebConfigHierarchicalProcessor,
        'speed_test': SpeedTestHierarchicalProcessor,
        'crashes': CrashesHierarchicalProcessor,
        # subprocess removed - uses dedicated SubprocessWorkflowCoordinator
    }
    
    processor_class = processors.get(feature, UnifiedHierarchicalProcessor)
    return processor_class(logger=logger)