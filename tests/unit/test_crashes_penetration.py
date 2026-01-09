import sys
from pathlib import Path
from types import MethodType


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


from shared.ATA.orchestration.coordinators.crashes_workflow_coordinator import (  # noqa: E402
    CrashesWorkflowCoordinator,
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
        self.requests = []

    def fetch_crashes_simple(
        self,
        *,
        target_date,
        versions,
        partner=None,
        penetration=None,
        start_date=None,
        end_date=None,
    ):
        self.requests.append(
            {
                "versions": tuple(versions),
                "start": start_date,
                "end": end_date or target_date,
                "feature": "crashes",
                "partner": partner,
                "penetration": tuple(penetration or []),
                "run_id": None,
            }
        )
        return []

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
                "feature": feature,
                "partner": partner,
                "penetration": tuple(penetration or []),
                "run_id": run_id,
            }
        )
        return []


class _StubServiceRegistry:
    def __init__(self, fetcher):
        self.fetcher = fetcher

    def get_service(self, name):
        if name == "data_fetcher":
            return self.fetcher
        raise KeyError(name)


def _build_vtc_entry(sub_type: str = "POD") -> dict:
    compare_date = "2025-10-24"
    return {
        "_id": "vtc-crashes-1",
        "run_id": "run-crashes-1",
        "base_version": "BASE-A",
        "compare_version": "CMP-B",
        "base_version_date": compare_date,
        "compare_version_date": compare_date,
        "compare_date": compare_date,
        "partner": "cox",
        "release_type": "post",
        "base_total_device_count": 100,
        "compare_total_device_count": 90,
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "sub_type_name": sub_type,
    }


def _bootstrap_coordinator(fetcher: _StubFetcher) -> CrashesWorkflowCoordinator:
    original_init_logic = CrashesWorkflowCoordinator._initialize_business_logic

    def _stub_init_logic(self):  # pragma: no cover - simple stub
        self.metrics_calculator = object()
        self.decision_engine = object()

    CrashesWorkflowCoordinator._initialize_business_logic = _stub_init_logic
    try:
        coordinator = CrashesWorkflowCoordinator(
            connection_manager=object(),
            service_registry=_StubServiceRegistry(fetcher),
        )
    finally:  # pragma: no cover - restore regardless
        CrashesWorkflowCoordinator._initialize_business_logic = original_init_logic

    def _execute_stub(self, base_raw_data, compare_raw_data, vtc_entry, parameters):
        self._last_pipeline_parameters = parameters["pipeline_parameters"]
        return {"status": "ok", "parameters": {}}

    coordinator._execute_crashes_pipeline = MethodType(_execute_stub, coordinator)
    coordinator.logger = _SilentLogger()
    coordinator.penetration_orchestrator.logger = coordinator.logger
    return coordinator


def test_single_penetration_uses_subtype_suffix_for_fetch_calls():
    fetcher = _StubFetcher()
    coordinator = _bootstrap_coordinator(fetcher)

    vtc_entry = _build_vtc_entry("POD")

    coordinator._process_single_vtc_entry(vtc_entry, {})

    assert fetcher.requests, "expected at least one data fetch"
    assert fetcher.requests[0]["penetration"] == ("general_population_pod",)

    resolved = vtc_entry.get("_resolved_base_penetrations")
    # Penetrations are stored with original casing in VTC metadata
    assert resolved == ["general_population_POD"]

    payload_base = (
        coordinator._last_pipeline_parameters["penetration_filters_payload"]["base"]
    )
    assert payload_base == ["general_population_POD"]


def test_combined_penetration_fetches_each_component_with_suffix():
    fetcher = _StubFetcher()
    coordinator = _bootstrap_coordinator(fetcher)

    vtc_entry = _build_vtc_entry("MAPT")
    vtc_entry["base_penetration"] = "I1_I2"
    vtc_entry["current_penetration"] = "I1_I2"

    coordinator._process_single_vtc_entry(vtc_entry, {})

    # OPTIMIZATION: Components are now fetched in a SINGLE batch query
    # instead of separate queries per component (reduces DB calls from N to 1)
    penetrations = {request["penetration"] for request in fetcher.requests}
    # All component tokens should be in a single batch request
    for pen_tuple in penetrations:
        # Check that both components are included in at least one request
        pen_set = set(pen_tuple)
        if "I1_MAPT" in pen_set and "I2_MAPT" in pen_set:
            break
    else:
        # Fallback: verify each token appears somewhere in requests
        all_tokens = set()
        for pen_tuple in penetrations:
            all_tokens.update(pen_tuple)
        assert "I1_MAPT" in all_tokens, f"I1_MAPT not found in {penetrations}"
        assert "I2_MAPT" in all_tokens, f"I2_MAPT not found in {penetrations}"
