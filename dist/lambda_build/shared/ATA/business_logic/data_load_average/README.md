# Data Load Average Feature

## Overview

The Data Load Average feature analyzes system load metrics from device telemetry to make Go/No-Go deployment decisions. It evaluates whether a new firmware version causes unacceptable increases in system load that could impact device performance.

## Architecture

The Data Load Average feature follows the **all_issues_error_compare pattern** for data handling:

1. **Data Separation**: Base and compare data are fetched and processed SEPARATELY (never concatenated)
2. **Coordinator-Level Filtering**: Date window filtering happens in the coordinator, not the metrics calculator
3. **No Fallbacks**: Strict date handling with no fallback logic

### Component Flow

```
DataLoadAverageWorkflowCoordinator
    │
    ├── Fetch BASE data (single version, full window)
    │   └── fetch_daily_metrics_bulk_enhanced(versions=[base_version])
    │
    ├── Fetch COMPARE data (single version, compare window)
    │   └── fetch_daily_metrics_bulk_enhanced(versions=[compare_version])
    │
    ├── Filter by date window (in coordinator)
    │   ├── base_affected_df (60 days for PRE, 1 day for POST)
    │   ├── compare_affected_df (60 days for PRE, 1 day for POST)
    │   └── base_statistical_df (15 days always)
    │
    └── DataLoadAverageMetricsCalculator.calculate_metrics_separated()
        │
        └── DataLoadAverageDecisionEngine.calculate_decision_for_all_markers()
```

## PRE vs POST Release Logic

| Aspect | PRE Release | POST Release |
|--------|-------------|--------------|
| **Affected Window** | 60 days (averaged) | 1 day |
| **Statistical Window** | 15 days | 15 days |
| **Base Fetch Window** | max(60, 15) = 60 days | max(1, 15) = 15 days |
| **Compare Fetch Window** | 60 days | 1 day |
| **Base Affected Counts** | Averaged over available days | Single day snapshot |
| **Algorithm** | Simplified | 3-Sigma |

### PRE Release Flow

```
1. Fetch base data for 60 days (to cover both affected and statistical windows)
2. Fetch compare data for 60 days
3. Filter:
   - base_affected_df: 60 days → average device counts across days
   - compare_affected_df: 60 days → average device counts across days
   - base_statistical_df: 15 days → calculate std_dev and moving_average
4. Calculate metrics with averaging logic
```

### PRE Release Percentage Calculation (60-day window)

Follows the **all_issues_error_compare pattern** - average COUNTS first, then calculate percentage:

```
Step 1: Get daily affected counts for each day in the 60-day window (per load range)
        daily_counts = [day1: 100, day2: 95, day3: 110, ..., day45: 105]
        (Note: only days with data are included, e.g., 45 of 60 days)

Step 2: Average the COUNTS across available days (per load range)
        avg_affected_count = mean(daily_counts) = (100 + 95 + 110 + ... + 105) / 45 = 102

Step 3: Sum averaged counts across ALL load ranges to get total_affected
        total_affected = avg_count_0_1 + avg_count_1_2 + avg_count_2_3 + avg_count_3_4 + avg_count_4+

Step 4: Calculate percentage using total_affected (distribution-based)
        base_percentage = (avg_affected_count / total_affected) * 100
```

**Important:** 
- We do NOT average percentages directly
- Percentage is calculated AFTER averaging the counts
- Percentages use `total_affected` (sum of all load ranges) as denominator, NOT VTC `total_device_count`
- This ensures all load range percentages sum to 100%

**Example PRE Release Log Output:**
```
[PRE-RELEASE] range='System Load Average 0-1' date_range=2024-09-15_to_2024-11-14 days_found=45 total_affected=4590 avg_affected=102.00
```

With structured `extra` data:
```json
{
  "range_label": "System Load Average 0-1",
  "start_date": "2024-09-15",
  "end_date": "2024-11-14",
  "days_with_data": 45,
  "total_affected_count": 4590,
  "avg_affected_count": 102.0,
  "daily_counts": {
    "2024-09-15": 100,
    "2024-09-16": 95,
    "2024-09-17": 110,
    "...": "...",
    "2024-11-14": 105
  }
}
```

### POST Release Flow

```
1. Fetch base data for 15 days (statistical window is larger than affected)
2. Fetch compare data for 1 day
3. Filter:
   - base_affected_df: 1 day → single day device counts
   - compare_affected_df: 1 day → single day device counts
   - base_statistical_df: 15 days → calculate std_dev and moving_average
4. Calculate metrics with single-day logic
```

## Business Logic

### Load Average Categorization

The feature categorizes system load averages into five distinct ranges:
- **0-1**: Normal load (System Load Average 0-1)
- **1-2**: Light load (System Load Average 1-2)
- **2-3**: Moderate load (System Load Average 2-3)
- **3-4**: High load (System Load Average 3-4)
- **4+**: Critical load (System Load Average 4+)

### Decision Criteria

The decision logic is based on the percentage difference in load distribution between base and compare versions:

- **Go Decision**: Percentage difference < 10%
- **No Go Decision**: Percentage difference ≥ 10%

This ensures that new firmware versions don't significantly increase system load, which could degrade device performance.

### Calculation Method

1. **Data Aggregation**: Group devices by load average ranges
2. **Total Affected Count**: Sum device counts across ALL load ranges
3. **Percentage Calculation**: `marker_count / total_affected_count * 100`
   - This ensures all load ranges sum to 100% (distribution-based)
   - Different from all_issues which uses VTC total_device_count
4. **Difference Calculation**: `((compare% - base%) / base%) * 100`
5. **Historical Analysis**: 15-day moving average and standard deviation for trend analysis

### Percentage Formula (Distribution-Based)

Unlike other features that use `affected_count / total_device_count * 100`, data_load_average uses:

```
percentage = marker_count / total_affected_count * 100

Where:
- marker_count = device count for a specific load range (e.g., "System Load Average 0-1")
- total_affected_count = SUM of device counts across ALL load ranges
```

**Example:**
```
Load Range Counts:
- System Load Average 0-1: 7000 devices
- System Load Average 1-2: 2000 devices
- System Load Average 2-3: 800 devices
- System Load Average 3-4: 150 devices
- System Load Average 4+:   50 devices
- TOTAL: 10000 devices

Percentages (sum to 100%):
- System Load Average 0-1: 7000/10000 * 100 = 70.00%
- System Load Average 1-2: 2000/10000 * 100 = 20.00%
- System Load Average 2-3:  800/10000 * 100 =  8.00%
- System Load Average 3-4:  150/10000 * 100 =  1.50%
- System Load Average 4+:    50/10000 * 100 =  0.50%
- SUM: 100.00%
```

This distribution-based approach makes sense because each device falls into exactly ONE load average bucket, so the percentages represent the distribution of devices across load states.

## Coordinator Logging

The coordinator provides clear INFO-level logs for debugging:

```
[BASE] Fetching data for version 'TX061AEI_6.6p30s1_PROD_sey' date=2024-11-14 window=60days
[BASE] Fetched 75 rows for version 'TX061AEI_6.6p30s1_PROD_sey'
[COMPARE] Fetching data for version 'TX061AEI_6.6p31s1_PROD_sey' date=2024-11-14 window=1days
[COMPARE] Fetched 5 rows for version 'TX061AEI_6.6p31s1_PROD_sey'
Data fetched and validated: base_rows=75, compare_rows=5
Pipeline data filtered: base_affected_rows=60, base_statistical_rows=15, compare_affected_rows=1
```

## Data Sources

- **Collection**: `daily_metrics`
- **Marker**: `Load_Average` / `System Load Average`
- **Platform**: Platform-agnostic (supports rdkv, rdkb, rdkc)

## Example Analysis

### Input Metrics
```json
{
  "base_version": {
    "System Load Average 0-1": "70%",
    "System Load Average 1-2": "20%",
    "System Load Average 2-3": "8%",
    "System Load Average 3-4": "2%",
    "System Load Average 4+": "0%"
  },
  "compare_version": {
    "System Load Average 0-1": "60%",
    "System Load Average 1-2": "25%",
    "System Load Average 2-3": "12%",
    "System Load Average 3-4": "3%",
    "System Load Average 4+": "0%"
  }
}
```

### Analysis Results
- System Load Average 0-1: -14.3% change → No Go (devices moving to higher load)
- System Load Average 1-2: +25% change → No Go
- System Load Average 2-3: +50% change → No Go
- Overall Decision: **No Go** (significant shift to higher load ranges)

## Configuration

Key parameters in `configuration/pipelines/data_load_average.json`:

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
  },
  "parameters": {
    "percentage_diff_threshold": 10,
    "min_device_count": 100,
    "load_ranges": [...]
  }
}
```

## Technical Implementation

### Workflow Coordinator (`data_load_average_workflow_coordinator.py`)

- Follows **all_issues_error_compare pattern** exactly
- Fetches base and compare data SEPARATELY (never concatenated)
- Filters data by date window BEFORE passing to metrics calculator
- Calls `calculate_metrics_separated()` with pre-filtered DataFrames
- No fallback logic - strict date handling

Key methods:
- `process_single_vtc_entry()`: Main orchestration
- `_fetch_data_load_average_data()`: Single-version fetch
- `_filter_by_date_window()`: Date filtering in coordinator

### Metrics Calculator (`metrics_calculator.py`)

- `calculate_metrics_separated()`: Receives pre-separated, pre-filtered DataFrames
- `_calculate_range_metrics_separated()`: NO version filtering (data is pre-separated)
- `_calculate_pre_release_average()`: Averages device counts for PRE release
- `_calculate_historical_statistics_separated()`: Uses pre-separated statistical data

### Decision Engine (`decision_engine.py`)

- Applies threshold-based decision logic
- Supports dynamic algorithm selection
- Provides conservative aggregation (any No Go → overall No Go)
- Returns structured results with metadata

## Usage

```python
event = {
    "compare_date": "2025-07-22",
    "feature": "data_load_average",
    "platform": "rdkv",
    "partner": "Comcast"
}
```

## Output Format

```json
{
  "decision": "Go",
  "parameters": {
    "System Load Average 0-1": {
      "metrics": {
        "base_percentage": 70.0,
        "compare_percentage": 68.5,
        "percentage_diff": -2.14,
        "base_device_count": 7000,
        "compare_device_count": 6850,
        "moving_average": 69.5,
        "standard_deviation": 1.2,
        "decision": "Go"
      }
    }
  }
}
```
