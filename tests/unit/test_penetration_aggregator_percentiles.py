import sys
from pathlib import Path

import pandas as pd
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


from shared.ATA.orchestration.penetration_aggregator import (  # noqa: E402
    aggregate_penetration_metrics,
)


def test_combined_penetration_percentiles_are_averaged():
    df_pp1 = pd.DataFrame(
        {
            "marker": ["USED_CPU"],
            "device_reported": [100],
            "metrics_average": [10.0],
            "metrics_25_percentile": [14.0],
            "metrics_50_percentile": [16.0],
            "metrics_75_percentile": [19.0],
            "metrics_90_percentile": [23.0],
            "metrics_95_percentile": [28.0],
            "metrics_99_percentile": [36.0],
            "xconf_group": ["PP1"],
        }
    )

    df_pp2 = pd.DataFrame(
        {
            "marker": ["USED_CPU"],
            "device_reported": [200],
            "metrics_average": [20.0],
            "metrics_25_percentile": [15.0],
            "metrics_50_percentile": [17.0],
            "metrics_75_percentile": [20.0],
            "metrics_90_percentile": [24.0],
            "metrics_95_percentile": [29.0],
            "metrics_99_percentile": [34.0],
            "xconf_group": ["PP2"],
        }
    )

    aggregated = aggregate_penetration_metrics(
        component_dataframes=[df_pp1, df_pp2],
        vtc_total_devices=1000,
        marker_col="marker",
        feature_name="performance_metrics",
    )

    row = aggregated.iloc[0]
    assert row["metrics_25_percentile"] == pytest.approx(14.5, rel=1e-6)
    assert row["metrics_50_percentile"] == pytest.approx(16.5, rel=1e-6)
    assert row["metrics_75_percentile"] == pytest.approx(19.5, rel=1e-6)
    assert row["metrics_90_percentile"] == pytest.approx(23.5, rel=1e-6)
    assert row["metrics_95_percentile"] == pytest.approx(28.5, rel=1e-6)
    assert row["metrics_99_percentile"] == pytest.approx(35.0, rel=1e-6)
