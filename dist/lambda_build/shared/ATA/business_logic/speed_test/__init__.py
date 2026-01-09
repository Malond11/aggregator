"""
Speed Test Feature Module

This module provides analysis of network speed test performance metrics to support
Go/No-Go deployment decisions in the ATA system.

The feature achieves full functional parity with web_config while implementing
SQL-based decision logic specific to speed test performance analysis.

Classes:
    SpeedTestMetricsCalculator: Calculates speed test metrics with statistical analysis
    SpeedTestDecisionEngine: Applies SQL-based decision rules for deployment recommendations
    SpeedTestHierarchicalReconstructor: Handles hierarchical data structure reconstruction
"""


from src.utils.logger import logger as powertools_logger
from .metrics_calculator import SpeedTestMetricsCalculator
from .decision_engine import SpeedTestDecisionEngine
from .hierarchical_reconstructor import SpeedTestHierarchicalReconstructor

__all__ = [
    'SpeedTestMetricsCalculator',
    'SpeedTestDecisionEngine',
    'SpeedTestHierarchicalReconstructor'
]

# Feature metadata
__version__ = '2.0.0'
__feature__ = 'speed_test'
__parity__ = 'web_config'