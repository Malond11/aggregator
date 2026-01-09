"""
Smart Hierarchy Fixer - Detects and fixes content placement without hardcoded rules
Uses statistical analysis to determine where content belongs
"""
from typing import Dict, Any, List, Optional, Tuple
import logging
import re

class SmartHierarchyFixer:
    """
    Fixes hierarchical data by detecting patterns and swapping content
    when it appears to be at the wrong level.

    Key insight: Content at deeper levels tends to be more specific/granular
    We can detect this without knowing what the content means.
    """

    def __init__(self, logger: Optional[logging.Logger] = None):
        self.logger = logger or logging.getLogger(__name__)

    def calculate_specificity_score(self, text: str) -> float:
        """
        Calculate how specific/granular a piece of content is.
        Higher scores = more specific = should be deeper in hierarchy
        """
        score = 0.0

        # Percentages and ranges are very specific
        if re.search(r'\d+%', text):
            score += 10.0
        if re.search(r'\d+[-–]\d+|[<>≤≥]\s*\d+|\d+\+', text):
            score += 8.0

        # Technical identifiers (underscores, mixed case) are moderately specific
        if '_' in text:
            score += 3.0
        if re.search(r'[a-z][A-Z]|[A-Z]{2,}', text):  # camelCase or UPPERCASE
            score += 2.0

        # Numbers with units are less specific (categories)
        if re.search(r'\d+\s*[A-Za-z]+', text):
            score += 1.0

        # Longer text tends to be more specific
        score += len(text) / 100.0

        return score

    def should_swap_levels(self, level2_items: List[Dict], level3_items: List[Dict]) -> bool:
        """
        Determine if level2 and level3 content should be swapped
        by comparing their average specificity scores
        """
        # Calculate average specificity for level2
        level2_scores = []
        level2_params = []
        for item in level2_items:
            param = item.get('parameter', '')
            if param:
                score = self.calculate_specificity_score(param)
                level2_scores.append(score)
                level2_params.append(param)
                self.logger.debug(f"🔍 Level2 param: '{param}' -> score: {score:.2f}")

        # Calculate average specificity for level3
        level3_scores = []
        level3_params = []
        for level2_item in level2_items:
            if 'levelthree' in level2_item:
                for level3_item in level2_item.get('levelthree', []):
                    param = level3_item.get('parameter', '')
                    if param:
                        score = self.calculate_specificity_score(param)
                        level3_scores.append(score)
                        level3_params.append(param)
                        self.logger.debug(f"🔍 Level3 param: '{param}' -> score: {score:.2f}")

        if not level2_scores or not level3_scores:
            self.logger.debug(f"🔍 Cannot compare: L2 has {len(level2_scores)} scores, L3 has {len(level3_scores)} scores")
            return False

        avg_level2 = sum(level2_scores) / len(level2_scores)
        avg_level3 = sum(level3_scores) / len(level3_scores)

        # If level2 has higher specificity than level3, they should be swapped
        should_swap = avg_level2 > avg_level3

        self.logger.info(
            f"🔍 Specificity analysis:\n"
            f"   Level2: {level2_params[:2]} avg={avg_level2:.2f}\n"
            f"   Level3: {level3_params[:2]} avg={avg_level3:.2f}\n"
            f"   Should swap: {should_swap}"
        )

        return should_swap

    def fix_hierarchy(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Fix hierarchical data by swapping misplaced content"""
        result = {}

        for param_name, param_data in data.items():
            if not isinstance(param_data, dict):
                result[param_name] = param_data
                continue

            # Check if this parameter needs fixing
            if 'levelone' in param_data:
                fixed_param = self._fix_parameter(param_data, param_name)
                result[param_name] = fixed_param
            else:
                result[param_name] = param_data

        return result

    def _fix_parameter(self, param_data: Dict[str, Any], param_key: str = '') -> Dict[str, Any]:
        """Fix a single parameter's hierarchy"""
        # Use original parameter value, or fallback to key name if empty
        param_value = param_data.get('parameter', '')
        if not param_value and param_key:
            param_value = param_key

        result = {
            'parameter': param_value,
            'metrics': param_data.get('metrics', {})
        }

        if 'levelone' not in param_data:
            return param_data

        new_levelone = []
        for level1_item in param_data.get('levelone', []):
            if not isinstance(level1_item, dict):
                new_levelone.append(level1_item)
                continue

            # Check if level2 and level3 need swapping
            if 'leveltwo' in level1_item:
                level2_items = level1_item.get('leveltwo', [])

                # Check if swap is needed
                if self.should_swap_levels(level2_items, []):
                    # Perform the swap
                    new_level1 = {
                        'parameter': level1_item.get('parameter', ''),
                        'metrics': level1_item.get('metrics', {}),
                        'leveltwo': []
                    }

                    for level2_item in level2_items:
                        if 'levelthree' in level2_item:
                            for level3_item in level2_item.get('levelthree', []):
                                # Swap: level3 content becomes level2
                                new_level2 = {
                                    'parameter': level3_item.get('parameter', ''),
                                    'metrics': level3_item.get('metrics', {}),
                                    'levelthree': [{
                                        'parameter': level2_item.get('parameter', ''),
                                        'metrics': level2_item.get('metrics', {})
                                    }]
                                }
                                new_level1['leveltwo'].append(new_level2)
                        else:
                            # No level3, keep as is
                            new_level1['leveltwo'].append(level2_item)

                    new_levelone.append(new_level1)
                else:
                    # No swap needed
                    new_levelone.append(level1_item)
            else:
                # No level2, keep as is
                new_levelone.append(level1_item)

        result['levelone'] = new_levelone
        return result

    def detect_and_fix(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Main entry point - detect issues and fix if needed"""
        needs_fixing = False

        # Quick check if any fixing is needed
        for param_name, param_data in data.items():
            if isinstance(param_data, dict) and 'levelone' in param_data:
                for level1_item in param_data.get('levelone', []):
                    if isinstance(level1_item, dict) and 'leveltwo' in level1_item:
                        level2_items = level1_item.get('leveltwo', [])
                        if self.should_swap_levels(level2_items, []):
                            needs_fixing = True
                            break
                if needs_fixing:
                    break

        if needs_fixing:
            self.logger.info("🔧 Smart fix: Detected misplaced content, applying intelligent swap")
            return self.fix_hierarchy(data)

        return data