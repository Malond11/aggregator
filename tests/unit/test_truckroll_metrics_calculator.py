import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.business_logic.truckroll.metrics_calculator import TruckrollMetricsCalculator


def _base_pipeline_params():
    return {
        "comparison_temporal_config": {"mode": "date_wise"},
        "comparison_type": "Date Wise Comparison",
        "statistical_analysis_window": 15,
        "affected_device_count_window": 1,
        "TRUCKROLL_THRESHOLD": 5,
    }


def _base_vtc_entry():
    return {
        "run_id": "truckroll_test_run",
        "base_total_device_count": 271417,
        "compare_total_device_count": 581,
        "base_penetration": "general_population",
        "current_penetration": "i1",
        "comparison_type": "Date Wise Comparison",
    }


def _frame(rows):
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
        "metrics_average": 25.0,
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
        "metrics_average": 10.0,
        "xconf_group": "i1",
        "partner": "videotron",
    }


def test_truckroll_preserves_base_slice_when_compare_missing():
    calculator = TruckrollMetricsCalculator()
    raw_df = _frame([_base_row()])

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
    assert result["data"]
    marker = result["data"][0]
    assert marker["base_affected_count"] == 100
    assert marker["compare_affected_count"] == 0
    assert marker["difference"] == -100.0

    slice_status = result["metadata"]["slice_status"]
    assert slice_status["base_day_missing"] is False
    assert slice_status["compare_day_missing"] is True

    device_ctx = result["metadata"]["device_count_context"]
    assert device_ctx["base_count_source"] == "data"
    assert device_ctx["compare_count_source"] == "vtc_fallback"
    assert device_ctx["base_total_device_count"] == 100
    assert device_ctx["compare_total_device_count"] == 581


def test_truckroll_preserves_compare_slice_with_sentinel_when_base_missing():
    calculator = TruckrollMetricsCalculator()
    raw_df = _frame([_compare_row()])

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
    assert result["data"]
    marker = result["data"][0]
    assert marker["base_affected_count"] == 0
    assert marker["compare_affected_count"] == 50
    assert marker["difference"] == -9999.0

    slice_status = result["metadata"]["slice_status"]
    assert slice_status["base_day_missing"] is True
    assert slice_status["compare_day_missing"] is False

    device_ctx = result["metadata"]["device_count_context"]
    assert device_ctx["base_count_source"] == "vtc_fallback"
    assert device_ctx["compare_count_source"] == "data"
    assert device_ctx["base_total_device_count"] == 271417
    assert device_ctx["compare_total_device_count"] == 50


def test_truckroll_returns_no_data_when_both_slices_missing():
    calculator = TruckrollMetricsCalculator()
    stale = _base_row()
    stale["metrics_date"] = "2025-10-29"
    raw_df = _frame([stale])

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
