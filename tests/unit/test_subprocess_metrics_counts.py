import math

import pandas as pd

from shared.ATA.business_logic.subprocess.metrics_calculator import SubprocessMetricsCalculator


def _build_marker(marker: str, device_reported: float, total_reported: int, metrics_average: float, version: str, source: str) -> dict:
    return {
        "metric_path": marker,
        "device_reported": device_reported,
        "total_reported": total_reported,
        "metrics_average": metrics_average,
        "metrics_date": pd.Timestamp("2025-11-02"),
        "version": version,
        "partner": "comcast",
        "_data_source": source,
    }


def _build_dataset(base_total: int, compare_total: int) -> pd.DataFrame:
    base_version = "AX061AEI_6.6p31s1_PROD_sdy"
    compare_version = "AX061AEI_6.4p6s1_PROD_sdy"

    rows = [
        # Parent markers (metrics_average does not align with device_reported to ensure we preserve actual counts)
        _build_marker("wpe_web_process_cpu", 11138, base_total, 99.1389, base_version, "base"),
        _build_marker("wpe_web_process_cpu/WEB_PROCESS_CPU 20 to 30", 38, base_total, 0.3371, base_version, "base"),
        _build_marker("wpe_web_process_cpu/WEB_PROCESS_CPU 10 to 20", 952, base_total, 8.0319, base_version, "base"),
        _build_marker("wpe_web_process_cpu/WEB_PROCESS_CPU 0 to 10", 1024, base_total, 90.6888, base_version, "base"),
        _build_marker("wpe_web_process_cpu/WEB_PROCESS_CPU 40+", 5, base_total, 0.0223, base_version, "base"),
        _build_marker("wpe_web_process_cpu/WEB_PROCESS_CPU 30 to 40", 4, base_total, 0.0588, base_version, "base"),
        _build_marker("wpe_web_process_cpu", 68, compare_total, 97.1429, compare_version, "compare"),
        _build_marker("wpe_web_process_cpu/WEB_PROCESS_CPU 0 to 10", 68, compare_total, 97.1429, compare_version, "compare"),
    ]

    return pd.DataFrame(rows)


def _single_marker_dataset(
    base_total: int,
    compare_total: int,
    base_percentage: float,
    compare_percentage: float,
) -> pd.DataFrame:
    base_version = "AX061AEI_BASE"
    compare_version = "AX061AEI_COMPARE"

    rows = [
        _build_marker(
            "wpe_web_process_cpu",
            base_total * (base_percentage / 100.0),
            base_total,
            base_percentage,
            base_version,
            "base",
        ),
        _build_marker(
            "wpe_web_process_cpu",
            compare_total * (compare_percentage / 100.0),
            compare_total,
            compare_percentage,
            compare_version,
            "compare",
        ),
    ]

    return pd.DataFrame(rows)


def _results_by_marker(raw_details):
    return {entry["marker"]: entry for entry in raw_details}


def test_subprocess_counts_preserve_device_reported_counts():
    base_total = 1_664_666
    compare_total = 70
    raw_data = _build_dataset(base_total, compare_total)

    calculator = SubprocessMetricsCalculator()
    vtc_entry = {
        "base_total_device_count": base_total,
        "compare_total_device_count": compare_total,
        "release_type": "post",
        "run_id": "unit-test",
    }

    metrics = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version="AX061AEI_6.6p31s1_PROD_sdy",
        compare_version="AX061AEI_6.4p6s1_PROD_sdy",
        compare_date=pd.Timestamp("2025-11-02"),
        base_version_date=pd.Timestamp("2025-11-02"),
        compare_version_date=pd.Timestamp("2025-11-02"),
        partner="Comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters={
            "comparison_type": "Date Wise Comparison",
            "affected_device_count_window": 1,
            "statistical_analysis_window": 1,
        },
    )

    results = _results_by_marker(metrics["raw_details"])

    parent = results["wpe_web_process_cpu"]
    expected_parent = 11138
    assert parent["base_affected_count"] == expected_parent
    assert math.isclose(parent["base_metrics"], 99.1389, rel_tol=1e-6)

    child = results["wpe_web_process_cpu/WEB_PROCESS_CPU 10 to 20"]
    expected_child = 952
    assert child["base_affected_count"] == expected_child
    assert math.isclose(child["base_metrics"], 8.0319, rel_tol=1e-6)

    compare_parent = results["wpe_web_process_cpu"]
    expected_compare = 68
    assert compare_parent["compare_affected_count"] == expected_compare


def test_subprocess_difference_zero_when_percentages_match():
    raw_data = _single_marker_dataset(
        base_total=100,
        compare_total=100,
        base_percentage=25.0,
        compare_percentage=25.0,
    )

    calculator = SubprocessMetricsCalculator()
    metrics = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version="AX061AEI_BASE",
        compare_version="AX061AEI_COMPARE",
        compare_date=pd.Timestamp("2025-11-02"),
        base_version_date=pd.Timestamp("2025-11-02"),
        compare_version_date=pd.Timestamp("2025-11-02"),
        partner="Comcast",
        vtc_entry={
            "base_total_device_count": 100,
            "compare_total_device_count": 100,
            "release_type": "post",
        },
        pipeline_parameters={
            "comparison_type": "Date Wise Comparison",
            "affected_device_count_window": 1,
            "statistical_analysis_window": 1,
        },
    )

    entry = _results_by_marker(metrics["raw_details"])["wpe_web_process_cpu"]
    assert entry["difference"] == 0.0


def test_subprocess_difference_sentinel_when_base_percentage_zero():
    raw_data = _single_marker_dataset(
        base_total=200,
        compare_total=200,
        base_percentage=0.0,
        compare_percentage=50.0,
    )

    calculator = SubprocessMetricsCalculator()
    metrics = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version="AX061AEI_BASE",
        compare_version="AX061AEI_COMPARE",
        compare_date=pd.Timestamp("2025-11-02"),
        base_version_date=pd.Timestamp("2025-11-02"),
        compare_version_date=pd.Timestamp("2025-11-02"),
        partner="Comcast",
        vtc_entry={
            "base_total_device_count": 200,
            "compare_total_device_count": 200,
            "release_type": "post",
            "comparison_type": "Date Wise Comparison",
        },
        pipeline_parameters={
            "comparison_type": "Date Wise Comparison",
            "affected_device_count_window": 1,
            "statistical_analysis_window": 1,
        },
    )

    entry = _results_by_marker(metrics["raw_details"])["wpe_web_process_cpu"]
    assert entry["difference"] == -9999.0


def test_subprocess_counts_with_preseparated_payload_dict():
    base_total = 1_664_666
    compare_total = 70
    combined = _build_dataset(base_total, compare_total)
    # Force timezone-aware metrics_date to validate normalization logic
    tz_aware_dates = [
        ts.tz_localize("UTC") for ts in combined["metrics_date"]
    ]
    combined = combined.copy()
    combined.drop(columns=["metrics_date"], inplace=True)
    combined.loc[:, "metrics_date"] = tz_aware_dates

    calculator = SubprocessMetricsCalculator()

    base_version = "AX061AEI_6.6p31s1_PROD_sdy"
    compare_version = "AX061AEI_6.4p6s1_PROD_sdy"

    base_df = combined[combined["version"] == base_version].copy()
    compare_df = combined[combined["version"] == compare_version].copy()

    base_df = calculator._add_data_source_identifiers(base_df, "base")
    compare_df = calculator._add_data_source_identifiers(compare_df, "compare")

    payload = {
        "base": base_df,
        "compare": compare_df,
        "combined": combined,
    }

    vtc_entry = {
        "base_total_device_count": base_total,
        "compare_total_device_count": compare_total,
        "release_type": "post",
        "run_id": "unit-test-preseparated",
    }

    metrics = calculator.calculate_metrics(
        raw_data=payload,
        base_version=base_version,
        compare_version=compare_version,
        compare_date=pd.Timestamp("2025-11-02"),
        base_version_date=pd.Timestamp("2025-11-02"),
        compare_version_date=pd.Timestamp("2025-11-02"),
        partner="Comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters={
            "comparison_type": "Date Wise Comparison",
            "affected_device_count_window": 1,
            "statistical_analysis_window": 1,
        },
    )

    results = _results_by_marker(metrics["raw_details"])

    parent = results["wpe_web_process_cpu"]
    expected_parent = 11138
    assert parent["base_affected_count"] == expected_parent
    assert math.isclose(parent["base_metrics"], 99.1389, rel_tol=1e-6)

    compare_parent = results["wpe_web_process_cpu"]
    expected_compare = 68
    assert compare_parent["compare_affected_count"] == expected_compare
