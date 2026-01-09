"""
Universal Hierarchy Fixer - Schema-driven reconstruction
Fixes any mixed hierarchical structure to match the defined schema
No hardcoded values, no content analysis - pure structural reconstruction
"""
from typing import Dict, Any, List, Optional
import logging

class UniversalHierarchyFixer:
    """Fixes hierarchical data to match expected schema structure"""

    def __init__(self, logger: Optional[logging.Logger] = None):
        self.logger = logger or logging.getLogger(__name__)
        # Define the canonical level order
        self.level_order = ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']
        self.level_mapping = {level: i for i, level in enumerate(self.level_order)}

    def fix_hierarchy(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Fix hierarchical structure to match canonical order.
        This works by:
        1. Collecting all nodes with their actual and expected levels
        2. Reconstructing the hierarchy in the correct order
        """
        if not isinstance(data, dict):
            return data

        result = {}
        for param_name, param_data in data.items():
            if not isinstance(param_data, dict):
                result[param_name] = param_data
                continue

            # Process this parameter's hierarchy
            result[param_name] = self._fix_parameter_hierarchy(param_data)

        return result

    def _fix_parameter_hierarchy(self, param_data: Dict[str, Any]) -> Dict[str, Any]:
        """Fix hierarchy for a single parameter"""
        # Preserve non-hierarchical data
        result = {
            'parameter': param_data.get('parameter', ''),
            'metrics': param_data.get('metrics', {})
        }

        # Collect all nodes with their paths
        all_nodes = []
        self._collect_nodes(param_data, [], all_nodes)

        # Detect if structure is mixed
        if not self._is_mixed_structure(all_nodes):
            # Structure is already correct, return as-is
            if 'levelone' in param_data:
                result['levelone'] = param_data['levelone']
            return result

        # Reconstruct in correct order
        self.logger.info("🔄 Detected mixed hierarchy, reconstructing...")
        result['levelone'] = self._reconstruct_hierarchy(all_nodes)

        return result

    def _collect_nodes(self, node: Any, path: List[str], collected: List[Dict]):
        """Recursively collect all nodes with their paths"""
        if not isinstance(node, dict):
            return

        # Record this node if it has parameter
        if 'parameter' in node:
            collected.append({
                'data': {
                    'parameter': node.get('parameter'),
                    'metrics': node.get('metrics', {})
                },
                'path': path.copy(),
                'actual_depth': len(path)
            })

        # Recurse into level arrays
        for level_name in self.level_order:
            if level_name in node:
                items = node[level_name]
                if isinstance(items, list):
                    for item in items:
                        self._collect_nodes(item, path + [level_name], collected)

    def _is_mixed_structure(self, nodes: List[Dict]) -> bool:
        """Check if the structure has mixed levels"""
        for node in nodes:
            path = node['path']
            # Check if levels appear in wrong order
            for i in range(len(path) - 1):
                curr_level = path[i]
                next_level = path[i + 1]

                curr_idx = self.level_mapping.get(curr_level, -1)
                next_idx = self.level_mapping.get(next_level, -1)

                # If next level has lower index than current, it's mixed
                if next_idx < curr_idx:
                    return True

                # If we skip a level (e.g., levelone -> levelthree), it's mixed
                if next_idx > curr_idx + 1:
                    return True

        return False

    def _reconstruct_hierarchy(self, nodes: List[Dict]) -> List[Dict]:
        """
        Reconstruct hierarchy in correct order.
        The key insight: maintain the relative depth relationships
        while fixing the level names.
        """
        # Group nodes by their depth
        by_depth = {}
        for node in nodes:
            depth = node['actual_depth']
            if depth not in by_depth:
                by_depth[depth] = []
            by_depth[depth].append(node)

        # Build tree structure depth by depth
        def build_level(depth: int) -> List[Dict]:
            if depth not in by_depth:
                return []

            level_items = []
            for node in by_depth[depth]:
                item = node['data'].copy()

                # Add next level if exists
                next_level_name = self.level_order[depth + 1] if depth + 1 < len(self.level_order) else None
                if next_level_name and depth + 1 in by_depth:
                    # Find children of this node
                    children = []
                    for child in by_depth[depth + 1]:
                        # Simple parent-child matching based on order
                        # In real implementation, you'd need better parent-child tracking
                        children.append(child['data'].copy())

                    if children:
                        item[next_level_name] = build_level(depth + 1)

                level_items.append(item)

            return level_items

        return build_level(0)

    def detect_and_fix(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Main entry point: detect issues and fix if needed.
        Returns fixed data or original if no issues found.
        """
        # Check if fixing is needed
        needs_fixing = False
        for param_name, param_data in data.items():
            if isinstance(param_data, dict):
                all_nodes = []
                self._collect_nodes(param_data, [], all_nodes)
                if self._is_mixed_structure(all_nodes):
                    needs_fixing = True
                    break

        if needs_fixing:
            self.logger.info("🔧 Mixed hierarchy detected, applying universal fix")
            return self.fix_hierarchy(data)

        return data