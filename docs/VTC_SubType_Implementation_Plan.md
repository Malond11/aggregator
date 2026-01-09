# VTC Sub-Type Implementation Plan
## Adding Penetration Sub-Type Support from VTC Entries

**Document Version**: 1.0
**Date**: 2025-10-29
**Status**: Planning - Awaiting Approval

---

## Executive Summary

This document presents **two robust implementation options** for integrating VTC `sub_type_name` field into the ATA penetration handling system. When a VTC entry contains a `sub_type_name` (e.g., "POD", "EWAN", "MAPT", "FDX"), that suffix must be appended to penetration values when querying daily_metrics.

### Key Requirements
- ✅ Append sub-type suffix to penetration when present in VTC
- ✅ Query daily_metrics using suffixed penetrations (e.g., `general_population_POD`)
- ✅ Handle combined penetrations (e.g., `I1_I2_PP1` → `I1_POD`, `I2_POD`, `PP1_POD`)
- ✅ Maintain backward compatibility (VTCs without sub_type_name work as before)
- ✅ Efficient querying without significantly increasing DataFrame size
- ✅ Case-insensitive handling (VTC: "POD" → query: "pod")

### Example Scenarios

#### Scenario 1: Simple Penetration with Sub-Type
```json
// VTC Entry
{
  "base_penetration": "LKG",
  "current_penetration": "10",
  "sub_type_name": "POD"
}

// Expected daily_metrics query
{
  "xconf_group": {"$in": ["general_population_pod", "general_population_pod"]}
}
```

#### Scenario 2: Combined Penetration with Sub-Type
```json
// VTC Entry
{
  "base_penetration": "I1_I2_PP1",
  "current_penetration": "I1_I2_PP1",
  "sub_type_name": "EWAN"
}

// Expected daily_metrics query
{
  "xconf_group": {"$in": ["i1_ewan", "i2_ewan", "pp1_ewan"]}
}
```

#### Scenario 3: No Sub-Type (Backward Compatible)
```json
// VTC Entry
{
  "base_penetration": "LKG",
  "current_penetration": "10"
  // No sub_type_name field
}

// Expected daily_metrics query (unchanged)
{
  "xconf_group": {"$in": ["general_population", "general_population"]}
}
```

---

## Current Architecture Analysis

### VTC → Daily Metrics Flow

```
┌─────────────────────────────────────────────────────────────┐
│ 1. VTC Entry Fetching                                       │
│    data_fetcher.fetch_vtc_entries()                         │
│    - Queries version_to_compare collection                  │
│    - Returns list of VTC documents                          │
└────────────────────┬────────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────────┐
│ 2. VTC Processing Loop                                      │
│    workflow_coordinator.process_vtc_entries()               │
│    - Parallel processing (8 workers)                        │
│    - Calls _process_single_vtc_entry() per VTC             │
└────────────────────┬────────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────────┐
│ 3. Context Preparation                                      │
│    workflow_coordinator._prepare_initial_context()          │
│    - Extracts: base_penetration, current_penetration        │
│    - Normalizes using normalize_penetration()               │
│    - Sets xconf_group for filtering                         │
└────────────────────┬────────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────────┐
│ 4. Query Construction                                       │
│    data_fetcher.fetch_daily_metrics_bulk()                  │
│    - Builds base_query with xconf_group filter              │
│    - Handles single/combined penetrations                   │
│    - Applies normalize_penetration_components()             │
└────────────────────┬────────────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────────────┐
│ 5. DocumentDB Query Execution                               │
│    collection.find({"xconf_group": {"$in": [...]}})        │
│    - Returns documents matching penetration filter          │
└─────────────────────────────────────────────────────────────┘
```

### Current Penetration Normalization

**Function**: `penetration_utils.normalize_penetration(penetration: str) -> str`

**Current Logic**:
1. Empty check → return as-is
2. Numeric check → return `"general_population"`
3. Lookup in `penetration_map` → return mapped value
4. Fallback → return `penetration.lower()`

**Example**:
- `"LKG"` → `"general_population"`
- `"I1"` → `"i1"`
- `"25"` → `"general_population"`

---

## Option 1: Early Suffix Injection (VTC Processing Layer)

### Architecture

**Injection Point**: `workflow_coordinator._prepare_initial_context()` (immediately after extracting penetration from VTC)

**Strategy**: Append sub-type suffix to penetration strings **before** normalization, allowing existing infrastructure to handle the rest.

### Implementation Flow

```
┌──────────────────────────────────────────────────────────────┐
│ VTC Entry                                                     │
│ {                                                             │
│   "base_penetration": "LKG",                                 │
│   "current_penetration": "10",                               │
│   "sub_type_name": "POD"                                     │
│ }                                                             │
└────────────────────┬─────────────────────────────────────────┘
                     │
                     ▼
┌──────────────────────────────────────────────────────────────┐
│ Step 1: Extract Penetrations (lines ~402-414)                │
│                                                               │
│ base_penetration = vtc.get('base_penetration')  # "LKG"     │
│ current_penetration = vtc.get('current_penetration')  # "10"│
│ sub_type_name = vtc.get('sub_type_name')  # "POD"           │
└────────────────────┬─────────────────────────────────────────┘
                     │
                     ▼
┌──────────────────────────────────────────────────────────────┐
│ Step 2: Append Suffix (NEW CODE)                            │
│                                                               │
│ if sub_type_name:                                            │
│   suffix = sub_type_name.lower()  # "pod"                   │
│   base_penetration = f"{base_penetration}_{suffix}"         │
│       # "LKG_pod"                                            │
│   current_penetration = f"{current_penetration}_{suffix}"   │
│       # "10_pod"                                             │
└────────────────────┬─────────────────────────────────────────┘
                     │
                     ▼
┌──────────────────────────────────────────────────────────────┐
│ Step 3: Normalize (EXISTING)                                │
│                                                               │
│ group = normalize_penetration(base_penetration)             │
│   # "LKG_pod" → "general_population_pod"                    │
│                                                               │
│ normalized_current = normalize_penetration(current_penetration)│
│   # "10_pod" → "general_population_pod"                     │
└────────────────────┬─────────────────────────────────────────┘
                     │
                     ▼
┌──────────────────────────────────────────────────────────────┐
│ Step 4: Query Construction (EXISTING)                       │
│                                                               │
│ base_query["xconf_group"] = {"$in": [                       │
│   "general_population_pod",                                  │
│   "general_population_pod"                                   │
│ ]}                                                            │
└──────────────────────────────────────────────────────────────┘
```

### Code Changes

#### File 1: `penetration_map.json`
**Location**: `shared/ATA/configuration/mappings/penetration_map.json`

**Change**: Add missing `sub_types` array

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
    "LABTRIALS": "LabTrials",
    "TECHTRIALS": "TechTrials",
    "MARKETTRIALS": "MarketTrials",
    "general_population": "general_population"
  },
  "sub_types": ["ewan", "mapt", "pod", "fdx"]
}
```

#### File 2: `penetration_utils.py`
**Location**: `shared/ATA/orchestration/penetration_utils.py`

**Change 1**: Add helper to load and validate sub-types

```python
def load_sub_types() -> List[str]:
    """
    Load valid sub-types from penetration_map.json.

    Returns:
        List of valid sub-type strings (lowercase)
    """
    import json
    import os

    config_path = os.path.join(
        os.path.dirname(__file__),
        '../configuration/mappings/penetration_map.json'
    )

    try:
        with open(config_path, 'r') as f:
            config = json.load(f)
            sub_types = config.get('sub_types', [])
            # Ensure lowercase for consistent comparison
            return [s.lower() for s in sub_types]
    except Exception as e:
        # Graceful fallback if config missing
        logger.warning(f"Could not load sub_types from config: {e}")
        return []

def is_valid_sub_type(sub_type: str) -> bool:
    """
    Check if a sub-type is valid according to configuration.

    Args:
        sub_type: Sub-type string to validate

    Returns:
        True if valid, False otherwise
    """
    if not sub_type:
        return False

    valid_types = load_sub_types()
    return sub_type.lower() in valid_types

def append_sub_type_to_penetration(penetration: str, sub_type: str) -> str:
    """
    Append validated sub-type suffix to penetration.

    Args:
        penetration: Base penetration value (e.g., "LKG", "I1", "I1_I2")
        sub_type: Sub-type from VTC (e.g., "POD", "EWAN")

    Returns:
        Penetration with suffix appended (e.g., "LKG_pod", "I1_ewan")
        Returns original penetration if sub_type is invalid or empty
    """
    if not sub_type or not is_valid_sub_type(sub_type):
        return penetration

    suffix = sub_type.lower()

    # Check if suffix already present (idempotency)
    if penetration and penetration.lower().endswith(f"_{suffix}"):
        return penetration

    return f"{penetration}_{suffix}"
```

**Change 2**: Enhance `normalize_penetration()` to handle suffixed values

```python
def normalize_penetration(penetration: str) -> str:
    """
    Normalize penetration value with sub-type suffix support.

    Enhanced to handle:
    - "LKG_pod" → "general_population_pod"
    - "25_ewan" → "general_population_ewan"
    - "I1_mapt" → "i1_mapt"

    Args:
        penetration: Raw penetration (may include suffix)

    Returns:
        Normalized lowercase penetration
    """
    if not penetration:
        return penetration

    # Check for suffix
    valid_suffixes = load_sub_types()
    detected_suffix = None
    base_penetration = penetration

    for suffix in valid_suffixes:
        if penetration.lower().endswith(f"_{suffix}"):
            detected_suffix = suffix
            # Remove suffix temporarily for normalization
            base_penetration = penetration[:-len(suffix)-1]  # -1 for underscore
            break

    # Normalize base penetration (existing logic)
    if base_penetration.isdigit():
        normalized_base = "general_population"
    else:
        penetration_map = load_penetration_map()
        normalized_base = penetration_map.get(base_penetration, base_penetration.lower())

    # Re-append suffix if it was present
    if detected_suffix:
        return f"{normalized_base}_{detected_suffix}"

    return normalized_base
```

#### File 3: `workflow_coordinator.py`
**Location**: `shared/ATA/orchestration/workflow_coordinator.py`

**Change**: Modify `_prepare_initial_context()` to inject suffix

```python
def _prepare_initial_context(
    self,
    vtc: Dict[str, Any],
    feature: str,
    parameters: Dict[str, Any],
    bulk_data: Optional[Any] = None
) -> Dict[str, Any]:
    """
    Prepare initial context with VTC parameters and sub-type handling.
    """
    from .penetration_utils import append_sub_type_to_penetration, normalize_penetration

    # ... existing code to extract base_version, compare_version, etc. ...

    # Extract penetrations (lines ~402-414)
    base_penetration = vtc.get('base_penetration')
    current_penetration = vtc.get('current_penetration')
    comparison_type = vtc.get('comparison_type')

    # Fallback to group_name for backward compatibility
    if base_penetration is None or current_penetration is None:
        fallback_group = vtc.get('group_name', 'general_population')
        base_penetration = base_penetration or fallback_group
        current_penetration = current_penetration or fallback_group

    # ✅ NEW: Extract and apply sub-type suffix
    sub_type_name = vtc.get('sub_type_name')

    if sub_type_name:
        log_operation(
            "Applying sub-type suffix to penetrations",
            details={
                "sub_type": sub_type_name,
                "base_penetration_before": base_penetration,
                "current_penetration_before": current_penetration
            },
            status="info"
        )

        # Append suffix to both penetrations
        base_penetration = append_sub_type_to_penetration(base_penetration, sub_type_name)
        current_penetration = append_sub_type_to_penetration(current_penetration, sub_type_name)

        log_operation(
            "Sub-type suffix applied",
            details={
                "base_penetration_after": base_penetration,
                "current_penetration_after": current_penetration
            },
            status="info"
        )

    # Continue with existing normalization logic
    if comparison_type == "Gate Wise Comparison":
        # ... existing Gate Wise logic ...
        pass

    # Normalize penetrations (will handle suffixed values)
    if base_penetration:
        group = normalize_penetration(base_penetration)
    else:
        group = vtc.get('group_name') or parameters.get('group')

    # ... rest of existing context building ...

    return initial_context
```

### DocumentDB Query Examples

#### Example 1: Simple Penetration with Sub-Type
```javascript
// VTC: base_penetration="LKG", sub_type_name="POD"
// After processing: "LKG_pod" → normalized: "general_population_pod"

db.daily_metrics.find({
  "feature": "crashes",
  "metrics_date": {"$in": [
    "2025-10-14 00:00:00",
    "2025-10-15 00:00:00",
    // ... 15 dates
  ]},
  "attributes.imageName": {"$in": [
    "CGM4140COM_7.6p7s3_PROD_sey",
    "CGM4140COM_7.6p10s1_PROD_sey"
  ]},
  "xconf_group": {"$in": [
    "general_population_pod"  // ← Suffixed penetration
  ]}
})
```

#### Example 2: Combined Penetration with Sub-Type
```javascript
// VTC: base_penetration="I1_I2_PP1", sub_type_name="EWAN"
// After processing:
//   "I1_ewan" → "i1_ewan"
//   "I2_ewan" → "i2_ewan"
//   "PP1_ewan" → "pp1_ewan"

db.daily_metrics.find({
  "feature": "speed_test",
  "metrics_date": {"$in": [
    "2025-10-14 00:00:00",
    // ... dates
  ]},
  "attributes.imageName": {"$in": [
    "SCXI11BEI_VBN_24Q4_sprint_20241114010030sdy"
  ]},
  "xconf_group": {"$in": [
    "i1_ewan",   // ← Each component suffixed
    "i2_ewan",
    "pp1_ewan"
  ]}
})
```

#### Example 3: Numeric Penetration with Sub-Type
```javascript
// VTC: current_penetration="25", sub_type_name="MAPT"
// After processing: "25_mapt" → "general_population_mapt"

db.daily_metrics.find({
  "feature": "cpu_info_video",
  "xconf_group": {"$in": [
    "general_population_mapt"  // ← Numeric converted + suffix
  ]}
})
```

#### Example 4: No Sub-Type (Backward Compatible)
```javascript
// VTC: base_penetration="I1", no sub_type_name
// After processing: "I1" → "i1"

db.daily_metrics.find({
  "feature": "crashes",
  "xconf_group": {"$in": [
    "i1"  // ← No suffix, works as before
  ]}
})
```

### Performance Analysis

#### Query Efficiency
- **Single penetration**: 1 xconf_group value → Same as current
- **Combined penetration (3 components)**: 3 xconf_group values → Same as current
- **No increase** in query complexity or result set size

#### DataFrame Size Impact
```python
# Scenario: VTC with "I1_I2_PP1" and sub_type="POD"

# Current (without sub-type):
# Query: xconf_group in ["i1", "i2", "pp1"]
# Result: All documents with i1, i2, or pp1 (e.g., 15,000 docs)

# With Option 1 (sub-type filtered):
# Query: xconf_group in ["i1_pod", "i2_pod", "pp1_pod"]
# Result: Only POD-specific documents (e.g., 3,000 docs)
#
# Impact: REDUCED DataFrame size (80% reduction in this example)
# Reason: More selective filtering
```

**Conclusion**: DataFrame size will **decrease** because queries are more targeted.

### Pros & Cons

#### Pros ✅
1. **Minimal changes**: Only 3 files modified
2. **Reuses existing infrastructure**: Normalization, query building unchanged
3. **Clean separation**: Suffix logic isolated in penetration_utils
4. **Easy to test**: Helper functions are pure and unit-testable
5. **Backward compatible**: VTCs without sub_type_name work as before
6. **Idempotent**: Double-application is safe (suffix detection)

#### Cons ❌
1. **VTC mutation**: Penetration values modified in-memory
2. **Coupling**: VTC processing depends on suffix helpers
3. **Less flexible**: All downstream code sees suffixed values

---

## Option 2: Late Suffix Injection (Query Building Layer)

### Architecture

**Injection Point**: `data_fetcher.fetch_daily_metrics_bulk()` (during query construction, after receiving penetration parameter)

**Strategy**: Keep VTC and context unchanged; append suffix **only when building the xconf_group filter** in queries.

### Implementation Flow

```
┌──────────────────────────────────────────────────────────────┐
│ VTC Entry                                                     │
│ {                                                             │
│   "base_penetration": "LKG",                                 │
│   "current_penetration": "10",                               │
│   "sub_type_name": "POD"                                     │
│ }                                                             │
└────────────────────┬─────────────────────────────────────────┘
                     │
                     ▼
┌──────────────────────────────────────────────────────────────┐
│ Step 1: Extract & Normalize Penetrations (EXISTING)         │
│                                                               │
│ base_penetration = vtc.get('base_penetration')  # "LKG"     │
│ group = normalize_penetration(base_penetration)             │
│   # "LKG" → "general_population"                            │
│                                                               │
│ sub_type_name = vtc.get('sub_type_name')  # "POD" (stored) │
└────────────────────┬─────────────────────────────────────────┘
                     │
                     ▼
┌──────────────────────────────────────────────────────────────┐
│ Step 2: Pass to Data Fetcher (NEW PARAMETER)                │
│                                                               │
│ bulk_data = data_fetcher.fetch_daily_metrics_bulk(          │
│   penetration="general_population",                          │
│   sub_type="pod"  # ← NEW parameter                         │
│ )                                                             │
└────────────────────┬─────────────────────────────────────────┘
                     │
                     ▼
┌──────────────────────────────────────────────────────────────┐
│ Step 3: Build xconf_group Filter with Suffix (NEW CODE)     │
│                                                               │
│ if sub_type:                                                 │
│   penetration_with_suffix = f"{penetration}_{sub_type}"     │
│       # "general_population_pod"                             │
│ else:                                                         │
│   penetration_with_suffix = penetration                      │
│                                                               │
│ base_query["xconf_group"] = penetration_with_suffix         │
└────────────────────┬─────────────────────────────────────────┘
                     │
                     ▼
┌──────────────────────────────────────────────────────────────┐
│ Step 4: Execute Query                                        │
│                                                               │
│ collection.find({                                            │
│   "xconf_group": {"$in": ["general_population_pod"]}        │
│ })                                                            │
└──────────────────────────────────────────────────────────────┘
```

### Code Changes

#### File 1: `penetration_map.json`
**Location**: `shared/ATA/configuration/mappings/penetration_map.json`

**Change**: Same as Option 1 (add `sub_types` array)

```json
{
  "penetration_map": { ... },
  "sub_types": ["ewan", "mapt", "pod", "fdx"]
}
```

#### File 2: `penetration_utils.py`
**Location**: `shared/ATA/orchestration/penetration_utils.py`

**Change**: Add suffix application helper (simpler than Option 1)

```python
def apply_sub_type_suffix(
    penetration_list: List[str],
    sub_type: Optional[str]
) -> List[str]:
    """
    Apply sub-type suffix to a list of normalized penetrations.

    This function is called at query construction time to append
    the suffix to already-normalized penetration values.

    Args:
        penetration_list: List of normalized penetrations (e.g., ["i1", "i2"])
        sub_type: Sub-type from VTC (e.g., "POD", "ewan")

    Returns:
        List with suffix applied (e.g., ["i1_pod", "i2_pod"])
        Returns original list if sub_type is invalid/empty

    Example:
        >>> apply_sub_type_suffix(["i1", "i2", "pp1"], "POD")
        ["i1_pod", "i2_pod", "pp1_pod"]

        >>> apply_sub_type_suffix(["general_population"], "ewan")
        ["general_population_ewan"]

        >>> apply_sub_type_suffix(["i1"], None)
        ["i1"]
    """
    if not sub_type or not is_valid_sub_type(sub_type):
        return penetration_list

    suffix = sub_type.lower()

    result = []
    for pen in penetration_list:
        # Check if suffix already present (idempotency)
        if pen and pen.lower().endswith(f"_{suffix}"):
            result.append(pen)
        else:
            result.append(f"{pen}_{suffix}")

    return result
```

#### File 3: `workflow_coordinator.py`
**Location**: `shared/ATA/orchestration/workflow_coordinator.py`

**Change**: Extract sub_type_name and pass to data fetcher

```python
def _prepare_initial_context(
    self,
    vtc: Dict[str, Any],
    feature: str,
    parameters: Dict[str, Any],
    bulk_data: Optional[Any] = None
) -> Dict[str, Any]:
    """
    Prepare initial context, extracting sub_type for later use.
    """
    # ... existing code ...

    # Extract penetrations (unchanged)
    base_penetration = vtc.get('base_penetration')
    current_penetration = vtc.get('current_penetration')

    # Fallback logic (unchanged)
    if base_penetration is None or current_penetration is None:
        fallback_group = vtc.get('group_name', 'general_population')
        base_penetration = base_penetration or fallback_group
        current_penetration = current_penetration or fallback_group

    # Normalize (unchanged)
    if base_penetration:
        group = normalize_penetration(base_penetration)
    else:
        group = vtc.get('group_name') or parameters.get('group')

    # ✅ NEW: Extract sub_type_name and store in context
    sub_type_name = vtc.get('sub_type_name')

    if sub_type_name:
        log_operation(
            "Sub-type detected in VTC",
            details={
                "sub_type": sub_type_name,
                "base_penetration": base_penetration,
                "normalized_group": group
            },
            status="info"
        )

    # Build context
    initial_context = {
        # ... existing fields ...
        "xconf_group": group,
        "sub_type": sub_type_name,  # ← NEW field
        # ... rest of context ...
    }

    return initial_context
```

#### File 4: `data_fetcher.py`
**Location**: `shared/ATA/data_layer/data_fetcher.py`

**Change 1**: Add `sub_type` parameter to fetch methods

```python
def fetch_daily_metrics_bulk(
    self,
    versions: List[str],
    start_date: Any,
    end_date: Any,
    feature: str,
    platform: Optional[str] = None,
    partner: Optional[str] = None,
    penetration: Optional[Union[str, List[str]]] = None,
    sub_type: Optional[str] = None,  # ← NEW parameter
    group: Optional[str] = None
) -> pd.DataFrame:
    """
    Fetch daily metrics with optional sub-type suffix support.

    Args:
        ... existing parameters ...
        sub_type: Optional sub-type suffix from VTC (e.g., "POD", "ewan")

    Returns:
        DataFrame with filtered daily_metrics
    """
    from ..orchestration.penetration_utils import (
        normalize_penetration,
        normalize_penetration_components,
        apply_sub_type_suffix  # ← NEW import
    )

    # ... existing query building (lines 445-520) ...

    # Build penetration filter (MODIFIED)
    if effective_penetration is not None:
        if isinstance(effective_penetration, list):
            # Multiple penetrations
            normalized_penetrations = normalize_penetration_components(effective_penetration)

            # ✅ NEW: Apply sub-type suffix if present
            if sub_type:
                normalized_penetrations = apply_sub_type_suffix(
                    normalized_penetrations,
                    sub_type
                )

                log_operation(
                    "Applied sub-type suffix to penetration components",
                    details={
                        "original": effective_penetration,
                        "normalized": normalize_penetration_components(effective_penetration),
                        "with_suffix": normalized_penetrations,
                        "sub_type": sub_type
                    },
                    status="info"
                )

            base_query["xconf_group"] = {"$in": normalized_penetrations}
        else:
            # Single penetration
            normalized_penetration = normalize_penetration(effective_penetration)

            # ✅ NEW: Apply sub-type suffix if present
            if sub_type:
                normalized_penetration = apply_sub_type_suffix(
                    [normalized_penetration],
                    sub_type
                )[0]

                log_operation(
                    "Applied sub-type suffix to penetration",
                    details={
                        "original": effective_penetration,
                        "normalized": normalize_penetration(effective_penetration),
                        "with_suffix": normalized_penetration,
                        "sub_type": sub_type
                    },
                    status="info"
                )

            base_query["xconf_group"] = normalized_penetration

    # ... rest of existing query execution ...
```

**Change 2**: Update call sites to pass `sub_type`

```python
# In workflow_coordinator.py, when calling data fetcher:

bulk_data = self.data_fetcher.fetch_daily_metrics_bulk(
    versions=all_versions,
    start_date=bulk_start_date,
    end_date=bulk_end_date,
    feature=feature,
    platform=platform,
    partner=partner,
    penetration=group,
    sub_type=initial_context.get('sub_type')  # ← NEW parameter
)
```

### DocumentDB Query Examples

#### Example 1: Simple Penetration with Sub-Type
```javascript
// VTC: base_penetration="LKG", sub_type_name="POD"
// Normalized: "general_population"
// Query-time suffix: "general_population_pod"

db.daily_metrics.find({
  "feature": "crashes",
  "metrics_date": {"$in": ["2025-10-14 00:00:00", ...]},
  "attributes.imageName": {"$in": ["CGM4140COM_7.6p7s3_PROD_sey"]},
  "xconf_group": {"$in": ["general_population_pod"]}
})
```

#### Example 2: Combined Penetration with Sub-Type
```javascript
// VTC: base_penetration="I1_I2_PP1", sub_type_name="EWAN"
// Normalized components: ["i1", "i2", "pp1"]
// Query-time suffix: ["i1_ewan", "i2_ewan", "pp1_ewan"]

db.daily_metrics.find({
  "feature": "speed_test",
  "xconf_group": {"$in": ["i1_ewan", "i2_ewan", "pp1_ewan"]}
})
```

#### Example 3: No Sub-Type
```javascript
// VTC: base_penetration="I1", no sub_type_name
// Normalized: "i1"
// Query: No suffix applied

db.daily_metrics.find({
  "feature": "crashes",
  "xconf_group": {"$in": ["i1"]}
})
```

### Performance Analysis

#### Query Efficiency
- **Identical to Option 1**: Same queries generated
- **No performance difference** in DocumentDB execution

#### DataFrame Size Impact
- **Identical to Option 1**: More selective filtering, reduced size

### Pros & Cons

#### Pros ✅
1. **VTC remains pristine**: No in-memory mutation of VTC data
2. **Clear separation of concerns**: Suffix logic isolated to query layer
3. **Easier debugging**: Can log normalized vs. suffixed penetrations separately
4. **More flexible**: Could conditionally apply suffix based on feature
5. **Backward compatible**: Same as Option 1
6. **Explicit parameter**: `sub_type` is visible in function signatures

#### Cons ❌
1. **More changes**: 4 files modified (vs. 3 in Option 1)
2. **Parameter threading**: Need to pass `sub_type` through multiple layers
3. **Potential for inconsistency**: If one call site forgets to pass `sub_type`
4. **More complex query building**: Additional logic in data_fetcher

---

## Comparison Matrix

| Aspect | Option 1: Early Injection | Option 2: Late Injection |
|--------|--------------------------|-------------------------|
| **Files Modified** | 3 (config, utils, coordinator) | 4 (config, utils, coordinator, fetcher) |
| **Code Complexity** | ⭐⭐ Simple | ⭐⭐⭐ Moderate |
| **VTC Mutation** | ❌ Yes (in-memory only) | ✅ No |
| **Separation of Concerns** | ⭐⭐ Moderate | ⭐⭐⭐ Good |
| **Testability** | ⭐⭐⭐ Excellent (pure functions) | ⭐⭐⭐ Excellent |
| **Debugging** | ⭐⭐ Moderate | ⭐⭐⭐ Easier (separate logging) |
| **Risk of Regression** | ⭐⭐⭐ Low | ⭐⭐ Low-Medium |
| **Performance** | Identical | Identical |
| **Backward Compatibility** | ✅ Full | ✅ Full |
| **Query Efficiency** | ✅ Same as current | ✅ Same as current |
| **DataFrame Size Impact** | ✅ Reduced (more selective) | ✅ Reduced (more selective) |
| **Maintenance** | ⭐⭐⭐ Easy | ⭐⭐ Moderate |

---

## Recommendation

### **Recommended: Option 1 (Early Suffix Injection)**

**Reasoning**:
1. **Simplicity**: Fewer files to change, less complexity
2. **Reuses existing infrastructure**: Normalization already handles complex cases
3. **Lower risk**: VTC mutation is in-memory only and transparent to downstream
4. **Easier maintenance**: Suffix logic centralized in `penetration_utils`
5. **Proven pattern**: Matches existing architecture (penetrations are normalized early)

**When to use Option 2 instead**:
- If VTC data must remain immutable for audit/logging purposes
- If you plan to conditionally apply suffixes based on feature or other criteria
- If you need maximum flexibility for future enhancements

---

## Implementation Checklist

### Phase 1: Configuration (Week 1)
- [ ] Add `sub_types` array to `penetration_map.json`
- [ ] Verify configuration loads correctly
- [ ] Update documentation

### Phase 2: Core Logic (Week 1-2)
- [ ] Implement `load_sub_types()` helper
- [ ] Implement `is_valid_sub_type()` validator
- [ ] Implement `append_sub_type_to_penetration()` (Option 1) OR `apply_sub_type_suffix()` (Option 2)
- [ ] Enhance `normalize_penetration()` to handle suffixed values (Option 1 only)

### Phase 3: Integration (Week 2)
- [ ] Modify `workflow_coordinator._prepare_initial_context()` to extract and apply sub_type
- [ ] Update `data_fetcher` methods to accept/use `sub_type` parameter (Option 2 only)
- [ ] Add comprehensive logging at key decision points

### Phase 4: Testing (Week 2-3)
- [ ] Unit tests for suffix helpers
- [ ] Integration tests with sample VTC entries
- [ ] Test combined penetrations (e.g., "I1_I2_PP1_POD")
- [ ] Test backward compatibility (VTCs without sub_type_name)
- [ ] Verify DocumentDB queries return correct data

### Phase 5: Validation (Week 3)
- [ ] Run on test environment with real data
- [ ] Compare DataFrame sizes before/after
- [ ] Verify no increase in query complexity
- [ ] Performance benchmarking
- [ ] Edge case testing (empty sub_type, invalid sub_type, etc.)

### Phase 6: Deployment (Week 4)
- [ ] Deploy to staging
- [ ] Monitor CloudWatch logs for errors
- [ ] Gradual rollout to production
- [ ] Post-deployment validation

---

## Risk Mitigation

### Risk 1: Double-Suffix Application
**Scenario**: VTC already contains suffixed penetration (e.g., "LKG_pod"), and code appends again → "LKG_pod_pod"

**Mitigation**:
- Implement idempotent suffix detection in helpers
- Check if suffix already present before appending
- Unit tests covering this case

### Risk 2: Invalid Sub-Type Value
**Scenario**: VTC has `sub_type_name="INVALID"` not in config

**Mitigation**:
- Validate sub_type against allowed list
- Log warning and skip suffix if invalid
- Don't fail analysis, proceed without suffix

### Risk 3: Case Sensitivity Issues
**Scenario**: VTC has "POD", daily_metrics has "pod", mismatch causes 0 results

**Mitigation**:
- Always lowercase suffix before appending
- Document that daily_metrics must use lowercase suffixes
- Add case-insensitive comparison in filters

### Risk 4: Backward Compatibility Break
**Scenario**: Existing VTCs without sub_type_name fail after deployment

**Mitigation**:
- Check for `None` or empty sub_type_name
- Skip suffix logic entirely if not present
- Comprehensive regression testing

---

## Performance Expectations

### Query Count
- **Before**: 2-3 queries per VTC (bulk fetch)
- **After**: 2-3 queries per VTC (no change)

### Query Execution Time
- **Before**: 0.5-1.5 seconds per query
- **After**: 0.5-1.5 seconds per query (no change, possibly faster due to selectivity)

### DataFrame Size
- **Before**: 10,000-50,000 documents (depending on penetration breadth)
- **After**: 2,000-10,000 documents (80% reduction expected for sub-typed queries)

### Memory Usage
- **Before**: 50-100MB per VTC
- **After**: 10-30MB per VTC (70% reduction)

### Lambda Execution Time
- **Overall impact**: 10-20% faster due to smaller DataFrames and less processing

---

## Appendix: Code Snippets for Testing

### Test VTC Entry
```json
{
  "_id": "test_vtc_with_subtype",
  "base_penetration": "LKG",
  "current_penetration": "10",
  "sub_type_name": "POD",
  "base_version": "TEST_v1.0",
  "compare_version": "TEST_v2.0",
  "compare_date": "2025-10-29",
  "platform": "rdkb",
  "partner": "Comcast"
}
```

### Test Daily Metrics Documents
```json
// Document 1: Matches suffixed query
{
  "feature": "crashes",
  "metrics_date": "2025-10-15 00:00:00",
  "attributes": {
    "imageName": "TEST_v1.0",
    "partner": "comcast"
  },
  "xconf_group": "general_population_pod",  // ← Matches
  "device_count": 1485,
  "error_code": "SEGFAULT_001"
}

// Document 2: Different sub-type, should NOT match
{
  "feature": "crashes",
  "metrics_date": "2025-10-15 00:00:00",
  "attributes": {
    "imageName": "TEST_v1.0",
    "partner": "comcast"
  },
  "xconf_group": "general_population_ewan",  // ← Won't match
  "device_count": 823,
  "error_code": "SEGFAULT_001"
}

// Document 3: No sub-type, should NOT match
{
  "feature": "crashes",
  "metrics_date": "2025-10-15 00:00:00",
  "attributes": {
    "imageName": "TEST_v1.0",
    "partner": "comcast"
  },
  "xconf_group": "general_population",  // ← Won't match
  "device_count": 5230,
  "error_code": "SEGFAULT_001"
}
```

### Expected Query Result
```javascript
// Query
db.daily_metrics.find({
  "feature": "crashes",
  "xconf_group": {"$in": ["general_population_pod"]}
})

// Expected: Returns ONLY Document 1
// Documents 2 and 3 are filtered out (correct behavior)
```

---

**End of Document**

For questions or clarifications, please contact the ATA development team.
