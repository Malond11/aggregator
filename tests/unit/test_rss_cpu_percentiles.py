import sys
from pathlib import Path

import pandas as pd
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


from shared.ATA.business_logic.rss_cpu.metrics_calculator import (  # noqa: E402
    RssCpuMetricsCalculator,
)
from shared.ATA.business_logic.rss_cpu.decision_engine import (  # noqa: E402
    RssCpuDecisionEngine,
)


@pytest.fixture
def sample_pipeline_parameters():
    return {
        "comparison_temporal_config": {},
        "comparison_type": "Date Wise Comparison",
        "affected_device_count_window": 1,
        "statistical_analysis_window": 15,
        "decision_modes": {
            "post": {"algorithm": "3sigma", "time_window": 15},
            "default": {"algorithm": "simplified", "time_window": 15},
        },
        "decision_mode_field": "release_type",
        "parameters": {
            "CONFIG_ATA_STD_MULTIPLIER": 3.0,
            "ultra_low_threshold": 0.00021,
            "percentage_diff_threshold": 100,
            "date_wise_min_threshold": 0.05,
        },
    }


@pytest.fixture
def rss_cpu_dataframe():
    data = [
        {
            "metrics_date": pd.Timestamp("2025-11-10"),
            "all_fields": "BASE_VERSION",
            "code": "cpu_OneWifi",
            "count": 2,
            "metrics_average": 42.31,
            "metrics_25_percentile": 0.3,
            "metrics_50_percentile": 0.5,
            "metrics_75_percentile": 0.7,
            "metrics_90_percentile": 0.9,
            "metrics_95_percentile": 1.1,
            "metrics_99_percentile": 1.3,
            "total_count": 100,
            "partner": "comcast",
            "xconf_group": "general_population",
        },
        {
            "metrics_date": pd.Timestamp("2025-11-11"),
            "all_fields": "BASE_VERSION",
            "code": "cpu_OneWifi",
            "count": 3,
            "metrics_average": 40.0,
            "metrics_25_percentile": 0.31,
            "metrics_50_percentile": 0.51,
            "metrics_75_percentile": 0.71,
            "metrics_90_percentile": 0.91,
            "metrics_95_percentile": 1.11,
            "metrics_99_percentile": 1.31,
            "total_count": 100,
            "partner": "comcast",
            "xconf_group": "general_population",
        },
        {
            "metrics_date": pd.Timestamp("2025-11-11"),
            "all_fields": "COMPARE_VERSION",
            "code": "cpu_OneWifi",
            "count": 4,
            "metrics_average": 50.0,
            "metrics_25_percentile": 0.4,
            "metrics_50_percentile": 0.6,
            "metrics_75_percentile": 0.8,
            "metrics_90_percentile": 1.0,
            "metrics_95_percentile": 1.2,
            "metrics_99_percentile": 1.4,
            "total_count": 120,
            "partner": "comcast",
            "xconf_group": "general_population",
        },
    ]

    return pd.DataFrame(data)


def test_rss_cpu_percentiles_propagate_to_results(rss_cpu_dataframe, sample_pipeline_parameters):
    vtc_entry = {
        "release_type": "post",
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "base_total_device_count": 100,
        "compare_total_device_count": 120,
        "comparison_type": "Date Wise Comparison",
    }

    # Simulate coordinator data separation (as done by RssMetricsBaseWorkflowCoordinator)
    compare_date = pd.Timestamp("2025-11-11")
    all_base_df = rss_cpu_dataframe[rss_cpu_dataframe['all_fields'] == "BASE_VERSION"].copy()
    compare_df = rss_cpu_dataframe[rss_cpu_dataframe['all_fields'] == "COMPARE_VERSION"].copy()

    # Filter base_raw_data to affected window (1 day = compare_date only)
    # This is what the coordinator does before passing to calculator
    base_df = all_base_df[all_base_df['metrics_date'] == compare_date].copy()

    calculator = RssCpuMetricsCalculator()
    result = calculator.calculate_metrics_separated(
        base_raw_data=base_df,
        compare_raw_data=compare_df,
        base_statistical_data=all_base_df,  # Use ALL base data for 15-day rolling stats
        base_version="BASE_VERSION",
        compare_version="COMPARE_VERSION",
        base_version_date=compare_date,
        compare_version_date=compare_date,
        compare_date=compare_date,
        partner="comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters=sample_pipeline_parameters,
        release_type="post",
        affected_window_days=1,
        statistical_window_days=15,
    )

    assert result["status"] == "success"
    raw_details = result["raw_details"]
    assert len(raw_details) == 1

    detail = raw_details[0]
    assert detail["base_25_percentile"] == pytest.approx(0.31, rel=1e-6)
    assert detail["base_50_percentile"] == pytest.approx(0.51, rel=1e-6)
    assert detail["base_75_percentile"] == pytest.approx(0.71, rel=1e-6)
    assert detail["base_90_percentile"] == pytest.approx(0.91, rel=1e-6)
    assert detail["base_95_percentile"] == pytest.approx(1.11, rel=1e-6)
    assert detail["base_99_percentile"] == pytest.approx(1.31, rel=1e-6)
    assert detail["compare_25_percentile"] == pytest.approx(0.4, rel=1e-6)
    assert detail["compare_50_percentile"] == pytest.approx(0.6, rel=1e-6)
    assert detail["compare_75_percentile"] == pytest.approx(0.8, rel=1e-6)
    assert detail["compare_90_percentile"] == pytest.approx(1.0, rel=1e-6)
    assert detail["compare_95_percentile"] == pytest.approx(1.2, rel=1e-6)
    assert detail["compare_99_percentile"] == pytest.approx(1.4, rel=1e-6)

    decision_engine = RssCpuDecisionEngine()
    analysis = decision_engine.calculate_decision_for_all_markers(result, sample_pipeline_parameters)

    params = analysis["parameters"]
    assert len(params) == 1
    param_entry = params[0]

    for key, expected in {
        "base_25_percentile": 0.31,
        "base_50_percentile": 0.51,
        "base_75_percentile": 0.71,
        "base_90_percentile": 0.91,
        "base_95_percentile": 1.11,
        "base_99_percentile": 1.31,
        "compare_25_percentile": 0.4,
        "compare_50_percentile": 0.6,
        "compare_75_percentile": 0.8,
        "compare_90_percentile": 1.0,
        "compare_95_percentile": 1.2,
        "compare_99_percentile": 1.4,
    }.items():
        assert param_entry[key] == pytest.approx(expected, rel=1e-6)
