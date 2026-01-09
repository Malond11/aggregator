# Unscheduled Reboots Test Data

## Overview

This directory contains test data for validating the `unscheduled_reboots` feature analysis using the **simplified file-based testing approach**.

**Philosophy:** No artificial go/nogo scenarios. Just provide VTC entries and matching daily metrics, run ATA, and catch any errors or mapping issues.

## Test Scenario

### Version Comparison

- **Base Version**: `CGM4981COM_8.2p5s1_PROD_sey` (LKG/general_population)
- **Compare Version**: `CGM4981COM_8.1p11s1_PROD_sey` (Combined penetration: EMP2_I2_PP2)
- **Date**: 2025-10-23
- **Platform**: rdkb
- **Partner**: Comcast
- **Device**: CGM4981COM (TCH XB8)

### Combined Penetration Testing

This scenario tests **penetration aggregation** - a critical ATA feature where a combined penetration like `EMP2_I2_PP2` must be:

1. **Split** into component penetrations: `EMP2`, `I2`, `PP2`
2. **Matched** against daily metrics where each penetration is stored separately
3. **Aggregated** to calculate combined metrics across all three groups

## File Structure

```
unscheduled_reboots/
├── README.md                                          # This file
├── daily_metrics/
│   ├── daily_metrics_base_2025-10-23.json            # Base version (LKG)
│   └── daily_metrics_compare_2025-10-23.json         # Compare version (3 penetrations)
└── vtc/
    └── (VTC stored in common directory)
```

## Data Files

### VTC Entry

**Location**: `tests/test_data/common/vtc_2025-10-23_pod.json`

Single VTC entry defining the comparison:

```json
{
  "base_version": "CGM4981COM_8.2p5s1_PROD_sey",
  "compare_version": "CGM4981COM_8.1p11s1_PROD_sey",
  "current_penetration": "EMP2_I2_PP2",
  "compare_date": "2025-10-23",
  "platform": "rdkb",
  "partner": "Comcast"
}
```

**Key Field**: `current_penetration: "EMP2_I2_PP2"` - This triggers penetration splitting logic.

### Base Daily Metrics

**File**: `daily_metrics_base_2025-10-23.json`

**Structure**: Single document with `xconf_group: "general_population"`

Contains comprehensive baseline data for the LKG version across all reboot types:
- power-on-reset: 139,939 devices
- webpa-reboot: 24,403 devices
- unknown: 14,280 devices
- kernel-panic: 8,265 devices
- And 18+ other reboot types

This represents the "healthy" baseline from production.

### Compare Daily Metrics

**File**: `daily_metrics_compare_2025-10-23.json`

**Structure**: Array of 3 documents, one for each penetration component

```json
[
  {
    "xconf_group": "PP2",
    "attributes": { "imageName": "CGM4981COM_8.1p11s1_PROD_sey" },
    "parameters": {
      "power-on-reset": { "metrics": { "device_reported": 22 } },
      "webpa-reboot": { "metrics": { "device_reported": 1 } },
      "unknown": { "metrics": { "device_reported": 5 } }
    }
  },
  {
    "xconf_group": "I2",
    "attributes": { "imageName": "CGM4981COM_8.1p11s1_PROD_sey" },
    "parameters": {
      "unknown": { "metrics": { "device_reported": 1 } }
    }
  },
  {
    "xconf_group": "EMP2",
    "attributes": { "imageName": "CGM4981COM_8.1p11s1_PROD_sey" },
    "parameters": {
      "power-on-reset": { "metrics": { "device_reported": 152 } },
      "webpa-reboot": { "metrics": { "device_reported": 38 } },
      "unknown": { "metrics": { "device_reported": 18 } },
      "snmp-reboot": { "metrics": { "device_reported": 2 } },
      "kernel-panic": { "metrics": { "device_reported": 2 } },
      "cm-crash": { "metrics": { "device_reported": 1 } },
      "wan_link_heal": { "metrics": { "device_reported": 3 } }
    }
  }
]
```

**Critical Detail**: Each component penetration is a separate document with its own `xconf_group`. This tests ATA's ability to:
- Recognize `EMP2_I2_PP2` is a combined penetration
- Query for each component separately
- Aggregate metrics across all three

## What This Tests

### 1. Penetration Mapping & Splitting
- VTC has `current_penetration: "EMP2_I2_PP2"`
- ATA must split this into `["EMP2", "I2", "PP2"]`
- Match each component against daily metrics `xconf_group` field

### 2. Version Alignment
- Base version in VTC matches `attributes.imageName` in base metrics
- Compare version in VTC matches `attributes.imageName` in all compare metrics documents

### 3. Data Aggregation
- Each penetration has different reboot types and counts
- ATA must combine metrics across all three penetrations
- Handle missing parameters in some penetrations (e.g., I2 only has "unknown")

### 4. Metric Calculation
- Calculate aggregate device counts across penetrations
- Compute error rates and percentages
- Apply 3-sigma decision logic

### 5. Error Handling
- Missing data in some penetrations (I2 has minimal data)
- Different parameter sets across penetrations
- Sparse data scenarios

## Expected Behavior

When running this test, ATA should:

1. ✓ Load 1 VTC entry from common directory
2. ✓ Load 1 base daily metrics document (general_population)
3. ✓ Load 3 compare daily metrics documents (PP2, I2, EMP2)
4. ✓ Recognize `EMP2_I2_PP2` as combined penetration
5. ✓ Split into components and match against xconf_groups
6. ✓ Aggregate metrics across all three penetrations
7. ✓ Calculate combined statistics
8. ✓ Produce decision (Go/No Go) based on 3-sigma rules
9. ✓ Store results with proper penetration labeling

## Running the Test

### Validation Only (No Dependencies Required)

```bash
python3 tests/validate_test_data.py --feature unscheduled_reboots --date 2025-10-23
```

This checks:
- File structure and naming
- JSON validity
- VTC-metrics alignment
- Penetration mapping consistency

### Full ATA Run (Requires Dependencies)

```bash
python3 tests/test_runner.py --feature unscheduled_reboots --date 2025-10-23
```

This executes the complete ATA pipeline and reports:
- Success/failure status
- Error messages and stack traces
- Query statistics
- Result summary

## Adding More Test Cases

To add additional scenarios for unscheduled_reboots:

### 1. Single Penetration Test
Create files with single penetration (e.g., `I1` only):
- VTC: `current_penetration: "I1"`
- Compare metrics: Single document with `xconf_group: "I1"`

### 2. Different Combined Penetrations
Test other combinations:
- `I1_I2` (two components)
- `PP1_PP2_PP3_PP4` (four components)
- With sub-types: `I1_pod`, `general_population_ewan`

### 3. Edge Cases
- Missing penetration data (component not in daily metrics)
- Empty parameters for some penetrations
- Date mismatches
- Version mismatches

### 4. Different Dates
Create separate test data sets:
- `daily_metrics_base_2025-10-24.json`
- `daily_metrics_compare_2025-10-24.json`
- New VTC with `compare_date: "2025-10-24"`

## Troubleshooting

### Validation Errors

**"Missing required field"**
- Ensure VTC has all required fields: `base_version`, `compare_version`, `current_penetration`, etc.

**"Version mismatch"**
- Check `base_version` in VTC matches `attributes.imageName` in base metrics
- Check `compare_version` matches in all compare metrics documents

**"No xconf_group found for component"**
- For combined penetration like `EMP2_I2_PP2`, ensure compare metrics has documents for `EMP2`, `I2`, and `PP2`
- Check xconf_group values are exact matches (case-sensitive)

### Empty Results

If ATA runs but produces no results:
- Verify `parameters` section has data
- Check `device_reported` values are non-zero
- Ensure date in VTC matches `metrics_date` in daily metrics
- Confirm penetration mapping is correct (see `shared/ATA/configuration/mappings/penetration_map.json`)

## Key Principles

1. **Minimal Data**: Only include what's needed for the test
2. **One VTC**: Each test scenario has exactly one VTC entry
3. **Split Penetrations**: Combined penetrations must have separate documents per component
4. **Real Patterns**: Use actual production data patterns, not artificial perfect data
5. **Document Intent**: README explains what's being tested and why

## Critical Data Requirements

### total_reported Field Must Be Non-Zero

**IMPORTANT FIX (2024):** The test data was initially created with `total_reported: 0` for all parameters, which caused ATA to produce zero results despite having valid data.

**Problem:** When `total_reported` is zero, the metrics calculator produces zero counts, and the decision engine's zero-count filter skips ALL markers, resulting in no results.

**Solution:** For unscheduled_reboots (a count-based metric), set:
```json
{
  "parameters": {
    "power-on-reset": {
      "metrics": {
        "device_reported": 139939,
        "total_reported": 139939,     // ← Must equal device_reported
        "metrics_percentage": 33.65   // ← Calculate: (device_reported / total_device_count) * 100
      }
    }
  }
}
```

**Calculation:**
- `total_reported = device_reported` (for count-based metrics like reboots)
- `metrics_percentage = (device_reported / vtc_total_device_count) * 100`
  - Base: Use VTC `base_total_device_count`
  - Compare: Use VTC `compare_total_device_count`

**Why This Matters:**
- The decision engine filters out markers where both base and compare counts are zero
- If `total_reported` is zero, all markers get filtered → 0 results
- Even with 1 day of data, ATA should produce results (historical data only affects std_dev/moving_avg)

See `tests/ZERO_RESULTS_ANALYSIS.md` and `tests/RESOLUTION_SUMMARY.md` for detailed analysis.

## Next Steps

- Add more test scenarios covering different penetration combinations
- Test edge cases (missing data, mismatches)
- Create tests for sub-type suffixes (`_pod`, `_ewan`, etc.)
- Add regression tests for known issues
- Validate new test data has non-zero `total_reported` values