import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.business_logic.all_issues_error_compare.metrics_calculator import (
    AllIssuesErrorCompareMetricsCalculator,
)
from shared.ATA.data_layer.data_fetcher import DataFetcher


class _SilentLogger:
    def info(self, *args, **kwargs):
        pass

    def debug(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass


def test_penetration_query_values_preserve_suffix():
    values = DataFetcher._expand_penetration_query_values("general_population_POD")

    assert "general_population_POD" in values
    assert "general_population_pod" in values
    assert "general_population" not in values

    values_list = DataFetcher._expand_penetration_query_values([
        "general_population_POD"
    ])
    assert "general_population_POD" in values_list
    assert "general_population_pod" in values_list


def test_penetration_filtering_uses_normalized_column():
    calculator = AllIssuesErrorCompareMetricsCalculator(logger=_SilentLogger())
    version = "CGM4331COM_8.1p8s2_PROD_sey"
    metrics_date = pd.to_datetime("2025-10-21")

    df = pd.DataFrame(
        [
            {
                "all_fields": version,
                "code": "SYS_ERROR_TEST",
                "count": 45,
                "metrics_date": metrics_date,
                "xconf_group": "general_population_POD",
                "xconf_group_normalized": "general_population_pod",
            },
            {
                "all_fields": version,
                "code": "SYS_ERROR_TEST",
                "count": 200,
                "metrics_date": metrics_date,
                "xconf_group": "general_population",
                "xconf_group_normalized": "general_population",
            },
        ]
    )

    counts = calculator._calculate_affected_counts(
        df,
        version=version,
        penetrations=["general_population_POD"],
        target_date=metrics_date,
        context="base",
    )

    assert counts == {"SYS_ERROR_TEST": 45}


def test_calculate_metrics_separated_uses_pipeline_penetration_filters():
    calculator = AllIssuesErrorCompareMetricsCalculator(logger=_SilentLogger())
    metrics_date = pd.to_datetime("2025-10-21")

    base_df = pd.DataFrame(
        [
            {
                "all_fields": "BASE_VERSION",
                "code": "ERR_A",
                "count": 5,
                "metrics_date": metrics_date,
                "xconf_group": "general_population_POD",
                "xconf_group_normalized": "general_population_pod",
            }
        ]
    )

    compare_df = pd.DataFrame(
        [
            {
                "all_fields": "COMPARE_VERSION",
                "code": "ERR_A",
                "count": 3,
                "metrics_date": metrics_date,
                "xconf_group": "general_population_POD",
                "xconf_group_normalized": "general_population_pod",
            }
        ]
    )

    stat_df = base_df.copy()

    vtc_entry = {
        "base_version": "BASE_VERSION",
        "compare_version": "COMPARE_VERSION",
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "base_total_device_count": 100,
        "compare_total_device_count": 120,
        "comparison_type": "Date Wise Comparison",
        "release_type": "post",
        "_resolved_base_penetrations": ["general_population_pod_POD"],
        "_resolved_compare_penetrations": ["general_population_pod_POD"],
    }

    pipeline_parameters = {
        "penetration_filters": {
            "base": ["general_population_pod_POD"],
            "compare": ["general_population_pod_POD"],
        }
    }

    result = calculator.calculate_metrics_separated(
        base_raw_data=base_df,
        compare_raw_data=compare_df,
        base_statistical_data=stat_df,
        base_version="BASE_VERSION",
        compare_version="COMPARE_VERSION",
        base_version_date=metrics_date,
        compare_version_date=metrics_date,
        compare_date=metrics_date,
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
        affected_window_days=1,
        statistical_window_days=15,
    )

    raw_details = result.get("raw_details", [])
    assert raw_details, "Expected non-empty raw_details when pipeline filters are provided"
    base_counts = {row.get("marker"): row.get("base_affected_count") for row in raw_details}
    assert base_counts.get("ERR_A") == 5


def test_penetration_filtering_builds_normalized_column_when_missing():
    calculator = AllIssuesErrorCompareMetricsCalculator(logger=_SilentLogger())
    version = "CGM4331COM_8.1p8s2_PROD_sey"
    metrics_date = pd.to_datetime("2025-10-21")

    df = pd.DataFrame(
        [
            {
                "all_fields": version,
                "code": "SYS_ERROR_TEST",
                "count": 45,
                "metrics_date": metrics_date,
                "xconf_group": "general_population_POD",
            },
            {
                "all_fields": version,
                "code": "SYS_ERROR_TEST",
                "count": 200,
                "metrics_date": metrics_date,
                "xconf_group": "general_population",
            },
        ]
    )

    counts = calculator._calculate_affected_counts(
        df,
        version=version,
        penetrations=["general_population_POD"],
        target_date=metrics_date,
        context="base",
    )

    assert counts == {"SYS_ERROR_TEST": 45}


def test_penetration_filtering_handles_string_target_date_and_timezone_values():
    calculator = AllIssuesErrorCompareMetricsCalculator(logger=_SilentLogger())
    version = "CGM4331COM_8.1p8s2_PROD_sey"

    df = pd.DataFrame(
        [
            {
                "all_fields": version,
                "code": "SYS_ERROR_TEST",
                "count": 30,
                "metrics_date": "2025-10-21T00:00:00+00:00",
                "xconf_group": "general_population_POD",
            },
            {
                "all_fields": version,
                "code": "SYS_ERROR_TEST",
                "count": 10,
                "metrics_date": "2025-10-21T12:00:00+00:00",
                "xconf_group": "general_population_POD",
            },
        ]
    )

    counts = calculator._calculate_affected_counts(
        df,
        version=version,
        penetrations=["general_population_POD"],
        target_date="2025-10-21",
        context="base",
    )

    assert counts == {"SYS_ERROR_TEST": 40}


def test_combined_penetration_preserves_aggregated_rows():
    calculator = AllIssuesErrorCompareMetricsCalculator(logger=_SilentLogger())
    version = "CGM4140COM_7.6p10s1_PROD_sey"
    metrics_date = pd.Timestamp("2025-11-02")

    aggregated_row = {
        "all_fields": version,
        "code": "SYS_ERROR_IPV6_Missing",
        "count": 12,
        "metrics_date": metrics_date,
        "xconf_group": "i1_mapt_i2_mapt_pp1_mapt",
        "xconf_group_normalized": "i1_mapt_i2_mapt_pp1_mapt",
        "_is_aggregated": True,
    }

    component_row = {
        "all_fields": version,
        "code": "SYS_ERROR_IPV6_Missing",
        "count": 4,
        "metrics_date": metrics_date,
        "xconf_group": "i1_mapt",
        "xconf_group_normalized": "i1_mapt",
        "_is_aggregated": False,
    }

    df = pd.DataFrame([aggregated_row, component_row])

    counts = calculator._calculate_affected_counts(
        df,
        version=version,
        penetrations=["I1_MAPT", "I2_MAPT", "PP1_MAPT"],
        target_date=metrics_date,
        context="compare",
    )

    assert counts == {"SYS_ERROR_IPV6_Missing": 12}


def test_single_penetration_filters_case_insensitively():
    calculator = AllIssuesErrorCompareMetricsCalculator(logger=_SilentLogger())
    version = "WNXL11BWL_8.3p1s1_PROD_sey"
    metrics_date = pd.Timestamp("2025-11-02")

    df = pd.DataFrame(
        [
            {
                "all_fields": version,
                "code": "SYS_WARN_No_backhaul_vaps",
                "count": 7,
                "metrics_date": metrics_date,
                "xconf_group": "PP2",
                "xconf_group_normalized": "pp2",
                "_is_aggregated": False,
            }
        ]
    )

    counts = calculator._calculate_affected_counts(
        df,
        version=version,
        penetrations=["PP2"],
        target_date=metrics_date,
        context="compare",
    )

    assert counts == {"SYS_WARN_No_backhaul_vaps": 7}


def test_calculate_metrics_uses_pipeline_penetration_filters():
    calculator = AllIssuesErrorCompareMetricsCalculator(logger=_SilentLogger())

    base_version = "CGM4331COM_8.1p11s1_PROD_sey"
    compare_version = "CGM4331COM_8.2p5s1_PROD_sey"
    compare_date = "2025-10-28"

    raw_data = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2025-10-28"),
                "all_fields": base_version,
                "code": "RF_ERROR_TEST",
                "count": 20,
                "xconf_group": "general_population_POD",
                "partner": "shaw",
            },
            {
                "metrics_date": pd.Timestamp("2025-10-28"),
                "all_fields": compare_version,
                "code": "RF_ERROR_TEST",
                "count": 15,
                "xconf_group": "general_population_POD",
                "partner": "shaw",
            },
            {
                "metrics_date": pd.Timestamp("2025-10-27"),
                "all_fields": base_version,
                "code": "RF_ERROR_TEST",
                "count": 18,
                "xconf_group": "general_population_POD",
                "partner": "shaw",
            },
        ]
    )

    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "25.0",
        "base_total_device_count": 100,
        "compare_total_device_count": 80,
        "release_type": "post",
        "base_version_date": "2025-10-28",
        "compare_version_date": "2025-10-28",
    }

    pipeline_parameters = {
        "penetration_filters": {
            "base": ["general_population_POD"],
            "compare": ["general_population_POD"],
        }
    }

    result = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version=base_version,
        compare_version=compare_version,
        compare_date=compare_date,
        partner="Shaw",
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
    )

    details = result.get("raw_details", [])
    assert details, "Expected metric details to be populated"

    metrics_by_marker = {item["marker"]: item for item in details}
    entry = metrics_by_marker.get("RF_ERROR_TEST")
    assert entry is not None
    assert entry["base_affected_count"] == 20
    assert entry["compare_affected_count"] == 15
