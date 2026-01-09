# Test Data: all_issues_error_compare

## Purpose
This test data validates the mapping of device_reported counts from daily metrics to ATA results.

## Structure

```
all_issues_error_compare/
├── vtc/
│   └── vtc.json              # VTC entry with version comparison details
└── daily_metrics/
    ├── daily_metrics_base_2025-10-21.json     # Base version (8.1p8s2)
    └── daily_metrics_compare_2025-10-21.json  # Compare version (8.1p8s3)
```

## Key Test Scenario

**What it tests:**
- Sub-type normalization (general_population_POD → general_population_pod)
- Version mapping (base vs compare)
- Device count aggregation across 107 parameters

**Expected Result:**
- All 107 parameters should have matching device_reported counts
- Base version: 107/107 matched
- Compare version: 107/107 matched

## Running the Test

```bash
python tests/test_runner.py --feature all_issues_error_compare --date 2025-10-21
```

## Validation Checks

For each of the 107 parameters (e.g., SYS_INFO_HeartBeat, WIFI_INFO_PODLinkChanged, etc.):

1. **Base Mapping:**
   - Source: `daily_metrics_base_2025-10-21.json` → `parameters.{param}.metrics.device_reported`
   - Expected in ATA: `base_affected_count` matches exactly

2. **Compare Mapping:**
   - Source: `daily_metrics_compare_2025-10-21.json` → `parameters.{param}.metrics.device_reported`
   - Expected in ATA: `latest_affected_count` matches exactly

## Known Good State

With the penetration sub-type normalization fix (October 24, 2025):
- ✅ All parameters map correctly
- ✅ Sub-types are normalized (POD → pod)
- ✅ Version detection works for both base and compare
- ✅ No mismatches reported

---
Last Updated: October 24, 2025
