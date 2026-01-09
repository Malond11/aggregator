import json
from datetime import datetime
from pathlib import Path

import pytest

from tests.test_runner import FileBasedDataFetcher
from shared.ATA.orchestration.coordinators.tune_latency_time_workflow_coordinator import (
    TuneLatencyTimeWorkflowCoordinator,
)


class _StubConnectionManager:
    pass


class _StubServiceRegistry:
    def __init__(self, data_fetcher):
        self._data_fetcher = data_fetcher

    def get_service(self, name):
        if name == "data_fetcher":
            return self._data_fetcher
        raise KeyError(name)


@pytest.fixture(scope="module")
def _tune_latency_time_fixtures():
    config_path = Path("tests/test_data/test_runner_config.json")
    config = json.loads(config_path.read_text())
    fetcher = FileBasedDataFetcher(Path("tests/test_data"), config)
    registry = _StubServiceRegistry(fetcher)
    coordinator = TuneLatencyTimeWorkflowCoordinator(_StubConnectionManager(), registry)

    vtc_path = Path("tests/test_data/tune_latency_time/vtc/vtc.json")
    raw_vtc = json.loads(vtc_path.read_text())
    if isinstance(raw_vtc, list):
        assert raw_vtc, "VTC fixture must contain at least one entry"
        vtc_entry = raw_vtc[0]
    else:
        vtc_entry = raw_vtc

    event = {
        "feature": "tune_latency_time",
        "platform": vtc_entry.get("platform"),
        "partner": vtc_entry.get("partner"),
        "compare_date": vtc_entry.get("compare_date", "2025-11-12"),
    }

    return coordinator, event, vtc_entry


def test_execute_workflow_handles_combined_penetration(_tune_latency_time_fixtures):
    coordinator, event, vtc_entry = _tune_latency_time_fixtures

    # Sanity: ensure combined penetration input
    assert "_" in vtc_entry["current_penetration"]

    result = coordinator.execute_workflow(event, vtc_entry, coordinator.pipeline_config)

    assert result is not None, "Coordinator should return a result document"
    params = result.get("parameters") or {}
    assert params, "Combined penetration run should produce marker metrics"

    # Each marker should retain component metadata injected during aggregation
    sample_metrics = next(iter(params.values()))["metrics"]
    assert "base_device_count" in sample_metrics
    assert "compare_device_count" in sample_metrics
