# Web Config Feature

## Overview

The Web Config feature analyzes web configuration failure codes (WCFailCode) from device telemetry data to make Go/No-Go deployment decisions. This feature detects configuration issues that could impact firmware deployments by analyzing failure patterns across different firmware versions.

**UNIQUE ARCHITECTURE**: Similar to the subprocess feature, web_config uses a **dedicated workflow coordinator** (`web_config_workflow_coordinator.py`) completely isolated from the main `workflow_coordinator.py`. This architectural decision ensures web_config-specific complexities (xconf_group filtering, hierarchical reconstruction, separate base/compare data fetching) don't affect other features and makes debugging significantly easier.

## Data Sources

### Primary Data Source
- **Collection**: `daily_metrics`
- **Feature**: `web_config`
- **Source Table**: `web_config_code_raw` (aggregated from `rdkb_splitmarkers_raw`)

### Data Structure
- **Marker Name**: `WCFailCode`
- **Marker Value**: Combined failure code (e.g., "ConnectionTimeout123")
- **Extraction**:
  - **WCfailcodename**: Alphabetic part (e.g., "ConnectionTimeout")
  - **WCfailcodenumber**: Numeric part (e.g., "123")

### VTC Integration
- Uses `versions_to_compare` table for version relationships
- Supports both `lkg_version` and `version_to_compare` mappings
- Platform-agnostic design (not limited to RDKB)

## Metrics Calculation

### Core Metrics
1. **Affected Device Count**: Unique MACs experiencing each failure code
2. **Total Device Count**: Total devices for each version
3. **Penetration Percentage**: `(affected_devices / total_devices) * 100`
4. **Percentage Difference**: `((compare_metrics - base_metrics) / base_metrics) * 100`

### Statistical Analysis
- **Moving Average**: Historical average over configurable time window
- **Standard Deviation**: Statistical variance over historical period
- **3-Sigma Threshold**: `(3 * std_dev) + moving_average`

### Grouping Strategy
- **Primary**: Failure code name (WCfailcodename)
- **Secondary**: Failure code number (WCfailcodenumber)
- **Unique Analysis**: Each marker/error_code combination analyzed independently

## Decision Rules

### Dynamic Algorithm Selection

The feature supports two decision algorithms based on release type:

#### Simplified Algorithm (Pre-releases)
- **Use Case**: Pre-release validation, development testing
- **Time Window**: 60 days (configurable)
- **Logic**:
  1. **No Go** if `base_affected_count = 0`
  2. **Go** if `compare_metrics < 0.00021` (ultra-low threshold)
  3. **Go** if `compare_metrics ≤ base_metrics`
  4. **No Go** otherwise

#### 3-Sigma Algorithm (Production releases)
- **Use Case**: Production deployment validation
- **Time Window**: 15 days (configurable)
- **Logic**:
  1. **No Go** if `base_affected_count = 0`
  2. **Go** if `compare_metrics < 0.00021` (ultra-low threshold)
  3. **Date Wise Comparison**:
     - **No Go** if ALL conditions met:
       - `(3 * std_dev) + moving_average < compare_metrics`
       - `percentage_diff > 100%`
       - `compare_metrics > 0.05`
  4. **Non-Date Wise Comparison**:
     - **No Go** if BOTH conditions met:
       - `(compare_metrics - moving_average) > 2`
       - `(3 * std_dev) + moving_average < compare_metrics`
  5. **Go** otherwise

### Critical Thresholds
- **Ultra-low threshold**: 0.00021 (automatic Go decision)
- **Date Wise minimum**: 0.05 (minimum compare_metrics for Date Wise No Go)
- **Percentage diff**: 100% (relative change threshold)
- **Non-Date Wise diff**: 2 (absolute difference threshold)
- **Sigma multiplier**: 3 (standard deviation multiplier)

## Time Window Configuration

### Pre-release Mode
- **Time Window**: 60 days
- **Purpose**: Broader historical context for development validation
- **Algorithm**: Simplified comparison logic

### Post-release Mode
- **Time Window**: 15 days
- **Purpose**: Focused recent data for production decisions
- **Algorithm**: 3-sigma statistical analysis

### Dynamic Resolution
- Time windows are automatically resolved by the pipeline engine
- Individual VTC resolutions are cached for performance
- No manual time window calculation required

## Configuration

### VTC Metadata Integration
```python
vtc_entry = pipeline_parameters.get('vtc_entry', {})
release_type = vtc_entry.get('release_type', 'default')
```

### Decision Mode Selection
```json
{
  "decision_modes": {
    "pre": {"algorithm": "simplified", "time_window": 60},
    "post": {"algorithm": "3sigma", "time_window": 15},
    "default": {"algorithm": "simplified", "time_window": 15}
  },
  "decision_mode_field": "release_type"
}
```

## Example Usage

### Lambda Event Structure
```json
{
  "compare_date": "2025-07-14",
  "feature": "web_config",
  "partner": "cox",
  "platform": "rdkb"
}
```

### Sample Input Data
```json
{
  "marker_name": "WCFailCode",
  "marker_value": "ConnectionTimeout123",
  "attributes": {
    "mac": "AA:BB:CC:DD:EE:FF",
    "imageName": "CGM4981COM_8.0p4s1_PROD_sey",
    "partner": "cox"
  },
  "total_devices_count": 5000
}
```

### Sample Output
```json
{
  "decision": "No Go",
  "parameters": {
    "web_config": {
      "markers_analyzed": 3,
      "no_go_markers": 1,
      "marker_decisions": [
        {
          "marker": "ConnectionTimeout",
          "error_code": "123",
          "decision": "No Go",
          "base_affected_count": 10,
          "compare_metrics": 2.5,
          "base_metrics": 1.2,
          "percentage_diff": 108.33,
          "moving_average": 1.1,
          "std_dev": 0.3
        }
      ]
    }
  }
}
```

## Testing

### Test Scenarios
1. **Pre-release Testing**: `web_config_pre_test`
2. **Post-release Testing**: `web_config_post_test`
3. **Edge Cases**: `web_config_edge_cases_test`

### Running Tests
```bash
# Run specific scenario
python test_framework/tests/run_scenario.py --scenario web_config_pre_test --verbose

# Run all web config tests
python test_framework/tests/run_scenario.py --scenario web_config_pre_test,web_config_post_test --verbose
```

## Performance Considerations

### Bulk Fetch Optimization
- Time windows resolved at bulk fetch time
- Efficient MongoDB queries with `$in` operators
- Cached time window resolutions across VTC entries

### Database Queries
- Single query per date for historical data
- Vectorized pandas operations for data processing
- Optimized groupby operations for marker/error_code combinations

## Error Handling

### Metrics Calculator Errors
- **No Data**: Returns status "no_data" with appropriate message
- **Processing Error**: Returns status "error" with error details
- **Schema Issues**: Handles both modern and legacy data schemas

### Decision Engine Errors
- **Missing Metrics**: Returns "No Decision" with error context
- **Invalid Data**: Defaults to "No Go" for safety
- **Algorithm Errors**: Falls back to simplified decision logic

## Platform Compatibility

### Design Principles
- **Platform-agnostic**: Works with any platform parameter
- **Partner-flexible**: Supports all partner configurations
- **Schema-adaptive**: Handles both modern and legacy data formats

### Deployment Support
- **Lambda-first**: Optimized for AWS Lambda execution
- **DocumentDB**: Native support for MongoDB/DocumentDB queries
- **Serverless**: Event-driven processing with configurable timeouts

## Data Contamination Prevention and Unique Identifiers

### The Problem We Solved
Web_config was experiencing **inflated device counts** where metrics were 2x or higher than actual values. This occurred because:
1. Base and compare data were being combined into a single dataset
2. Hierarchical flattening created multiple rows per document (e.g., 1 document → 4+ rows)
3. Aggregation logic was summing all rows instead of taking unique values
4. Cross-version contamination was mixing base and compare metrics

### The Solution: Complete Data Separation with Unique Identifiers

#### How Identifiers Work

When fetching data from daily_metrics, we add unique identifiers at the **document level**:

```python
# Original document from daily_metrics
{
    "_id": "68957e32fc11f38dd411dee8",
    "feature": "web_config",
    "attributes": {
        "imageName": "CGM4981COM_8.2p1s1_PROD_sey"
    },
    "parameters": {
        "portforwarding": {
            "metrics": {"device_reported": 1},
            "levelone": [
                {"parameter": 308, "metrics": {"device_reported": 1}}
            ]
        }
    }
}

# After adding identifiers
{
    "_id": "68957e32fc11f38dd411dee8",
    "_data_source": "base",              # ← ADDED: Identifies version
    "_doc_id": "base_a1b2c3d4",         # ← ADDED: Unique document ID
    # ... rest of document unchanged
}
```

#### Flattening Process with Identifiers

When SchemaTransformer flattens this hierarchical document, **each row inherits the identifiers**:

```
Flattened rows example:
Row 1: _data_source='base', _doc_id='base_a1b2c3d4', metric_path='portforwarding', device_reported=1
Row 2: _data_source='base', _doc_id='base_a1b2c3d4', metric_path='portforwarding/308', device_reported=1
Row 3: _data_source='base', _doc_id='base_a1b2c3d4', metric_path='portforwarding/308/CcspPandMSsp#InvalidIP', device_reported=1
```

#### Key Implementation Details

1. **Identifier Addition** (`_add_data_source_identifiers` method):
   - `_data_source`: 'base' or 'compare' - identifies which version
   - `_doc_id`: Unique UUID per document for traceability

2. **Data Separation**:
   - Base and compare data are NEVER combined
   - Processed through `_process_web_config_data_separated()` method
   - Each version filtered independently

3. **Aggregation Fix** (Critical Change):
   ```python
   # OLD (WRONG) - Would sum all rows
   affected_count = data['device_reported'].sum()  # 1 + 1 + 1 = 3 ❌
   
   # NEW (CORRECT) - Takes unique value
   affected_count = data['device_reported'].iloc[0]  # 1 ✅
   ```

4. **Contamination Validation** (`_validate_single_source` method):
   - Checks DataFrame contains only one data source
   - Logs error if contamination detected
   - Filters to correct source if needed

### Visual Example: Preventing Contamination

**Without Separation (OLD - PROBLEMATIC)**:
```
Combined DataFrame:
metric_path     | device_reported | version
portforwarding  | 1              | base_version     ← Base
portforwarding  | 2              | compare_version  ← Compare mixed!
                                   ↓
                    sum() = 3 (WRONG! Inflated count)
```

**With Separation and Identifiers (NEW - FIXED)**:
```
Separated Processing:
Base DataFrame:
metric_path     | device_reported | _data_source
portforwarding  | 1              | base
                                   ↓
                    iloc[0] = 1 (CORRECT!)

Compare DataFrame:
metric_path     | device_reported | _data_source
portforwarding  | 2              | compare
                                   ↓
                    iloc[0] = 2 (CORRECT!)
```

### Debugging and Verification

Look for these log entries to verify proper separation:
```
[WEB_CONFIG_FIX] Keeping data separated - base: 100, compare: 150
[WEB_CONFIG_FIX] Added identifiers to 100 base documents
[WEB_CONFIG_FIX] Added identifiers to 150 compare documents
[WEB_CONFIG_FIX] Version columns - base: version, compare: version
[WEB_CONFIG_FIX] Base version filter: 400 → 100 rows
[WEB_CONFIG_FIX] Compare version filter: 600 → 150 rows
[WEB_CONFIG_FIX] Sample counts - base: 1234, compare: 2345
```

Warning signs of contamination:
```
[WEB_CONFIG_FIX] DATA CONTAMINATION DETECTED: Multiple sources ['base', 'compare']
[WEB_CONFIG_FIX] SUSPICIOUSLY HIGH COUNTS DETECTED: base=1500000, compare=2000000
```

## Hierarchical Schema Support

### Overview
The web_config feature supports hierarchical schema, enabling processing of multi-level nested telemetry error data structures (levelone, leveltwo, etc.). This allows for comprehensive analysis of complex error hierarchies in device telemetry.

### Implementation Details

- **Schema Detection**: Automatically detects hierarchical parameters (levelone through levelfive) and routes processing accordingly.
- **Hierarchical Processing**: Flattens hierarchical data using SchemaTransformer, generating metric paths such as `telemetry/301/telemetry2_0#BlobExecutionTimedout` while preserving hierarchy level information.
- **Decision Engine Updates**: Aggregates decisions conservatively—any "No Go" at any level results in overall "No Go". Maintains metric_path and hierarchy_level in decision results.
- **Hierarchical Reconstructor**: Utility for reconstructing hierarchical structure from flat results, supporting up to 5 levels of nesting.
- **Configuration**: No changes required to web_config.json; standard pipeline structure supports both flat and hierarchical data.

### Key Features

- **Multi-Level Support**: Up to 5 levels of nesting (levelone through levelfive).
- **Metric Path Generation**: Automatically generates hierarchical metric paths.
- **Decision Aggregation**: Conservative aggregation—any "No Go" at any level yields overall "No Go".
- **Backward Compatibility**: Flat structure continues to work; automatic detection ensures correct processing.
- **Performance**: Minimal overhead; efficient flattening and bulk operations.

### Test Results

- **Hierarchical Test Scenario**: Demonstrates correct aggregation and decision logic across multiple levels.
- **Performance**: Comparable to flat structure processing.

### Workflow Integration

- **Automatic Hierarchical Reconstruction**: Integrated into workflow coordinator to detect and preserve hierarchical structure in ATA results.
- **Key Integration Points**:
  - Decision engine sets `has_hierarchical_structure: true` in metadata.
  - Workflow coordinator applies hierarchical reconstruction for web_config feature.
  - ATA results store hierarchical structure directly in MongoDB.

### Usage

No configuration changes are needed. Hierarchical data is automatically detected and processed. Ensure daily_metrics data includes hierarchical structure with levelone/leveltwo arrays in parameters.

## Monitoring and Logging

### Logging Levels
- **INFO**: High-level processing steps, final decisions
- **DEBUG**: VTC processing, algorithm selection, statistical calculations
- **WARNING**: Missing data, fallback scenarios

### Key Metrics
- **Markers Analyzed**: Total unique failure code combinations
- **No Go Markers**: Count of markers triggering No Go decisions
- **Processing Time**: Time spent in metrics calculation and decision analysis
- **Data Volume**: Number of records processed per analysis

## Architecture Details

### Web Config Processing Flow Diagram (With Data Separation)

```mermaid
graph TD
    A[Lambda Event<br/>feature: web_config] --> B[ata_main_service.py]
    B -->|Detects web_config| C[WebConfigWorkflowCoordinator<br/>Dedicated Coordinator]
    
    C --> D[Fetch VTC Entries]
    C --> E[Fetch Daily Metrics<br/>Per Version/Penetration]
    
    D --> F[Extract & Normalize<br/>Penetrations]
    E --> G[Filter by<br/>xconf_group]
    
    F --> H[SEPARATED Data Processing<br/>base_raw_data | compare_raw_data]
    G --> H
    
    H --> I1[Add Identifiers<br/>_data_source='base'<br/>_doc_id='base_xxx']
    H --> I2[Add Identifiers<br/>_data_source='compare'<br/>_doc_id='compare_xxx']
    
    I1 --> J1[Flatten Base Data<br/>WITH Identifiers]
    I2 --> J2[Flatten Compare Data<br/>WITH Identifiers]
    
    J1 --> K[MetricsCalculator<br/>process_web_config_data_separated()]
    J2 --> K
    
    K --> L[Validate No Contamination<br/>_validate_single_source()]
    L --> M[Calculate Metrics<br/>Use iloc[0] NOT sum()]
    
    M --> N[DecisionEngine<br/>Go/No Go Logic]
    
    N --> O[HierarchicalReconstructor<br/>If Needed]
    O --> P[ATAResultSchema<br/>Create Document]
    
    P --> Q[Store in MongoDB<br/>automated_threshold_analysis]
    
    style C fill:#ff9999,stroke:#ff0000,stroke-width:3px
    style H fill:#ffff99,stroke:#ffcc00,stroke-width:3px
    style I1 fill:#99ff99,stroke:#00cc00,stroke-width:2px
    style I2 fill:#99ff99,stroke:#00cc00,stroke-width:2px
    style L fill:#ff99ff,stroke:#cc00cc,stroke-width:2px
    
    B -.->|Other features| R[workflow_coordinator.py<br/>Generic Coordinator]
    style R fill:#e0e0e0,stroke:#999999,stroke-dasharray: 5 5
```

### Why Web Config Has a Dedicated Workflow Coordinator

The web_config feature is architecturally unique in the ATA system:

1. **Complete Isolation**: `shared/ATA/orchestration/web_config_workflow_coordinator.py` handles ALL web_config processing
2. **No Generic Workflow Dependencies**: Bypasses `workflow_coordinator.py` entirely to avoid complexity conflicts
3. **Specialized Data Handling**: 
   - xconf_group filtering and validation 
   - Separate base/compare data fetching to prevent cross-contamination
   - Hierarchical structure support (levelone through levelfive)
   - Combined penetration handling (e.g., "I1_I2_PP1_PP2")
4. **Direct Integration**: Called directly from `ata_main_service.py` when `feature == "web_config"`
5. **Self-Contained Processing**: All web_config-specific logic contained in one coordinator

### Key Components

1. **`web_config_workflow_coordinator.py`** (Dedicated Orchestrator)
   - Fetches and filters web_config data
   - Handles xconf_group filtering with validation
   - Manages separate base/compare data fetching
   - Normalizes penetrations (single and combined)
   - Coordinates metrics calculation and decision engine
   - Applies hierarchical reconstruction when needed
   - Creates final ATA result document

2. **`metrics_calculator.py`** (Statistical Analysis)
   - Processes web configuration failure codes
   - Calculates penetration percentages and statistical metrics
   - Supports both 60-day (pre-release) and 15-day (post-release) windows
   - Handles hierarchical data flattening
   - **CRITICAL**: Separate base/compare processing to prevent data mixing
   - **NEW**: Adds unique identifiers to track data source
   - **NEW**: Uses iloc[0] instead of sum() for aggregation
   - **NEW**: Validates no cross-contamination with _validate_single_source()

3. **`decision_engine.py`** (Decision Logic)
   - Implements both simplified and 3-sigma decision modes
   - Complex Date Wise vs Non-Date Wise logic
   - Conservative aggregation for hierarchical data
   - Extensive logging for troubleshooting

4. **`hierarchical_reconstructor.py`** (Structure Transformation)
   - Web_config-specific hierarchical reconstruction
   - Supports up to 5 levels of nesting
   - Preserves telemetry structure
   - Ensures ATA schema compliance

## Troubleshooting

### Verifying Data Separation

To ensure data contamination is not occurring:

1. **Check Log Output**:
   ```bash
   grep "WEB_CONFIG_FIX" /var/log/lambda.log
   ```

2. **Look for Identifier Logs**:
   - Should see: "Added identifiers to X base documents"
   - Should see: "Added identifiers to Y compare documents"
   - Should NOT see: "DATA CONTAMINATION DETECTED"

3. **Verify Counts**:
   - Device counts should be reasonable (not millions)
   - Base and compare counts should be different
   - No warnings about "SUSPICIOUSLY HIGH COUNTS"

### Common Issues and Solutions

| Issue | Symptom | Solution |
|-------|---------|----------|
| Inflated counts | Device counts 2x or higher | Verify separation and iloc[0] usage |
| Contamination warning | "Multiple sources" error | Check _process_web_config_data_separated |
| Missing identifiers | No _data_source in logs | Verify _add_data_source_identifiers called |
| Sum still being used | Counts match row count | Check line ~776 uses iloc[0] not sum() |

## Architecture Integration

### Pipeline Engine
- **Configuration-driven**: JSON-based pipeline definition
- **Dynamic loading**: Runtime module and class instantiation
- **Service registry**: Shared logger, connection_manager, data_fetcher
- **Error policies**: Configurable failure handling

### Base Class Compliance
- **BaseMetricsCalculator**: Implements required interface methods
- **BaseDecisionEngine**: Follows standard decision engine pattern
- **Type Safety**: Full type hints and return type specifications

This feature provides comprehensive web configuration failure analysis with statistical rigor appropriate for both development and production deployment scenarios.