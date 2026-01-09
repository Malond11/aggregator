"""
Decision Calculator Interface

Defines the abstract interface for all decision calculation strategies.
Enables "Branch by Abstraction" pattern for safe refactoring at scale.

Based on: "Refactoring at Scale" - Abstraction layers for coexisting implementations
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, Tuple
import logging
from src.utils.logger import logger as powertools_logger


class DecisionCalculator(ABC):
    """
    Abstract base interface for decision calculators.

    This interface allows multiple calculator implementations to coexist:
    - LegacyCalculator: Exact copy of current implementation
    - SharedCalculator: New shared 3-sigma implementation
    - Future calculators: Other decision strategies

    Benefits of abstraction:
    1. Zero behavior change when introducing interface
    2. Old and new implementations run side-by-side (shadow mode)
    3. Easy switching via feature flags
    4. Clear contract for all calculators

    Example usage:
        calculator = CrashesLegacyDecisionCalculator(logger)
        decision, reasoning, metrics = calculator.calculate_decision(entry, config)
    """

    @abstractmethod
    def calculate_decision(
        self,
        entry: Dict[str, Any],
        config: Dict[str, Any]
    ) -> Tuple[str, str, Dict[str, Any]]:
        """
        Calculate decision for a single metric entry.

        This is the core method that all calculators must implement.

        Args:
            entry: Metric data entry containing:
                - Base version metrics (e.g., base_metrics, base_affected_count)
                - Compare version metrics (e.g., compare_metrics)
                - Statistical data (e.g., moving_average, std_dev)
                - Feature-specific fields

            config: Configuration parameters containing:
                - Thresholds (e.g., negligible_threshold, ultra_low_threshold)
                - Decision mode settings
                - Feature-specific config

        Returns:
            Tuple of (decision, reasoning, decision_metrics):
                - decision (str): "Go" or "No Go"
                - reasoning (str): Code explaining decision (e.g., "negligible_rate")
                - decision_metrics (Dict): Detailed metrics and metadata

        Raises:
            ValueError: If entry or config is invalid
            Exception: Calculator-specific errors

        Example:
            >>> entry = {
            ...     'base_metrics': 1.5,
            ...     'compare_metrics': 2.0,
            ...     'base_affected_count': 100
            ... }
            >>> config = {'negligible_threshold': 0.05}
            >>> decision, reasoning, metrics = calculator.calculate_decision(entry, config)
            >>> print(decision)
            'No Go'
        """
        pass

    def validate_entry(self, entry: Dict[str, Any]) -> bool:
        """
        Validate that entry has required fields.

        Override in subclass to add calculator-specific validation.

        Args:
            entry: Metric data entry

        Returns:
            True if valid, False otherwise

        Example:
            >>> calculator.validate_entry({'base_metrics': 1.0})
            True
        """
        return entry is not None and isinstance(entry, dict)

    def validate_config(self, config: Dict[str, Any]) -> bool:
        """
        Validate that config has required parameters.

        Override in subclass to add calculator-specific validation.

        Args:
            config: Configuration parameters

        Returns:
            True if valid, False otherwise
        """
        return config is not None and isinstance(config, dict)

    def get_calculator_name(self) -> str:
        """
        Return calculator identifier for logging and telemetry.

        Override in subclass to provide meaningful name.

        Returns:
            Calculator name (e.g., "legacy_crashes", "shared_3sigma")
        """
        return self.__class__.__name__


class DecisionResult:
    """
    Encapsulates decision calculation result.

    Provides structured access to decision data with validation.

    This class can be used instead of tuples for type safety:
        result = DecisionResult("Go", "negligible_rate", {...})
        if result.is_go():
            # proceed
    """

    def __init__(
        self,
        decision: str,
        reasoning: str,
        decision_metrics: Dict[str, Any]
    ):
        """
        Initialize decision result.

        Args:
            decision: "Go" or "No Go"
            reasoning: Reason code
            decision_metrics: Detailed metrics dict
        """
        self.decision = self._validate_decision(decision)
        self.reasoning = reasoning
        self.decision_metrics = decision_metrics

    def _validate_decision(self, decision: str) -> str:
        """Validate and normalize decision."""
        decision = str(decision).strip()

        if decision not in ["Go", "No Go"]:
            raise ValueError(
                f"Invalid decision: '{decision}'. Must be 'Go' or 'No Go'"
            )

        return decision

    def is_go(self) -> bool:
        """Check if decision is Go."""
        return self.decision == "Go"

    def is_no_go(self) -> bool:
        """Check if decision is No Go."""
        return self.decision == "No Go"

    def as_tuple(self) -> Tuple[str, str, Dict[str, Any]]:
        """Convert to tuple format."""
        return self.decision, self.reasoning, self.decision_metrics

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary format."""
        return {
            'decision': self.decision,
            'reasoning': self.reasoning,
            **self.decision_metrics
        }

    def __repr__(self) -> str:
        """String representation."""
        return (
            f"DecisionResult(decision='{self.decision}', "
            f"reasoning='{self.reasoning}')"
        )


class ShadowModeCalculator(DecisionCalculator):
    """
    Wrapper that runs primary and shadow calculators, comparing results.

    Used for safe production validation during migration.

    Example:
        primary = LegacyCalculator(logger)
        shadow = SharedCalculator(logger)
        wrapper = ShadowModeCalculator(primary, shadow, logger)

        # Runs both, emits comparison metrics, returns primary result
        result = wrapper.calculate_decision(entry, config)
    """

    def __init__(
        self,
        primary_calculator: DecisionCalculator,
        shadow_calculator: DecisionCalculator,
        logger: logging.Logger = None,
        emit_metrics: bool = True
    ):
        """
        Initialize shadow mode wrapper.

        Args:
            primary_calculator: Calculator whose results are used
            shadow_calculator: Calculator run for comparison only
            logger: Logger instance
            emit_metrics: Whether to emit CloudWatch metrics
        """
        self.primary = primary_calculator
        self.shadow = shadow_calculator
        self.logger = logger or powertools_logger
        self.emit_metrics = emit_metrics

    def calculate_decision(
        self,
        entry: Dict[str, Any],
        config: Dict[str, Any]
    ) -> Tuple[str, str, Dict[str, Any]]:
        """
        Run both calculators and compare results.

        Returns primary result, but emits metrics on differences.
        """
        # Primary calculation (used for actual decision)
        primary_result = self.primary.calculate_decision(entry, config)

        # Shadow calculation (comparison only, failures don't affect primary)
        try:
            shadow_result = self.shadow.calculate_decision(entry, config)

            # Compare and emit metrics
            self._compare_results(primary_result, shadow_result, entry)

        except Exception as e:
            # Shadow failures don't affect primary decision
            self.logger.warning(
                f"Shadow calculator failed: {e}",
                exc_info=True,
                extra={'shadow_error': str(e)}
            )

            if self.emit_metrics:
                self._emit_shadow_error_metric()

        # Always return primary result
        return primary_result

    def _compare_results(
        self,
        primary: Tuple[str, str, Dict],
        shadow: Tuple[str, str, Dict],
        entry: Dict[str, Any]
    ):
        """Compare primary and shadow results, emit metrics."""
        primary_decision, primary_reasoning, _ = primary
        shadow_decision, shadow_reasoning, _ = shadow

        match = (
            primary_decision == shadow_decision and
            primary_reasoning == shadow_reasoning
        )

        # Emit metric
        if self.emit_metrics:
            self._emit_comparison_metric(match, entry.get('marker', 'unknown'))

        # Log mismatches
        if not match:
            self.logger.warning(
                f"Shadow mode mismatch - "
                f"Primary: {primary_decision}/{primary_reasoning}, "
                f"Shadow: {shadow_decision}/{shadow_reasoning}",
                extra={
                    'marker': entry.get('marker', 'unknown'),
                    'primary_decision': primary_decision,
                    'shadow_decision': shadow_decision,
                    'primary_reasoning': primary_reasoning,
                    'shadow_reasoning': shadow_reasoning
                }
            )

    def _emit_comparison_metric(self, match: bool, marker: str):
        """Emit CloudWatch metric for calculator comparison."""
        try:
            from aws_lambda_powertools import Metrics

            metrics = Metrics(namespace="ATA")
            metrics.add_metric(
                name="CalculatorMatch",
                unit="Count",
                value=1 if match else 0
            )
            metrics.add_dimension(name="Marker", value=marker)
            metrics.add_dimension(
                name="Primary",
                value=self.primary.get_calculator_name()
            )
            metrics.add_dimension(
                name="Shadow",
                value=self.shadow.get_calculator_name()
            )

        except Exception as e:
            # Metric emission failure shouldn't affect decision
            self.logger.debug(f"Failed to emit comparison metric: {e}", extra={})

    def _emit_shadow_error_metric(self):
        """Emit CloudWatch metric for shadow calculator errors."""
        try:
            from aws_lambda_powertools import Metrics

            metrics = Metrics(namespace="ATA")
            metrics.add_metric(
                name="ShadowCalculatorErrors",
                unit="Count",
                value=1
            )
            metrics.add_dimension(
                name="Shadow",
                value=self.shadow.get_calculator_name()
            )

        except Exception as e:
            self.logger.debug(f"Failed to emit error metric: {e}", extra={})

    def get_calculator_name(self) -> str:
        """Return shadow mode identifier."""
        return f"shadow_mode_{self.primary.get_calculator_name()}"
