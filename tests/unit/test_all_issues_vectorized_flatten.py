import pandas as pd
import pandas.testing as pdt

from shared.ATA.data_layer import data_fetcher as data_fetcher_module
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.orchestration.penetration_utils import normalize_xconf_value


def _legacy_flatten(raw_docs):
    rows = []
    for doc in raw_docs:
        attributes = doc.get("attributes", {})
        parameters = doc.get("parameters", {})
        metrics_date = doc.get("metrics_date", "")

        if isinstance(metrics_date, str):
            if "T" in metrics_date:
                insert_day = pd.to_datetime(metrics_date.split("T")[0])
            else:
                insert_day = pd.to_datetime(metrics_date.split(" ")[0])
        else:
            insert_day = pd.to_datetime(metrics_date)

        all_fields = attributes.get("imageName", attributes.get("version", ""))
        for code, payload in parameters.items():
            metrics = payload.get("metrics", {})
            xconf_group = doc.get("xconf_group")
            if isinstance(xconf_group, str):
                normalized = normalize_xconf_value(xconf_group)
                normalized = normalized or xconf_group.lower()
            else:
                normalized = xconf_group

            row = {
                "created_date": doc.get("created_date"),
                "timestamp": doc.get("timestamp"),
                "rdk_type": doc.get("rdk_type"),
                "xconf_group": xconf_group,
                "xconf_group_original": xconf_group,
                "xconf_group_normalized": normalized,
                "tenant_id": doc.get("tenant_id"),
                "feature": doc.get("feature"),
                "metrics_date": metrics_date,
                "model": attributes.get("model"),
                "base_version": attributes.get("version"),
                "image_name": attributes.get("imageName"),
                "cmts_type": attributes.get("cmts_type", "unknown"),
                "partner": attributes.get("partner", "unknown"),
                "region": attributes.get("region", "unknown"),
                "division": attributes.get("division", "unknown"),
                "tenure": attributes.get("tenure", "unknown"),
                "insert_day": insert_day,
                "all_fields": all_fields,
                "code": code,
                "count": metrics.get("device_reported", 0),
                "total_devices": metrics.get("total_reported", 0),
                "total_count": metrics.get("total_reported", 0),
                "metrics_average": metrics.get("metrics_average"),
                "platform": attributes.get("model", ""),
                "version": all_fields,
            }

            if "metrics_25_percentile" in metrics:
                row["metrics_25_percentile"] = metrics.get("metrics_25_percentile")

            rows.append(row)

    return pd.DataFrame(rows)


def _sample_raw_docs():
    return [
        {
            "created_date": "2025-10-26",
            "timestamp": 1698278400000,
            "rdk_type": "rdkb",
            "xconf_group": "I1_EWAN",
            "tenant_id": "comcast",
            "feature": "all_issues_error_compare",
            "metrics_date": "2025-10-26T00:00:00",
            "attributes": {
                "model": "CGM4331", "version": "8.2p5s18", "imageName": "CGM4331_8.2p5s18",
                "cmts_type": "unknown", "partner": "comcast", "region": "east",
                "division": "div", "tenure": "long",
            },
            "parameters": {
                "ERR_A": {"metrics": {"device_reported": 10, "total_reported": 100, "metrics_25_percentile": 1.5}},
                "ERR_B": {"metrics": {"device_reported": 5, "total_reported": 100}},
            },
        },
        {
            "created_date": "2025-10-27",
            "timestamp": 1698364800000,
            "rdk_type": "rdkb",
            "xconf_group": "GP",
            "tenant_id": "comcast",
            "feature": "all_issues_error_compare",
            "metrics_date": "2025-10-27 00:00:00",
            "attributes": {
                "model": "CGM4140", "version": "8.3p1s1", "imageName": "CGM4140_8.3p1s1",
            },
            "parameters": {
                "ERR_C": {"metrics": {"device_reported": 2, "total_reported": 50, "metrics_25_percentile": 0.7}},
            },
        },
    ]


class _DummyCollection:
    name = "daily_metrics"

    class _DummyDB:
        name = "test"

    database = _DummyDB()

    def find(self, _query):
        return iter(())


class _DummyConnectionManager:
    def get_daily_metrics_collection(self):
        return _DummyCollection()


def test_chunked_flatten_matches_legacy(monkeypatch):
    raw_docs = _sample_raw_docs() * 3
    fetcher = DataFetcher(connection_manager=_DummyConnectionManager())

    monkeypatch.setattr(
        fetcher,
        "fetch_daily_metrics_bulk_raw",
        lambda *args, **kwargs: raw_docs,
    )

    monkeypatch.setattr(data_fetcher_module, "ALL_ISSUES_FLATTEN_CHUNK_SIZE", 2)

    result = fetcher.fetch_daily_metrics_bulk_enhanced(
        versions=["CGM4331_8.2p5s18"],
        start_date="2025-10-26",
        end_date="2025-10-27",
        feature="all_issues_error_compare",
    )

    expected = _legacy_flatten(raw_docs)

    result = result[expected.columns]
    result = result.sort_values(["all_fields", "code", "metrics_date"]).reset_index(drop=True)
    expected = expected.sort_values(["all_fields", "code", "metrics_date"]).reset_index(drop=True)

    pdt.assert_frame_equal(result, expected)


def test_other_features_use_single_pass(monkeypatch):
    raw_docs = _sample_raw_docs()
    fetcher = DataFetcher(connection_manager=_DummyConnectionManager())

    monkeypatch.setattr(
        fetcher,
        "fetch_daily_metrics_bulk_raw",
        lambda *args, **kwargs: raw_docs,
    )

    monkeypatch.setattr(data_fetcher_module, "ALL_ISSUES_FLATTEN_CHUNK_SIZE", 2)

    result = fetcher.fetch_daily_metrics_bulk_enhanced(
        versions=["CGM4331_8.2p5s18"],
        start_date="2025-10-26",
        end_date="2025-10-27",
        feature="crashes",
    )

    assert isinstance(result, pd.DataFrame)
    # Output should still match legacy path for non-all_issues features too
    expected = _legacy_flatten(raw_docs)
    result = result.sort_values(["all_fields", "code"]).reset_index(drop=True)
    expected = expected.sort_values(["all_fields", "code"]).reset_index(drop=True)
    pdt.assert_frame_equal(result, expected)
