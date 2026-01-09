"""
App Error Analysis Module

This module implements application error analysis with hierarchical support,
following the crashes feature architecture pattern.

Key Features:
- Multi-level hierarchical analysis (app → error_type → error_detail)
- Complete data separation between base and compare versions
- Conservative decision aggregation (any No Go = overall No Go)
- Dynamic algorithm selection (simplified vs 3-sigma)
- Combined penetration support

Components:
- metrics_calculator: Hierarchical metrics processing with metric paths
- decision_engine: Multi-level decision logic with conservative aggregation
- hierarchical_reconstructor: Structure reconstruction for nested results
- workflow_coordinator: Orchestrates data separation and pipeline execution
"""


from src.utils.logger import logger as powertools_logger
from .metrics_calculator import AppErrorMetricsCalculator
from .decision_engine import AppErrorDecisionEngine
from .hierarchical_reconstructor import AppErrorHierarchicalReconstructor

__all__ = [
    'AppErrorMetricsCalculator',
    'AppErrorDecisionEngine',
    'AppErrorHierarchicalReconstructor'
]

# Feature metadata
FEATURE_NAME = "app_error"
FEATURE_VERSION = "2.0.0"
FEATURE_DESCRIPTION = "Application error analysis with hierarchical support"
DECISION_THRESHOLDS = {
    "affected_count": 2,
    "percentage_increase": 30.0,
    "compare_metrics_min": 0.02
}