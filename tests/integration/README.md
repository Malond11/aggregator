# Integration Test Suite (Phase P7) - Penetration Sub-Type Suffixing

## 1. Purpose

Phase P7 extends the penetration sub-type suffixing work (Phases P1–P6) from unit-level validation into synthetic end-to-end integration coverage. The goal is to verify that suffixed penetration groups (e.g. `i1_ewan`, `general_population_fdx`) propagate correctly through:
- Filter set construction (`build_penetration_filter_sets`)
- DataFrame normalization (`normalize_xconf_value`)
- Filtering logic (`filter_by_penetration`)
- Strict suffix-only behavior (merged legacy mode removed in Phase P9)
- Logging and observability (`penetration_context_resolved` events)

This directory holds synthetic, database-independent integration tests that exercise realistic orchestration paths without requiring a live MongoDB or AWS Lambda runtime.

## 2. Scope

What IS covered:
- Synthetic VTC entry construction (minimal fields required for filter resolution)
- Penetration filter derivation under permanent strict (suffix-only) mode
- Normalization behavior for:
  - Symbolic heads (I1, I2)
  - Numeric heads (25 → `general_population`)
  - Aliases mapping to `general_population` (LKG, GP)
  - Already suffixed tokens (e.g. `i1_ewan`)
  - Mixed case and defensive underscore scenarios
- Structured logging capture for penetration context resolution

What IS NOT yet covered (future extension):
- Full `WorkflowCoordinator` execution
- Hierarchical feature metrics (speed_test, web_config, etc.)
- Storage layer persistence (`automated_threshold_analysis`)
- Performance metrics aggregation
- Real query count reduction assertions

## 3. File Inventory

- `test_penetration_subtype_integration.py`  
  Synthetic integration test harness for Phase P7. Uses fabricated data sets rather than live collections.

(Future additions may include: `test_workflow_coordinator_synthetic.py`, `fixtures/`, `mocks/` directories.)

## 4. Test Strategy

| Aspect | Strategy | Rationale |
|--------|----------|-----------|
| Global state manipulation | Use config file only (`penetration_map.json` with `sub_types` list) | Eliminates test-time global mutation; mirrors production strict mode |
| Synthetic data | Build in-memory DataFrame simulating rows from `daily_metrics` | Prevent external dependencies |
| Logging capture | Monkeypatch `log_operation` | Validate observability without CloudWatch |
| Enforcement modes | (Removed) Permanent strict mode | Legacy merge behavior deprecated in Phase P9 |
| Numeric + suffix mapping | Use `25_ewan`, `25` | Ensure fallback to `general_population_<suffix>` |
| Aliases | Use `LKG_fdx`, `GENERAL_POPULATION_FDX` | Validate alias canonicalization |

## 5. Running the Tests

From repository root (ensure dependencies installed):
```
pytest -q tests/integration/test_penetration_subtype_integration.py
```

To run all tests (unit + integration):
```
pytest -q
```

Optional verbose mode:
```
pytest -vv
```

## 6. Synthetic Data Design

Each row mimics essential `daily_metrics` columns:
- `metrics_date` – ISO date/time string
- `xconf_group` – Raw penetration token (suffixed / unsuffixed / mixed case)
- `metric_value` – Arbitrary numeric payload (not analyzed here)

Data diversity ensures coverage of edge normalization and filtering paths:
- Plain symbolic (`I1`, `I2`)
- Suffixed symbolic (`I1_EWAN`, `i2_pod`)
- Numeric (`25`) and suffixed numeric (`25_EWAN`)
- Aliased general population (`LKG_fdx`, `GENERAL_POPULATION_FDX`)
- Non-subtype underscore (`I1_internal`)

## 7. Key Behaviors Validated

1. Strict Suffix Mode (permanent):
   - Unsuffixed forms excluded when suffixed counterpart exists.
2. (Removed) Merge Mode (legacy unsuffixed + suffixed) – deprecated in Phase P9:
   - Both suffixed and unsuffixed tokens retained.
3. Numeric + Suffix:
   - `25_ewan` → `general_population_ewan`
4. Alias + Suffix:
   - `LKG_fdx` → `general_population_fdx`
5. Defensive Underscore Handling:
   - `I1_internal` remains `i1_internal` (tail not a valid subtype).
6. Logging:
   - `penetration_context_resolved` includes `sub_type`, `base_filters`, `compare_filters`, `subtype_strict_mode`.

## 8. Logging & Observability

The integration test monkeypatches the structured logging function to capture only penetration context events. Expected fields:
- `feature`
- `run_id`
- `sub_type`
- `base_filters`
- `compare_filters`
- `effective_base`
- `effective_compare`
- `subtype_strict_mode` (always True; indicates permanent strict suffixing)

Future Phase P7 extension may also validate:
- Zero-match warning emission from `filter_by_penetration` when filtering yields no rows.
- Query performance summary (once integrated with a mock `DataFetcher`).

## 9. Extensibility Plan

Planned enhancements after initial Phase P7 completion:
| Milestone | Addition | Value |
|-----------|----------|-------|
| P7a | Mock ConnectionManager + collections | Simulated end-to-end workflow without external DB |
| P7b | WorkflowCoordinator synthetic test | Validate penetration propagation through full pipeline |
| P7c | Hierarchical feature scenario | Ensure subtype filters impact nested metrics selection |
| P7d | Zero-match integration test | Observability for empty cohort edge cases |
| P7e | Performance regression harness | Confirm no extra normalization overhead beyond expectation |

## 10. Mocking Guidelines (Future)

When extending to full coordinator tests:
- Replace collection access methods with in-memory lists/dicts.
- Provide an adapter for `ConnectionManager.get_daily_metrics_collection()` returning a stub with `find()` executing filtering on a preloaded list.
- Keep penetration logic real; mock only persistence and external I/O.

## 11. Troubleshooting

| Symptom | Possible Cause | Resolution |
|---------|----------------|-----------|
| Test fails on expected filter sets | Out-of-date penetration map | Verify `_PENETRATION_MAP` fixture logic |
| Suffix unexpectedly missing | Missing or misconfigured `sub_types` list in mapping file | Ensure `penetration_map.json` includes `"sub_types": ["ewan","mapt","pod","fdx"]` (reload if tests use cached state) |
| Numeric mapping mismatch | Head treated as non-numeric due to appended segment | Confirm token format (`25_ewan` vs `25_extra_ewan`) |
| Logging capture empty | Monkeypatch not applied | Check `capture_log_operations` fixture usage |
| Aliased general_population not remapped | Missing alias in mapping | Extend penetration map with expected alias key |

## 12. Performance Considerations

Although synthetic, tests model realistic normalization patterns. Real-world performance remains dominated by:
- Bulk fetch query count reduction (already optimized elsewhere).
- O(1) normalization operations per row (string splitting + map lookups).
Phase P7 tests should not introduce measurable overhead.

## 13. Conventions

- Keep integration tests deterministic (no randomization).
- Avoid broad monkeypatching beyond logging.
- Each test documents rationale in docstring.
- Prefer explicit assertions over implicit truthiness checks for clarity.

## 14. Contribution Guidelines

When adding new integration scenarios:
1. Use existing fixture patterns (`configure_globals`, synthetic builders).
2. Add descriptive docstrings with scenario intent.
3. Ensure new tests do not depend on external services.
4. If introducing mocks for coordinator testing, isolate them in a `mocks/` subdirectory.

## 15. Next Steps After Phase P7

1. Validate in staging with real suffixed penetration tokens present in `daily_metrics`.
2. Confirm `penetration_context_resolved` logs are queryable and subtype dimension is usable for dashboards.
3. Monitor for zero-match warnings to catch misconfigured subtype adoption cohorts.
4. Prepare PR summarizing Phases P4–P7 changes (include README references).
5. Plan rollout & monitoring (Phase P8) before optional cleanup (Phase P9).

---

Maintainers: Update this README as integration coverage expands beyond the initial synthetic tests. Keep a changelog section if significant evolution occurs.
