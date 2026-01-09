import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.orchestration import penetration_utils as pen_utils  # noqa: E402
from shared.ATA.orchestration.penetration_utils import (  # noqa: E402
    build_penetration_filter_sets,
    get_component_filter_sequence,
    get_penetration_match_values,
)


@pytest.fixture(autouse=True)
def reset_penetration_state(monkeypatch):
    original_max = pen_utils._SUBTYPE_MAX_TOKENS
    pen_utils._PENETRATION_MAP = None
    pen_utils._SUB_TYPES = None
    pen_utils._SUB_TYPE_CONFIG_AVAILABLE = None
    pen_utils._UNRECOGNIZED_SUBTYPE_LOG.clear()
    pen_utils._MISSING_CONFIG_LOGGED = False
    yield
    pen_utils._PENETRATION_MAP = None
    pen_utils._SUB_TYPES = None
    pen_utils._SUB_TYPE_CONFIG_AVAILABLE = None
    pen_utils._UNRECOGNIZED_SUBTYPE_LOG.clear()
    pen_utils._MISSING_CONFIG_LOGGED = False
    pen_utils._SUBTYPE_MAX_TOKENS = original_max


def test_build_penetration_filter_sets_resolves_case_variants():
    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "sub_type_name": "POD",
        "run_id": "vtc-123",
    }

    context = build_penetration_filter_sets(vtc_entry)

    base_filters = context["base_filters"]
    compare_filters = context["compare_filters"]

    assert "general_population_POD" in base_filters
    assert base_filters == compare_filters

    # Ensure VTC entry captured resolved lists
    resolved = vtc_entry.get("_resolved_base_penetrations")
    assert resolved is not None
    assert "general_population_POD" in resolved


def test_build_penetration_filter_sets_includes_metadata():
    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "I1",
        "sub_type_name": "EWAN",
        "run_id": "vtc-metadata",
    }

    context = build_penetration_filter_sets(vtc_entry)

    assert context["sub_type_active"] is True
    assert context["sub_type_token_count"] == len(context["sub_type_tokens"])
    assert context["sub_type_token_count"] >= 1
    assert not context["sub_type_tokens_truncated"]
def test_subtype_token_limit_enforced(monkeypatch):
    monkeypatch.setattr(pen_utils, "_SUBTYPE_MAX_TOKENS", 3, raising=True)
    vtc_entry = {
        "base_penetration": "A_B_C_D_E",
        "current_penetration": "A_B_C_D_E",
        "sub_type_name": "POD",
        "run_id": "vtc-limit",
    }

    context = build_penetration_filter_sets(vtc_entry)

    assert context["sub_type_active"] is True
    assert context["sub_type_tokens_truncated"] is True
    assert context["sub_type_token_count"] == pen_utils._SUBTYPE_MAX_TOKENS
    assert len(context["base_filters"]) == pen_utils._SUBTYPE_MAX_TOKENS


@pytest.mark.parametrize(
    "sub_type",
    ["POD", "pod"],
)
def test_get_component_filter_sequence_with_fallback(sub_type):
    context = {"sub_type_name": sub_type}

    components = get_component_filter_sequence(
        context,
        key="base_component_filters",
        fallback_penetration="I1_I2",
    )

    assert len(components) == 2
    labels = [component["label"] for component in components]
    assert [label.lower() for label in labels] == ["i1_pod", "i2_pod"]
    assert [value.lower() for value in components[0]["filters"]] == ["i1_pod"]


def test_get_penetration_match_values_prefers_resolved_lists():
    vtc_entry = {
        "_resolved_base_penetrations": [
            "general_population_POD",
            "general_population_pod",
        ]
    }

    matches = get_penetration_match_values(vtc_entry, context="base")

    assert "general_population_pod" in matches


def test_get_penetration_match_values_fallbacks_to_raw():
    matches = get_penetration_match_values(
        None,
        context="base",
        fallback="general_population_POD",
    )

    assert "general_population_pod" in matches  # case-normalized variant
