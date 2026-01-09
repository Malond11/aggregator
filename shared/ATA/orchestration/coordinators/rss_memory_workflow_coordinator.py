#!/usr/bin/env python3
"""
RSS Memory Workflow Coordinator

Dedicated coordinator for the rss_memory feature following the all_issues_error_compare
golden pattern. Extends RssMetricsBaseWorkflowCoordinator with rss_memory-specific
business logic modules.

Key features:
- Complete data separation between base and compare versions
- Coordinator-level date window filtering
- Full PenetrationOrchestrator integration
- PRE release support with 60-day averaging
"""

from typing import Type
from src.utils.logger import logger as powertools_logger

from .rss_metrics_base_workflow_coordinator import RssMetricsBaseWorkflowCoordinator
from shared.ATA.business_logic.rss_memory.metrics_calculator import RssMemoryMetricsCalculator
from shared.ATA.business_logic.rss_memory.decision_engine import RssMemoryDecisionEngine


class RssMemoryWorkflowCoordinator(RssMetricsBaseWorkflowCoordinator):
    """
    Dedicated workflow coordinator for rss_memory feature.

    Inherits all data separation, penetration handling, and pipeline execution
    logic from RssMetricsBaseWorkflowCoordinator. Only provides feature-specific
    configuration via abstract property implementations.
    """

    @property
    def feature_name(self) -> str:
        """Return the feature name for this coordinator."""
        return "rss_memory"

    @property
    def metrics_calculator_class(self) -> Type[RssMemoryMetricsCalculator]:
        """Return the metrics calculator class for rss_memory."""
        return RssMemoryMetricsCalculator

    @property
    def decision_engine_class(self) -> Type[RssMemoryDecisionEngine]:
        """Return the decision engine class for rss_memory."""
        return RssMemoryDecisionEngine
