"""
Storm Ready Decision Engine with SQL Parity.

This module implements storm readiness decision logic based on the storm_ready.sql
specification with complete parity to the production SQL logic.
"""

from typing import List, Dict, Any, Optional

from src.utils.logger import logger as powertools_logger


class StormReadyDecisionEngine:
    """
    Decision engine for storm readiness analysis with SQL parity.

    Implements the simplified decision logic from storm_ready.sql:
    - For 'Success' submarker: No Go if relative decrease > 5%
    - For 'Failure' or 'Flips' submarkers: No Go if relative increase > 5%
    - Otherwise: Go
    """

    def __init__(self, logger=None, **kwargs):
        """
        Initialize the Storm Ready decision engine.

        Args:
            logger: Logger instance for logging
            **kwargs: Additional configuration parameters
        """
        self.logger = logger or powertools_logger
        self.config = kwargs

        # Decision threshold from SQL (5% change threshold)
        self.CHANGE_THRESHOLD = 0.05  # 5% change threshold

    def calculate_decision_for_all_markers(
        self,
        markers: List[Dict[str, Any]],
        context: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        """
        Calculate decisions for all markers following SQL logic.

        Implements the simplified decision logic from storm_ready.sql:
        - For 'Success' submarker: No Go if relative change < -5% (i.e., decrease > 5%)
        - For 'Failure' or 'Flips' submarkers: No Go if relative change > 5%
        - Otherwise: Go

        Args:
            markers: List of marker dictionaries with metrics
            context: Optional context (not used in simplified logic)

        Returns:
            List of markers with decision fields added
        """

        if not markers:
            return []

        # Collect No Go markers for summary logging
        no_go_markers = []
        
        # Process each marker
        for marker in markers:
            # Get submarker - this is the key field for decision logic
            submarker = marker.get('submarker', marker.get('code', 'unknown'))

            # Get metrics for decision
            base_metrics = marker.get('base_percentage', marker.get('base_metrics', 0.0))
            compare_metrics = marker.get('compare_percentage', marker.get('compare_metrics', 0.0))

            # Calculate the decision based on submarker type
            final_decision = self._calculate_decision(submarker, base_metrics, compare_metrics)

            # Calculate relative change for logging
            if base_metrics != 0:
                relative_change = (compare_metrics - base_metrics) / base_metrics
            else:
                # When base is 0, use None to indicate undefined (avoids showing "inf%")
                relative_change = None

            # Build reason based on decision
            change_str = f"{relative_change*100:.2f}%" if relative_change is not None else "undefined (base=0)"

            if final_decision == 'No Go':
                if submarker == 'Success':
                    reason = f"Success submarker with decrease > 5% (change: {change_str})"
                elif submarker in ('Failure', 'Flips'):
                    reason = f"{submarker} submarker with increase > 5% (change: {change_str})"
                else:
                    reason = f"Unknown submarker type: {submarker}"
            else:
                reason = f"Passed: {submarker} submarker with acceptable change ({change_str})"

            # Update marker with decision
            marker['decision'] = final_decision
            marker['reason'] = reason
            marker['decision_type'] = 'storm_ready_simplified'
            marker['relative_change'] = relative_change

            self.logger.debug(
                f"Storm Ready decision for {submarker}: {final_decision} "
                f"(base={base_metrics:.4f}, compare={compare_metrics:.4f}, change={change_str})"
            )
            
            # Track No Go markers for summary
            if final_decision == 'No Go':
                no_go_markers.append({
                    "marker": submarker,
                    "reason": reason
                })
        
        # Log summary of decisions with structured extra field
        if no_go_markers:
            self.logger.info(
                f"Decision Summary: {len(no_go_markers)} No Go markers out of {len(markers)} total",
                extra={
                    "total_markers": len(markers),
                    "no_go_count": len(no_go_markers),
                    "no_go_markers": [m["marker"] for m in no_go_markers[:5]],  # First 5 markers
                    "final_decision": "No Go" if no_go_markers else "Go",
                    "feature": "storm_ready"
                }
            )
        else:
            self.logger.info(
                f"Decision Summary: All {len(markers)} markers passed",
                extra={
                    "total_markers": len(markers),
                    "no_go_count": 0,
                    "final_decision": "Go",
                    "feature": "storm_ready"
                }
            )

        return markers

    def _calculate_decision(
        self,
        submarker: str,
        base_metrics: float,
        compare_metrics: float
    ) -> str:
        """
        Calculate decision following simplified SQL logic.

        SQL Logic:
        CASE
            WHEN b.submarker = 'Success'
                 AND ((b.compare_metrics - b.base_metrics) / NULLIF(b.base_metrics, 0) < -0.05) THEN 'No Go'
            WHEN b.submarker IN ('Failure', 'Flips')
                 AND ((b.compare_metrics - b.base_metrics) / NULLIF(b.base_metrics, 0) > 0.05) THEN 'No Go'
            ELSE 'Go'
        END

        Args:
            submarker: The submarker type ('Success', 'Failure', 'Flips', etc.)
            base_metrics: Base version percentage
            compare_metrics: Compare version percentage

        Returns:
            'Go' or 'No Go'
        """

        # Normalize submarker casing for consistent comparison
        # SQL may have consistent casing, but Python should be defensive
        submarker_normalized = submarker.capitalize() if isinstance(submarker, str) else str(submarker)

        # Round metrics to 3 decimals to match SQL ROUND() precision
        base_metrics = round(base_metrics, 3)
        compare_metrics = round(compare_metrics, 3)

        # Handle zero base metrics case (NULLIF protection in SQL)
        if base_metrics == 0:
            self.logger.debug(f"Base metrics = 0, returning Go (SQL NULLIF protection)")
            return 'Go'

        # Calculate relative change
        relative_change = (compare_metrics - base_metrics) / base_metrics

        self.logger.debug(
            f"Decision calculation for {submarker}: base={base_metrics:.3f}, "
            f"compare={compare_metrics:.3f}, relative_change={relative_change:.4f}"
        )

        # Apply SQL logic exactly (using normalized submarker)
        if submarker_normalized == 'Success' and relative_change < -self.CHANGE_THRESHOLD:
            # Success with decrease > 5% is No Go
            return 'No Go'
        elif submarker_normalized in ('Failure', 'Flips') and relative_change > self.CHANGE_THRESHOLD:
            # Failure or Flips with increase > 5% is No Go
            return 'No Go'
        else:
            # All other cases are Go
            return 'Go'

    def make_decision(
        self,
        base_percentage: float,
        compare_percentage: float,
        moving_average: float,
        std_dev: float,
        base_count: int,
        compare_count: int,
        **kwargs
    ) -> Dict[str, str]:
        """
        Make a decision for a single marker following simplified SQL logic.

        Args:
            base_percentage: Base version percentage
            compare_percentage: Compare version percentage
            moving_average: Historical moving average (not used in simplified logic)
            std_dev: Historical standard deviation (not used in simplified logic)
            base_count: Base affected device count (not used in simplified logic)
            compare_count: Compare affected device count (not used in simplified logic)
            **kwargs: Additional parameters (must include 'submarker')

        Returns:
            Dictionary with 'decision' and 'reason' keys
        """

        # Extract submarker - REQUIRED for new logic
        submarker = kwargs.get('submarker', kwargs.get('marker', 'unknown'))

        # Calculate decision using simplified logic
        decision = self._calculate_decision(submarker, base_percentage, compare_percentage)

        # Calculate relative change for reason
        if base_percentage != 0:
            relative_change = (compare_percentage - base_percentage) / base_percentage
        else:
            # When base is 0, use None to indicate undefined (avoids showing "inf%")
            relative_change = None

        # Build reason based on decision and submarker
        change_str = f"{relative_change*100:.2f}%" if relative_change is not None else "undefined"

        if decision == 'No Go':
            if submarker == 'Success':
                reason = (
                    f"Success submarker with decrease > 5%: "
                    f"base={base_percentage:.4f}%, compare={compare_percentage:.4f}%, "
                    f"change={change_str}"
                )
            elif submarker in ('Failure', 'Flips'):
                reason = (
                    f"{submarker} submarker with increase > 5%: "
                    f"base={base_percentage:.4f}%, compare={compare_percentage:.4f}%, "
                    f"change={change_str}"
                )
            else:
                reason = f"Unknown submarker type: {submarker}"
        else:
            reason = (
                f"Passed: {submarker} submarker with acceptable change "
                f"(change={change_str}, threshold=±5%)"
            )

        return {
            'decision': decision,
            'reason': reason,
            'submarker': submarker,
            'relative_change': relative_change
        }

    def validate_decision(self, decision: str) -> str:
        """
        Validate and normalize decision values.

        Production logic maps to exactly: 'Go' or 'No Go'

        Args:
            decision: Raw decision value

        Returns:
            Normalized decision value
        """

        # Valid production values
        valid_decisions = {'Go', 'No Go'}

        # Normalize to valid values
        if decision in valid_decisions:
            return decision

        # Map common variations
        decision_lower = decision.lower()
        if decision_lower in ['go', 'pass', 'success', 'ok']:
            return 'Go'
        elif decision_lower in ['no go', 'nogo', 'fail', 'failure', 'no_go']:
            return 'No Go'

        # Default to No Go for safety
        self.logger.warning(
            f"Invalid decision value '{decision}' normalized to 'No Go' for safety"
        , extra={})
        return 'No Go'

    def process_hierarchical_decisions(
        self,
        markers: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Process decisions for hierarchical storm ready data.

        Since the new SQL logic operates on submarkers directly,
        hierarchical aggregation may not be needed. However, if we have
        hierarchical data, we aggregate conservatively:
        - Any levelone "No Go" → root "No Go"
        - All levelone "Go" → root "Go"

        Args:
            markers: List of markers with hierarchical structure

        Returns:
            Markers with aggregated decisions
        """

        # Group markers by root parameter and submarker
        root_markers = {}
        levelone_markers = {}

        for marker in markers:
            # Get the marker identifier (could be metric_path or code)
            metric_path = marker.get('metric_path', marker.get('code', ''))
            submarker = marker.get('submarker', '')

            # Create composite key with marker and submarker
            if submarker:
                key = f"{metric_path}:{submarker}"
            else:
                key = metric_path

            if '/' in metric_path:
                # Levelone marker
                root_param = metric_path.split('/')[0]
                if submarker:
                    root_key = f"{root_param}:{submarker}"
                else:
                    root_key = root_param

                if root_key not in levelone_markers:
                    levelone_markers[root_key] = []
                levelone_markers[root_key].append(marker)
            else:
                # Root marker
                root_markers[key] = marker

        # Aggregate decisions from levelone to root
        for root_key, levelones in levelone_markers.items():
            if root_key in root_markers:
                root_marker = root_markers[root_key]

                # Check if any levelone is No Go
                levelone_decisions = [m.get('decision', 'Go') for m in levelones]
                no_go_count = levelone_decisions.count('No Go')
                go_count = levelone_decisions.count('Go')

                if no_go_count > 0:
                    root_marker['decision'] = 'No Go'
                    root_marker['reason'] = (
                        f"Aggregated from submarker levels: {no_go_count} No Go, {go_count} Go "
                        f"(conservative: any No Go → root No Go)"
                    )
                elif go_count == len(levelone_decisions):
                    # Only if all passed, root passes
                    root_marker['decision'] = 'Go'
                    root_marker['reason'] = f"All {go_count} submarker levels passed"
                else:
                    # Mixed or unknown - be conservative
                    root_marker['decision'] = 'No Go'
                    root_marker['reason'] = "Mixed or unknown submarker level decisions"

                self.logger.info(
                    f"Aggregated decision for {root_key}: {root_marker['decision']} "
                    f"(from {len(levelones)} submarker levels)"
                )

        return markers