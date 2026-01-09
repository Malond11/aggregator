# Penetration Sub-Type Suffix Support (VTC → daily_metrics Query Layer)

## 1. Goal

When a VTC entry contains `"sub_type_name"` and its value matches one of the configured `sub_types` in `penetration_map.json`, all penetration-related filtering must target *suffixed* `xconf_group` tokens in `daily_metrics`.

Examples:
- VTC: base_penetration = "LKG", sub_type_name = "POD"
  - Normalized penetration: "general_population"
  - Query must match: "general_population_POD"
- VTC: base_penetration = "I1_I2_PP1", sub_type_name = "POD"
  - Normalized components: ["I1", "I2", "PP1"]
  - Query must match: ["I1_POD", "I2_POD", "PP1_POD"]
- VTC: numeric penetration "10" + sub_type_name = "FDX"
  - Numeric → general_population
  - Query must match: "general_population_FDX"

If `sub_type_name` is absent, empty, or not recognized → existing behavior (no suffix processing).

Strict requirement: Do **not** inflate fetched data by also retrieving unsuffixed penetrations when subtype is valid (unless a fallback mode is explicitly chosen).

## 2. Configuration & Normalization Rules

- Use existing `penetration_map` to normalize base penetration(s).
- Reuse existing combined penetration splitting logic (`split_penetration`, `normalize_penetration_components`).
- Add a new helper: `normalize_sub_type(raw)`:
  - Trim whitespace.
  - Uppercase for comparison (config can stay uppercase).
  - Return uppercase canonical subtype or `None` if not recognized.
- Subtype suffix format: `<normalized_penetration_component>_<SUBTYPE>` (SUBTYPE kept uppercase to match existing data examples).
- Numeric penetrations always normalize to `general_population_<SUBTYPE>`.

## 3. Two Best Implementation Options

### OPTION A (Preferred): Direct Suffixed `$in` Query (Targeted Fetch)

Build the exact list of suffixed tokens and query only those. This keeps the result set tight and DataFrame size proportional to the needed slice.

Algorithm:
1. Extract `sub_type_name` from VTC entry.
2. Validate against config `sub_types` (case-insensitive).
3. Compute effective base penetration (respect existing gate wise logic).
4. Split combined penetration if needed → components.
5. Normalize each component via existing map → `normalized_components`.
6. Produce suffixed tokens: `component + "_" + subtype`.
7. If any component resolves to numeric (e.g., "10") → use normalized `"general_population_<SUBTYPE>"`.
8. Construct `$in` filter on `xconf_group` with only suffixed tokens.
9. Run existing bulk query unchanged except for modified `xconf_group` clause.
10. Downstream filtering code (`filter_by_penetration`) sees the suffixed tokens; no change needed if we propagate filters as suffixed.

DocDB Query Sample (single penetration LKG + POD):

{
  "attributes.imageName": { "$in": ["CGM4140COM_7.6p7s3_PROD_sey", "CGM4140COM_7.6p10s1_PROD_sey"] },
  "metrics_date": { "$in": [ISODate("2025-10-27T00:00:00Z")] },
  "feature": "crashes",
  "xconf_group": { "$in": ["general_population_POD"] }
}


Combined Penetration I1_I2_PP1 + POD:

{
  "attributes.imageName": { "$in": ["CGM4140COM_7.6p7s3_PROD_sey", "CGM4140COM_7.6p10s1_PROD_sey"] },
  "metrics_date": { "$in": [ISODate("2025-10-27T00:00:00Z")] },
  "feature": "crashes",
  "xconf_group": { "$in": ["I1_POD", "I2_POD", "PP1_POD"] }
}

{
  "attributes.imageName": { "$in": ["CGM4140COM_7.6p7s3_PROD_sey", "CGM4140COM_7.6p10s1_PROD_sey"] },
  "metrics_date": { "$in": [ISODate("2025-10-27T00:00:00Z")] },
  "feature": "crashes",
  "xconf_group": { "$in": ["I1_POD", "I2_POD", "PP1_POD"] }
}

Numeric Penetration "10" + FDX:

{
  "attributes.imageName": { "$in": ["CGM4140COM_7.6p10s1_PROD_sey"] },
  "metrics_date": { "$in": [ISODate("2025-10-27T00:00:00Z")] },
  "feature": "performance_metrics",
  "xconf_group": { "$in": ["general_population_FDX"] }
}


Pros:
- Minimal data scanned.
- No duplication of unsuffixed rows.
- Simple to reason about; leverages existing indexing on `xconf_group`.

Cons:
- If downstream accidentally expects unsuffixed rows, logic must be adapted (but requirement says processing unchanged except extra suffixed cohorts, so safe).

Memory Impact: Neutral (same scale as querying original unsuffixed cohort).

## 4. Additional Context (Why Option A)

Option A aligns with current ATA performance doctrine:
- Preserves single bulk query pattern (no extra distinct probe).
- Avoids over-fetching unsuffixed cohorts which would inflate DataFrame size.
- Keeps normalization logic purely at filter construction time (O(number_of_components)).
- Integrates cleanly with existing `fetch_daily_metrics_bulk_raw` path by supplying a prepared suffixed list to `$in` without modifying downstream vectorized aggregations.
- Maintains deterministic behavior (no runtime fallback ambiguity).

Assumptions / Preconditions:
- Daily metrics already stores suffixed `xconf_group` documents (ingestion pipeline produces them).
- Sub-type tokens are stable and provided in config (uppercase canonical form).
- Downstream calculators treat suffixed `xconf_group` exactly like unsuffixed (no code branching required).

## 5. Implementation To-Do List (Option A)

A. Config & Loading
1. Extend existing penetration map loader to also read `sub_types` array (add caching similar to penetration map).
2. Provide helper `load_sub_types()` returning a set of uppercase subtype tokens.

B. Normalization Helpers
3. Add `normalize_sub_type(raw: str) -> Optional[str]`:
   - Strip + uppercase input.
   - Return token if present in loaded sub_types set; else None.
4. Add `build_suffixed_tokens(components: List[str], subtype: str) -> List[str]`:
   - For each normalized component:
     - If numeric / normalizes to `general_population`: use `general_population_<SUBTYPE>`
     - Else `component_<SUBTYPE>` (component preserved in original normalized case—current map returns mixed; enforce consistent case, preferably original map form).

C. Orchestration Integration
5. In VTC preprocessing phase (where base/current penetration is resolved), extract `sub_type_name`.
6. Normalize sub_type early and store into context (e.g., `vtc_entry['_normalized_sub_type']`).
7. When constructing penetration filters for the fetch call (before invoking `fetch_daily_metrics_bulk_enhanced`):
   - If normalized_sub_type present:
     - Derive normalized base penetration (effective base logic already exists).
     - Split combined base if needed.
     - Build component list via existing `normalize_penetration_components`.
     - Generate suffixed token list via `build_suffixed_tokens`.
     - Pass this list directly as `penetration` argument to data fetcher.

D. Data Fetch Layer Adjustment
8. In `fetch_daily_metrics_bulk_raw`:
   - Detect a list penetration argument where every element matches pattern `^[A-Za-z0-9]+_[A-Z]+$`.
   - If so, skip component expansion/normalization and assign:
     ```
     base_query["xconf_group"] = {"$in": penetration_list}
     ```
9. Preserve existing logic for non-suffixed penetrations.

E. Logging & Observability
10. Add operation log `PENETRATION_SUBTYPE_RESOLUTION` with:
    - run_id
    - base_penetration_raw
    - normalized_components
    - sub_type
    - suffixed_tokens
    - token_count
11. Add span attributes (if tracing enabled):
    - `subtype.active=true/false`
    - `subtype.token_count`
12. Include `penetration_sub_type_active` and `sub_type` in workflow summary / result metadata.

F. Safety & Feature Flag
13. Introduce env var `ATA_SUBTYPE_MODE=enabled|disabled` (default enabled only after verification). When disabled, ignore `sub_type_name`.
14. Guard code paths so rollout can be toggled without redeploy if issues arise.

G. Performance Safeguards
15. Pre-calculate suffixed token list once per VTC entry, reuse for both base and compare phases if identical.
16. Validate max token count (e.g., limit combined components to 12 to prevent pathological expansion; log warning and truncate if exceeded).

H. Backward Compatibility
17. If a VTC includes `sub_type_name` not in config:
    - Log once at INFO: unrecognized subtype.
    - Proceed with unsuffixed legacy path.

I. Documentation / Dev Notes
18. Update README / CLAUDE docs referencing permanent strict suffix handling.
19. Provide quick reference snippet for adding new sub-type: add to `penetration_map.json > sub_types`, no code change.

## 6. Testing Plan

Unit Tests:
1. Single penetration + subtype: LKG + POD → ["general_population_POD"].
2. Combined penetration: I1_I2_PP1 + POD → ["I1_POD","I2_POD","PP1_POD"].
3. Numeric base: "10" + FDX → ["general_population_FDX"].
4. Unknown subtype: "XYZ" → falls back (no suffixed tokens).
5. Gate wise override scenario still produces suffixed effective base.
6. Data fetch passes exact `$in` list (assert query built via mock).

Integration Tests:
7. Run feature (e.g., crashes) with synthetic daily_metrics containing only suffixed rows → ensure analysis completes.
8. Ensure absence of unsuffixed rows does not trigger early-exit false negative.

Performance Tests:
9. Measure memory usage pre/post for same dataset (should be ±1-2% variance).
10. Validate no increase in query count.

Edge Cases:
11. Mixed case subtype in VTC (“pod” vs “POD”) normalizes correctly.
12. Duplicate components after normalization (unlikely) deduplicated in suffixed list.

## 7. Rollout & Monitoring

Rollout Phases:
- Phase 1: Deploy with `ATA_SUBTYPE_MODE=disabled` (dark launch).
- Phase 2: Enable in staging; run regression suite.
- Phase 3: Enable in production for low-traffic feature (e.g., performance_metrics).
- Phase 4: Enable globally.

Monitoring Metrics / Logs:
- Count of analyses with `penetration_sub_type_active=true`.
- Average documents fetched per analysis (should not materially increase).
- Zero-data early exits where subtype active (watch for ingestion lag).
- Error rate in data fetch when subtype active.

Alert Conditions:
- >10% increase in average query duration when subtype active.
- Spike in “No documents found” for subtype-enabled runs while unsuffixed still available (ingestion mismatch).

Rollback Strategy:
- Set `ATA_SUBTYPE_MODE=disabled` → immediate reversion to legacy behavior without redeploy.

## 8. Sample Pseudocode Injection

```
sub_type_raw = vtc_entry.get("sub_type_name")
sub_type = normalize_sub_type(sub_type_raw)

if sub_type and subtype_mode_enabled():
    base_pen = determine_effective_base_penetration(...)
    components = (split_penetration(base_pen) if is_combined_penetration(base_pen) else [base_pen])
    norm_components = [normalize_penetration(c) for c in components]
    suffixed = build_suffixed_tokens(norm_components, sub_type)
    penetration_arg = suffixed
else:
    penetration_arg = legacy_penetration_value_or_list

data = data_fetcher.fetch_daily_metrics_bulk_enhanced(
    versions=all_versions,
    ...,
    penetration=penetration_arg
)
```

## 9. Acceptance Criteria

- Given a VTC with valid subtype, only suffixed `xconf_group` values are queried.
- Memory overhead stays within ±5% of baseline.
- Disabling subtype mode restores pre-change query behavior.
- All unit & integration tests for penetrations pass.
- Logging includes subtype resolution metadata for >95% of subtype-active runs.

## 10. Open Questions (Track & Resolve)

- Do any decision engines currently parse `xconf_group` expecting unsuffixed tokens? (Preliminary answer: No; they treat it as opaque filtering value.)
- Need retrospective backfill of suffixed rows in historical data? (If missing, analyses for older dates will legitimately early-exit.)
- Should subtype tokens be case-insensitive in stored data? (Assumed yes; we normalize to uppercase when building suffixed tokens.)

(End of Option A Extension)

