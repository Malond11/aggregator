"""
Phase 6 Unit Tests: Coordinator Penetration Sub-Type Propagation & Logging

Focus:
  - Ensure coordinators propagate sub_type_name through penetration filter construction.
  - Validate suffixed penetration tokens appear when subtype valid.
  - Confirm structured logs 'penetration_context_resolved' and 'penetration_filters_built' are emitted.
  - Strict subtype mode is permanent (merged mode removed).
  - Backward compatibility: invalid subtype ignored, unsuffixed filters preserved.
  - Basic coverage for SpeedTest coordinator path.

NOTE:
  These tests do NOT validate downstream business logic decisions or metrics.
  They focus purely on filter generation & logging side-effects of subtype integration.

Test Strategy:
  - Patch global subtype configuration (_ALLOWED_SUB_TYPES) directly.
  - Patch log_operation to capture structured events without relying on external logging systems.
  - Use Python logging handler to capture warnings (e.g., zero-match conditions if needed later).
"""

import logging
import os, sys
import pytest

# Repository root path injection for package imports (enables 'shared.ATA' imports when running tests directly)
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

# Coordinators under test
from shared.ATA.orchestration.coordinators.crashes_workflow_coordinator import (
    CrashesWorkflowCoordinator,
)
from shared.ATA.orchestration.coordinators.app_errors_workflow_coordinator import (
    AppErrorsWorkflowCoordinator,
)
from shared.ATA.orchestration.coordinators.speed_test_workflow_coordinator import (
    SpeedTestWorkflowCoordinator,
)

# Penetration utilities (for global config overrides)
import shared.ATA.orchestration.penetration_utils as pen_utils

# Logger patch target
import src.utils.logger as logger_module


# ---------------------------------------------------------------------------
# Helper Fixtures & Utilities
# ---------------------------------------------------------------------------


class _StubServiceRegistry:
    """Minimal stub ServiceRegistry interface used by coordinators."""

    def __init__(self, test_logger):
        self._services = {"logger": test_logger, "data_fetcher": _StubDataFetcher()}

    def get_service(self, name: str):
        return self._services.get(name)


class _StubDataFetcher:
    """Minimal data_fetcher stub (only what speed_test coordinator may touch)."""

    def fetch_daily_metrics_bulk_enhanced(
        self,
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
        # Return empty list to exercise coordinator logic without data dependency
        return []


@pytest.fixture(autouse=True)
def reset_penetration_config():
    """
    Reset / configure penetration subtype environment for each test.
    Ensures deterministic behavior independent of external JSON config files.
    """
    pen_utils._PENETRATION_MAP = {
        "I1": "i1",
        "I2": "i2",
        "GENERAL_POPULATION": "general_population",
    }
    pen_utils._ALLOWED_SUB_TYPES = {"ewan", "mapt", "pod", "fdx"}
    yield
    # Cleanup (optional)
    pen_utils._PENETRATION_MAP = None
    pen_utils._ALLOWED_SUB_TYPES = None


@pytest.fixture
def capture_events(monkeypatch):
    """
    Capture structured log_operation events emitted by coordinators.
    Returns:
        list of dicts (each dict: {"event": <name>, "details": {...}, "status": ...})
    NOTE:
        Coordinators import log_operation directly (from src.utils.logger import log_operation),
        so patching only src.utils.logger.log_operation is insufficient after import.
        We patch each coordinator module's local reference plus penetration_utils to
        ensure events are captured.
    """
    events = []

    def _capture(event, details=None, status="info"):
        events.append(
            {
                "event": event,
                "details": details or {},
                "status": status,
            }
        )

    # Patch original logger module function
    monkeypatch.setattr(logger_module, "log_operation", _capture)

    # Patch penetration_utils (used by build_penetration_filter_sets)
    monkeypatch.setattr(pen_utils, "log_operation", _capture)

    # Patch each coordinator module's imported symbol
    import shared.ATA.orchestration.coordinators.crashes_workflow_coordinator as _cwc
    import shared.ATA.orchestration.coordinators.app_errors_workflow_coordinator as _aewc
    import shared.ATA.orchestration.coordinators.speed_test_workflow_coordinator as _stwc

    monkeypatch.setattr(_cwc, "log_operation", _capture, raising=False)
    monkeypatch.setattr(_aewc, "log_operation", _capture, raising=False)
    monkeypatch.setattr(_stwc, "log_operation", _capture, raising=False)

    return events


@pytest.fixture
def test_logger():
    """
    Provide a test logger that captures WARNING/INFO level messages if needed.
    """
    logger = logging.getLogger("penetration_test_logger")
    logger.setLevel(logging.DEBUG)
    # Clear existing handlers to avoid duplicate output
    logger.handlers = []
    handler = logging.StreamHandler()
    handler.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    return logger


def _build_vtc_entry(
    feature: str = "crashes",
    base_pen: str = "I1",
    current_pen: str = "I1",
    sub_type: str = "ewan",
    comparison_type: str = "Standard",
    run_id: str = "test-run",
):
    return {
        "_id": f"vtc-{feature}-1",
        "feature": feature,
        "base_version": "BASE_1",
        "compare_version": "COMPARE_1",
        "compare_date": "2024-11-14",
        "partner": "cox",
        "base_penetration": base_pen,
        "current_penetration": current_pen,
        "sub_type_name": sub_type,
        "comparison_type": comparison_type,
        "run_id": run_id,
        "release_type": "post",
        "base_total_device_count": 100,
        "compare_total_device_count": 120,
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_subtype_propagation_crashes(capture_events, test_logger):
    """
    Valid subtype should produce suffixed penetration filters + structured logs.
    """
    registry = _StubServiceRegistry(test_logger)
    coord = CrashesWorkflowCoordinator(
        connection_manager=None, service_registry=registry
    )
    vtc_entry = _build_vtc_entry(feature="crashes", sub_type="ewan")

    context = coord._resolve_penetration_filters(vtc_entry, strategy_metadata={})
    # Verify base_filters contain suffixed token
    assert any(x.endswith("_ewan") for x in context["base_filters"]), (
        "Expected suffixed base filter"
    )
    # Structured log assertions
    pc_entries = [
        e for e in capture_events if e["event"] == "penetration_context_resolved"
    ]
    pf_entries = [
        e for e in capture_events if e["event"] == "penetration_filters_built"
    ]
    assert pc_entries, "penetration_context_resolved log missing"
    assert pf_entries, "penetration_filters_built log missing"
    assert pc_entries[-1]["details"]["sub_type"] == "ewan"
    assert pf_entries[-1]["details"]["sub_type"] == "ewan"
    # Strict mode field present
    assert "subtype_strict_mode" in pf_entries[-1]["details"]


def test_subtype_propagation_app_errors(capture_events, test_logger):
    """
    App Errors coordinator should propagate subtype same as crashes.
    """
    registry = _StubServiceRegistry(test_logger)
    coord = AppErrorsWorkflowCoordinator(
        connection_manager=None, service_registry=registry
    )
    vtc_entry = _build_vtc_entry(feature="app_errors", sub_type="pod")

    context = coord._resolve_penetration_filters(vtc_entry, strategy_metadata={})
    assert any(x.endswith("_pod") for x in context["base_filters"]), (
        "Expected suffixed base filter for subtype pod"
    )

    pc_entries = [
        e for e in capture_events if e["event"] == "penetration_context_resolved"
    ]
    pf_entries = [
        e for e in capture_events if e["event"] == "penetration_filters_built"
    ]
    assert pc_entries and pf_entries
    assert pc_entries[-1]["details"]["sub_type"] == "pod"
    assert pf_entries[-1]["details"]["sub_type"] == "pod"


def test_invalid_subtype_ignored(capture_events, test_logger):
    """
    Invalid subtype should NOT produce suffixed tokens; logs should show sub_type None.
    """
    registry = _StubServiceRegistry(test_logger)
    coord = CrashesWorkflowCoordinator(
        connection_manager=None, service_registry=registry
    )
    vtc_entry = _build_vtc_entry(feature="crashes", sub_type="INVALIDXYZ")

    context = coord._resolve_penetration_filters(vtc_entry, strategy_metadata={})
    # No suffixed filters expected
    assert not any(x.endswith("_invalidxyz") for x in context["base_filters"])
    pc_entries = [
        e for e in capture_events if e["event"] == "penetration_context_resolved"
    ]
    assert pc_entries
    assert pc_entries[-1]["details"]["sub_type"] is None


# def test_suffix_merge_mode_includes_unsuffixed_and_suffixed removed:
# Merge (legacy + suffixed) mode has been deprecated; strict suffixed-only mode is permanent.


def test_suffix_strict_mode_excludes_unsuffixed(capture_events, test_logger):
    """
    Strict subtype mode is permanent: only suffixed tokens should remain.
    """
    registry = _StubServiceRegistry(test_logger)
    coord = CrashesWorkflowCoordinator(
        connection_manager=None, service_registry=registry
    )
    vtc_entry = _build_vtc_entry(feature="crashes", sub_type="ewan")

    context = coord._resolve_penetration_filters(vtc_entry, strategy_metadata={})
    base_filters = context["base_filters"]
    assert any(f == "i1_ewan" for f in base_filters)
    assert not any(f == "i1" for f in base_filters), (
        "Unsuffixed token should not appear in strict subtype mode"
    )


def test_speed_test_coordinator_logging(capture_events, test_logger):
    """
    SpeedTest coordinator path should log both penetration_context_resolved & penetration_filters_built.
    """
    registry = _StubServiceRegistry(test_logger)
    coord = SpeedTestWorkflowCoordinator(
        connection_manager=None, service_registry=registry
    )

    vtc_entry = _build_vtc_entry(feature="speed_test", sub_type="fdx")

    # Provide minimal parameters (bulk_daily_metrics optional)
    parameters = {
        "bulk_daily_metrics": [],
        "pipeline_parameters": {},
    }

    result = coord._process_single_vtc_entry(vtc_entry, parameters)
    assert result is not None, "Coordinator returned None unexpectedly"

    pc_entries = [
        e for e in capture_events if e["event"] == "penetration_context_resolved"
    ]
    pf_entries = [
        e for e in capture_events if e["event"] == "penetration_filters_built"
    ]
    assert pc_entries, "Missing penetration_context_resolved log for speed_test"
    assert pf_entries, "Missing penetration_filters_built log for speed_test"

    # Validate subtype in logs
    assert pc_entries[-1]["details"]["sub_type"] == "fdx"
    assert pf_entries[-1]["details"]["sub_type"] == "fdx"


def test_crashes_context_contains_effective_fields(capture_events, test_logger):
    """
    Validate returned context includes effective_base / effective_compare penetration fields.
    """
    registry = _StubServiceRegistry(test_logger)
    coord = CrashesWorkflowCoordinator(
        connection_manager=None, service_registry=registry
    )
    vtc_entry = _build_vtc_entry(feature="crashes", sub_type="ewan")

    context = coord._resolve_penetration_filters(vtc_entry, strategy_metadata={})
    assert "effective_base" in context
    assert "effective_compare" in context
    assert context["effective_base"] is not None
    assert context["effective_compare"] is not None


def test_subtype_numeric_base_mapping(capture_events, test_logger):
    """
    Numeric base penetration should map to general_population_<suffix>.
    """
    registry = _StubServiceRegistry(test_logger)
    coord = CrashesWorkflowCoordinator(
        connection_manager=None, service_registry=registry
    )
    vtc_entry = _build_vtc_entry(
        feature="crashes", base_pen="25", current_pen="25", sub_type="mapt"
    )

    context = coord._resolve_penetration_filters(vtc_entry, strategy_metadata={})
    assert any(f == "general_population_mapt" for f in context["base_filters"]), (
        "Expected numeric mapping to general_population_<suffix>"
    )
    pf_entries = [
        e for e in capture_events if e["event"] == "penetration_filters_built"
    ]
    assert pf_entries
    assert "general_population_mapt" in pf_entries[-1]["details"]["base_filters"]


def test_already_suffixed_not_double_applied(capture_events, test_logger):
    """
    Token already suffixed should not receive duplicate suffix.
    """
    registry = _StubServiceRegistry(test_logger)
    coord = CrashesWorkflowCoordinator(
        connection_manager=None, service_registry=registry
    )
    # Provide base_penetration already suffixed
    vtc_entry = _build_vtc_entry(
        feature="crashes",
        base_pen="I1_ewan",
        current_pen="I1_ewan",
        sub_type="ewan",
    )

    context = coord._resolve_penetration_filters(vtc_entry, strategy_metadata={})
    base_filters = context["base_filters"]
    # Ensure no double suffix like i1_ewan_ewan
    assert not any(f.endswith("_ewan_ewan") for f in base_filters), (
        "Duplicate suffix applied"
    )
    assert any(f == "i1_ewan" for f in base_filters)


# ---------------------------------------------------------------------------
# Optional future test placeholders (parking lot for expansion)
# ---------------------------------------------------------------------------


@pytest.mark.skip(reason="Pending Phase 7 synthetic data integration")
def test_zero_match_warning_future():
    """
    Placeholder: Will validate warning log when penetration filtering yields zero matches.
    """
    pass
