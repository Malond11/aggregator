import pytest
from unittest.mock import MagicMock

from shared.ATA.business_logic.pa_events.decision_engine import PaEventsDecisionEngine


def _make_engine() -> PaEventsDecisionEngine:
    return PaEventsDecisionEngine(logger=MagicMock())


def test_pa_events_decision_engine_normalizes_counts_to_totals():
    engine = _make_engine()
    metrics_result = {
        "raw_details": [
            {
                "marker": "pa_00001",
                "base_metrics": 1.25,
                "compare_metrics": 0.5,
                "base_affected_count": 1000,
                "compare_affected_count": 40,
                "difference": -60.0,
                "moving_average": 1.0,
                "std_dev": 0.2,
                "base_moving_average": 1.0,
                "base_standard_deviation": 0.2,
                "base_total_device_count": 2000,
                "compare_total_devices": 800,
            }
        ],
        "vtc_entry": {"release_type": "pre"},
    }

    pipeline_parameters = {
        "decision_modes": {"pre": {"algorithm": "simplified"}},
        "parameters": {},
    }

    result = engine.calculate_decision_for_all_markers(metrics_result, pipeline_parameters)

    metrics = result["parameters"]["pa_00001"]["metrics"]
    assert metrics["base_device_count"] == 25
    assert metrics["compare_device_count"] == 4
    assert metrics["base_percentage"] == 1.25
    assert metrics["compare_percentage"] == 0.5


def test_pa_events_decision_engine_fallbacks_to_raw_counts_when_totals_missing():
    engine = _make_engine()
    metrics_result = {
        "raw_details": [
            {
                "marker": "pa_fallback",
                "base_metrics": 0.0,
                "compare_metrics": 0.0,
                "base_affected_count": 12,
                "compare_affected_count": 7,
                "difference": 0.0,
                "moving_average": 0.0,
                "std_dev": 0.0,
                "base_moving_average": 0.0,
                "base_standard_deviation": 0.0,
                "base_total_device_count": 0,
                "compare_total_devices": None,
            }
        ],
        "vtc_entry": {"release_type": "post"},
    }

    pipeline_parameters = {
        "decision_modes": {"post": {"algorithm": "simplified"}},
        "parameters": {},
    }

    result = engine.calculate_decision_for_all_markers(metrics_result, pipeline_parameters)

    metrics = result["parameters"]["pa_fallback"]["metrics"]
    assert metrics["base_device_count"] == 12
    assert metrics["compare_device_count"] == 7
