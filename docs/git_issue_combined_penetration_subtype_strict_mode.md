# Issue: Combined penetration with subtype strict mode mis-aggregation

## Issue Type
🐛 Bug Fix

## Priority
🔴 High – P1

## Component
`shared/ATA/orchestration/penetration_utils.py`
`shared/ATA/orchestration/penetration_aggregator.py`
`shared/ATA/orchestration/penetration_orchestrator.py`
`shared/ATA/orchestration/coordinators/all_issues_error_compare_workflow_coordinator.py`
`shared/ATA/orchestration/coordinators/app_errors_workflow_coordinator.py`
`shared/ATA/orchestration/coordinators/speed_test_workflow_coordinator.py`
`shared/ATA/orchestration/coordinators/storm_ready_workflow_coordinator.py`
`shared/ATA/orchestration/coordinators/tune_metrics_success_rate_workflow_coordinator.py`
`shared/ATA/orchestration/coordinators/web_config_workflow_coordinator.py`

---

## Summary

Combined penetrations with subtype suffixes (for example `I1_POD_I2_POD`) were not being recognized or aggregated correctly, leading to incorrect compare-side affected counts for features that rely on combined penetration aggregation (notably `all_issues_error_compare`).

---

## Problem Description

### Affected Scenarios
- **Features**: `all_issues_error_compare` (primary), plus any feature using combined penetrations with subtype strict mode and the shared `PenetrationOrchestrator`.
- **Context**: Post-release comparisons using strict subtype mode with `sub_type_name="POD"` and combined penetrations such as `I1_I2`.
- **Impact**: ATA results showed inflated or incorrect `compare_affected_count` and `compare_device_count` for combined markers; mapping validation in `tests/test_runner.py` reported mismatches between daily_metrics and ATA counts.

### Symptoms
- For a VTC with `current_penetration="I1_I2"` and `sub_type_name="POD"`, daily_metrics had:
  - `I1_POD` with 1 device for `RF_ERROR_erouter_ip_loss`.
  - `I2_POD` with 0 devices.
- ATA results for the combined penetration slice reported `compare_device_count=3` and other mismatched counts.
- `tests/test_runner.py --feature all_issues_error_compare --date 2025-11-16` initially showed 14/28 compare mappings mismatched.

### Evidence
Key behaviors observed before the fix:
- `is_combined_penetration("I1_POD_I2_POD")` returned `False`.
- `split_penetration("I1_POD_I2_POD")` produced noisy tokens like `"I1", "POD", "I2", "POD"` instead of component base tokens.
- The `all_issues_error_compare` coordinator passed `tag_type=pen_context.tag_name` to `iterate_penetration_components` even when `tag_active=False`, causing tag-qualified filters to be used instead of subtype filters.
- `penetration_aggregator.aggregate_penetration_metrics` summed `device_reported` and related counts but did not include the `count` column used by the all_issues pipelines.

---

## Root Cause Analysis

1. **Subtype suffix handling for combined tokens**
   - The shared penetration helpers treated tokens like `I1_POD_I2_POD` as simple strings because suffix-aware stripping was only applied to individual tokens, not to pre-suffixed combined sequences.
   - As a result, `is_combined_penetration` and `split_penetration` were operating on already suffixed combined strings, failing to extract clean component base tokens (`I1`, `I2`).

2. **Tag vs subtype precedence when iterating components**
   - `PenetrationOrchestrator.iterate_penetration_components` has a `tag_type` parameter; if non-None, it always builds tag-qualified tokens via `build_tag_qualified_tokens` and bypasses subtype logic.
   - Several coordinators, including `AllIssuesErrorCompareWorkflowCoordinator`, were forwarding `tag_type=pen_context.tag_name` for component iteration even when `pen_context.tag_active` was `False` (for example, tag_name=`"organic"` not present in `tag_types`).
   - That caused component filters to be built in “tag mode” instead of “subtype mode”, so filters like `I1_POD`, `I2_POD` were replaced with unresolvable tag-qualified values, dropping valid rows.

3. **Aggregator missing the `count` column**
   - `aggregate_penetration_metrics` correctly summed several device/occurrence columns but omitted the `count` column.
   - For `all_issues_error_compare`, mapping validation uses `count` as the device count field, so aggregated compare rows had under-counted values even after component-level filtering was correct.

---

## Solution

### Fix Summary
- Make subtype/tag suffix stripping robust for pre-suffixed combined tokens (`I1_POD_I2_POD` style) so combined penetrations are detected and split correctly.
- Ensure all coordinators only pass `tag_type` into `PenetrationOrchestrator.iterate_penetration_components` when the tag is actually active (`tag_active=True`), allowing subtype strict mode to remain the primary filter mechanism otherwise.
- Include the `count` column in the aggregator’s sum logic so combined slices have correctly aggregated counts for mapping and metrics.

### Implementation Details

#### 1. Suffix-aware combined penetration handling

In `penetration_utils.py` we introduced generic suffix-stripping helpers and updated combined detection/splitting to operate on suffix-stripped tokens:

```python
def _strip_suffix_tokens(value: Optional[str], suffixes: Iterable[str]) -> str:
    if not value:
        return ""
    token = str(value).strip()
    if not token or "_" not in token:
        return token

    pattern = r"(?:_" + "|_".join(re.escape(s) for s in suffixes) + r")(?:_|$)"
    return re.sub(pattern, "_", token, flags=re.IGNORECASE).strip("_")

def _strip_all_known_sub_type_suffixes(value: Optional[str]) -> str:
    return _strip_suffix_tokens(value, load_sub_types())

def _strip_all_known_tag_suffixes(value: Optional[str]) -> str:
    return _strip_suffix_tokens(value, load_tag_types())

def is_combined_penetration(value: Optional[str]) -> bool:
    if not value:
        return False
    cleaned = _strip_all_known_tag_suffixes(_strip_all_known_sub_type_suffixes(value))
    return "_" in str(cleaned).strip()

def split_penetration(value: Optional[str]) -> List[str]:
    if not value:
        return []
    cleaned = _strip_all_known_tag_suffixes(_strip_all_known_sub_type_suffixes(value))
    return [token for token in str(cleaned).split("_") if token]
```

`build_penetration_filter_sets` and `get_component_filter_sequence` were also updated to strip all known subtype/tag suffixes before splitting into components so that base components (`"I1"`, `"I2"`) stay clean and component metadata is built on canonical base tokens.

#### 2. Prevent tag-type from overriding subtype filters when tag is inactive

We adjusted all coordinators that call `iterate_penetration_components` to only pass `tag_type` when the tag is actually active:

**all_issues_error_compare coordinator (already fixed earlier):**

```python
component_results = self.penetration_orchestrator.iterate_penetration_components(
    components=pen_context.base_components,
    sub_type=pen_context.sub_type_name,
    fetch_callback=_fetch_base_component,
    run_id=run_id,
    vtc_id=vtc_id,
    context="base",
    tag_type=pen_context.tag_name if pen_context.tag_active else None,
)
```

**app_errors coordinator:**

```python
base_records = self._fetch_app_errors_records(
    version=base_version,
    version_date=base_date,
    partner=partner,
    window_days=actual_base_window,
    vtc_entry=vtc_entry,
    filters=pen_context.base_fetch_filters,
    components=pen_context.base_components,
    sub_type=pen_context.sub_type_name,
    tag_type=pen_context.tag_name if pen_context.tag_active else None,
    is_base=True,
    is_combined=pen_context.is_base_combined,
    run_id=run_id,
    vtc_id=vtc_id,
)

compare_records = self._fetch_app_errors_records(
    # ...
    sub_type=pen_context.sub_type_name,
    tag_type=pen_context.tag_name if pen_context.tag_active else None,
    is_base=False,
    is_combined=pen_context.is_compare_combined,
    # ...
)
```

**speed_test coordinator:**

```python
component_frames = self.penetration_orchestrator.iterate_penetration_components(
    components=list(components),
    sub_type=sub_type,
    fetch_callback=lambda component_filters, component_label: _fetch_frame(
        component_filters,
        component_label,
        allow_fallback=False,
    ),
    run_id=run_id,
    vtc_id=str(vtc_entry.get("_id", "unknown")),
    context=role,
    tag_type=pen_context.tag_name if pen_context.tag_active else None,
)
```

**storm_ready coordinator:**

```python
tag_type = pen_context.tag_name if pen_context.tag_active else None

component_results = self.penetration_orchestrator.iterate_penetration_components(
    components=components,
    sub_type=sub_type,
    fetch_callback=_fetch_callback,
    run_id=run_id or "storm_ready",
    vtc_id=vtc_entry.get("_id", "unknown"),
    context=data_source,
    tag_type=tag_type,
)
```

**tune_metrics_success_rate coordinator:**

```python
tag_type = (
    penetration_context.get("tag_name")
    if penetration_context.get("tag_active")
    else None
)

component_results = self.penetration_orchestrator.iterate_penetration_components(
    components=base_components,
    sub_type=sub_type,
    fetch_callback=_fetch_component,
    run_id=run_id,
    vtc_id=vtc_id,
    context="base",
    tag_type=tag_type,
)
```

**web_config coordinator:**

```python
sub_type = pen_context.sub_type_name
tag_type = pen_context.tag_name if pen_context.tag_active else None

component_results = orchestrator.iterate_penetration_components(
    components=components_raw,
    sub_type=sub_type,
    fetch_callback=_component_fetch,
    run_id=run_id,
    vtc_id=vtc_identifier,
    context=source_normalized,
    tag_type=tag_type,
)
```

This ensures tag-qualified filtering only activates when a recognized tag type (for example `GPON`) is actually configured and `tag_active=True`, leaving subtype strict mode as the consistent default.

#### 3. Include `count` in aggregation for combined penetrations

In `penetration_aggregator.aggregate_penetration_metrics` we extended the sum loop to include the `count` column:

```python
for sum_candidate in ["total_reported", "reported_count", "device_count", "count"]:
    if (
        sum_candidate in marker_data.columns
        and sum_candidate in aggregated_row.index
    ):
        aggregated_row[sum_candidate] = marker_data[sum_candidate].sum()
```

This keeps `count` consistent with the other device/occurrence columns during combined aggregation, so mapping validation sees the correct values.

---

## Tests & Validation

- **Unit tests**
  - `venv/bin/python -m pytest tests/unit/test_penetration_subtype_combined_modes.py`
  - `venv/bin/python -m pytest tests/unit/test_penetration_orchestrator.py`

- **Feature / pipeline tests**
  - `venv/bin/python tests/test_runner.py --feature all_issues_error_compare --date 2025-11-16`
  - Mapping validation now reports:
    - Base mapping: `7/7` matched.
    - Compare mapping: `28/28` matched.

All tests are passing after the changes.

---

## Impact

- **Features affected**:
  - Directly: `all_issues_error_compare`, `app_errors`, `speed_test`, `storm_ready`, `tune_metrics_success_rate`, `web_config`.
  - Indirectly: Any future feature that uses `PenetrationOrchestrator.iterate_penetration_components` with subtype strict mode and optional tag types.
- **Risk level**: Medium
  - Behavior change is targeted to combined penetrations with subtype/tag suffixes and to `tag_type` handling when `tag_active=False`.
  - Shared utilities are covered by focused unit tests; all_issues pipeline is covered by the file-based test runner.
- **Backward compatibility**: Maintained
  - Simple (non-combined) penetrations keep reusing precomputed daily_metrics percentages where valid.
  - Combined penetrations continue to use recomputed percentages from aggregated counts and VTC totals; only the correctness of component identification and `count` aggregation changed.

---

## Files Modified

- `shared/ATA/orchestration/penetration_utils.py`
- `shared/ATA/orchestration/penetration_aggregator.py`
- `shared/ATA/orchestration/penetration_orchestrator.py`
- `shared/ATA/orchestration/coordinators/all_issues_error_compare_workflow_coordinator.py`
- `shared/ATA/orchestration/coordinators/app_errors_workflow_coordinator.py`
- `shared/ATA/orchestration/coordinators/speed_test_workflow_coordinator.py`
- `shared/ATA/orchestration/coordinators/storm_ready_workflow_coordinator.py`
- `shared/ATA/orchestration/coordinators/tune_metrics_success_rate_workflow_coordinator.py`
- `shared/ATA/orchestration/coordinators/web_config_workflow_coordinator.py`
- Tests: `tests/unit/test_penetration_subtype_combined_modes.py`, `tests/unit/test_penetration_orchestrator.py`

---

## Resolution
- **Status**: ✅ Fixed
- **Branch**: `fix/subtype-aggregated-groups`
- **Commit**: _[fill in final commit SHA when available]_ 
- **Tested**: Local unit tests and `tests/test_runner.py` mapping validation for `all_issues_error_compare`.

---

## Follow-Up
- [ ] Monitor other subtype-enabled features (app_errors, speed_test, storm_ready, tune_metrics_success_rate, web_config) with real VTCs that use combined penetrations and tags to ensure no regressions.
- [ ] Consider adding file-based mapping tests for additional features that use combined penetrations with subtype strict mode.
