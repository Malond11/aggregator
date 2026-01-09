# Unscheduled Reboots Feature

## Overview

The Unscheduled Reboots feature analyzes device reboot patterns outside of maintenance windows to identify problematic firmware versions that cause excessive unscheduled reboots. This feature helps determine if a firmware deployment should proceed based on reboot stability metrics.

## Purpose

- **Device Stability Analysis**: Monitors unexpected device reboots that occur outside planned maintenance windows
- **Deployment Safety**: Prevents deployment of firmware versions that cause increased device instability
- **Maintenance Window Filtering**: Excludes reboots during maintenance hours (6 AM - 12 PM) to focus on unscheduled events
- **Statistical Analysis**: Uses 3-sigma analysis for production releases and simplified comparison for pre-releases

## Data Sources

### Primary Data
- **Daily Metrics Collection**: `daily_metrics` with unscheduled reboot markers
- **Version Test Configuration**: `vtc` entries containing firmware version metadata
- **Reboot Markers**: Device events matching patterns: `%_reset`, `%_reboot`, `%_Reboot`

### Schema Support
- **Modern Schema**: Current DocumentDB structure with `attributes.imageName`
- **Legacy Schema**: Historical structure with direct field access
- **Automatic Detection**: Uses centralized `SchemaTransformer` for seamless compatibility

## Metrics Calculation

### Reboot Percentage Formula
```
reboot_percentage = (reboot_count / total_device_count) * 100
```

### Percentage Difference Calculation
```
percentage_diff = ((compare_percentage - base_percentage) / base_percentage) * 100
```

### Maintenance Window Filtering
- **Excluded Hours**: 6 AM to 12 PM (maintenance window)
- **Focus**: Unscheduled reboots outside planned maintenance times
- **Implementation**: Time-based filtering when timestamp data is available

### Statistical Analysis (3-Sigma Mode)
- **Time Window**: Configurable 15-day (post-releases) or 60-day (pre-releases) rolling window
- **Moving Average**: Historical average of reboot percentages
- **Standard Deviation**: Statistical variance calculation
- **3-Sigma Threshold**: `(3 × standard_deviation) + moving_average`

## Decision Logic

### Complex Decision Tree

The feature implements sophisticated decision logic based on the original SQL analysis:

#### 1. Base Affected Count Check
```
IF base_affected_count = 0 → No Go
```
**Rationale**: Zero base reboot count indicates unreliable baseline data

#### 2. Ultra-Low Threshold
```
IF compare_metrics < 0.00021 → Go
```
**Rationale**: Extremely low reboot rates are always acceptable

#### 3. Date Wise Comparison (Production Releases)
```
IF comparison_type = "Date Wise Comparison" AND
   3_sigma_threshold < compare_metrics AND
   percentage_diff > 100% AND
   compare_metrics > 0.05
→ No Go
```

#### 4. Non-Date Wise Comparison (Version Releases)
```
IF comparison_type ≠ "Date Wise Comparison" AND
   (compare_metrics - moving_average) > 2 AND
   3_sigma_threshold < compare_metrics
→ No Go
```

#### 5. Default Decision
```
All other cases → Go
```

## Dynamic Algorithm Selection

### Release Type Configuration
```json
{
  "decision_modes": {
    "pre": {
      "algorithm": "simplified",
      "time_window": 60
    },
    "post": {
      "algorithm": "3sigma", 
      "time_window": 15
    },
    "default": {
      "algorithm": "simplified",
      "time_window": 15
    }
  }
}
```

### Algorithm Behaviors

#### Simplified Algorithm (Pre-releases)
- **Logic**: Pure comparison (`compare% <= base% → Go`)
- **Speed**: Fast processing for development cycles
- **Use Case**: Pre-release validation and development testing

#### 3-Sigma Algorithm (Production releases)
- **Logic**: Complex statistical analysis with historical context
- **Accuracy**: Thorough validation for production deployments
- **Use Case**: Critical production release decisions

## Configuration Parameters

### Decision Thresholds
```json
{
  "parameters": {
    "ultra_low_threshold": 0.00021,
    "date_wise_min_threshold": 0.05,
    "percentage_diff_threshold": 100,
    "non_date_wise_diff_threshold": 2,
    "sigma_multiplier": 3,
    "maintenance_window_start": 6,
    "maintenance_window_end": 12
  }
}
```

### Parameter Descriptions
- **ultra_low_threshold**: Automatic Go threshold for extremely low reboot rates
- **date_wise_min_threshold**: Minimum percentage for Date Wise No Go decisions
- **percentage_diff_threshold**: Percentage difference threshold for Date Wise logic
- **non_date_wise_diff_threshold**: Absolute difference threshold for Version Wise logic
- **sigma_multiplier**: Multiplier for standard deviation in 3-sigma calculation
- **maintenance_window_start/end**: Hours defining maintenance window (6 AM - 12 PM)

## Time Window Configuration

### Dynamic Time Windows
- **Pre-releases**: 60-day window for broader historical context
- **Post-releases**: 15-day window for focused recent analysis
- **Automatic Resolution**: Pipeline engine resolves time windows before data fetching

### Performance Optimization
- **Bulk Fetch**: Single optimized database query for all time periods
- **Cached Resolution**: VTC-specific time windows cached for efficiency
- **Memory Processing**: In-memory filtering of pre-fetched data

## Implementation Details

### Custom Components Required
This feature uses custom implementation due to:
- **Complex Decision Logic**: Multi-path decision tree with Date Wise vs Non-Date Wise logic
- **Maintenance Window Filtering**: Time-based exclusion of planned reboots
- **Non-Standard No Go Conditions**: Base affected count = 0 → No Go rule
- **3-Sigma Statistical Analysis**: Moving averages and standard deviation calculations

### Class Structure
```python
UnscheduledRebootsMetricsCalculator(BaseMetricsCalculator)
├── calculate_metrics()
├── _calculate_version_metrics()
├── _calculate_historical_statistics()
└── _extract_device_counts()

UnscheduledRebootsDecisionEngine(BaseDecisionEngine)
├── calculate_decision_for_all_markers()
├── _apply_simplified_decision_logic()
├── _apply_3sigma_decision_logic()
└── _load_parameters_from_config()
```

## Example Usage

### Event Parameters
```json
{
  "compare_date": "2025-06-24",
  "feature": "unscheduled_reboots",
  "platform": "rdkb",
  "partner": "Cox"
}
```

### Example Output (Simplified Mode)
```json
{
  "decision": "Go",
  "parameters": {
    "unscheduled_reboots": [
      {
        "marker": "usr_reset",
        "decision": "Go",
        "base_affected_count": 50,
        "compare_affected_count": 30,
        "base_metrics": 0.5,
        "compare_metrics": 0.375,
        "percentage_diff": -25.0,
        "algorithm": "simplified"
      }
    ]
  },
  "metadata": {
    "analysis_type": "unscheduled_reboots",
    "decision_mode": "simplified",
    "total_markers": 1,
    "no_go_markers": 0,
    "release_type": "pre"
  }
}
```

### Example Output (3-Sigma Mode)
```json
{
  "decision": "No Go",
  "parameters": {
    "unscheduled_reboots": [
      {
        "marker": "usr_reset",
        "decision": "No Go",
        "base_affected_count": 75,
        "compare_affected_count": 120,
        "base_metrics": 0.5,
        "compare_metrics": 1.0,
        "percentage_diff": 100.0,
        "algorithm": "3sigma",
        "moving_average": 0.45,
        "std_dev": 0.05,
        "comparison_type": "Date Wise Comparison"
      }
    ]
  },
  "metadata": {
    "analysis_type": "unscheduled_reboots",
    "decision_mode": "3sigma",
    "total_markers": 1,
    "no_go_markers": 1,
    "release_type": "post"
  }
}
```

## Testing

### Test Scenarios
- **Pre-release Testing**: Validates simplified algorithm with 60-day time window
- **Post-release Testing**: Validates 3-sigma algorithm with 15-day time window
- **Edge Case Testing**: Tests base_affected_count = 0 and ultra-low threshold conditions

### Validation Commands
```bash
# Test pre-release scenario
python test_framework/tests/run_scenario.py --scenario unscheduled_reboots_pre_test --verbose

# Test post-release scenario  
python test_framework/tests/run_scenario.py --scenario unscheduled_reboots_post_test --verbose
```

## Platform Support

This feature is **platform-agnostic** and supports:
- **RDKB**: Broadband devices
- **RDKC**: Camera devices  
- **RDKV**: Video devices
- **Any Platform**: Configurable through event parameters

## Maintenance Window Enhancement

While the current implementation includes maintenance window configuration parameters, the actual timestamp-based filtering will be enhanced when detailed timestamp data becomes available in the DocumentDB implementation. The framework is prepared for this enhancement.

## Performance Characteristics

- **Execution Time**: < 50ms for 3-sigma mode, < 10ms for simplified mode
- **Memory Usage**: Efficient vectorized operations with pandas
- **Database Queries**: Optimized bulk fetch with minimal query count
- **Scalability**: Supports analysis across multiple markers and time windows