"""
CIR (Call-In Rate) Analysis Module

This module provides CIR analysis capabilities with full parity to all_issues_error_compare,
including data separation, percentage-based rolling statistics, and vectorized marker assembly.

Classes:
    CirMetricsCalculator: Calculates CIR-specific metrics with percentage-based rolling stats
    CirDecisionEngine: Applies CIR-specific decision logic (SQL-derived)
"""


from src.utils.logger import logger as powertools_logger
from .metrics_calculator import CirMetricsCalculator
from .decision_engine import CirDecisionEngine

__all__ = ['CirMetricsCalculator', 'CirDecisionEngine']