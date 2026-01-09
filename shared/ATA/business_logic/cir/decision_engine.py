"""
CIR Decision Engine

This module implements the CIR-specific decision logic based on SQL semantics.
The CIR feature uses SIGNED relative percentage difference calculation with a 5% threshold.

IMPORTANT: Only two final decision outputs are permitted: 'Go' and 'No Go'.
No other statuses (WARNING, INFO, BLOCKED, UNKNOWN) are allowed.

Key Decision Rules (from SQL):
1. Base affected count = 0 → No Go
2. SIGNED relative percentage difference > 5% → No Go
3. SIGNED relative percentage difference <= 5% → Go

Relative percentage difference formula: ((compare - base) / base) * 100

NOTE: This uses SIGNED comparison, not absolute value:
- Negative changes (improvements) are always Go
- Only positive changes > 5% trigger No Go
- At exactly 5%, returns Go (to match SQL behavior)

This is a simplified decision compared to all_issues_error_compare,
using signed relative percentage difference instead of complex 3-sigma statistics.
"""

from typing import List, Dict, Any, Optional
from src.utils.logger import logger as powertools_logger


class CirDecisionEngine:
    """
    CIR-specific decision engine implementing SQL-derived logic.
    Enforces binary Go/No Go decisions only.
    """

    def __init__(self, logger: Optional[Any] = None, **kwargs):
        """
        Initialize CirDecisionEngine.

        Args:
            logger: Logger instance for decision logging
            **kwargs: Additional configuration parameters
        """
        self.logger = logger or powertools_logger

        # CIR-specific threshold (absolute difference)
        self.cir_threshold = kwargs.get('CIR_THRESHOLD', 5.0)

        # Extract pipeline parameters if provided
        self.pipeline_parameters = kwargs.get('pipeline_parameters', {})

        self.logger.info(f"CirDecisionEngine initialized with threshold: {self.cir_threshold}%", extra={})

    def calculate_decision_for_all_markers(self, markers: List[Dict[str, Any]],
                                          context: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Calculate decisions for all CIR markers using SQL-derived logic.

        Args:
            markers: List of marker dictionaries with metrics
            context: Context dictionary with vtc_entry, pipeline_parameters, etc.

        Returns:
            List of markers with decision and reason fields added
        """
        if not markers:
            self.logger.warning("No markers provided for decision calculation", extra={})
            return []

        # Extract context
        vtc_entry = context.get('vtc_entry', {})
        release_type = context.get('release_type', vtc_entry.get('release_type', 'post'))
        pipeline_params = context.get('pipeline_parameters', self.pipeline_parameters)

        # Override threshold if provided in pipeline parameters
        if 'CIR_THRESHOLD' in pipeline_params:
            self.cir_threshold = pipeline_params['CIR_THRESHOLD']

        self.logger.info(f"Calculating decisions for {len(markers)} markers (release_type: {release_type})")

        # Process each marker
        for marker in markers:
            decision, reason = self._calculate_marker_decision(marker, release_type)

            # IMPORTANT: Enforce binary decision constraint
            if decision not in ['Go', 'No Go']:
                self.logger.error(f"Invalid decision '{decision}' - forcing to 'No Go' for safety", extra={})
                decision = 'No Go'
                reason = f"Invalid decision state - defaulted to No Go for safety"

            marker['decision'] = decision
            marker['reason'] = reason
            marker['threshold_used'] = self.cir_threshold

        # Log summary
        go_count = sum(1 for m in markers if m.get('decision') == 'Go')
        no_go_count = sum(1 for m in markers if m.get('decision') == 'No Go')

        self.logger.info(f"Decision summary: {go_count} Go, {no_go_count} No Go out of {len(markers)} markers")
        
        # Structured decision summary logging
        no_go_markers = [m.get('code', m.get('marker', 'unknown')) for m in markers if m.get('decision') == 'No Go']
        self.logger.info(
            f"Decision Summary: {len(no_go_markers)} No Go markers out of {len(markers)} total",
            extra={
                "total_markers": len(markers),
                "no_go_count": len(no_go_markers),
                "no_go_markers": no_go_markers[:5],
                "final_decision": "No Go" if no_go_count > 0 else "Go",
                "decision_mode": "simplified",
                "feature": "cir"
            }
        )

        return markers

    def _calculate_marker_decision(self, marker: Dict[str, Any], release_type: str) -> tuple:
        """
        Calculate decision for a single CIR marker.

        CIR Decision Logic (SQL-derived, signed comparison):
        1. If base_affected_count = 0 → No Go
        2. If signed relative percentage difference > threshold (default 5%) → No Go
        3. Otherwise → Go (includes negative changes and values <= threshold)

        Args:
            marker: Marker dictionary with metrics
            release_type: Release type (pre/post)

        Returns:
            Tuple of (decision, reason)
        """
        # Extract metrics
        base_count = marker.get('base_affected_count', 0)
        marker_code = marker.get('code', marker.get('marker', 'unknown'))

        # Rule 1: Base affected count = 0 → No Go
        if base_count == 0:
            return ('No Go', f"Base affected count is 0 for marker '{marker_code}'")

        # Prefer precomputed 'difference' if available (already ((compare - base)/base)*100)
        if isinstance(marker.get('difference'), (int, float)):
            relative_difference = float(marker['difference'])
        else:
            # Calculate relative percentage difference if not provided
            base_percentage = marker.get('base_percentage', marker.get('base_metrics', 0.0))
            compare_percentage = marker.get('compare_percentage', marker.get('compare_metrics', 0.0))

            if base_percentage > 0:
                relative_difference = ((compare_percentage - base_percentage) / base_percentage) * 100
            else:
                # Fallback: use percentage point difference when base is zero
                relative_difference = (compare_percentage - base_percentage) * 100

        # Signed comparison to match SQL (no absolute value):
        # SQL: difference < 5 → Go; difference > 5 → No Go
        # At exactly 5%, we use <= to return Go (avoiding SQL NULL behavior)
        if relative_difference > self.cir_threshold:
            return ('No Go', f"Relative change {relative_difference:.2f}% exceeds threshold +{self.cir_threshold}%")
        else:
            # This includes: negative values, zero, and values <= threshold
            return ('Go', f"Relative change {relative_difference:.2f}% within threshold (≤ +{self.cir_threshold}%)")

    def calculate_overall_decision(self, marker_decisions: List[Dict[str, Any]]) -> str:
        """
        Calculate overall decision based on individual marker decisions.

        CIR uses conservative aggregation: Any 'No Go' → Overall 'No Go'

        Args:
            marker_decisions: List of markers with decisions

        Returns:
            Overall decision ('Go' or 'No Go')
        """
        if not marker_decisions:
            return 'Go'  # No markers means no issues

        # Conservative aggregation: Any No Go results in overall No Go
        for marker in marker_decisions:
            if marker.get('decision') == 'No Go':
                self.logger.info(f"Overall decision: No Go (due to marker '{marker.get('code', 'unknown')}')")
                return 'No Go'

        self.logger.info("Overall decision: Go (all markers passed)", extra={})
        return 'Go'