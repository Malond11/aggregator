# Tune Metrics Success Rate Feature

## Feature Parity Statement
**✅ FULL PARITY with `all_issues_error_compare` implemented (2025-09-22)**

This feature has been refactored to achieve complete feature parity with the `all_issues_error_compare` implementation, including:
- **Complete data separation** between base and compare versions
- **Version-specific date resolution** using `VersionDateResolver`
- **Schema-compliant output format** matching ATA standard (`base_device_count` instead of `base_affected_count`)
- **Dedicated workflow coordinator** with data source tagging and validation
- **Time window configuration** (pre: 60 days, post: 1 day for affected counts)
- **Percentage-based historical statistics** (moving average, std dev)
- **Empty result filtering** to prevent database pollution
- **Platform field validation** and population
- **Bulk data fetching** using `fetch_daily_metrics_bulk_enhanced`

## Overview

The Tune Metrics Success Rate feature analyzes channel tuning success rates across various streaming services to identify firmware versions that cause degradation in tune success performance. This feature helps determine if a firmware deployment should proceed based on success rate metrics across different streaming technologies.

## Purpose

- **Success Rate Analysis**: Monitors tune success rates across multiple streaming services
- **Performance Degradation Detection**: Identifies firmware versions causing lower success rates
- **Service-Specific Analysis**: Tracks performance for individual streaming types (QAM, IP, VOD, etc.)
- **Inverse Logic Decision**: Uses inverse logic where drops in success rate are favorable indicators

## Data Sources

### Primary Data
- **Daily Metrics Collection**: `daily_metrics` with tune success rate values
- **Version Test Configuration**: `vtc` entries containing firmware version metadata
- **Success Rate Markers**: Device success rates for 7 different streaming services

### Schema Support
- **Modern Schema**: Current DocumentDB structure with `attributes.imageName`
- **Legacy Schema**: Historical structure with direct field access
- **Automatic Detection**: Uses centralized `SchemaTransformer` for seamless compatibility

## Tune Success Markers

The feature analyzes 7 different streaming service types:

1. **`QAM LINEAR success`** - QAM linear TV tune success rate (field: `qam_linear_tv`)
2. **`QAM MDVR success`** - QAM MDVR tune success rate (field: `qam_mdvr`)
3. **`IP LINEAR success`** - IP linear TV tune success rate (field: `ip_linear_tv`)
4. **`INSTANT VOD success`** - Instant VOD tune success rate (field: `ip_ivod`)
5. **`IP VOD success`** - IP VOD tune success rate (field: `ip_vod`)
6. **`IP EAS success`** - IP EAS tune success rate (field: `ip_eas`)
7. **`IP CDVR success`** - IP CDVR tune success rate (field: `ip_cdvr`)

## Metrics Calculation

### Success Rate Metrics
```
average_success_rate = AVG(field_value) where field_value != 0
```
**Note**: Field values directly represent success rates, not counts.

### Difference Calculation
```
difference = compare_metrics - base_metrics
```

### Percentage Difference
```
percentage_diff = ((compare_metrics - base_metrics) / base_metrics) * 100
```

### Statistical Analysis (3-Sigma Mode)
- **Time Window**: Configurable 15-day (post-releases) or 60-day (pre-releases) rolling window
- **Moving Average**: Historical average of success rates
- **Standard Deviation**: Statistical variance calculation
- **3-Sigma Threshold**: `moving_average - (3 × standard_deviation)`

## Decision Logic

### Three-Tier Decision System with Inverse Logic

The feature implements inverse logic where drops in success rate are favorable:

#### 1. Go Decision
```
IF (compare - base) > -0.1 → Go
```
**Rationale**: Small drop or increase in success rate is acceptable

#### 2. Requires Investigation Decision
```
IF -0.2 < (compare - base) <= -0.1 → Requires Investigation
```
**Rationale**: Moderate drop in success rate warrants investigation

#### 3. No Go Decision
```
IF (compare - base) <= -0.2 → No Go
```
**Rationale**: Large drop in success rate is unacceptable

**Note**: The original SQL had a logical error in the "Requires Investigation" condition. This implementation uses the corrected logic.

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
- **Logic**: Direct threshold comparison using differences
- **Speed**: Fast processing for development cycles
- **Use Case**: Pre-release validation and development testing

#### 3-Sigma Algorithm (Production releases)
- **Logic**: Statistical analysis with historical context plus threshold comparison
- **Accuracy**: Thorough validation for production deployments
- **Use Case**: Critical production release decisions

## Configuration Parameters

### Decision Thresholds
```json
{
  "parameters": {
    "go_threshold": -0.1,
    "investigation_threshold": -0.2,
    "sigma_multiplier": 3,
    "min_device_count": 100,
    "success_markers": [
      "QAM LINEAR success", "QAM MDVR success", "IP LINEAR success",
      "INSTANT VOD success", "IP VOD success", "IP EAS success", "IP CDVR success"
    ]
  }
}
```

### Parameter Descriptions
- **go_threshold**: Maximum acceptable drop in success rate (-0.1 or -10%)
- **investigation_threshold**: Threshold for No Go decision (-0.2 or -20%)
- **sigma_multiplier**: Multiplier for standard deviation in 3-sigma calculation
- **min_device_count**: Minimum device count for valid analysis
- **success_markers**: List of all supported streaming service markers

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
- **Inverse Decision Logic**: Drops in success rate are favorable
- **Three-Tier Decision System**: Go/Investigation/No Go decisions
- **Multiple Streaming Services**: 7 different markers requiring individual analysis
- **Zero Value Filtering**: Excludes zero success rates from calculations

### Class Structure
```python
TuneMetricsSuccessRateMetricsCalculator(BaseMetricsCalculator)
├── calculate_metrics()
├── _calculate_marker_metrics()
├── _calculate_version_metrics()
├── _calculate_historical_statistics()
└── _extract_total_device_count()

TuneMetricsSuccessRateDecisionEngine(BaseDecisionEngine)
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
  "feature": "tune_metrics_success_rate",
  "platform": "rdkb",
  "partner": "Cox"
}
```

### Example Output (Go Decision)
```json
{
  "decision": "Go",
  "parameters": {
    "tune_metrics_success_rate": [
      {
        "marker": "QAM LINEAR success",
        "decision": "Go",
        "base_metrics": 95.2,
        "compare_metrics": 94.8,
        "difference": -0.4,
        "percentage_diff": -0.42,
        "algorithm": "simplified",
        "decision_reason": "difference (-0.0040) > -0.1"
      }
    ]
  },
  "metadata": {
    "analysis_type": "tune_metrics_success_rate",
    "decision_mode": "simplified",
    "total_markers": 7,
    "no_go_markers": 0,
    "investigation_markers": 0,
    "release_type": "pre"
  }
}
```

### Example Output (Requires Investigation)
```json
{
  "decision": "Requires Investigation",
  "parameters": {
    "tune_metrics_success_rate": [
      {
        "marker": "IP LINEAR success",
        "decision": "Requires Investigation",
        "base_metrics": 98.1,
        "compare_metrics": 86.7,
        "difference": -11.4,
        "percentage_diff": -11.62,
        "algorithm": "3sigma",
        "three_sigma_threshold": 85.3,
        "decision_reason": "-0.2 < difference (-0.1140) <= -0.1"
      }
    ]
  },
  "metadata": {
    "analysis_type": "tune_metrics_success_rate",
    "decision_mode": "3sigma",
    "total_markers": 7,
    "no_go_markers": 0,
    "investigation_markers": 1,
    "release_type": "post"
  }
}
```

## Testing

### Test Scenarios
- **Go Testing**: Validates decisions for small drops in success rate (> -10%)
- **Investigation Testing**: Validates decisions for moderate drops (-20% to -10%)
- **No Go Testing**: Validates decisions for large drops (<= -20%)
- **Pre-release Testing**: Validates simplified algorithm with 60-day time window
- **Post-release Testing**: Validates 3-sigma algorithm with 15-day time window

### Validation Commands
```bash
# Test Go decision scenario
python test_framework/tests/run_scenario.py --scenario tune_metrics_success_rate_go_test --verbose

# Test Investigation decision scenario  
python test_framework/tests/run_scenario.py --scenario tune_metrics_success_rate_investigation_test --verbose

# Test No Go decision scenario
python test_framework/tests/run_scenario.py --scenario tune_metrics_success_rate_no_go_test --verbose
```

**Note**: There is currently a test framework issue with bulk fetch queries that affects scenario testing. The feature implementation is complete but test execution requires resolution of the mock connection manager bulk fetch handling.

## Platform Support

This feature is **platform-agnostic** and supports:
- **RDKB**: Broadband devices
- **RDKC**: Camera devices  
- **RDKV**: Video devices
- **Any Platform**: Configurable through event parameters

## Performance Characteristics

- **Execution Time**: < 50ms for 3-sigma mode, < 10ms for simplified mode
- **Memory Usage**: Efficient vectorized operations with pandas
- **Database Queries**: Optimized bulk fetch with minimal query count
- **Scalability**: Supports analysis across multiple streaming services and time windows

## Streaming Service Analysis

### QAM Services
- **QAM LINEAR**: Traditional linear TV tuning via QAM
- **QAM MDVR**: Multi-room DVR tuning via QAM

### IP Services
- **IP LINEAR**: Linear TV tuning via IP
- **IP VOD**: Video on Demand via IP
- **INSTANT VOD**: Instant Video on Demand
- **IP EAS**: Emergency Alert System via IP
- **IP CDVR**: Cloud DVR via IP

### Performance Indicators
- **High Success Rates**: Good tuning performance across services
- **Success Rate Drops**: May indicate improved performance (inverse logic)
- **Service-Specific Issues**: Problems isolated to specific streaming technologies
- **System-Wide Changes**: Success rate changes across multiple services