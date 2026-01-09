# Subprocess Analysis Feature

## Overview

The **Subprocess** feature analyzes subprocess-related metrics (CPU and memory usage) across device firmware versions to determine if software versions are ready for deployment. It monitors process performance through range-based metrics (e.g., "WPEPROCESS_CPU 0 to 10", "RECEIVER_MEMORY 0 to 95 MB") to detect performance regressions. 

**UNIQUE ARCHITECTURE**: Unlike other ATA features, subprocess uses a **dedicated workflow coordinator** (`subprocess_workflow_coordinator.py`) completely isolated from the main `workflow_coordinator.py`. This architectural decision ensures subprocess-specific complexities (marker arrays, range-based metrics, hierarchical reconstruction) don't affect other features.

## Purpose

This feature helps identify firmware versions that cause significant changes in subprocess metrics that could impact:
- System stability and reliability (CPU usage patterns)
- Device memory characteristics (memory consumption ranges)
- User experience quality (performance distribution)
- Operational efficiency (resource utilization)
- Process performance degradation (CPU/memory spikes)

## Architecture Details

### Subprocess Processing Flow Diagram

```mermaid
graph TD
    A[Lambda Event<br/>feature: subprocess] --> B[ata_main_service.py]
    B -->|Detects subprocess| C[SubprocessWorkflowCoordinator<br/>Dedicated Coordinator]
    
    C --> D[Fetch VTC Entries]
    C --> E[Fetch Daily Metrics<br/>Bulk with Versions]
    
    D --> F[Filter & Validate VTCs]
    E --> G[Handle Combined<br/>Penetrations]
    
    F --> H[SchemaTransformer<br/>Modern → Legacy]
    G --> H
    
    H --> I[MetricsCalculator<br/>Statistical Analysis]
    I --> J[DecisionEngine<br/>Go/No Go Logic]
    
    J --> K[HierarchicalReconstructor<br/>Marker → Levelone]
    K --> L[ATAResultSchema<br/>Create Document]
    
    L --> M[Store in MongoDB<br/>automated_threshold_analysis]
    
    style C fill:#ff9999,stroke:#ff0000,stroke-width:3px
    style K fill:#99ccff,stroke:#0066cc,stroke-width:2px
    
    B -.->|Other features| N[workflow_coordinator.py<br/>Generic Coordinator]
    style N fill:#e0e0e0,stroke:#999999,stroke-dasharray: 5 5
```

### Why Subprocess Has a Dedicated Workflow Coordinator

The subprocess feature is architecturally unique in the ATA system:

1. **Complete Isolation**: `shared/ATA/orchestration/subprocess_workflow_coordinator.py` handles ALL subprocess processing
2. **No Generic Workflow Dependencies**: Bypasses `workflow_coordinator.py` entirely to avoid complexity conflicts
3. **Specialized Data Handling**: 
   - Transforms marker arrays (unique to subprocess) into hierarchical levelone structure
   - Handles combined penetrations (e.g., "I1_I2_PP1_PP2") with custom logic
   - Manages range-based metrics that don't exist in other features
4. **Direct Integration**: Called directly from `ata_main_service.py` when `feature == "subprocess"`
5. **Self-Contained Processing**: All subprocess-specific logic contained in one coordinator

### Key Components

1. **`subprocess_workflow_coordinator.py`** (Dedicated Orchestrator)
   - Fetches and filters subprocess data
   - Handles combined penetration splitting and normalization
   - Manages bulk data fetching with pre-release averaging support
   - Transforms data using SchemaTransformer
   - Coordinates metrics calculation and decision engine
   - Reconstructs hierarchical structure
   - Creates final ATA result document

2. **`metrics_calculator.py`** (Statistical Analysis)
   - Calculates affected counts with pre-release averaging logic
   - Computes 15-day moving averages and standard deviations
   - Supports both 60-day (pre-release) and 15-day (post-release) windows
   - PA events-style comprehensive logging for debugging
   - Dynamic column detection for SchemaTransformer compatibility

3. **`decision_engine.py`** (Decision Logic)
   - Implements both simplified and 3-sigma decision modes
   - Conservative aggregation (any No Go → overall No Go)
   - Applies post-processing rules for edge cases
   - Extensive logging for troubleshooting

4. **`hierarchical_reconstructor.py`** (Structure Transformation)
   - Subprocess-specific hierarchical reconstruction
   - Transforms flat marker arrays to standardized levelone structure
   - Preserves range-based organization
   - Ensures ATA schema compliance

## Business Logic

The feature implements analysis logic similar to all_issues_error_compare:
- **Simplified Mode**: Direct comparison for pre-releases (compare% ≤ base% → Go)
- **3-Sigma Mode**: Statistical analysis for production releases with 15-day window
- **Dynamic Selection**: Automatically chooses mode based on VTC release_type field
- **Pre-Release Averaging**: Uses 60-day averaged metrics for pre-release VTCs

## Configuration

### Pipeline Configuration (`subprocess.json`)
```json
{
  "description": "Subprocess pipeline with dynamic mode selection.",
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
  "feature": "subprocess",
  "platform": "rdkb",
  "partner": "Comcast",
  "store_results": true
}
```

### Expected Output (Final ATA Result)
```json
{
  "created_date": "2025-08-04 00:00:00",
  "timestamp": 1754265600000,
  "rdk_type": "rdkb",
  "xconf_group": "general_population",
  "tenant_id": "default",
  "feature": "subprocess",
  "metrics_date": "2025-08-04 00:00:00",
  "run_id": "rdkb2025-08-04AX061AEI6.6p31s16.8p2s1DateWisePre",
  "comparison_type": "Date Wise Comparison",
  "attributes": {
    "base_image_name": "AX061AEI_6.6p31s1_PROD_sdy",
    "compare_image_name": "AX061AEI_6.8p2s1_PROD_sdy",
    "model": "AX061AEI",
    "base_version": "6.6p31s1",
    "compare_version": "6.8p2s1",
    "cmts_type": "unknown",
    "partner": "Comcast",
    "region": "unknown",
    "division": "unknown",
    "tenure": "unknown",
    "base_total_count": 157320,
    "compare_total_count": 189450
  },
  "parameters": {
    "wpe_process_cpu": {
      "metrics": {
        "base_device_count": 157320,
        "compare_device_count": 189450,
        "metrics_percentage": 0.0,
        "base_percentage": 0.85,
        "compare_percentage": 0.83,
        "base_moving_average": 0.82,
        "base_standard_deviation": 0.05,
        "decision": "Go",
        "tickets": "n/a",
        "moving_average": 0.82,
        "std_dev": 0.05,
        "difference": -2.35
      },
      "levelone": [
        {
          "parameter": "WPEPROCESS_CPU 0 to 10",
          "metrics": {
            "base_device_count": 45120,
            "compare_device_count": 52340,
            "metrics_percentage": 0.0,
            "base_percentage": 28.6742,
            "compare_percentage": 27.6247,
            "base_moving_average": 28.5,
            "base_standard_deviation": 1.2,
            "decision": "Go",
            "tickets": "n/a",
            "moving_average": 28.5,
            "std_dev": 1.2,
            "difference": -3.66
          }
        },
        {
          "parameter": "WPEPROCESS_CPU 10 to 20",
          "metrics": {
            "base_device_count": 89456,
            "compare_device_count": 113670,
            "metrics_percentage": 0.0,
            "base_percentage": 56.8634,
            "compare_percentage": 60.0158,
            "base_moving_average": 57.2,
            "base_standard_deviation": 2.1,
            "decision": "Go",
            "tickets": "n/a",
            "moving_average": 57.2,
            "std_dev": 2.1,
            "difference": 5.54
          }
        },
        {
          "parameter": "WPEPROCESS_CPU 20+",
          "metrics": {
            "base_device_count": 22744,
            "compare_device_count": 23440,
            "metrics_percentage": 0.0,
            "base_percentage": 14.4624,
            "compare_percentage": 12.3595,
            "base_moving_average": 14.1,
            "base_standard_deviation": 0.8,
            "decision": "Go",
            "tickets": "n/a",
            "moving_average": 14.1,
            "std_dev": 0.8,
            "difference": -14.53
          }
        }
      ]
    },
    "receiver_mem": {
      "metrics": {
        "base_device_count": 157320,
        "compare_device_count": 189450,
        "metrics_percentage": 0.0,
        "base_percentage": 1.23,
        "compare_percentage": 1.45,
        "base_moving_average": 1.20,
        "base_standard_deviation": 0.15,
        "decision": "Go",
        "tickets": "n/a",
        "moving_average": 1.20,
        "std_dev": 0.15,
        "difference": 17.89
      },
      "levelone": [
        {
          "parameter": "RECEIVER_MEMORY 0 to 95 MB",
          "metrics": {
            "base_device_count": 62890,
            "compare_device_count": 78890,
            "metrics_percentage": 0.0,
            "base_percentage": 39.9745,
            "compare_percentage": 41.6448,
            "base_moving_average": 40.2,
            "base_standard_deviation": 1.8,
            "decision": "Go",
            "tickets": "n/a",
            "moving_average": 40.2,
            "std_dev": 1.8,
            "difference": 4.18
          }
        },
        {
          "parameter": "RECEIVER_MEMORY 95 to 150 MB",
          "metrics": {
            "base_device_count": 78650,
            "compare_device_count": 91230,
            "metrics_percentage": 0.0,
            "base_percentage": 49.9936,
            "compare_percentage": 48.1574,
            "base_moving_average": 48.8,
            "base_standard_deviation": 2.3,
            "decision": "Go",
            "tickets": "n/a",
            "moving_average": 48.8,
            "std_dev": 2.3,
            "difference": -3.67
          }
        },
        {
          "parameter": "RECEIVER_MEMORY 150+ MB",
          "metrics": {
            "base_device_count": 15780,
            "compare_device_count": 19330,
            "metrics_percentage": 0.0,
            "base_percentage": 10.0319,
            "compare_percentage": 10.2078,
            "base_moving_average": 10.1,
            "base_standard_deviation": 0.5,
            "decision": "Go",
            "tickets": "n/a",
            "moving_average": 10.1,
            "std_dev": 0.5,
            "difference": 1.75
          }
        }
      ]
    }
  }
}
```

## Critical Implementation Details

### Combined Penetration Support

The subprocess feature fully supports combined penetrations (e.g., "I1_I2_PP1_PP2"):

1. **Detection**: Automatically identifies underscore-separated penetrations
2. **Splitting**: Breaks combined strings into individual components
3. **Normalization**: Each component normalized using penetration map
4. **Querying**: Uses MongoDB `$in` operator for efficient single query
5. **Aggregation**: Sums device counts across all components

Example:
```python
# Input VTC
penetration = "I1_I2_PP1_PP2"

# Processing
components = ["I1", "I2", "PP1", "PP2"]  # Split
normalized = ["general_population", "integration", "pre_production1", "pre_production2"]  # Normalize

# Query
{"attributes.penetration": {"$in": normalized}}  # Single efficient query
```

### Pre-Release vs Post-Release Logic

The subprocess feature implements different logic based on VTC release_type:

**Pre-Release (release_type: "pre")**:
- Uses 60-day time window
- Calculates AVERAGE affected counts across entire window
- No statistical analysis (simplified mode preferred)
- Better handles limited deployment data

**Post-Release (release_type: "post")**:
- Uses 15-day time window for statistics
- Single-day affected counts for current comparison
- Full 3-sigma statistical analysis available
- Production-grade validation

### Statistical Calculations Fix (Recent)

Fixed issue where moving_average and std_dev were always showing 0.0:
- **Root Cause**: Column name mismatch between SchemaTransformer output and expected fields
- **Solution**: Dynamic column detection - uses 'version' if present, falls back to 'all_fields'
- **Impact**: Statistical fields now show real calculated values

### PA Events-Style Logging

The subprocess feature implements comprehensive logging following the PA events pattern:

1. **Historical Stats Summary**: Shows codes with non-zero statistics
2. **Statistical Debug Logging**: Detailed tracking of calculations
3. **Result Summary**: Counts of codes with valid statistics
4. **Version Filtering**: Logs showing data matches and filtering

Example log output:
```
INFO: Historical subprocess data statistics:
INFO:   Total codes: 42
INFO:   Codes with non-zero std_dev: 38 (90.48%)
INFO:   Codes with non-zero moving_average: 40 (95.24%)
INFO: Statistical Debug for 'wpe_process_cpu 0 to 10':
INFO:   Data points: 14, Calculated avg: 28.5, std: 1.2
```

## Data Schema and Hierarchical Structure

### Daily Metrics Schema (Input)

The subprocess feature uses a nested structure in daily_metrics where parameters contain a "marker" array with range-based breakdowns:

```json
{
  "_id": "68942cfafc11f314bd455a7f",
  "feature": "subprocess",
  "metrics_date": "2025-08-06T00:00:00",
  "attributes": {
    "imageName": "AX061AEI_6.2p4s1_PROD_sdy",
    "partner": "comcast"
  },
  "parameters": {
    "wpe_process_cpu": {
      "parameter": "wpe_process_cpu",
      "metrics": {
        "device_reported": 1,
        "total_reported": 2,
        "metrics_percentage": 5000.0,
        "metrics_average": 50.0,
        "metrics_sum": 50.0
      },
      "marker": [
        {
          "parameter": "WPEPROCESS_CPU 0 to 10",
          "metrics": {
            "device_reported": 1,
            "total_reported": 2,
            "metrics_percentage": 5000.0,
            "metrics_average": 50.0
          }
        }
      ]
    },
    "receiver_mem": {
      "parameter": "receiver_mem",
      "metrics": {
        "device_reported": 10,
        "total_reported": 10,
        "metrics_percentage": 10000.0,
        "metrics_average": 100.0
      },
      "marker": [
        {
          "parameter": "RECEIVER_MEMORY 0 to 95 MB",
          "metrics": {
            "device_reported": 10,
            "total_reported": 10,
            "metrics_percentage": 10000.0
          }
        }
      ]
    }
  }
}
```

### Why This Structure Exists

1. **Process Monitoring**: Each parameter represents a specific process metric (wpe_process_cpu, receiver_mem, etc.)
2. **Range-Based Analysis**: The "marker" array contains range breakdowns showing performance distribution
3. **Complete Coverage**: Marker ranges represent how devices are distributed across performance tiers
4. **Aggregated Metrics**: Parent parameter contains overall metrics while markers show detailed breakdowns

### Hierarchical Transformation

The subprocess feature transforms this nested structure into a standardized hierarchical format that conforms to the ATA schema. The transformation includes:

1. **Flattening**: Nested metrics are extracted and flattened for processing
2. **Analysis**: Metrics calculator and decision engine process the data
3. **Reconstruction**: Results are rebuilt into hierarchical structure with all required fields

Each parameter includes complete metrics following the ATA schema:
- **Device Counts**: `base_device_count`, `compare_device_count`
- **Percentages**: `base_percentage`, `compare_percentage`, `metrics_percentage`
- **Statistical Fields**: `base_moving_average`, `base_standard_deviation`, `moving_average`, `std_dev`
- **Decision Fields**: `decision`, `difference`, `tickets`

The hierarchical structure preserves the range-based organization while ensuring all required fields are present at both parent and child levels.

### Key Transformation Rules

1. **Parent Aggregation**: Parent metrics aggregate totals from all ranges
2. **Percentage Calculation**: Each level shows actual percentage of errors/issues vs total devices
3. **Complete Coverage**: Ranges are mutually exclusive and sum to total device count
4. **Decision Propagation**: Conservative aggregation - any child "No Go" → parent "No Go"
5. **Required Fields**: All metrics must include the complete set of fields per ATA schema

### Hierarchical Reconstruction Process

The `SubprocessHierarchicalReconstructor` handles:

1. **Schema Detection**: Identifies subprocess structure by nested metrics
2. **Range Extraction**: Pulls out range names as levelone parameters
3. **Metric Aggregation**: Sums device counts for parent level
4. **Structure Building**: Creates standard hierarchical format
5. **Decision Integration**: Merges analysis results into hierarchy

### Why Hierarchical Structure is Needed

1. **Standardization**: Aligns with ATA schema expectations
2. **Range Analysis**: Allows separate decisions for each performance range
3. **Drill-Down Capability**: UI can show overall metrics with range breakdowns
4. **Conservative Decisions**: Any problematic range triggers overall No Go
5. **Trend Visibility**: Track how performance distribution changes over time

## Testing

### Test Event
Use `events/subprocess_test.json` to test the feature:
```bash
python -m src.app events/subprocess_test.json
```

### Test Scenarios
Create test scenarios in `test_framework/tests/test_scenarios/subprocess_test/`:
- Go scenarios (metrics show improvement)
- No Go scenarios (metrics show degradation)
- Edge cases (zero counts, no data)
- Hierarchical structure validation

## Configuration Parameters

The feature uses the following parameters from `subprocess.json`:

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

### Direct Integration Path

The subprocess feature has a unique integration path in the ATA system:

1. **Entry Point**: `ata_main_service.py` detects `feature == "subprocess"`
2. **Dedicated Routing**: Calls `SubprocessWorkflowCoordinator` directly (bypasses generic workflow)
3. **Self-Contained Flow**:
   ```python
   # In ata_main_service.py
   if event.get('feature') == 'subprocess':
       from shared.ATA.orchestration.subprocess_workflow_coordinator import SubprocessWorkflowCoordinator
       coordinator = SubprocessWorkflowCoordinator(service_registry)
       return coordinator.execute(event)
   ```

### Processing Pipeline

1. **Data Fetching**: 
   - Retrieves VTC entries for specified date/platform/partner
   - Fetches bulk daily_metrics data with version filtering
   - Handles combined penetrations automatically

2. **Schema Transformation**:
   - Uses SchemaTransformer to convert modern nested schema to flat format
   - Preserves marker arrays for hierarchical reconstruction
   - Dynamic column detection for compatibility

3. **Metrics Calculation**:
   - Processes statistics with pre-release averaging support
   - Calculates moving averages and standard deviations
   - Applies time window based on release type

4. **Decision Engine**:
   - Applies simplified or 3-sigma logic based on configuration
   - Conservative aggregation across all ranges
   - Comprehensive post-processing rules

5. **Hierarchical Reconstruction**:
   - Transforms flat results back to hierarchical structure
   - Converts marker arrays to levelone format
   - Ensures ATA schema compliance

6. **Result Storage**:
   - Creates ATA result document with full metadata
   - Stores in automated_threshold_analysis collection
   - Returns processing statistics

## Monitoring

Key metrics to monitor:
- Execution time (should be < 1 minute)
- Decision distribution (Go vs No Go ratio)
- Error rates and exceptions
- Data availability per time window
- Statistical field values (moving_average, std_dev should not be 0.0)
- Hierarchical structure integrity

## Troubleshooting

### Common Issues and Solutions

1. **Statistical Fields Showing 0.0**
   - **Cause**: Column name mismatch in version filtering
   - **Solution**: Ensure dynamic column detection is working (checks for 'version' then 'all_fields')
   - **Verification**: Check logs for "Using version column" message

2. **No Subprocess Data Found**
   - **Cause**: Combined penetrations not being split properly
   - **Solution**: Verify penetration splitting logic in subprocess_workflow_coordinator
   - **Verification**: Check if penetration contains underscores (e.g., "I1_I2_PP1_PP2")

3. **Missing Hierarchical Structure**
   - **Cause**: Marker arrays not being transformed to levelone
   - **Solution**: Verify hierarchical_reconstructor is being called
   - **Verification**: Check for "levelone" arrays in output

4. **Incorrect Time Window**
   - **Cause**: Release type not being detected properly
   - **Solution**: Check VTC release_type field
   - **Verification**: Logs should show "PRE-RELEASE" or "POST-RELEASE" detected

### Debug Logging

Enable debug logging to troubleshoot issues:
```bash
export ATA_LOG_LEVEL=DEBUG
```

Key log patterns to look for:
- `"Subprocess workflow coordinator processing"`
- `"Using version column: 'version'"` or `"'all_fields'"`
- `"Historical subprocess data statistics"`
- `"PRE-RELEASE detected"` or `"POST-RELEASE detected"`
- `"Combined penetration detected"`

## Feature Comparison

### How Subprocess Differs from Other Features

| Aspect | Subprocess | Other Features |
|--------|-----------|----------------|
| **Workflow Coordinator** | Dedicated (`subprocess_workflow_coordinator.py`) | Shared (`workflow_coordinator.py`) |
| **Data Structure** | Marker arrays at parameter level | Various structures |
| **Hierarchical Format** | Marker → levelone transformation | Direct hierarchical or flat |
| **Integration** | Direct call from ata_main_service | Through generic workflow |
| **Complexity Isolation** | Complete isolation | Shared complexity |
| **Combined Penetrations** | Custom handling in coordinator | Handled in generic workflow |
| **Schema Transformation** | Always required | Sometimes required |
| **Range-Based Metrics** | Core feature (CPU/memory ranges) | Not applicable |

## Recent Fixes and Improvements

### August 2025
- **Statistical Calculations Fix**: Fixed moving_average and std_dev always showing 0.0
- **Combined Penetration Support**: Added support for combined penetrations like "I1_I2_PP1_PP2"
- **PA Events-Style Logging**: Added comprehensive logging for better debugging
- **Hierarchical Reconstruction**: Improved marker array to levelone transformation
- **Dynamic Column Detection**: Added automatic detection of version column name

### July 2025
- **Dedicated Workflow Coordinator**: Isolated subprocess processing from main workflow
- **Pre-Release Averaging**: Added 60-day averaging for pre-release VTCs
- **Schema Compliance**: Ensured all output follows ATA schema requirements

---

This feature provides comprehensive subprocess CPU/memory analysis with a unique dedicated architecture that ensures robust, isolated processing while maintaining consistency with the proven ATA system standards.