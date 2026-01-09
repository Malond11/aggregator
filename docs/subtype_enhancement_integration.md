# Sub-Type Enhancement — Technical Specification

Version: 1.0
Date: 2025-11-17

Purpose
-------
This specification describes the technical details of the penetration sub-type enhancement: how `sub_type_name` from VTC entries is validated, transformed and applied to query filters and downstream processing. It includes helper signatures, algorithms, integration points, test cases, and examples intended for implementers.

Terminology
-----------
- sub-type / subtype: one of the configured tokens (e.g., `ewan`, `mapt`, `pod`, `fdx`).
- suffix: the string appended to a normalized penetration token with underscore, e.g. `i1_ewan`.
- atomic penetration: single component penetration such as `I1`, `PP1`, or `general_population`.

Configuration
-------------
File: `shared/ATA/configuration/mappings/penetration_map.json`

- Key: `penetration_map` — mapping of raw tokens to normalized base tokens.
- Key: `sub_types` — array of allowed sub-type identifiers (lowercase). Example:

```json
"sub_types": ["ewan","mapt","pod","fdx"]
```

Design Goals
------------
- Strict suffix-only behavior: when a valid `sub_type_name` is present, only suffixed penetration tokens are used for filtering.
- Idempotent: applying suffix to an already-suffixed token must not double append.
- Case-insensitive validation for configured `sub_types`, normalization of suffix to lowercase for internal tokens.
- Minimal changes to existing pipeline: reuse `normalize_penetration` and filter-building code paths where possible.

Behavior and Rules
------------------
1. Extract `sub_type_name` from the VTC document (if present). Normalize with `.strip().lower()` and validate against configured `sub_types`.
2. When valid, transform each normalized atomic penetration into `<normalized>_<sub_type>`.
3. Numeric or unknown map values map to `general_population` before suffixing.
4. For combined penetrations (e.g., `I1_I2_PP1`), split on `_`, normalize each component individually, then apply suffix per component. Do not craft a fused combined token unless ingestion contains such entries.
5. Preserve idempotency: if token already ends with `_{sub_type}` (case-insensitive), leave unchanged.

Helper API (proposed signatures)
-------------------------------
All functions live in `shared/ATA/orchestration/penetration_utils.py`.

- load_penetration_map() -> Dict[str, str]
  - Loads `penetration_map` from JSON and returns a mapping (keys upper-case raw token -> normalized token string).

- load_sub_types() -> Set[str]
  - Returns set of allowed sub-types in lowercase.

- is_valid_sub_type(sub_type: Optional[str]) -> bool
  - Returns True if `sub_type` is non-empty and in configured set.

- apply_sub_type_suffix(value: str, sub_type: Optional[str]) -> str
  - Idempotent: returns `value` if no `sub_type` or `value` already suffixed.
  - Behavior examples:
    - `apply_sub_type_suffix('i1', 'ewan')` -> `'i1_ewan'`
    - `apply_sub_type_suffix('general_population', 'mapt')` -> `'general_population_mapt'`
    - `apply_sub_type_suffix('i1_ewan', 'ewan')` -> `'i1_ewan'`

- normalize_penetration(penetration: str) -> str
  - Existing function; enhance to detect and preserve suffix when present. If suffix present and valid, split and normalize base part, then re-append suffix.

- normalize_penetration_components(raw_penetration: str) -> List[str]
  - Splits combined penetration tokens, normalizes each component (numbers → `general_population`, mapping via `penetration_map`), returns list of atomic normalized tokens (lowercase base tokens).

- normalize_with_sub_type(raw_penetration: str, sub_type: Optional[str]) -> List[str]
  - Calls `normalize_penetration_components`, then if `sub_type` is valid, returns suffixed forms for each atomic token.

Algorithm: build_penetration_filter_sets (sketch)
------------------------------------------------
Input: `vtc_entry` (dict), returns object with `base_filters`, `compare_filters`, and `sub_type`.

1. Extract `base_penetration`, `current_penetration`, `comparison_type`, and `sub_type_name` from VTC.
2. Normalize sub_type: `st = sub_type_name.strip().lower()`; if not `is_valid_sub_type(st)`, set `st = None` and warn at debug level.
3. Determine effective base/compare penetrations (existing gate-wise override logic unchanged).
4. base_filters = normalize_with_sub_type(effective_base_penetration, st)
5. compare_filters = normalize_with_sub_type(effective_compare_penetration, st)
6. Deduplicate lists while preserving order and return.

Normalization details
---------------------
- `normalize_penetration_components('I1_I2_PP1')` -> `['i1','i2','pp1']`
- `normalize_penetration_components('25')` -> `['general_population']`
- After suffixing with `pod`: `['i1_pod','i2_pod','pp1_pod']`

Examples
--------
- VTC: `{base_penetration: 'LKG', sub_type_name: 'POD'}`
  - `normalize_with_sub_type('LKG','pod')` -> `['general_population_pod']`

- VTC: `{current_penetration: 'I1_I2_PP1', sub_type_name: 'EWAN'}`
  - `normalize_with_sub_type('I1_I2_PP1','ewan')` -> `['i1_ewan','i2_ewan','pp1_ewan']`

Edge Cases
----------
- Already suffixed tokens: preserve and do not double-append.
- Unknown `sub_type_name`: log warning and ignore (no suffix applied).
- Whitespace/case variations in `sub_type_name`: `.strip().lower()` used for validation.

Integration Touch Points
------------------------
- `shared/ATA/orchestration/workflow_coordinator.py`
  - Extract `sub_type_name` and include in initial context:
    - `initial_context['sub_type'] = st` (lowercase or None)
  - When building filters, call `normalize_with_sub_type(..., st)`.

- `shared/ATA/data_layer/data_fetcher.py`
  - When building `xconf_group` filters, accept a `sub_type` parameter and use `apply_sub_type_suffix` if filter values are pre-normalized.

- `shared/ATA/ata_result_schema.py`
  - Record `sub_type` in result metadata (if present) so downstream users can identify cohorted results.

Testing Plan
------------
- Unit tests for `penetration_utils`:
  - `test_normalize_components_combined`
  - `test_numeric_to_general_population`
  - `test_apply_sub_type_suffix_idempotent`
  - `test_normalize_with_sub_type`

- Coordinator unit tests:
  - `test_prepare_initial_context_includes_sub_type`
  - `test_gate_wise_override_with_sub_type`

- Integration tests:
  - Simulate VTC with `sub_type_name` and combined penetrations; validate `data_fetcher` query includes suffixed `xconf_group` values and aggregated outputs reference suffixed groups.

Rollout and Operational Notes
-----------------------------
- Ensure `daily_metrics` ingestion produces suffixed `xconf_group` entries for desired sub-types before enabling strict queries, otherwise queries will return empty results.
- Add monitoring logs when a valid `sub_type` returns zero matched documents.
- Adding a new `sub_type` requires updating the JSON `sub_types` array and adding unit tests.

Acceptance Criteria
-------------------
- `normalize_with_sub_type` returns only suffixed tokens when `sub_type` is valid.
- No double-suffixing.
- Backward compatibility maintained when `sub_type` is missing or invalid.

Files Changed / References
--------------------------
- `shared/ATA/configuration/mappings/penetration_map.json` — `sub_types` array
- `shared/ATA/orchestration/penetration_utils.py` — new helpers and enhancements
- `shared/ATA/orchestration/workflow_coordinator.py` — pass/expose `sub_type` in context
- `shared/ATA/data_layer/data_fetcher.py` — accept `sub_type` and build suffixed filters
- `shared/ATA/ata_result_schema.py` — persist `sub_type` metadata

Contact
-------
For questions about the spec or implementation details, contact the ATA engineering team.

