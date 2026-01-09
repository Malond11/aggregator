# Storm Ready Feature

## Overview

The Storm Ready feature analyzes storm preparedness metrics across device firmware versions to determine deployment readiness based on storm-related resilience indicators. This feature ensures that firmware updates maintain or improve device performance during adverse weather conditions.

## Parity Statement

This feature has been implemented with **FULL PARITY** to the `all_issues_error_compare` reference implementation, including:

### ✅ Complete Data Separation
- Separate fetch functions per version (no data blending)
- Data source tagging (`_data_source`: base/compare, `_doc_id`: unique identifiers)
- Validation of data separation with no cross-contamination

### ✅ SQL Decision Logic Parity (Simplified - Updated 2025)
- Submarker-based decision logic with 5% threshold
- Success submarker: No Go if decrease > 5%
- Failure/Flips submarkers: No Go if increase > 5%
- Pre-rounding to 3 decimals matching SQL ROUND() precision
- Zero-count filtering (WHERE base_affected_count > 0 OR compare_affected_count > 0)
- Graceful handling of base=0 (NULLIF behavior)
- Hierarchical decision aggregation

### ✅ Metrics Calculator Parity
- Time window handling (affected vs statistical windows)
- Percentage-based historical statistics (moving average, std dev on percentages)
- Pre-release averaging over 60-day windows
- Post-release single-day analysis
- Vectorized marker processing for performance
- Sentinel value (-9999) for division by zero cases

### ✅ Workflow Coordinator Parity
- Version date resolution with fallback logic
- Platform field validation and fixing
- Empty result filtering (skips results with no parameters)
- Schema-compliant output (base_device_count, not base_affected_count)
- Enhanced logging with data flow visibility
- Error handling with proper result documents

### ✅ Pipeline Configuration
- Decision modes for pre/post release types
- Configurable time windows
- Statistical analysis parameters
- Data separation enforcement

### ✅ Integration Points
- Routing added to `ata_main_service.py`
- `process_vtc_entries` method implementation
- Service registry integration
- Connection manager usage

### ✅ Hierarchical Data Support
- Detection of levelone structures in daily_metrics
- Flattening of hierarchical parameters for processing
- Metric path preservation (e.g., "WAN Failover/Success")
- Hierarchical reconstruction after analysis
- Aggregation from levelone to root level

## Architecture

```
storm_ready/
├── __init__.py                    # Module initialization
├── metrics_calculator.py          # Full parity metrics calculation with hierarchical support
├── decision_engine.py             # Simplified SQL-parity decision logic (5% threshold)
├── hierarchical_reconstructor.py  # Handles levelone hierarchical structure
├── storm_ready.sql                # Production SQL specification (simplified 2025)
└── README.md                     # This file
```

## Key Features

### Hierarchical Data Structure

Storm ready metrics are organized in a two-level hierarchy:

**Root Level Parameters:**
- WAN Failover
- Gateway Failover
- Storm Ready Status
- Network Resilience

**Levelone Subcategories:**
- Success
- Failure
- Flips
- Timeout

Example structure:
```json
{
  "WAN Failover": {
    "parameter": "WAN Failover",
    "metrics": { /* aggregated from levelone */ },
    "levelone": [
      {
        "parameter": "Success",
        "metrics": { /* success metrics */ }
      },
      {
        "parameter": "Failure",
        "metrics": { /* failure metrics */ }
      },
      {
        "parameter": "Flips",
        "metrics": { /* flip metrics */ }
      }
    ]
  }
}
```

### Time Window Configuration

```json
{
  "pre": {
    "affected_device_count_window": 60,  // 60-day averaging
    "statistical_analysis_window": 15    // 15-day statistics
  },
  "post": {
    "affected_device_count_window": 1,   // Single day
    "statistical_analysis_window": 15    // 15-day statistics
  }
}
```

### Data Flow

1. **Fetch Phase**: Separate queries for base and compare versions
2. **Tagging Phase**: Add `_data_source` and `_doc_id` fields
3. **Validation Phase**: Ensure no data contamination
4. **Hierarchical Detection**: Check for levelone structures
5. **Flattening Phase**: Convert hierarchical to flat structure with metric_path
6. **Calculation Phase**: Compute metrics with proper time windows
7. **Decision Phase**: Apply SQL-derived decision logic (placeholder)
8. **Reconstruction Phase**: Rebuild hierarchical structure from flat results
9. **Output Phase**: Build schema-compliant result documents with nested structure

## Usage

The feature is automatically invoked when:
- Event contains `"feature": "storm_ready"`
- VTC entries are available for processing
- Required data exists in daily_metrics collection

## Decision Logic

Implements complete parity with simplified production SQL logic from `storm_ready.sql` (Updated 2025):

### Simplified Submarker-Based Decision Process

The decision logic now uses a straightforward submarker-based approach with a 5% threshold:

```sql
CASE
    WHEN b.submarker = 'Success'
         AND ((b.compare_metrics - b.base_metrics) / NULLIF(b.base_metrics, 0) < -0.05) THEN 'No Go'
    WHEN b.submarker IN ('Failure', 'Flips')
         AND ((b.compare_metrics - b.base_metrics) / NULLIF(b.base_metrics, 0) > 0.05) THEN 'No Go'
    ELSE 'Go'
END
```

### Decision Rules
- **Success submarker**: No Go if metrics decreased by more than 5%
- **Failure/Flips submarkers**: No Go if metrics increased by more than 5%
- **All other cases**: Go (including when base_metrics = 0 due to NULLIF)

### SQL Parity Features
- **Pre-rounding**: Values rounded to 3 decimals before comparison (matches SQL ROUND())
- **Zero-count filtering**: Excludes markers where both base and compare counts are 0
- **Relative change handling**: Returns None/undefined when base=0 (avoids inf%)
- **Field scaling**: Percentages in 0-100 range (multiplied by 100)
- **Case normalization**: Handles submarker case variations defensively

### Hierarchical Aggregation
For levelone data with submarkers, decisions aggregate to root:
- Any levelone "No Go" → root "No Go"
- All levelone "Go" → root "Go"

## Testing

To test the storm ready feature:

```python
# Test event
{
    "feature": "storm_ready",
    "platform": "rdkb",
    "partner": "Cox",
    "compare_date": "2025-09-21"
}
```

## Dependencies

- `pandas` for data manipulation
- `numpy` for statistical calculations
- `ATAResultSchema` for document structure
- `VersionDateResolver` for date handling
- `SchemaTransformer` for data transformation

## Future Enhancements

1. **Deep Level Comparisons**: Integrate storm_ready_deep_level_compare table for subcategory checks
2. **Storm-Specific Metrics**: Add weather correlation analysis
3. **Regional Analysis**: Group results by geographic regions
4. **Predictive Modeling**: Forecast storm readiness trends
5. **Dynamic Thresholds**: Configure percentage drop thresholds per environment

## Compliance

This implementation follows all ATA system standards:
- ✅ No impact score implementation (all_issues specific)
- ✅ Schema field naming compliance
- ✅ Datetime object usage for fetchers
- ✅ Platform field validation
- ✅ Empty result filtering
- ✅ No metadata field in output
- ✅ Decision values limited to 'Go', 'No Go', 'UNSET' (placeholder)

## Performance

- Vectorized operations for efficient marker processing
- Bulk data fetching to minimize database queries
- Parallel processing support through VTC entry iteration
- Memory-efficient DataFrame operations

## Monitoring

Enhanced logging includes:
- 📊 Data fetch statistics
- ✅ Validation checkpoints
- ⚠️ Anomaly detection
- 🚀 Workflow progress tracking

## Support

For issues or questions about the storm ready feature:
1. Check logs for enhanced debugging information
2. Verify data exists in daily_metrics for the feature
3. Ensure VTC entries have proper storm_ready configuration
4. Review SQL specification for decision logic details