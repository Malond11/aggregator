from shared.ATA.business_logic.web_config.hierarchical_reconstructor import (
    WebConfigHierarchicalReconstructor,
)


def test_hierarchical_reconstructor_preserves_numeric_parameters():
    reconstructor = WebConfigHierarchicalReconstructor()
    flat_params = [
        {
            "metric_path": "telemetry/301/12345",
            "hierarchy_level": 2,
            "marker": "telemetry",
            "base_affected_count": 10,
            "compare_affected_count": 5,
            "base_metrics": 20.0,
            "compare_metrics": 10.0,
        }
    ]

    hierarchy = reconstructor.reconstruct_from_flat_parameters(flat_params)

    telemetry_node = hierarchy.get("telemetry")
    assert telemetry_node is not None

    levelone = telemetry_node.get("levelone", [])
    assert levelone and isinstance(levelone[0]["parameter"], str)
    assert levelone[0]["parameter"] == "301"

    leveltwo = levelone[0].get("leveltwo", [])
    assert leveltwo and isinstance(leveltwo[0]["parameter"], str)
    assert leveltwo[0]["parameter"] == "12345"


def test_reconstructor_recomputes_parent_metrics_from_children():
    reconstructor = WebConfigHierarchicalReconstructor()
    flat_params = [
        {
            "metric_path": "hotspot",
            "hierarchy_level": 0,
            "base_affected_count": 999,
            "compare_affected_count": 888,
            "base_metrics": 50.0,
            "compare_metrics": 60.0,
        },
        {
            "metric_path": "hotspot/310",
            "hierarchy_level": 1,
            "base_affected_count": 10,
            "compare_affected_count": 20,
            "base_metrics": 1.0,
            "compare_metrics": 2.0,
        },
        {
            "metric_path": "hotspot/317",
            "hierarchy_level": 1,
            "base_affected_count": 30,
            "compare_affected_count": 40,
            "base_metrics": 3.0,
            "compare_metrics": 4.0,
        },
    ]

    hierarchy = reconstructor.reconstruct_from_flat_parameters(flat_params)

    hotspot = hierarchy["hotspot"]
    metrics = hotspot["metrics"]

    assert metrics["base_device_count"] == 40  # sum of children (10 + 30)
    assert metrics["compare_device_count"] == 60  # sum of children (20 + 40)

    expected_base_avg = round((1.0 + 3.0) / 2, 4)
    expected_compare_avg = round((2.0 + 4.0) / 2, 4)

    assert metrics["base_percentage"] == expected_base_avg
    assert metrics["compare_percentage"] == expected_compare_avg

    expected_metrics_percentage = round(expected_compare_avg - expected_base_avg, 4)
    assert metrics["metrics_percentage"] == expected_metrics_percentage

    expected_difference = round(
        ((expected_compare_avg - expected_base_avg) / expected_base_avg) * 100, 4
    )
    assert metrics["difference"] == expected_difference

    levelone_nodes = hotspot["levelone"]
    assert len(levelone_nodes) == 2
    for node in levelone_nodes:
        child_metrics = node["metrics"]
        assert "difference" in child_metrics
        base_pct = child_metrics["base_percentage"]
        compare_pct = child_metrics["compare_percentage"]
        if base_pct == 0:
            expected_child_difference = 0.0 if compare_pct == 0 else -9999.0
        else:
            expected_child_difference = round(
                ((compare_pct - base_pct) / base_pct) * 100, 4
            )
        assert child_metrics["difference"] == expected_child_difference
