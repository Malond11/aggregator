"""Integration test: verify combined penetration aggregation using real samples.

This test exercises the direct-percentage aggregation path for the
``all_issues_error_compare`` feature using real VTC and daily_metrics payloads
stored under ``tests/vtc.json`` and ``tests/compare_daily_metrics.json``. It ensures the
aggregator sums affected counts across penetration components and derives
percentages from the VTC total device count.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Dict, Iterable, List

import pandas as pd
import pytest

# Ensure project root is importable when pytest runs from repo root
_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.abspath(os.path.join(_CURRENT_DIR, os.pardir, os.pardir))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from shared.ATA.business_logic.all_issues_error_compare.metrics_calculator import (
    AllIssuesErrorCompareMetricsCalculator,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.penetration_utils import tag_dataframe_with_version_info


def _load_json(path: str) -> Dict:
    with open(path, "r", encoding="utf-8") as handle:
        content = handle.read()

    try:
        return json.loads(content)
    except json.JSONDecodeError:
        # Test artifacts may omit the closing brackets for the root payload.
        patched = content.rstrip() + "\n]}"
        return json.loads(patched)


def _flatten_daily_metrics(documents: Iterable[Dict]) -> pd.DataFrame:
    rows: List[Dict] = []

    for doc in documents:
        attributes = doc.get("attributes", {}) or {}
        version = attributes.get("imageName") or attributes.get("version") or ""
        metrics_date_raw = doc.get("metrics_date")
        metrics_ts = pd.to_datetime(metrics_date_raw)
        insert_day = metrics_ts.normalize()

        parameters = doc.get("parameters", {}) or {}
        for marker, marker_payload in parameters.items():
            metrics = (marker_payload or {}).get("metrics", {}) or {}
            rows.append(
                {
                    "metrics_date": metrics_ts,
                    "insert_day": insert_day,
                    "xconf_group": doc.get("xconf_group"),
                    "feature": doc.get("feature"),
                    "all_fields": version,
                    "version": version,
                    "code": marker,
                    "count": metrics.get("device_reported", 0),
                    "total_devices": metrics.get("total_reported", 0),
                    "total_count": metrics.get("total_reported", 0),
                    "metrics_average": metrics.get("metrics_average"),
                }
            )

    if not rows:
        return pd.DataFrame()

    return pd.DataFrame(rows)


def _expected_device_reported(documents: Iterable[Dict], marker: str) -> int:
    total = 0
    for doc in documents:
        metrics = (doc.get("parameters", {}) or {}).get(marker, {})
        if metrics:
            total += metrics.get("metrics", {}).get("device_reported", 0)
    return total


def test_all_issues_real_data_combined_penetration_direct_percentage():
    tests_root = os.path.abspath(os.path.join(_CURRENT_DIR, os.pardir))
    vtc_entry = _load_json(os.path.join(tests_root, "vtc.json"))
    daily_metrics_payload = _load_json(os.path.join(tests_root, "compare_daily_metrics.json"))
    documents = daily_metrics_payload.get("documents", [])

    df = _flatten_daily_metrics(documents)
    assert not df.empty, "Flattened daily metrics DataFrame is empty"

    component_frames: List[pd.DataFrame] = []
    for group in ["I1", "I2", "PP1"]:
        component_df = df[df["xconf_group"].astype(str).str.lower() == group.lower()].copy()
        assert not component_df.empty, f"Missing component data for {group}"
        tagged = tag_dataframe_with_version_info(
            component_df,
            vtc_entry,
            data_source=f"all_issues_component_{group.lower()}",
            version_hint="compare",
        )
        component_frames.append(tagged)

    aggregated_df = aggregate_penetration_metrics(
        component_dataframes=component_frames,
        vtc_total_devices=vtc_entry.get("compare_total_device_count", 0),
        marker_col="code",
        feature_name="all_issues_error_compare",
    )

    assert not aggregated_df.empty, "Aggregated DataFrame should not be empty"
    assert aggregated_df["_percentage_calculation_method"].nunique() == 1
    assert aggregated_df["_percentage_calculation_method"].iloc[0] == "direct_from_counts"
    assert aggregated_df["_vtc_total_devices_used"].unique().tolist() == [vtc_entry["compare_total_device_count"]]

    def _row(marker: str) -> pd.Series:
        matched = aggregated_df[aggregated_df["code"] == marker]
        assert not matched.empty, f"Marker {marker} missing from aggregated output"
        return matched.iloc[0]

    compare_total = vtc_entry["compare_total_device_count"]

    heartbeat = _row("SYS_INFO_HeartBeat")
    heartbeat_expected = _expected_device_reported(documents, "SYS_INFO_HeartBeat")
    assert heartbeat["count"] == heartbeat_expected
    assert heartbeat["_component_hits"] == 3
    assert heartbeat["_component_groups"] == ["I1", "I2", "PP1"]
    assert heartbeat["xconf_group"] == "I1_I2_PP1"
    assert pytest.approx(heartbeat["metrics_average"], rel=1e-6) == heartbeat_expected / compare_total * 100

    logs = _row("SYS_INFO_LOGS_UPLOADED")
    logs_expected = _expected_device_reported(documents, "SYS_INFO_LOGS_UPLOADED")
    assert logs["count"] == logs_expected
    assert pytest.approx(logs["metrics_average"], rel=1e-6) == logs_expected / compare_total * 100

    zero_clients = _row("WIFI_INFO_Zero_5G_Clients")
    zero_expected = _expected_device_reported(documents, "WIFI_INFO_Zero_5G_Clients")
    assert zero_clients["count"] == zero_expected
    assert pytest.approx(zero_clients["metrics_average"], rel=1e-6) == zero_expected / compare_total * 100

    hotspot = _row("SYS_ERROR_HOTSPOT_WCNACK")
    hotspot_expected = _expected_device_reported(documents, "SYS_ERROR_HOTSPOT_WCNACK")
    assert hotspot["count"] == hotspot_expected
    assert pytest.approx(hotspot["metrics_average"], rel=1e-6) == hotspot_expected / compare_total * 100


def test_all_issues_metrics_calculator_combined_marker_counts():
    tests_root = os.path.abspath(os.path.join(_CURRENT_DIR, os.pardir))
    vtc_entry = _load_json(os.path.join(tests_root, "vtc.json"))
    base_payload = _load_json(os.path.join(tests_root, "base_daily_metrics.json"))
    compare_payload = _load_json(os.path.join(tests_root, "compare_daily_metrics.json"))

    base_df = _flatten_daily_metrics(base_payload.get("documents", []))
    compare_df = _flatten_daily_metrics(compare_payload.get("documents", []))

    assert not base_df.empty, "Base DataFrame should not be empty"
    assert not compare_df.empty, "Compare DataFrame should not be empty"

    base_tagged = tag_dataframe_with_version_info(
        base_df,
        vtc_entry,
        data_source="all_issues_base",
        version_hint="base",
    )
    base_tagged["_data_source"] = "base"
    base_tagged["_doc_id"] = [f"base_{idx}" for idx in range(len(base_tagged))]

    component_frames: List[pd.DataFrame] = []
    for group in ["I1", "I2", "PP1"]:
        component_df = compare_df[
            compare_df["xconf_group"].astype(str).str.lower() == group.lower()
        ].copy()
        assert not component_df.empty, f"Missing component data for {group}"
        tagged = tag_dataframe_with_version_info(
            component_df,
            vtc_entry,
            data_source=f"all_issues_component_{group.lower()}",
            version_hint="compare",
        )
        component_frames.append(tagged)

    compare_aggregated = aggregate_penetration_metrics(
        component_dataframes=component_frames,
        vtc_total_devices=vtc_entry.get("compare_total_device_count", 0),
        marker_col="code",
        feature_name="all_issues_error_compare",
    )
    compare_aggregated["_data_source"] = "compare"
    compare_aggregated["_doc_id"] = [
        f"compare_{idx}" for idx in range(len(compare_aggregated))
    ]

    calculator = AllIssuesErrorCompareMetricsCalculator()
    result = calculator.calculate_metrics_separated(
        base_raw_data=base_tagged,
        compare_raw_data=compare_aggregated,
        base_statistical_data=base_tagged,
        base_version=vtc_entry.get("base_version"),
        compare_version=vtc_entry.get("compare_version"),
        base_version_date=vtc_entry.get("base_version_date"),
        compare_version_date=vtc_entry.get("compare_version_date"),
        compare_date=vtc_entry.get("compare_date"),
        partner=vtc_entry.get("partner"),
        vtc_entry=vtc_entry,
        affected_window_days=1,
        statistical_window_days=15,
    )

    raw_details = result.get("raw_details", [])
    assert raw_details, "Metrics calculator did not return any details"

    details_df = pd.DataFrame(raw_details)
    target = details_df[details_df["marker"] == "SYS_ERROR_IPV6_Missing"]
    assert not target.empty, "SYS_ERROR_IPV6_Missing missing from metrics output"

    compare_total = vtc_entry["compare_total_device_count"]
    row = target.iloc[0]
    assert row["compare_affected_count"] == 3
    assert pytest.approx(row["compare_metrics"], rel=1e-6) == 3 / compare_total * 100
