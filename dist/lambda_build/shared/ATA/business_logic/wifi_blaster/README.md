# WiFi Blaster Analysis Feature

## Overview

The **WiFi Blaster** feature analyzes WiFi Blaster performance metrics across device firmware versions to determine if software versions are ready for deployment. It uses the same proven statistical analysis approach as the performance_metrics feature but is configured as a separate, independent feature for WiFi-specific analysis.

## Purpose

This feature helps identify firmware versions that cause significant changes in WiFi Blaster metrics that could impact:
- WiFi connectivity and stability
- Network performance characteristics
- User experience quality
- WiFi optimization effectiveness

## Business Logic

The feature implements identical analysis logic to performance_metrics:
- **Simplified Mode**: Direct comparison for pre-releases (compare% ≤ base% → Go)
- **3-Sigma Mode**: Statistical analysis for production releases
- **Dynamic Selection**: Automatically chooses mode based on release type

## Configuration

### Pipeline Configuration (`wifi_blaster.json`)
```json
{
  "description": "WiFi Blaster pipeline with dynamic mode selection.",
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
  "compare_date": "2025-07-26",
  "feature": "wifi_blaster",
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
      "marker": "WIFI_METRIC_001",
      "decision": "Go",
      "reasoning": "compare_less_than_or_equal_base",
      "base_metrics": 0.5,
      "compare_metrics": 0.3,
      "difference": -40.0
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
Use `events/wifi_blaster_test.json` to test the feature:
```bash
python -m src.app events/wifi_blaster_test.json
```

### Test Scenarios
Create test scenarios in `test_framework/tests/test_scenarios/wifi_blaster_test/`:
- Go scenarios (metrics show improvement)
- No Go scenarios (metrics show degradation)
- Edge cases (zero counts, no data)

## Configuration Parameters

The feature uses the following parameters from `wifi_blaster.json`:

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
- **Example**: 200% increase in error rate triggers this rule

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

### Decision Example
```
compare_percentage = 3.2%
threshold = 4.5%
primary_decision = "Go" (3.2% < 4.5%)
R.Freq.Diff = 20.0%
final_decision = "Go" (no post-processing rules triggered)
```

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

## Known Issues and Fixes

### Statistical Calculations Returning Zero (Fixed 2025-08-11)

#### Problem
WiFi Blaster was always returning `moving_average` and `std_dev` as 0.0, preventing proper statistical analysis.

#### Root Causes
1. **Column Name Mismatch**: Code expected 'all_fields' column but SchemaTransformer outputs 'version' column
2. **Missing Total Column Handling**: When 'total_count' was missing, code used raw counts instead of returning 0
3. **Unit Mixing**: Statistical calculations mixed percentages with raw counts
4. **Incomplete Column Detection**: Only checked for 'total_count', not 'total_devices'

#### Solution Implemented
The fix implements comprehensive column detection and smart calculation logic:

1. **Dynamic Column Detection**:
   - Automatically detects 'version' vs 'all_fields' for version filtering
   - Checks both 'total_count' and 'total_devices' columns for percentage calculation
   - Sets column names as instance variables for consistent usage

2. **Proper Statistical Calculation**:
   - When total column exists: Calculates daily percentages correctly
   - When missing: Returns 0.0 with CRITICAL error logging (prevents unit mixing)
   - Added 'is_percentage' flag to track whether values are percentages or raw counts

3. **Smart Main Calculation Logic**:
   - Automatically detects if statistics are already percentages
   - Handles both percentage and raw count scenarios correctly
   - Prevents division errors and unit confusion

#### Key Implementation Details

The `_calculate_legacy_rolling_statistics` method now:
```python
# Checks for both total column variations
if 'total_count' in code_data.columns:
    total_column = 'total_count'
elif 'total_devices' in code_data.columns:
    total_column = 'total_devices'

if total_column:
    # Calculates percentages when total data available
    daily['daily_percentage'] = (daily[self.count_col] / daily[total_column]) * 100
    is_percentage = True
else:
    # Returns 0.0 with error logging when cannot calculate percentages
    self.logger.error(f"CRITICAL: No total_count or total_devices column")
    return {"moving_average": 0.0, "standard_deviation": 0.0, "is_percentage": False}
```

The main calculation now intelligently handles both cases:
```python
if base_stats.get("is_percentage", False):
    # Statistics are already percentages
    base_moving_average_percentage = base_stats.get("moving_average", 0.0)
else:
    # Convert raw counts to percentages
    base_moving_average_count = base_stats.get("moving_average", 0.0)
    base_moving_average_percentage = (base_moving_average_count / base_total_device_count) * 100
```

#### Debugging Statistical Issues

If you encounter zero values for moving_average or std_dev:

1. **Check Column Availability**: Look for CRITICAL errors about missing total_count/total_devices
2. **Verify Data Format**: Ensure SchemaTransformer is providing expected columns
3. **Review Logs**: Look for "WiFi Blaster STATS_DEBUG" and "WiFi Blaster STATS_SUMMARY" entries
4. **Confirm Version Matching**: Check that version filtering is using the correct column

#### Expected Log Patterns

**Successful Calculation**:
```
WiFi Blaster: Using 'version' column (SchemaTransformer output)
WiFi Blaster: Using percentage-based statistics for ERROR_CODE_X
WiFi Blaster STATS_SUMMARY: total_codes=5, with_nonzero_std=3, with_nonzero_avg=4
```

**Data Quality Issue**:
```
WiFi Blaster CRITICAL: No total_count or total_devices column for ERROR_CODE_X
WiFi Blaster: Available columns: ['code', 'version', 'count', 'metrics_date']
```

---

This feature provides comprehensive WiFi Blaster analysis while maintaining consistency with the proven ATA system architecture.