"""
Unit tests for penetration subtype-aware normalization (Phase P4).

Focus:
  - Suffixed tokens (<token>_<subtype>) pass-through or remap numeric/general_population cases.
  - Case-insensitive subtype handling.
  - Numeric + subtype edge case -> general_population_<subtype>.
  - Unknown subtype tail ignored (legacy path).
  - Already suffixed tokens remain canonical lowercase.
  - Defensive behavior: ordinary underscores not misclassified unless tail matches allowed subtype list.

Implementation Notes (from enhancement spec):
  normalize_xconf_value(raw):
    If token contains underscore and tail matches allowed subtype list:
        - If head is numeric OR normalizes to general_population -> general_population_<suffix>
        - Else -> <normalized_head_lower>_<suffix_lower>
    Else fallback to legacy normalization (normalize_penetration + lowercase)
"""

import importlib
import types
import pytest

# Import the target module
pen_utils = importlib.import_module("shared.ATA.orchestration.penetration_utils")


def _configure_penetration_mapping(
    allowed_sub_types=("ewan", "mapt", "pod", "fdx"),
    custom_map=None,
):
    """
    Configure in-module globals to produce deterministic normalization outcomes.

    custom_map example:
        {
          "I1": "i1",
          "I2": "i2",
          "LKG": "general_population",
          "GP": "general_population"
        }
    """
    # Initialize penetration map (simulate loader)
    base_map = {
        "I1": "i1",
        "I2": "i2",
        "LKG": "general_population",  # Used to test general_population mapping edge
        "GP": "general_population",
        "GENERAL_POPULATION": "general_population",
    }
    if custom_map:
        base_map.update(custom_map)

    # Set internal globals expected by get_allowed_sub_types / is_subtype_strict (former is_enforce_suffix_only)
    setattr(pen_utils, "_PENETRATION_MAP", base_map)
    setattr(pen_utils, "_ALLOWED_SUB_TYPES", set(allowed_sub_types))


@pytest.fixture(autouse=True)
def penetration_context():
    """
    Auto-applied fixture resetting mapping and subtype configuration for each test.
    Ensures tests are isolated and deterministic.
    """
    _configure_penetration_mapping()
    yield
    # Cleanup (not strictly necessary, but keeps namespace tidy if other tests exist)
    if hasattr(pen_utils, "_PENETRATION_MAP"):
        delattr(pen_utils, "_PENETRATION_MAP")
    if hasattr(pen_utils, "_ALLOWED_SUB_TYPES"):
        delattr(pen_utils, "_ALLOWED_SUB_TYPES")


def test_pass_through_valid_suffixed_symbolic():
    out = pen_utils.normalize_xconf_value("I1_ewan")
    assert out == "i1_ewan"


def test_numeric_head_maps_to_general_population_suffix():
    out = pen_utils.normalize_xconf_value("25_ewan")
    assert out == "general_population_ewan"


def test_head_normalizing_to_general_population_maps_to_general_population_suffix():
    out = pen_utils.normalize_xconf_value("LKG_pod")  # LKG -> general_population
    assert out == "general_population_pod"


def test_general_population_already_suffixed_pass_through():
    out = pen_utils.normalize_xconf_value("general_population_fdx")
    assert out == "general_population_fdx"


def test_case_insensitive_subtype_detection():
    out = pen_utils.normalize_xconf_value("I1_MAPT")
    assert out == "i1_mapt"


def test_unknown_suffix_tail_ignored_legacy_path():
    out = pen_utils.normalize_xconf_value("I1_XYZ")
    # Tail not in allowed set -> entire token normalized through legacy path (lowercased)
    assert out == "i1_xyz"


def test_already_suffixed_numeric_general_population_stable():
    # Even if presented in mixed case, should canonicalize to general_population_<suffix>
    out = pen_utils.normalize_xconf_value("25_EWAN")
    assert out == "general_population_ewan"


def test_unsuffixed_token_legacy_behavior():
    out = pen_utils.normalize_xconf_value("I2")
    # I2 maps directly to i2 via test mapping
    assert out == "i2"


def test_ordinary_underscore_not_subtype_when_tail_not_allowed():
    # Tail 'internal' not in allowed list -> treat whole token as single penetration
    out = pen_utils.normalize_xconf_value("I1_internal")
    assert out == "i1_internal"


def test_double_suffix_not_duplicated():
    # Head portion already normalized; should not append subtype twice.
    out1 = pen_utils.normalize_xconf_value("i1_ewan")
    out2 = pen_utils.normalize_xconf_value("I1_ewan")
    assert out1 == "i1_ewan"
    assert out2 == "i1_ewan"


def test_mixed_case_head_and_suffix():
    out = pen_utils.normalize_xconf_value("i1_EwAn")
    assert out == "i1_ewan"


def test_general_population_lowercasing_and_suffix_preservation():
    out = pen_utils.normalize_xconf_value("GENERAL_POPULATION_POD")
    assert out == "general_population_pod"


def test_unknown_subtype_numeric_head_fallback():
    # Numeric head + unknown subtype -> not treated as suffix, unify to legacy numeric mapping (general_population)
    # Entire token "25_UNKNOWN" lacks recognized tail; numeric mapping yields general_population, so final becomes "25_unknown"?:
    # Legacy path: normalize_penetration("25_UNKNOWN") -> returns lower "25_unknown" because not numeric alone.
    out = pen_utils.normalize_xconf_value("25_UNKNOWN")
    assert out == "25_unknown"  # Confirm not mistakenly classified as suffixed


def test_safe_handling_of_empty_and_none():
    assert pen_utils.normalize_xconf_value("") == ""
    assert pen_utils.normalize_xconf_value(None) == ""


def test_multiple_calls_consistency():
    inputs = ["I1_ewan", "I1_EWAN", "i1_ewan"]
    outputs = {pen_utils.normalize_xconf_value(i) for i in inputs}
    # All normalized forms should collapse to a single canonical token
    assert outputs == {"i1_ewan"}


def test_suffix_on_token_mapping_to_general_population_alias():
    # Add extra alias mapping to verify head normalization path substitution
    _configure_penetration_mapping(custom_map={"ALIASGP": "general_population"})
    out = pen_utils.normalize_xconf_value("ALIASGP_fdx")
    assert out == "general_population_fdx"


def test_non_alphanumeric_head_with_valid_suffix_defensive_fallback():
    # Head '%I1' not likely in mapping; expect fallback normalization of head (strip not applied by target func)
    out = pen_utils.normalize_xconf_value("%I1_ewan")
    # Expect lowercased head preserved (normalize_penetration would fallback to lower)
    assert out == "%i1_ewan"  # Maintains original unusual prefix; subtype applied


def test_suffix_detection_does_not_trigger_on_leading_or_trailing_underscore():
    out_leading = pen_utils.normalize_xconf_value(
        "_I1_ewan"
    )  # splits into head="_I1", tail="ewan"
    # head_clean = "_I1" -> not numeric, normalize_penetration("_I1") -> "_i1" fallback
    assert out_leading == "_i1_ewan"
    out_trailing = pen_utils.normalize_xconf_value(
        "I1_ewan_"
    )  # tail="" not valid subtype
    assert out_trailing == "i1_ewan_"  # Legacy path lowercased entire token


def test_multiple_underscores_only_last_segment_considered_suffix():
    out = pen_utils.normalize_xconf_value("I1_mid_segment_pod")
    # Only "pod" counts as suffix; head becomes "I1_mid_segment" -> normalized head_lower + suffix
    assert out == "i1_mid_segment_pod"


def test_head_numeric_with_additional_segments_before_suffix():
    out = pen_utils.normalize_xconf_value("25_extra_ewan")
    # head after rsplit("_",1) = "25_extra" (not purely digit) so treat as non-numeric head
    # normalize_penetration("25_extra") -> "25_extra" lower; suffix appended
    assert out == "25_extra_ewan"


def test_general_population_suffix_reaffirmed_when_head_maps_indirectly():
    _configure_penetration_mapping(custom_map={"LKG": "general_population"})
    out = pen_utils.normalize_xconf_value("LKG_fdx")
    assert out == "general_population_fdx"
