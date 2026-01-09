# Bootup Time Analysis Feature

## Overview
The Bootup Time feature analyzes device initialization performance across 13 different bootup stages to determine if a firmware version is ready for deployment. It evaluates boot performance metrics using percentile analysis and statistical comparisons to ensure devices boot within acceptable time thresholds.

## Business Value
- **Performance Validation**: Ensures new firmware doesn't degrade boot times
- **User Experience**: Protects against slow boot issues that impact customer satisfaction
- **System Stability**: Identifies boot performance regressions before production deployment
- **Detailed Insights**: Provides stage-by-stage boot performance analysis

## Bootup Markers Analyzed
The feature analyzes 13 specific bootup stages:

1. **btime_cpenter** - CPE initialization entry
2. **btime_cpexit** - CPE initialization exit
3. **btime_eth** - Ethernet initialization
4. **btime_laninit** - LAN initialization
5. **btime_mesh** - Mesh network initialization
6. **btime_moca** - MoCA network initialization
7. **btime_oprtnl** - Operational readiness
8. **btime_wanup** - WAN connection establishment
9. **btime_wcpenter** - WebPA CPE entry
10. **btime_wcpexit** - WebPA CPE exit
11. **btime_webpa** - WebPA service initialization
12. **btime_wifibcast** - WiFi broadcast setup
13. **btime_xhome** - XHome service initialization

## Decision Logic

### Primary Decision Rules
The feature uses different decision criteria based on comparison type:

#### Date Wise Comparison (Production Releases)
For production deployments, uses strict statistical thresholds:
1. **Base Check**: If base_affected_count = 0 → **No Go** (no baseline data)
2. **Statistical Check**: If ALL conditions are true → **No Go**:
   - `(3 × std_dev) + moving_avg < compare_metrics`
   - `percentage_diff > 100%`
   - `compare_metrics > 0.05`
3. **Ultra-low Check**: If `compare_metrics < 0.00021` → **Go** (minimal impact)
4. **Default**: **Go**

#### Non-Date Wise Comparison (Pre-releases)
For pre-release validation, uses absolute difference checks:
1. **Absolute Difference Check**: If BOTH conditions are true → **No Go**:
   - `(compare_metrics - moving_avg) > 2` (seconds)
   - `(3 × std_dev) + moving_avg < compare_metrics`
2. **Default**: **Go**

### Dynamic Algorithm Selection
- **Pre-releases**: Uses simplified comparison with 60-day analysis window
- **Post-releases**: Uses 3-sigma statistical analysis with 15-day window
- **Configurable**: Algorithm and time window selected based on VTC release_type

## Metrics Calculation

### Performance Metrics
For each bootup marker, the feature calculates:
- **Average boot time** (mean)
- **Device count** reporting the metric
- **Percentile distribution**:
  - 25th percentile (P25)
  - 50th percentile (P50 - median)
  - 75th percentile (P75)
  - 90th percentile (P90)
  - 99th percentile (P99)

### Data Quality
- Filters out outliers where `mean > 1000` seconds
- Ensures statistical validity with device count thresholds
- Handles missing data gracefully with appropriate fallbacks

### Statistical Analysis
- **Moving Average**: 15-day rolling average for baseline performance
- **Standard Deviation**: Measures performance variability
- **Percentage Difference**: `((compare - base) / base) × 100`

## Configuration Parameters

### Thresholds (from bootup_time.json)
```json
{
  "ultra_low_threshold": 0.00021,
  "date_wise_min_threshold": 0.05,
  "percentage_diff_threshold": 100,
  "absolute_diff_threshold": 2,
  "sigma_multiplier": 3,
  "mean_filter_threshold": 1000
}
```

### Decision Modes
```json
{
  "pre": {"algorithm": "simplified", "time_window": 60},
  "post": {"algorithm": "3sigma", "time_window": 15},
  "default": {"algorithm": "simplified", "time_window": 15}
}
```

## Example Analysis

### Input Event
```json
{
  "compare_date": "2024-07-16",
  "feature": "bootup_time",
  "platform": "rdkb",
  "partner": "cox"
}
```

### Output Structure
```json
{
  "decision": "Go",
  "parameters": [
    {
      "marker": "btime_eth",
      "decision": "Go",
      "metrics": {
        "base_percentage": 45.2,
        "compare_percentage": 46.8,
        "percentage_diff": 3.5,
        "base_device_count": 15000,
        "compare_device_count": 14500,
        "decision": "Go",
        "base_perc_50": 42.0,
        "compare_perc_50": 43.5,
        "base_perc_90": 58.0,
        "compare_perc_90": 59.2
      }
    }
  ],
  "metadata": {
    "analysis_type": "bootup_time",
    "decision_mode": "3sigma",
    "total_markers": 13,
    "no_go_markers": 0,
    "release_type": "post"
  }
}
```

## Testing

### Scenario Tests
Run specific test scenarios:
```bash
# Pre-release scenario (simplified mode, 60-day window)
python test_framework/tests/run_scenario.py --scenario bootup_time_pre_test

# Post-release scenario (3-sigma mode, 15-day window)
python test_framework/tests/run_scenario.py --scenario bootup_time_post_test
```

### Key Test Cases
1. **Percentile Calculations**: Verify P25, P50, P75, P90, P99 accuracy
2. **Date Wise Logic**: Test statistical threshold application
3. **Non-Date Wise Logic**: Test absolute difference checks
4. **Ultra-low Threshold**: Verify automatic Go for minimal changes
5. **Missing Data**: Test graceful handling of incomplete metrics

## Operational Considerations

### Performance Impact
- Analyzes up to 13 markers per VTC entry
- Calculates percentiles requiring full data distribution
- Uses vectorized operations for efficiency

### Monitoring
- Monitor for missing bootup markers in telemetry
- Track percentile distributions for performance trends
- Alert on significant boot time degradations

### Common Issues
1. **Missing Markers**: Some devices may not report all 13 markers
2. **Outlier Data**: Very high boot times (>1000s) are filtered
3. **Low Device Counts**: Statistical significance requires minimum devices

## Integration Points
- **Data Source**: DocumentDB daily_metrics collection
- **VTC Integration**: Uses VTC entries for version comparison
- **Pipeline Engine**: Supports dynamic time window resolution
- **Schema Transformation**: Handles modern nested to legacy flat conversion