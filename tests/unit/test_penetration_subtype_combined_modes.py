"""Regression tests for subtype-aware combined penetration handling."""

from shared.ATA.orchestration import penetration_utils as pen_utils


def test_normalize_with_sub_type_idempotent_for_pre_suffixed_token():
    tokens = pen_utils.normalize_with_sub_type("general_population_POD", "POD")
    assert tokens == ["general_population_POD"]


def test_normalize_with_sub_type_handles_pre_suffixed_combined_sequence():
    tokens = pen_utils.normalize_with_sub_type("I1_POD_I2_POD", "POD")
    assert tokens == ["I1_POD", "I2_POD"]


def test_is_combined_penetration_detects_pre_suffixed_combination():
    assert pen_utils.is_combined_penetration("I1_POD_I2_POD") is True
