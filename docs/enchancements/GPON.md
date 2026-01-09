# Implementation Plan: Tag-Qualified Penetration Tokens (GPON Support)

**Version:** 1.0
**Date:** 2025-01-06
**Feature:** Add support for `tag_name="GPON"` in VTC entries
**Approach:** Solution 1 - Tag-Qualified Penetration Tokens

---

## Executive Summary

This plan extends ATA's existing penetration mapping system to support tag-qualified tokens (e.g., `general_population_GPON`, `I1_GPON`) for GPON rollouts. The implementation follows the proven sub-type suffix pattern already used for EWAN/MAPT/POD/FDX, ensuring consistency with existing architecture.

**IMPORTANT:** Daily metrics store tag suffixes in UPPERCASE (e.g., `general_population_GPON`, not `general_population_gpon`).

### Key Benefits
- ✅ **Configuration-driven**: All mappings in `penetration_map.json`
- ✅ **Minimal code changes**: Extends existing patterns
- ✅ **Backward compatible**: No impact on existing features
- ✅ **Future-proof**: Easy to add more tag types (e.g., "sponsored", "fiber")

### Requirements
- **Backend Dependency**: Daily metrics must populate `xconf_group` with tag-qualified values using **UPPERCASE suffix** (e.g., `"general_population_GPON"`, `"I1_GPON"`) for GPON deployments
- **VTC Field**: `tag_name` must be populated with `"GPON"` for GPON rollout comparisons

---

## Architecture Overview

### Current VTC Structure
```json
{
    "run_id": "rdkb2025-09-07CGM4331COMComcast8.1p7s18.1p10s1DateWise",
    "base_penetration": "LKG",
    "current_penetration": "1",
    "tag_name": "organic",
    "sub_type_name": "Generic"
}
```

### Enhanced VTC Structure (GPON)
```json
{
    "run_id": "rdkb2025-09-07CGM4331COMComcast8.1p7s18.1p10s1DateWise_Tag_GPON",
    "base_penetration": "LKG",
    "current_penetration": "1",
    "tag_name": "GPON",  // NEW: Triggers tag qualification
    "sub_type_name": "Generic"
}
```

### Tag Qualification Flow (Dynamic, Like Sub-Types)

```
VTC Entry (tag_name="GPON")
    ↓
build_penetration_filter_sets()
    ↓ normalize_tag_type("GPON") → "GPON"
    ↓ normalize_penetration("LKG") → "general_population"
    ↓ build_tag_qualified_tokens(["general_population"], "GPON")
    ↓   Dynamically appends: "general_population" + "_GPON"
    ↓
Filters: ["general_population_GPON"]
    ↓
MongoDB Query: {xconf_group: {$in: ["general_population_GPON"]}}
    ↓
Results include tag metadata

Note: Tag qualification is dynamic - no pre-configured mappings needed
```

---

## Phase 1: Configuration Extension

### Task 1.1: Update `penetration_map.json`
**File:** `shared/ATA/configuration/mappings/penetration_map.json`

**Current Structure:**
```json
{
    "penetration_map": {
        "LKG": "general_population",
        "I1": "I1",
        "PP1": "PP1",
        ...
    },
    "sub_types": ["ewan", "mapt", "pod", "fdx"]
}
```

**Change Required:** Add ONE line

**New Structure:**
```json
{
    "penetration_map": {
        "PI30": "pi30",
        "ILKG": "internals_lkg",
        "I1": "I1",
        "I2": "I2",
        "PP1": "PP1",
        "PP2": "PP2",
        "PPLKG": "PPLKG",
        "EMP1": "EMP1",
        "EMP2": "EMP2",
        "LKG": "general_population",
        "EMPLKG": "EMPLKG",
        "ENTOS": "ENTOS",
        "LABTRIALS": "LabTrials",
        "TECHTRIALS": "TechTrials",
        "MARKETTRIALS": "MarketTrials",
        "general_population": "general_population"
    },
    "sub_types": ["ewan", "mapt", "pod", "fdx"],
    "tag_types": ["gpon"]  // NEW: Tag types array (only addition needed)
}
```

**Rationale:**
- Follows exact same pattern as sub_types - **NO additional mappings needed**
- Tag qualification happens dynamically in code (via `build_tag_qualified_tokens()`)
- Just like sub_types don't have "I1_EWAN" mappings, tags don't need "I1_GPON" mappings
- Simply adding `"tag_types": ["gpon"]` enables the feature
- Allows future extension (e.g., adding "fiber", "sponsored") by just adding to the array

---

## Phase 2: Penetration Utils Enhancement

### Task 2.1: Add Global Variables for Tag Types
**File:** `shared/ATA/orchestration/penetration_utils.py`
**Location:** After line 18

**Changes:**
```python
# Global variable to cache the penetration map
_PENETRATION_MAP: Optional[Dict[str, str]] = None
_SUB_TYPES: Optional[Set[str]] = None
_SUB_TYPE_CONFIG_AVAILABLE: Optional[bool] = None
_TAG_TYPES: Optional[Set[str]] = None  # NEW
_TAG_TYPE_CONFIG_AVAILABLE: Optional[bool] = None  # NEW

_SUBTYPE_MAX_TOKENS = 12
_UNRECOGNIZED_SUBTYPE_LOG: Set[str] = set()
_UNRECOGNIZED_TAGTYPE_LOG: Set[str] = set()  # NEW
_MISSING_CONFIG_LOGGED = False
```

### Task 2.2: Update `load_penetration_map()` Function
**File:** `shared/ATA/orchestration/penetration_utils.py`
**Location:** Line 40-111

**Changes:**
1. Add `_TAG_TYPES` and `_TAG_TYPE_CONFIG_AVAILABLE` to global declaration
2. Load `tag_types` from config
3. Compute uppercase tag type set
4. Update logger to include tag_types count
5. Handle exceptions for tag_types (same as sub_types)

**Code Snippet:**
```python
def load_penetration_map() -> Dict[str, str]:
    global _PENETRATION_MAP, _SUB_TYPES, _SUB_TYPE_CONFIG_AVAILABLE, _TAG_TYPES, _TAG_TYPE_CONFIG_AVAILABLE, _MISSING_CONFIG_LOGGED

    if _PENETRATION_MAP is None or _SUB_TYPES is None or _TAG_TYPES is None:
        # ... existing path setup ...

        try:
            with open(config_path, 'r') as f:
                config = json.load(f)
                penetration_map = config.get('penetration_map', {}) or {}
                sub_types = config.get('sub_types', []) or []
                tag_types = config.get('tag_types', []) or []  # NEW

                _PENETRATION_MAP = penetration_map

                # Existing sub_types processing...
                computed_sub_types = { ... }
                _SUB_TYPES = computed_sub_types
                _SUB_TYPE_CONFIG_AVAILABLE = bool(_SUB_TYPES)

                # NEW: Tag types processing
                computed_tag_types = {
                    str(token).strip().upper()
                    for token in tag_types
                    if isinstance(token, str) and token.strip()
                }
                _TAG_TYPES = computed_tag_types
                _TAG_TYPE_CONFIG_AVAILABLE = bool(_TAG_TYPES)

            logger.info(
                "Loaded penetration map",
                extra={
                    "entries": len(_PENETRATION_MAP),
                    "sub_types": len(_SUB_TYPES or set()),
                    "tag_types": len(_TAG_TYPES or set()),  # NEW
                },
            )

        except ...:
            # Update all exception handlers to reset _TAG_TYPES and _TAG_TYPE_CONFIG_AVAILABLE
            _TAG_TYPES = set()
            _TAG_TYPE_CONFIG_AVAILABLE = False
```

### Task 2.3: Add Tag Type Loading Functions
**File:** `shared/ATA/orchestration/penetration_utils.py`
**Location:** After line 143 (after `is_subtype_strict()`)

**New Functions:**
```python
def load_tag_types() -> Set[str]:
    """Return the configured penetration tag types as an uppercase set."""

    global _TAG_TYPES, _TAG_TYPE_CONFIG_AVAILABLE

    if _TAG_TYPES is None:
        load_penetration_map()

    if _TAG_TYPES:
        return _TAG_TYPES.copy()

    if _TAG_TYPE_CONFIG_AVAILABLE is None:
        load_penetration_map()

    return set()


def is_tag_type_config_available() -> bool:
    """Return True when configuration provides at least one tag type."""

    global _TAG_TYPE_CONFIG_AVAILABLE

    if _TAG_TYPE_CONFIG_AVAILABLE is None:
        load_penetration_map()

    return bool(_TAG_TYPE_CONFIG_AVAILABLE)
```

### Task 2.4: Add Tag Normalization Functions
**File:** `shared/ATA/orchestration/penetration_utils.py`
**Location:** After Task 2.3 functions

**New Functions:**
```python
def normalize_tag_type(raw: Optional[str]) -> Optional[str]:
    """Normalize a raw tag type token; returns None when not recognized.

    Args:
        raw: Raw tag type string (e.g., "gpon", "GPON", "Gpon")

    Returns:
        Normalized uppercase tag type (e.g., "GPON") or None if unrecognized

    Examples:
        >>> normalize_tag_type("gpon")
        "GPON"
        >>> normalize_tag_type("fiber")
        None  # Not in config
    """

    if raw is None:
        return None

    token = str(raw).strip()
    if not token:
        return None

    tag_types = load_tag_types()

    if not tag_types:
        return None

    token_upper = token.upper()

    if token_upper not in tag_types:
        # Log unrecognized tag types (once per unique token)
        if token_upper not in _UNRECOGNIZED_TAGTYPE_LOG:
            _UNRECOGNIZED_TAGTYPE_LOG.add(token_upper)
            logger.info(
                f"Unrecognized tag_type: '{token}' (normalized: '{token_upper}'). "
                f"Allowed values: {sorted(tag_types)}"
            )
        return None

    return token_upper


def is_tag_qualified_token(token: Optional[str]) -> bool:
    """Return True when token is suffixed with a known tag type.

    Args:
        token: Token to check (e.g., "general_population_gpon")

    Returns:
        True if token has valid tag suffix, False otherwise

    Examples:
        >>> is_tag_qualified_token("general_population_gpon")
        True
        >>> is_tag_qualified_token("I1_gpon")
        True
        >>> is_tag_qualified_token("general_population")
        False
    """

    if not token:
        return False

    token_str = str(token).strip()
    if "_" not in token_str:
        return False

    base, _, suffix = token_str.rpartition("_")
    if not base or not suffix:
        return False

    normalized_suffix = normalize_tag_type(suffix)
    return normalized_suffix is not None


def build_tag_qualified_tokens(components: Iterable[str], tag: str) -> List[str]:
    """Return tag-suffixed tokens for each normalized component using the given tag.

    Args:
        components: List of normalized penetration components (e.g., ["I1", "PP1"])
        tag: Tag type to apply (e.g., "GPON")

    Returns:
        List of tag-qualified tokens with UPPERCASE suffix (e.g., ["I1_GPON", "PP1_GPON"])

    Examples:
        >>> build_tag_qualified_tokens(["I1", "PP1"], "GPON")
        ["I1_GPON", "PP1_GPON"]
        >>> build_tag_qualified_tokens(["general_population"], "GPON")
        ["general_population_GPON"]

    Note:
        Tag suffixes use UPPERCASE to match daily_metrics storage format.
        This differs from sub_types which use lowercase (e.g., "I1_ewan").
    """

    tag_normalized = normalize_tag_type(tag)
    if not tag_normalized:
        # If tag not recognized, return components as-is (no qualification)
        return _dedupe_preserve_order(components)

    suffixed: List[str] = []
    for component in components or []:
        component_token = _ensure_component_token(component)
        if not component_token:
            continue
        # Tag suffix is UPPERCASE to match daily_metrics format
        canonical = f"{component_token}_{tag_normalized}"
        suffixed.append(canonical)

    return _dedupe_preserve_order(suffixed)
```

### Task 2.5: Extend `build_penetration_filter_sets()`
**File:** `shared/ATA/orchestration/penetration_utils.py`
**Location:** Line 611-791

**Changes:**
```python
def build_penetration_filter_sets(
    vtc_entry: Optional[Dict[str, Any]],
    strategy_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, List[str]]:
    """Return penetration filter lists for base and compare contexts."""

    vtc_entry = vtc_entry or {}

    base_penetration = vtc_entry.get("base_penetration")
    current_penetration = vtc_entry.get("current_penetration")
    comparison_type = vtc_entry.get("comparison_type")

    # NEW: Extract and normalize tag_name
    tag_name = normalize_tag_type(vtc_entry.get("tag_name"))
    tag_active = bool(tag_name)

    # Existing sub_type logic
    normalized_sub_type = normalize_sub_type(vtc_entry.get("sub_type_name")) if isinstance(vtc_entry, dict) else None
    sub_type_active = bool(normalized_sub_type)

    # Store normalized values in VTC entry for downstream use
    if tag_active:
        vtc_entry["_normalized_tag_type"] = tag_name
    if sub_type_active:
        vtc_entry["_normalized_sub_type"] = normalized_sub_type

    # ... [Keep existing effective_base determination logic] ...
    effective_base = determine_effective_base_penetration(
        base_penetration,
        current_penetration,
        comparison_type,
    )

    # Build base filters (without suffix first)
    base_filters_unsuffixed = normalize_penetration_values(effective_base) if effective_base else []

    # NEW: Apply tag qualification if tag is active (takes precedence over sub_type)
    if tag_active and effective_base:
        base_filters = build_tag_qualified_tokens(base_filters_unsuffixed, tag_name)
    elif sub_type_active and effective_base:
        base_filters = normalize_with_sub_type(effective_base, normalized_sub_type)
    else:
        base_filters = base_filters_unsuffixed

    # ... [Keep existing compare filter logic with same tag qualification] ...
    compare_filters = base_filters  # Default
    compare_filters_unsuffixed = base_filters_unsuffixed

    gate_wise_active = _is_gate_wise_context(comparison_type)
    # ... [existing gate wise logic] ...

    if not gate_wise_active:
        effective_compare = current_penetration or effective_base
        if effective_compare:
            compare_filters_candidate_unsuff = normalize_penetration_values(effective_compare)

            # NEW: Apply tag qualification to compare filters
            if tag_active:
                compare_filters_candidate = build_tag_qualified_tokens(compare_filters_candidate_unsuff, tag_name)
            elif sub_type_active:
                compare_filters_candidate = normalize_with_sub_type(effective_compare, normalized_sub_type)
            else:
                compare_filters_candidate = compare_filters_candidate_unsuff

            if compare_filters_candidate:
                compare_filters = compare_filters_candidate
                compare_filters_unsuffixed = compare_filters_candidate_unsuff
            else:
                compare_filters = [str(effective_compare).strip()]
                compare_filters_unsuffixed = compare_filters
        else:
            compare_filters = base_filters
            compare_filters_unsuffixed = base_filters_unsuffixed
    else:
        effective_compare = effective_base

    # ... [Keep existing component filter building] ...

    run_id = vtc_entry.get("run_id") if isinstance(vtc_entry, dict) else None

    # Apply token limits (reuse existing _apply_subtype_token_limit for both)
    base_filters, base_truncated, base_original_count = _apply_subtype_token_limit(
        base_filters,
        tag_name if tag_active else normalized_sub_type,  # Use tag or sub_type
        run_id,
        "base",
    )
    compare_filters, compare_truncated, compare_original_count = _apply_subtype_token_limit(
        compare_filters,
        tag_name if tag_active else normalized_sub_type,
        run_id,
        "compare",
    )

    # Store resolved penetrations in VTC entry
    if isinstance(vtc_entry, dict):
        vtc_entry["_resolved_base_penetrations"] = list(base_filters)
        vtc_entry["_resolved_compare_penetrations"] = list(compare_filters)
        vtc_entry["_penetration_sub_type_active"] = sub_type_active
        vtc_entry["_penetration_tag_active"] = tag_active  # NEW
        if normalized_sub_type:
            vtc_entry["_penetration_sub_type"] = normalized_sub_type
        if tag_name:
            vtc_entry["_penetration_tag_type"] = tag_name  # NEW

    # NEW: Log tag context when active
    if tag_active:
        tag_token_union = _dedupe_preserve_order(list(base_filters) + list(compare_filters))
        log_operation(
            "PENETRATION_TAG_QUALIFICATION",
            details={
                "run_id": run_id,
                "tag_name": tag_name,
                "tag_active": True,
                "base_penetration_raw": base_penetration,
                "current_penetration_raw": current_penetration,
                "effective_base": effective_base,
                "effective_compare": effective_compare,
                "base_filters": list(base_filters),
                "compare_filters": list(compare_filters),
                "tokens": tag_token_union,
                "token_count": len(tag_token_union),
                "tokens_truncated": base_truncated or compare_truncated,
                "tag_config_available": is_tag_type_config_available(),
            },
            status="info",
        )

    # Keep existing sub_type logging
    if sub_type_active:
        # ... [existing sub_type logging] ...
        pass

    return {
        "base_filters": base_filters,
        "compare_filters": compare_filters,
        "effective_base_penetration": effective_base,
        "effective_compare_penetration": effective_compare,
        "sub_type_name": normalized_sub_type,
        "sub_type_active": sub_type_active,
        "tag_name": tag_name,  # NEW
        "tag_active": tag_active,  # NEW
        "base_filters_unsuffixed": base_filters_unsuffixed,
        "compare_filters_unsuffixed": compare_filters_unsuffixed,
        # ... [Keep all existing return fields] ...
    }
```

**Key Logic:**
- Tag qualification takes precedence over sub_type qualification
- If both `tag_name="GPON"` and `sub_type_name="EWAN"` are present, tag wins
- Logs `PENETRATION_TAG_QUALIFICATION` for observability
- Reuses existing `_apply_subtype_token_limit()` for tag tokens

---

## Phase 3: Coordinator Integration

### Task 3.1: Update Speed Test Coordinator
**File:** `shared/ATA/orchestration/coordinators/speed_test_workflow_coordinator.py`
**Location:** `_resolve_penetration_filters()` method

**Changes:**
```python
def _resolve_penetration_filters(self, vtc_entry: Dict[str, Any]) -> Tuple[Any, Dict[str, Any]]:
    """Resolve penetration filters from VTC entry."""

    filter_sets = build_penetration_filter_sets(vtc_entry)

    # Extract tag information (NEW)
    tag_name = filter_sets.get("tag_name")
    tag_active = filter_sets.get("tag_active", False)

    # Existing sub_type extraction
    sub_type_name = filter_sets.get("sub_type_name")
    sub_type_active = filter_sets.get("sub_type_active", False)

    # Build pipeline filters
    pipeline_filters = {
        "base_filters": filter_sets.get("base_filters", []),
        "compare_filters": filter_sets.get("compare_filters", []),
        "penetration_sub_type": sub_type_name,
        "penetration_sub_type_active": sub_type_active,
        "penetration_tag_type": tag_name,  # NEW
        "penetration_tag_active": tag_active,  # NEW
    }

    # ... [Rest of existing logic] ...

    return penetration_context, metadata
```

### Task 3.2: Update Additional Coordinators
**Files to modify:**
- `crashes_workflow_coordinator.py`
- `web_config_workflow_coordinator.py`
- `all_issues_error_compare_workflow_coordinator.py`
- `subprocess_workflow_coordinator.py`
- `app_errors_workflow_coordinator.py`
- `cir_workflow_coordinator.py`
- `relay_workflow_coordinator.py`
- `pod_offline_workflow_coordinator.py`
- `aamp_error_workflow_coordinator.py`
- `storm_ready_workflow_coordinator.py`
- `post_tune_success_rate_workflow_coordinator.py`
- `tune_latency_time_workflow_coordinator.py`
- `tune_metrics_success_rate_workflow_coordinator.py`
- `xfinitywifi_tonnage_workflow_coordinator.py`

**Pattern to apply:**
Each coordinator's `_resolve_penetration_filters()` or equivalent method needs:
1. Extract `tag_name` and `tag_active` from filter_sets
2. Add to `pipeline_filters` dictionary
3. Pass to metrics calculator via `pipeline_params`

---

## Phase 4: Result Schema Enhancement

### Task 4.1: Update `ata_result_schema.py`
**File:** `shared/ATA/ata_result_schema.py`
**Location:** Result document creation

**Changes:**
Add tag metadata to result documents:
```python
result_document = {
    "run_id": vtc_entry.get("run_id"),
    "tag_name": vtc_entry.get("tag_name"),  # NEW
    "tag_qualified": bool(vtc_entry.get("_normalized_tag_type")),  # NEW
    "base_penetration": vtc_entry.get("base_penetration"),
    "current_penetration": vtc_entry.get("current_penetration"),
    "sub_type_name": vtc_entry.get("sub_type_name"),
    # ... [existing fields] ...
}
```

**Validation:**
- `tag_name` is optional string
- `tag_qualified` is boolean (True if tag was applied)

---

## Phase 5: Testing

### Task 5.1: Create Unit Tests
**File:** `tests/unit/test_penetration_tag_qualification.py` (NEW)

**Test Cases:**
```python
def test_load_tag_types():
    """Verify GPON loads from config"""
    tag_types = load_tag_types()
    assert "GPON" in tag_types

def test_normalize_tag_type_uppercase():
    """Test normalization to uppercase"""
    assert normalize_tag_type("gpon") == "GPON"
    assert normalize_tag_type("GPON") == "GPON"
    assert normalize_tag_type("Gpon") == "GPON"

def test_normalize_tag_type_unrecognized():
    """Test unrecognized tag returns None"""
    assert normalize_tag_type("fiber") is None
    assert normalize_tag_type("sponsored") is None

def test_is_tag_qualified_token():
    """Test tag-qualified token detection"""
    assert is_tag_qualified_token("general_population_GPON") is True
    assert is_tag_qualified_token("I1_GPON") is True
    assert is_tag_qualified_token("general_population") is False
    assert is_tag_qualified_token("i1_ewan") is False  # sub_type, not tag

def test_build_tag_qualified_tokens():
    """Test building tag-qualified tokens with UPPERCASE suffix"""
    result = build_tag_qualified_tokens(["I1", "PP1"], "GPON")
    assert result == ["I1_GPON", "PP1_GPON"]

    result = build_tag_qualified_tokens(["general_population"], "GPON")
    assert result == ["general_population_GPON"]

def test_build_penetration_filter_sets_with_gpon():
    """Full integration test with GPON VTC"""
    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "1",
        "tag_name": "GPON",
        "sub_type_name": "Generic"
    }

    filter_sets = build_penetration_filter_sets(vtc_entry)

    assert filter_sets["tag_name"] == "GPON"
    assert filter_sets["tag_active"] is True
    assert "general_population_GPON" in filter_sets["base_filters"]
    assert "general_population_GPON" in filter_sets["compare_filters"]

def test_tag_precedence_over_subtype():
    """Tag qualification should take precedence over sub_type"""
    vtc_entry = {
        "base_penetration": "I1",
        "tag_name": "GPON",
        "sub_type_name": "EWAN"  # Should be ignored
    }

    filter_sets = build_penetration_filter_sets(vtc_entry)

    assert filter_sets["tag_active"] is True
    assert filter_sets["sub_type_active"] is True
    assert "I1_GPON" in filter_sets["base_filters"]  # Tag wins (UPPERCASE suffix)
    assert "i1_ewan" not in filter_sets["base_filters"]
```

### Task 5.2: Create Integration Test Data
**Directory:** `tests/test_data/speed_test/`

**File: `vtc/vtc_gpon.json`**
```json
{
    "_id": "gpon_test_vtc_001",
    "run_id": "rdkb2025-10-30CGA4332COMComcast8.1p8s28.2p5s1DateWise_Tag_GPON",
    "base_penetration": "LKG",
    "base_total_device_count": 771102,
    "base_version": "CGA4332COM_8.1p8s2_PROD_sey",
    "base_version_date": "2025-10-30",
    "compare_date": "2025-10-30",
    "compare_total_device_count": 42799,
    "compare_version": "CGA4332COM_8.2p5s1_PROD_sey",
    "compare_version_date": "2025-10-30",
    "comparison_type": "Date Wise Comparison",
    "current_penetration": "5",
    "device_name": "TCH CBRV2",
    "device_type": "CGA4332COM",
    "group_name": "5",
    "partner": "Comcast",
    "platform": "rdkb",
    "release_type": "post",
    "tag_name": "GPON",
    "sub_type_name": "Generic"
}
```

**File: `daily_metrics/daily_metrics_gpon_2025-10-30.json`**
```json
{
    "feature": "speed_test",
    "metrics_date": "2025-10-30T00:00:00",
    "xconf_group": "general_population_GPON",
    "attributes": {
        "partner": "comcast",
        "imageName": "CGA4332COM_8.2p5s1_PROD_sey",
        "model": "CGA4332COM",
        "version": "8.2p5s1"
    },
    "parameters": {
        ">=100Mbps": {
            "metrics": {
                "device_reported": 15000,
                "total_reported": 42799
            }
        }
    }
}
```

**Test Execution:**
```bash
python tests/test_runner.py --feature speed_test --test-case gpon
```

### Task 5.3: Manual Validation Checklist

Run manual tests to verify:

- [ ] **Config Loading**
  - `load_tag_types()` returns `{"GPON"}`
  - `is_tag_type_config_available()` returns `True`

- [ ] **Tag Normalization**
  - `normalize_tag_type("GPON")` → `"GPON"`
  - `normalize_tag_type("gpon")` → `"GPON"`
  - `normalize_tag_type("Gpon")` → `"GPON"`
  - `normalize_tag_type("fiber")` → `None` (logs warning)

- [ ] **Token Qualification**
  - `is_tag_qualified_token("general_population_GPON")` → `True`
  - `is_tag_qualified_token("I1_GPON")` → `True`
  - `is_tag_qualified_token("general_population")` → `False`

- [ ] **Filter Building**
  - VTC with `tag_name="GPON"` + `base_penetration="LKG"` → filters: `["general_population_GPON"]`
  - VTC with `tag_name="GPON"` + `current_penetration="1"` → filters: `["general_population_GPON"]`

- [ ] **Logging Validation**
  - Search logs for `PENETRATION_TAG_QUALIFICATION` entries
  - Verify `tag_name`, `tag_active`, `base_filters`, `compare_filters` are logged

- [ ] **Result Validation**
  - Results include `tag_name` field
  - Results include `tag_qualified: true` when tag applied

- [ ] **Backward Compatibility**
  - VTCs without `tag_name` work as before
  - VTCs with `tag_name="organic"` work as before
  - Existing features unaffected

---

## Phase 6: Documentation

### Task 6.1: Update AGENTS.md
**File:** `AGENTS.md`
**Location:** After line 58 (Penetration Strict Sub-type Mode section)

**Add:**
```markdown
## Penetration Tag Qualification (GPON Support)

ATA supports tag-qualified penetrations for special deployment contexts (e.g., GPON rollouts):

- **Configuration**: `tag_types: ["gpon"]` in `shared/ATA/configuration/mappings/penetration_map.json`
- **VTC Field**: `tag_name` (e.g., `"GPON"`) triggers tag qualification
- **Normalization**: Uppercase (e.g., `"gpon"` → `"GPON"`)
- **Token Format**: `<penetration>_<TAG>` with **UPPERCASE suffix** (e.g., `general_population_GPON`, `I1_GPON`)
- **Precedence**: Tag qualification takes precedence over sub-type qualification
- **Helpers**: `shared/ATA/orchestration/penetration_utils.py`
  - `normalize_tag_type()` - Normalize tag to uppercase
  - `is_tag_qualified_token()` - Check if token has tag suffix
  - `build_tag_qualified_tokens()` - Build tag-qualified tokens with UPPERCASE suffix
  - `build_penetration_filter_sets()` - Returns tag context
- **Daily Metrics**: Must store tag-qualified values with UPPERCASE suffix in `xconf_group` field
- **Results**: Include `tag_name` and `tag_qualified` metadata fields

### Example VTC with GPON Tag

```json
{
    "run_id": "rdkb2025-09-07_Tag_GPON",
    "base_penetration": "LKG",
    "current_penetration": "1",
    "tag_name": "GPON",
    "sub_type_name": "Generic"
}
```

This produces filters: `["general_population_GPON"]` for querying daily_metrics (UPPERCASE suffix).
```

### Task 6.2: Update CLAUDE.md
**File:** `CLAUDE.md`
**Location:** After Penetration Sub-Types section (around line 50-80)

**Add:**
```markdown
### Tag Qualification (GPON and Special Rollouts)

Similar to sub-types, ATA supports tag-qualified penetrations for deployment-specific analysis:

**Configuration:**
- File: `shared/ATA/configuration/mappings/penetration_map.json`
- Array: `"tag_types": ["gpon"]`
- Mappings: `"LKG_GPON": "general_population_gpon"`, etc.

**VTC Field:**
- `tag_name`: String field indicating deployment type (e.g., `"GPON"`)
- Normalized to uppercase: `"gpon"` → `"GPON"`

**Token Format:**
- Pattern: `<penetration>_<TAG>` with **UPPERCASE suffix**
- Examples: `general_population_GPON`, `I1_GPON`, `PP1_GPON`
- **Important**: Unlike sub_types (which use lowercase like `i1_ewan`), tag suffixes are UPPERCASE to match daily_metrics storage

**Use Case:**
- Separate GPON rollout analysis from standard deployments
- Compare GPON versions at specific penetration levels
- Track GPON-specific metrics independently

**Precedence Rules:**
- If both `tag_name` and `sub_type_name` are present, tag takes precedence
- Example: `tag_name="GPON"` + `sub_type_name="EWAN"` → uses GPON qualification

**Backend Requirement:**
- Daily metrics must populate `xconf_group` with tag-qualified values using **UPPERCASE suffix**
- Example: Devices in GPON rollout → `xconf_group: "general_population_GPON"`
- Example: I1 penetration GPON → `xconf_group: "I1_GPON"`

**Result Schema:**
- `tag_name`: String (e.g., `"GPON"`)
- `tag_qualified`: Boolean (True when tag applied)
```

### Task 6.3: Create Implementation Summary
**File:** `IMPLEMENTATION_SUMMARY_GPON.md` (NEW)

Document:
- What was changed
- Files modified
- Configuration added
- Testing performed
- Backend requirements
- Rollback procedure

---

## Rollback Plan

If issues arise during deployment:

### Step 1: Revert Configuration
```bash
git checkout HEAD -- shared/ATA/configuration/mappings/penetration_map.json
```

Removes `tag_types` array and tag-qualified mappings.

### Step 2: Comment Out Tag Functions
In `shared/ATA/orchestration/penetration_utils.py`:

```python
# Comment out these functions:
# def load_tag_types() -> Set[str]:
#     ...

# def normalize_tag_type(raw: Optional[str]) -> Optional[str]:
#     ...

# def is_tag_qualified_token(token: Optional[str]) -> bool:
#     ...

# def build_tag_qualified_tokens(components: Iterable[str], tag: str) -> List[str]:
#     ...
```

### Step 3: Revert `build_penetration_filter_sets()`
Remove tag qualification logic from the function, keeping only sub_type logic.

### Step 4: Revert Coordinator Changes
Remove `penetration_tag_type` and `penetration_tag_active` from pipeline_filters dictionaries.

### Step 5: Verify
Run unit tests to ensure system returns to pre-GPON behavior:
```bash
pytest tests/unit/test_penetration_*.py -v
```

### Impact of Rollback
- VTCs with `tag_name="GPON"` will process but ignore the tag field
- No filtering applied based on tag (reverts to standard penetration filtering)
- Results won't include tag metadata
- No impact on existing features or standard VTCs

---

## Success Criteria

Implementation is successful when:

✅ **Configuration**
- `penetration_map.json` contains `tag_types: ["gpon"]`
- Tag-qualified mappings present (e.g., `LKG_GPON → general_population_gpon`)

✅ **Functionality**
- VTC with `tag_name="GPON"` produces filters: `["general_population_gpon"]`
- MongoDB queries filter by tag-qualified xconf_group values
- Tag qualification takes precedence over sub_type

✅ **Logging**
- `PENETRATION_TAG_QUALIFICATION` entries appear in logs
- Contains: `tag_name`, `tag_active`, `base_filters`, `compare_filters`

✅ **Results**
- Include `tag_name` field
- Include `tag_qualified: true` when tag applied

✅ **Testing**
- All unit tests pass
- Integration test with GPON VTC produces valid results
- Existing features unaffected (backward compatible)

✅ **Documentation**
- AGENTS.md updated with tag qualification section
- CLAUDE.md updated with GPON use case
- Implementation summary created

---

## Estimated Timeline

| Phase | Tasks | Time | Dependencies |
|-------|-------|------|--------------|
| **Phase 1: Configuration** | Update penetration_map.json | 1 hour | None |
| **Phase 2: Utils Enhancement** | Add tag functions to penetration_utils.py | 4 hours | Phase 1 |
| **Phase 3: Coordinators** | Update all coordinators | 3 hours | Phase 2 |
| **Phase 4: Schema** | Update ata_result_schema.py | 1 hour | Phase 2 |
| **Phase 5: Testing** | Unit tests + integration tests | 4 hours | Phases 2-4 |
| **Phase 6: Documentation** | Update docs | 2 hours | Phase 5 |

**Total:** ~15 hours (2 work days)

---

## Backend Dependencies

### Required Daily Metrics Changes

The backend data ingestion pipeline must:

1. **Populate `xconf_group` with tag-qualified values using UPPERCASE suffix**
   - For GPON deployments: `xconf_group = "general_population_GPON"` (or `"I1_GPON"`, `"PP1_GPON"`, etc.)
   - For standard deployments: `xconf_group = "general_population"` (unchanged)
   - **Critical**: Tag suffix must be UPPERCASE to match ATA filter expectations

2. **Maintain Tag Context**
   - Associate each telemetry record with deployment tag
   - Apply tag suffix during data normalization

3. **Migration (if retroactive analysis needed)**
   - Backfill historical GPON records with tag-qualified xconf_group values
   - Update existing GPON data to include tag suffix

### Daily Metrics Schema Example

```json
{
    "feature": "speed_test",
    "metrics_date": "2025-10-30T00:00:00",
    "xconf_group": "general_population_GPON",  // Tag-qualified with UPPERCASE suffix
    "attributes": {
        "partner": "comcast",
        "imageName": "CGA4332COM_8.2p5s1_PROD_sey",
        "model": "CGA4332COM"
    },
    "parameters": {
        ">=100Mbps": {
            "metrics": {
                "device_reported": 15000,
                "total_reported": 42799
            }
        }
    }
}
```

---

## Future Extensibility

This implementation supports easy addition of more tag types:

### Adding "FIBER" Tag

1. **Update Config (One Line Change):**
   ```json
   {
       "tag_types": ["gpon", "fiber"]  // Just add "fiber" to array
   }
   ```

2. **No Code Changes Required**
   - `normalize_tag_type("fiber")` → `"FIBER"`
   - `build_tag_qualified_tokens(["I1"], "FIBER")` → `["I1_FIBER"]` (UPPERCASE suffix)
   - Tag qualification happens automatically

3. **Backend Update:**
   - Populate `xconf_group = "general_population_FIBER"` for FIBER deployments (UPPERCASE suffix)

### Adding "SPONSORED" Tag

Same pattern - just add `"sponsored"` to `tag_types` array. No additional mappings or code changes needed.

---

## Notes

- **No Performance Impact**: Uses existing `normalize_penetration()` and `filter_by_penetration()` infrastructure
- **Configuration-Driven**: All tag types in JSON config, no hardcoded strings
- **Precedence**: Tag > Sub-type > Standard (if multiple qualifications present)
- **Backward Compatible**: VTCs without `tag_name` work unchanged
- **Logging**: All tag operations logged for observability
- **Token Limit**: Tag tokens subject to same 12-token limit as sub-types
- **UPPERCASE Suffix**: Tag suffixes use UPPERCASE (e.g., `I1_GPON`) to match daily_metrics format, unlike sub_types which use lowercase (e.g., `i1_ewan`)
- **Dynamic Qualification**: Like sub_types, tag qualification happens in code - NO additional mappings needed in penetration_map.json

---

## Questions & Answers

### Q: Can a VTC have both tag and sub_type?
**A:** Yes, but tag takes precedence. If `tag_name="GPON"` and `sub_type_name="EWAN"`, the system uses GPON qualification.

### Q: What if tag_name is unrecognized?
**A:** System logs warning and falls back to sub_type (if present) or standard penetration filtering.

### Q: Do we need to update all coordinators?
**A:** Yes, but changes are minimal (add 2 fields to pipeline_filters). Most coordinators follow the same pattern.

### Q: What about historical data?
**A:** Historical GPON data must be backfilled with tag-qualified `xconf_group` values if retroactive analysis is needed.

### Q: Can we mix GPON and non-GPON in same analysis?
**A:** No. Each VTC is independent. To compare GPON vs non-GPON, create two separate VTC entries.

---

## Approval & Sign-Off

| Role | Name | Date | Signature |
|------|------|------|-----------|
| **Developer** | | | |
| **Tech Lead** | | | |
| **QA** | | | |

---

## Appendix: File Change Summary

### Files to Modify

1. `shared/ATA/configuration/mappings/penetration_map.json` - Add tag_types + mappings
2. `shared/ATA/orchestration/penetration_utils.py` - Add tag functions
3. `shared/ATA/orchestration/coordinators/*.py` - Update pipeline_filters (14 files)
4. `shared/ATA/ata_result_schema.py` - Add tag metadata
5. `AGENTS.md` - Add tag documentation
6. `CLAUDE.md` - Add tag use case

### Files to Create

1. `tests/unit/test_penetration_tag_qualification.py` - Unit tests
2. `tests/test_data/speed_test/vtc/vtc_gpon.json` - Test VTC
3. `tests/test_data/speed_test/daily_metrics/daily_metrics_gpon_2025-10-30.json` - Test data
4. `IMPLEMENTATION_SUMMARY_GPON.md` - Summary document

**Total:** 6 modified, 4 created = 10 files

---

**End of Implementation Plan**
