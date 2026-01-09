# EVO Success Analysis Feature

## Overview

The **EVO Success** feature analyzes evo success-related metrics across device firmware versions to determine if software versions are ready for deployment. Like kvs_error and kvs_success, this feature processes a single aggregate metric with pre-calculated percentages from the daily_metrics collection, ensuring direct 1:1 mapping without any averaging or transformations.

## Purpose

This feature helps identify firmware versions that cause significant changes in evo success metrics that could impact:
- System stability and reliability
- Device performance characteristics
- User experience quality
- Operational efficiency

## Business Logic

The feature implements identical analysis logic to all_issues_error_compare:
- **Simplified Mode**: Direct comparison for pre-releases (compare% ≤ base% → Go)
- **3-Sigma Mode**: Statistical analysis for production releases
- **Dynamic Selection**: Automatically chooses mode based on release type

## Configuration

### Pipeline Configuration (`evo_success.json`)
```json
{
  "description": "EVO Success pipeline with dynamic mode selection.",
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

## Critical Implementation Notes

### Single-Metric Feature Processing
- **Detection**: Automatically detects single-metric structure (single 'evo_success' code)
- **Direct Extraction**: Uses `metrics_average` field directly from daily_metrics
- **NO Averaging**: Always takes `.iloc[0]` or `.first()` to maintain 1:1 mapping
- **Pre-calculated Values**: Percentages come pre-calculated, no conversion needed

### Key Differences from Multi-Code Features
- **Class Name**: Uses `EvoSuccessCalculator` (refactored from legacy naming)
- **Data Structure**: Similar to kvs_error/kvs_success with single aggregate metric
- **Single Parameter**: Processes one 'evo_success' metric, not multiple codes
- **Value Preservation**: Maintains exact values from MongoDB without transformation

## Implementation Details

### Metrics Calculator (EvoSuccessCalculator)
- **Direct Value Extraction**: Takes first value when multiple rows exist
- **Pre-release Logic**: Uses most recent value, NOT average across days
- **Statistical Calculations**: Uses `.first()` per date to avoid duplication
- **Supports configurable time windows**: 60-day for pre-release, 15-day for post

### Data Flow
```
MongoDB daily_metrics
  ↓
metrics_average: 95.7 (pre-calculated evo success percentage)
  ↓
EvoSuccessCalculator._calculate_affected_counts()
  ↓
Direct extraction: code_data['metrics_average'].iloc[0]
  ↓
ATA Result: base_percentage: 95.7 (1:1 mapping preserved)
```

### Decision Engine (EvoSuccessDecisionEngine)
- Supports both simplified and 3-sigma decision modes
- Applies post-processing rules for edge cases
- Conservative aggregation (any No Go → overall No Go)
- Extensive logging for troubleshooting

## Usage

### Event Format
```json
{
  "compare_date": "2025-07-24",
  "feature": "evo_success",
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
      "marker": "evo_success",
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
Use `events/evo_success_test.json` to test the feature:
```bash
python -m src.app events/evo_success_test.json
```

### Test Scenarios
Create test scenarios in `test_framework/tests/test_scenarios/evo_success_test/`:
- Go scenarios (metrics show improvement)
- No Go scenarios (metrics show degradation)
- Edge cases (zero counts, no data)

## Configuration Parameters

The feature uses the following parameters from `evo_success.json`:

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

## Calculation Differences from Other Features

### Direct Metrics Extraction (EVO Success Specific)
```python
# Other features: Calculate percentage from counts
percentage = (success_count / total_count) * 100

# EVO Success: Extract pre-calculated percentage directly
percentage = code_data['metrics_average'].iloc[0]  # Direct 1:1 mapping
```

### Pre-Release Processing (Critical Fix)
```python
# WRONG (old approach): Average across days
daily_percentages = code_data.groupby('metrics_date')['metrics_average'].mean()
avg_percentage = daily_percentages.mean()  # Double averaging - causes half values!

# CORRECT (current approach): Most recent value
daily_percentages = code_data.groupby('metrics_date')['metrics_average'].first()
avg_percentage = daily_percentages.iloc[-1]  # Use most recent day only
```

### Why Direct Mapping Matters
```python
# Example: MongoDB has two rows for same date
# Row 1: metrics_average = 98.2591
# Row 2: metrics_average = 0.0 (placeholder)

# OLD: mean([98.2591, 0.0]) = 49.1296  # WRONG - half value!
# NEW: iloc[0] = 98.2591                # CORRECT - direct mapping
```

## Calculation Examples

### R.Freq.Diff Calculation (EVO Success Context)
```
base_percentage = 95.7%  # Direct from metrics_average
compare_percentage = 96.2%  # Direct from metrics_average
R.Freq.Diff = ((96.2 - 95.7) / 95.7) × 100 = 0.52%  # Slight improvement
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

---

This feature provides comprehensive evo success analysis while maintaining consistency with the proven ATA system architecture.