"""
Comprehensive validation tests for the penetration aggregator temporal granularity fix.

This test suite validates:
1. Non-allowlisted features preserve daily rows (per-day aggregation)
2. Allowlisted features use marker-only grouping (optimization preserved)
3. Single-component flows remain unchanged
4. Edge cases handled correctly
"""

import pytest
import pandas as pd
import numpy as np
import os
from datetime import datetime

from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_metrics,
    DIRECT_CALC_ALLOWED_FEATURES,
)


class TestNonAllowlistedFeaturesDailyGranularity:
    """Test that non-allowlisted features preserve daily rows."""

    def test_bootup_time_preserves_daily_rows(self, monkeypatch):
        """bootup_time (not allowlisted) should get per-day rows."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        # Component 1: I1 with 3 days of data
        df_i1 = pd.DataFrame({
            'marker': ['error_X01', 'error_X01', 'error_X01'],
            'metrics_date': [
                pd.Timestamp('2024-10-21'),
                pd.Timestamp('2024-10-22'),
                pd.Timestamp('2024-10-23')
            ],
            'device_reported': [10, 15, 12],
            'device_count': [10, 15, 12],
            'metrics_average': [2.0, 3.0, 2.4],
            'xconf_group': ['I1', 'I1', 'I1'],
            'version': ['V1.0', 'V1.0', 'V1.0']
        })

        # Component 2: I2 with 3 days of data
        df_i2 = pd.DataFrame({
            'marker': ['error_X01', 'error_X01', 'error_X01'],
            'metrics_date': [
                pd.Timestamp('2024-10-21'),
                pd.Timestamp('2024-10-22'),
                pd.Timestamp('2024-10-23')
            ],
            'device_reported': [8, 12, 10],
            'device_count': [8, 12, 10],
            'metrics_average': [1.6, 2.4, 2.0],
            'xconf_group': ['I2', 'I2', 'I2'],
            'version': ['V1.0', 'V1.0', 'V1.0']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df_i1, df_i2],
            vtc_total_devices=500,
            marker_col='marker',
            feature_name='bootup_time'  # NOT in allowlist
        )

        # CRITICAL: Must have 3 rows (one per day)
        assert len(result) == 3, f"Expected 3 rows (one per day), got {len(result)}"
        assert result['metrics_date'].nunique() == 3, "Must preserve all 3 dates"

        # Verify per-day summed counts
        day1 = result[result['metrics_date'] == pd.Timestamp('2024-10-21')].iloc[0]
        assert day1['device_reported'] == 18, "Day 1: Should sum 10+8"
        assert day1['device_count'] == 18, "Day 1: device_count should match"

        day2 = result[result['metrics_date'] == pd.Timestamp('2024-10-22')].iloc[0]
        assert day2['device_reported'] == 27, "Day 2: Should sum 15+12"
        assert day2['device_count'] == 27, "Day 2: device_count should match"

        day3 = result[result['metrics_date'] == pd.Timestamp('2024-10-23')].iloc[0]
        assert day3['device_reported'] == 22, "Day 3: Should sum 12+10"
        assert day3['device_count'] == 22, "Day 3: device_count should match"

        # Verify averaged percentages per day
        assert pytest.approx(day1['metrics_average'], rel=1e-6) == 1.8, "Day 1: (2.0+1.6)/2"
        assert pytest.approx(day2['metrics_average'], rel=1e-6) == 2.7, "Day 2: (3.0+2.4)/2"
        assert pytest.approx(day3['metrics_average'], rel=1e-6) == 2.2, "Day 3: (2.4+2.0)/2"

        # Verify metadata
        assert all(result['_component_hits'] == 2), "Both components counted"
        assert all(result['_percentage_calculation_method'] == 'pre_calculated_average')
        assert all(result['_aggregation_mode'] == 'combined_daily_granularity'), \
            "Should use new combined_daily_granularity mode"

        # Verify component groups preserved
        assert all(len(groups) == 2 for groups in result['_component_groups']), \
            "Should track both component groups"

    def test_xfinitywifi_tonnage_daily_granularity(self, monkeypatch):
        """XfinityWifi_Tonnage should preserve daily rows."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        df1 = pd.DataFrame({
            'marker': ['tonnage_metric'],
            'metrics_date': [pd.Timestamp('2024-10-21')],
            'device_reported': [100],
            'count': [100],
            'xconf_group': ['I1']
        })

        df2 = pd.DataFrame({
            'marker': ['tonnage_metric'],
            'metrics_date': [pd.Timestamp('2024-10-21')],
            'device_reported': [50],
            'count': [50],
            'xconf_group': ['PP1']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df1, df2],
            vtc_total_devices=1000,
            feature_name='XfinityWifi_Tonnage'
        )

        assert len(result) == 1, "Single date should yield single row"
        assert result.iloc[0]['device_reported'] == 150, "Should sum: 100+50"
        assert result.iloc[0]['count'] == 150, "Count should match"
        assert result.iloc[0]['_aggregation_mode'] == 'combined_daily_granularity'

    def test_storm_ready_multi_day_aggregation(self, monkeypatch):
        """storm_ready with multiple days should preserve all days."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        dates = pd.date_range('2024-10-20', periods=5, freq='D')

        df_i1 = pd.DataFrame({
            'marker': ['ready_check'] * 5,
            'metrics_date': dates,
            'device_reported': [20, 22, 25, 23, 21],
            'xconf_group': ['I1'] * 5
        })

        df_i2 = pd.DataFrame({
            'marker': ['ready_check'] * 5,
            'metrics_date': dates,
            'device_reported': [15, 18, 20, 17, 16],
            'xconf_group': ['I2'] * 5
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df_i1, df_i2],
            vtc_total_devices=200,
            feature_name='storm_ready'
        )

        assert len(result) == 5, "Should preserve all 5 days"
        assert result['device_reported'].sum() == (20+22+25+23+21+15+18+20+17+16), \
            "Total should be sum of all component counts"


class TestAllowlistedFeaturesMarkerOnly:
    """Test that allowlisted features use marker-only grouping (optimization preserved)."""

    def test_all_issues_error_compare_marker_only(self, monkeypatch):
        """all_issues_error_compare (allowlisted) should collapse to single row."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        # Same multi-day data as bootup_time test
        df_i1 = pd.DataFrame({
            'marker': ['error_X01', 'error_X01', 'error_X01'],
            'metrics_date': [
                pd.Timestamp('2024-10-21'),
                pd.Timestamp('2024-10-22'),
                pd.Timestamp('2024-10-23')
            ],
            'device_reported': [10, 15, 12],
            'metrics_average': [2.0, 3.0, 2.4],
            'xconf_group': ['I1', 'I1', 'I1']
        })

        df_i2 = pd.DataFrame({
            'marker': ['error_X01', 'error_X01', 'error_X01'],
            'metrics_date': [
                pd.Timestamp('2024-10-21'),
                pd.Timestamp('2024-10-22'),
                pd.Timestamp('2024-10-23')
            ],
            'device_reported': [8, 12, 10],
            'metrics_average': [1.6, 2.4, 2.0],
            'xconf_group': ['I2', 'I2', 'I2']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df_i1, df_i2],
            vtc_total_devices=500,
            marker_col='marker',
            feature_name='all_issues_error_compare'  # IN allowlist
        )

        # CRITICAL: Must collapse to 1 row
        assert len(result) == 1, f"Allowlisted feature should collapse to 1 row, got {len(result)}"

        # Should use max date
        assert result.iloc[0]['metrics_date'] == pd.Timestamp('2024-10-23'), \
            "Should use max date from all rows"

        # Should sum ALL counts across ALL days
        total_expected = (10+15+12) + (8+12+10)  # 67
        assert result.iloc[0]['device_reported'] == total_expected, \
            f"Should sum all days: {total_expected}"

        # Should use direct percentage calculation
        expected_percentage = (total_expected / 500) * 100
        assert pytest.approx(result.iloc[0]['metrics_average'], rel=1e-2) == expected_percentage, \
            "Should calculate direct percentage from summed counts"

        assert result.iloc[0]['_percentage_calculation_method'] == 'direct_from_counts', \
            "Allowlisted feature should use direct_from_counts"

        assert result.iloc[0]['_aggregation_mode'] == 'combined_marker_only', \
            "Allowlisted feature should use marker-only mode"

    def test_unscheduled_reboots_marker_only(self, monkeypatch):
        """unscheduled_reboots (allowlisted) should collapse to single row."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        df1 = pd.DataFrame({
            'marker': ['reboot_event', 'reboot_event'],
            'metrics_date': [pd.Timestamp('2024-10-21'), pd.Timestamp('2024-10-22')],
            'device_reported': [30, 40],
            'xconf_group': ['I1', 'I1']
        })

        df2 = pd.DataFrame({
            'marker': ['reboot_event', 'reboot_event'],
            'metrics_date': [pd.Timestamp('2024-10-21'), pd.Timestamp('2024-10-22')],
            'device_reported': [20, 25],
            'xconf_group': ['I2', 'I2']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df1, df2],
            vtc_total_devices=1000,
            feature_name='unscheduled_reboots'  # IN allowlist
        )

        assert len(result) == 1, "Should collapse to single row"
        assert result.iloc[0]['device_reported'] == 115, "Should sum: 30+40+20+25"
        assert result.iloc[0]['_percentage_calculation_method'] == 'direct_from_counts'


class TestSingleComponentBehavior:
    """Test that single-component flows remain unchanged."""

    def test_single_component_preserves_daily_rows(self, monkeypatch):
        """Single component should preserve daily rows regardless of allowlist."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        df = pd.DataFrame({
            'marker': ['error_Y'] * 3,
            'metrics_date': [
                pd.Timestamp('2024-10-21'),
                pd.Timestamp('2024-10-22'),
                pd.Timestamp('2024-10-23')
            ],
            'device_reported': [10, 15, 12],
            'xconf_group': ['I1', 'I1', 'I1']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df],  # Single component
            vtc_total_devices=100,
            feature_name='bootup_time'
        )

        # Should preserve all 3 rows
        assert len(result) == 3, "Single component should preserve daily rows"
        assert result['_aggregation_mode'].iloc[0] == 'single_full_granularity', \
            "Should use single_full_granularity mode"

    def test_single_component_allowlisted_feature(self, monkeypatch):
        """Single component on allowlisted feature should also preserve rows."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        df = pd.DataFrame({
            'marker': ['error_Z'] * 2,
            'metrics_date': [pd.Timestamp('2024-10-21'), pd.Timestamp('2024-10-22')],
            'device_reported': [20, 25],
            'xconf_group': ['I1', 'I1']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df],
            vtc_total_devices=100,
            feature_name='all_issues_error_compare'
        )

        # Even allowlisted features preserve rows when single component
        assert len(result) == 2, "Single component should preserve daily rows"


class TestEdgeCases:
    """Test edge cases and error conditions."""

    def test_missing_temporal_columns(self, monkeypatch):
        """DataFrames without temporal columns should not crash."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        df1 = pd.DataFrame({
            'marker': ['metric_A'],
            'device_reported': [50],
            'xconf_group': ['I1']
            # No metrics_date
        })

        df2 = pd.DataFrame({
            'marker': ['metric_A'],
            'device_reported': [30],
            'xconf_group': ['I2']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df1, df2],
            vtc_total_devices=100,
            feature_name='bootup_time'
        )

        # Should fall back to marker-only grouping
        assert len(result) == 1, "Without temporal columns, should group by marker only"
        assert result.iloc[0]['device_reported'] == 80, "Should sum: 50+30"

    def test_empty_component_dataframes(self, monkeypatch):
        """Empty component list should return empty DataFrame."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        result = aggregate_penetration_metrics(
            component_dataframes=[],
            vtc_total_devices=100,
            feature_name='bootup_time'
        )

        assert len(result) == 0, "Empty input should return empty DataFrame"

    def test_mixed_dates_different_components(self, monkeypatch):
        """Components with different date ranges should merge correctly."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        # Component 1: Days 1-3
        df1 = pd.DataFrame({
            'marker': ['metric_B'] * 3,
            'metrics_date': [
                pd.Timestamp('2024-10-21'),
                pd.Timestamp('2024-10-22'),
                pd.Timestamp('2024-10-23')
            ],
            'device_reported': [10, 15, 12],
            'xconf_group': ['I1'] * 3
        })

        # Component 2: Only days 1-2
        df2 = pd.DataFrame({
            'marker': ['metric_B'] * 2,
            'metrics_date': [
                pd.Timestamp('2024-10-21'),
                pd.Timestamp('2024-10-22')
            ],
            'device_reported': [8, 12],
            'xconf_group': ['I2'] * 2
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df1, df2],
            vtc_total_devices=100,
            feature_name='rss_memory'
        )

        # Should have 3 rows (outer join behavior)
        assert len(result) == 3, "Should preserve all unique dates"

        # Day 3 should only have component 1's count (no component 2 data)
        day3 = result[result['metrics_date'] == pd.Timestamp('2024-10-23')].iloc[0]
        assert day3['device_reported'] == 12, "Day 3: Only component 1 present"

    def test_multiple_markers_same_day(self, monkeypatch):
        """Multiple markers on same day should create separate rows."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        df1 = pd.DataFrame({
            'marker': ['error_A', 'error_B'],
            'metrics_date': [pd.Timestamp('2024-10-21')] * 2,
            'device_reported': [10, 20],
            'xconf_group': ['I1', 'I1']
        })

        df2 = pd.DataFrame({
            'marker': ['error_A', 'error_B'],
            'metrics_date': [pd.Timestamp('2024-10-21')] * 2,
            'device_reported': [5, 15],
            'xconf_group': ['I2', 'I2']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df1, df2],
            vtc_total_devices=100,
            feature_name='crashes'
        )

        # Should have 2 rows (one per marker)
        assert len(result) == 2, "Should create separate rows for each marker"

        error_a = result[result['marker'] == 'error_A'].iloc[0]
        error_b = result[result['marker'] == 'error_B'].iloc[0]

        assert error_a['device_reported'] == 15, "error_A: 10+5"
        assert error_b['device_reported'] == 35, "error_B: 20+15"


class TestMetadataPreservation:
    """Test that metadata fields are correctly preserved."""

    def test_component_groups_tracking(self, monkeypatch):
        """Component groups should be tracked correctly."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        df1 = pd.DataFrame({
            'marker': ['m1'],
            'metrics_date': [pd.Timestamp('2024-10-21')],
            'device_reported': [10],
            'xconf_group': ['i1']
        })

        df2 = pd.DataFrame({
            'marker': ['m1'],
            'metrics_date': [pd.Timestamp('2024-10-21')],
            'device_reported': [20],
            'xconf_group': ['pp1']
        })

        df3 = pd.DataFrame({
            'marker': ['m1'],
            'metrics_date': [pd.Timestamp('2024-10-21')],
            'device_reported': [15],
            'xconf_group': ['pp2']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df1, df2, df3],
            vtc_total_devices=100,
            feature_name='tickets'
        )

        assert result.iloc[0]['_component_hits'] == 3, "Should track 3 components"
        assert len(result.iloc[0]['_component_groups']) == 3, "Should list all 3 groups"
        assert 'i1' in result.iloc[0]['_component_groups'], "Should contain i1"
        assert 'pp1' in result.iloc[0]['_component_groups'], "Should contain pp1"
        assert 'pp2' in result.iloc[0]['_component_groups'], "Should contain pp2"

    def test_vtc_total_devices_preserved(self, monkeypatch):
        """VTC total devices should be preserved in metadata."""
        monkeypatch.setenv("ATA_USE_DIRECT_PERCENTAGE_CALC", "true")

        df1 = pd.DataFrame({
            'marker': ['m1'],
            'metrics_date': [pd.Timestamp('2024-10-21')],
            'device_reported': [10],
            'xconf_group': ['I1']
        })

        result = aggregate_penetration_metrics(
            component_dataframes=[df1],
            vtc_total_devices=500,
            feature_name='bootup_time'
        )

        assert result.iloc[0]['_vtc_total_devices_used'] == 500, \
            "Should preserve VTC total"
        assert result.iloc[0]['_vtc_total_devices'] == 500, \
            "Should also set _vtc_total_devices"


class TestAllowlistConfiguration:
    """Test allowlist detection works correctly."""

    def test_allowlist_features_identified(self):
        """Verify allowlist contains expected features."""
        assert 'all_issues_error_compare' in DIRECT_CALC_ALLOWED_FEATURES, \
            "all_issues_error_compare should be allowlisted"
        assert 'unscheduled_reboots' in DIRECT_CALC_ALLOWED_FEATURES, \
            "unscheduled_reboots should be allowlisted"

    def test_non_allowlist_features_not_included(self):
        """Verify non-allowlisted features are not in the set."""
        assert 'bootup_time' not in DIRECT_CALC_ALLOWED_FEATURES
        assert 'XfinityWifi_Tonnage' not in DIRECT_CALC_ALLOWED_FEATURES
        assert 'storm_ready' not in DIRECT_CALC_ALLOWED_FEATURES
        assert 'crashes' not in DIRECT_CALC_ALLOWED_FEATURES


if __name__ == '__main__':
    pytest.main([__file__, '-v', '--tb=short'])
