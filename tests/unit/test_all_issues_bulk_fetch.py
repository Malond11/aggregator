import sys
from pathlib import Path
from datetime import datetime
from types import MethodType

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.orchestration.coordinators.all_issues_error_compare_workflow_coordinator import (
    AllIssuesErrorCompareWorkflowCoordinator,
)


class _SilentLogger:
    def info(self, *args, **kwargs):
        pass

    def debug(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass


class _StubFetcher:
    def __init__(self, dataset: pd.DataFrame):
        self.dataset = dataset
        self.requests = []

    def fetch_daily_metrics_bulk_enhanced(
        self,
        *,
        versions,
        start_date,
        end_date,
        feature,
        partner=None,
        platform=None,
        penetration=None,
        group=None,
        run_id=None,
    ):
        self.requests.append(
            {
                "versions": tuple(versions),
                "start": start_date,
                "end": end_date,
                "partner": partner,
                "feature": feature,
                "penetration": penetration,
                "run_id": run_id,
            }
        )
        return self.dataset


def _build_coordinator(dataset: pd.DataFrame) -> AllIssuesErrorCompareWorkflowCoordinator:
    coordinator = object.__new__(AllIssuesErrorCompareWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator.data_fetcher = _StubFetcher(dataset)
    coordinator.pipeline_config = {
        "decision_modes": {
            "pre": {
                "affected_device_count_window": 15,
                "statistical_analysis_window": 15,
            },
            "post": {
                "affected_device_count_window": 1,
                "statistical_analysis_window": 15,
            },
        }
    }
    coordinator.schema_transformer = None
    coordinator.service_registry = None
    coordinator.connection_manager = None
    # Bypass downstream pipeline to focus on fetch behaviour
    def _execute_stub(self, *args, **kwargs):  # pragma: no cover - simple stub
        return {"parameters": {}}

    coordinator._execute_all_issues_pipeline = MethodType(_execute_stub, coordinator)
    return coordinator


def _build_dataset(base_version: str, compare_version: str, metrics_date: str) -> pd.DataFrame:
    timestamp = pd.to_datetime(metrics_date)
    return pd.DataFrame(
        [
            {
                "metrics_date": timestamp,
                "version": base_version,
                "partner": "cox",
                "xconf_group": "general_population",
                "code": "ERR_A",
                "count": 5,
            },
            {
                "metrics_date": timestamp,
                "version": compare_version,
                "partner": "cox",
                "xconf_group": "general_population",
                "code": "ERR_B",
                "count": 3,
            },
        ]
    )


def _build_vtc_entry(release_type: str, compare_date: str) -> dict:
    return {
        "_id": "vtc123",
        "run_id": "run-123",
        "base_version": "A",
        "compare_version": "B",
        "base_version_date": compare_date,
        "compare_version_date": compare_date,
        "compare_date": compare_date,
        "partner": "cox",
        "release_type": release_type,
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "base_total_device_count": 10,
        "compare_total_device_count": 8,
    }


def test_process_single_vtc_entry_fetches_per_vtc_windows_post_release():
    dataset = _build_dataset("A", "B", "2025-10-24")
    coordinator = _build_coordinator(dataset)

    vtc_entry = _build_vtc_entry("post", "2025-10-24")

    coordinator.process_single_vtc_entry(vtc_entry, {})
    requests = coordinator.data_fetcher.requests
    assert len(requests) == 2

    base_request, compare_request = requests

    assert base_request["versions"] == ("A",)
    assert base_request["feature"] == "all_issues_error_compare"
    assert base_request["penetration"] == ["general_population"]
    # Statistical window is 15 days for post-release base fetch
    expected_base_start = datetime(2025, 10, 24) - pd.Timedelta(days=14)
    assert base_request["start"].date() == expected_base_start.date()
    assert base_request["end"].date() == datetime(2025, 10, 24).date()

    assert compare_request["versions"] == ("B",)
    assert compare_request["penetration"] == ["general_population"]
    # Compare window defaults to same-day slice for post-release
    assert compare_request["start"].date() == datetime(2025, 10, 24).date()
    assert compare_request["end"].date() == datetime(2025, 10, 24).date()


def test_process_single_vtc_entry_fetches_extended_window_for_pre_release():
    dataset = _build_dataset("A", "B", "2025-11-05")
    coordinator = _build_coordinator(dataset)

    vtc_entry = _build_vtc_entry("pre", "2025-11-05")

    coordinator.process_single_vtc_entry(vtc_entry, {})
    requests = coordinator.data_fetcher.requests
    assert len(requests) == 2

    base_request, compare_request = requests

    expected_start = datetime(2025, 11, 5) - pd.Timedelta(days=14)

    assert base_request["start"].date() == expected_start.date()
    assert compare_request["start"].date() == expected_start.date()
    assert base_request["end"].date() == datetime(2025, 11, 5).date()
    assert compare_request["end"].date() == datetime(2025, 11, 5).date()
