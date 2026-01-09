"""
kvs_cvr_error Analysis Module

This module provides comprehensive kvs_cvr_error monitoring and analysis capabilities
for device firmware versions with dynamic algorithm selection.
"""


from src.utils.logger import logger as powertools_logger
from .metrics_calculator import kvs_cvr_errorMetricsCalculator
from .decision_engine import kvs_cvr_errorDecisionEngine

__all__ = [
    'kvs_cvr_errorMetricsCalculator',
    'kvs_cvr_errorDecisionEngine'
]