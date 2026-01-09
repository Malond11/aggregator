import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.data_layer.data_fetcher import DataFetcher  # noqa: E402


class _StubDataFetcher(DataFetcher):
    def __init__(self, documents):
        super().__init__(connection_manager=None)
        self._documents = documents

    def fetch_daily_metrics_bulk_raw(
        self,
        versions,
        start_date,
        end_date,
        feature,
        platform=None,
        partner=None,
        penetration=None,
        group=None,
        run_id=None,
    ):
        return self._documents


def test_subprocess_flatten_emits_penetration_columns():
    documents = [
        {
            "xconf_group": "I1",
            "metrics_date": "2025-11-02T00:00:00",
            "feature": "subprocess",
            "attributes": {
                "imageName": "SCXI11BEI_039.003.00.8.3p2s1_PRODLOG_sdy_XOE",
                "partner": "Comcast",
                "model": "SCXI11BEI",
            },
            "parameters": {
                "wpe_process_cpu": {
                    "parameter": "wpe_process_cpu",
                    "metrics": {
                        "device_reported": 5,
                        "total_reported": 5,
                        "metrics_percentage": 10000.0,
                        "metrics_average": 100.0,
                    },
                }
            },
        }
    ]

    fetcher = _StubDataFetcher(documents)
    df = fetcher.fetch_daily_metrics_bulk_enhanced(
        versions=["SCXI11BEI_039.003.00.8.3p2s1_PRODLOG_sdy_XOE"],
        start_date=datetime(2025, 11, 1),
        end_date=datetime(2025, 11, 2),
        feature="subprocess",
        partner="Comcast",
        platform="rdkv",
        penetration=None,
    )

    assert isinstance(df, pd.DataFrame)
    assert not df.empty
    assert "xconf_group" in df.columns
    assert "xconf_group_normalized" in df.columns
    assert df["xconf_group"].iloc[0] == "I1"
    assert df["xconf_group_normalized"].iloc[0] == "i1"
