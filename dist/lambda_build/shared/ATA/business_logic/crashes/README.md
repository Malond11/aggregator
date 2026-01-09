# Crashes Analysis Feature

## Overview

The Crashes feature analyzes device crash metrics for firmware versions, tracking process crashes and their frequencies. It provides Go/No-Go deployment decisions based on crash rate changes and patterns with **full hierarchical schema support**.

## Hierarchical Data Structure

The crashes feature processes hierarchical telemetry data where parameters represent crashed processes:

### Hierarchy Levels
1. **Root (Level 0)**: `process_name` - The crashed process (e.g., bluetoothd, WPEWebProcess, parodus)
2. **Level 1**: `crash_id` - Crash identifier or memory address (e.g., 23819025, 46358400)
3. **Level 2**: `error_detail` - Additional error information (when available)

### Example Hierarchical Structure
```json
{
  "parameters": {
    "bluetoothd": {
      "metrics": {"device_reported": 1, "total_reported": 0, "metrics_percentage": 100.0},
      "levelone": [{
        "parameter": "23819025",
        "metrics": {"device_reported": 1, "total_reported": 0}
      }]
    },
    "WPEWebProcess": {
      "metrics": {"device_reported": 194, "total_reported": 0},
      "levelone": [{
        "parameter": "46358400",
        "metrics": {"device_reported": 1}
      }, {
        "parameter": "69305009",
        "metrics": {"device_reported": 1}
      }, {
        "parameter": "77987238",
        "metrics": {"device_reported": 1}
      }]
    }
  }
}
```

### Flattened Metric Paths
The system automatically flattens hierarchical data into metric paths:
- `bluetoothd` → Process-level crash analysis
- `bluetoothd/23819025` → Specific crash instance analysis
- `WPEWebProcess/46358400` → Specific web process crash analysis

## Business Logic

### Key Characteristics

1. **Standard Decision Logic**: 
   - Higher crash rates are generally undesirable
   - Increasing crash counts indicate firmware instability
   - Any significant increase in crashes should trigger deployment caution

2. **Hierarchical Parameter Processing**:
   - All 3 hierarchy levels analyzed independently
   - Decision aggregation follows conservative pattern (any "No Go" bubbles up)
   - Each level maintains independent metrics and decisions

3. **Process Categories**:
   - System processes: Core system daemons (e.g., bluetoothd, parodus)
   - Web processes: Browser and web-related processes (e.g., WPEWebProcess, WPEFramework)
   - Media processes: Audio/video related processes
   - Network processes: Network stack and communication processes

### Decision Rules

#### For All Severity Levels
Based on the simplified and 3-sigma algorithms configured in crashes.json:

**Simplified Mode (Pre-releases)**:
- **No Go**: Base affected count = 0 (no baseline data)
- **Go**: Compare metrics < ultra_low_threshold (0.00021%)
- **Go**: Compare metrics ≤ base metrics (improvement or no change)
- **No Go**: Compare metrics > base metrics (degradation)

**3-Sigma Mode (Production releases)**:
- **No Go**: Base affected count = 0 (no baseline data)
- **Go**: Compare metrics < ultra_low_threshold (0.00021%)
- **No Go**: Date Wise comparison with statistical thresholds
- **No Go**: Non-Date Wise comparison with deviation thresholds
- **Go**: Default if no No Go conditions met

### Hierarchical Decision Aggregation
```python
# Conservative aggregation: Any "No Go" at any level = overall "No Go"
if any_level_decision == "No Go":
    overall_decision = "No Go"
else:
    overall_decision = "Go"
```

## Dynamic Algorithm Selection

The feature supports two analysis modes based on VTC release type:

### Pre-Release Mode
- **Algorithm**: Simplified comparison
- **Time Window**: 60 days
- **Logic**: Direct crash rate comparison at each hierarchy level

### Post-Release Mode
- **Algorithm**: 3-sigma statistical analysis
- **Time Window**: 15 days
- **Logic**: Statistical significance testing at each hierarchy level

## Schema Processing

### Automatic Detection
The system automatically detects hierarchical vs flat schemas:
```python
schema_type = self.schema_transformer._detect_schema_type(raw_data)
if schema_type == "hierarchical":
    # Process multi-level crash data
    flattened_df = self.schema_transformer.flatten_hierarchical_data(daily_metrics_docs)
    # Work with metric_path column for filtering
```

### Working with Hierarchical Data
```python
# Filter by hierarchy level
root_level = df[df['metric_level'] == 0]  # process names
crash_id_level = df[df['metric_level'] == 1]  # crash IDs
error_detail_level = df[df['metric_level'] == 2]  # error details (if available)

# Filter by metric path patterns
bluetooth_crashes = df[df['metric_path'].str.contains('bluetoothd')]
web_process_crashes = df[df['metric_path'].str.contains('WPEWebProcess')]
specific_crash = df[df['metric_path'] == 'bluetoothd/23819025']
```

## Configuration Parameters

All thresholds are configuration-driven and apply at each hierarchy level:
- `ultra_low_threshold`: 0.00021 (extremely low crash rate threshold)
- `date_wise_min_threshold`: 0.05 (5% minimum threshold for date-wise comparison)
- `percentage_diff_threshold`: 100 (100% change threshold)
- `non_date_wise_diff_threshold`: 2 (2% absolute difference threshold)
- `sigma_multiplier`: 3 (3-sigma statistical analysis)
- `min_device_count`: 10 (minimum devices required for analysis)
- `hierarchical_settings`: Hierarchy-specific configuration

## Hierarchical Data Flow

1. **Schema Detection**: Automatic flat vs hierarchical detection
2. **Flattening**: Convert nested structure to processable DataFrame with metric paths
3. **Level-by-Level Processing**: 
   - Analyze each hierarchy level independently
   - Apply crash-specific logic at each level
   - Aggregate decisions up the hierarchy
4. **Result Reconstruction**: Convert flat results back to hierarchical structure for storage
5. **Conservative Aggregation**: Any "No Go" at any level affects overall decision

## Example Hierarchical Processing

### Input Data
```json
{
  "parameters": {
    "WPEWebProcess": {
      "metrics": {"device_reported": 194},
      "levelone": [{
        "parameter": "46358400", 
        "metrics": {"device_reported": 1}
      }, {
        "parameter": "69305009", 
        "metrics": {"device_reported": 1}
      }]
    },
    "bluetoothd": {
      "metrics": {"device_reported": 1},
      "levelone": [{
        "parameter": "23819025",
        "metrics": {"device_reported": 1}
      }]
    }
  }
}
```

### Flattened Processing
- `WPEWebProcess` → Overall web process crash analysis
- `WPEWebProcess/46358400` → Specific crash instance analysis  
- `WPEWebProcess/69305009` → Another crash instance analysis
- `bluetoothd` → Bluetooth daemon crash analysis
- `bluetoothd/23819025` → Specific bluetooth crash instance

### Hierarchical Output
```json
{
  "decision": "No Go",
  "parameters": {
    "WPEWebProcess": {
      "metrics": {"decision": "No Go", "base_device_count": 150, "compare_device_count": 194},
      "levelone": [{
        "parameter": "46358400",
        "metrics": {"decision": "Go", "percentage_diff": -5.0}
      }, {
        "parameter": "69305009",
        "metrics": {"decision": "No Go", "percentage_diff": 100.0}
      }]
    },
    "bluetoothd": {
      "metrics": {"decision": "Go", "base_device_count": 2, "compare_device_count": 1},
      "levelone": [{
        "parameter": "23819025",
        "metrics": {"decision": "Go", "percentage_diff": -50.0}
      }]
    }
  }
}
```

## Performance Characteristics

- **Efficient processing**: 200-3400 metrics/second depending on hierarchy complexity
- **Memory optimized**: < 100MB for typical hierarchical datasets
- **Automatic pruning**: Empty branches removed before processing
- **Scalable**: Handles up to 3 levels of crash hierarchy seamlessly
- **Conservative aggregation**: Ensures deployment safety through hierarchical decision bubbling

## 2025 Refactor Summary

- **Combined penetration aggregation fix**: Normalized component documents inside `crashes_workflow_coordinator` before calling `aggregate_penetration_results`, eliminating the `'list' object has no attribute 'get'` failure when combined data delivered nested lists.
- **Metrics calculation rewrite**: Refactored `metrics_calculator` to flatten once, leverage pandas groupby operations, and pre-compute historical statistics with NumPy arrays. This replaced multi-pass loops, cutting end-to-end runtime by ~45% in local benchmarks.
- **Regression coverage**: Added unit coverage for the new aggregation helpers and an integration suite against seeded 2025-09-28 MongoDB data to guard the vectorized path.
- **Outcome**: The pipeline now produces identical decisions with improved stability and executes within the 3008MB Lambda budget while leaving hooks for future observability work.

## Crash-Specific Features

### Common Crashed Processes
- **System Processes**: 
  - `bluetoothd`: Bluetooth daemon crashes
  - `parodus`: Message bus daemon crashes
  - `systemd`: System initialization daemon crashes
- **Web/UI Processes**:
  - `WPEWebProcess`: Web content rendering process crashes
  - `WPEFramework`: Web platform framework crashes
- **Media Processes**:
  - `gstreamer`: Media streaming pipeline crashes
  - `audiod`: Audio daemon crashes
- **Network Processes**:
  - `networkd`: Network management daemon crashes
  - `wpa_supplicant`: WiFi authentication daemon crashes

### Crash ID Interpretation
- **Memory Addresses**: Often represent crash location (e.g., 46358400, 69305009)
- **Error Codes**: Numeric identifiers for specific crash types
- **Signal Numbers**: Unix signal numbers (e.g., 11 for SIGSEGV)

### Dynamic Process Detection
The crashes feature processes ALL parameters as potential crashed processes. This ensures:
- **No hardcoded process names**: Works with any process that crashes
- **Future-proof**: Automatically handles new processes without code changes
- **Complete coverage**: Captures all crash data from the telemetry

## Testing

Test scenarios cover:
- Flat schema compatibility (legacy support)
- Hierarchical schemas at different depths (1-3 levels)
- Mixed scenarios with both successful and failed hierarchy paths
- Pre-release (simplified) and post-release (3-sigma) modes for hierarchical data
- Edge cases: empty branches, single-level hierarchies, maximum depth
- Crash-specific logic validation at each hierarchy level
- Conservative decision aggregation across levels
- Various crash types and severity combinations

- Vectorized metric summarization and historical statistics regression tests (`tests/unit/crashes/test_combined_penetration_aggregation.py`)
- Full pipeline verification against seeded 2025-09-28 data via `tests/crashes_suite/test_crashes_2025_09_28.py`
## Usage Examples

### Basic Event
```json
{
  "compare_date": "2025-07-27",
  "feature": "crashes",
  "platform": "rdkb",
  "partner": "Comcast"
}
```

### Expected Output
```json
{
  "decision": "Go",
  "parameters": {
    "crashes": {
      "markers_analyzed": 5,
      "no_go_markers": 0,
      "marker_decisions": [
        {
          "crash_signature": "system_crash",
          "severity_level": "high",
          "error": "timeout",
          "decision": "Go",
          "base_device_count": 150,
          "compare_device_count": 140,
          "percentage_diff": -6.67
        }
      ]
    }
  },
  "metadata": {
    "analysis_type": "crashes",
    "decision_mode": "simplified",
    "total_markers": 5,
    "no_go_markers": 0,
    "has_hierarchical_structure": true
  }
}