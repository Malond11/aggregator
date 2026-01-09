"""
AAMP Error Analysis Module

This module implements AAMP (Advanced Adaptive Media Player) error analysis
following the all_issues_error_compare architecture pattern.

Key Features:
- 30% relative change threshold (unique to AAMP errors)
- Complete data separation between base and compare versions
- DataFrame-based vectorized processing
- Marker-level error aggregation
- 15-day moving statistics calculation

Components:
- metrics_calculator: Vectorized metrics calculation with DataFrame operations
- decision_engine: Dual-mode decision logic with 30% threshold
- workflow_coordinator: Orchestrates data separation and pipeline execution
"""


from src.utils.logger import logger as powertools_logger
from .metrics_calculator import AAMPErrorMetricsCalculator
from .decision_engine import AAMPErrorDecisionEngine

__all__ = [
    'AAMPErrorMetricsCalculator',
    'AAMPErrorDecisionEngine'
]

# Feature metadata
FEATURE_NAME = "aamp_error"
FEATURE_VERSION = "1.0.0"
FEATURE_DESCRIPTION = "AAMP streaming media player error analysis with 30% threshold"
DECISION_THRESHOLD = 30.0  # Percentage relative change threshold