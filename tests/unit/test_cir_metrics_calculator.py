import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.business_logic.cir.metrics_calculator import CirMetricsCalculator


def _build_base_day_dataframe():
    return pd.DataFrame(
        {
            "metrics_date": pd.to_datetime(["2025-10-30"]),
            "all_fields": ["base_v"],
            "code": ["VID"],
            "count": [100],
            "device_reported": [100],
            "xconf_group": ["general_population"],
            "partner": ["videotron"],
            "_data_source": ["base"],
        }
    )


def _build_compare_day_dataframe():
    return pd.DataFrame(
        {
            "metrics_date": pd.to_datetime(["2025-10-30"]),
            "all_fields": ["compare_v"],
            "code": ["VID"],
            "count": [50],
            "device_reported": [50],
            "xconf_group": ["i1"],
            "partner": ["videotron"],
            "_data_source": ["compare"],
        }
    )


def _build_base_stat_dataframe():
    return pd.DataFrame(
        {
            "metrics_date": pd.to_datetime(["2025-10-28", "2025-10-29", "2025-10-30"]),
            "all_fields": ["base_v", "base_v", "base_v"],
            "code": ["VID", "VID", "VID"],
            "count": [90, 95, 100],
            "device_reported": [90, 95, 100],
            "xconf_group": ["general_population", "general_population", "general_population"],
            "partner": ["videotron", "videotron", "videotron"],
            "_data_source": ["base", "base", "base"],
        }
    )


def _base_pipeline_params():
    return {
        "release_type": "post",
        "comparison_type": "Date Wise Comparison",
    }


def _base_vtc_entry():
    return {
        "run_id": "rdkb_test_run",
        "base_total_device_count": 271417,
        "compare_total_device_count": 581,
    }


def test_cir_handles_missing_compare_slice_with_zero_metrics():
    calculator = CirMetricsCalculator()
    base_df = _build_base_day_dataframe()
    compare_df = _build_compare_day_dataframe().iloc[0:0]
    stats_df = _build_base_stat_dataframe()

    result = calculator.calculate_metrics_separated(
        base_raw_data=base_df,
        compare_raw_data=compare_df,
        base_statistical_data=stats_df,
        base_version="base_v",
        compare_version="compare_v",
        base_version_date="2025-10-30",
        compare_version_date="2025-10-30",
        compare_date="2025-10-30",
        partner="Videotron",
        vtc_entry=_base_vtc_entry(),
        pipeline_parameters=_base_pipeline_params(),
    )

    assert result["status"] == "success"
    marker = result["raw_details"][0]
    assert marker["base_affected_count"] == 100
    assert marker["compare_affected_count"] == 0
    assert marker["compare_percentage"] == 0
    assert marker["difference"] == -100.0
    slice_status = result["metadata"]["slice_status"]
    assert slice_status["compare_day_missing"] is True
    assert slice_status["base_day_missing"] is False
    device_ctx = result["metadata"]["device_count_context"]
    assert device_ctx["compare_count_source"] == "vtc_fallback"


def test_cir_handles_missing_base_slice_with_zero_metrics():
    calculator = CirMetricsCalculator()
    base_df = _build_base_day_dataframe().iloc[0:0]
    compare_df = _build_compare_day_dataframe()
    stats_df = _build_base_stat_dataframe().iloc[0:0]

    result = calculator.calculate_metrics_separated(
        base_raw_data=base_df,
        compare_raw_data=compare_df,
        base_statistical_data=stats_df,
        base_version="base_v",
        compare_version="compare_v",
        base_version_date="2025-10-30",
        compare_version_date="2025-10-30",
        compare_date="2025-10-30",
        partner="Videotron",
        vtc_entry=_base_vtc_entry(),
        pipeline_parameters=_base_pipeline_params(),
    )

    assert result["status"] == "success"
    marker = result["raw_details"][0]
    assert marker["base_affected_count"] == 0
    assert marker["compare_affected_count"] == 50
    assert marker["base_percentage"] == 0
    assert marker["compare_percentage"] == 100
    assert marker["difference"] == 100
    slice_status = result["metadata"]["slice_status"]
    assert slice_status["base_day_missing"] is True
    assert slice_status["compare_day_missing"] is False
    device_ctx = result["metadata"]["device_count_context"]
    assert device_ctx["base_count_source"] == "vtc_fallback"


def test_cir_prefers_precomputed_percentages_for_single_penetrations():
    calculator = CirMetricsCalculator()
    base_df = pd.DataFrame(
        {
            "metrics_date": pd.to_datetime(["2025-11-01"]),
            "all_fields": ["base_v"],
            "code": ["VID"],
            "count": [50],
            "total_devices": [400],
            "metrics_percentage": [12.5],
            "xconf_group": ["general_population"],
            "partner": ["videotron"],
            "_data_source": ["base"],
        }
    )
    compare_df = pd.DataFrame(
        {
            "metrics_date": pd.to_datetime(["2025-11-01"]),
            "all_fields": ["compare_v"],
            "code": ["VID"],
            "count": [80],
            "total_devices": [400],
            "metrics_percentage": [25.0],
            "xconf_group": ["i1"],
            "partner": ["videotron"],
            "_data_source": ["compare"],
        }
    )

    result = calculator.calculate_metrics_separated(
        base_raw_data=base_df,
        compare_raw_data=compare_df,
        base_statistical_data=_build_base_stat_dataframe(),
        base_version="base_v",
        compare_version="compare_v",
        base_version_date="2025-11-01",
        compare_version_date="2025-11-01",
        compare_date="2025-11-01",
        partner="Videotron",
        vtc_entry=_base_vtc_entry(),
        pipeline_parameters=_base_pipeline_params(),
    )

    marker = result["raw_details"][0]
    assert marker["base_percentage"] == 12.5
    assert marker["compare_percentage"] == 25.0
    assert marker["base_calc_method"] == "pre_calculated_average"
    assert marker["compare_calc_method"] == "pre_calculated_average"


def test_cir_forces_direct_percentages_for_aggregated_penetrations():
    calculator = CirMetricsCalculator()
    base_df = pd.DataFrame(
        {
            "metrics_date": pd.to_datetime(["2025-11-02"]),
            "all_fields": ["base_v"],
            "code": ["I1_I2"],
            "count": [30],
            "total_devices": [120],
            "metrics_percentage": [60.0],
            "_is_aggregated": [True],
            "xconf_group": ["general_population"],
            "partner": ["videotron"],
            "_data_source": ["base"],
        }
    )
    compare_df = pd.DataFrame(
        {
            "metrics_date": pd.to_datetime(["2025-11-02"]),
            "all_fields": ["compare_v"],
            "code": ["I1_I2"],
            "count": [24],
            "total_devices": [96],
            "metrics_percentage": [55.0],
            "_is_aggregated": [True],
            "xconf_group": ["general_population"],
            "partner": ["videotron"],
            "_data_source": ["compare"],
        }
    )

    result = calculator.calculate_metrics_separated(
        base_raw_data=base_df,
        compare_raw_data=compare_df,
        base_statistical_data=_build_base_stat_dataframe(),
        base_version="base_v",
        compare_version="compare_v",
        base_version_date="2025-11-02",
        compare_version_date="2025-11-02",
        compare_date="2025-11-02",
        partner="Videotron",
        vtc_entry=_base_vtc_entry(),
        pipeline_parameters=_base_pipeline_params(),
    )

    marker = result["raw_details"][0]
    assert marker["base_percentage"] == 25.0  # 30 / 120 * 100
    assert marker["compare_percentage"] == 25.0  # 24 / 96 * 100
    assert marker["base_calc_method"] == "direct_from_counts"
    assert marker["compare_calc_method"] == "direct_from_counts"


def test_cir_returns_no_data_when_both_slices_missing():
    calculator = CirMetricsCalculator()
    empty_df = _build_base_day_dataframe().iloc[0:0]

    result = calculator.calculate_metrics_separated(
        base_raw_data=empty_df,
        compare_raw_data=empty_df,
        base_statistical_data=empty_df,
        base_version="base_v",
        compare_version="compare_v",
        base_version_date="2025-10-30",
        compare_version_date="2025-10-30",
        compare_date="2025-10-30",
        partner="Videotron",
        vtc_entry={"run_id": "rdkb_test_run"},
        pipeline_parameters=_base_pipeline_params(),
    )

    assert result["status"] == "no_data"
