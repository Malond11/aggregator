# CIR (Call-In Rate) Analysis Module

## Overview

The CIR analysis module calculates and analyzes Call-In Rate metrics for device firmware versions, determining if changes in customer service call volumes warrant deployment decisions. This module has been refactored to achieve **full parity with all_issues_error_compare** while maintaining CIR-specific decision logic.

## Parity Statement

### Full Parity Components ✅

This module implements complete parity with `all_issues_error_compare` for the following components:

1. **Data Separation** ✅
   - Separate fetch functions for base and compare versions
   - No data blending between versions
   - Complete isolation throughout the pipeline

2. **Data Source Tagging** ✅
   - `_data_source`: 'base' or 'compare' tags on all records
   - `_doc_id`: Unique identifiers for each row
   - Full traceability of data origin

3. **Percentage-Based Rolling Statistics** ✅
   - 15-day moving average calculated on daily percentages
   - Standard deviation on percentage values
   - SQL parity for statistical calculations

4. **Pre-Release Averaging** ✅
   - 60-day averaging for pre-release versions
   - Daily count aggregation then averaging
   - Consistent with all_issues_error_compare pattern

5. **Vectorized Marker Processing** ✅
   - Efficient processing of all markers
   - Consistent result structure
   - Zero-count marker filtering

6. **Version Date Resolution** ✅
   - Uses `base_version_date` and `compare_version_date` when available
   - Falls back to `compare_date` when version dates missing
   - Temporal alignment for accurate comparisons

## Key Differences from all_issues_error_compare

While maintaining structural parity, CIR has these intentional differences:

1. **Decision Logic**
   - CIR: Uses **absolute difference** with 5% threshold
   - all_issues: Uses relative percentage with 3-sigma statistics

2. **Threshold Calculation**
   - CIR: `|compare% - base%| > 5%` → No Go
   - all_issues: Complex multi-condition 3-sigma analysis

3. **Impact Score**
   - CIR: No impact score calculation (not applicable)
   - all_issues: Calculates weighted severity scores

## Module Structure

```
cir/
├── __init__.py                 # Module exports
├── metrics_calculator.py       # Metrics calculation with full parity
├── decision_engine.py         # CIR-specific decision logic
├── rh_cir_ata.sql            # SQL reference implementation
└── README.md                  # This file
```

## Classes

### CirMetricsCalculator

Calculates CIR metrics with complete parity to all_issues_error_compare:

- **calculate_metrics_separated()**: Main entry point with data separation
- Percentage-based rolling statistics
- Pre-release averaging logic
- Vectorized marker processing

### CirDecisionEngine

Implements CIR-specific decision logic:

- Binary decisions only: 'Go' or 'No Go'
- 5% absolute difference threshold
- Conservative aggregation (any No Go → overall No Go)

### CirWorkflowCoordinator

Orchestrates the CIR analysis workflow:

- Separate data fetching for base/compare versions
- Data validation and separation enforcement
- Integration with ATAResultSchema

## Configuration

Pipeline configuration in `shared/ATA/configuration/pipelines/cir.json`:

```json
{
    "decision_modes": {
        "pre": {
            "affected_device_count_window": 60,
            "statistical_analysis_window": 15
        },
        "post": {
            "affected_device_count_window": 1,
            "statistical_analysis_window": 15
        }
    },
    "parameters": {
        "CIR_THRESHOLD": 5.0
    }
}
```

## Usage

The module is invoked through the ATA pipeline system:

```python
# Event parameters
event = {
    "compare_date": "2025-09-19",
    "feature": "cir",
    "partner": "Cox",
    "platform": "rdkb"
}

# VTC entry
vtc_entry = {
    "base_version": "CGM4981COM_8.0p4s1_PROD_sey",
    "compare_version": "CGM4981COM_8.2s8_PROD_sey",
    "release_type": "post",
    "base_total_device_count": 50000,
    "compare_total_device_count": 45000
}
```

## Decision Rules

### CIR Decision Logic (SQL-derived)

1. **Base count = 0** → No Go
2. **Absolute difference > 5%** → No Go
3. **Otherwise** → Go

### Example Calculations

```
Base CIR: 2.5%
Compare CIR: 7.8%
Absolute Difference: |7.8 - 2.5| = 5.3%
Decision: No Go (exceeds 5% threshold)
```

## Testing

Test scenarios should cover:

1. Data separation validation
2. Pre-release averaging (60-day window)
3. Post-release single-day analysis
4. Percentage statistics calculation
5. Binary decision enforcement
6. Zero-count filtering

## Validation Checklist

- [x] New directory & files created
- [x] Classes renamed & isolated (no all_issues_error_compare imports)
- [x] Pipeline config updated & loads without error
- [x] Metrics calculator returns percentage-based stats fields
- [x] Workflow coordinator enforces data separation & tagging
- [x] Logging statements use new feature name
- [x] Decision engine enforces binary decisions
- [x] Impact score NOT implemented
- [x] SQL file present (existing rh_cir_ata.sql)
- [x] README updated with parity statement

## Version History

- **1.0.0** (2025-09-19): Initial implementation with full parity to all_issues_error_compare
  - Complete data separation
  - Percentage-based statistics
  - Pre-release averaging
  - CIR-specific decision logic