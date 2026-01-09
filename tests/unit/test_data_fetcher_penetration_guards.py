from datetime import datetime

import pandas as pd
import pytest

from shared.ATA.data_layer.data_fetcher import DataFetcher


class _NoOpConnectionManager:
    is_production = False

    def get_daily_metrics_collection(self):  # pragma: no cover - should not be called
        raise AssertionError("Database should not be queried when penetration tokens are missing")


def _make_fetcher() -> DataFetcher:
    return DataFetcher(connection_manager=_NoOpConnectionManager())


def test_fetch_daily_metrics_bulk_raw_returns_empty_when_penetration_blank():
    fetcher = _make_fetcher()

    result = fetcher.fetch_daily_metrics_bulk_raw(
        versions=["v1"],
        start_date=datetime(2025, 1, 1),
        end_date=datetime(2025, 1, 1),
        feature="data_load_average",
        penetration=["  "],
    )

    assert result == []


def test_fetch_daily_metrics_data_returns_empty_dataframe_when_penetration_blank():
    fetcher = _make_fetcher()

    df = fetcher.fetch_daily_metrics_data(
        feature="performance_metrics",
        start_date=datetime(2025, 1, 1),
        end_date=datetime(2025, 1, 1),
        partner="xglobal",
        penetration="",  # Explicit but invalid
    )

    assert isinstance(df, pd.DataFrame)
    assert df.empty


def test_fetch_device_counts_batch_returns_zeroes_when_penetration_blank():
    fetcher = _make_fetcher()

    counts = fetcher.fetch_device_counts_batch(
        versions=["BASE_VERSION"],
        partner="xglobal",
        compare_date="2025-01-01",
        penetration=" ",
    )

    assert counts == {"BASE_VERSION": 0}
