import sys
from pathlib import Path

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


from shared.ATA.business_logic.performance_metrics.metrics_calculator import (  # noqa: E402
    PerformanceMetricsCalculator,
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


def _build_calculator() -> PerformanceMetricsCalculator:
    return PerformanceMetricsCalculator(logger=_SilentLogger())


def test_calculate_metrics_respects_subtype_filters():
    calculator = _build_calculator()

    raw_data = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2025-10-14"),
                "all_fields": "BASE1",
                "code": "ERR_A",
                "count": 5,
                "metrics_average": 5.0,
                "xconf_group": "i1_ewan",
            },
            {
                "metrics_date": pd.Timestamp("2025-10-14"),
                "all_fields": "BASE1",
                "code": "ERR_A",
                "count": 10,
                "metrics_average": 10.0,
                "xconf_group": "i1",
            },
            {
                "metrics_date": pd.Timestamp("2025-10-15"),
                "all_fields": "COMP1",
                "code": "ERR_A",
                "count": 8,
                "metrics_average": 8.0,
                "xconf_group": "i1_ewan",
            },
            {
                "metrics_date": pd.Timestamp("2025-10-01"),
                "all_fields": "BASE1",
                "code": "ERR_A",
                "count": 2,
                "metrics_average": 2.0,
                "xconf_group": "i1_ewan",
            },
        ]
    )

    vtc_entry = {
        "base_version": "BASE1",
        "compare_version": "COMP1",
        "base_total_device_count": 100,
        "compare_total_device_count": 90,
        "base_penetration": "I1_I2",
        "current_penetration": "I1_I2",
        "release_type": "post",
    }

    pipeline_parameters = {
        "penetration_filters_payload": {
            "base": ["i1_ewan"],
            "compare": ["i1_ewan"],
            "context": {
                "sub_type_name": "ewan",
                "sub_type_active": True,
            },
        },
        "penetration_context": {
            "sub_type_name": "ewan",
            "sub_type_active": True,
        },
        "statistical_analysis_window": 15,
        "affected_device_count_window": 1,
    }

    result = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version="BASE1",
        compare_version="COMP1",
        base_version_date="2025-10-14",
        compare_version_date="2025-10-15",
        compare_date="2025-10-15",
        partner=None,
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
    )

    details = {entry["marker"]: entry for entry in result.get("raw_details", [])}
    assert "ERR_A" in details

    err_metrics = details["ERR_A"]
    assert err_metrics["base_affected_count"] == 5
    assert err_metrics["compare_affected_count"] == 8
    assert result["penetration_context"]["base_filters"] == ["i1_ewan"]


def test_calculate_metrics_uses_vtc_subtype_when_pipeline_missing():
    calculator = _build_calculator()

    raw_data = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2025-08-19"),
                "all_fields": "BASE2",
                "code": "ERR_Z",
                "count": 4,
                "metrics_average": 4.0,
                "xconf_group": "general_population_mapt",
            },
            {
                "metrics_date": pd.Timestamp("2025-08-19"),
                "all_fields": "BASE2",
                "code": "ERR_Z",
                "count": 12,
                "metrics_average": 12.0,
                "xconf_group": "general_population",
            },
            {
                "metrics_date": pd.Timestamp("2025-08-20"),
                "all_fields": "COMP2",
                "code": "ERR_Z",
                "count": 6,
                "metrics_average": 6.0,
                "xconf_group": "general_population_mapt",
            },
            {
                "metrics_date": pd.Timestamp("2025-08-05"),
                "all_fields": "BASE2",
                "code": "ERR_Z",
                "count": 3,
                "metrics_average": 3.0,
                "xconf_group": "general_population_mapt",
            },
        ]
    )

    vtc_entry = {
        "base_version": "BASE2",
        "compare_version": "COMP2",
        "base_total_device_count": 80,
        "compare_total_device_count": 70,
        "base_penetration": "25",
        "current_penetration": "25",
        "sub_type_name": "mapt",
        "release_type": "post",
    }

    pipeline_parameters = {
        "statistical_analysis_window": 15,
        "affected_device_count_window": 1,
    }

    result = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version="BASE2",
        compare_version="COMP2",
        base_version_date="2025-08-19",
        compare_version_date="2025-08-20",
        compare_date="2025-08-20",
        partner=None,
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
    )

    details = {entry["marker"]: entry for entry in result.get("raw_details", [])}
    assert "ERR_Z" in details

    err_metrics = details["ERR_Z"]
    assert err_metrics["base_affected_count"] == 4
    assert err_metrics["compare_affected_count"] == 6

    penetration_context = result.get("penetration_context", {})
    assert penetration_context.get("sub_type_name") in {"mapt", "MAPT"}
    assert any(
        token.lower() == "general_population_mapt"
        for token in penetration_context.get("base_filters", [])
    )
