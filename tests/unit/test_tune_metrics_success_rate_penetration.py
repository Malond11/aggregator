import sys
from pathlib import Path
from typing import Any, Dict, List


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:  # pragma: no cover - import guard
    sys.path.insert(0, str(PROJECT_ROOT))


from shared.ATA.orchestration.coordinators.tune_metrics_success_rate_workflow_coordinator import (  # noqa: E402
    TuneMetricsSuccessRateWorkflowCoordinator,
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
    def __init__(self):
        self.requests: List[Dict[str, Any]] = []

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
        normalized_penetration = penetration
        if isinstance(penetration, list):
            normalized_penetration = tuple(penetration)
        elif penetration is None:
            normalized_penetration = tuple()
        else:
            normalized_penetration = (penetration,)

        self.requests.append(
            {
                "versions": tuple(versions),
                "start": start_date,
                "end": end_date,
                "feature": feature,
                "partner": partner,
                "penetration": normalized_penetration,
                "run_id": run_id,
            }
        )

        return []


class _StubServiceRegistry:
    def __init__(self, fetcher: _StubFetcher):
        self.fetcher = fetcher

    def get_service(self, name: str):
        if name == "data_fetcher":
            return self.fetcher
        raise KeyError(name)


class _StubMetricsCalculator:
    def __init__(self):
        self.last_pipeline_parameters: Dict[str, Any] = {}

    def calculate_metrics_separated(
        self,
        *,
        base_data,
        compare_data,
        base_version,
        compare_version,
        compare_date,
        vtc_entry,
        pipeline_parameters,
        platform,
    ) -> Dict[str, Any]:
        self.last_pipeline_parameters = pipeline_parameters
        return {
            "status": "success",
            "data": [
                {
                    "marker": "tune-success",
                    "base_metrics": 0.5,
                    "compare_metrics": 0.6,
                    "percentage_diff": 0.1,
                    "difference": 0.1,
                    "base_device_count": 10,
                    "compare_device_count": 8,
                    "moving_average": 0.55,
                    "standard_deviation": 0.1,
                }
            ],
        }


class _StubDecisionEngine:
    def __init__(self):
        self.last_pipeline_parameters: Dict[str, Any] = {}

    def calculate_decision_for_all_markers(self, metrics_result, pipeline_parameters):
        self.last_pipeline_parameters = pipeline_parameters
        return [
            {
                "marker": "tune-success",
                "decision": "Go",
                "base_metrics": 0.5,
                "compare_metrics": 0.6,
                "percentage_diff": 0.1,
                "difference": 0.1,
                "base_affected_count": 10,
                "compare_affected_count": 8,
                "moving_average": 0.55,
                "std_dev": 0.1,
                "tickets": "n/a",
            }
        ]


def _build_vtc_entry(sub_type: str = "POD") -> Dict[str, Any]:
    compare_date = "2025-10-24"
    return {
        "_id": "vtc-tune-1",
        "run_id": "run-tune-1",
        "base_version": "BASE-A",
        "compare_version": "CMP-B",
        "base_version_date": compare_date,
        "compare_version_date": compare_date,
        "compare_date": compare_date,
        "partner": "cox",
        "platform": "rdk",
        "release_type": "post",
        "base_total_device_count": 100,
        "compare_total_device_count": 90,
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "sub_type_name": sub_type,
    }


def _bootstrap_coordinator(fetcher: _StubFetcher):
    coordinator = TuneMetricsSuccessRateWorkflowCoordinator(
        connection_manager=object(),
        service_registry=_StubServiceRegistry(fetcher),
    )

    coordinator.metrics_calculator = _StubMetricsCalculator()
    coordinator.decision_engine = _StubDecisionEngine()
    coordinator.logger = _SilentLogger()
    coordinator.penetration_orchestrator.logger = coordinator.logger
    return coordinator


def _build_event() -> Dict[str, Any]:
    return {
        "feature": "tune_metrics_success_rate",
        "platform": "rdk",
        "partner": "cox",
        "compare_date": "2025-10-24",
    }


def test_single_penetration_applies_subtype_suffix():
    fetcher = _StubFetcher()
    coordinator = _bootstrap_coordinator(fetcher)

    vtc_entry = _build_vtc_entry("POD")

    result = coordinator.execute_workflow(_build_event(), vtc_entry, {}, None)

    assert result is not None, "Expected a result document"
    assert fetcher.requests, "Expected at least one fetch invocation"
    assert fetcher.requests[0]["penetration"] == ("general_population_pod",)

    resolved = vtc_entry.get("_resolved_base_penetrations")
    assert resolved == ["general_population_POD"]

    payload = coordinator.metrics_calculator.last_pipeline_parameters
    payload_base = payload["penetration_filters_payload"]["base"]
    assert any(token.lower() == "general_population_pod" for token in payload_base)
    assert payload["penetration_filters"]["context"]["sub_type_name"] == "POD"


def test_combined_penetration_fetches_each_component_with_suffix():
    fetcher = _StubFetcher()
    coordinator = _bootstrap_coordinator(fetcher)

    vtc_entry = _build_vtc_entry("MAPT")
    vtc_entry["base_penetration"] = "I1_I2"
    vtc_entry["current_penetration"] = "I1_I2"

    coordinator.execute_workflow(_build_event(), vtc_entry, {}, None)

    penetrations_lower = {
        tuple(token.lower() for token in request["penetration"])
        for request in fetcher.requests
    }
    assert ("i1_mapt",) in penetrations_lower
    assert ("i2_mapt",) in penetrations_lower

    payload = coordinator.metrics_calculator.last_pipeline_parameters
    base_tokens = payload.get("penetration_filters_base_tokens")
    assert base_tokens == ["I1", "I2"]
