# App Error Analysis Feature

## Overview

The App Error feature analyzes application-level errors with hierarchical support, providing Go/No-Go deployment decisions based on complex threshold analysis. This feature supports multi-level error hierarchies (app → error_type → error_detail) with conservative decision aggregation.

## Key Business Logic

### Decision Thresholds (From SQL)
The feature implements a complex three-condition decision rule:
```sql
WHEN (compare_affected_count > 2)
    AND ((compare_metrics - base_metrics) / base_metrics * 100 > 30)
    AND (compare_metrics > 0.02)
THEN 'No Go'
ELSE 'Go'
```

All three conditions must be met for a "No Go" decision:
1. **Affected Count**: Compare version affected devices > 2
2. **Percentage Increase**: Relative increase > 30%
3. **Minimum Threshold**: Compare error percentage > 0.02%

## Hierarchical Data Structure

### Supported Hierarchy Levels
1. **Level 0 (Root)**: Application name or error category
2. **Level 1**: Error type or subcategory  
3. **Level 2**: Specific error detail or code

### Example Structure
```json
{
  "app_name": {
    "parameter": "app_name",
    "metrics": {
      "base_device_count": 100,
      "compare_device_count": 150,
      "decision": "No Go"
    },
    "levelone": [{
      "parameter": "error_type_1",
      "metrics": {
        "base_device_count": 50,
        "compare_device_count": 80,
        "decision": "No Go"
      },
      "leveltwo": [{
        "parameter": "error_detail_1",
        "metrics": {
          "base_device_count": 25,
          "compare_device_count": 45,
          "decision": "No Go"
        }
      }]
    }]
  }
}
```

### Metric Paths
- `app_name` → Root level error
- `app_name/error_type_1` → Level 1 error type
- `app_name/error_type_1/error_detail_1` → Level 2 specific error

## Architecture Components

### 1. Workflow Coordinator (`app_error_workflow_coordinator.py`)
- **Purpose**: Orchestrates the entire analysis pipeline
- **Key Features**:
  - Complete data separation between base and compare versions
  - Hierarchical structure detection
  - Combined penetration support
  - Pipeline configuration management

### 2. Metrics Calculator (`metrics_calculator.py`)
- **Purpose**: Calculates error metrics with hierarchical support
- **Key Features**:
  - Processes both flat and hierarchical data
  - Metric path-based aggregation
  - 15-day moving average and standard deviation
  - Separated base/compare processing

### 3. Decision Engine (`decision_engine.py`)
- **Purpose**: Applies decision rules with conservative aggregation
- **Key Features**:
  - Complex three-condition threshold logic
  - Conservative aggregation (any No Go = overall No Go)
  - Hierarchical decision propagation
  - Dynamic algorithm selection (simplified vs 3-sigma)

### 4. Hierarchical Reconstructor (`hierarchical_reconstructor.py`)
- **Purpose**: Reconstructs nested structure from flat results
- **Key Features**:
  - Converts flat metric paths to nested hierarchy
  - Preserves all hierarchy levels
  - JSON serialization support
  - Error code preservation

## Data Flow

```mermaid
graph TD
    A[VTC Entry] --> B[Workflow Coordinator]
    B --> C{Data Separation}
    C --> D[Fetch Base Data]
    C --> E[Fetch Compare Data]
    D --> F[Detect Structure]
    E --> F
    F --> G{Hierarchical?}
    G -->|Yes| H[Flatten to Paths]
    G -->|No| I[Process Flat]
    H --> J[Calculate Metrics]
    I --> J
    J --> K[Apply Decisions]
    K --> L[Conservative Aggregation]
    L --> M[Reconstruct Hierarchy]
    M --> N[ATA Result]
```

## Configuration

### Pipeline Configuration (`app_error.json`)
```json
{
  "parameters": {
    "affected_count_threshold": 2,
    "percentage_increase_threshold": 30.0,
    "compare_metrics_min_threshold": 0.02
  },
  "hierarchical_settings": {
    "enabled": true,
    "max_levels": 3,
    "aggregation_method": "conservative"
  }
}
```

### Time Windows
- **Pre-Release**: 15-day window for both metrics and statistics
- **Post-Release**: 1-day current, 7-day statistical analysis
- **Default**: 15-day statistical window

## Decision Rules

### Conservative Aggregation
The feature implements strict conservative aggregation:
- Any "No Go" at any hierarchy level → Overall "No Go"
- Child "No Go" decisions propagate up to parents
- Each level evaluated independently first

### Decision Flow
1. Calculate metrics for each error code/path
2. Apply three-condition threshold logic
3. Aggregate decisions conservatively
4. Propagate No Go decisions up hierarchy
5. Return overall Go/No-Go decision

## Usage

### Event Structure
```json
{
  "feature": "app_error",
  "compare_date": "2025-09-08",
  "platform": "rdkb",
  "partner": "comcast",
  "vtc_entry": {
    "base_version": "version_1.0",
    "compare_version": "version_2.0",
    "release_type": "post"
  }
}
```

### Running Locally
```bash
# Set environment
export RUN_LOCAL=true
export ATA_COLLECTION_NAME=automated_threshold_analysis

# Run analysis
python -m src.app events/app_error_event.json
```

## Testing Strategy

### Unit Tests
Test individual components:
```python
# Test metrics calculator
def test_hierarchical_metrics():
    calculator = AppErrorMetricsCalculator()
    result = calculator.calculate_metrics(test_data)
    assert result['status'] == 'success'

# Test decision thresholds
def test_three_condition_logic():
    engine = AppErrorDecisionEngine()
    # Test that all three conditions must be true
    decision = engine._apply_app_error_logic(
        compare_count=3,  # > 2
        compare_percentage=0.03,  # > 0.02
        percentage_diff=31.0  # > 30
    )
    assert decision == 'No Go'
```

### Integration Tests
Test complete pipeline:
```python
def test_hierarchical_pipeline():
    coordinator = AppErrorWorkflowCoordinator()
    result = coordinator.process_single_vtc_entry(vtc, params)
    assert 'parameters' in result
    assert result['decision'] in ['Go', 'No Go']
```

### Test Scenarios
1. **Three-level hierarchy**: Validate all levels processed
2. **Conservative aggregation**: Verify No Go propagation
3. **Data separation**: Ensure base/compare isolation
4. **Threshold boundaries**: Test edge cases for all three conditions
5. **Empty branches**: Handle missing hierarchy levels

## Performance Characteristics

### Expected Performance
| Metric | Target | Notes |
|--------|--------|-------|
| Processing Time | <1 sec/VTC | Optimized with DataFrame operations |
| Memory Usage | <100MB | Efficient aggregation |
| Hierarchy Levels | Up to 3 | Configurable max |
| Error Codes | Unlimited | Scales with data |

### Optimization Techniques
1. **DataFrame Operations**: Vectorized calculations
2. **Single-pass aggregation**: Process each path once
3. **Lazy evaluation**: Only process detected structure
4. **Bulk fetching**: Minimize database queries

## Common Issues and Solutions

### Issue: Missing Hierarchy Levels
**Problem**: Some error codes don't have all hierarchy levels
**Solution**: Reconstructor handles partial paths gracefully

### Issue: Decision Not Propagating
**Problem**: Child No Go not affecting parent
**Solution**: Check `_propagate_no_go_up_hierarchy` logic

### Issue: Wrong Threshold Applied
**Problem**: Using wrong threshold values
**Solution**: Verify pipeline configuration parameters

## Integration Points

### Main Service Integration
The feature integrates with:
- `workflow_coordinator.py`: Feature routing
- `ata_main_service.py`: Pipeline execution
- `storage_manager.py`: Result storage
- `ata_result_schema.py`: Schema compliance

### Database Collections
- **Input**: `app_errors_raw` table/collection
- **Output**: `automated_threshold_analysis` collection
- **VTC**: `versions_to_compare` collection

## Key Differentiators

1. **Complex Threshold Logic**: Three-condition AND logic
2. **Hierarchical Support**: Up to 3-level error hierarchies
3. **Conservative Aggregation**: Strict No Go propagation
4. **Complete Data Separation**: Base/compare never mixed
5. **Statistical Analysis**: 15-day moving averages

## Future Enhancements

1. **Dynamic Thresholds**: Per-error-type thresholds
2. **Severity Weighting**: Weight errors by impact
3. **Trend Analysis**: Detect improving/degrading trends
4. **Root Cause Analysis**: Identify error patterns
5. **Auto-remediation**: Suggest fixes for common errors

---

**Important**: This feature uses a **three-condition AND logic** where all conditions must be true for a No Go decision. This is more stringent than simple threshold features.