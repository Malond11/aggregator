"""
Comparison strategy implementations for ATA analysis.

This module provides strategy pattern implementations for different comparison types:
- Date Wise Comparison: Standard temporal comparison
- Gate Wise Comparison: Penetration group comparison with temporal awareness
- Spin Wise Comparison: (Future) Spin-specific comparison logic

Each strategy encapsulates:
1. VTC preparation (overrides, normalization)
2. Time window configuration
3. Temporal asymmetry detection
4. Metadata for decision engines

NOTE: Decision logic itself remains in feature-specific decision engines.
This module only provides comparison context and configuration.

Usage:
    strategy = ComparisonStrategyFactory.get_strategy(vtc_entry.get('comparison_type'))
    strategy.prepare_vtc_entry(vtc_entry)
    windows = strategy.get_data_windows(release_type)
    temporal_config = strategy.should_use_compare_historical(base_date, compare_date)
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
from datetime import datetime

from src.utils.logger import logger

# Module-level logger
_logger = logger


class ComparisonStrategy(ABC):
    """Base class for comparison strategies."""

    def __init__(self):
        self.logger = _logger

    @abstractmethod
    def prepare_vtc_entry(self, vtc_entry: Dict[str, Any]) -> bool:
        """
        Prepare VTC entry (e.g., apply overrides).

        Args:
            vtc_entry: VTC entry to prepare (modified in-place)

        Returns:
            bool: True if VTC entry was modified, False otherwise
        """
        pass

    def get_data_windows(self, release_type: str, pipeline_config: Dict[str, Any] = None) -> Dict[str, int]:
        """
        Return time windows for data fetching from pipeline configuration.

        Args:
            release_type: 'pre' or 'post' release type
            pipeline_config: Pipeline configuration dict with decision_modes

        Returns:
            Dict with 'affected' and 'statistical' window days
        """
        # Default fallback values (used if config not available)
        defaults = {
            'pre': {'affected': 15, 'statistical': 15},
            'post': {'affected': 1, 'statistical': 15}
        }

        # If no config provided, use defaults
        if not pipeline_config:
            return defaults.get(release_type, defaults['post'])

        # Extract from pipeline config
        decision_modes = pipeline_config.get('decision_modes', {})
        mode_config = decision_modes.get(release_type, decision_modes.get('default', {}))

        # Read configured windows
        affected_window = mode_config.get('affected_device_count_window')
        statistical_window = mode_config.get('statistical_analysis_window')

        # Use defaults if not configured
        if affected_window is None or statistical_window is None:
            self.logger.warning(
                f"Time windows not configured for release_type='{release_type}', using defaults"
            )
            return defaults.get(release_type, defaults['post'])

        return {
            'affected': affected_window,
            'statistical': statistical_window
        }

    def get_comparison_metadata(self, vtc_entry: Dict[str, Any]) -> Dict[str, Any]:
        """
        Return metadata about this comparison type for decision engines.

        Args:
            vtc_entry: VTC entry being processed

        Returns:
            Dict with comparison metadata (type, mode, thresholds, etc.)
        """
        release_type = vtc_entry.get('release_type', 'post')
        comparison_type = vtc_entry.get('comparison_type', 'Date Wise Comparison')

        return {
            'comparison_type': comparison_type,
            'release_type': release_type,
            'strategy_class': self.__class__.__name__
        }

    def should_use_compare_historical(self, base_version_date: str,
                                      compare_version_date: str) -> Dict[str, Any]:
        """
        Determine if compare version needs its own historical stats.

        Args:
            base_version_date: Base version date (YYYY-MM-DD)
            compare_version_date: Compare version date (YYYY-MM-DD)

        Returns:
            Dict with temporal asymmetry configuration
        """
        # Default: no special handling (Date Wise doesn't need this)
        return {
            'use_compare_historical': False,
            'temporal_gap_days': 0
        }


class DateWiseComparison(ComparisonStrategy):
    """
    Standard temporal comparison strategy.

    Compares same version at different points in time.
    No penetration overrides needed.
    """

    def prepare_vtc_entry(self, vtc_entry: Dict[str, Any]) -> bool:
        """No override needed for Date Wise comparison."""
        # Date Wise uses base_penetration as-is
        self.logger.debug(
            f"[DATE_WISE] No VTC preparation needed for run_id={vtc_entry.get('run_id', 'unknown')}"
        )
        return False

    def get_comparison_metadata(self, vtc_entry: Dict[str, Any]) -> Dict[str, Any]:
        """
        Return Date Wise comparison metadata for decision engines.

        Includes decision mode suggestion based on release type.
        """
        base_metadata = super().get_comparison_metadata(vtc_entry)
        release_type = vtc_entry.get('release_type', 'post')

        base_metadata.update({
            'suggested_decision_mode': '3sigma' if release_type == 'post' else 'simplified',
            'uses_r_freq_diff': True,
            'threshold_type': '3sigma_statistical'
        })

        return base_metadata


class GateWiseComparison(ComparisonStrategy):
    """
    Penetration group comparison strategy with temporal awareness.

    Compares different penetration groups (e.g., LKG vs I1_I2_PP1).
    Applies base_penetration override when needed (defensive check).
    Handles temporal asymmetry when base and compare have different dates.

    As of 2025-10-11, upstream VTC generation produces correctly matched
    penetrations for Gate Wise comparisons. This strategy now provides
    defensive validation and backward compatibility for historical data.
    """

    def prepare_vtc_entry(self, vtc_entry: Dict[str, Any]) -> bool:
        """
        Apply Gate Wise override to VTC entry.

        When comparison_type == 'Gate Wise Comparison' and base_penetration
        is numeric or general_population, override with current_penetration.

        NOTE (2025-10-11): Upstream VTC generation has been fixed to produce
        matching base_penetration and current_penetration for Gate Wise comparisons.
        This method now serves as a defensive check for:
        - Historical VTC entries (old format with LKG/numeric mismatches)
        - Upstream regressions (data quality assurance)
        - Backward compatibility during transition period

        For correctly formatted VTCs, this returns False (no transformation needed).
        The logic is idempotent and has zero performance overhead for new VTCs.

        Args:
            vtc_entry: VTC entry dict (modified in-place if override needed)

        Returns:
            bool: True if override was applied, False if penetrations already match
        """
        from .penetration_utils import apply_gate_wise_override

        override_applied = apply_gate_wise_override(vtc_entry)

        if override_applied:
            self.logger.info(
                f"[GATE_WISE] Override applied for run_id={vtc_entry.get('run_id', 'unknown')} | "
                f"base: {vtc_entry.get('_original_base_penetration')} → {vtc_entry.get('base_penetration')}"
            )

        return override_applied

    def get_comparison_metadata(self, vtc_entry: Dict[str, Any]) -> Dict[str, Any]:
        """
        Return Gate Wise comparison metadata for decision engines.

        Includes temporal asymmetry warning if dates differ significantly.
        """
        base_metadata = super().get_comparison_metadata(vtc_entry)

        base_metadata.update({
            'suggested_decision_mode': 'gate_wise',
            'uses_r_freq_diff': False,
            'threshold_type': 'absolute_difference_from_average',
            'override_applied': vtc_entry.get('_gate_wise_override_applied', False)
        })

        return base_metadata

    def should_use_compare_historical(self, base_version_date: str,
                                      compare_version_date: str) -> Dict[str, Any]:
        """
        Determine if compare needs its own historical stats due to temporal gap.

        Gate Wise with different version dates creates temporal asymmetry:
        - Base: Version A reached I1_I2_PP1 on 2025-09-13
        - Compare: Version B reached I1_I2_PP1 on 2025-10-07

        If gap > 7 days, use compare's own historical period to avoid
        comparing against stale baseline statistics.
        """
        try:
            base_date = datetime.strptime(base_version_date, '%Y-%m-%d')
            compare_date = datetime.strptime(compare_version_date, '%Y-%m-%d')

            days_gap = abs((compare_date - base_date).days)

            # Threshold for temporal asymmetry: 7 days
            temporal_threshold = 7

            if days_gap > temporal_threshold:
                self.logger.warning(
                    f"[GATE_WISE] Temporal asymmetry detected: {days_gap} day gap between "
                    f"base ({base_version_date}) and compare ({compare_version_date})"
                )

                return {
                    'use_compare_historical': True,
                    'historical_reference_date': compare_version_date,
                    'temporal_gap_days': days_gap,
                    'temporal_threshold': temporal_threshold,
                    'warning': f'Temporal asymmetry: {days_gap} day gap between versions reaching same penetration'
                }

            return {
                'use_compare_historical': False,
                'temporal_gap_days': days_gap,
                'temporal_threshold': temporal_threshold
            }

        except ValueError as e:
            self.logger.error(f"[GATE_WISE] Invalid date format: {e}")
            return {
                'use_compare_historical': False,
                'temporal_gap_days': 0,
                'error': str(e)
            }



class SpinWiseComparison(ComparisonStrategy):
    """
    Spin-specific comparison strategy.

    Placeholder for future Spin Wise Comparison logic.
    Currently uses default behavior (Date Wise).
    """

    def prepare_vtc_entry(self, vtc_entry: Dict[str, Any]) -> bool:
        """Spin Wise may need specific VTC preparation in the future."""
        self.logger.debug(
            f"[SPIN_WISE] Processing run_id={vtc_entry.get('run_id', 'unknown')}"
        )
        # TODO: Implement Spin Wise override logic if needed
        return False


class ComparisonStrategyFactory:
    """
    Factory to create appropriate comparison strategy based on comparison_type.

    Registered strategies:
    - 'date wise comparison': DateWiseComparison
    - 'gate wise comparison': GateWiseComparison
    - 'spin wise comparison': SpinWiseComparison (placeholder)

    Usage:
        strategy = ComparisonStrategyFactory.get_strategy('Gate Wise Comparison')
        strategy.prepare_vtc_entry(vtc_entry)
    """

    _strategies = {
        'date wise comparison': DateWiseComparison,
        'gate wise comparison': GateWiseComparison,
        'spin wise comparison': SpinWiseComparison,
        # Future strategies can be registered here
        'spin ga gate wise comparison': GateWiseComparison,  # Variant of Gate Wise
        'spin i_pp gate wise comparison': GateWiseComparison,  # Variant of Gate Wise
    }

    @classmethod
    def get_strategy(cls, comparison_type: Optional[str]) -> ComparisonStrategy:
        """
        Get strategy instance based on comparison_type.

        Args:
            comparison_type: Comparison type from VTC (e.g., 'Gate Wise Comparison')

        Returns:
            ComparisonStrategy instance (defaults to DateWiseComparison)
        """
        if not comparison_type:
            # Default to Date Wise if not specified
            return DateWiseComparison()

        # Normalize comparison type (case-insensitive, strip whitespace)
        key = comparison_type.lower().strip()

        # Get strategy class (default to Date Wise)
        strategy_class = cls._strategies.get(key, DateWiseComparison)

        # Return instance
        return strategy_class()

    @classmethod
    def register_strategy(cls, comparison_type: str, strategy_class: type):
        """
        Register a new comparison strategy.

        Args:
            comparison_type: Comparison type key (will be normalized)
            strategy_class: ComparisonStrategy subclass
        """
        key = comparison_type.lower().strip()
        cls._strategies[key] = strategy_class
        _logger.info(f"[STRATEGY_FACTORY] Registered strategy '{comparison_type}' -> {strategy_class.__name__}")

    @classmethod
    def list_strategies(cls) -> Dict[str, str]:
        """
        List all registered strategies.

        Returns:
            Dict mapping comparison_type -> strategy class name
        """
        return {
            comp_type: strategy_class.__name__
            for comp_type, strategy_class in cls._strategies.items()
        }
