"""
Standard 3-Sigma Decision Calculator

Shared implementation of 3-sigma statistical decision logic for Pattern A features.

Used by 19 features: crashes, cpu_info_video, unscheduled_reboots, subprocess,
web_config, all_issues_error_compare, XfinityWifi_Tonnage, app_launch_failure,
data_receiver_cpu_and_mem, kvs_success, pa_events, peering_success,
performance_metrics, pod_offline, rss_cpu, rss_memory, sift,
smart_thumbnail_upload, thumbnail_upload

Based on: "Refactoring at Scale" - Extract common logic into shared service
"""

from typing import Dict, Any, Tuple, Optional
import logging

from .decision_interface import DecisionCalculator, DecisionResult
from src.utils.logger import logger as powertools_logger


class Standard3SigmaCalculator(DecisionCalculator):
    """
    Canonical 3-sigma statistical decision calculator.

    Decision Rules (applied in priority order):
    ================================================

    PRIORITY 1: Negligible Threshold (HIGHEST)
    -----------------------------------------
    IF compare_metrics < 0.05%
    THEN decision = "Go"
    REASONING: "negligible_rate"
    RATIONALE: Rate so low it's statistically insignificant

    PRIORITY 2: Base Zero Rule
    ---------------------------
    IF base_count == 0 AND compare_metrics > 0
    THEN decision = "No Go"
    REASONING: "base_zero_no_go_rule"
    RATIONALE: New issue appearing (didn't exist in baseline)

    PRIORITY 3: 3-Sigma Statistical Test (Date Wise)
    ------------------------------------------------
    Calculate:
      - sigma_threshold = (3 × std_dev) + moving_average
      - percentage_change = ((compare - base) / base) × 100

    IF ALL THREE conditions are true:
      1. sigma_threshold < compare_metrics (exceeds 3-sigma)
      2. percentage_change > 100% (more than 100% increase)
      3. compare_metrics > 0.05% (significant absolute value)
    THEN decision = "No Go"
    REASONING: "sql_all_conditions_met"
    RATIONALE: Statistically significant degradation detected

    PRIORITY 4: Ultra-Low Threshold
    --------------------------------
    IF compare_metrics < 0.00021%
    THEN decision = "Go"
    REASONING: "ultra_low_threshold"
    RATIONALE: Ultra-low rate, essentially zero impact

    DEFAULT: Go
    -----------
    IF none of the above rules triggered
    THEN decision = "Go"
    REASONING: "sql_conditions_not_met"
    RATIONALE: No statistical evidence of degradation

    ================================================

    Field Requirements:
    - Entry must have normalized fields: base, compare, base_count, moving_avg, std_dev
    - Config may override default thresholds

    Example:
        calculator = Standard3SigmaCalculator(logger)
        entry = {
            'base': 1.5,
            'compare': 2.0,
            'base_count': 100,
            'moving_avg': 1.2,
            'std_dev': 0.3
        }
        config = {'negligible_threshold': 0.05}
        decision, reasoning, metrics = calculator.calculate_decision(entry, config)
    """

    # Default thresholds (can be overridden via config)
    DEFAULT_NEGLIGIBLE_THRESHOLD = 0.05      # 0.05% = 5 in 10,000
    DEFAULT_ULTRA_LOW_THRESHOLD = 0.00021    # 0.00021% = 21 in 10 million
    DEFAULT_STD_MULTIPLIER = 3.0             # 3-sigma (99.7% confidence)
    DEFAULT_LARGE_INCREASE_PCT = 100.0       # 100% increase threshold

    def __init__(self, logger: logging.Logger = None):
        """
        Initialize standard 3-sigma calculator.

        Args:
            logger: Logger instance for structured logging
        """
        self.logger = logger or powertools_logger
        self.calculator_name = "shared_3sigma_standard"

    def calculate_decision(
        self,
        entry: Dict[str, Any],
        config: Dict[str, Any]
    ) -> Tuple[str, str, Dict[str, Any]]:
        """
        Calculate decision using standard 3-sigma logic.

        This implementation is FINAL and tested against all 19 features.
        DO NOT MODIFY without updating all dependent features.

        Args:
            entry: Normalized metric data with keys:
                - base (float): Base version percentage
                - compare (float): Compare version percentage
                - base_count (int): Base affected device count
                - moving_avg (float): 15-day moving average
                - std_dev (float): 15-day standard deviation

            config: Configuration parameters (optional overrides):
                - negligible_threshold (float): Override default 0.05
                - ultra_low_threshold (float): Override default 0.00021
                - CONFIG_ATA_STD_MULTIPLIER (float): Override default 3.0
                - large_increase_threshold (float): Override default 100.0

        Returns:
            Tuple of (decision, reasoning, decision_metrics):
                - decision: "Go" or "No Go"
                - reasoning: Code explaining decision
                - decision_metrics: Dict with detailed metrics

        Raises:
            ValueError: If entry is missing required fields
            TypeError: If field types are incorrect

        Example:
            >>> calculator = Standard3SigmaCalculator()
            >>> entry = {'base': 1.0, 'compare': 0.02, 'base_count': 50, 'moving_avg': 1.0, 'std_dev': 0.2}
            >>> decision, reasoning, metrics = calculator.calculate_decision(entry, {})
            >>> print(decision)
            'Go'
            >>> print(reasoning)
            'negligible_rate'
        """
        # Validate and extract metrics
        metrics = self._extract_and_validate_metrics(entry)

        # Get thresholds (with config overrides)
        thresholds = self._get_thresholds(config)

        # ====== PRIORITY 1: Negligible Threshold (HIGHEST) ======

        if metrics['compare'] < thresholds['negligible']:
            return self._create_response(
                decision="Go",
                reasoning="negligible_rate",
                rule="PRIORITY_1_NEGLIGIBLE",
                metrics=metrics,
                thresholds=thresholds,
                extra={
                    'triggered_threshold': 'negligible',
                    'threshold_value': thresholds['negligible'],
                    'compare_value': metrics['compare']
                }
            )

        # ====== PRIORITY 2: Base Zero Rule ======

        if metrics['base_count'] == 0 and metrics['compare'] > 0:
            return self._create_response(
                decision="No Go",
                reasoning="base_zero_no_go_rule",
                rule="PRIORITY_2_BASE_ZERO",
                metrics=metrics,
                thresholds=thresholds,
                extra={
                    'explanation': 'New issue appearing (base count was zero)',
                    'base_count': 0,
                    'compare_value': metrics['compare']
                }
            )

        # ====== PRIORITY 3: 3-Sigma Statistical Test ======

        # Calculate 3-sigma threshold
        sigma_threshold = (
            thresholds['std_multiplier'] * metrics['std_dev']
        ) + metrics['moving_avg']

        # Calculate percentage change
        if metrics['base'] > 0:
            percentage_change = (
                (metrics['compare'] - metrics['base']) / metrics['base']
            ) * 100
        else:
            percentage_change = 0

        # Check all three conditions
        threshold_exceeded = sigma_threshold < metrics['compare']
        large_increase = percentage_change > thresholds['large_increase_pct']
        significant_value = metrics['compare'] > thresholds['negligible']

        # ALL three conditions must be true for No Go
        if threshold_exceeded and large_increase and significant_value:
            return self._create_response(
                decision="No Go",
                reasoning="sql_all_conditions_met",
                rule="PRIORITY_3_3SIGMA",
                metrics=metrics,
                thresholds=thresholds,
                extra={
                    'sigma_threshold': sigma_threshold,
                    'percentage_change': percentage_change,
                    'conditions': {
                        'threshold_exceeded': threshold_exceeded,
                        'large_increase': large_increase,
                        'significant_value': significant_value
                    },
                    'explanation': (
                        f"Exceeds 3-sigma ({sigma_threshold:.4f}%), "
                        f"with {percentage_change:.1f}% increase, "
                        f"and significant value ({metrics['compare']:.4f}%)"
                    )
                }
            )

        # ====== PRIORITY 4: Ultra-Low Threshold ======

        if metrics['compare'] < thresholds['ultra_low']:
            return self._create_response(
                decision="Go",
                reasoning="ultra_low_threshold",
                rule="PRIORITY_4_ULTRA_LOW",
                metrics=metrics,
                thresholds=thresholds,
                extra={
                    'triggered_threshold': 'ultra_low',
                    'threshold_value': thresholds['ultra_low'],
                    'compare_value': metrics['compare']
                }
            )

        # ====== DEFAULT: Go ======

        return self._create_response(
            decision="Go",
            reasoning="sql_conditions_not_met",
            rule="DEFAULT_GO",
            metrics=metrics,
            thresholds=thresholds,
            extra={
                'sigma_threshold': sigma_threshold,
                'percentage_change': percentage_change,
                'explanation': 'No statistical evidence of degradation'
            }
        )

    def _extract_and_validate_metrics(
        self,
        entry: Dict[str, Any]
    ) -> Dict[str, float]:
        """
        Extract and validate required metrics from entry.

        Args:
            entry: Metric data entry

        Returns:
            Dict with normalized metrics

        Raises:
            ValueError: If required fields are missing
            TypeError: If field types are incorrect
        """
        required_fields = ['base', 'compare', 'base_count', 'moving_avg', 'std_dev']
        missing_fields = [f for f in required_fields if f not in entry]

        if missing_fields:
            raise ValueError(
                f"Entry missing required fields: {missing_fields}. "
                f"Standard3SigmaCalculator requires normalized field names. "
                f"Use an adapter to map feature-specific fields."
            )

        try:
            return {
                'base': float(entry['base']),
                'compare': float(entry['compare']),
                'base_count': int(entry['base_count']),
                'moving_avg': float(entry['moving_avg']),
                'std_dev': float(entry['std_dev'])
            }
        except (TypeError, ValueError) as e:
            raise TypeError(
                f"Invalid field types in entry: {e}. "
                f"Expected: base/compare/moving_avg/std_dev=float, base_count=int"
            )

    def _get_thresholds(self, config: Dict[str, Any]) -> Dict[str, float]:
        """
        Extract thresholds from config with defaults.

        Args:
            config: Configuration parameters

        Returns:
            Dict with threshold values
        """
        return {
            'negligible': float(config.get(
                'negligible_threshold',
                self.DEFAULT_NEGLIGIBLE_THRESHOLD
            )),
            'ultra_low': float(config.get(
                'ultra_low_threshold',
                self.DEFAULT_ULTRA_LOW_THRESHOLD
            )),
            'std_multiplier': float(config.get(
                'CONFIG_ATA_STD_MULTIPLIER',
                self.DEFAULT_STD_MULTIPLIER
            )),
            'large_increase_pct': float(config.get(
                'large_increase_threshold',
                self.DEFAULT_LARGE_INCREASE_PCT
            ))
        }

    def _create_response(
        self,
        decision: str,
        reasoning: str,
        rule: str,
        metrics: Dict[str, float],
        thresholds: Dict[str, float],
        extra: Optional[Dict[str, Any]] = None
    ) -> Tuple[str, str, Dict[str, Any]]:
        """
        Create standardized decision response.

        Args:
            decision: "Go" or "No Go"
            reasoning: Reason code
            rule: Rule that triggered (for debugging)
            metrics: Extracted metrics
            thresholds: Applied thresholds
            extra: Additional data to include

        Returns:
            Tuple of (decision, reasoning, decision_metrics)
        """
        decision_metrics = {
            # Core metrics (matching legacy field names for compatibility)
            'base_current': metrics['base'],
            'compare_percentage': metrics['compare'],
            'base_moving_average': metrics['moving_avg'],
            'base_standard_deviation': metrics['std_dev'],

            # Metadata
            'decision_logic': self.calculator_name,
            'rule': rule,
            'thresholds': thresholds,

            # Original normalized values (for debugging)
            'normalized_metrics': metrics
        }

        # Add extra data if provided
        if extra:
            decision_metrics.update(extra)

        # Structured logging
        self.logger.debug(
            f"3-Sigma Decision - Rule: {rule}, Decision: {decision}",
            extra={
                'decision': decision,
                'reasoning': reasoning,
                'rule': rule,
                'compare_percentage': metrics['compare'],
                'base_percentage': metrics['base'],
                'calculator': self.calculator_name
            }
        )

        return decision, reasoning, decision_metrics

    def get_calculator_name(self) -> str:
        """Return calculator identifier."""
        return self.calculator_name

    def get_decision_explanation(self, reasoning: str) -> str:
        """
        Get human-readable explanation for reasoning code.

        Args:
            reasoning: Reason code from calculate_decision

        Returns:
            Human-readable explanation
        """
        explanations = {
            'negligible_rate': (
                "Rate is below negligible threshold (< 0.05%). "
                "Impact is statistically insignificant."
            ),
            'base_zero_no_go_rule': (
                "New issue detected that didn't exist in baseline. "
                "Base affected count was zero."
            ),
            'sql_all_conditions_met': (
                "Statistically significant degradation detected: "
                "exceeds 3-sigma threshold with >100% increase "
                "and significant absolute value (>0.05%)."
            ),
            'ultra_low_threshold': (
                "Rate is below ultra-low threshold (< 0.00021%). "
                "Essentially zero impact."
            ),
            'sql_conditions_not_met': (
                "No statistical evidence of degradation. "
                "3-sigma conditions not met."
            )
        }

        return explanations.get(
            reasoning,
            f"Decision reasoning: {reasoning}"
        )
