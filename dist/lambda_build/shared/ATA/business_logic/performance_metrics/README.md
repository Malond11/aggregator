# Performance Metrics Analysis Feature

## Overview

The **Performance Metrics** feature analyzes performance-related metrics across device firmware versions to determine if software versions are ready for deployment. It follows the **all_issues_error_compare golden pattern** with complete data separation between base and compare versions.

## Architecture

### Golden Pattern Implementation

This feature implements the same architecture as `all_issues_error_compare`:

```
┌─────────────────────────────────────────────────────────────────┐
│                  PerformanceMetricsWorkflowCoordinator          │
├─────────────────────────────────────────────────────────────────┤
│  1. Fetch BASE data separately (version-specific)               │
│  2. Fetch COMPARE data separately (version-specific)            │
│  3. Add data source identifiers (_data_source, _doc_id)         │
│  4. Validate data separation                                    │
│  5. Filter by date window in COORDINATOR                        │
│  6. Pass SEPARATED DataFrames to metrics calculator             │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│              PerformanceMetricsCalculator                       │
├─────────────────────────────────────────────────────────────────┤
│  calculate_metrics_separated()                                  │
│  - Receives pre-separated, pre-filtered DataFrames              │
│  - NO version filtering (already done in coordinator)           │
│  - NO date filtering (already done in coordinator)              │
│  - Uses metrics_average when available                          │
└─────────────────────────────────────────────────────────────────┘
```

### Key Features

- **Complete Data Separation**: Base and compare data fetched separately, never concatenated
- **Coordinator-Level Date Filtering**: Date windows applied in coordinator before passing to calculator
- **Data Source Identifiers**: Each row tagged with `_data_source` and `_doc_id` for traceability
- **PRE/POST Release Support**: Proper window handling for different release types
- **Combined Penetration Support**: Full support for combined penetrations (e.g., I1_I2_PP1)

## PRE vs POST Release Windows

| Release Type | Affected Window | Statistical Window | Compare Window |
|--------------|-----------------|-------------------|----------------|
| **PRE**      | 60 days         | 15 days           | 1 day          |
| **POST**     | 1 day           | 15 days           | 1 day          |

### PRE Release Flow (all_issues pattern)
```
Base Version:
  - Fetch 60 days of data (max of statistical=15, affected=60)
  - Filter to 60-day affected window for affected counts
  - Filter to 15-day statistical window for moving average/std dev
  - Step 1: AVERAGE counts across days → avg_count
  - Step 2: Calculate percentage = avg_count / total_devices * 100

Compare Version:
  - Fetch 60 days of data
  - Filter to 60-day affected window
  - Step 1: AVERAGE counts across days → avg_count
  - Step 2: Calculate percentage = avg_count / total_devices * 100
```

### PRE Percentage Calculation (Critical)

Following the all_issues golden pattern, PRE release percentages are calculated as:

```
Step 1: Average COUNTS across all days in the window
        avg_count = sum(daily_counts) / observed_days

Step 2: Calculate percentage from averaged count
        percentage = (avg_count / total_device_count) * 100
```

**Important**: We do NOT average percentages directly. This ensures consistency with the all_issues pattern where counts are averaged first, then converted to percentage.

### POST Release Flow
```
Base Version:
  - Fetch 15 days of data (statistical window)
  - Filter to 1-day affected window for affected counts
  - Filter to 15-day statistical window for moving average/std dev

Compare Version:
  - Fetch 1 day of data
  - Use single day counts directly
```

## Configuration

### Pipeline Configuration (`performance_metrics.json`)
```json
{
  "description": "Performance Metrics pipeline with dynamic mode selection.",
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
    },
    "default": {"algorithm": "simplified", "time_window": 15}
  }
}
```

## Coordinator Logging

The coordinator provides INFO-level logging for data fetches:

```
[BASE] Fetching data for version 'FIRMWARE_V1' date=2025-01-15 window=15days
[BASE] Fetched 150 rows for version 'FIRMWARE_V1'
[COMPARE] Fetching data for version 'FIRMWARE_V2' date=2025-01-15 window=1days
[COMPARE] Fetched 25 rows for version 'FIRMWARE_V2'
Data filtered - base_affected=25, compare_affected=25, base_statistical=150
```

## Decision Logic

### Simplified Mode (PRE releases)
1. **Base Zero Rule**: If base_affected_count = 0 → "No Go"
2. **Primary Rule**: If compare% ≤ base% → "Go", else → "No Go"

### 3-Sigma Mode (POST releases)
1. **Base Zero Rule**: If base_affected_count = 0 → "No Go"
2. **Calculate Threshold**: `threshold = (3 × std_dev) + moving_average`
3. **Primary Decision**: If compare% > threshold → "No Go", else → "Go"
4. **Post-processing Rules**:
   - If |R.Freq.Diff| < 5% → "Go"
   - If compare% < 10% → "Go"
   - If R.Freq.Diff > 100% AND compare% > 0.05% → "No Go"
   - If compare% ≤ 0.00021% → "Go"

## Metrics Calculator Methods

### calculate_metrics_separated()
Primary method called by coordinator with pre-separated data:

```python
calc_params = {
    "base_raw_data": base_affected_df,      # Pre-filtered base DataFrame
    "compare_raw_data": compare_affected_df, # Pre-filtered compare DataFrame
    "base_statistical_data": base_statistical_df,  # 15-day statistical window
    "base_version": base_version,
    "compare_version": compare_version,
    "vtc_entry": vtc_entry,
    "release_type": release_type,
    "affected_window_days": affected_window,
    "statistical_window_days": statistical_window,
}
metrics_result = calculator.calculate_metrics_separated(**calc_params)
```

### Helper Methods
- `_calculate_affected_counts_separated()` - Calculates affected counts without version filtering
- `_calculate_historical_stats_separated()` - Uses `metrics_average` when available
- `_extract_percentiles()` - Extracts percentile values from data

## Historical Statistics Calculation

The calculator uses `metrics_average` when available to prevent garbage values:

```python
if has_metrics_average:
    # Use pre-calculated percentage (PREFERRED)
    daily_percentages = code_data.groupby("metrics_date")["metrics_average"].mean()
elif "total_count" in code_data.columns:
    # Calculate from count/total_count
    daily_percentage = (count / total_count) * 100
else:
    # Return 0 to prevent garbage from count/total_devices
    return {"moving_average": 0.0, "standard_deviation": 0.0}
```

## Registration in ata_main_service.py

The feature is registered in two places:

### 1. Bulk Fetch Skip List (Line ~408)
```python
if feature in ('all_issues_error_compare', 'crashes', 'performance_metrics', 'pa_events', 'data_load_average'):
    # Skip bulk fetch - coordinator performs per-VTC data fetch
```

### 2. Coordinator Routing (Lines ~1085-1100)
```python
elif feature == 'performance_metrics':
    from shared.ATA.orchestration.coordinators.performance_metrics_workflow_coordinator import PerformanceMetricsWorkflowCoordinator
    performance_coordinator = PerformanceMetricsWorkflowCoordinator(
        self.connection_manager,
        self.service_registry,
    )
    all_results = performance_coordinator.process_vtc_entries(vtc_entries, parameters_dict)
```

## Usage

### Event Format
```json
{
  "compare_date": "2025-07-24",
  "feature": "performance_metrics",
  "platform": "rdkb",
  "partner": "Comcast",
  "store_results": true
}
```

### Expected Output
```json
{
  "decision": "Go",
  "parameters": [
    {
      "marker": "ERROR_CODE_001",
      "decision": "Go",
      "reasoning": "within_acceptable_limits",
      "base_metrics": 0.5,
      "compare_metrics": 0.3,
      "difference": -40.0,
      "base_moving_average": 0.45,
      "base_standard_deviation": 0.12,
      "base_affected_count": 150,
      "compare_affected_count": 90,
      "base_total_device_count": 30000,
      "compare_total_devices": 30000,
      "base_25_percentile": 0.15,
      "base_50_percentile": 0.35,
      "base_75_percentile": 0.55,
      "base_90_percentile": 0.72,
      "base_95_percentile": 0.85,
      "base_99_percentile": 0.95,
      "compare_25_percentile": 0.10,
      "compare_50_percentile": 0.25,
      "compare_75_percentile": 0.42,
      "compare_90_percentile": 0.58,
      "compare_95_percentile": 0.70,
      "compare_99_percentile": 0.82
    }
  ],
  "metadata": {
    "decision_mode": "3sigma",
    "total_markers": 1,
    "no_go_markers": 0
  }
}
```

## Percentile Output Fields

Performance metrics includes percentile values for both base and compare versions when available in the daily_metrics data:

| Field | Description |
|-------|-------------|
| `base_25_percentile` | 25th percentile of base version metrics |
| `base_50_percentile` | 50th percentile (median) of base version metrics |
| `base_75_percentile` | 75th percentile of base version metrics |
| `base_90_percentile` | 90th percentile of base version metrics |
| `base_95_percentile` | 95th percentile of base version metrics |
| `base_99_percentile` | 99th percentile of base version metrics |
| `compare_25_percentile` | 25th percentile of compare version metrics |
| `compare_50_percentile` | 50th percentile (median) of compare version metrics |
| `compare_75_percentile` | 75th percentile of compare version metrics |
| `compare_90_percentile` | 90th percentile of compare version metrics |
| `compare_95_percentile` | 95th percentile of compare version metrics |
| `compare_99_percentile` | 99th percentile of compare version metrics |

### Percentile Source

Percentiles are extracted from the `daily_metrics` collection fields:
- `metrics_25_percentile`
- `metrics_50_percentile`
- `metrics_75_percentile`
- `metrics_90_percentile`
- `metrics_95_percentile`
- `metrics_99_percentile`

For PRE releases, percentiles are averaged across all days in the affected window.

## Configuration Parameters

### Core Thresholds
```json
"parameters": {
  "ultra_low_threshold": 0.00021,
  "percentage_diff_threshold": 100,
  "sigma_multiplier": 3,
  "CONFIG_ATA_STD_MULTIPLIER": 3.0, 
  "CONFIG_ATA_FREQ_DIFF_THRESHOLD": 5.0,
  "CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD": 10.0,
  "CONFIG_ATA_MIN_DEVICE_THRESHOLD": 0
}
```

### Parameter Descriptions

| Parameter | Value | Description |
|-----------|-------|-------------|
| `ultra_low_threshold` | 0.00021 | Auto "Go" if compare% ≤ this value |
| `percentage_diff_threshold` | 100 | "No Go" if R.Freq.Diff > 100% AND compare% > 0.05% |
| `CONFIG_ATA_STD_MULTIPLIER` | 3.0 | Standard deviation multiplier for 3-sigma |
| `CONFIG_ATA_FREQ_DIFF_THRESHOLD` | 5.0 | Override to "Go" if |R.Freq.Diff| < 5% |
| `CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD` | 10.0 | Override to "Go" if compare% < 10% |

## Calculation Examples

### R.Freq.Diff Calculation
```
base_percentage = 2.5%
compare_percentage = 3.0%
R.Freq.Diff = ((3.0 - 2.5) / 2.5) × 100 = 20.0%
```

### 3-Sigma Threshold Calculation
```
moving_average = 2.1%
standard_deviation = 0.8%
threshold = (3.0 × 0.8) + 2.1 = 4.5%
```

### PRE Release Averaging Example
```
Day 1: count=100, Day 2: count=120, Day 3: count=80
Total: 300, Days: 3
Average count: 100
Percentage: (100 / total_devices) × 100
```

## Penetration Support

The coordinator fully supports:
- **Single penetrations**: I1, PP1, general_population
- **Combined penetrations**: I1_I2, PP1_PP2, I1_I2_PP1_PP2
- **Subtype suffixes**: I1_ewan, general_population_fdx
- **Gate-wise overrides**: Applied automatically via `apply_gate_wise_override()`

## Monitoring

Key metrics to monitor:
- `[BASE] Fetched N rows` - Base data availability
- `[COMPARE] Fetched N rows` - Compare data availability
- `Data filtered - base_affected=N` - Filtered row counts
- Execution time (should be < 1 minute)
- Decision distribution (Go vs No Go ratio)

---

This feature implements the all_issues golden pattern for comprehensive performance analysis with complete data separation and proper PRE/POST release handling.
