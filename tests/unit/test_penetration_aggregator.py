import numpy as np
import pandas as pd
import pytest

from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_metrics,
    aggregate_penetration_results,
)


@pytest.fixture(autouse=True)
def restore_feature_flag(monkeypatch):
    monkeypatch.delenv("ATA_USE_DIRECT_PERCENTAGE_CALC", raising=False)
    yield
    monkeypatch.delenv("ATA_USE_DIRECT_PERCENTAGE_CALC", raising=False)


def test_aggregate_metrics_combined_uses_direct_percentage(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    df_i1 = pd.DataFrame(
        {
            "marker": ["RF_ERROR"],
            "device_reported": [10],
            "metrics_average": [1.0],
            "xconf_group": ["I1"],
        }
    )
    df_i2 = pd.DataFrame(
        {
            "marker": ["RF_ERROR"],
            "device_reported": [5],
            "metrics_average": [5.0],
            "xconf_group": ["I2"],
        }
    )

    aggregated = aggregate_penetration_metrics(
        component_dataframes=[df_i1, df_i2],
        vtc_total_devices=50,
        marker_col="marker",
        feature_name="all_issues_error_compare",
    )

    assert len(aggregated) == 1
    row = aggregated.iloc[0]
    assert row["device_reported"] == 15
    assert pytest.approx(row["metrics_average"], rel=1e-6) == 30.0
    assert row["_percentage_calculation_method"] == "direct_from_counts"
    assert row["_vtc_total_devices_used"] == 50
    assert row["_aggregation_mode"] == "combined_marker_only"


def test_aggregate_metrics_single_preserves_precalculated(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    df = pd.DataFrame(
        {
            "marker": ["RF_ERROR"],
            "device_reported": [12],
            "metrics_average": [4.2],
            "xconf_group": ["I1"],
        }
    )

    aggregated = aggregate_penetration_metrics(
        component_dataframes=[df],
        vtc_total_devices=80,
        marker_col="marker",
        feature_name="all_issues_error_compare",
    )

    assert len(aggregated) == 1
    row = aggregated.iloc[0]
    assert row["metrics_average"] == 4.2
    assert row["_percentage_calculation_method"] == "pre_calculated_average"
    assert row["_aggregation_mode"] == "single_full_granularity"


def test_aggregate_results_combined_uses_direct_percentage(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    docs = [
        {
            "parameters": {
                "ERR": {
                    "metrics": {
                        "device_reported": 10,
                        "metrics_average": 1.0,
                    }
                }
            },
            "xconf_group": "I1",
        },
        {
            "parameters": {
                "ERR": {
                    "metrics": {
                        "device_reported": 4,
                        "metrics_average": 7.0,
                    }
                }
            },
            "xconf_group": "I2",
        },
    ]

    aggregated = aggregate_penetration_results(
        docs,
        vtc_total_devices=40,
        feature_name="all_issues_error_compare",
    )

    assert "ERR" in aggregated
    metrics = aggregated["ERR"]["metrics"]
    assert metrics["device_reported"] == 14
    assert pytest.approx(metrics["metrics_average"], rel=1e-6) == 35.0
    assert metrics["_percentage_calculation_method"] == "direct_from_counts"
    assert metrics["_vtc_total_devices_used"] == 40
    assert metrics["_aggregation_mode"] == "combined_marker_only"


def test_aggregate_metrics_combined_missing_total_sets_error(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    df_i1 = pd.DataFrame(
        {
            "marker": ["ERR"],
            "device_reported": [6],
            "metrics_average": [2.5],
            "xconf_group": ["I1"],
            "_vtc_total_devices": [None],
        }
    )
    df_i2 = pd.DataFrame(
        {
            "marker": ["ERR"],
            "device_reported": [9],
            "metrics_average": [4.0],
            "xconf_group": ["I2"],
            "_vtc_total_devices": [None],
        }
    )

    aggregated = aggregate_penetration_metrics(
        component_dataframes=[df_i1, df_i2],
        vtc_total_devices=None,
        marker_col="marker",
        feature_name="all_issues_error_compare",
    )

    row = aggregated.iloc[0]
    assert row["device_reported"] == 15
    assert row["_percentage_calculation_method"] == "direct_from_counts"
    assert row["_calc_error"] == "missing_or_zero_denominator"
    assert np.isnan(row["metrics_average"])


def test_aggregate_metrics_combined_flag_disabled(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "false")

    df_i1 = pd.DataFrame(
        {
            "marker": ["ERR"],
            "device_reported": [6],
            "metrics_average": [2.5],
            "xconf_group": ["I1"],
        }
    )
    df_i2 = pd.DataFrame(
        {
            "marker": ["ERR"],
            "device_reported": [9],
            "metrics_average": [4.0],
            "xconf_group": ["I2"],
        }
    )

    aggregated = aggregate_penetration_metrics(
        component_dataframes=[df_i1, df_i2],
        vtc_total_devices=100,
        marker_col="marker",
        feature_name="all_issues_error_compare",
    )

    row = aggregated.iloc[0]
    assert row["_percentage_calculation_method"] == "pre_calculated_average"
    assert pytest.approx(row["metrics_average"], rel=1e-6) == 3.25
    assert "_calc_error" not in row or pd.isna(row.get("_calc_error"))


def test_aggregate_metrics_combined_non_allowlisted_preserves_daily_rows(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    df_i1 = pd.DataFrame(
        {
            "marker": ["ERR", "ERR"],
            "device_reported": [6, 4],
            "metrics_average": [1.0, 2.0],
            "metrics_date": [pd.Timestamp("2025-01-01"), pd.Timestamp("2025-01-02")],
            "xconf_group": ["I1", "I1"],
        }
    )

    df_i2 = pd.DataFrame(
        {
            "marker": ["ERR", "ERR"],
            "device_reported": [3, 5],
            "metrics_average": [3.0, 4.0],
            "metrics_date": [pd.Timestamp("2025-01-01"), pd.Timestamp("2025-01-02")],
            "xconf_group": ["I2", "I2"],
        }
    )

    aggregated = aggregate_penetration_metrics(
        component_dataframes=[df_i1, df_i2],
        vtc_total_devices=100,
        marker_col="marker",
        feature_name="xfinitywifi_tonnage",
    )

    assert len(aggregated) == 2

    day1 = aggregated[aggregated["metrics_date"] == pd.Timestamp("2025-01-01")].iloc[0]
    day2 = aggregated[aggregated["metrics_date"] == pd.Timestamp("2025-01-02")].iloc[0]

    assert day1["device_reported"] == 9
    assert day2["device_reported"] == 9

    assert pytest.approx(day1["metrics_average"], rel=1e-6) == 2.0
    assert pytest.approx(day2["metrics_average"], rel=1e-6) == 3.0

    assert day1["_aggregation_mode"] == "combined_daily_granularity"
    assert day2["_aggregation_mode"] == "combined_daily_granularity"
    assert day1["_percentage_calculation_method"] == "pre_calculated_average"
    assert day2["_percentage_calculation_method"] == "pre_calculated_average"


def test_aggregate_metrics_combined_preserves_latest_date(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    df_i1 = pd.DataFrame(
        {
            "marker": ["ERR"],
            "device_reported": [3],
            "metrics_average": [1.0],
            "xconf_group": ["I1"],
            "metrics_date": pd.to_datetime(["2025-10-20"]),
        }
    )
    df_i2 = pd.DataFrame(
        {
            "marker": ["ERR"],
            "device_reported": [7],
            "metrics_average": [2.0],
            "xconf_group": ["I2"],
            "metrics_date": pd.to_datetime(["2025-10-21"]),
        }
    )

    aggregated = aggregate_penetration_metrics(
        component_dataframes=[df_i1, df_i2],
        vtc_total_devices=40,
        marker_col="marker",
        feature_name="all_issues_error_compare",
    )

    row = aggregated.iloc[0]
    assert row["_percentage_calculation_method"] == "direct_from_counts"
    assert row["metrics_date"].date().isoformat() == "2025-10-21"


def test_aggregate_metrics_updates_count_aliases(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    df_zero = pd.DataFrame(
        {
            "marker": ["ERR"],
            "count": [0],
            "device_reported": [0],
            "xconf_group": ["I1"],
        }
    )
    df_nonzero = pd.DataFrame(
        {
            "marker": ["ERR"],
            "count": [7],
            "device_reported": [7],
            "xconf_group": ["I2"],
        }
    )

    aggregated = aggregate_penetration_metrics(
        component_dataframes=[df_zero, df_nonzero],
        vtc_total_devices=100,
        marker_col="marker",
        feature_name="all_issues_error_compare",
    )

    row = aggregated.iloc[0]
    assert row["device_reported"] == 7
    assert row["count"] == 7


def test_aggregate_results_single_preserves_precalculated(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    docs = [
        {
            "parameters": {
                "ERR": {
                    "metrics": {
                        "device_reported": 5,
                        "metrics_average": 12.5,
                    }
                }
            },
            "xconf_group": "I1",
        }
    ]

    aggregated = aggregate_penetration_results(docs, vtc_total_devices=100)
    metrics = aggregated["ERR"]["metrics"]
    assert metrics["metrics_average"] == 12.5
    assert metrics["_percentage_calculation_method"] == "pre_calculated_average"
    assert metrics["_aggregation_mode"] == "single_full_granularity"


def test_aggregate_results_combined_missing_total_sets_error(monkeypatch):
    monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

    docs = [
        {
            "parameters": {
                "ERR": {"metrics": {"device_reported": 2, "metrics_average": 5.0}}
            },
            "xconf_group": "I1",
        },
        {
            "parameters": {
                "ERR": {"metrics": {"device_reported": 3, "metrics_average": 6.0}}
            },
            "xconf_group": "I2",
        },
    ]

    aggregated = aggregate_penetration_results(
        docs, vtc_total_devices=None, feature_name="all_issues_error_compare"
    )
    metrics = aggregated["ERR"]["metrics"]
    assert metrics["_percentage_calculation_method"] == "direct_from_counts"
    assert metrics["_calc_error"] == "missing_or_zero_denominator"
    assert metrics["metrics_average"] is None

