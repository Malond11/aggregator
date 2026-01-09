import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.business_logic.tickets.metrics_calculator import TicketsMetricsCalculator


def _base_pipeline_params():
    return {
        "comparison_temporal_config": {"mode": "date_wise"},
        "comparison_type": "Date Wise Comparison",
        "statistical_analysis_window": 15,
        "affected_device_count_window": 1,
        "TICKETS_THRESHOLD": 1,
    }


def _base_vtc_entry():
    return {
        "run_id": "tickets_test_run",
        "base_total_device_count": 271417,
        "compare_total_device_count": 581,
        "base_penetration": "general_population",
        "current_penetration": "i1",
        "comparison_type": "Date Wise Comparison",
    }


def _build_dataframe(rows):
    df = pd.DataFrame(rows)
    if not df.empty:
        df.loc[:, "metrics_date"] = pd.to_datetime(df["metrics_date"])
    return df


def _base_row():
    return {
        "metrics_date": "2025-10-30",
        "all_fields": "base_v",
        "code": "VID",
        "count": 100,
        "device_reported": 100,
        "xconf_group": "general_population",
        "partner": "videotron",
    }


def _compare_row():
    return {
        "metrics_date": "2025-10-30",
        "all_fields": "compare_v",
        "code": "VID",
        "count": 50,
        "device_reported": 50,
        "xconf_group": "i1",
        "partner": "videotron",
    }


def test_tickets_preserves_base_slice_when_compare_missing():
    calculator = TicketsMetricsCalculator()
    raw_df = _build_dataframe([_base_row()])

    result = calculator.calculate_metrics(
        raw_data=raw_df,
        pipeline_parameters=_base_pipeline_params(),
        base_version="base_v",
        compare_version="compare_v",
        base_version_date="2025-10-30",
        compare_version_date="2025-10-30",
        compare_date="2025-10-30",
        partner="Videotron",
        vtc_entry=_base_vtc_entry(),
    )

    assert result["status"] == "success"
    assert result["data"], "Expected ticket metrics to be emitted"

    marker = result["data"][0]
    assert marker["base_affected_count"] == 100
    assert marker["compare_affected_count"] == 0
    assert marker["difference"] == -100

    slice_status = result["metadata"]["slice_status"]
    assert slice_status["base_day_missing"] is False
    assert slice_status["compare_day_missing"] is True

    device_ctx = result["metadata"]["device_count_context"]
    assert device_ctx["base_count_source"] == "data"
    assert device_ctx["compare_count_source"] == "vtc_fallback"
    assert device_ctx["base_total_device_count"] == 100
    assert device_ctx["compare_total_device_count"] == 581


def test_tickets_preserves_compare_slice_when_base_missing():
    calculator = TicketsMetricsCalculator()
    raw_df = _build_dataframe([_compare_row()])

    result = calculator.calculate_metrics(
        raw_data=raw_df,
        pipeline_parameters=_base_pipeline_params(),
        base_version="base_v",
        compare_version="compare_v",
        base_version_date="2025-10-30",
        compare_version_date="2025-10-30",
        compare_date="2025-10-30",
        partner="Videotron",
        vtc_entry=_base_vtc_entry(),
    )

    assert result["status"] == "success"
    assert result["data"], "Expected ticket metrics to be emitted"

    marker = result["data"][0]
    assert marker["base_affected_count"] == 0
    assert marker["compare_affected_count"] == 50
    assert marker["difference"] == 100

    slice_status = result["metadata"]["slice_status"]
    assert slice_status["base_day_missing"] is True
    assert slice_status["compare_day_missing"] is False

    device_ctx = result["metadata"]["device_count_context"]
    assert device_ctx["base_count_source"] == "vtc_fallback"
    assert device_ctx["compare_count_source"] == "data"
    assert device_ctx["base_total_device_count"] == 271417
    assert device_ctx["compare_total_device_count"] == 50


def test_tickets_returns_no_data_when_both_slices_missing():
    calculator = TicketsMetricsCalculator()
    # Data present but filtered out due to mismatched date, ensuring both slices empty
    stale_row = _base_row()
    stale_row["metrics_date"] = "2025-10-29"
    raw_df = _build_dataframe([stale_row])

    result = calculator.calculate_metrics(
        raw_data=raw_df,
        pipeline_parameters=_base_pipeline_params(),
        base_version="base_v",
        compare_version="compare_v",
        base_version_date="2025-10-30",
        compare_version_date="2025-10-30",
        compare_date="2025-10-30",
        partner="Videotron",
        vtc_entry=_base_vtc_entry(),
    )

    assert result["status"] == "no_data"
    slice_status = result["metadata"]["slice_status"]
    assert slice_status["base_day_missing"] is True
    assert slice_status["compare_day_missing"] is True
