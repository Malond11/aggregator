# Smart Thumbnail Upload Analysis Feature

## Overview

The **Smart Thumbnail Upload** feature analyzes thumbnail upload performance metrics across device firmware versions to determine if software versions are ready for deployment. It monitors upload success rates, failure patterns, and timeout behaviors using the same proven statistical analysis approach as other ATA features but tailored specifically for thumbnail upload operations.

## Purpose

This feature helps identify firmware versions that cause significant changes in thumbnail upload performance that could impact:
- User experience with media sharing and previews
- Network bandwidth utilization
- Storage system performance
- Application responsiveness and reliability

## Business Logic

The feature implements dynamic analysis modes based on release type:
- **Simplified Mode**: Direct comparison for pre-releases (compare% ≤ base% → Go)
- **3-Sigma Mode**: Statistical analysis for production releases
- **Dynamic Selection**: Automatically chooses mode based on release type

### Key Metrics Analyzed
- **Upload Success Rate**: Percentage of successful thumbnail uploads
- **Upload Failure Rate**: Percentage of failed upload attempts
- **Timeout Patterns**: Frequency of upload timeouts
- **Error Categories**: Types of upload failures (network, storage, validation)

## Configuration

### Pipeline Configuration (`smart_thumbnail_upload.json`)
```json
{
  "description": "Smart Thumbnail Upload pipeline with dynamic mode selection.",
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
- Calculates 15-day moving averages and standard deviations for upload metrics
- Processes current day upload counts for base and compare versions
- Supports configurable time windows
- Handles various upload failure categories

### Decision Engine
- Supports both simplified and 3-sigma decision modes
- Applies post-processing rules for edge cases
- Conservative aggregation (any No Go → overall No Go)
- Upload-specific thresholds and rules

## Usage

### Event Format
```json
{
  "compare_date": "2025-07-29",
  "feature": "smart_thumbnail_upload",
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
      "marker": "UPLOAD_TIMEOUT",
      "decision": "Go",
      "reasoning": "compare_less_than_or_equal_base",
      "base_metrics": 0.8,
      "compare_metrics": 0.6,
      "difference": -25.0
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
Use `events/smart_thumbnail_upload_test.json` to test the feature:
```bash
python -m src.app events/smart_thumbnail_upload_test.json
```

### Test Scenarios
Create test scenarios in `test_framework/tests/test_scenarios/smart_thumbnail_upload_test/`:
- Go scenarios (upload performance improves)
- No Go scenarios (upload performance degrades)
- Edge cases (zero uploads, network failures)

## Configuration Parameters

The feature uses the following parameters from `smart_thumbnail_upload.json`:

### Core Thresholds
```json
"parameters": {
  "ultra_low_threshold": 0.00021,
  "upload_failure_threshold": 5.0,
  "timeout_threshold": 2.0,
  "success_rate_min": 95.0,
  "sigma_multiplier": 3,
  "CONFIG_ATA_STD_MULTIPLIER": 3.0, 
  "CONFIG_ATA_FREQ_DIFF_THRESHOLD": 5.0,
  "CONFIG_ATA_MIN_COMPARE_PERCENTAGE_THRESHOLD": 10.0,
  "CONFIG_ATA_MIN_DEVICE_THRESHOLD": 0
}
```

### Upload-Specific Parameters

#### **`upload_failure_threshold: 5.0`**
- **Purpose**: Maximum acceptable upload failure rate
- **Usage**: If failure rate > 5%, triggers closer analysis
- **Calculation**: Applied to upload failure percentage
- **Rationale**: Balances user experience with network variability

#### **`timeout_threshold: 2.0`**
- **Purpose**: Maximum acceptable timeout percentage
- **Usage**: If timeout rate > 2%, indicates potential issues
- **Calculation**: Applied to timeout occurrences
- **Context**: Network latency and server response times

#### **`success_rate_min: 95.0`**
- **Purpose**: Minimum acceptable upload success rate
- **Usage**: If success rate < 95%, triggers investigation
- **Calculation**: Direct percentage of successful uploads
- **Rationale**: High bar for user experience quality

## Decision Logic Flow

### Simplified Mode
1. **Base Zero Rule**: If base_upload_count = 0 → "No Go"
2. **Primary Rule**: If compare_failure% ≤ base_failure% → "Go", else → "No Go"
3. **Success Rate Rule**: If success_rate < 95% → "No Go"

### 3-Sigma Mode
1. **Base Zero Rule**: If base_upload_count = 0 → "No Go"
2. **Calculate Threshold**: `threshold = (3 × std_dev) + moving_average`
3. **Primary Decision**: If compare_failure% > threshold → "No Go", else → "Go"
4. **Post-processing Rules**:
   - If |R.Freq.Diff| < 5% → "Go"
   - If compare_failure% < 10% → "Go"
   - If success_rate ≥ 95% → "Go"
   - If timeout% > 2% AND compare% > base% → "No Go"

## Upload Metrics Examples

### Success Rate Calculation
```
total_uploads = 10000
successful_uploads = 9750
success_rate = (9750 / 10000) × 100 = 97.5%
```

### Failure Pattern Analysis
```
network_failures = 150
storage_failures = 50
validation_failures = 50
total_failures = 250
failure_rate = (250 / 10000) × 100 = 2.5%
```

### Decision Example
```
compare_failure_rate = 3.2%
base_failure_rate = 2.5%
threshold = 4.5%
primary_decision = "Go" (3.2% < 4.5%)
success_rate = 96.8%
final_decision = "Go" (success rate above minimum)
```

## Integration

The feature integrates seamlessly with the ATA pipeline:
1. Data fetcher retrieves thumbnail upload metrics
2. Metrics calculator processes upload statistics
3. Decision engine applies upload-specific rules
4. Results stored in automated_threshold_analysis

## Monitoring

Key metrics to monitor:
- Upload success rates by firmware version
- Failure patterns and error categories
- Timeout frequency and duration
- Geographic distribution of issues
- Time-of-day patterns

---

This feature provides comprehensive thumbnail upload performance analysis while maintaining consistency with the proven ATA system architecture.