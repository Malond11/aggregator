# Enhancement Plan: Penetration Sub-Type Support (MAPT, EWAN, POD, FDX) — Strict Mode Finalized

## Objective
Add support for penetration "sub types" (e.g., EWAN, MAPT, POD, FDX) that modify how penetrations in VTC entries map to `daily_metrics.xconf_group`.  
A new VTC field `sub_type_name` flags that all penetrations (base and current, including combined) are transformed into suffixed variants (e.g., `I1` → `i1_ewan`, `LKG` → `general_population_ewan`) for filtering and aggregation. Strict suffix-only mode is now permanent (Phase P9 complete); the transitional enforcement flag and merged mode were removed.

## Requirements Summary

| Input Source   | Field              | Example                | Behavior                                                                 |
|----------------|--------------------|------------------------|--------------------------------------------------------------------------|
| VTC            | base_penetration   | LKG                    | Map to `general_population_<SUFFIX>` when subtype present (e.g., `general_population_POD`) |
| VTC            | current_penetration| I1_I2_PP1              | Expand, normalize components, then append `<SUFFIX>` to each (e.g., `I1_POD`, `I2_POD`, `PP1_POD`) |
| VTC            | sub_type_name      | EWAN                   | Drives suffix: **UPPER CASE** and appended to normalized penetration values |
| daily_metrics  | xconf_group        | general_population_POD | Must match transformed values from VTC context, always with UPPER CASE suffix |
| Supported sub types | sub_type_name  | MAPT, EWAN, POD, FDX   | All treated uniformly via suffix `_MAPT`, `_EWAN`, `_POD`, `_FDX` (UPPER CASE) |

## High-Level Design

1. Extend normalization pipeline to optionally apply a "sub-type suffix" phase after the existing mapping + numeric/general_population handling.
2. Preserve legacy behavior when `sub_type_name` missing or empty (no suffixing).
3. Ensure combined penetrations still expand to include:
   - Full combined token (e.g., `I1_I2_PP1` → `i1_i2_pp1_ewan`? Decision: DO NOT produce a single fused combined suffixed token; instead we continue to treat combined groups as logical OR of component penetrations. Rationale: Daily metrics rows are per atomic penetration group.)
   - Individual suffixed components
4. Gate Wise override logic remains unchanged except that effective penetration string(s) will be suffixed post-override.
5. Filter building: `build_penetration_filter_sets` will incorporate subtype transformation so downstream `filter_by_penetration` "just works".
6. Aggregation (penetration_aggregator) requires no structural changes (it will receive filtered results already suffixed); only logging may add subtype context.

## Detailed Behavior Rules

### A. Base Penetration
- If base is numeric or maps to `general_population`, and subtype present, output `general_population_<suffix>`.
- If base is a single mapped symbolic penetration (e.g., `I1`), output `<normalized>_<suffix>` preserving original case normalization policy (current map preserves case for I1/I2/PP1/PP2).
- If base is combined (`I1_I2`), treat as a set of individual penetrations for filtering:
  - Normalization returns list: `['I1','I2']`
  - Apply suffix: `['I1_<suffix>', 'I2_<suffix>']`
  - Do NOT fabricate a combined single `I1_I2_<suffix>` unless daily metrics schema introduces such an xconf_group (not currently required). (If future schema adds combined xconf rows, we can add optional combined synthesis.)

### B. Current Penetration (Compare Context)
- Same transformation logic as base.
- When Gate Wise override promotes `current_penetration` to effective base, suffixing occurs after override evaluation to avoid double handling.

### C. Combined Penetrations
Given `I1_I2_PP1` with subtype EWAN:
- Components: `I1`, `I2`, `PP1`
- Normalized (current map): same values
- Final filter list (deduped): `['I1_ewan','I2_ewan','PP1_ewan']`
- Include unsuffixed forms? NO. Only suffixed tokens are produced (strict mode). Legacy merged (unsuffixed + suffixed) behavior and related config flag have been removed.

### D. Numeric Penetrations
- Any numeric resolves to `general_population`
- With subtype: `general_population_<suffix>`

### E. Case Handling

- **All penetration sub-type suffixes (e.g., POD, FDX, EWAN, MAPT) must be represented in UPPER CASE throughout the system.**
- Any normalization, expansion, or filter logic must convert sub-type suffixes to upper-case before appending to penetration tokens.
- All queries, DataFrame columns, and configuration values must use upper-case sub-type suffixes.
- Example: Use `I1_POD`, `general_population_FDX`, `PP1_MAPT` (not `I1_pod` or `general_population_fdx`).
- Existing logic: returns mapped normalized form or lowercase fallback.
- Suffix appended in lowercase: `<normalized>_<suffix_lower>`
- Example: Map `LKG` → `general_population`; with EWAN → `general_population_ewan`

### F. Filtering
- `filter_by_penetration` already calls `expand_penetration_filters` + `normalize_xconf_value`.
- We will ensure suffixed target values are included in expanded filter set.
- `normalize_xconf_value` should be updated (or wrapped) to:
  - Detect suffixed tokens
  - Strip suffix before numeric mapping? NO. If value ends with `_ewan` we first attempt full direct mapping pass-through.
  - If pre-suffix portion is numeric → still treat entire as `general_population_<suffix>`? Upstream creation ensures correctness; for safety a pattern check can fallback.

## Implementation Steps

### 1. Configuration Updates
File: shared/ATA/configuration/mappings/penetration_map.json
Add subtype-agnostic entries only; DO NOT hardcode suffixed forms (they are dynamic):
(No change required unless adding new symbolic penetrations like `MAPTBASE`)

If new base symbolic groups are introduced (e.g., MAPT1), add:
{
  "MAPT1": "MAPT1"
}

### 2. Introduce Sub-Type Suffix Utility
New helper in penetration_utils.py:

Function: `apply_sub_type_suffix(value: str, sub_type_name: Optional[str]) -> str`
Rules:
- If no subtype: return original
- Normalize subtype: `suffix = sub_type_name.strip().lower()`
- Return f"{value}_{suffix}"

Edge guard: avoid double suffix if already endswith(`_{suffix}`).

### 3. Enhance Normalization Expansion
Modify `normalize_penetration_values` (or create wrapper) to accept `sub_type_name`.
Option A (minimal intrusion): Add new function:
`normalize_penetration_values_with_sub_type(penetration, sub_type_name)`

Logic:
1. Call existing `normalize_penetration_values` to obtain `base_list`.
2. If subtype present:
   - For each atomic token in base_list:
     - If token already ends with `_{suffix}` continue
     - Append suffixed form
3. Return only suffixed forms when subtype present (configurable).
Add env/config flag if transitional support needed:
`ATA_KEEP_UNSUFFIXED_FOR_SUBTYPE=false`
If true, merge both sets.

### 4. Update Filter Set Builder
Function: `build_penetration_filter_sets`
Add param: `sub_type_name = vtc_entry.get("sub_type_name")`
After computing `base_filters` & `compare_filters`, pass through suffix transformer.

Store in return dict:
- `sub_type_name`
- Possibly `base_filters_original` (for debugging)

### 5. Gate Wise Override Integration
When calling `determine_effective_base_penetration`, no change.
After obtaining `effective_base_penetration`, apply subtype suffix transformation to resulting filter lists.

### 6. DataFrame Normalization

- When normalizing or expanding `xconf_group` or penetration tokens, always append the sub-type in upper-case (e.g., `I1_POD`, not `I1_pod`).
`normalize_xconf_value`:
- If token contains an underscore and trailing candidate subtype:
  - Split tail, check if tail in allowed subtypes set: `{'ewan','mapt','pod','fdx'}`
  - If so, treat full token as final (no remap) unless pre-suffix numeric:
    - If pre-suffix numeric → map to `general_population_<suffix>`
Return token unchanged if already suffixed and consistent.

### 7. Add Allowed Subtypes Constant
In `penetration_utils.py`:
`ALLOWED_SUB_TYPES = {'ewan','mapt','pod','fdx'}`

### 8. Aggregation Layer
No code change required; aggregated data already keyed on `xconf_group` & marker columns.
Add logging context: when combined penetrations + subtype, log aggregated group with subtype.

### 9. Backward Compatibility Toggle
(Deprecated historical note — removed in Phase P9):
Previous drafts referenced an optional environment variable `ATA_SUB_TYPE_ENFORCE_SUFFIX_ONLY`. This flag and any dual-mode logic have been fully removed; strict suffix-only processing is unconditional.
- Include both suffixed and unsuffixed forms in filter sets (helps during rollout).

### 10. Testing Plan

Unit Tests:
- test_subtype_single_general_population()
  Input: base=LKG, subtype=EWAN → ['general_population_ewan']
- test_subtype_combined()
  current=I1_I2_PP1, subtype=EWAN → ['I1_ewan','I2_ewan','PP1_ewan']
- test_numeric_with_subtype()
  base='25', subtype=FDX → ['general_population_fdx']
- test_gate_wise_override_with_subtype()
  base='25', current='I1_I2', comparison_type='Gate Wise Comparison', subtype=MAPT
  Effective base filters → ['I1_mapt','I2_mapt']
- test_filter_application()
  DataFrame with xconf_group in suffixed forms; filters built from unsuffixed + subtype produce expected subset.
- test_duplicate_prevention()
  Ensure no duplicates when value already suffixed.

Integration Scenario:
1. VTC entry with sub_type_name=EWAN, current combined.
2. Simulated daily_metrics rows for each suffixed xconf_group.
3. Run existing workflow → ensure aggregated metrics appear with suffixed groups.

### 11. Logging & Observability

Add structured log on filter construction:
log_operation("penetration_filters_built", details={
  "sub_type": sub_type_name,
  "base_filters": base_filters,
  "compare_filters": compare_filters,
  "gate_wise": gate_wise_active
})

Add warning if subtype supplied but produces zero suffixed filters.

### 12. Rollout Steps

1. Implement code changes behind env flags.
2. Deploy to staging with `ATA_SUB_TYPE_ENFORCE_SUFFIX_ONLY=false`.
3. Backfill sample daily_metrics rows with suffixed penetrations.
4. Validate queries & analysis results.
5. Flip to `true` once ingestion fully consistent.
6. Remove transitional flag after 1–2 release cycles.

### 13. Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| Missing daily_metrics suffixed rows | Dual-mode flag to include unsuffixed during transition |
| Collisions with existing underscores | Require subtype set membership for suffix detection |
| Future new subtype additions | Externalize ALLOWED_SUB_TYPES via env (`ATA_ALLOWED_SUB_TYPES=ewan,mapt,pod,fdx`) |
| Performance regression in filter building | O(components) negligible; cached mapping unchanged |

### 14. Code Touch Points Summary

| File | Change |
|------|--------|
| penetration_utils.py | Add subtype helpers, modify filter building |
| penetration_map.json | (Optional) Only if new base symbolic penetrations arrive |
| workflow_coordinator / calling code | Pass VTC sub_type_name into filter builder |
| tests/... | Add unit + integration coverage |

### 15. Pseudocode Snippets

Helper:
```
def apply_sub_type_suffix(value: str, sub_type: Optional[str]) -> str:
    if not sub_type: return value
    suffix = sub_type.strip().lower()
    if not suffix: return value
    if value.lower().endswith(f"_{suffix}"):
        return value
    return f"{value}_{suffix}"
```

Filter enhancement:
```
def normalize_with_sub_type(raw, sub_type):
    base_list = normalize_penetration_values(raw)
    if not sub_type:
        return base_list
    # Strict mode: always return only suffixed variants (no merge mode)
    return [apply_sub_type_suffix(v, sub_type) for v in base_list]
```

---

## Acceptance Criteria

1. Given VTC with `sub_type_name=EWAN` and penetrations (`LKG`, `I1_I2_PP1`), filter sets only (or primarily) contain suffixed forms (`general_population_ewan`, `I1_ewan`, `I2_ewan`, `PP1_ewan`) per configuration flag.
2. Daily metrics rows with `xconf_group` suffixed values are matched and processed.
3. Gate Wise override still functions and produces suffixed effective base.
4. Aggregated output includes `_component_groups` referencing suffixed penetration identifiers when combined penetrations are used.
5. No runtime errors when `sub_type_name` absent.

---

## Next Actions

1. Implement helpers + env flag scaffolding.
2. Patch filter building & normalization.
3. Add tests.
4. Staging validation with synthetic data.
5. Rollout + monitor logs for adoption.
6. Remove backward compatibility flag post-migration.

---

Prepared by: ATA Engineering  
Date: 2025-10-20

---

## Simplified Configuration (Final Decision)

We will adopt the minimal config extension:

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
  "sub_types": ["ewan","mapt","pod","fdx"]
}
```

Behavior:
- `sub_types` lists valid subtype tokens (lowercase).
- (Removed) Historical `enforce_suffix_only` flag: strict suffixed-only behavior is now permanent.

No suffixed penetrations are stored in the map; suffixing is purely dynamic.

---

## Mapping Scenarios

**All examples below use UPPER CASE sub-type suffixes.**

DocDB Query Sample (single penetration LKG + POD):

```json
{
  "attributes.imageName": { "$in": ["CGM4140COM_7.6p7s3_PROD_sey", "CGM4140COM_7.6p10s1_PROD_sey"] },
  "metrics_date": { "$in": [ISODate("2025-10-27T00:00:00Z")] },
  "feature": "crashes",
  "xconf_group": { "$in": ["general_population_POD"] }
}
```

Combined Penetration I1_I2_PP1 + POD:

```json
{
  "attributes.imageName": { "$in": ["CGM4140COM_7.6p7s3_PROD_sey", "CGM4140COM_7.6p10s1_PROD_sey"] },
  "metrics_date": { "$in": [ISODate("2025-10-27T00:00:00Z")] },
  "feature": "crashes",
  "xconf_group": { "$in": ["I1_POD", "I2_POD", "PP1_POD"] }
}
```

Numeric Penetration "10" + FDX:

```json
{
  "attributes.imageName": { "$in": ["CGM4140COM_7.6p10s1_PROD_sey"] },
  "metrics_date": { "$in": [ISODate("2025-10-27T00:00:00Z")] },
  "feature": "performance_metrics",
  "xconf_group": { "$in": ["general_population_FDX"] }
}
```

| Scenario | VTC Input | Sub Type | Normalization Steps | Final Filter(s) |
|----------|-----------|----------|---------------------|-----------------|
| Single symbolic | `I1` | `ewan` | map → `I1` | `I1_ewan` |
| Single numeric | `25` | `fdx` | numeric → `general_population` | `general_population_fdx` |
| General population alias | `LKG` | `mapt` | map → `general_population` | `general_population_mapt` |
| Combined symbolic | `I1_I2_PP1` | `ewan` | split → components; map each | `I1_ewan`,`I2_ewan`,`PP1_ewan` |
| Combined + numeric (invalid numeric component) | `25_I1` | `pod` | split → `25`,`I1`; numeric→`general_population`, symbolic→`I1` | `general_population_pod`,`I1_pod` |
| Gate Wise override (numeric base) | base=`25`, current=`I1_I2`, type=Gate Wise | `mapt` | override base→`I1_I2`, split/map | `I1_mapt`,`I2_mapt` |
| No subtype | `I1_I2_PP1` | (none) | split/map | `I1`,`I2`,`PP1` |
| Unknown subtype | `I1` | `XYZ` | subtype ignored | `I1` |
| Already suffixed (ingested) | `I1_ewan` | `ewan` | detect existing suffix | `I1_ewan` (no double suffix) |

---

## End-to-End Example Flows

### 1. Base Penetration: LKG with EWAN
Input: `base_penetration="LKG"`, `sub_type_name="EWAN"`
- Normalize: `LKG` → `general_population`
- Apply suffix: `general_population_ewan`
- Result base filters: `["general_population_ewan"]`

### 2. Current Combined: I1_I2_PP1 with POD
Input: `current_penetration="I1_I2_PP1"`, `sub_type_name="POD"`
- Split: `["I1","I2","PP1"]`
- Normalize: unchanged
- Suffix: `I1_pod`, `I2_pod`, `PP1_pod`
- Compare filters: `["I1_pod","I2_pod","PP1_pod"]`

### 3. Gate Wise Override
Input:
- `comparison_type="Gate Wise Comparison"`
- `base_penetration="25"` (numeric)
- `current_penetration="I1_I2"`
- `sub_type_name="MAPT"`
Process:
- Base numeric → candidate override
- Override to `I1_I2`
- Split/map → `I1`, `I2`
- Suffix → `I1_mapt`, `I2_mapt`
- Effective base & compare filters identical

### 4. Numeric Current Without Subtype
Input: `current_penetration="100"`, no subtype
- Normalize: `general_population`
- Final filters: `["general_population"]`

---

## Edge Case Handling

| Edge | Outcome |
|------|---------|
| Empty `sub_type_name` | Legacy behavior (unsuffixed) |
| Whitespace subtype `"  EWAN "` | Trim → `ewan` |
| Mixed case subtype `"EwAn"` | Lower → `ewan` |
| Unknown subtype `"beta"` | Ignore; legacy mapping |
| Duplicate suffix attempt `"I1_ewan"` + `sub_type_name="ewan"` | Returned unchanged |
| Numeric with subtype `"0.5"` + `fdx` | `general_population_fdx` |

---

## Core Functions (Concise)

Suffix helper:
```
def apply_sub_type_suffix(value: str, sub_type: Optional[str], allowed: Set[str]) -> str:
    if not sub_type: return value
    st = sub_type.strip().lower()
    if st not in allowed: return value
    if value.lower().endswith(f"_{st}"):
        return value
    return f"{value}_{st}"
```

Wrapper for normalization list:
```
def normalize_with_sub_type(raw: Union[str,List[str]], sub_type: Optional[str], allowed: Set[str]) -> List[str]:
    base_list = normalize_penetration_values(raw)
    if not sub_type or sub_type.strip().lower() not in allowed:
        return base_list
    # Strict mode permanent: only suffixed tokens returned
    return [apply_sub_type_suffix(v, sub_type, allowed) for v in base_list]
```

Integration in `build_penetration_filter_sets`:
1. Existing logic computes `base_filters`, `compare_filters`.
2. Call wrapper on each with `sub_type_name`.
3. Include `sub_type_name` in returned dict.

---

## Minimal Code Touch Points

| Area | Change |
|------|--------|
| Config loader | Read `sub_types` (strict mode; flag removed) |
| penetration_utils | Add helpers + wrapper |
| build_penetration_filter_sets | Apply suffixing post effective penetration derivation |
| normalize_xconf_value | Recognize suffixed tokens; skip remap if valid |
| Tests | New subtype scenarios + backward compatibility flag cases |

---

## Logging Additions

Structured event after filter build:
```
log_operation(
  "penetration_filters_built",
  details={
    "sub_type": sub_type_name,
    "base_filters": base_filters,
    "compare_filters": compare_filters,
    "subtype_strict_mode": true,
    "gate_wise": gate_wise_active
  }
)
```

Warn if subtype valid but yields empty matched rows:
```
logger.warning("Subtype '%s' produced zero matches in daily_metrics", sub_type_name)
```

---

## Acceptance Confirmation (Extended)

All previously listed acceptance criteria plus:
6. Subtype absence produces identical outputs to pre-enhancement runs.
7. Unknown subtype never triggers suffixing; logged at debug level only.

---

## Rollout Recommendation (Condensed)

1. (Deprecated) Previous staged rollout guidance using a toggle has been removed.
2. Direct deployment uses strict suffix-only mode; ensure suffixed daily_metrics rows exist.
3. Monitoring: watch for zero-match warnings; investigate any unexpected absence of suffixed tokens.
4. Confirm dashboards and queries use suffixed cohorts exclusively.
5. Add new sub types by editing JSON `sub_types` list only (no code change needed).

---

## Summary

The enhancement introduces a minimal, declarative list of subtype identifiers and a deterministic dynamic suffixing phase layered on top of existing penetration normalization. No combinatorial explosion in configuration. Existing Gate Wise logic and aggregation remain untouched. Risk is low, rollout straightforward, and future subtype additions are trivial.
