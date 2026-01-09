"""
Hierarchy Builder for Universal Schema Reconstructor

Reconstructs nested hierarchical structures from flat metric paths.
Supports dynamic depth (0-5 levels) and handles various path formats.
"""

from typing import Dict, List, Any, Optional, Tuple
from collections import defaultdict
import re
from src.utils.logger import logger


class HierarchyBuilder:
    """
    Builds hierarchical structures from flat metric paths.

    This class handles:
    - Parsing metric paths into hierarchy levels
    - Building nested levelone through levelfive structures
    - Aggregating metrics for parent nodes
    - Handling both flat and already-hierarchical inputs
    """

    def __init__(self, feature: Optional[str] = None):
        """
        Initialize the hierarchy builder.

        Args:
            feature: Optional feature name for feature-specific logic
        """
        self.feature = feature
        self.logger = logger

        # Level names for nested structures
        self.level_names = ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']

    def build_hierarchy(self, flat_parameters: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Build hierarchical structure from flat parameters.

        Args:
            flat_parameters: List of flat parameters with metric_path

        Returns:
            Hierarchical dictionary with nested levels
        """
        if not flat_parameters:
            return {}

        # Special handling for speed_test feature
        if self.feature == 'speed_test':
            return self._build_speed_test_hierarchy(flat_parameters)

        # Group parameters by root
        root_groups = self._group_by_root(flat_parameters)

        # Build hierarchy for each root
        hierarchical = {}
        for root_name, root_params in root_groups.items():
            hierarchical[root_name] = self._build_root_hierarchy(root_name, root_params)

        return hierarchical

    def _build_speed_test_hierarchy(self, flat_parameters: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Build speed_test specific hierarchical structure.

        Speed test hierarchy:
        - Root: Download/Upload
        - Level 1: Speed tier (1 Gbps, 100 Mbps, etc.)
        - Level 2: Protocol (ipv4_download CBR, ipv6_upload E6K, etc.)
        - Level 3: Performance range (90%+, between 20%-90%, less than 20%)

        Args:
            flat_parameters: List of flat parameters

        Returns:
            Hierarchical dictionary with proper speed_test structure
        """
        self.logger.info("Building speed_test hierarchy from flat parameters")
        hierarchical = {}

        # Group parameters by their structure
        # Speed test markers follow patterns like:
        # - "ipv4_download CBR 90%+" (protocol + range)
        # - "ipv4_download CBR" (protocol only)

        # First pass: organize by Download/Upload root
        download_params = []
        upload_params = []

        for param in flat_parameters:
            marker = param.get('marker', '')
            if 'download' in marker.lower():
                download_params.append(param)
            elif 'upload' in marker.lower():
                upload_params.append(param)

        # Build Download hierarchy if we have data
        if download_params:
            hierarchical['Download'] = self._build_speed_test_root('Download', download_params)

        # Build Upload hierarchy if we have data
        if upload_params:
            hierarchical['Upload'] = self._build_speed_test_root('Upload', upload_params)

        self.logger.info(f"Built speed_test hierarchy with {len(hierarchical)} root parameters")
        return hierarchical

    def _build_speed_test_root(self, root_name: str, parameters: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Build a speed_test root parameter with proper nested levels.

        Args:
            root_name: 'Download' or 'Upload'
            parameters: All parameters under this root

        Returns:
            Root parameter with levelone/leveltwo/levelthree structure
        """
        # Create root structure
        root_struct = {
            'parameter': root_name,
            'metrics': self._aggregate_metrics(parameters),
            'levelone': []
        }

        # Group by speed tiers and protocols
        # Structure: speed_tier -> protocol -> performance_range
        speed_tier_groups = {}

        for param in parameters:
            marker = param.get('marker', '')

            # Try to extract speed tier from metric_path if available
            metric_path = param.get('metric_path', '')
            speed_tier = '1 Gbps'  # Default

            # Check if metric_path contains speed tier info (e.g., "Download/2 Gbps/...")
            if metric_path:
                path_parts = metric_path.split('/')
                # Look for speed tier patterns (e.g., "2 Gbps", "100 Mbps", "500 Mbps")
                for part in path_parts:
                    if 'Gbps' in part or 'Mbps' in part or 'Kbps' in part:
                        speed_tier = part
                        break

            # Parse the marker to extract components
            # Examples: "ipv4_download CBR 90%+", "ipv6_upload E6K between 20%-90%"
            performance_ranges = ['90%+', 'between 20%-90%', 'less than 20%']

            # Extract performance range if present
            protocol_part = marker
            range_part = None

            for perf_range in performance_ranges:
                if perf_range in marker:
                    protocol_part = marker.replace(perf_range, '').strip()
                    range_part = perf_range
                    break

            # Initialize speed tier group if needed
            if speed_tier not in speed_tier_groups:
                speed_tier_groups[speed_tier] = {}

            # Initialize protocol group if needed
            if protocol_part not in speed_tier_groups[speed_tier]:
                speed_tier_groups[speed_tier][protocol_part] = {
                    'root': None,
                    'ranges': {}
                }

            # Store the parameter in the appropriate place
            if range_part:
                speed_tier_groups[speed_tier][protocol_part]['ranges'][range_part] = param
            else:
                speed_tier_groups[speed_tier][protocol_part]['root'] = param

        # Build the hierarchy
        for speed_tier, protocol_groups in speed_tier_groups.items():
            # Create level 1 entry for this speed tier
            speed_tier_struct = {
                'parameter': speed_tier,
                'metrics': self._aggregate_metrics(parameters),  # Aggregate all params for this tier
                'leveltwo': []
            }

            # Process unique protocols (no duplicates)
            processed_protocols = set()

            for protocol_name, protocol_data in protocol_groups.items():
                if not protocol_name or protocol_name == root_name:
                    continue

                # Skip if we've already processed this protocol
                if protocol_name in processed_protocols:
                    self.logger.warning(f"Skipping duplicate protocol: {protocol_name}")
                    continue

                processed_protocols.add(protocol_name)

                # Create level 2 entry for this protocol
                protocol_struct = {
                    'parameter': protocol_name,
                    'metrics': self._extract_metrics_from_fields(
                        protocol_data['root'] if protocol_data['root'] else
                        next(iter(protocol_data['ranges'].values())) if protocol_data['ranges'] else {}
                    ),
                    'levelthree': []
                }

                # Add performance ranges as level 3 (no duplicates)
                for range_name in ['90%+', 'between 20%-90%', 'less than 20%']:
                    if range_name in protocol_data['ranges']:
                        range_param = protocol_data['ranges'][range_name]
                        range_struct = {
                            'parameter': range_name,
                            'metrics': self._extract_metrics_from_fields(range_param)
                        }
                    else:
                        # Create placeholder for missing range
                        range_struct = {
                            'parameter': range_name,
                            'metrics': {
                                'base_device_count': 0,
                                'compare_device_count': 0,
                                'base_percentage': 0.0,
                                'compare_percentage': 0.0,
                                'metrics_percentage': 0.0,
                                'base_moving_average': 0.0,
                                'base_standard_deviation': 0.0,
                                'decision': 'No Data',
                                'tickets': 'n/a'
                            }
                        }

                    protocol_struct['levelthree'].append(range_struct)

                speed_tier_struct['leveltwo'].append(protocol_struct)

            # Add the speed tier to level 1 (only if we have protocols)
            if speed_tier_struct['leveltwo']:
                root_struct['levelone'].append(speed_tier_struct)

        return root_struct

    def _group_by_root(self, flat_parameters: List[Dict[str, Any]]) -> Dict[str, List[Dict]]:
        """
        Group flat parameters by their root path component.

        Args:
            flat_parameters: List of flat parameters

        Returns:
            Dictionary mapping root names to their parameters
        """
        groups = defaultdict(list)

        for param in flat_parameters:
            # Try metric_path first
            metric_path = param.get('metric_path', '')

            # If no metric_path, try to construct from marker (for speed_test)
            if not metric_path and 'marker' in param:
                marker = param['marker']
                # For speed_test, create metric_path from marker
                # e.g., "ipv4_download CBR 90%+" -> "ipv4_download CBR/90%+"
                if self.feature == 'speed_test' and any(perf in marker for perf in ['%', 'less than', 'between']):
                    # Split marker into base and performance range
                    for perf_indicator in ['90%+', 'between 20%-90%', 'less than 20%']:
                        if perf_indicator in marker:
                            base_part = marker.replace(perf_indicator, '').strip()
                            metric_path = f"{base_part}/{perf_indicator}"
                            param['metric_path'] = metric_path  # Add it for downstream use
                            break
                if not metric_path:  # Still no metric_path
                    metric_path = marker
                    param['metric_path'] = metric_path

            if not metric_path:
                # Use parameter or marker as final fallback
                root = param.get('parameter') or param.get('marker', 'unknown')
            else:
                # Extract root from path
                path_parts = self._parse_metric_path(metric_path)
                root = path_parts[0] if path_parts else 'unknown'

            groups[root].append(param)

        return dict(groups)

    def _build_root_hierarchy(self, root_name: str, parameters: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Build hierarchy for a single root parameter.

        Args:
            root_name: Name of the root parameter
            parameters: All parameters under this root

        Returns:
            Root parameter with nested structure
        """
        # Find or create root metrics
        root_param = self._find_root_parameter(root_name, parameters)
        if not root_param:
            # Create synthetic root by aggregating children
            root_param = self._create_synthetic_root(root_name, parameters)

        # Build nested levels
        nested_structure = self._build_nested_levels(parameters, current_level=0)

        # Add nested levels to root
        for level_name, level_data in nested_structure.items():
            if level_data:  # Only add non-empty levels
                root_param[level_name] = level_data

        return root_param

    def _find_root_parameter(self, root_name: str, parameters: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Find the root parameter data from the list.

        Args:
            root_name: Name of the root parameter
            parameters: List of all parameters

        Returns:
            Root parameter dict or None
        """
        for param in parameters:
            metric_path = param.get('metric_path', '')
            path_parts = self._parse_metric_path(metric_path)

            # Check if this is the root (single component or matches root name)
            if len(path_parts) == 1 and path_parts[0] == root_name:
                return self._extract_parameter_dict(param)

            # Check by hierarchy level
            if param.get('hierarchy_level') == 0:
                return self._extract_parameter_dict(param)

        return None

    def _create_synthetic_root(self, root_name: str, children: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Create a synthetic root parameter by aggregating child metrics.

        Args:
            root_name: Name of the root parameter
            children: List of child parameters

        Returns:
            Synthetic root parameter with aggregated metrics
        """
        # Aggregate metrics from children
        aggregated_metrics = self._aggregate_metrics(children)

        return {
            'parameter': root_name,
            'metrics': aggregated_metrics
        }

    def _build_nested_levels(self, parameters: List[Dict[str, Any]], current_level: int = 0) -> Dict[str, List[Dict]]:
        """
        Build nested level structures recursively.

        Args:
            parameters: List of parameters to organize
            current_level: Current hierarchy level (0-based)

        Returns:
            Dictionary with level names as keys and parameter lists as values
        """
        if current_level >= len(self.level_names):
            return {}

        level_name = self.level_names[current_level]
        nested_structure = {}

        # Group parameters by their level
        level_groups = self._group_by_level(parameters, current_level + 1)

        if level_groups:
            level_items = []

            for path_key, level_params in level_groups.items():
                # Find or create parameter for this level
                level_param = self._find_level_parameter(path_key, level_params, current_level + 1)

                if not level_param:
                    # Create from first matching parameter
                    level_param = self._extract_parameter_dict(level_params[0])

                # Recursively build deeper levels
                deeper_params = [p for p in level_params if self._get_param_level(p) > current_level + 1]
                if deeper_params:
                    deeper_structure = self._build_nested_levels(deeper_params, current_level + 1)
                    for deeper_level_name, deeper_level_data in deeper_structure.items():
                        if deeper_level_data:
                            level_param[deeper_level_name] = deeper_level_data

                level_items.append(level_param)

            if level_items:
                nested_structure[level_name] = level_items

        return nested_structure

    def fix_semantic_content_order(self, hierarchical_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Fix semantic content ordering for speed_test data where the structure is correct
        (levelone->leveltwo->levelthree) but the content is semantically wrong.
        E.g., percentages at level2 when they should be at level3, and protocols at level3
        when they should be at level2.
        """
        if self.feature != 'speed_test':
            return hierarchical_data

        self.logger.info("🔄 Fixing semantic content ordering for speed_test")

        result = {}
        for param_name, param_data in hierarchical_data.items():
            if not isinstance(param_data, dict) or 'levelone' not in param_data:
                result[param_name] = param_data
                continue

            # Process each level1 item
            new_levelone = []
            for level1_item in param_data.get('levelone', []):
                if not isinstance(level1_item, dict):
                    new_levelone.append(level1_item)
                    continue

                # Check if content at level2 and level3 needs swapping
                if 'leveltwo' in level1_item:
                    new_leveltwo = []

                    for level2_item in level1_item.get('leveltwo', []):
                        if not isinstance(level2_item, dict):
                            new_leveltwo.append(level2_item)
                            continue

                        level2_param = level2_item.get('parameter', '')

                        # If level2 contains percentage (should be level3) AND level3 contains protocol (should be level2)
                        if '%' in level2_param and 'levelthree' in level2_item:
                            # Check level3 content
                            swapped = False
                            for level3_item in level2_item.get('levelthree', []):
                                level3_param = level3_item.get('parameter', '')

                                # If level3 has protocol keywords, swap them
                                if any(x in level3_param.lower() for x in ['ipv4', 'ipv6', 'download', 'upload', 'cbr', 'vcmts', 'e6k', 'xer10']):
                                    # Create swapped structure
                                    new_level2 = {
                                        'parameter': level3_param,  # Protocol at level2
                                        'metrics': level3_item.get('metrics', {}),
                                        'levelthree': [{
                                            'parameter': level2_param,  # Percentage at level3
                                            'metrics': level2_item.get('metrics', {})
                                        }]
                                    }
                                    new_leveltwo.append(new_level2)
                                    swapped = True
                                    self.logger.debug(f"Swapped semantic content: L2 '{level2_param}' <-> L3 '{level3_param}'")
                                    break

                            if not swapped:
                                new_leveltwo.append(level2_item)
                        else:
                            # Content seems correct, keep as-is
                            new_leveltwo.append(level2_item)

                    # Build new level1 item
                    new_level1 = level1_item.copy()
                    new_level1['leveltwo'] = new_leveltwo
                    new_levelone.append(new_level1)
                else:
                    # No level2, keep as-is
                    new_levelone.append(level1_item)

            # Build result for this parameter
            result[param_name] = param_data.copy()
            result[param_name]['levelone'] = new_levelone

        return result

    def reorder_mixed_levels(self, hierarchical_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Reorder mixed/out-of-order level structures to correct sequential order.

        This handles cases where source data has levels out of order (e.g., levelthree before leveltwo).
        It physically moves entire nested blocks to their correct positions in the hierarchy.

        Args:
            hierarchical_data: Hierarchical data with potentially mixed levels

        Returns:
            Reordered hierarchical data with correct level sequence
        """
        self.logger.info("🔄 Reordering mixed level structures")

        def detect_and_fix_mixed_levels(node: Dict[str, Any]) -> Dict[str, Any]:
            """
            Detect and fix mixed levels in a node by swapping entire blocks.

            The specific pattern we're fixing is:
            levelone -> levelthree (90%+) -> leveltwo (ipv4_download)
            Should become:
            levelone -> leveltwo (ipv4_download) -> levelthree (90%+)

            The CONTENT needs to be swapped, not just the level names.
            """
            # Create a copy to work with
            fixed_node = {
                'parameter': node.get('parameter', 'unknown'),
                'metrics': node.get('metrics', {}).copy()
            }

            # Process levelone items if they exist
            if 'levelone' in node and isinstance(node['levelone'], list):
                fixed_level1_items = []

                for level1_item in node['levelone']:
                    # Create fixed level1 item
                    fixed_level1 = {
                        'parameter': level1_item.get('parameter', 'unknown'),
                        'metrics': level1_item.get('metrics', {}).copy()
                    }

                    # Check if this level1 item has misplaced levelthree
                    if 'levelthree' in level1_item and isinstance(level1_item['levelthree'], list):
                        # This is the mixed case - levelthree directly under levelone
                        # We need to SWAP the content of levelthree and leveltwo

                        new_level2_items = []
                        new_level3_items = []

                        for level3_item in level1_item['levelthree']:
                            # The current level3 item (e.g., "90%+") should become level3
                            # But its nested leveltwo items (e.g., "ipv4_download") should become level2

                            if 'leveltwo' in level3_item and isinstance(level3_item['leveltwo'], list):
                                # Swap: leveltwo content becomes new level2
                                # and level3 content becomes new level3 under it

                                for level2_item in level3_item['leveltwo']:
                                    # This item (e.g., "ipv4_download") becomes level2
                                    new_level2 = {
                                        'parameter': level2_item.get('parameter', 'unknown'),
                                        'metrics': level2_item.get('metrics', {}).copy()
                                    }

                                    # The parent level3 item (e.g., "90%+") becomes level3 under it
                                    new_level3 = {
                                        'parameter': level3_item.get('parameter', 'unknown'),
                                        'metrics': level3_item.get('metrics', {}).copy()
                                    }

                                    # Add level3 under level2
                                    new_level2['levelthree'] = [new_level3]
                                    new_level2_items.append(new_level2)
                            else:
                                # No nested leveltwo - this might be a correctly placed level3
                                # But since it's directly under level1, it's still wrong
                                # We need more context to fix this properly
                                self.logger.warning(f"Found levelthree directly under levelone without leveltwo: {level3_item.get('parameter')}")

                        # Set the corrected structure
                        if new_level2_items:
                            fixed_level1['leveltwo'] = new_level2_items

                    # Check if there's also a proper leveltwo (in addition to the mixed one)
                    elif 'leveltwo' in level1_item and isinstance(level1_item['leveltwo'], list):
                        # No levelthree at wrong position, just copy leveltwo
                        fixed_level1['leveltwo'] = []
                        for level2_item in level1_item['leveltwo']:
                            fixed_level2 = detect_and_fix_mixed_levels(level2_item)
                            fixed_level1['leveltwo'].append(fixed_level2)

                    # Process other levels that might be present
                    for level_name in ['levelfour', 'levelfive']:
                        if level_name in level1_item and isinstance(level1_item[level_name], list):
                            fixed_level1[level_name] = level1_item[level_name]

                    fixed_level1_items.append(fixed_level1)

                fixed_node['levelone'] = fixed_level1_items

            # Process other top-level items that might exist
            for level_name in ['leveltwo', 'levelthree', 'levelfour', 'levelfive']:
                if level_name in node and isinstance(node[level_name], list):
                    # Recursively fix any mixed levels in children
                    fixed_children = []
                    for child in node[level_name]:
                        fixed_child = detect_and_fix_mixed_levels(child)
                        fixed_children.append(fixed_child)
                    fixed_node[level_name] = fixed_children

            return fixed_node

        def move_nested_blocks(node: Dict[str, Any], current_path: List[str] = None) -> Dict[str, Any]:
            """
            Alternative approach: Move entire nested blocks to their correct positions.
            This handles the case where levelthree->leveltwo needs to become leveltwo->levelthree.
            """
            if current_path is None:
                current_path = []

            # Create a new node with basic info
            new_node = {
                'parameter': node.get('parameter', 'unknown'),
                'metrics': node.get('metrics', {}).copy()
            }

            # Collect all nested structures with their intended levels
            nested_items_by_depth = {}

            def extract_nested_items(item: Dict[str, Any], intended_depth: int):
                """Extract items and determine their correct depth."""
                # Look for any level indicators
                for idx, level_name in enumerate(self.level_names):
                    if level_name in item and isinstance(item[level_name], list):
                        # Found nested items
                        for nested_item in item[level_name]:
                            # Determine the correct depth for this item
                            # If we find levelthree at depth 1, it should be at depth 2
                            correct_depth = idx + 1
                            if correct_depth not in nested_items_by_depth:
                                nested_items_by_depth[correct_depth] = []

                            # Store the item with its correct depth
                            nested_items_by_depth[correct_depth].append(nested_item)

                            # Recursively process this item's children
                            extract_nested_items(nested_item, correct_depth)

            # Start extraction from the current node
            extract_nested_items(node, 0)

            # Now rebuild the hierarchy with correct nesting
            if nested_items_by_depth:
                # Build from depth 1 upwards
                for depth in sorted(nested_items_by_depth.keys()):
                    if depth <= len(self.level_names):
                        level_name = self.level_names[depth - 1]
                        new_node[level_name] = nested_items_by_depth[depth]

            return new_node

        # Process each root parameter
        reordered = {}
        for root_name, root_data in hierarchical_data.items():
            if isinstance(root_data, dict):
                # Apply the fix to move mixed levels
                reordered[root_name] = detect_and_fix_mixed_levels(root_data)

                self.logger.debug(f"  Reordered {root_name}")

        return reordered

    def _group_by_level(self, parameters: List[Dict[str, Any]], target_level: int) -> Dict[str, List[Dict]]:
        """
        Group parameters by their path at a specific level.

        Args:
            parameters: List of parameters
            target_level: Target hierarchy level (1-based)

        Returns:
            Dictionary mapping path keys to parameter lists
        """
        groups = defaultdict(list)

        for param in parameters:
            param_level = self._get_param_level(param)
            if param_level >= target_level:
                # Extract path key at target level
                path_key = self._get_path_at_level(param, target_level)
                if path_key:
                    groups[path_key].append(param)

        return dict(groups)

    def _find_level_parameter(self, path_key: str, parameters: List[Dict[str, Any]], level: int) -> Optional[Dict[str, Any]]:
        """
        Find parameter data for a specific level.

        Args:
            path_key: Path key at this level
            parameters: List of parameters
            level: Target level (1-based)

        Returns:
            Parameter dict or None
        """
        for param in parameters:
            if self._get_param_level(param) == level:
                param_path_key = self._get_path_at_level(param, level)
                if param_path_key == path_key:
                    return self._extract_parameter_dict(param)

        return None

    def _extract_parameter_dict(self, param: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract parameter dictionary with metrics.

        Args:
            param: Raw parameter data

        Returns:
            Formatted parameter dictionary
        """
        # Extract parameter name
        metric_path = param.get('metric_path', '')
        path_parts = self._parse_metric_path(metric_path)
        parameter_name = path_parts[-1] if path_parts else param.get('parameter', param.get('marker', 'unknown'))

        # Extract metrics
        if 'metrics' in param and isinstance(param['metrics'], dict):
            metrics = param['metrics']
        else:
            # Build metrics from individual fields
            metrics = self._extract_metrics_from_fields(param)

        return {
            'parameter': parameter_name,
            'metrics': metrics
        }

    def _extract_metrics_from_fields(self, param: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract metrics from individual parameter fields.

        Args:
            param: Parameter with metrics as fields

        Returns:
            Metrics dictionary
        """
        if not param:
            # Return defaults for empty param
            return {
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

        metrics = {}

        # Check if metrics are already nested
        if 'metrics' in param and isinstance(param['metrics'], dict):
            metrics = param['metrics'].copy()
        else:
            # Standard metric fields
            metric_fields = [
                'base_device_count', 'compare_device_count', 'metrics_percentage',
                'base_percentage', 'compare_percentage', 'base_moving_average',
                'base_standard_deviation', 'decision', 'tickets',
                'moving_average', 'std_dev', 'impact_score',
                'base_success_rate', 'compare_success_rate'  # Added for speed_test
            ]

            # Also check for alternative names
            alt_fields = {
                'base_affected_count': 'base_device_count',
                'compare_affected_count': 'compare_device_count',
                'base_metrics': 'base_percentage',
                'compare_metrics': 'compare_percentage',
                'percentage_diff': 'metrics_percentage'
            }

            # Extract standard fields
            for field in metric_fields:
                if field in param:
                    metrics[field] = param[field]

            # Extract alternative fields
            for alt_field, target_field in alt_fields.items():
                if alt_field in param and target_field not in metrics:
                    metrics[target_field] = param[alt_field]

        # Ensure required fields have defaults
        defaults = {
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

        for field, default in defaults.items():
            if field not in metrics:
                metrics[field] = default

        return metrics

    def _aggregate_metrics(self, parameters: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Aggregate metrics from multiple parameters.

        Args:
            parameters: List of parameters with metrics

        Returns:
            Aggregated metrics dictionary
        """
        if not parameters:
            return self._extract_metrics_from_fields({})

        # Initialize aggregated values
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

        # Sum device counts
        for param in parameters:
            metrics = self._extract_metrics_from_fields(param)
            aggregated['base_device_count'] += metrics.get('base_device_count', 0)
            aggregated['compare_device_count'] += metrics.get('compare_device_count', 0)

            # Use max for percentages (conservative approach)
            aggregated['base_percentage'] = max(
                aggregated['base_percentage'],
                metrics.get('base_percentage', 0.0)
            )
            aggregated['compare_percentage'] = max(
                aggregated['compare_percentage'],
                metrics.get('compare_percentage', 0.0)
            )
            aggregated['metrics_percentage'] = max(
                aggregated['metrics_percentage'],
                metrics.get('metrics_percentage', 0.0)
            )

            # Average statistical metrics
            aggregated['base_moving_average'] = max(
                aggregated['base_moving_average'],
                metrics.get('base_moving_average', 0.0)
            )
            aggregated['base_standard_deviation'] = max(
                aggregated['base_standard_deviation'],
                metrics.get('base_standard_deviation', 0.0)
            )

            # Conservative decision - No Go if any child is No Go
            if metrics.get('decision', 'Go').lower() in ['no go', 'no_go', 'nogo']:
                aggregated['decision'] = 'No Go'

        return aggregated

    def _parse_metric_path(self, metric_path: str) -> List[str]:
        """
        Parse metric path into components.

        Args:
            metric_path: Path like 'crashes/process_1234/error_5678'

        Returns:
            List of path components
        """
        if not metric_path:
            return []

        # Split by common delimiters
        parts = re.split(r'[/\\|>]', metric_path)
        parts = [p.strip() for p in parts if p.strip()]

        return parts

    def _get_param_level(self, param: Dict[str, Any]) -> int:
        """
        Get the hierarchy level of a parameter.

        Args:
            param: Parameter dictionary

        Returns:
            Hierarchy level (0-based)
        """
        # Check explicit level
        if 'hierarchy_level' in param:
            return param['hierarchy_level']

        # Calculate from metric_path
        metric_path = param.get('metric_path', '')
        path_parts = self._parse_metric_path(metric_path)
        return len(path_parts) - 1 if path_parts else 0

    def _get_path_at_level(self, param: Dict[str, Any], level: int) -> Optional[str]:
        """
        Get the path key at a specific level.

        Args:
            param: Parameter dictionary
            level: Target level (1-based)

        Returns:
            Path key at the specified level or None
        """
        metric_path = param.get('metric_path', '')
        path_parts = self._parse_metric_path(metric_path)

        if len(path_parts) >= level:
            return '/'.join(path_parts[:level])

        return None

    def flatten_hierarchy(self, hierarchical_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Flatten hierarchical data back to a list of parameters.
        Useful for validation and debugging.

        Args:
            hierarchical_data: Hierarchical parameter structure

        Returns:
            Flat list of parameters with metric_path
        """
        flat_parameters = []

        for root_name, root_data in hierarchical_data.items():
            # Add root parameter
            if 'metrics' in root_data:
                flat_param = {
                    'metric_path': root_name,
                    'parameter': root_data.get('parameter', root_name),
                    'hierarchy_level': 0,
                    **root_data['metrics']
                }
                flat_parameters.append(flat_param)

            # Process nested levels
            self._flatten_nested_levels(root_data, root_name, flat_parameters, 1)

        return flat_parameters

    def _flatten_nested_levels(self, parent_data: Dict[str, Any], parent_path: str,
                              flat_parameters: List[Dict[str, Any]], level: int):
        """
        Recursively flatten nested levels.

        Args:
            parent_data: Parent parameter data
            parent_path: Path to parent
            flat_parameters: List to append flattened parameters
            level: Current level (1-based)
        """
        if level > len(self.level_names):
            return

        level_name = self.level_names[level - 1]
        if level_name in parent_data:
            level_items = parent_data[level_name]
            if isinstance(level_items, list):
                for item in level_items:
                    # Build path for this item
                    item_name = item.get('parameter', 'unknown')
                    item_path = f"{parent_path}/{item_name}"

                    # Add flattened parameter
                    if 'metrics' in item:
                        flat_param = {
                            'metric_path': item_path,
                            'parameter': item_name,
                            'hierarchy_level': level,
                            **item['metrics']
                        }
                        flat_parameters.append(flat_param)

                    # Recurse to deeper levels
                    self._flatten_nested_levels(item, item_path, flat_parameters, level + 1)
