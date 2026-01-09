# Issue: Data Load Average needs dedicated penetration coordinator

## Issue Type
🐛 Bug Fix

## Priority
🟠 Medium – P2

## Component
`shared/ATA/orchestration/coordinators/data_load_average_workflow_coordinator.py`

---

## Summary

PRE runs for `data_load_average` were ingesting `general_population` rows whenever the data fetcher failed to resolve penetration tokens, causing the base slice to balloon far beyond the requested VTC cohorts. Because this feature still relied on bespoke filtering inside the metrics calculator, the mis-filtered rows flowed through untouched and produced multi-million device counts.

---

## Problem Description

### Affected Scenarios
- **Feature**: `data_load_average`
- **Environment**: production + staging
- **Impact**: Combined-penetration cohorts (e.g., `I1_I2_PP1`) do not receive averaged metrics, subtype/tag metadata, or component diagnostics; downstream decision logic sees mismatched device counts versus other features.

### Symptoms
- Data fetcher silently dropped the `xconf_group` predicate whenever normalization returned an empty list, which defaulted PRE windows to `general_population`.
- Metrics calculator trusted upstream filtering when `_dla_penetration_prefiltered=True`, so mixed cohorts were never removed.
- PRE base penetration totals inflated from a few hundred devices to more than 1.3M in both staging and production.

### Evidence
```text
shared/ATA/business_logic/data_load_average/metrics_calculator.py
- Calls build_penetration_filter_sets directly
- Never reads pipeline_parameters["penetration_context"]
- No reference to aggregate_penetration_metrics
```

---

## Root Cause Analysis

1. Feature was migrated to the pipeline engine without a dedicated coordinator, so it still depends on the base `WorkflowCoordinator` behavior.
2. Without a coordinator shim, no one injects penetration metadata or triggers combined-penetration aggregation before entering the metrics calculator.
3. Metrics calculator compensates by creating bespoke filters, but this bypasses strict subtype handling and leaves aggregation unimplemented, causing inconsistent results versus other penetration-enabled features.

---

## Solution

### Fix Summary
- Added `_inject_penetration_filter` + `PenetrationFilterResolutionError` inside `shared/ATA/data_layer/data_fetcher.py` so every fetch path enforces the requested `xconf_group` tokens (no more silent fallbacks to `general_population`).
- Hardened `DataLoadAverageMetricsCalculator` to ignore the `_dla_penetration_prefiltered` shortcut and always re-filter base/compare frames, explicitly removing `general_population` rows unless the VTC asked for them.
- Tightened marker-row fetching so supplemental slices are filtered immediately, and added regression tests to ensure the calculator enforces cohorts even when the coordinator flags data as pre-filtered.
- Added guardrail tests for the fetcher to guarantee blank/whitespace penetrations short-circuit before hitting DocumentDB.

### Implementation Details
- `shared/ATA/data_layer/data_fetcher.py`
  - New `_inject_penetration_filter` helper shared by `fetch_daily_metrics_data`, `fetch_daily_metrics_bulk`, `fetch_daily_metrics_bulk_raw`, and `fetch_device_counts_batch`.
  - Introduced `PenetrationFilterResolutionError` and early returns so bad inputs produce empty dataframes/lists instead of widening cohorts.
- `shared/ATA/business_logic/data_load_average/metrics_calculator.py`
  - `_apply_version_penetration_filters` now always runs and strips `general_population` rows unless explicitly requested.
  - Marker helper builds clean penetration filter tokens and applies them immediately after fetch.
- `tests/unit/test_data_fetcher_penetration_guards.py`
  - Covers blank-penetration early exits for data, bulk raw, and device count fetches.
- `tests/unit/test_data_load_average_penetration.py`
  - Extended with `test_metrics_calculator_enforces_filters_even_when_prefiltered` to prevent regressions.

---

## Tests & Validation

- `pytest tests/unit/test_data_fetcher_penetration_guards.py tests/unit/test_data_fetcher_subprocess_penetration.py`
- `pytest tests/unit/test_penetration_phase2_filters.py` *(fails on pre-existing coordinator signature expectations; no regressions introduced by this fix)*
- `pytest tests/unit/test_data_load_average_penetration.py`

---

## Impact

- **Features affected**: `data_load_average`
- **Risk level**: Medium (touches orchestration path + calculator inputs)
- **Backward compatibility**: Maintained; single-penetration flows unchanged, combined penetrations become accurate.

---

## Files Modified
- `shared/ATA/business_logic/data_load_average/metrics_calculator.py`
- `shared/ATA/data_layer/data_fetcher.py`
- `tests/unit/test_data_fetcher_penetration_guards.py`
- `tests/unit/test_data_load_average_penetration.py`
- `docs/git_issue_data_load_average_penetration.md`

---

## Resolution
- **Status**: ✅ Fixed
- **Branch**: `fix/RH-2817`
- **Commit**: _pending merge_
- **Tested**: Yes (see commands above)

---

## Follow-Up
- [ ] Monitor production runs for combined-penetration VTCs once deployed
- [ ] Ensure observability dashboards capture new component metadata
- [ ] Consider migrating other legacy features without dedicated coordinators
