# XfinityWifi_Tonnage Analysis Feature

## Overview

The **XfinityWifi_Tonnage** feature analyzes WiFi network tonnage (data usage) metrics across device firmware versions to determine if software versions are ready for deployment.

## Parity Statement

This feature achieves **full metrics + orchestration parity** with the `all_issues_error_compare` feature:

### Metrics Parity ✅
- Percentage-based rolling statistics (moving average, standard deviation)
- Separated base/compare data fetching with complete isolation
- Pre-release averaging (60-day window) vs post-release single day (1-day window)
- Statistical analysis over configurable 15-day window
- Vectorized marker processing with all required fields
- Data source tagging (_data_source, _doc_id) for traceability

### Orchestration Parity ✅
- Dedicated `XfinityWifiTonnageWorkflowCoordinator` for clean data separation
- Uses `fetch_daily_metrics_bulk_enhanced` with datetime objects
- Platform field population for missing values
- Schema-compliant field naming (base_device_count, metrics_percentage)
- Empty result filtering to prevent database pollution
- Version date resolution via `VersionDateResolver`

### Decision Engine ✅
- Full implementation matching all_issues_error_compare logic
- Dynamic mode selection based on release_type
- Simplified mode for pre-releases (compare% <= base% → Go)
- 3-sigma mode for post-releases (statistical analysis)
- Returns only 'Go' or 'No Go' decisions

## Business Logic

The feature implements identical analysis logic to all_issues_error_compare:
- **Simplified Mode**: Direct comparison for pre-releases (compare% ≤ base% → Go)
- **3-Sigma Mode**: Statistical analysis for production releases (3σ threshold)
- **Dynamic Selection**: Automatically chooses mode based on release type

## Configuration

### Pipeline Configuration (`XfinityWifi_Tonnage.json`)
```json
{
  "decision_modes": {
    "pre": {
      "algorithm": "simplified",
      "affected_device_count_window": 60,
      "statistical_analysis_window": 15
    },
    "post": {
      "algorithm": "3sigma",
      "affected_device_count_window": 1,
      "statistical_analysis_window": 15
    }
  }
}
```

### Time Windows
- **Pre-releases**: 60-day affected window, 15-day statistical window
- **Post-releases**: 1-day affected window, 15-day statistical window

## Implementation Details

### Metrics Calculator
- `calculate_metrics_separated()`: Primary method with complete data separation
- Handles different return types from bulk_enhanced (DataFrame, List, None)
- Validates data separation with source tagging
- Calculates percentage-based statistics
- Supports pre-release averaging

### Workflow Coordinator
- Separate fetch functions per version (no blending)
- Tags rows after fetch with _data_source and _doc_id
- Applies distinct time windows based on release type
- Validates separation throughout pipeline
- Constructs result document via ATAResultSchema

### Decision Engine
- Full implementation with identical logic to all_issues_error_compare
- Dynamic mode selection: simplified (pre) vs 3-sigma (post)
- Simplified: compare% <= base% → Go, else → No Go
- 3-sigma: Statistical analysis with SQL-compliant logic
- Priority rules: compare < 0.05% → Go, base_affected_count = 0 → No Go
- Returns dict-format parameters (like all_issues_error_compare)
- No impact score implementation (unique to all_issues)

## Usage

### Event Format
```json
{
  "compare_date": "2025-07-24",
  "feature": "XfinityWifi_Tonnage",
  "platform": "rdkb",
  "partner": "Comcast",
  "store_results": true
}
```

### Expected Output Structure
```json
{
  "decision": "Go",
  "parameters": {
    "SSID_Open": {
      "marker": "SSID_Open",
      "decision": "Go",
      "reasoning": "simplified_conditions_not_met",
      "base_device_count": 1000,
      "compare_device_count": 1050,
      "base_percentage": 25.5,
      "compare_percentage": 26.2,
      "metrics_percentage": 2.7,
      "moving_average": 25.3,
      "std_dev": 1.2,
      "tickets": "n/a",
      "impact_score": 0.0
    }
  },
  "metadata": {
    "decision_mode": "simplified",
    "release_type": "pre",
    "total_markers": 1,
    "no_go_markers": 0
  }
}
```

## Testing

### Validation Checklist
- [x] Directory structure created
- [x] Classes renamed and isolated (no all_issues imports)
- [x] Pipeline config with proper time windows
- [x] Metrics calculator with percentage-based stats
- [x] Workflow coordinator with data separation
- [x] Decision engine fully implemented (identical to all_issues)
- [x] No impact score implementation
- [x] Main service routing added
- [x] Basic functionality testing completed

### Test Commands
```bash
# Test with local event
python -m src.app events/XfinityWifi_Tonnage_test.json

# Verify logs show:
# - Separate fetch counts for base & compare
# - has_parameters: True
# - platforms_in_data populated
# - No empty results
```

## Key Differences from Other Features

1. **No Impact Score**: Unlike all_issues_error_compare, no impact score calculation
2. **50% R.Freq.Diff Threshold**: Uses 50% instead of 100% for POST releases
3. **Legacy Schema Support**: May need special handling for uppercase versions
4. **WiFi-Specific Metrics**: Analyzes tonnage/data usage patterns

## Notes

- Maintains full backward compatibility with pipeline calls
- Uses enhanced logging for debugging data flow
- Handles both modern and legacy schema formats
- Supports combined penetration groups

---

This feature provides comprehensive WiFi tonnage analysis while maintaining complete parity with the all_issues_error_compare architecture pattern.