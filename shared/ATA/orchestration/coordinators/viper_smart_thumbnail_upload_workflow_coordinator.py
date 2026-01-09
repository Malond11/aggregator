"""Lightweight viper_smart_thumbnail_upload workflow coordinator leveraging the shared pipeline."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from shared.ATA.orchestration.workflow_coordinator import WorkflowCoordinator
from src.utils.logger import logger as powertools_logger


class viper_smart_thumbnail_uploadWorkflowCoordinator:
    """Minimal coordinator that delegates viper_smart_thumbnail_upload processing to the core workflow."""

    def __init__(self, connection_manager: Any, service_registry: Any) -> None:
        self._workflow = WorkflowCoordinator(connection_manager, service_registry)
        self.logger = powertools_logger

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters_dict: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Process each VTC entry using the shared workflow coordinator."""
        results: List[Dict[str, Any]] = []
        for vtc_entry in vtc_entries:
            result = self._workflow._process_single_vtc_entry(vtc_entry, parameters_dict)
            if result and not result.get('error'):
                results.append(result)
        return results

    def execute_workflow(
        self,
        event: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        pipeline_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Execute the shared workflow for a single VTC entry."""
        parameters: Dict[str, Any] = {
            **(pipeline_params or {}),
            "feature": event.get("feature", "viper_smart_thumbnail_upload"),
            "platform": event.get("platform", vtc_entry.get("platform")),
            "partner": event.get("partner", vtc_entry.get("partner")),
            "compare_date": event.get("compare_date", vtc_entry.get("compare_date")),
        }

        # Preserve any cached time window resolutions supplied via the event.
        if "_cached_time_window_resolutions" in event:
            parameters["_cached_time_window_resolutions"] = event["_cached_time_window_resolutions"]

        return self._workflow._process_single_vtc_entry(vtc_entry, parameters)
