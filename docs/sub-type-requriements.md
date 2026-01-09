# Penetration Sub-Types – Lean Performance-Oriented Requirements

Version: 2.0 (Rewritten for efficiency)  
Status: Draft  
Owner: ATA Platform Engineering  
Date: 2025-10-29  

## 1. Goal

Enable penetration sub-type handling (suffix tokens: ewan, mapt, pod, fdx) with near-zero incremental processing cost:
- O(1) operations per row
- Single pass over data
- Vectorized / batch-friendly
- No regression for existing (non-suffixed) penetration values
- Config-only extensibility

## 2. Constraints (Hard)

| ID | Constraint |
|----|------------|
| C1 | Normalization overhead < 5% wall time increase vs baseline (measured on ≥100k rows). |
| C2 | No Python per-row loops in primary aggregation path (vectorized or compiled only). |
| C3 | Memory overhead for added columns ≤ one extra string series (can be dropped post-filter). |
| C4 | Adding a new sub-type must not require code changes (config only). |
| C5 | Failure to load sub-types silently disables feature (logs one WARN) but never aborts pipeline. |

## 3. Simplified Scope

IN SCOPE:
- Detect single trailing suffix `_subtype` where subtype is configured.
- Lowercase canonicalization of both base penetration and suffix.
- Base mapping (e.g., LKG → general_population) applied only if present in map.
- Emit one normalized column for downstream filtering: `xconf_group_normalized`.

OUT OF SCOPE:
- Multiple suffix chains.
- Additional metadata columns (`_original` optional, only if value changes).
- Complex validation / hierarchical semantics.
- Historical backfill / reprocessing.

## 4. Inputs

1. Raw column: `xconf_group` (string, may contain uppercase).
2. Config file: `penetration_map.json`
   - Object `penetration_map` (string → canonical string).
   - Array `sub_types` (all lowercase tokens).

## 5. Outputs

| Field | Rules |
|-------|-------|
| xconf_group_normalized | Always populated; equals canonical normalized value (with mapped base and optional suffix). |
| xconf_group_original | ONLY emitted if value changes (optional; can be disabled for ultra-low overhead). |

If performance regression observed, omit `xconf_group_original`.

## 6. Normalization Logic (Deterministic)

Single-pass vectorized strategy (preferred for Pandas):

1. Load config once:
   - `SUB_TYPES_SET = set(sub_types)` (already lowercase).
   - `BASE_MAP = {k.lower(): v.lower() for k,v in penetration_map.items()}` pre-lowered.

2. Obtain Series `s = df['xconf_group'].astype('string')`.

3. Pre-lower:
   - `lc = s.str.lower()` (creates at most one new series).

4. Compute last underscore position:
   - `pos = lc.str.rfind('_')` (returns -1 if none).

5. Extract candidate suffix:
   - `candidate = lc.where(pos != -1).str.slice(pos + 1)`
   - `is_sub = candidate.isin(SUB_TYPES_SET)`

6. Extract base portion (only for rows with recognized suffix):
   - `base_part = lc.str.slice(0, pos)`
   - `base_selected = base_part.where(is_sub, lc)`

7. Map base:
   - `mapped_base = base_selected.map(BASE_MAP).fillna(base_selected)`

8. Construct normalized:
   - `normalized = mapped_base.where(~is_sub, mapped_base + '_' + candidate)`

9. Assign:
   - `df['xconf_group_normalized'] = normalized`
   - Optional: `df.loc[df['xconf_group_normalized'] != s, 'xconf_group_original'] = s`

All operations are vectorized, no Python loops, no apply/lambda.

### Edge Handling
- No underscore: `normalized = mapped (lowercased base)` directly.
- Base not in map: lowercased base retained.
- Suffix not recognized: entire value treated as base (no split).

### Streaming / Row-Wise Fallback (when vectorization unavailable)
Provide a tiny, cache-enabled function:

```
_cache = {}

def norm(raw: str):
    if raw in _cache: return _cache[raw]
    if not raw: return raw
    low = raw.lower()
    us = low.rsplit('_', 1)
    if len(us) == 2 and us[1] in SUB_TYPES_SET:
        base = BASE_MAP.get(us[0], us[0])
        out = f"{base}_{us[1]}"
    else:
        out = BASE_MAP.get(low, low)
    _cache[raw] = out
    return out
```

Cache ensures O(1) amortized when value repeats.

## 7. Filter Integration

When building filter sets:
- Accept user inputs in any case.
- Immediate call to same normalization function for each provided penetration.
- De-duplicate normalized penetrations with a set before constructing SQL / query clauses.
- No generation of case variants (unnecessary once canonicalized).

## 8. Aggregation Integration

Component grouping key must use `xconf_group_normalized`.
- Replace any prior grouping on raw `xconf_group`.
- Summations (e.g., device counts) automatically collapse case variants.

## 9. Performance Optimization Principles

| Principle | Application |
|-----------|-------------|
| Single Lowercase Pass | Do `.str.lower()` once; reuse. |
| Avoid Regex | Use `rsplit('_', 1)` and `rfind('_')` (cheaper than pattern matching). |
| Map After Split | Do not pre-map every value—only base portion when sub-type recognized. |
| Conditional Original Column | Skip if latency increases measurably. |
| Set Membership | `candidate.isin(SUB_TYPES_SET)` is vectorized & efficient. |
| Caching (Row-wise Fallback) | Minimizes repeated computations for identical raw strings. |

## 10. Error Handling

| Scenario | Handling |
|----------|----------|
| Missing config `sub_types` | Treat as empty set; log WARN once. |
| Non-lowercase entries in `sub_types` | Lowercase them automatically (no failure). |
| Non-string in column | Coerce with `astype('string')`; NaNs remain unchanged. |
| Unexpected large cardinality increase | Emit WARN with top 5 new raw variants. |

No hard failures triggered by malformed values.

## 11. Observability (Minimal)

Counters (optional; implement only if negligible cost):
- `penetration_subtype.normalized_rows` (increment where `is_sub` true).
- `penetration_subtype.total_rows` (increment for all processed rows).

Avoid logging per-row anomalies; only summary after batch:
- If ratio `normalized_rows / total_rows > threshold_high` or `< threshold_low` (configurable), emit single WARN.

## 12. Test Plan (Lean)

| Test Group | Cases |
|------------|-------|
| Basic | `general_population_POD` → `general_population_pod` |
| Mapping + Suffix | `LKG_POD` → `general_population_pod` |
| Unknown Suffix | `I1_PODX` → `i1_podx` (no split) |
| No Suffix | `EMP1` → `emp1` |
| Case Variants | `I1_PoD`, `i1_pod`, `I1_POD` all → `i1_pod` |
| Empty / Null | `''`, `None` unchanged (or remain null) |
| Performance | 100k mixed rows processed within target (<5% overhead) |
| Dedup Filters | Input list with duplicates/case variants collapses to single normalized set |

Measure performance with a timing harness before/after feature.

## 13. Acceptance Criteria

| ID | Criterion |
|----|-----------|
| AC1 | Vectorized implementation exhibits <5% additional runtime on 100k-row benchmark. |
| AC2 | All valid sub-type suffixes normalized consistently to lowercase. |
| AC3 | Unknown suffix never triggers split, no errors. |
| AC4 | Base mapping applies only to base portion, not to entire string with suffix. |
| AC5 | Aggregation merges case variants into single normalized key. |
| AC6 | Filter builder emits unique normalized filter list (no duplicates). |
| AC7 | Adding a new sub-type to config reflects in next run without code change. |
| AC8 | No increase in existing test failures (regression neutral). |

## 14. Rollout Steps (Simplified)

1. Implement vectorized normalization module (no additional abstractions).
2. Add config `sub_types` array.
3. Add unit tests & micro-benchmark.
4. Shadow run: compare group counts (before vs after).
5. Enable in production toggle: `enable_penetration_subtypes=true`.
6. Monitor counters for 24h; if stable, remove toggle (feature always on).

## 15. Rollback

Set toggle `enable_penetration_subtypes=false`:
- System reverts to prior behavior (raw mapping only).
- No schema changes required (extra columns can be nullable or absent).
- Safe because implementation is additive.

## 16. Minimal Pseudocode (Vectorized)

```
subtypes = set(cfg["sub_types"])
base_map = {k.lower(): v.lower() for k, v in cfg["penetration_map"].items()}

s = df["xconf_group"].astype("string")
lc = s.str.lower()
pos = lc.str.rfind("_")
candidate = lc.where(pos != -1).str.slice(pos + 1)
is_sub = candidate.isin(subtypes)

base_part = lc.str.slice(0, pos)
base_selected = base_part.where(is_sub, lc)
mapped_base = base_selected.map(base_map).fillna(base_selected)
normalized = mapped_base.where(~is_sub, mapped_base + "_" + candidate)

df["xconf_group_normalized"] = normalized
# Optional:
changed = normalized != lc
df.loc[changed, "xconf_group_original"] = s
```

## 17. Deliberate Omissions (Intentional)

- No complex logging of malformed values (too costly).
- No regex; avoided for speed.
- No multi-suffix parsing.
- No additional caching layer in vectorized path (unnecessary).

## 18. Future (Optional Enhancements)

- Compile Cython/PyArrow UDF if cardinality or volume spikes beyond threshold.
- Introduce pre-filter dictionary of most common normalized forms for faster membership tests (if sub-types list grows large).
- Add rolling metrics comparing normalized vs raw count divergence.

---

Lean, deterministic, low-overhead sub-type penetration handling suitable for timeout-sensitive pipelines.