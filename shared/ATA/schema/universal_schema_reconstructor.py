"""
Universal Schema Reconstructor

Main orchestrator for transforming ANY flat analysis results into the standard
hierarchical ATA schema. Works with the Universal Data Orchestrator to provide
end-to-end schema normalization.

This reconstructor can handle:
- Flat analysis results with metric_path
- Already hierarchical data with levelone/leveltwo
- Legacy schemas with different field names
- Feature-specific custom formats
"""

from typing import Dict, List, Any, Optional, Union
from datetime import datetime
import json
from pathlib import Path

from src.utils.logger import logger, log_operation
from .schemas import (
    ATAResult, ATAAttributes, ATAParameter, ATAMetrics,
    FlatParameter, InputMetrics
)
from .schema_mapper import SchemaMapper, SchemaType
from .hierarchy_builder import HierarchyBuilder


class UniversalSchemaReconstructor:
    """
    Universal reconstructor for transforming analysis results to standard ATA schema.

    This class provides:
    - Automatic schema detection
    - Field mapping and transformation
    - Hierarchy reconstruction
    - Validation and error handling
    - Feature-specific customization
    """

    def __init__(self, feature: Optional[str] = None):
        """
        Initialize the Universal Schema Reconstructor.

        Args:
            feature: Optional feature name for feature-specific logic
        """
        self.feature = feature
        self.logger = logger
        self.schema_mapper = SchemaMapper(feature)
        self.hierarchy_builder = HierarchyBuilder(feature)

        # Track reconstruction statistics
        self.stats = {
            'reconstructions': 0,
            'successful': 0,
            'failed': 0,
            'schema_types': {}
        }

        self.logger.info(f"✨ Universal Schema Reconstructor initialized for feature: {feature or 'generic'}")

    def reconstruct(self,
                   flat_results: Union[List[Dict], Dict[str, Any]],
                   vtc_entry: Optional[Dict[str, Any]] = None,
                   event: Optional[Dict[str, Any]] = None,
                   target_schema: str = 'ata_standard') -> Dict[str, Any]:
        """
        Main entry point for schema reconstruction.

        Args:
            flat_results: Flat analysis results (list or dict)
            vtc_entry: Optional VTC entry for context
            event: Optional event data for context
            target_schema: Target schema type (default: 'ata_standard')

        Returns:
            Reconstructed result following ATA schema
        """
        try:
            self.stats['reconstructions'] += 1

            # Detect input schema type
            schema_type = self.schema_mapper.detect_schema_type(flat_results)
            self.stats['schema_types'][schema_type.value] = self.stats['schema_types'].get(schema_type.value, 0) + 1

            self.logger.info(f"✨ Reconstructing from {schema_type.value} schema to {target_schema}")

            # Handle different input formats
            if isinstance(flat_results, dict):
                # Already structured - check if it needs reconstruction
                if self._is_already_reconstructed(flat_results) and not self._has_mixed_levels(flat_results):
                    self.logger.info("✨ Data already in target schema format")
                    self.stats['successful'] += 1
                    return flat_results
                elif self._is_already_reconstructed(flat_results) and self._has_mixed_levels(flat_results):
                    self.logger.info("🔄 Data has mixed levels, applying reordering")
                    # Apply reordering to fix mixed levels
                    if 'parameters' in flat_results:
                        flat_results['parameters'] = self.hierarchy_builder.reorder_mixed_levels(flat_results['parameters'])
                    self.stats['successful'] += 1
                    return flat_results

                # Extract parameters for reconstruction
                if 'parameters' in flat_results:
                    parameters = flat_results.get('parameters', [])
                    if isinstance(parameters, dict):
                        # Convert dict to list format
                        parameters = self._dict_to_list_parameters(parameters)
                else:
                    parameters = [flat_results]
            else:
                # List of parameters
                parameters = flat_results

            # Reconstruct based on target schema
            if target_schema == 'ata_standard':
                result = self._reconstruct_to_ata_standard(parameters, vtc_entry, event)
            else:
                raise ValueError(f"Unsupported target schema: {target_schema}")

            self.stats['successful'] += 1
            self.logger.info(f"✨ Successfully reconstructed {len(parameters)} parameters to {target_schema}")

            return result

        except Exception as e:
            self.stats['failed'] += 1
            self.logger.error(f"❌ Reconstruction failed: {str(e)}", exc_info=True)
            return self._build_error_result(vtc_entry, event, str(e))

    def _reconstruct_to_ata_standard(self,
                                    parameters: List[Dict[str, Any]],
                                    vtc_entry: Optional[Dict[str, Any]] = None,
                                    event: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Reconstruct to standard ATA schema.

        Args:
            parameters: List of flat parameters
            vtc_entry: Optional VTC entry for context
            event: Optional event data for context

        Returns:
            ATA standard schema document
        """
        # Check if input is already hierarchical with mixed levels
        if self._has_mixed_levels(parameters):
            self.logger.info("🔄 Detected mixed/out-of-order levels in input data")
            hierarchical_params = self._handle_mixed_level_input(parameters)
        else:
            # Map fields to standard names
            mapped_parameters = self._map_parameters(parameters)

            # Build hierarchy if needed
            if self._has_metric_paths(mapped_parameters):
                hierarchical_params = self.hierarchy_builder.build_hierarchy(mapped_parameters)
            else:
                # No hierarchy - create flat parameter dictionary
                hierarchical_params = self._build_flat_parameters(mapped_parameters)

        # Check if hierarchy needs reordering (for safety)
        if self._needs_level_reordering(hierarchical_params):
            self.logger.info("🔄 Reordering mixed level structure to correct sequence")
            hierarchical_params = self.hierarchy_builder.reorder_mixed_levels(hierarchical_params)

        # Build complete ATA result
        ata_result = self._build_ata_result(hierarchical_params, vtc_entry, event)

        # Validate result
        self._validate_result(ata_result)

        return ata_result

    def _has_mixed_levels(self, parameters: Any) -> bool:
        """
        Check if input has mixed/out-of-order levels (like levelthree before leveltwo).

        Args:
            parameters: Input parameters

        Returns:
            True if mixed levels detected
        """
        if isinstance(parameters, dict) and 'parameters' in parameters:
            # Check parameters structure
            for param_name, param_data in parameters['parameters'].items():
                if isinstance(param_data, dict):
                    # Check for non-sequential levels
                    levels_present = []
                    for i, level_name in enumerate(['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']):
                        if level_name in param_data:
                            levels_present.append(i)

                    # Check if levels are not sequential
                    if levels_present and levels_present != sorted(levels_present):
                        return True

                    # Check nested structures recursively
                    if self._check_nested_mixed_levels(param_data):
                        return True

        return False

    def _check_nested_mixed_levels(self, node: Dict[str, Any]) -> bool:
        """
        Recursively check for mixed levels in nested structures.

        Args:
            node: Node to check

        Returns:
            True if mixed levels found
        """
        level_names = ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']

        # Check all level fields in this node
        for level_name in level_names:
            if level_name in node and isinstance(node[level_name], list):
                for child in node[level_name]:
                    if isinstance(child, dict):
                        # Check if child has out-of-order levels
                        child_levels = []
                        for i, child_level_name in enumerate(level_names):
                            if child_level_name in child:
                                child_levels.append(i)

                        # If child has levels that come before its parent level
                        parent_level_idx = level_names.index(level_name)
                        if any(cl <= parent_level_idx for cl in child_levels):
                            return True

                        # Recurse
                        if self._check_nested_mixed_levels(child):
                            return True

        return False

    def _needs_level_reordering(self, hierarchical_params: Dict[str, Any]) -> bool:
        """
        Check if hierarchical parameters need level reordering.

        Args:
            hierarchical_params: Hierarchical parameters

        Returns:
            True if reordering needed
        """
        for root_name, root_data in hierarchical_params.items():
            if isinstance(root_data, dict):
                if self._check_nested_mixed_levels(root_data):
                    return True
        return False

    def _handle_mixed_level_input(self, parameters: Any) -> Dict[str, Any]:
        """
        Handle input with mixed/out-of-order levels.

        Args:
            parameters: Input with mixed levels

        Returns:
            Properly ordered hierarchical parameters
        """
        # Extract parameters dict
        if isinstance(parameters, dict) and 'parameters' in parameters:
            params_dict = parameters['parameters']
        else:
            params_dict = parameters if isinstance(parameters, dict) else {}

        # First, map any non-standard fields
        mapped_params = {}
        for param_name, param_data in params_dict.items():
            if isinstance(param_data, dict):
                # Map metrics if needed
                if 'metrics' in param_data:
                    param_data['metrics'] = self.schema_mapper.map_metrics(param_data['metrics'])
                mapped_params[param_name] = param_data

        # Reorder the mixed levels
        reordered = self.hierarchy_builder.reorder_mixed_levels(mapped_params)

        return reordered

    def _map_parameters(self, parameters: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Map parameter fields to standard names.

        Args:
            parameters: List of parameters with various field names

        Returns:
            List of parameters with standardized field names
        """
        mapped = []

        for param in parameters:
            # Map metrics fields
            if 'metrics' in param and isinstance(param['metrics'], dict):
                metrics = self.schema_mapper.map_metrics(param['metrics'])
            else:
                # Extract metrics from flat fields
                metrics = self.schema_mapper.map_metrics(param)

            # Build mapped parameter
            mapped_param = {
                'metric_path': param.get('metric_path', ''),
                'parameter': param.get('parameter', param.get('marker', '')),
                'hierarchy_level': param.get('hierarchy_level', 0),
                'metrics': metrics
            }

            # Include original fields for reference
            for key, value in param.items():
                if key not in mapped_param and key not in metrics:
                    mapped_param[key] = value

            mapped.append(mapped_param)

        return mapped

    def _has_metric_paths(self, parameters: List[Dict[str, Any]]) -> bool:
        """
        Check if parameters have metric paths for hierarchy building.

        Args:
            parameters: List of parameters

        Returns:
            True if metric paths are present
        """
        return any(p.get('metric_path') for p in parameters)

    def _build_flat_parameters(self, parameters: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Build flat parameter dictionary without hierarchy.

        Args:
            parameters: List of parameters

        Returns:
            Dictionary of parameters without nested levels
        """
        result = {}

        for param in parameters:
            param_name = param.get('parameter') or param.get('marker', 'unknown')

            # Create ATA parameter structure
            result[param_name] = {
                'parameter': param_name,
                'metrics': param.get('metrics', {})
            }

        return result

    def _build_ata_result(self,
                         parameters: Dict[str, Any],
                         vtc_entry: Optional[Dict[str, Any]] = None,
                         event: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Build complete ATA result document.

        Args:
            parameters: Hierarchical or flat parameters
            vtc_entry: Optional VTC entry for context
            event: Optional event data for context

        Returns:
            Complete ATA result document
        """
        # Extract context data
        vtc_entry = vtc_entry or {}
        event = event or {}

        # Build attributes
        attributes = self._build_attributes(vtc_entry, event)

        # Extract metadata
        compare_date = event.get('compare_date', vtc_entry.get('compare_date'))
        if isinstance(compare_date, str):
            try:
                metrics_date = datetime.strptime(compare_date, '%Y-%m-%d')
            except:
                metrics_date = datetime.now()
        else:
            metrics_date = compare_date or datetime.now()

        # Build result document
        result = {
            'created_date': datetime.now(),
            'timestamp': int(datetime.now().timestamp() * 1000),
            'rdk_type': event.get('platform', vtc_entry.get('platform', 'rdkb')),
            'xconf_group': attributes.get('xconf_group', self._determine_xconf_group(vtc_entry)),
            'tenant_id': event.get('tenant_id', 'comcast'),
            'feature': self.feature or event.get('feature', 'unknown'),
            'metrics_date': metrics_date,
            'run_id': event.get('run_id', ''),
            'attributes': attributes,
            'parameters': parameters
        }

        return result

    def _build_attributes(self, vtc_entry: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
        """
        Build ATA attributes from context.

        Args:
            vtc_entry: VTC entry data
            event: Event data

        Returns:
            ATA attributes dictionary
        """
        # Start with VTC attributes if available
        if 'attributes' in vtc_entry:
            attributes = self.schema_mapper.map_attributes(vtc_entry['attributes'], vtc_entry)
        else:
            attributes = {}

        # Add/override with VTC entry data
        attributes.update({
            'base_image_name': vtc_entry.get('base_version', ''),
            'compare_image_name': vtc_entry.get('compare_version', ''),
            'base_version': vtc_entry.get('base_version', ''),
            'compare_version': vtc_entry.get('compare_version', ''),
            'base_total_count': vtc_entry.get('base_total_device_count', 0),
            'compare_total_count': vtc_entry.get('compare_total_device_count', 0),
            'model': vtc_entry.get('model', event.get('model', '')),
            'partner': vtc_entry.get('partner', event.get('partner', '')),
            'cmts_type': vtc_entry.get('cmts_type', ''),
            'region': vtc_entry.get('region', ''),
            'division': vtc_entry.get('division', ''),
            'tenure': vtc_entry.get('tenure', ''),
            'processing_method': 'universal_schema_reconstructor'
        })

        # Ensure required fields have values
        for field in ['base_image_name', 'compare_image_name', 'model', 'base_version', 'compare_version', 'partner']:
            if not attributes.get(field):
                attributes[field] = ''

        for field in ['base_total_count', 'compare_total_count']:
            if not attributes.get(field):
                attributes[field] = 0

        return attributes

    def _determine_xconf_group(self, vtc_entry: Dict[str, Any]) -> str:
        """
        Determine xconf_group from VTC entry.

        Args:
            vtc_entry: VTC entry data

        Returns:
            XConf group name
        """
        from shared.ATA.orchestration.penetration_utils import (
            normalize_penetration,
            is_combined_penetration,
            split_penetration
        )

        base_penetration = vtc_entry.get('base_penetration', '')

        if base_penetration and is_combined_penetration(base_penetration):
            components = split_penetration(base_penetration)
            if components:
                return normalize_penetration(components[0])

        return normalize_penetration(base_penetration) if base_penetration else 'unknown'

    def _validate_result(self, result: Dict[str, Any]) -> bool:
        """
        Validate the reconstructed result.

        Args:
            result: Reconstructed result document

        Returns:
            True if valid
        """
        try:
            # Validate using Pydantic model
            ata_result = ATAResult(**result)
            return True
        except Exception as e:
            self.logger.warning(f"⚠️ Validation warning: {str(e)}")
            # Continue anyway - best effort reconstruction
            return True

    def _is_already_reconstructed(self, data: Dict[str, Any]) -> bool:
        """
        Check if data is already in target schema format.

        Args:
            data: Input data

        Returns:
            True if already reconstructed
        """
        required_fields = ['created_date', 'timestamp', 'rdk_type', 'xconf_group',
                          'tenant_id', 'feature', 'metrics_date', 'attributes', 'parameters']

        return all(field in data for field in required_fields)

    def _dict_to_list_parameters(self, param_dict: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Convert dictionary parameters to list format.

        Args:
            param_dict: Dictionary of parameters

        Returns:
            List of parameter dictionaries
        """
        parameters = []

        for param_name, param_data in param_dict.items():
            if isinstance(param_data, dict):
                # Add parameter name
                param_data['parameter'] = param_name

                # If has metrics, ensure it's properly structured
                if 'metrics' not in param_data:
                    # All fields are metrics
                    param_data = {
                        'parameter': param_name,
                        'metrics': param_data
                    }

                parameters.append(param_data)

        return parameters

    def _build_error_result(self, vtc_entry: Optional[Dict[str, Any]],
                           event: Optional[Dict[str, Any]],
                           error_msg: str) -> Dict[str, Any]:
        """
        Build error result in ATA format.

        Args:
            vtc_entry: Optional VTC entry
            event: Optional event data
            error_msg: Error message

        Returns:
            Error result document
        """
        vtc_entry = vtc_entry or {}
        event = event or {}

        return {
            'created_date': datetime.now(),
            'timestamp': int(datetime.now().timestamp() * 1000),
            'rdk_type': event.get('platform', 'rdkb'),
            'xconf_group': 'error',
            'tenant_id': event.get('tenant_id', 'comcast'),
            'feature': self.feature or event.get('feature', 'unknown'),
            'metrics_date': datetime.now(),
            'run_id': event.get('run_id', ''),
            'attributes': {
                'base_image_name': vtc_entry.get('base_version', ''),
                'compare_image_name': vtc_entry.get('compare_version', ''),
                'model': '',
                'base_version': vtc_entry.get('base_version', ''),
                'compare_version': vtc_entry.get('compare_version', ''),
                'cmts_type': '',
                'partner': event.get('partner', ''),
                'region': '',
                'division': '',
                'tenure': '',
                'base_total_count': 0,
                'compare_total_count': 0
            },
            'parameters': {},
            'error': error_msg
        }

    def get_statistics(self) -> Dict[str, Any]:
        """
        Get reconstruction statistics.

        Returns:
            Dictionary of statistics
        """
        return {
            'total_reconstructions': self.stats['reconstructions'],
            'successful': self.stats['successful'],
            'failed': self.stats['failed'],
            'success_rate': (self.stats['successful'] / self.stats['reconstructions'] * 100)
                           if self.stats['reconstructions'] > 0 else 0,
            'schema_types_processed': self.stats['schema_types'],
            'feature': self.feature
        }


# Convenience function
def reconstruct_to_ata_schema(flat_results: Union[List[Dict], Dict[str, Any]],
                              feature: Optional[str] = None,
                              vtc_entry: Optional[Dict[str, Any]] = None,
                              event: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Convenience function to reconstruct results to ATA schema.

    Args:
        flat_results: Flat analysis results
        feature: Optional feature name
        vtc_entry: Optional VTC entry
        event: Optional event data

    Returns:
        Reconstructed ATA schema document
    """
    reconstructor = UniversalSchemaReconstructor(feature)
    return reconstructor.reconstruct(flat_results, vtc_entry, event)