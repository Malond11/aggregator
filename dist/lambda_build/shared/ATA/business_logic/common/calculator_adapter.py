"""
Calculator Adapter Pattern

Enables Standard3SigmaCalculator to work with feature-specific field names.
Each feature creates its own adapter that maps feature fields to normalized names.

Based on: "Refactoring at Scale" - Adapter pattern for gradual migration

Example:
    # crashes feature has: base_metrics, compare_metrics, base_affected_count
    # Standard calculator expects: base, compare, base_count

    adapter = CrashesCalculatorAdapter(logger)
    wrapped_calculator = adapter.wrap(Standard3SigmaCalculator(logger))

    # Adapter handles field mapping transparently
    decision, reasoning, metrics = wrapped_calculator.calculate_decision(
        entry={'base_metrics': 1.5, 'compare_metrics': 2.0, ...},
        config={...}
    )
"""

from typing import Dict, Any, Tuple, Callable
import logging

from .decision_interface import DecisionCalculator
from src.utils.logger import logger as powertools_logger


class CalculatorAdapter:
    """
    Base adapter for wrapping Standard3SigmaCalculator with field mapping.

    Subclass this for each feature to provide feature-specific field mappings.

    Architecture:
    - Feature entry (feature-specific names) → Adapter → Normalized entry
    - Standard calculator processes normalized entry
    - Adapter maps response back to feature format (if needed)
    """

    def __init__(self, logger: logging.Logger = None):
        """
        Initialize adapter.

        Args:
            logger: Logger instance
        """
        self.logger = logger or powertools_logger
        self.feature_name = self.__class__.__name__.replace('CalculatorAdapter', '')

    def wrap(self, calculator: DecisionCalculator) -> DecisionCalculator:
        """
        Wrap a calculator with adapter logic.

        Args:
            calculator: Calculator to wrap (e.g., Standard3SigmaCalculator)

        Returns:
            Wrapped calculator that handles field mapping
        """
        return _WrappedCalculator(
            calculator=calculator,
            adapter=self,
            logger=self.logger
        )

    def map_entry_to_normalized(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """
        Map feature-specific entry to normalized format.

        Override in subclass to provide feature-specific mapping.

        Standard fields expected by Standard3SigmaCalculator:
        - base (float): Base version percentage
        - compare (float): Compare version percentage
        - base_count (int): Base affected device count
        - moving_avg (float): 15-day moving average
        - std_dev (float): 15-day standard deviation

        Args:
            entry: Feature-specific entry

        Returns:
            Normalized entry with standard field names

        Raises:
            NotImplementedError: If subclass doesn't implement
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} must implement map_entry_to_normalized()"
        )

    def map_config_to_normalized(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Map feature-specific config to normalized format.

        Override in subclass if config field names differ.

        Default implementation: pass-through (no mapping needed)

        Args:
            config: Feature-specific configuration

        Returns:
            Normalized configuration
        """
        return config  # Default: no mapping needed

    def map_response_to_feature(
        self,
        response: Tuple[str, str, Dict[str, Any]],
        original_entry: Dict[str, Any]
    ) -> Tuple[str, str, Dict[str, Any]]:
        """
        Map normalized response back to feature format (optional).

        Override in subclass if response format needs transformation.

        Default implementation: pass-through (no mapping needed)

        Args:
            response: Tuple of (decision, reasoning, decision_metrics)
            original_entry: Original feature entry (for context)

        Returns:
            Mapped response tuple
        """
        return response  # Default: no mapping needed


class _WrappedCalculator(DecisionCalculator):
    """
    Internal wrapper that applies adapter logic around calculator.

    This is created by CalculatorAdapter.wrap() - not used directly.
    """

    def __init__(
        self,
        calculator: DecisionCalculator,
        adapter: CalculatorAdapter,
        logger: logging.Logger
    ):
        """Initialize wrapped calculator."""
        self.calculator = calculator
        self.adapter = adapter
        self.logger = logger or powertools_logger

    def calculate_decision(
        self,
        entry: Dict[str, Any],
        config: Dict[str, Any]
    ) -> Tuple[str, str, Dict[str, Any]]:
        """
        Calculate decision with field mapping.

        Workflow:
        1. Map feature entry → normalized entry
        2. Map feature config → normalized config
        3. Call wrapped calculator
        4. Map normalized response → feature response (optional)
        """
        # Map inputs
        try:
            normalized_entry = self.adapter.map_entry_to_normalized(entry)
            normalized_config = self.adapter.map_config_to_normalized(config)

            self.logger.debug(
                f"[{self.adapter.feature_name}] Mapped entry fields",
                extra={
                    'original_fields': list(entry.keys()),
                    'normalized_fields': list(normalized_entry.keys())
                }
            )

        except Exception as e:
            self.logger.error(
                f"[{self.adapter.feature_name}] Failed to map entry: {e}",
                exc_info=True
            )
            raise ValueError(f"Entry mapping failed: {e}") from e

        # Call wrapped calculator
        response = self.calculator.calculate_decision(
            normalized_entry,
            normalized_config
        )

        # Map response back (optional)
        try:
            mapped_response = self.adapter.map_response_to_feature(
                response,
                entry
            )
            return mapped_response

        except Exception as e:
            self.logger.error(
                f"[{self.adapter.feature_name}] Failed to map response: {e}",
                exc_info=True
            )
            # Return unmapped response rather than failing
            return response

    def get_calculator_name(self) -> str:
        """Return calculator identifier."""
        return f"{self.adapter.feature_name}_adapter_{self.calculator.get_calculator_name()}"


# =============================================================================
# EXAMPLE ADAPTER IMPLEMENTATIONS
# =============================================================================


class CrashesCalculatorAdapter(CalculatorAdapter):
    """
    Adapter for crashes feature.

    Field mapping:
    - base_metrics → base
    - compare_metrics → compare
    - base_affected_count → base_count
    - base_moving_average → moving_avg
    - base_standard_deviation → std_dev
    """

    def map_entry_to_normalized(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """Map crashes entry to normalized format."""
        return {
            'base': entry.get('base_metrics', 0.0),
            'compare': entry.get('compare_metrics', 0.0),
            'base_count': entry.get('base_affected_count', 0),
            'moving_avg': entry.get('base_moving_average', 0.0),
            'std_dev': entry.get('base_standard_deviation', 0.0),
        }

    def map_response_to_feature(
        self,
        response: Tuple[str, str, Dict[str, Any]],
        original_entry: Dict[str, Any]
    ) -> Tuple[str, str, Dict[str, Any]]:
        """
        Map response back to crashes format.

        Adds crashes-specific fields to decision_metrics.
        """
        decision, reasoning, decision_metrics = response

        # Add crashes-specific fields for backward compatibility
        decision_metrics['base_metrics'] = decision_metrics.get('base_current', 0.0)
        decision_metrics['compare_metrics'] = decision_metrics.get('compare_percentage', 0.0)
        decision_metrics['base_affected_count'] = original_entry.get('base_affected_count', 0)

        return decision, reasoning, decision_metrics


class CpuInfoVideoCalculatorAdapter(CalculatorAdapter):
    """
    Adapter for cpu_info_video feature.

    Field mapping:
    - base_percentage → base
    - compare_percentage → compare
    - base_affected_count → base_count
    - moving_average → moving_avg
    - std_dev → std_dev (already normalized)
    """

    def map_entry_to_normalized(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """Map cpu_info_video entry to normalized format."""
        return {
            'base': entry.get('base_percentage', 0.0),
            'compare': entry.get('compare_percentage', 0.0),
            'base_count': entry.get('base_affected_count', 0),
            'moving_avg': entry.get('moving_average', 0.0),
            'std_dev': entry.get('std_dev', 0.0),
        }


class UnscheduledRebootsCalculatorAdapter(CalculatorAdapter):
    """
    Adapter for unscheduled_reboots feature.

    Field mapping similar to crashes (same schema).
    """

    def map_entry_to_normalized(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """Map unscheduled_reboots entry to normalized format."""
        return {
            'base': entry.get('base_metrics', 0.0),
            'compare': entry.get('compare_metrics', 0.0),
            'base_count': entry.get('base_affected_count', 0),
            'moving_avg': entry.get('base_moving_average', 0.0),
            'std_dev': entry.get('base_standard_deviation', 0.0),
        }


# =============================================================================
# ADAPTER FACTORY
# =============================================================================


class AdapterFactory:
    """
    Factory for creating feature-specific adapters.

    Usage:
        factory = AdapterFactory()
        adapter = factory.get_adapter('crashes', logger)
        wrapped_calculator = adapter.wrap(Standard3SigmaCalculator(logger))
    """

    # Registry of feature → adapter class
    _ADAPTERS = {
        'crashes': CrashesCalculatorAdapter,
        'cpu_info_video': CpuInfoVideoCalculatorAdapter,
        'unscheduled_reboots': UnscheduledRebootsCalculatorAdapter,
        # Add more as created
    }

    @classmethod
    def get_adapter(
        cls,
        feature: str,
        logger: logging.Logger = None
    ) -> CalculatorAdapter:
        """
        Get adapter for feature.

        Args:
            feature: Feature name (e.g., 'crashes')
            logger: Logger instance

        Returns:
            Adapter instance for feature

        Raises:
            ValueError: If feature not registered
        """
        adapter_class = cls._ADAPTERS.get(feature)

        if not adapter_class:
            raise ValueError(
                f"No adapter registered for feature '{feature}'. "
                f"Available: {list(cls._ADAPTERS.keys())}"
            )

        return adapter_class(logger)

    @classmethod
    def register_adapter(cls, feature: str, adapter_class: type):
        """
        Register custom adapter for feature.

        Args:
            feature: Feature name
            adapter_class: Adapter class (must subclass CalculatorAdapter)
        """
        if not issubclass(adapter_class, CalculatorAdapter):
            raise TypeError(
                f"Adapter must subclass CalculatorAdapter, got {adapter_class}"
            )

        cls._ADAPTERS[feature] = adapter_class
