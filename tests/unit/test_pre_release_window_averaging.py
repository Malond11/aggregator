import sys
from pathlib import Path

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


from shared.ATA.business_logic.performance_metrics.metrics_calculator import (  # noqa: E402
    PerformanceMetricsCalculator,
)
from shared.ATA.business_logic.all_issues_error_compare.metrics_calculator import (  # noqa: E402
    AllIssuesErrorCompareMetricsCalculator,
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


def test_performance_metrics_pre_release_averages_over_observed_days():
    calculator = PerformanceMetricsCalculator(logger=_SilentLogger())

    raw_data = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2025-09-10"),
                "all_fields": "BASE_PRE",
                "code": "ERR_PRE",
                "count": 12,
            },
            {
                "metrics_date": pd.Timestamp("2025-09-11"),
                "all_fields": "BASE_PRE",
                "code": "ERR_PRE",
                "count": 18,
            },
            {
                "metrics_date": pd.Timestamp("2025-09-11"),
                "all_fields": "COMP_PRE",
                "code": "ERR_PRE",
                "count": 5,
            },
        ]
    )

    vtc_entry = {
        "base_version": "BASE_PRE",
        "compare_version": "COMP_PRE",
        "base_total_device_count": 100,
        "compare_total_device_count": 90,
        "release_type": "pre",
    }

    pipeline_parameters = {
        "statistical_analysis_window": 15,
        "affected_device_count_window": 60,
    }

    result = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version="BASE_PRE",
        compare_version="COMP_PRE",
        base_version_date="2025-09-11",
        compare_version_date="2025-09-11",
        compare_date="2025-09-11",
        partner=None,
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
    )

    details = {entry["marker"]: entry for entry in result.get("raw_details", [])}
    assert details["ERR_PRE"]["base_affected_count"] == 15


def test_all_issues_helper_averages_counts_without_dates():
    calculator = AllIssuesErrorCompareMetricsCalculator(logger=_SilentLogger())
    code_data = pd.DataFrame(
        [
            {"count": 9},
            {"count": 12},
            {"count": 15},
        ]
    )

    assert calculator._average_counts_without_dates(code_data) == 12
