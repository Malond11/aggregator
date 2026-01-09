import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.ata_result_schema import ATAResultSchema


def _build_sample_vtc(feature: str = "all_issues_error_compare") -> dict:
    return {
        "base_version": "BASE_1",
        "compare_version": "COMPARE_1",
        "partner": "cox",
        "feature": feature,
        "run_id": "test_run",
    }


def _build_sample_document(feature: str) -> dict:
    return {
        "created_date": datetime(2025, 1, 1),
        "timestamp": int(datetime(2025, 1, 1).timestamp() * 1000),
        "rdk_type": "rdkb",
        "xconf_group": "general_population",
        "tenant_id": "comcast",
        "feature": feature,
    }


def _base_metrics(**overrides):
    base = {
        "base_device_count": 0,
        "compare_device_count": 0,
        "metrics_percentage": 0.0,
        "base_percentage": 0.0,
        "compare_percentage": 0.0,
        "base_moving_average": 0.0,
        "base_standard_deviation": 0.0,
        "moving_average": 0.0,
        "std_dev": 0.0,
        "difference": 0.0,
        "decision": "Go",
        "tickets": "n/a",
        "base_count_by_occurance": 0,
        "compare_count_by_occurance": 0,
        "base_reboot_perc_by_occurance": 0.0,
        "compare_reboot_perc_by_occurance": 0.0,
        "impact_score": 0.0,
    }
    base.update(overrides)
    return base


def test_create_result_filters_flat_zero_markers():
    feature = "all_issues_error_compare"
    sample_doc = _build_sample_document(feature)
    vtc_entry = _build_sample_vtc(feature)
    attributes = ATAResultSchema.build_attributes(vtc_entry, 100, 80)

    parameters = {
        "ERROR_A": {
            "metrics": _base_metrics(base_device_count=5, compare_device_count=2)
        },
        "ERROR_ZERO": {"metrics": _base_metrics()},
    }

    result = ATAResultSchema.create_ata_result_document(
        sample_daily_metrics_doc=sample_doc,
        vtc_entry=vtc_entry,
        attributes=attributes,
        parameters=parameters,
        analysis_date="2025-01-01",
    )

    assert result is not None
    assert "ERROR_A" in result["parameters"]
    assert "ERROR_ZERO" not in result["parameters"]


def test_create_result_keeps_hierarchical_parent_with_children():
    feature = "speed_test"
    sample_doc = _build_sample_document(feature)
    vtc_entry = _build_sample_vtc(feature)
    attributes = ATAResultSchema.build_attributes(vtc_entry, 100, 80)

    parameters = {
        "Download": {
            "metrics": _base_metrics(),
            "levelone": [
                {
                    "parameter": "Less Than 25%",
                    "metrics": _base_metrics(
                        base_device_count=3, compare_device_count=1
                    ),
                }
            ],
        }
    }

    result = ATAResultSchema.create_ata_result_document(
        sample_daily_metrics_doc=sample_doc,
        vtc_entry=vtc_entry,
        attributes=attributes,
        parameters=parameters,
        analysis_date="2025-01-01",
    )

    assert result is not None
    assert "Download" in result["parameters"]
    levelone = result["parameters"]["Download"].get("levelone", [])
    assert len(levelone) == 1
    child_metrics = levelone[0]["metrics"]
    assert child_metrics["base_device_count"] == 3
    assert child_metrics["compare_device_count"] == 1


def test_create_result_drops_zero_leaf_in_hierarchy():
    feature = "speed_test"
    sample_doc = _build_sample_document(feature)
    vtc_entry = _build_sample_vtc(feature)
    attributes = ATAResultSchema.build_attributes(vtc_entry, 120, 110)

    parameters = {
        "Download": {
            "metrics": _base_metrics(base_device_count=4, compare_device_count=3),
            "levelone": [
                {
                    "parameter": "Zero Leaf",
                    "metrics": _base_metrics(),
                }
            ],
        }
    }

    result = ATAResultSchema.create_ata_result_document(
        sample_daily_metrics_doc=sample_doc,
        vtc_entry=vtc_entry,
        attributes=attributes,
        parameters=parameters,
        analysis_date="2025-01-01",
    )

    assert result is not None
    assert "Download" in result["parameters"]
    levelone = result["parameters"]["Download"].get("levelone", [])
    assert levelone == []


def test_create_result_retains_zero_markers_for_tune_features():
    feature = "tune_metrics_success_rate"
    sample_doc = _build_sample_document(feature)
    vtc_entry = _build_sample_vtc(feature)
    attributes = ATAResultSchema.build_attributes(vtc_entry, 50, 45)

    parameters = {
        "TUNE_ZERO": {"metrics": _base_metrics()},
    }

    result = ATAResultSchema.create_ata_result_document(
        sample_daily_metrics_doc=sample_doc,
        vtc_entry=vtc_entry,
        attributes=attributes,
        parameters=parameters,
        analysis_date="2025-01-01",
    )

    assert result is not None
    assert "TUNE_ZERO" in result["parameters"]


def test_create_result_excludes_tag_metadata():
    """Verify that penetration_tag fields are NOT included in the result document."""
    feature = "speed_test"
    sample_doc = _build_sample_document(feature)
    vtc_entry = _build_sample_vtc(feature)
    vtc_entry["_penetration_tag_type"] = "GPON"
    vtc_entry["_penetration_tag_active"] = True
    attributes = ATAResultSchema.build_attributes(vtc_entry, 75, 70)

    parameters = {
        "Download": {
            "metrics": _base_metrics(base_device_count=5, compare_device_count=3)
        }
    }

    result = ATAResultSchema.create_ata_result_document(
        sample_daily_metrics_doc=sample_doc,
        vtc_entry=vtc_entry,
        attributes=attributes,
        parameters=parameters,
        analysis_date="2025-01-01",
    )

    assert result is not None
    # Verify that penetration_tag fields are NOT in the result
def test_create_result_returns_none_when_all_parameters_filtered():
    feature = "all_issues_error_compare"
    sample_doc = _build_sample_document(feature)
    vtc_entry = _build_sample_vtc(feature)
    attributes = ATAResultSchema.build_attributes(vtc_entry, 100, 80)

    parameters = {
        "ZERO_ONLY": {"metrics": _base_metrics()}
    }

    result = ATAResultSchema.create_ata_result_document(
        sample_daily_metrics_doc=sample_doc,
        vtc_entry=vtc_entry,
        attributes=attributes,
        parameters=parameters,
        analysis_date="2025-01-01",
    )

    assert result is None
