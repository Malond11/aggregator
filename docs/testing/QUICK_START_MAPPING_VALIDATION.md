# Quick Start: Mapping Validation

## What Is This?

A built-in test that automatically verifies `device_reported` counts from your test data files correctly map to ATA analysis results. Catches version mapping bugs instantly.

## 5-Second Test

```bash
cd ATA_Workspace
python tests/test_runner.py --feature all_issues_error_compare --date 2025-10-21
```

## What You'll See

### ✓ Success (Everything Mapped Correctly)

```
================================================================================
VALIDATING AFFECTED COUNTS (Mapping Test)
================================================================================
Parameters Checked: 107
Base Version Mapping:
  ✓ Matched: 107/107
Compare Version Mapping:
  ✓ Matched: 107/107

================================================================================
✓ TEST PASSED: all_issues_error_compare
================================================================================
```

**Meaning**: All 107 parameters had perfect `device_reported` count matches between:
- Base daily metrics → ATA `base_affected_count`
- Compare daily metrics → ATA `latest_affected_count`

### ✗ Failure (Mapping Issues Detected)

```
================================================================================
VALIDATING AFFECTED COUNTS (Mapping Test)
================================================================================
Parameters Checked: 107
Base Version Mapping:
  ✓ Matched: 105/107
  ✗ Mismatched: 2
Compare Version Mapping:
  ✓ Matched: 107/107

⚠ MAPPING MISMATCHES FOUND (2):
  - SYS_INFO_HeartBeat (base): expected=1485, actual=0, diff=-1485
  - WIFI_INFO_PODLinkChanged (base): expected=567, actual=0, diff=-567

================================================================================
✗ TEST FAILED: all_issues_error_compare
================================================================================
```

**Meaning**: 2 parameters didn't map correctly for base version. Actual count is 0 when it should be 1485 and 567.

## Common Issues & Fixes

### Issue 1: All Counts Are Zero

**Symptom:**
```
⚠ MAPPING MISMATCHES FOUND (107):
  - SYS_INFO_HeartBeat (base): expected=1485, actual=0, diff=-1485
  - SYS_ERROR_WCConnFail (base): expected=234, actual=0, diff=-234
  ... all parameters show actual=0
```

**Likely Causes:**
1. **Case sensitivity** - `xconf_group: "general_population_POD"` vs `"general_population_pod"`
2. **Version mismatch** - VTC has `"8.1p8s2"` but daily metrics has `"CGM4331COM_8.1p8s2_PROD_sey"`
3. **Date range** - Daily metrics date outside VTC base/compare date range

**Fix:**
- ✓ Check `xconf_group` is normalized (lowercase sub-types)
- ✓ Verify VTC `base_version` matches `attributes.imageName` or `attributes.version` in daily metrics
- ✓ Confirm `metrics_date` falls within VTC date ranges

### Issue 2: Only Base OR Compare Has Issues

**Symptom:**
```
Base Version Mapping:
  ✓ Matched: 0/107
  ✗ Mismatched: 107
Compare Version Mapping:
  ✓ Matched: 107/107
```

**Likely Cause:** Base version string doesn't match between VTC and daily metrics

**Fix:**
```json
// VTC entry
{
  "base_version": "8.1p8s2",     // ← Must match daily metrics
  "compare_version": "8.1p8s3"
}

// daily_metrics_base_2025-10-21.json
{
  "attributes": {
    "imageName": "CGM4331COM_8.1p8s2_PROD_sey",  // ← Contains "8.1p8s2"
    "version": "8.1p8s2"                          // ← Or use this
  }
}
```

### Issue 3: Partial Mismatches (Some Work, Some Don't)

**Symptom:**
```
Base Version Mapping:
  ✓ Matched: 90/107
  ✗ Mismatched: 17
```

**Likely Cause:** Some parameters are being filtered out (partner, platform, penetration filters)

**Fix:** Check that partner/platform in VTC matches daily metrics

## Test Data Structure

Your test data should look like:

```
tests/test_data/all_issues_error_compare/
├── vtc/
│   └── vtc_2025-10-21.json
└── daily_metrics/
    ├── daily_metrics_base_2025-10-21.json
    └── daily_metrics_compare_2025-10-21.json
```

### Minimal VTC Example

```json
{
  "base_version": "8.1p8s2",
  "compare_version": "8.1p8s3",
  "base_start_date": "2025-10-20",
  "base_end_date": "2025-10-21",
  "compare_date": "2025-10-21",
  "platform": "CGM4331COM",
  "partner": "comcast",
  "base_penetration": "general_population"
}
```

### Minimal Daily Metrics Example

```json
{
  "xconf_group": "general_population_pod",
  "attributes": {
    "imageName": "CGM4331COM_8.1p8s2_PROD_sey",
    "version": "8.1p8s2",
    "partner": "comcast",
    "model": "CGM4331COM"
  },
  "metrics_date": "2025-10-21T00:00:00",
  "feature": "all_issues_error_compare",
  "parameters": {
    "SYS_INFO_HeartBeat": {
      "parameter": "SYS_INFO_HeartBeat",
      "metrics": {
        "device_reported": 1485,    ← This gets validated
        "total_reported": 117199
      }
    }
  }
}
```

## Running Multiple Features

```bash
# Test all features that have test data
python tests/test_runner.py --feature all --date 2025-10-21
```

Output shows validation summary for each:

```
MAPPING VALIDATION SUMMARY
================================================================================

✓ all_issues_error_compare:
    Parameters: 107
    Base Mapping: 107/107 matched
    Compare Mapping: 107/107 matched

✗ unscheduled_reboots:
    Parameters: 5
    Base Mapping: 3/5 matched
    Compare Mapping: 5/5 matched
    ⚠ Mismatches: 2
```

## What Gets Validated

For each parameter (e.g., `SYS_INFO_HeartBeat`):

1. **Extract from base daily metrics:**
   ```json
   "device_reported": 1485
   ```

2. **Extract from compare daily metrics:**
   ```json
   "device_reported": 1542
   ```

3. **Compare with ATA result:**
   ```json
   {
     "base_affected_count": 1485,      ← Must match base
     "latest_affected_count": 1542     ← Must match compare
   }
   ```

4. **Report:**
   - ✓ Match → Validation passes
   - ✗ Mismatch → Validation fails, shows expected vs actual

## When to Use This

- ✓ **After code changes** to aggregation or version mapping logic
- ✓ **Before deploying** to verify test data is correct
- ✓ **When creating new test scenarios** to validate data quality
- ✓ **In CI/CD** to catch regressions automatically
- ✓ **Debugging mapping issues** to see exactly what's wrong

## Advanced Options

### Custom Test Data Directory

```bash
python tests/test_runner.py \
  --feature all_issues_error_compare \
  --date 2025-10-21 \
  --test-data-dir /path/to/custom/test/data
```

### Custom Output Directory

```bash
python tests/test_runner.py \
  --feature all_issues_error_compare \
  --date 2025-10-21 \
  --output-dir /path/to/results
```

### Verbose Logging

```bash
LOG_LEVEL=DEBUG python tests/test_runner.py \
  --feature all_issues_error_compare \
  --date 2025-10-21
```

## Interpreting Differences

When you see mismatches, the `difference` field shows:

- **`diff = -1485`** → Actual is 1485 LESS than expected (data missing/not mapped)
- **`diff = +234`** → Actual is 234 MORE than expected (duplicate data or wrong version mapped)
- **`diff = 0`** → Perfect match (should not appear in mismatch list)

## Exit Codes

- `0` = All tests passed, all mappings perfect
- `1` = Test failed OR mapping validation failed

Use in scripts:

```bash
python tests/test_runner.py --feature all --date 2025-10-21 && echo "Deploy OK" || echo "Fix mappings first"
```

## Troubleshooting Checklist

When validation fails:

- [ ] Check `xconf_group` normalization (uppercase → lowercase)
- [ ] Verify version strings match (VTC vs daily metrics)
- [ ] Confirm date ranges align
- [ ] Ensure partner/platform values consistent
- [ ] Look for filtering issues (penetration, model, etc.)
- [ ] Check that daily metrics files exist and are valid JSON
- [ ] Verify VTC entry is properly formatted

## Example: Perfect Test Data

See `tests/test_data/all_issues_error_compare/` for reference implementation.

**Key points:**
- Sub-types in lowercase: `"general_population_pod"` (not `"POD"`)
- Version matches exactly: `"8.1p8s2"` appears in both VTC and `attributes.version`
- Date is within range: `metrics_date` falls between `base_start_date` and `base_end_date`
- Partner matches: `"comcast"` in both files
- All required fields present: `xconf_group`, `attributes`, `parameters`, `metrics`

## Need Help?

See full documentation: `docs/testing/mapping_validation.md`

---

**TL;DR:** Run the test. If you see ✓ everywhere, your data mapping is perfect. If you see ✗, the mismatch details tell you exactly what's wrong.