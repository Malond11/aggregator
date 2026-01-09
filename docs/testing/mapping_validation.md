# ATA Mapping Validation - Test Runner Feature

## Overview

The ATA test runner now includes **automatic mapping validation** to verify that `device_reported` (affected count) values from daily metrics files are correctly mapped to ATA analysis results. This ensures that version detection and data aggregation are working correctly.

## What It Validates

The mapping validation checks that:

1. **Base Version Counts Match**: `device_reported` from `daily_metrics_base_*.json` matches `base_affected_count` in ATA results
2. **Compare Version Counts Match**: `device_reported` from `daily_metrics_compare_*.json` matches `latest_affected_count` in ATA results
3. **All Parameters Are Accounted For**: Every parameter in the daily metrics is properly processed and appears in results

## Why This Matters

### The Problem It Solves

During ATA analysis, the system must:
1. Load daily metrics data for both base and compare versions
2. Correctly identify which data belongs to which version (based on `imageName` or `version` fields)
3. Aggregate the `device_reported` counts for each parameter
4. Apply the 3-sigma decision logic

**If version mapping fails**, the affected counts will be wrong, leading to:
- Incorrect Go/No-Go decisions
- Missing data in results
- Silent failures where data exists but isn't processed

### Real-World Example

Looking at your test data:

**daily_metrics_base_2025-10-21.json:**
```json
{
  "xconf_group": "general_population_POD",
  "attributes": {
    "imageName": "CGM4331COM_8.1p8s2_PROD_sey",
    "version": "8.1p8s2"
  },
  "parameters": {
    "SYS_INFO_HeartBeat": {
      "metrics": {
        "device_reported": 1234
      }
    }
  }
}
```

**daily_metrics_compare_2025-10-21.json:**
```json
{
  "xconf_group": "general_population_POD",
  "attributes": {
    "imageName": "CGM4331COM_8.1p8s3_PROD_sey",
    "version": "8.1p8s3"
  },
  "parameters": {
    "SYS_INFO_HeartBeat": {
      "metrics": {
        "device_reported": 5678
      }
    }
  }
}
```

**Expected ATA Result:**
```json
{
  "parameters": {
    "SYS_INFO_HeartBeat": {
      "base_affected_count": 1234,
      "latest_affected_count": 5678
    }
  }
}
```

If the mapping is correct, validation passes ✓. If counts don't match, validation fails ✗.

## How It Works

### Validation Process

1. **Load Test Data**: Read base and compare daily metrics JSON files
2. **Extract Expected Counts**: For each parameter, extract `device_reported` from both files
3. **Run ATA Analysis**: Execute normal ATA workflow
4. **Compare Results**: For each parameter in ATA results:
   - Compare `base_affected_count` with base daily metrics `device_reported`
   - Compare `latest_affected_count` with compare daily metrics `device_reported`
5. **Report Mismatches**: Any discrepancies are flagged as mapping errors

### Validation Output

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

With mismatches:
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
  - SYS_INFO_HeartBeat (base): expected=1234, actual=0, diff=-1234
  - WIFI_INFO_PODLinkChanged (base): expected=567, actual=567, diff=0
  ... and 0 more mismatches

================================================================================
✗ TEST FAILED: all_issues_error_compare
================================================================================
```

## Common Mismatch Causes

### 1. Case Sensitivity Issues (FIXED)

**Problem**: Sub-types in uppercase (e.g., `"general_population_POD"`) weren't normalized
**Symptom**: All counts show as 0 or missing
**Solution**: Applied normalization in `penetration_aggregator.py`

### 2. Version String Mismatch

**Problem**: VTC entry has version `"8.1p8s2"` but daily metrics has `"CGM4331COM_8.1p8s2_PROD_sey"`
**Symptom**: One version works, the other shows 0 counts
**Solution**: Ensure version matching logic handles both short and full version strings

### 3. Date Range Issues

**Problem**: Daily metrics date doesn't fall within VTC's base/compare date ranges
**Symptom**: All counts are 0 for one or both versions
**Solution**: Verify VTC `base_start_date`, `base_end_date`, `compare_date` align with daily metrics dates

### 4. Partner/Platform Filtering

**Problem**: VTC specifies `partner: "cox"` but daily metrics has `partner: "comcast"`
**Symptom**: All counts are 0
**Solution**: Ensure test data uses consistent partner/platform values

## Usage

### Running with Validation

```bash
# Run single feature
python tests/test_runner.py --feature all_issues_error_compare --date 2025-10-21

# Run all features
python tests/test_runner.py --feature all --date 2025-10-21
```

The validation runs automatically and is reported after each test.

### Understanding Results

**Validation Metrics:**
- `total_parameters_checked`: Total number of parameters found in ATA results
- `base_validation.matched`: Number of base version counts that matched exactly
- `compare_validation.matched`: Number of compare version counts that matched exactly
- `mismatches`: List of parameters with count discrepancies

**Test Status:**
- `PASSED`: All counts matched exactly
- `FAILED`: One or more count mismatches detected
- `ERROR`: Exception during test execution
- `SKIPPED`: Missing test data files

## Test Data Requirements

For validation to work, you need:

### Required Files

```
tests/test_data/{feature}/
├── vtc/
│   └── vtc_2025-10-21.json          # VTC entry with base/compare versions
├── daily_metrics/
│   ├── daily_metrics_base_2025-10-21.json      # Base version data
│   └── daily_metrics_compare_2025-10-21.json   # Compare version data
```

### VTC Entry Structure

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

### Daily Metrics Structure

```json
{
  "xconf_group": "general_population_pod",  // Lowercase after normalization
  "attributes": {
    "imageName": "CGM4331COM_8.1p8s2_PROD_sey",
    "version": "8.1p8s2",
    "partner": "comcast",
    "model": "CGM4331COM"
  },
  "metrics_date": "2025-10-21T00:00:00",
  "feature": "all_issues_error_compare",
  "parameters": {
    "PARAMETER_NAME": {
      "parameter": "PARAMETER_NAME",
      "metrics": {
        "device_reported": 1234,        // ← This is validated
        "total_reported": 10000,
        "metrics_average": 12.34
      }
    }
  }
}
```

## Interpreting Validation Results

### Perfect Match (100%)

```
Base Version Mapping:
  ✓ Matched: 107/107
Compare Version Mapping:
  ✓ Matched: 107/107
```

**Meaning**: All parameters from daily metrics were correctly mapped to ATA results. Version detection is working perfectly.

### Partial Match

```
Base Version Mapping:
  ✓ Matched: 100/107
  ✗ Mismatched: 7
Compare Version Mapping:
  ✓ Matched: 107/107
```

**Meaning**: 7 parameters had incorrect counts for base version. Likely a version detection or filtering issue.

**Debug Steps:**
1. Check VTC `base_version` matches `attributes.version` in base daily metrics
2. Verify date ranges overlap correctly
3. Check for partner/platform filtering issues
4. Look for penetration/xconf_group normalization problems

### Complete Failure (0%)

```
Base Version Mapping:
  ✓ Matched: 0/107
  ✗ Mismatched: 107
Compare Version Mapping:
  ✓ Matched: 0/107
  ✗ Mismatched: 107
```

**Meaning**: Total mapping failure. Version detection or data loading is broken.

**Debug Steps:**
1. Verify daily metrics files are being loaded
2. Check version strings match between VTC and daily metrics
3. Verify xconf_group normalization is working
4. Check for date/datetime format issues

## Advanced Debugging

### Enable Verbose Logging

Set `LOG_LEVEL=DEBUG` to see detailed version matching:

```bash
LOG_LEVEL=DEBUG python tests/test_runner.py --feature all_issues_error_compare --date 2025-10-21
```

### Inspect Mismatch Details

The validation result includes full mismatch details:

```python
{
  "parameter": "SYS_INFO_HeartBeat",
  "version_type": "base",
  "expected": 1234,
  "actual": 0,
  "difference": -1234
}
```

**Difference Analysis:**
- `difference < 0`: Actual count is lower than expected (data not being counted)
- `difference > 0`: Actual count is higher than expected (duplicate counting or wrong data included)
- `difference = 0`: Counts match (validation passed)

### Check Raw ATA Results

Results are saved to `tests/output/results_{feature}_{timestamp}.json`:

```bash
cat tests/output/results_all_issues_error_compare_20251024_143022.json | jq '.parameters.SYS_INFO_HeartBeat'
```

## Integration with CI/CD

### Exit Codes

- `0`: All tests passed with perfect mapping
- `1`: Tests failed or mapping validation failed

### Example GitHub Actions

```yaml
- name: Run ATA Mapping Tests
  run: |
    python tests/test_runner.py --feature all --date 2025-10-21
  env:
    LOG_LEVEL: ERROR

- name: Upload Test Results
  if: always()
  uses: actions/upload-artifact@v3
  with:
    name: ata-test-results
    path: tests/output/
```

## Best Practices

1. **Keep Test Data Fresh**: Update daily metrics when production schema changes
2. **Test Sub-Type Normalization**: Include both uppercase and lowercase sub-types in test data
3. **Validate All Features**: Run validation on every feature to catch regressions early
4. **Track Mismatch Trends**: Monitor validation pass rates over time
5. **Document Expected Failures**: If a mismatch is known/expected, document it

## Related Documentation

- **Test Runner Guide**: `tests/test_runner.py` (inline documentation)
- **Penetration Sub-Type Fix**: `docs/fixes/penetration_subtype_case_normalization.md`
- **Test Data Strategy**: Thread context "Automated Feature Testing for Penetration Aggregation"

## Future Enhancements

Potential improvements to mapping validation:

- [ ] Validate `total_reported` counts as well
- [ ] Check for parameters in daily metrics that are missing from results
- [ ] Validate percentage calculations match expected values
- [ ] Add tolerance thresholds for acceptable rounding differences
- [ ] Generate HTML validation reports
- [ ] Track validation metrics over time

---

**Last Updated**: October 24, 2025  
**Author**: Automated Testing Team