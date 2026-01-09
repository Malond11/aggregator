# Issue: Web Config Combined Penetrations Drop Fingerprint Parameters

## Issue Type
🐛 Bug Fix

## Priority
🔴 High – P1

## Component
`shared/ATA/business_logic/web_config/metrics_calculator.py`
`shared/ATA/business_logic/web_config/decision_engine.py`
`shared/ATA/business_logic/web_config/hierarchical_reconstructor.py`
`tests/unit/test_web_config_metrics_calculator.py`
`tests/unit/test_web_config_hierarchical_reconstructor.py`

---

## Summary
Combined-penetration slices in `web_config` overwrote numeric fingerprint parameters with the root marker name (`web_config`). When SmartHierarchyFixer is skipped or when per-component hierarchies are exported directly, downstream consumers receive duplicate marker labels instead of stable fingerprints, mirroring the crashes issue documented in GitHub issue #30.

---

## Problem Description
- Metrics calculator hard-coded `parameter` to "web_config" when emitting metric rows, so identifiers derived from `metric_path` (e.g., telemetry/301/12345) were lost.
- Decision engine propagated that incorrect value, meaning marker decisions and stored parameters lacked fingerprint tokens even when the metrics layer produced them.
- Hierarchical reconstructor inserted string tokens verbatim, so combined penetrations surfaced multiple child nodes all labeled with the root marker instead of numeric fingerprint IDs.
- Result: duplicated hierarchy entries, broken correlators, and the same corruption that previously hit crashes once SmartHierarchyFixer was bypassed.

---

## Root Cause Analysis
1. `_process_web_config_data_separated` and `_process_hierarchical_web_config_data` both assign `'parameter': 'web_config'` for every metric entry.
2. `_calculate_marker_decision` never attempted to recover a fingerprint token from `metric_path`, so it carried the already-corrupted value forward.
3. `WebConfigHierarchicalReconstructor` did not normalize numeric strings, so even if digits survived they stayed as strings and duplicated nodes when SmartHierarchyFixer tried to consolidate.

---

## Solution
- Added `_derive_parameter_from_metric_path` in `metrics_calculator` to extract the last segment of `metric_path` and convert digits to integers; used this helper everywhere metrics are emitted.
- Updated `WebConfigDecisionEngine` to keep the existing `parameter` when available or derive it from `metric_path`, guaranteeing marker decisions retain fingerprint IDs.
- Enhanced `WebConfigHierarchicalReconstructor` with `_normalize_parameter_value`, normalizing both root and child parameters so numeric fingerprints remain integers across the hierarchy.
- Added unit tests ensuring aggregated metrics preserve parameters and hierarchies normalize numeric identifiers.

---

## Tests & Validation
- `./venv/bin/python -m pytest tests/unit/test_web_config_metrics_calculator.py`
- `./venv/bin/python -m pytest tests/unit/test_web_config_hierarchical_reconstructor.py`
- `./venv/bin/python -m pytest tests/unit/test_workflow_coordinator_penetration.py`

---

## Status
⏳ In Progress

## Resolution
- **Status**: ⏳ In Progress

---

## Follow-Up
- Monitor Lambda exports once deployed to confirm downstream hierarchy consumers receive unique fingerprints.
- Consider auditing other hierarchical features that still hard-code marker names in their metric entries.
