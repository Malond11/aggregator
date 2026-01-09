"""
Schema Mapper for Universal Schema Reconstructor

Maps fields between different input schemas and the standard ATA output schema.
Supports automatic detection of schema types and custom field mappings per feature.
"""

from typing import Dict, Any, Optional, List, Tuple
import re
from enum import Enum
from src.utils.logger import logger


class SchemaType(Enum):
    """Enumeration of supported schema types."""
    STANDARD = "standard"           # Modern daily_metrics schema
    LEGACY = "legacy"               # Old schema with 'all_fields', 'count'
    HIERARCHICAL = "hierarchical"   # Already has levelone/leveltwo structure
    FLAT_ANALYSIS = "flat_analysis" # Flat analysis results with metric_path
    CUSTOM = "custom"               # Feature-specific custom schema


class SchemaMapper:
    """
    Maps fields between different schemas and the standard ATA schema.

    This class handles:
    - Field name transformations
    - Value type conversions
    - Schema detection
    - Feature-specific mappings
    """

    def __init__(self, feature: Optional[str] = None):
        """
        Initialize the schema mapper.

        Args:
            feature: Optional feature name for feature-specific mappings
        """
        self.feature = feature
        self.logger = logger

        # Define field mappings for different schema types
        self.field_mappings = self._initialize_field_mappings()

        # Feature-specific overrides
        self.feature_mappings = self._initialize_feature_mappings()

    def _initialize_field_mappings(self) -> Dict[str, Dict[str, str]]:
        """Initialize standard field mappings for different schema types."""
        return {
            'standard': {
                # Input metrics -> ATA metrics
                'device_reported': 'base_device_count',
                'total_reported': 'compare_device_count',
                'metrics_average': 'base_percentage',
                'metrics_percentage': 'metrics_percentage',
                'metrics_sum': 'base_moving_average',  # Approximation
                'metrics_50_percentile': 'base_standard_deviation',  # Approximation
            },
            'legacy': {
                # Legacy fields -> ATA fields
                'count': 'base_device_count',
                'all_fields': 'version',
                'code': 'metric_path',
                'insert_day': 'metrics_date',
                'percentage': 'base_percentage',
            },
            'analysis': {
                # Analysis results -> ATA metrics
                'base_affected_count': 'base_device_count',
                'compare_affected_count': 'compare_device_count',
                'base_metrics': 'base_percentage',
                'compare_metrics': 'compare_percentage',
                'percentage_diff': 'metrics_percentage',
                'moving_average': 'base_moving_average',
                'std_dev': 'base_standard_deviation',
                'base_moving_average': 'base_moving_average',
                'base_standard_deviation': 'base_standard_deviation',
                'decision': 'decision',
                'tickets': 'tickets',
            },
            'attributes': {
                # Input attributes -> ATA attributes
                'imageName': 'base_image_name',
                'version': 'base_version',
                'model': 'model',
                'cmts_type': 'cmts_type',
                'partner': 'partner',
                'region': 'region',
                'division': 'division',
                'tenure': 'tenure',
                'platform': 'platform',
                'xconf_group': 'xconf_group',
            }
        }

    def _initialize_feature_mappings(self) -> Dict[str, Dict[str, str]]:
        """Initialize feature-specific field mappings."""
        return {
            'cir': {
                'cir_percentage': 'base_percentage',
                'marker': 'parameter',
                'cir_decision': 'decision',
            },
            'crashes': {
                'crash_count': 'base_device_count',
                'crash_percentage': 'base_percentage',
                'process_name': 'parameter',
            },
            'speed_test': {
                'speed_metrics': 'base_percentage',
                'protocol': 'parameter',
                'performance_range': 'marker',
            },
            'web_config': {
                'error_count': 'base_device_count',
                'error_percentage': 'base_percentage',
                'error_code': 'parameter',
            },
            'subprocess': {
                'cpu_usage': 'base_percentage',
                'memory_usage': 'compare_percentage',
                'process': 'parameter',
            }
        }

    def detect_schema_type(self, data: Any) -> SchemaType:
        """
        Automatically detect the schema type of input data.

        Args:
            data: Input data (dict, list, or DataFrame)

        Returns:
            Detected SchemaType
        """
        # Handle list of parameters
        if isinstance(data, list):
            if not data:
                return SchemaType.FLAT_ANALYSIS

            sample = data[0] if data else {}

            # Check for metric_path (flat analysis results)
            if 'metric_path' in sample:
                return SchemaType.FLAT_ANALYSIS

            # Check for legacy fields
            if 'all_fields' in sample or 'count' in sample:
                return SchemaType.LEGACY

            return SchemaType.STANDARD

        # Handle dictionary
        elif isinstance(data, dict):
            # Check for hierarchical structure
            if 'parameters' in data:
                params = data.get('parameters', {})
                # Check if any parameter has levelone/leveltwo
                for key, value in params.items():
                    if isinstance(value, dict):
                        if 'levelone' in value or 'leveltwo' in value:
                            return SchemaType.HIERARCHICAL

            # Check for standard fields
            if 'metrics_date' in data and 'attributes' in data:
                return SchemaType.STANDARD

            # Check for legacy fields
            if 'all_fields' in data or 'count' in data:
                return SchemaType.LEGACY

        # Default to standard
        return SchemaType.STANDARD

    def map_field(self, source_field: str, schema_type: SchemaType = SchemaType.STANDARD) -> str:
        """
        Map a source field name to the target ATA field name.

        Args:
            source_field: Source field name
            schema_type: Type of source schema

        Returns:
            Mapped field name for ATA schema
        """
        # Check feature-specific mappings first
        if self.feature and self.feature in self.feature_mappings:
            feature_map = self.feature_mappings[self.feature]
            if source_field in feature_map:
                return feature_map[source_field]

        # Check schema-specific mappings
        schema_key = schema_type.value if schema_type != SchemaType.FLAT_ANALYSIS else 'analysis'
        if schema_key in self.field_mappings:
            schema_map = self.field_mappings[schema_key]
            if source_field in schema_map:
                return schema_map[source_field]

        # Check all mappings (fallback)
        for mapping_type in self.field_mappings.values():
            if source_field in mapping_type:
                return mapping_type[source_field]

        # Return original field if no mapping found
        return source_field

    def map_metrics(self, source_metrics: Dict[str, Any], schema_type: SchemaType = SchemaType.STANDARD) -> Dict[str, Any]:
        """
        Map source metrics to ATA metrics schema.

        Args:
            source_metrics: Source metrics dictionary
            schema_type: Type of source schema

        Returns:
            Mapped metrics following ATA schema
        """
        mapped_metrics = {}

        # Map each field
        for source_field, value in source_metrics.items():
            target_field = self.map_field(source_field, schema_type)

            # Skip if already mapped
            if target_field not in mapped_metrics:
                mapped_metrics[target_field] = value

        # Ensure required fields have defaults
        required_fields = {
            'base_device_count': 0,
            'compare_device_count': 0,
            'metrics_percentage': 0.0,
            'base_percentage': 0.0,
            'compare_percentage': 0.0,
            'base_moving_average': 0.0,
            'base_standard_deviation': 0.0,
            'decision': 'Go',
            'tickets': 'n/a'
        }

        for field, default in required_fields.items():
            if field not in mapped_metrics:
                mapped_metrics[field] = default

        # Handle special conversions
        mapped_metrics = self._apply_special_conversions(mapped_metrics, source_metrics)

        return mapped_metrics

    def _apply_special_conversions(self, mapped_metrics: Dict[str, Any], source_metrics: Dict[str, Any]) -> Dict[str, Any]:
        """
        Apply special conversions and calculations for specific fields.

        Args:
            mapped_metrics: Already mapped metrics
            source_metrics: Original source metrics

        Returns:
            Metrics with special conversions applied
        """
        # Calculate metrics_percentage if not present
        if mapped_metrics.get('metrics_percentage') == 0.0:
            base = mapped_metrics.get('base_device_count', 0)
            compare = mapped_metrics.get('compare_device_count', 0)
            if base > 0:
                mapped_metrics['metrics_percentage'] = ((compare - base) / base) * 100.0
            elif compare > 0:
                mapped_metrics['metrics_percentage'] = 100.0

        # Copy statistical fields if present in source
        if 'moving_average' in source_metrics and 'base_moving_average' not in mapped_metrics:
            mapped_metrics['base_moving_average'] = source_metrics['moving_average']

        if 'std_dev' in source_metrics and 'base_standard_deviation' not in mapped_metrics:
            mapped_metrics['base_standard_deviation'] = source_metrics['std_dev']

        # Ensure legacy fields are also present
        mapped_metrics['moving_average'] = mapped_metrics.get('base_moving_average', 0.0)
        mapped_metrics['std_dev'] = mapped_metrics.get('base_standard_deviation', 0.0)

        return mapped_metrics

    def map_attributes(self, source_attributes: Dict[str, Any], vtc_entry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Map source attributes to ATA attributes schema.

        Args:
            source_attributes: Source attributes dictionary
            vtc_entry: Optional VTC entry for additional context

        Returns:
            Mapped attributes following ATA schema
        """
        mapped_attributes = {}

        # Map each field
        for source_field, value in source_attributes.items():
            target_field = self.map_field(source_field, SchemaType.STANDARD)
            mapped_attributes[target_field] = value

        # Add VTC-derived attributes if available
        if vtc_entry:
            mapped_attributes.update({
                'base_version': vtc_entry.get('base_version', ''),
                'compare_version': vtc_entry.get('compare_version', ''),
                'base_image_name': vtc_entry.get('base_version', ''),
                'compare_image_name': vtc_entry.get('compare_version', ''),
                'base_total_count': vtc_entry.get('base_total_device_count', 0),
                'compare_total_count': vtc_entry.get('compare_total_device_count', 0),
            })

        # Ensure required fields have defaults
        required_fields = {
            'base_image_name': '',
            'compare_image_name': '',
            'model': '',
            'base_version': '',
            'compare_version': '',
            'cmts_type': '',
            'partner': '',
            'region': '',
            'division': '',
            'tenure': '',
            'base_total_count': 0,
            'compare_total_count': 0
        }

        for field, default in required_fields.items():
            if field not in mapped_attributes:
                mapped_attributes[field] = default

        return mapped_attributes

    def extract_hierarchy_info(self, metric_path: str) -> Tuple[List[str], int]:
        """
        Extract hierarchy information from a metric path.

        Args:
            metric_path: Path like 'crashes/process_1234/error_5678'

        Returns:
            Tuple of (path_parts, hierarchy_level)
        """
        if not metric_path:
            return [], 0

        # Split by common delimiters
        parts = re.split(r'[/\\|>]', metric_path)
        parts = [p.strip() for p in parts if p.strip()]

        return parts, len(parts) - 1 if parts else 0

    def is_hierarchical_data(self, data: Any) -> bool:
        """
        Check if data already has hierarchical structure.

        Args:
            data: Input data to check

        Returns:
            True if data has levelone/leveltwo structure
        """
        if isinstance(data, dict):
            # Check parameters
            if 'parameters' in data:
                for param in data['parameters'].values():
                    if isinstance(param, dict):
                        if any(key in param for key in ['levelone', 'leveltwo', 'levelthree']):
                            return True

        return False

    def normalize_parameter_name(self, name: str) -> str:
        """
        Normalize parameter names for consistency.

        Args:
            name: Raw parameter name

        Returns:
            Normalized parameter name
        """
        # Remove special characters
        name = re.sub(r'[^\w\s-]', '', name)
        # Replace spaces with underscores
        name = name.replace(' ', '_')
        # Convert to lowercase
        name = name.lower()

        return name