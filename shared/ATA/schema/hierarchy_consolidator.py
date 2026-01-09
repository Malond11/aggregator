"""
Hierarchy Consolidator - Merges duplicate level entries in hierarchical data

This module fixes the issue where multiple entries at the same hierarchy level
have identical parameter names but different children. It consolidates these
duplicates by merging their children under a single parent entry.

Example:
    Converts duplicate level2 entries:
        leveltwo: [
            {"parameter": "ipv4_download", "levelthree": [{"parameter": "90%+"}]},
            {"parameter": "ipv4_download", "levelthree": [{"parameter": "80-90%"}]}
        ]

    Into consolidated structure:
        leveltwo: [
            {"parameter": "ipv4_download", "levelthree": [
                {"parameter": "90%+"},
                {"parameter": "80-90%"}
            ]}
        ]
"""

from typing import Dict, Any, List, Optional
import logging
from copy import deepcopy


class HierarchyConsolidator:
    """
    Consolidates duplicate entries at the same hierarchy level.

    This class traverses hierarchical data structures and merges entries
    that have the same parameter name at the same level, combining their
    children into a single parent entry.
    """

    def __init__(self, logger: Optional[logging.Logger] = None):
        """
        Initialize the consolidator.

        Args:
            logger: Optional logger for debugging and tracking consolidation
        """
        self.logger = logger or logging.getLogger(__name__)
        self.level_names = ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']
        self.consolidation_count = 0

    def consolidate(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Main entry point - consolidate duplicate entries in hierarchical data.

        Args:
            data: Hierarchical data with potential duplicate entries

        Returns:
            Consolidated hierarchical data with duplicates merged
        """
        if not data:
            return data

        self.consolidation_count = 0
        self.duplicate_details = []  # Track what duplicates we found
        result = {}

        # Process each top-level parameter
        for param_name, param_data in data.items():
            if not isinstance(param_data, dict):
                result[param_name] = param_data
                continue

            # Process this parameter's hierarchy
            result[param_name] = self._consolidate_parameter(param_data, param_name)

        if self.consolidation_count > 0:
            self.logger.info(
                f"🔄 HierarchyConsolidator: Merged {self.consolidation_count} duplicate entries"
            )
            # Log details of what was consolidated
            for detail in self.duplicate_details[:5]:  # Show first 5 for brevity
                self.logger.debug(f"  - {detail}")
            if len(self.duplicate_details) > 5:
                self.logger.debug(f"  ... and {len(self.duplicate_details) - 5} more")

        return result

    def _consolidate_parameter(self, param_data: Dict[str, Any], param_name: str = '') -> Dict[str, Any]:
        """
        Consolidate a single parameter's hierarchy recursively.

        Args:
            param_data: Parameter data with potential duplicate levels
            param_name: Name of the parameter for logging

        Returns:
            Consolidated parameter data
        """
        # Start with a copy to avoid modifying the original
        result = {
            'parameter': param_data.get('parameter', ''),
            'metrics': param_data.get('metrics', {})
        }

        # Process each level
        for level_name in self.level_names:
            if level_name in param_data and isinstance(param_data[level_name], list):
                consolidated_level = self._consolidate_level(
                    param_data[level_name],
                    level_name,
                    param_name
                )
                if consolidated_level:
                    result[level_name] = consolidated_level

        return result

    def _consolidate_level(self, level_items: List[Dict], level_name: str,
                          parent_name: str = '') -> List[Dict]:
        """
        Consolidate items at a specific level by merging duplicates.

        Args:
            level_items: List of items at this level
            level_name: Name of the level (e.g., 'leveltwo')
            parent_name: Name of parent for logging

        Returns:
            Consolidated list with duplicates merged
        """
        if not isinstance(level_items, list):
            return level_items

        # Group items by parameter name
        grouped = {}

        for item in level_items:
            if not isinstance(item, dict):
                continue

            param = item.get('parameter', '')
            if not param:
                continue

            if param not in grouped:
                # First occurrence - keep as base
                grouped[param] = deepcopy(item)
            else:
                # Duplicate found - merge children
                self._merge_children(grouped[param], item)
                self.consolidation_count += 1
                # Track what duplicate was found
                self.duplicate_details.append(
                    f"{parent_name}/{level_name}/{param} (duplicate merged)"
                )

        # Convert back to list
        consolidated = list(grouped.values())

        # Log consolidation if it happened
        if len(consolidated) < len(level_items):
            duplicates = len(level_items) - len(consolidated)
            self.logger.debug(
                f"  Consolidated {level_name} in '{parent_name}': "
                f"{len(level_items)} items → {len(consolidated)} items "
                f"({duplicates} duplicates merged)"
            )

        # Recursively consolidate deeper levels
        for item in consolidated:
            for next_level in self.level_names:
                if next_level in item and isinstance(item[next_level], list):
                    item[next_level] = self._consolidate_level(
                        item[next_level],
                        next_level,
                        item.get('parameter', '')
                    )

        return consolidated

    def _merge_children(self, target: Dict[str, Any], source: Dict[str, Any]):
        """
        Merge children from source into target item.

        Args:
            target: Target item to merge into
            source: Source item to merge from
        """
        # Merge each child level
        for level_name in self.level_names:
            if level_name in source and isinstance(source[level_name], list):
                if level_name not in target:
                    target[level_name] = []

                # Append children from source
                # Note: We might want to deduplicate these as well
                existing_params = {
                    child.get('parameter', '')
                    for child in target[level_name]
                    if isinstance(child, dict)
                }

                for child in source[level_name]:
                    if isinstance(child, dict):
                        child_param = child.get('parameter', '')
                        # Only add if not already present
                        if child_param and child_param not in existing_params:
                            target[level_name].append(deepcopy(child))
                        elif child_param in existing_params:
                            # If child already exists, recursively merge its children
                            for existing_child in target[level_name]:
                                if existing_child.get('parameter', '') == child_param:
                                    self._merge_children(existing_child, child)
                                    break

        # Note: We keep metrics from the first occurrence
        # If you need to aggregate metrics, implement that logic here

    def validate_no_duplicates(self, data: Dict[str, Any]) -> bool:
        """
        Validate that there are no duplicate entries at any level.

        Args:
            data: Hierarchical data to validate

        Returns:
            True if no duplicates found, False otherwise
        """
        def check_level(items: List[Dict], level_name: str, path: str = '') -> bool:
            """Check a single level for duplicates."""
            if not isinstance(items, list):
                return True

            params = []
            for item in items:
                if isinstance(item, dict):
                    param = item.get('parameter', '')
                    if param in params:
                        self.logger.warning(
                            f"Duplicate found: '{param}' appears multiple times "
                            f"in {level_name} at path '{path}'"
                        )
                        return False
                    params.append(param)

                    # Check deeper levels
                    for next_level in self.level_names:
                        if next_level in item:
                            child_path = f"{path}/{param}" if path else param
                            if not check_level(item[next_level], next_level, child_path):
                                return False
            return True

        # Check each parameter
        for param_name, param_data in data.items():
            if isinstance(param_data, dict):
                for level_name in self.level_names:
                    if level_name in param_data:
                        if not check_level(param_data[level_name], level_name, param_name):
                            return False

        return True

    def get_statistics(self, data: Dict[str, Any]) -> Dict[str, int]:
        """
        Get statistics about the hierarchical structure.

        Args:
            data: Hierarchical data to analyze

        Returns:
            Dictionary with counts for each level
        """
        stats = {level: 0 for level in self.level_names}
        stats['total_parameters'] = 0

        def count_level(items: List[Dict], level_name: str):
            """Count items at a level."""
            if not isinstance(items, list):
                return

            for item in items:
                if isinstance(item, dict):
                    stats[level_name] += 1
                    stats['total_parameters'] += 1

                    # Count deeper levels
                    for next_level in self.level_names:
                        if next_level in item:
                            count_level(item[next_level], next_level)

        # Count root parameters
        for param_name, param_data in data.items():
            if isinstance(param_data, dict):
                stats['total_parameters'] += 1

                for level_name in self.level_names:
                    if level_name in param_data:
                        count_level(param_data[level_name], level_name)

        return stats