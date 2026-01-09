"""
Lightweight viper_cvr_gen_upload workflow coordinator.

This coordinator is MINIMAL (~50 lines) because it delegates all
processing to the shared WorkflowCoordinator. It only handles:
  1. Feature-specific initialization
  2. Parameter passing
  3. Result aggregation

For complex features (crashes, speed_test), coordinators do much more
(custom data separation, hierarchical reconstruction, etc.). For simple
features (reflex, relay, viper_cvr_gen_upload), we leverage the core infrastructure.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from shared.ATA.orchestration.workflow_coordinator import WorkflowCoordinator
from src.utils.logger import logger as powertools_logger


class viper_cvr_gen_uploadWorkflowCoordinator:
    """
    Lightweight coordinator for viper_cvr_gen_upload analysis.

    This class is the FEATURE-SPECIFIC ENTRY POINT in the orchestration flow.

    Flow:
        1. ATAMainService creates this coordinator
        2. Calls process_vtc_entries() with list of VTC documents
        3. This coordinator delegates to WorkflowCoordinator for each VTC
        4. Collects results and returns aggregated response
    """

    def __init__(self, connection_manager: Any, service_registry: Any) -> None:
        """
        Initialize coordinator with shared infrastructure.

        Args:
            connection_manager: MongoDB connection pool manager
            service_registry: Dependency injection container
                             Used to instantiate calculators, engines, etc.
        """
        # Delegate to shared workflow coordinator
        # This gives us access to:
        #   • Bulk data fetching (optimized queries)
        #   • Time window resolution caching
        #   • Pipeline engine (JSON config execution)
        #   • Thread pool for parallel VTC processing
        self._workflow = WorkflowCoordinator(connection_manager, service_registry)
        self.logger = powertools_logger

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters_dict: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries sequentially.

        Each VTC entry represents a comparison (e.g., version A vs version B).

        Args:
            vtc_entries: List of VTC documents from database
                        Each has: base_version, compare_version, release_type, etc.
            parameters_dict: Combined parameters including:
                           • feature: "viper_cvr_gen_upload"
                           • compare_date: "2024-11-14"
                           • platform: "SCXI11BEI"
                           • partner: "cox"
                           • pipeline config (decision_modes, parameters)

        Returns:
            List of analysis results (one per VTC entry)
        """
        results: List[Dict[str, Any]] = []

        # Process each VTC entry using shared workflow
        for vtc_entry in vtc_entries:
            self.logger.debug(
                f"Processing VTC: base={vtc_entry.get('base_version')}, "
                f"compare={vtc_entry.get('compare_version')}",
                extra={"base_version": vtc_entry.get('base_version'), "compare_version": vtc_entry.get('compare_version')}
            )

            # Delegate to shared workflow for this VTC
            result = self._workflow._process_single_vtc_entry(vtc_entry, parameters_dict)

            # Only include successful results
            if result and not result.get('error'):
                results.append(result)

        return results

    def execute_workflow(
        self,
        event: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        pipeline_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Execute workflow for a single VTC entry.

        This is called when processing one VTC at a time.

        Args:
            event: Lambda event with:
                   • feature: feature name
                   • compare_date: analysis date
                   • platform: device platform
                   • partner: optional partner filter
                   • store_results: whether to save to DB
            vtc_entry: VTC document for this comparison
            pipeline_params: Optional pipeline configuration override

        Returns:
            Analysis result dictionary or None on error
        """
        # Build complete parameter set
        parameters: Dict[str, Any] = {
            **(pipeline_params or {}),
            "feature": event.get("feature", "viper_cvr_gen_upload"),
            "platform": event.get("platform", vtc_entry.get("platform")),
            "partner": event.get("partner", vtc_entry.get("partner")),
            "compare_date": event.get("compare_date", vtc_entry.get("compare_date")),
        }

        # Preserve cached time window resolutions
        # (optimization to avoid re-calculating window boundaries)
        if "_cached_time_window_resolutions" in event:
            parameters["_cached_time_window_resolutions"] = \
                event["_cached_time_window_resolutions"]

        # Delegate to shared workflow
        return self._workflow._process_single_vtc_entry(vtc_entry, parameters)
