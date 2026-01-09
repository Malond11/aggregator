"""
Phase P7 Integration Test (A + C):
Mocked WorkflowCoordinator penetration subtype integration test using synthetic
VTC and daily_metrics documents (sub-type suffixing enforcement).

Goals:
  A) Include synthetic daily_metrics rows aligned with provided sample VTC
     (dates adjusted to 2025-10-15 / 2025-10-17).
  C) Exercise a mocked coordination path that:
       - Loads synthetic VTC via a mock collection
       - Builds subtype-aware penetration filter sets
       - Applies DataFrame penetration filtering
       - Captures structured logging events
       - Verifies enforcement mode exclusions

Notes:
  - This test does NOT invoke full run_workflow() (avoids dependency on external
    pipeline configuration files).
  - Instead it focuses on penetration resolution + filtering logic via the
    existing penetration_utils functions, simulating coordinator behavior.
  - ConnectionManager and collection objects are mocked in-memory.

Run:
  pytest -q tests/integration/test_penetration_subtype_workflow_coordinator.py
"""

import pytest
import pandas as pd
import importlib
import sys
from pathlib import Path

# Ensure repository root (which contains the 'shared' package) is on sys.path
# This allows: importlib.import_module("shared.ATA.orchestration.penetration_utils")
_CURRENT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _CURRENT_DIR.parents[2]  # .../ATA_Workspace
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# Import penetration utilities and (optionally) WorkflowCoordinator for type familiarity
pen_utils = importlib.import_module("shared.ATA.orchestration.penetration_utils")
WorkflowCoordinator = importlib.import_module(
    "shared.ATA.orchestration.workflow_coordinator"
).WorkflowCoordinator


# ---------------------------------------------------------------------------
# Synthetic Data
# ---------------------------------------------------------------------------


def _synthetic_daily_metrics_rows():
    """
    Synthetic daily_metrics-like documents covering:
      - general_population_ewan (already suffixed)
      - LKG_fdx (alias mapping scenario, included for cross-suffix contrast)
      - unsuffixed + suffixed symbolic tokens (I1 / I1_EWAN, I2 / I2_EWAN)
      - PP1_EWAN from combined penetration head
      - A non-subtype underscore token: I1_internal
    All rows share metrics_date "2025-10-15 00:00:00" for simplicity.

    Feature chosen: app_launch_failure (matches sample VTC).
    """
    return [
        {
            "metrics_date": "2025-10-15 00:00:00",
            "feature": "app_launch_failure",
            "xconf_group": "general_population_ewan",
            "device_count": 500,
            "error_count": 12,
        },
        {
            "metrics_date": "2025-10-15 00:00:00",
            "feature": "app_launch_failure",
            "xconf_group": "I1",
            "device_count": 100,
            "error_count": 3,
        },
        {
            "metrics_date": "2025-10-15 00:00:00",
            "feature": "app_launch_failure",
            "xconf_group": "I1_EWAN",
            "device_count": 60,
            "error_count": 2,
        },
        {
            "metrics_date": "2025-10-15 00:00:00",
            "feature": "app_launch_failure",
            "xconf_group": "I2",
            "device_count": 80,
            "error_count": 4,
        },
        {
            "metrics_date": "2025-10-15 00:00:00",
            "feature": "app_launch_failure",
            "xconf_group": "I2_EWAN",
            "device_count": 40,
            "error_count": 1,
        },
        {
            "metrics_date": "2025-10-15 00:00:00",
            "feature": "app_launch_failure",
            "xconf_group": "PP1_EWAN",
            "device_count": 30,
            "error_count": 1,
        },
        {
            "metrics_date": "2025-10-15 00:00:00",
            "feature": "app_launch_failure",
            "xconf_group": "I1_internal",
            "device_count": 25,
            "error_count": 1,
        },
        {
            "metrics_date": "2025-10-15 00:00:00",
            "feature": "app_launch_failure",
            "xconf_group": "LKG_fdx",
            "device_count": 55,
            "error_count": 2,
        },
    ]


def _sample_vtc_entry():
    """
    Based on user-provided sample with subtype EWAN + base alias LKG (maps to general_population).
    Combined current_penetration: I1_I2_PP1.
    """
    return {
        "run_id": "rdkb2025-10-17CGM4981COMComcast8.1p8s28.2p5s1DateWise_EWAN",
        "base_penetration": "LKG",
        "current_penetration": "I1_I2_PP1",
        "comparison_type": "Date Wise Comparison",
        "feature": "app_launch_failure",
        "platform": "rdkb",
        "partner": "Comcast",
        "sub_type_name": "EWAN",
        "base_version": "CGM4981COM_8.1p8s2_PROD_sey",
        "compare_version": "CGM4981COM_8.2p5s1_PROD_sey",
        "base_version_date": "2025-10-17",
        "compare_version_date": "2025-10-17",
    }


# ---------------------------------------------------------------------------
# Mock Collections / Connection Manager
# ---------------------------------------------------------------------------


class _InMemoryCollection:
    """
    Minimal collection stub supporting .find(query_dict).
    Only implements logic needed by DataFetcher.fetch_vtc_entries / potential
    future expansions (here we use direct test access).
    """

    def __init__(self, documents):
        self._documents = documents

    def find(self, query):
        """
        Applies very shallow matching on top-level string equality or $in lists for 'xconf_group' and feature.
        Dates are ignored in this simplified integration test.
        """
        results = []
        for doc in self._documents:
            match = True
            for key, val in query.items():
                # Support $in for xconf_group
                if isinstance(val, dict) and "$in" in val and key in doc:
                    if doc[key] not in val["$in"]:
                        match = False
                        break
                else:
                    # Nested attribute matching (attributes.imageName etc.) is skipped in this test
                    if key in doc and doc[key] != val:
                        match = False
                        break
            if match:
                results.append(doc)
        return results


class _MockConnectionManager:
    """
    Provides only the methods required by WorkflowCoordinator/DataFetcher to retrieve collections.
    """

    def __init__(self, vtc_docs=None, daily_docs=None):
        self._vtc_collection = _InMemoryCollection(vtc_docs or [])
        self._daily_collection = _InMemoryCollection(daily_docs or [])
        self.is_production = False  # For logging contexts

    def get_vtc_collection(self):
        return self._vtc_collection

    def get_daily_metrics_collection(self):
        return self._daily_collection

    # Additional methods stubbed as no-ops
    def get_metadata_collection(self):
        return _InMemoryCollection([])

    def get_errors_collection(self):
        return _InMemoryCollection([])

    def get_ata_results_collection(self):
        return _InMemoryCollection([])


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def synthetic_daily_df():
    return pd.DataFrame(_synthetic_daily_metrics_rows())


@pytest.fixture
def sample_vtc():
    return _sample_vtc_entry()


@pytest.fixture
def mock_connection_manager(sample_vtc, synthetic_daily_df):
    # Convert DataFrame rows to list of dict for collection shape
    daily_docs = synthetic_daily_df.to_dict(orient="records")
    vtc_docs = [sample_vtc]  # Single VTC entry
    return _MockConnectionManager(vtc_docs=vtc_docs, daily_docs=daily_docs)


@pytest.fixture(autouse=True)
def configure_subtype_enforcement():
    """
    Set global subtype configuration for each test (strict mode permanent).
      - Allowed: ewan, mapt, pod, fdx
    """
    # Removed _ALLOWED_SUB_TYPES mutation (now config-driven via penetration_map.json)
    # Penetration map (ensuring LKG -> general_population)
    setattr(
        pen_utils,
        "_PENETRATION_MAP",
        {
            "I1": "i1",
            "I2": "i2",
            "PP1": "pp1",
            "LKG": "general_population",
            "GENERAL_POPULATION": "general_population",
            "GP": "general_population",
        },
    )
    yield
    for attr in ("_PENETRATION_MAP",):
        if hasattr(pen_utils, attr):
            delattr(pen_utils, attr)


@pytest.fixture
def capture_penetration_logs(monkeypatch):
    """
    Capture structured penetration-related logs emitted via log_operation.
    """
    logs = []

    def fake_log_operation(message, details=None, status="info"):
        if message in ("penetration_filters_built", "penetration_context_resolved"):
            logs.append({"message": message, "details": details, "status": status})

    # Patch the log_operation actually referenced inside penetration_utils
    monkeypatch.setattr(
        "shared.ATA.orchestration.penetration_utils.log_operation", fake_log_operation
    )
    return logs


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_mock_coordinator_penetration_filter_resolution(
    sample_vtc, capture_penetration_logs
):
    """
    Verify build_penetration_filter_sets produces correctly suffixed filters:
      - base_penetration: LKG + sub_type EWAN -> ['general_population_ewan']
      - current_penetration: I1_I2_PP1 -> ['i1_ewan','i2_ewan','pp1_ewan'] (order may vary)
      - Enforcement excludes unsuffixed forms.
    """
    context = pen_utils.build_penetration_filter_sets(sample_vtc)
    base_filters = context["base_filters"]
    compare_filters = context["compare_filters"]

    base_lower = [token.lower() for token in base_filters]
    assert base_lower == ["general_population_ewan"], (
        f"Unexpected base_filters: {base_filters}"
    )

    compare_lower = {token.lower() for token in compare_filters}
    # Component-level suffixed tokens must be present; build_penetration_filter_sets may also emit a combined suffixed token
    for expected in ("i1_ewan", "i2_ewan", "pp1_ewan"):
        assert expected in compare_lower, (
            f"Missing {expected} in compare_filters {compare_filters}"
        )

    # Ensure unsuffixed tokens are absent
    forbidden = {"general_population", "i1", "i2", "pp1"}
    assert not any(token in compare_lower for token in forbidden), (
        f"Unsuffixed tokens found under enforcement: {compare_filters}"
    )

    # Logging verification
    built_logs = [
        l
        for l in capture_penetration_logs
        if l["message"] == "penetration_filters_built"
    ]
    assert built_logs, (
        f"Expected penetration_filters_built log entry; captured={capture_penetration_logs}"
    )
    details = built_logs[-1]["details"]
    assert details.get("sub_type") == "EWAN"
    assert details.get("subtype_strict_mode") is True


def test_mock_coordinator_dataframe_filtering(sample_vtc, synthetic_daily_df):
    """
    Apply filter_by_penetration() to synthetic daily_metrics using compare filters from
    subtype resolution. Confirm only suffixed tokens appear and normalization handles
    general_population + alias mapping.
    """
    context = pen_utils.build_penetration_filter_sets(sample_vtc)
    compare_filters = context["compare_filters"]

    filtered_df = pen_utils.filter_by_penetration(
        synthetic_daily_df, compare_filters, partner_normalized=None
    )

    assert not filtered_df.empty, "Expected some rows after filtering"
    observed_tokens = set(filtered_df["xconf_group"].str.lower().tolist())

    # Expect only suffixed tokens relevant to compare set (plus any rows that match normalization)
    # general_population_ewan may appear if included in compare filters indirectly (not part of combined current components)
    expected_subset = {"i1_ewan", "i2_ewan", "pp1_ewan"}
    # Because general_population_ewan row exists, confirm it is excluded (not part of compare components)
    assert expected_subset.issubset(observed_tokens), (
        f"Missing expected tokens. Observed={observed_tokens}"
    )
    assert "general_population_ewan" not in observed_tokens, (
        "general_population_ewan should not appear in compare filtering for current components only"
    )

    # Defensive underscore token should not appear (I1_internal) since subtype tail 'internal' is invalid
    assert "i1_internal" not in observed_tokens, (
        "Unexpected non-subtype underscore token leaked into filtered set"
    )


def test_mock_coordinator_general_population_suffix_from_alias(sample_vtc):
    """
    Explicitly validate base_filters produced from alias mapping LKG -> general_population_ewan.
    """
    ctx = pen_utils.build_penetration_filter_sets(sample_vtc)
    assert [token.lower() for token in ctx["base_filters"]] == ["general_population_ewan"], (
        f"Alias LKG did not map to expected suffixed general population: {ctx['base_filters']}"
    )
    assert ctx.get("sub_type_name") == "EWAN"


def test_mock_coordinator_enforcement_excludes_unsuffixed(sample_vtc):
    """
    Enforcement mode must exclude unsuffixed forms even if they appear in data.
    """
    ctx = pen_utils.build_penetration_filter_sets(sample_vtc)
    all_filters = ctx["base_filters"] + ctx["compare_filters"]
    assert not any(
        f in {"i1", "i2", "pp1", "general_population"} for f in all_filters
    ), f"Unsuffixed penetration tokens present under enforcement: {all_filters}"


# ---------------------------------------------------------------------------
# Full mock single-VTC workflow style test (Phase P7 extension)
# ---------------------------------------------------------------------------
def test_full_mock_workflow_single_vtc(sample_vtc, synthetic_daily_df):
    """
    Simulate a condensed workflow execution for a single VTC entry using existing
    penetration utilities and synthetic daily_metrics data.

    Steps:
      1. Resolve penetration filter sets (subtype enforcement).
      2. Apply compare cohort filters to synthetic DataFrame.
      3. Produce a lightweight metrics summary (row count + normalized tokens).
      4. Assert expected suffixed tokens are present and unsuffixed tokens excluded
         from the filter list (though they may appear in normalized DataFrame due to expansion rules).
      5. Validate no unexpected subtype leakage (e.g., fdx) into EWAN scenario.

    This does not invoke the full WorkflowCoordinator or decision engine; it
    serves as an integration bridge validating that the previously added mock
    components and subtype logic can produce coherent filtered data for a
    downstream metrics layer.
    """
    # 1. Resolve filters
    context = pen_utils.build_penetration_filter_sets(sample_vtc)
    base_filters = context["base_filters"]
    compare_filters = context["compare_filters"]

    # Sanity: enforcement mode should not include unsuffixed forms in filter lists
    assert all("_ewan" in f.lower() for f in base_filters), (
        f"Base filters not all suffixed: {base_filters}"
    )
    assert all("_ewan" in f.lower() for f in compare_filters if "i1_i2_pp1" not in f.lower()), (
        f"Compare filters contain unexpected unsuffixed entries: {compare_filters}"
    )

    # 2. Apply compare filters to synthetic daily_metrics
    filtered_df = pen_utils.filter_by_penetration(synthetic_daily_df, compare_filters)

    # 3. Build metrics summary
    normalized_tokens = sorted(
        {
            pen_utils.normalize_xconf_value(x)
            for x in filtered_df["xconf_group"].tolist()
        }
    )
    metrics_summary = {
        "row_count": len(filtered_df),
        "normalized_tokens": normalized_tokens,
        "base_filters": base_filters,
        "compare_filters": compare_filters,
    }

    # 4. Assertions
    # Expect at least i1_ewan and possibly pp1_ewan based on synthetic data; i2_ewan may be absent.
    assert "i1_ewan" in metrics_summary["normalized_tokens"], (
        f"'i1_ewan' missing from normalized tokens: {metrics_summary['normalized_tokens']}"
    )
    # Ensure no unintended subtype cross-contamination (e.g., '_fdx' tokens) for EWAN run.
    assert not any(
        tok.endswith("_fdx") for tok in metrics_summary["normalized_tokens"]
    ), (
        f"Unexpected FDX tokens present in EWAN workflow: {metrics_summary['normalized_tokens']}"
    )

    # Unsuffixed tokens may appear in normalized_tokens due to composite expansion;
    # confirm they are NOT present in the filter lists themselves (enforcement mode).
    unsuffixed_heads = {"i1", "i2", "pp1", "general_population"}
    assert not any(h in base_filters for h in unsuffixed_heads), (
        f"Unsuffixed heads leaked into base_filters: {base_filters}"
    )
    assert not any(h in compare_filters for h in unsuffixed_heads), (
        f"Unsuffixed heads leaked into compare_filters: {compare_filters}"
    )

    # 5. Lightweight invariants
    assert metrics_summary["row_count"] >= 1, (
        "Expected at least one matching suffixed row"
    )


# ---------------------------------------------------------------------------
# End of file
# ---------------------------------------------------------------------------
