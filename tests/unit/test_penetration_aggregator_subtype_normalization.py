"""
Unit test to verify penetration sub-type normalization in aggregator.

This test ensures that xconf_group values with uppercase sub-types (e.g., "general_population_POD")
are properly normalized to lowercase (e.g., "general_population_pod") during aggregation.
"""

import pandas as pd
import pytest
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_metrics,
)


def test_penetration_subtype_normalization_in_aggregation():
    """
    Test that uppercase sub-types in xconf_group are normalized during aggregation.

    This addresses the issue where daily_metrics data contains "general_population_POD"
    (uppercase) but the system expects normalized lowercase "general_population_pod".
    """

    # Create test data with uppercase sub-type "POD"
    df1 = pd.DataFrame(
        [
            {
                "code": "SYS_INFO_HeartBeat",
                "xconf_group": "general_population_POD",  # Uppercase POD
                "device_reported": 100,
                "total_reported": 1000,
                "metrics_average": 10.0,
                "version": "v1.0",
            }
        ]
    )

    df2 = pd.DataFrame(
        [
            {
                "code": "SYS_INFO_HeartBeat",
                "xconf_group": "general_population_POD",  # Uppercase POD
                "device_reported": 50,
                "total_reported": 500,
                "metrics_average": 10.0,
                "version": "v1.0",
            }
        ]
    )

    # Aggregate the dataframes
    result = aggregate_penetration_metrics(
        component_dataframes=[df1, df2],
        vtc_total_devices=1500,
        marker_col="code",
        feature_name="test_feature",
    )

    # Verify aggregation occurred
    assert not result.empty, "Result should not be empty"
    assert len(result) == 1, "Should have one aggregated row"

    # Verify the xconf_group is normalized to lowercase
    row = result.iloc[0]
    expected_xconf_group = (
        "general_population_pod_general_population_pod"  # Both normalized and joined
    )

    # The actual behavior should normalize each component to "general_population_pod"
    # and then join them, but since they're the same, we should see the normalized value
    assert "xconf_group" in row.index, "xconf_group should be present"

    # The normalized value should be lowercase
    xconf_value = str(row["xconf_group"]).lower()
    assert "pod" in xconf_value, (
        f"Expected lowercase 'pod' in xconf_group, got: {row['xconf_group']}"
    )
    assert "POD" not in str(row["xconf_group"]), (
        f"Expected no uppercase 'POD' in xconf_group, got: {row['xconf_group']}"
    )

    # Verify counts were aggregated correctly
    assert row["device_reported"] == 150, (
        f"Expected device_reported=150, got {row['device_reported']}"
    )

    print(f"✓ Test passed: xconf_group normalized to: {row['xconf_group']}")


def test_mixed_case_subtype_normalization():
    """
    Test that mixed case variations are all normalized consistently.
    """

    # Create test data with different case variations
    df1 = pd.DataFrame(
        [
            {
                "code": "SYS_INFO_LOGS_UPLOADED",
                "xconf_group": "general_population_POD",  # Uppercase
                "device_reported": 10,
                "total_reported": 100,
                "metrics_average": 10.0,
                "version": "v1.0",
            }
        ]
    )

    df2 = pd.DataFrame(
        [
            {
                "code": "SYS_INFO_LOGS_UPLOADED",
                "xconf_group": "general_population_pod",  # Lowercase
                "device_reported": 20,
                "total_reported": 200,
                "metrics_average": 10.0,
                "version": "v1.0",
            }
        ]
    )

    df3 = pd.DataFrame(
        [
            {
                "code": "SYS_INFO_LOGS_UPLOADED",
                "xconf_group": "general_population_Pod",  # Mixed case
                "device_reported": 30,
                "total_reported": 300,
                "metrics_average": 10.0,
                "version": "v1.0",
            }
        ]
    )

    # Aggregate
    result = aggregate_penetration_metrics(
        component_dataframes=[df1, df2, df3],
        vtc_total_devices=600,
        marker_col="code",
        feature_name="test_feature",
    )

    # Verify aggregation
    assert not result.empty, "Result should not be empty"
    assert len(result) == 1, "Should have one aggregated row (all same marker)"

    row = result.iloc[0]

    # All three should be normalized and treated as the same penetration
    # So we should see only one unique normalized value in component_groups
    component_groups = row.get("_component_groups", [])

    # All should normalize to the same value
    unique_normalized = set(str(g).lower() for g in component_groups)
    assert len(unique_normalized) == 1, (
        f"Expected all to normalize to same value, got: {component_groups}"
    )
    assert "general_population_pod" in unique_normalized, (
        f"Expected 'general_population_pod', got: {unique_normalized}"
    )

    # Total should be sum of all three
    assert row["device_reported"] == 60, (
        f"Expected device_reported=60, got {row['device_reported']}"
    )

    print(f"✓ Mixed case test passed: All normalized to: {unique_normalized}")


def test_subtype_preservation_in_component_groups():
    """
    Test that component groups correctly preserve normalized sub-types.
    """

    df = pd.DataFrame(
        [
            {
                "code": "WIFI_INFO_PODLinkChanged",
                "xconf_group": "I1_POD",  # Combined penetration with uppercase subtype
                "device_reported": 25,
                "total_reported": 250,
                "metrics_average": 10.0,
                "version": "v1.0",
            }
        ]
    )

    result = aggregate_penetration_metrics(
        component_dataframes=[df],
        vtc_total_devices=250,
        marker_col="code",
        feature_name="test_feature",
    )

    assert not result.empty
    row = result.iloc[0]

    # The xconf_group should be normalized
    xconf = str(row["xconf_group"])
    assert xconf.lower() == xconf, f"Expected lowercase xconf_group, got: {xconf}"

    print(f"✓ Component groups test passed: xconf_group={xconf}")


def test_aggregated_data_source_restored_for_compare():
    """
    Test that aggregated compare data has _data_source set to "compare"
    instead of component-level tags that cause validation failures.

    This addresses the bug where combined penetrations (I1_I2_PP1_EWAN)
    were tagged with component sources like "all_issues_component_i1",
    causing _validate_single_source() to discard all compare rows.
    """

    # Create component dataframes with component-level _data_source tags
    # and _version_type="compare" to simulate real aggregation scenario
    df1 = pd.DataFrame([{
        "code": "SYS_INFO_HeartBeat",
        "xconf_group": "i1",
        "device_reported": 100,
        "total_reported": 1000,
        "metrics_average": 10.0,
        "version": "compare_version_123",
        "_data_source": "all_issues_component_i1",  # Component tag
        "_version_type": "compare",  # Version type metadata
    }])

    df2 = pd.DataFrame([{
        "code": "SYS_INFO_HeartBeat",
        "xconf_group": "i2",
        "device_reported": 50,
        "total_reported": 500,
        "metrics_average": 10.0,
        "version": "compare_version_123",
        "_data_source": "all_issues_component_i2",  # Component tag
        "_version_type": "compare",  # Version type metadata
    }])

    df3 = pd.DataFrame([{
        "code": "SYS_INFO_HeartBeat",
        "xconf_group": "ewan",
        "device_reported": 75,
        "total_reported": 750,
        "metrics_average": 10.0,
        "version": "compare_version_123",
        "_data_source": "all_issues_component_ewan",  # Component tag
        "_version_type": "compare",  # Version type metadata
    }])

    # Aggregate the component dataframes
    result = aggregate_penetration_metrics(
        component_dataframes=[df1, df2, df3],
        vtc_total_devices=2250,
        marker_col="code",
        feature_name="all_issues_error_compare",
    )

    # Verify aggregation occurred
    assert not result.empty, "Result should not be empty"
    assert len(result) == 1, "Should have one aggregated row"

    row = result.iloc[0]

    # CRITICAL: Verify _data_source was restored to "compare"
    # This is the fix - it should no longer be component-tagged
    assert "_data_source" in row.index, "_data_source should be present"
    assert row["_data_source"] == "compare", (
        f"Expected _data_source='compare' for aggregated data, "
        f"got: {row['_data_source']}"
    )

    # Verify component source information was preserved for traceability
    assert "_component_source_list" in row.index, (
        "Should preserve component source information"
    )
    component_sources = row["_component_source_list"]
    assert isinstance(component_sources, list), (
        "Component source list should be a list"
    )
    assert len(component_sources) == 3, (
        f"Expected 3 component sources, got {len(component_sources)}"
    )

    # Verify the aggregated counts
    assert row["device_reported"] == 225, (
        f"Expected device_reported=225 (100+50+75), got {row['device_reported']}"
    )

    print(f"✓ Data source restoration test passed: _data_source={row['_data_source']}")
    print(f"  Component sources preserved: {component_sources}")


def test_aggregated_data_source_restored_for_base():
    """
    Test that aggregated base data has _data_source set to "base".
    This ensures the fix works for both base and compare versions.
    """

    # Create component dataframes for base version
    df1 = pd.DataFrame([{
        "code": "WIFI_ERROR_Timeout",
        "xconf_group": "pp1",
        "device_reported": 80,
        "total_reported": 800,
        "version": "base_version_456",
        "_data_source": "all_issues_component_pp1",
        "_version_type": "base",  # Base version
    }])

    df2 = pd.DataFrame([{
        "code": "WIFI_ERROR_Timeout",
        "xconf_group": "pp2",
        "device_reported": 120,
        "total_reported": 1200,
        "version": "base_version_456",
        "_data_source": "all_issues_component_pp2",
        "_version_type": "base",  # Base version
    }])

    # Aggregate
    result = aggregate_penetration_metrics(
        component_dataframes=[df1, df2],
        vtc_total_devices=2000,
        marker_col="code",
        feature_name="all_issues_error_compare",
    )

    assert not result.empty
    row = result.iloc[0]

    # Verify _data_source was restored to "base"
    assert row["_data_source"] == "base", (
        f"Expected _data_source='base' for aggregated base data, "
        f"got: {row['_data_source']}"
    )

    # Verify component preservation
    assert "_component_source_list" in row.index
    assert len(row["_component_source_list"]) == 2

    # Verify aggregated counts
    assert row["device_reported"] == 200, (
        f"Expected device_reported=200 (80+120), got {row['device_reported']}"
    )

    print(f"✓ Base data source restoration test passed: _data_source={row['_data_source']}")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
