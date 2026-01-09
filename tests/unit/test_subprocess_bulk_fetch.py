import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.orchestration.coordinators.subprocess_workflow_coordinator import (  # noqa: E402
    SubprocessWorkflowCoordinator,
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


class _StubFetcher:
    def __init__(self):
        self.calls = []

    def fetch_daily_metrics_bulk_enhanced(
        self,
        *,
        versions,
        start_date,
        end_date,
        feature,
        partner,
        platform,
        penetration,
        group=None,
        run_id=None,
    ):
        self.calls.append(
            {
                "versions": tuple(versions),
                "start_date": start_date,
                "end_date": end_date,
                "partner": partner,
                "penetration": penetration,
            }
        )
        window_span = (end_date - start_date).days + 1
        partner_value = partner or "Comcast"
        rows = []
        for index, version in enumerate(versions, start=1):
            rows.append(
                {
                    "metrics_date": end_date,
                    "metric_path": f"marker_{version}",
                    "version": version,
                    "device_reported": window_span + index,
                    "partner": partner_value,
                    "xconf_group": penetration if isinstance(penetration, str) else "GENERAL_POPULATION_POD",
                    "attributes": {"imageName": version, "partner": partner_value},
                }
            )
        return pd.DataFrame(rows)


def _build_coordinator():
    coordinator = object.__new__(SubprocessWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator.pipeline_config = {
        "decision_modes": {
            "post": {
                "affected_device_count_window": 1,
                "statistical_analysis_window": 15,
                "algorithm": "sigma_post",
            },
            "pre": {
                "affected_device_count_window": 7,
                "statistical_analysis_window": 30,
                "algorithm": "sigma_pre",
            },
        }
    }
    coordinator.data_fetcher = _StubFetcher()
    return coordinator


def test_bulk_fetch_groups_versions_by_window_and_updates_cache():
    coordinator = _build_coordinator()

    vtc_entries = [
        {
            "_id": "vtc-post",
            "base_version": "base_v1",
            "compare_version": "cmp_v1",
            "base_version_date": "2025-10-10",
            "compare_version_date": "2025-10-15",
            "compare_date": "2025-10-15",
            "partner": "Comcast",
            "release_type": "post",
            "comparison_type": "Date Wise Comparison",
        },
        {
            "_id": "vtc-pre",
            "base_version": "base_v2",
            "compare_version": "cmp_v2",
            "base_version_date": "2025-09-20",
            "compare_version_date": "2025-09-22",
            "compare_date": "2025-09-22",
            "partner": "Comcast",
            "release_type": "pre",
            "comparison_type": "Date Wise Comparison",
        },
    ]

    parameters: dict = {}

    planned_groups, cached = coordinator._plan_bulk_fetch_groups(vtc_entries, parameters)

    assert len(planned_groups) == 2
    assert {group["window_days"] for group in planned_groups} == {15, 30}

    assert set(cached.keys()) == {"vtc-post", "vtc-pre"}
    assert cached["vtc-post"]["statistical_analysis_window"] == 15
    assert cached["vtc-pre"]["statistical_analysis_window"] == 30

    bulk_df = coordinator._bulk_fetch_all_data(vtc_entries, parameters)

    # Ensure grouped fetch executed twice and cache propagated to parameters
    assert len(coordinator.data_fetcher.calls) == 2
    window_spans = sorted(
        (call["end_date"] - call["start_date"]).days + 1
        for call in coordinator.data_fetcher.calls
    )
    assert window_spans[0] < window_spans[1]

    assert "_cached_time_window_resolutions" in parameters
    assert set(parameters["_cached_time_window_resolutions"].keys()) == {
        "vtc-post",
        "vtc-pre",
    }

    assert isinstance(bulk_df, pd.DataFrame)
    assert len(bulk_df) == 4
    assert set(bulk_df["version"].unique()) == {"base_v1", "base_v2", "cmp_v1", "cmp_v2"}
    assert bulk_df.attrs.get("_subprocess_preprocessed") is True
    assert "partner_normalized" in bulk_df.columns
    assert set(bulk_df["partner_normalized"].dropna().unique()) == {"comcast"}
    assert "xconf_group_normalized" in bulk_df.columns


def test_filter_uses_precomputed_columns_without_mutation():
    coordinator = _build_coordinator()

    vtc_entries = [
        {
            "_id": "vtc-1",
            "base_version": "base_v1",
            "compare_version": "cmp_v1",
            "base_version_date": "2025-10-10",
            "compare_version_date": "2025-10-15",
            "compare_date": "2025-10-15",
            "partner": "Comcast",
            "release_type": "post",
            "comparison_type": "Date Wise Comparison",
        }
    ]

    parameters: dict = {}
    bulk_df = coordinator._bulk_fetch_all_data(vtc_entries, parameters)
    original_columns = list(bulk_df.columns)

    payload = coordinator._filter_bulk_data_for_vtc(
        bulk_df,
        base_version="base_v1",
        compare_version="cmp_v1",
        partner="Comcast",
        penetration_filters={
            "base": ["GENERAL_POPULATION_POD"],
            "compare": ["general_population"],
        },
        as_dict=True,
    )

    base_frame = payload["base"]
    compare_frame = payload["compare"]

    assert not base_frame.empty
    assert len(compare_frame) == 0
    assert all(base_frame["partner_normalized"] == "comcast")
    assert base_frame["xconf_group_normalized"].str.lower().eq("general_population_pod").all()
    assert list(bulk_df.columns) == original_columns


def test_fetch_subprocess_data_uses_separate_windows():
    coordinator = _build_coordinator()

    base_date = "2025-11-02"
    compare_date = "2025-11-03"

    result = coordinator._fetch_subprocess_data(
        base_version="base_v1",
        compare_version="cmp_v1",
        resolved_dates={
            "base_version_date": base_date,
            "compare_version_date": compare_date,
        },
        release_type="post",
        partner="Comcast",
        platform="rdkv",
        penetration="I1_I2",
        vtc_entry={
            "base_total_device_count": 120,
            "compare_total_device_count": 80,
        },
        time_windows={"affected": 1, "statistical": 15},
        temporal_config=None,
    )

    calls = coordinator.data_fetcher.calls
    assert len(calls) == 4

    base_calls = [call for call in calls if call["versions"] == ("base_v1",)]
    compare_calls = [call for call in calls if call["versions"] == ("cmp_v1",)]

    assert {call["penetration"] for call in base_calls} == {"I1", "I2"}
    assert {call["penetration"] for call in compare_calls} == {"I1", "I2"}

    expected_base_start = datetime.fromisoformat(base_date) - timedelta(days=15)
    expected_compare_start = datetime.fromisoformat(compare_date) - timedelta(days=1)

    for call in base_calls:
        assert call["start_date"] == expected_base_start
        assert call["end_date"].date().isoformat() == base_date

    for call in compare_calls:
        assert call["start_date"] == expected_compare_start
        assert call["end_date"].date().isoformat() == compare_date

    assert isinstance(result, pd.DataFrame)
    assert not result.empty
    assert set(result["_data_source"].unique()) == {"base", "compare"}
    assert set(result["version"].unique()) == {"base_v1", "cmp_v1"}
    assert result["xconf_group_normalized"].str.contains("i1_i2").any()
