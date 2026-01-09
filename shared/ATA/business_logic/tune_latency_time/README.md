# Tune Latency Time Feature

## Feature Parity Statement

This feature has been refactored to achieve **full parity with all_issues_error_compare** implementation while maintaining feature-specific decision logic. The implementation includes:

### Achieved Parity Features:
- ✅ Complete data separation between base and compare versions
- ✅ Separate fetch functions per version (no data blending)
- ✅ Data tagging with `_data_source` and `_doc_id`
- ✅ Uses `fetch_daily_metrics_bulk_enhanced` with datetime objects
- ✅ Platform field population for missing values
- ✅ Percentage-based historical statistics (moving average, std dev)
- ✅ Pre-release averaging over affected window
- ✅ Vectorized marker processing
- ✅ Version date resolution via VersionDateResolver
- ✅ ATA schema compliance with field transformations
- ✅ Enhanced logging with parity markers (✅) and anomaly warnings (⚠️)
- ✅ Dedicated workflow coordinator with process_vtc_entries interface
- ✅ Pipeline configuration with decision modes
- ✅ Impact score explicitly excluded (not applicable to this feature)

### Feature-Specific Logic:
- **Absolute difference calculation**: Uses seconds difference (compare - base) rather than percentage
- **Binary decision system**: Only "Go" or "No Go" outputs permitted (investigation tier mapped to No Go)
- **Dynamic algorithm selection**: Simplified (pre-releases) vs 3-sigma (post-releases)
- **Threshold-based decisions**: 0.1s for Go boundary, 0.2s for investigation/No Go boundary

## Overview

The Tune Latency Time feature analyzes channel tuning performance across various streaming services to identify firmware versions that cause excessive tune latency. This feature helps determine if a firmware deployment should proceed based on tune latency metrics across different streaming technologies.

## Purpose

- **Tune Performance Analysis**: Monitors tune latency times across multiple streaming services
- **Performance Degradation Detection**: Identifies firmware versions causing slower channel tuning
- **Service-Specific Analysis**: Tracks performance for individual streaming types (QAM, IP, VOD, etc.)
- **Three-Tier Decision Logic**: Provides Go/Requires Investigation/No Go decisions based on latency increases

## Data Sources

### Primary Data
- **Daily Metrics Collection**: `daily_metrics` with tune latency marker values
- **Version Test Configuration**: `vtc` entries containing firmware version metadata
- **Tune Latency Markers**: Device tune latency times for 7 different streaming services

### Schema Support
- **Modern Schema**: Current DocumentDB structure with `attributes.imageName`
- **Legacy Schema**: Historical structure with direct field access
- **Automatic Detection**: Uses centralized `SchemaTransformer` for seamless compatibility

## Tune Latency Markers

The feature analyzes 7 different streaming service types:

1. **`QAM LINEAR`** - QAM linear TV tune latency (field: `qam_linear_tv`)
2. **`QAM MDVR`** - QAM MDVR tune latency (field: `qam_mdvr`)
3. **`IP LINEAR`** - IP linear TV tune latency (field: `ip_linear_tv`)
4. **`INSTANT VOD`** - Instant VOD tune latency (field: `ip_ivod`)
5. **`IP VOD`** - IP VOD tune latency (field: `ip_vod`)
6. **`IP EAS`** - IP EAS tune latency (field: `ip_eas`)
7. **`IP CDVR`** - IP CDVR tune latency (field: `ip_cdvr`)

## Metrics Calculation

### Tune Latency Metrics
```
average_tune_latency = AVG(marker_value) where marker_value > 0
```
**Note**: Marker values represent actual tune latency times in seconds, not percentages.

### Absolute Difference Calculation
```
difference = compare_latency - base_latency
```
**Note**: This feature uses absolute difference, not relative percentage like other ATA features.

### Statistical Analysis (3-Sigma Mode)
- **Time Window**: Configurable 15-day (post-releases) or 60-day (pre-releases) rolling window
- **Moving Average**: Historical average of tune latency times
- **Standard Deviation**: Statistical variance calculation
- **3-Sigma Threshold**: `(3 × standard_deviation) + moving_average`

## Decision Logic

### Three-Tier Decision System

The feature implements unique three-tier decision logic:

#### 1. Go Decision
```
IF (compare_latency - base_latency) <= 0.1 seconds → Go
```
**Rationale**: Minimal latency increase (≤100ms) is acceptable

#### 2. Requires Investigation Decision
```
IF 0.1 < (compare_latency - base_latency) <= 0.2 seconds → Requires Investigation
```
**Rationale**: Moderate latency increase (100-200ms) warrants investigation

#### 3. No Go Decision
```
IF (compare_latency - base_latency) > 0.2 seconds → No Go
```
**Rationale**: Significant latency increase (>200ms) is unacceptable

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
- **Logic**: Direct threshold comparison using absolute differences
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
    "go_threshold": 0.1,
    "investigation_threshold": 0.2,
    "sigma_multiplier": 3,
    "tune_markers": [
      "QAM LINEAR", "QAM MDVR", "IP LINEAR",
      "INSTANT VOD", "IP VOD", "IP EAS", "IP CDVR"
    ]
  }
}
```

### Parameter Descriptions
- **go_threshold**: Maximum acceptable latency increase (0.1 seconds)
- **investigation_threshold**: Threshold for No Go decision (0.2 seconds)
- **sigma_multiplier**: Multiplier for standard deviation in 3-sigma calculation
- **tune_markers**: List of all supported streaming service markers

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
- **Three-Tier Decision Logic**: Unique Go/Investigation/No Go decision system
- **Absolute Difference Calculation**: Uses seconds difference instead of relative percentages
- **Multiple Streaming Services**: 7 different markers requiring individual analysis
- **Zero Value Filtering**: Excludes zero latency values for accurate averages

### Class Structure
```python
TuneLatencyTimeMetricsCalculator(BaseMetricsCalculator)
├── calculate_metrics()
├── _calculate_marker_metrics()
├── _calculate_version_metrics()
├── _calculate_historical_statistics()
└── _extract_total_device_count()

TuneLatencyTimeDecisionEngine(BaseDecisionEngine)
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
  "feature": "tune_latency_time",
  "platform": "rdkb",
  "partner": "Cox"
}
```

### Example Output (Go Decision)
```json
{
  "decision": "Go",
  "parameters": {
    "tune_latency_time": [
      {
        "marker": "QAM LINEAR",
        "decision": "Go",
        "base_metrics": 2.1,
        "compare_metrics": 2.15,
        "difference": 0.05,
        "algorithm": "simplified"
      },
      {
        "marker": "IP LINEAR",
        "decision": "Go",
        "base_metrics": 1.5,
        "compare_metrics": 1.55,
        "difference": 0.05,
        "algorithm": "simplified"
      }
    ]
  },
  "metadata": {
    "analysis_type": "tune_latency_time",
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
    "tune_latency_time": [
      {
        "marker": "QAM LINEAR",
        "decision": "Requires Investigation",
        "base_metrics": 2.0,
        "compare_metrics": 2.15,
        "difference": 0.15,
        "algorithm": "3sigma",
        "three_sigma_threshold": 2.1
      }
    ]
  },
  "metadata": {
    "analysis_type": "tune_latency_time",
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
- **Go Testing**: Validates decisions for small latency increases (<0.1s)
- **Investigation Testing**: Validates decisions for moderate latency increases (0.1-0.2s)
- **No Go Testing**: Validates decisions for large latency increases (>0.2s)
- **Pre-release Testing**: Validates simplified algorithm with 60-day time window
- **Post-release Testing**: Validates 3-sigma algorithm with 15-day time window

### Validation Commands
```bash
# Test Go decision scenario
python test_framework/tests/run_scenario.py --scenario tune_latency_time_go_test --verbose

# Test Investigation decision scenario  
python test_framework/tests/run_scenario.py --scenario tune_latency_time_investigation_test --verbose
```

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
- **Fast Tuning**: Low latency times across all services
- **Performance Regression**: Increased latency times in compare version
- **Service-Specific Issues**: Problems isolated to specific streaming technologies
- **System-Wide Degradation**: Increased latency across multiple services