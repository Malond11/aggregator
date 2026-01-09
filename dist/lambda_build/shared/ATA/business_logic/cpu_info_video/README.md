# CPU Info Video Analysis Feature

## Overview

The **CPU Info Video** feature analyzes CPU and video performance-related metrics across device firmware versions to determine if software versions are ready for deployment. It uses the same proven statistical analysis approach as the all_issues_error_compare and performance_metrics features but is configured specifically for CPU and video processing metrics.

## Purpose

This feature helps identify firmware versions that cause significant changes in CPU and video performance metrics that could impact:
- CPU utilization and efficiency
- Video processing performance
- Frame rate and latency
- Overall system responsiveness
- User experience quality

## Business Logic

The feature implements identical analysis logic to performance_metrics:
- **Simplified Mode**: Direct comparison for pre-releases (compare% ≤ base% → Go)
- **3-Sigma Mode**: Statistical analysis for production releases
- **Dynamic Selection**: Automatically chooses mode based on release type

## Configuration

### Pipeline Configuration (`cpu_info_video.json`)
```json
{
  "description": "CPU Info Video pipeline with dynamic mode selection.",
  "decision_modes": {
    "pre": {"algorithm": "simplified", "time_window": 60},
    "post": {"algorithm": "3sigma", "time_window": 15},
    "default": {"algorithm": "simplified", "time_window": 15}
  }
}
```

### Decision Modes
- **Pre-releases**: Uses simplified comparison with 60-day window
- **Post-releases**: Uses 3-sigma analysis with 15-day window
- **Default**: Falls back to simplified mode for safety

## Implementation Details

### Metrics Calculator
- Calculates 15-day moving averages and standard deviations
- Processes current day counts for base and compare versions
- Supports configurable time windows
- Provides comprehensive error handling

### Decision Engine
- Supports both simplified and 3-sigma decision modes
- Applies post-processing rules for edge cases
- Conservative aggregation (any No Go → overall No Go)
- Extensive logging for troubleshooting

## Usage

### Event Format
```json
{
  "compare_date": "2025-07-24",
  "feature": "cpu_info_video",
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
      "marker": "CPU_USAGE_HIGH",
      "decision": "Go",
      "reasoning": "compare_less_than_or_equal_base",
      "base_metrics": 75.5,
      "compare_metrics": 72.3,
      "difference": -4.24
    }
  ],
  "metadata": {
    "decision_mode": "simplified",
    "analysis_type": "simple_comparison",
    "total_markers": 1,
    "no_go_markers": 0
  }
}
```

## Testing

### Test Event
Use `events/cpu_info_video_test.json` to test the feature:
```bash
python -m src.app events/cpu_info_video_test.json
```

### Test Scenarios
Create test scenarios in `test_framework/tests/test_scenarios/cpu_info_video_test/`:
- Go scenarios (metrics show improvement)
- No Go scenarios (metrics show degradation)
- Edge cases (zero counts, no data)

## Configuration Parameters

The feature uses the following parameters from `cpu_info_video.json`:

### Core Thresholds
```json
"parameters": {
  "ultra_low_threshold": 0.00021,
  "date_wise_min_threshold": 0.05,
  "percentage_diff_threshold": 100,
  "non_date_wise_diff_threshold": 2,
  "sigma_multiplier": 3,
  "CONFIG_ATA_STD_MULTIPLIER": 3.0, 
  "CONFIG_ATA_FREQ_DIFF_THRESHOLD": 5.0,
  "CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD": 10.0,
  "CONFIG_ATA_MIN_DEVICE_THRESHOLD": 0
}
```

### Parameter Descriptions

#### **`ultra_low_threshold: 0.00021`**
- **Purpose**: Defines the ultra-low threshold for automatic "Go" decisions
- **Usage**: If compare_percentage ≤ 0.00021%, automatically returns "Go" 
- **Calculation**: Applied directly to compare percentage value
- **Rationale**: Values this low are considered negligible impact

#### **`date_wise_min_threshold: 0.05`**
- **Purpose**: Minimum threshold for date-wise comparison logic
- **Usage**: Used in complex decision rules for date-wise vs non-date-wise analysis
- **Calculation**: Applied as 5% minimum threshold
- **Context**: Helps distinguish between significant and insignificant changes

#### **`percentage_diff_threshold: 100`**
- **Purpose**: Maximum allowable percentage difference before triggering "No Go"
- **Usage**: If R.Freq.Diff > 100% AND compare% > 0.05%, then "No Go"
- **Calculation**: `R.Freq.Diff = ((compare% - base%) / base%) × 100`
- **Example**: 200% increase in CPU usage triggers this rule

#### **`non_date_wise_diff_threshold: 2`**
- **Purpose**: Threshold for non-date-wise difference analysis
- **Usage**: Used in alternative comparison logic paths
- **Calculation**: Applied as 2% absolute difference threshold
- **Context**: Provides stricter control for non-temporal comparisons

#### **`sigma_multiplier: 3`**
- **Purpose**: Standard deviation multiplier for statistical analysis
- **Usage**: Same as CONFIG_ATA_STD_MULTIPLIER (legacy compatibility)
- **Calculation**: `threshold = (3 × std_dev) + moving_average`
- **Note**: This is a duplicate parameter maintained for backward compatibility

#### **`CONFIG_ATA_STD_MULTIPLIER: 3.0`**
- **Purpose**: Primary standard deviation multiplier for 3-sigma analysis
- **Usage**: Core parameter for statistical threshold calculation
- **Calculation**: `final_threshold = (3.0 × standard_deviation) + moving_average`
- **Statistical Basis**: 3-sigma covers ~99.7% of normal distribution

#### **`CONFIG_ATA_FREQ_DIFF_THRESHOLD: 5.0`**
- **Purpose**: Frequency difference threshold for post-processing rules
- **Usage**: If |R.Freq.Diff| < 5%, override to "Go"
- **Calculation**: Applied to absolute value of R.Freq.Diff
- **Rationale**: Changes under 5% considered acceptable variation

#### **`CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD: 10.0`**
- **Purpose**: Minimum compare percentage for "No Go" consideration
- **Usage**: If compare% < 10%, override to "Go"
- **Calculation**: Applied directly to compare percentage value
- **Rationale**: Low absolute percentages have minimal operational impact

#### **`CONFIG_ATA_MIN_DEVICE_THRESHOLD: 0`**
- **Purpose**: Minimum device count required for analysis
- **Usage**: Currently set to 0 (no minimum), but can filter low-count scenarios
- **Calculation**: Applied to total device counts
- **Future Use**: Could be increased to require minimum sample sizes

## Decision Logic Flow

### Simplified Mode
1. **Base Zero Rule**: If base_affected_count = 0 → "No Go"
2. **Primary Rule**: If compare% ≤ base% → "Go", else → "No Go"

### 3-Sigma Mode
1. **Base Zero Rule**: If base_affected_count = 0 → "No Go"
2. **Calculate Threshold**: `threshold = (CONFIG_ATA_STD_MULTIPLIER × std_dev) + moving_average`
3. **Primary Decision**: If compare% > threshold → "No Go", else → "Go"
4. **Post-processing Rules** (applied in order):
   - If |R.Freq.Diff| < `CONFIG_ATA_FREQ_DIFF_THRESHOLD` (5%) → "Go"
   - If compare% < `CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD` (10%) → "Go"
   - If both base% and compare% > threshold → "Go"
   - If R.Freq.Diff > `percentage_diff_threshold` (100%) AND compare% > 0.05 → "No Go"
   - If compare% ≤ `ultra_low_threshold` (0.00021%) → "Go"

## Calculation Examples

### R.Freq.Diff Calculation
```
base_percentage = 75.5%
compare_percentage = 72.3%
R.Freq.Diff = ((72.3 - 75.5) / 75.5) × 100 = -4.24%
```

### 3-Sigma Threshold Calculation
```
moving_average = 74.2%
standard_deviation = 3.8%
threshold = (3.0 × 3.8) + 74.2 = 85.6%
```

### Decision Example
```
compare_percentage = 78.5%
threshold = 85.6%
primary_decision = "Go" (78.5% < 85.6%)
R.Freq.Diff = 4.0%
final_decision = "Go" (no post-processing rules triggered)
```

## Example Metrics

The CPU Info Video feature typically analyzes metrics such as:

### CPU Metrics
- **CPU_USAGE_HIGH**: CPU usage above 80%
- **CPU_USAGE_SPIKE**: Sudden CPU usage increases
- **CPU_IDLE_LOW**: CPU idle time below 20%
- **CPU_WAIT_HIGH**: CPU wait time above threshold

### Video Processing Metrics
- **VIDEO_FRAME_DROP**: Frame drops during video processing
- **VIDEO_LATENCY_HIGH**: Video processing latency above threshold
- **VIDEO_BUFFER_OVERFLOW**: Video buffer overflow events
- **VIDEO_DECODE_ERROR**: Video decoding errors

## Integration

The feature integrates seamlessly with the ATA pipeline:
1. Data fetcher retrieves daily metrics
2. Metrics calculator processes statistics
3. Decision engine applies business rules
4. Results stored in automated_threshold_analysis

## Monitoring

Key metrics to monitor:
- Execution time (should be < 1 minute)
- Decision distribution (Go vs No Go ratio)
- Error rates and exceptions
- Data availability per time window

---

This feature provides comprehensive CPU and video performance analysis while maintaining consistency with the proven ATA system architecture.