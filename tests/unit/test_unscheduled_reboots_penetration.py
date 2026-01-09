import sys
from pathlib import Path
from types import MethodType

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.orchestration.coordinators.unscheduled_reboots_workflow_coordinator import (  # noqa: E402
    UnscheduledRebootsWorkflowCoordinator,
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
                "penetration": tuple(penetration or []),
                "run_id": run_id,
            }
        )
        return self.dataset.copy()


class _StubServiceRegistry:
    def __init__(self, fetcher):
        self.fetcher = fetcher

    def get_service(self, name):
        if name == "data_fetcher":
            return self.fetcher
        raise KeyError(name)


class _DualDatasetFetcher:
    """Return different frames for base vs compare versions."""

    def __init__(self, base_df: pd.DataFrame, compare_df: pd.DataFrame):
        self.base_df = base_df
        self.compare_df = compare_df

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
        version = versions[0] if versions else ""
        if version == "BASE_VERSION":
            return self.base_df.copy()
        return self.compare_df.copy()


def _build_dataset(version: str) -> pd.DataFrame:
    timestamp = pd.Timestamp("2025-10-24")
    return pd.DataFrame(
        [
            {
                "metrics_date": timestamp,
                "partner": "cox",
                "platform": "rdkb",
                "version": version,
                "metric_path": "marker_a",
                "device_reported": 10,
                "count": 10,
            }
        ]
    )


def _build_vtc_entry(sub_type: str = "POD") -> dict:
    compare_date = "2025-10-24"
    return {
        "_id": "vtc123",
        "run_id": "run-123",
        "base_version": "A",
        "compare_version": "B",
        "base_version_date": compare_date,
        "compare_version_date": compare_date,
        "compare_date": compare_date,
        "partner": "cox",
        "platform": "rdkb",
        "release_type": "post",
        "base_total_device_count": 100,
        "compare_total_device_count": 90,
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "sub_type_name": sub_type,
    }


def _bootstrap_coordinator(fetcher: _StubFetcher) -> UnscheduledRebootsWorkflowCoordinator:
    service_registry = _StubServiceRegistry(fetcher)
    coordinator = UnscheduledRebootsWorkflowCoordinator(
        connection_manager=object(),
        service_registry=service_registry,
    )

    def _process_stub(
        self,
        base_data,
        compare_data,
        vtc_entry,
        parameters,
        time_windows,
        resolved_dates,
        pipeline_parameters,
        *rest,
    ):  # pragma: no cover - simple stub
        self._last_pipeline_parameters = pipeline_parameters
        return {"parameters": {"marker": {"metrics": {}}}}

    def _result_stub(self, decision_result, vtc_entry, parameters, compare_date):  # pragma: no cover - simple stub
        return {"status": "ok"}

    coordinator._process_through_pipeline = MethodType(_process_stub, coordinator)
    coordinator._create_ata_result_document = MethodType(_result_stub, coordinator)
    coordinator.logger = _SilentLogger()
    coordinator.penetration_orchestrator.logger = coordinator.logger
    return coordinator


def test_process_single_vtc_entry_uses_subtype_filters_for_fetch():
    dataset = _build_dataset("A")
    fetcher = _StubFetcher(dataset)
    coordinator = _bootstrap_coordinator(fetcher)

    vtc_entry = _build_vtc_entry("POD")

    coordinator.process_single_vtc_entry(vtc_entry, {})

    base_request, compare_request = fetcher.requests

    assert base_request["penetration"] == ("general_population_POD",)
    assert compare_request["penetration"] == ("general_population_POD",)
    assert vtc_entry["_resolved_base_penetrations"] == ["general_population_POD"]
    assert coordinator._last_pipeline_parameters["penetration_filters"]["pipeline_payload"]["base"] == [
        "general_population_POD"
    ]


def test_combined_penetration_iterates_components_with_subtype_suffix():
    dataset = _build_dataset("A")
    fetcher = _StubFetcher(dataset)
    coordinator = _bootstrap_coordinator(fetcher)

    vtc_entry = _build_vtc_entry("MAPT")
    vtc_entry["base_penetration"] = "I1_I2"
    vtc_entry["current_penetration"] = "I1_I2"

    coordinator.process_single_vtc_entry(vtc_entry, {})

    assert len(fetcher.requests) >= 2
    recorded_penetrations = {request["penetration"] for request in fetcher.requests}
    assert ("I1_MAPT",) in recorded_penetrations
    assert ("I2_MAPT",) in recorded_penetrations


def test_base_markers_preserved_when_maintenance_window_filters_compare():
    timestamp = pd.Timestamp("2025-11-12 07:00:00")

    base_df = pd.DataFrame(
        [
            {
                "code": "marker_a",
                "count": 5,
                "metrics_average": 10.0,
                "metrics_percentage": 10.0,
                "metrics_date": timestamp,
                "xconf_group": "pi30",
                "partner": "comcast",
                "version": "BASE_VERSION",
                "timestamp": timestamp,
            },
            {
                "code": "marker_b",
                "count": 3,
                "metrics_average": 6.0,
                "metrics_percentage": 6.0,
                "metrics_date": timestamp,
                "xconf_group": "pi30",
                "partner": "comcast",
                "version": "BASE_VERSION",
                "timestamp": timestamp,
            },
        ]
    )

    compare_df = pd.DataFrame(
        [
            {
                "code": "marker_a",
                "count": 2,
                "metrics_average": 4.0,
                "metrics_percentage": 4.0,
                "metrics_date": timestamp,
                "xconf_group": "pi30",
                "partner": "comcast",
                "version": "COMPARE_VERSION",
                "timestamp": timestamp,
            }
        ]
    )

    fetcher = _DualDatasetFetcher(base_df, compare_df)
    service_registry = _StubServiceRegistry(fetcher)
    coordinator = UnscheduledRebootsWorkflowCoordinator(
        connection_manager=object(),
        service_registry=service_registry,
    )

    vtc_entry = {
        "_id": "vtc123",
        "run_id": "run-123",
        "base_version": "BASE_VERSION",
        "compare_version": "COMPARE_VERSION",
        "base_version_date": "2025-11-12",
        "compare_version_date": "2025-11-12",
        "compare_date": "2025-11-12",
        "partner": "Comcast",
        "platform": "rdkb",
        "release_type": "pre",
        "base_total_device_count": 100,
        "compare_total_device_count": 90,
        "base_penetration": "PI30",
        "current_penetration": "PI30",
    }

    # Suppress noisy structured logging in test output
    coordinator.logger = _SilentLogger()
    coordinator.penetration_orchestrator.logger = coordinator.logger
    coordinator.metrics_calculator.logger = coordinator.logger
    coordinator.decision_engine.logger = coordinator.logger

    result = coordinator.process_single_vtc_entry(
        vtc_entry, {"maintenance_window_enabled": True}
    )
    assert result is not None
    assert set(result["parameters"].keys()) == {"marker_a", "marker_b"}


def test_maintenance_window_disabled_keeps_compare_rows():
    timestamp = pd.Timestamp("2025-11-12 07:00:00")

    base_df = pd.DataFrame(
        [
            {
                "code": "marker_a",
                "count": 5,
                "metrics_average": 10.0,
                "metrics_percentage": 10.0,
                "metrics_date": timestamp,
                "xconf_group": "pi30",
                "partner": "comcast",
                "version": "BASE_VERSION",
                "timestamp": timestamp,
            }
        ]
    )

    compare_df = pd.DataFrame(
        [
            {
                "code": "marker_a",
                "count": 2,
                "metrics_average": 4.0,
                "metrics_percentage": 4.0,
                "metrics_date": timestamp,
                "xconf_group": "pi30",
                "partner": "comcast",
                "version": "COMPARE_VERSION",
                "timestamp": timestamp,
            }
        ]
    )

    coordinator = UnscheduledRebootsWorkflowCoordinator(
        connection_manager=object(),
        service_registry=_StubServiceRegistry(
            _DualDatasetFetcher(base_df, compare_df)
        ),
    )

    vtc_entry = {
        "_id": "vtc123",
        "run_id": "run-456",
        "base_version": "BASE_VERSION",
        "compare_version": "COMPARE_VERSION",
        "base_version_date": "2025-11-12",
        "compare_version_date": "2025-11-12",
        "compare_date": "2025-11-12",
        "partner": "Comcast",
        "platform": "rdkb",
        "release_type": "pre",
        "base_total_device_count": 100,
        "compare_total_device_count": 90,
        "base_penetration": "PI30",
        "current_penetration": "PI30",
    }

    coordinator.logger = _SilentLogger()
    coordinator.penetration_orchestrator.logger = coordinator.logger
    coordinator.metrics_calculator.logger = coordinator.logger
    coordinator.decision_engine.logger = coordinator.logger

    result = coordinator.process_single_vtc_entry(vtc_entry, {})
    assert result is not None
    marker_a = result["parameters"].get("marker_a", {})
    assert marker_a
    metrics = marker_a.get("metrics", {})
    assert metrics.get("compare_device_count") == 2
