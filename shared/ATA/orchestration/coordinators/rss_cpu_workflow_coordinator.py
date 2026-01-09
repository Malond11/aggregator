#!/usr/bin/env python3
"""
RSS CPU Workflow Coordinator

Dedicated coordinator for the rss_cpu feature following the all_issues_error_compare
golden pattern. Extends RssMetricsBaseWorkflowCoordinator with rss_cpu-specific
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
from shared.ATA.business_logic.rss_cpu.metrics_calculator import RssCpuMetricsCalculator
from shared.ATA.business_logic.rss_cpu.decision_engine import RssCpuDecisionEngine


class RssCpuWorkflowCoordinator(RssMetricsBaseWorkflowCoordinator):
    """
    Dedicated workflow coordinator for rss_cpu feature.

    Inherits all data separation, penetration handling, and pipeline execution
    logic from RssMetricsBaseWorkflowCoordinator. Only provides feature-specific
    configuration via abstract property implementations.
    """

    @property
    def feature_name(self) -> str:
        """Return the feature name for this coordinator."""
        return "rss_cpu"

    @property
    def metrics_calculator_class(self) -> Type[RssCpuMetricsCalculator]:
        """Return the metrics calculator class for rss_cpu."""
        return RssCpuMetricsCalculator

    @property
    def decision_engine_class(self) -> Type[RssCpuDecisionEngine]:
        """Return the decision engine class for rss_cpu."""
        return RssCpuDecisionEngine
