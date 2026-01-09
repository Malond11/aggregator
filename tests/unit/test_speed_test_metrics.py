import sys
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shared.ATA.business_logic.speed_test.metrics_calculator import SpeedTestMetricsCalculator
from shared.ATA.business_logic.speed_test.hierarchical_reconstructor import (
    SpeedTestHierarchicalReconstructor,
)


def _build_speed_test_document(performance_ranges):
    tier_device_total = sum(
        range_info["metrics"].get("device_reported", 0) for range_info in performance_ranges
    )
    return {
        "metrics_date": pd.Timestamp("2025-10-30"),
        "parameters": {
            "Download": {
                "metrics": {
                    "device_reported": tier_device_total,
                    "total_reported": 100,
                    "metrics_average": 0,
                },
                "levelone": [
                    {
                        "parameter": "1 Gbps",
                        "metrics": {
                            "device_reported": tier_device_total,
                            "total_reported": 100,
                            "metrics_average": 0,
                        },
                        "levelthree": [
                            {
                                "parameter": range_info["parameter"],
                                "metrics": range_info["metrics"],
                                "leveltwo": [
                                    {
                                        "parameter": "ipv4_download CBR",
                                        "metrics": range_info["metrics"],
                                    }
                                ],
                            }
                            for range_info in performance_ranges
                        ],
                    }
                ],
            }
        },
    }


def test_missing_levelthree_entries_do_not_inherit_counts():
    logger = MagicMock()
    data_fetcher = MagicMock()
    connection_manager = MagicMock()

    calculator = SpeedTestMetricsCalculator(data_fetcher, connection_manager, logger)

    base_ranges = [
        {
            "parameter": "90%+",
            "metrics": {
                "device_reported": 17,
                "total_reported": 100,
                "metrics_average": 94.4444,
                "metrics_percentage": 17.0,
            },
        },
        {
            "parameter": "less than 20%",
            "metrics": {
                "device_reported": 1,
                "total_reported": 100,
                "metrics_average": 5.5556,
                "metrics_percentage": 1.0,
            },
        },
        {
            "parameter": "between 20%-90%",
            "metrics": {
                "device_reported": 0,
                "total_reported": 100,
                "metrics_average": 0.0,
                "metrics_percentage": 0.0,
            },
        },
    ]

    compare_ranges = [
        {
            "parameter": "90%+",
            "metrics": {
                "device_reported": 1,
                "total_reported": 40,
                "metrics_average": 100.0,
                "metrics_percentage": 1.0,
            },
        }
    ]

    base_raw_data = [_build_speed_test_document(base_ranges)]
    compare_raw_data = [_build_speed_test_document(compare_ranges)]

    vtc_entry = {
        "release_type": "post",
        "base_version": "8.1p8s2",
        "compare_version": "8.2p5s1",
        "compare_date": "2025-10-30",
        "partner": "Comcast",
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "base_total_device_count": 771102,
        "compare_total_device_count": 42799,
    }

    pipeline_parameters = {
        "affected_device_count_window": 1,
        "statistical_analysis_window": 15,
    }

    result = calculator.calculate_metrics(
        base_raw_data=base_raw_data,
        compare_raw_data=compare_raw_data,
        base_version="8.1p8s2",
        compare_version="8.2p5s1",
        base_version_date=pd.Timestamp("2025-10-30"),
        compare_version_date=pd.Timestamp("2025-10-30"),
        compare_date=pd.Timestamp("2025-10-30"),
        partner="Comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
    )

    assert result["status"] == "success"

    performance_ranges = {metric["performance_range"] for metric in result["data"]}
    assert "between 20%-90%" not in performance_ranges

    ninety_metric = next(
        metric for metric in result["data"] if metric["performance_range"] == "90%+"
    )
    assert ninety_metric["base_device_count"] == 17
    assert ninety_metric["compare_device_count"] == 1

    reconstructor = SpeedTestHierarchicalReconstructor()
    hierarchy = reconstructor.reconstruct_from_flat_parameters(result["data"])

    download = hierarchy.get("Download")
    assert download is not None

    levelthree = download["levelone"][0]["levelthree"]
    assert levelthree, "Expected performance ranges under speed tier"

    reconstructed_ranges = [entry["parameter"] for entry in levelthree]
    assert "between 20%-90%" not in reconstructed_ranges

    first_range = next(entry for entry in levelthree if entry["parameter"] == "90%+")
    assert first_range["metrics"]["base_device_count"] == 17
    assert first_range["leveltwo"], "Expected protocol breakdown under performance range"


def test_missing_reference_date_returns_zero_compare_counts():
    logger = MagicMock()
    data_fetcher = MagicMock()
    connection_manager = MagicMock()

    calculator = SpeedTestMetricsCalculator(data_fetcher, connection_manager, logger)

    base_ranges = [
        {
            "parameter": "90%+",
            "metrics": {
                "device_reported": 5,
                "total_reported": 50,
                "metrics_average": 95.0,
                "metrics_percentage": 10.0,
            },
        }
    ]

    compare_ranges = [
        {
            "parameter": "90%+",
            "metrics": {
                "device_reported": 3,
                "total_reported": 30,
                "metrics_average": 90.0,
                "metrics_percentage": 10.0,
            },
        }
    ]

    base_raw_data = [_build_speed_test_document(base_ranges)]
    compare_raw_data = [_build_speed_test_document(compare_ranges)]

    vtc_entry = {
        "release_type": "pre",
        "base_version": "8.1p8s2",
        "compare_version": "8.2p5s1",
        "compare_date": "2025-11-02",
        "partner": "Comcast",
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "base_total_device_count": 500,
        "compare_total_device_count": 300,
    }

    pipeline_parameters = {
        "affected_device_count_window": 60,
        "statistical_analysis_window": 15,
    }

    result = calculator.calculate_metrics(
        base_raw_data=base_raw_data,
        compare_raw_data=compare_raw_data,
        base_version="8.1p8s2",
        compare_version="8.2p5s1",
        base_version_date=pd.Timestamp("2025-10-30"),
        compare_version_date=pd.Timestamp("2025-11-02"),
        compare_date=pd.Timestamp("2025-11-02"),
        partner="Comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
    )

    assert result["status"] == "success"
    assert result["data"], "Expected metrics to be returned even when compare date is missing"
    assert any(metric["base_device_count"] > 0 for metric in result["data"])
    assert all(metric["compare_device_count"] == 0 for metric in result["data"])


def test_combined_penetration_returns_list_data():
    logger = MagicMock()
    data_fetcher = MagicMock()
    connection_manager = MagicMock()

    calculator = SpeedTestMetricsCalculator(data_fetcher, connection_manager, logger)

    ranges = [
        {
            "parameter": "90%+",
            "metrics": {
                "device_reported": 4,
                "total_reported": 40,
                "metrics_average": 92.5,
                "metrics_percentage": 10.0,
            },
        }
    ]

    base_raw_data = [_build_speed_test_document(ranges)]
    compare_raw_data = [_build_speed_test_document(ranges)]

    vtc_entry = {
        "release_type": "post",
        "base_version": "8.1p8s2",
        "compare_version": "8.2p5s1",
        "compare_date": "2025-10-30",
        "partner": "Comcast",
        "base_penetration": "I1_I2",
        "current_penetration": "I1_I2",
        "base_total_device_count": 400,
        "compare_total_device_count": 200,
    }

    pipeline_parameters = {
        "affected_device_count_window": 1,
        "statistical_analysis_window": 15,
    }

    result = calculator.calculate_metrics(
        base_raw_data=base_raw_data,
        compare_raw_data=compare_raw_data,
        base_version="8.1p8s2",
        compare_version="8.2p5s1",
        base_version_date=pd.Timestamp("2025-10-30"),
        compare_version_date=pd.Timestamp("2025-10-30"),
        compare_date=pd.Timestamp("2025-10-30"),
        partner="Comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
    )

    assert result["status"] == "success"
    assert isinstance(result["data"], list)
    assert result["data"], "Combined penetration should still produce metrics"
    assert all(isinstance(metric, dict) for metric in result["data"])
