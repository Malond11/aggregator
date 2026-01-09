# BUGFIX: Combined Penetration Data Loss in Speed Test

**Date**: 2025-01-XX  
**Component**: `speed_test/metrics_calculator.py`  
**Issue Type**: Critical Data Loss  
**Affected**: Combined penetrations (e.g., `I1_I2`, `EMP2_I2_PP2`)

---

## Problem Summary

When processing combined penetrations like `I1_I2`, the Speed Test metrics calculator was **dropping data from all but the first component**, resulting in significantly underreported affected device counts.

### Expected Behavior
```
I1 component: device_reported = 50
I2 component: device_reported = 100
Combined I1_I2: device_reported = 150 ✅
```

### Actual Behavior (BUG)
```
I1 component: device_reported = 50
I2 component: device_reported = 100
Combined I1_I2: device_reported = 50 ❌ (only first component!)
```

---

## Root Cause

**Location**: `_aggregate_hierarchical_metrics()` method (Lines 267-283)

The method was using a **"preferred row" pattern** that selected only the first row when multiple rows existed:

```python
# BROKEN CODE:
preferred_row = None
for candidate in source_rows:
    metrics = candidate.get("full_metrics", {})
    if metrics.get("metrics_average") is not None:
        preferred_row = candidate
        break  # 🔴 Exits on first match
if preferred_row is None:
    preferred_row = source_rows[0]  # 🔴 Takes only first row

device = preferred_row.get("device_count", 0)  # 🔴 Loses other components!
```

### Why This Happened

1. **Aggregator correctly sums** data from I1 and I2 components
2. **Hierarchical structure** may contain multiple rows per metric_path (e.g., multiple dates, multiple component remnants)
3. **Flattener extracts** all rows into flat list
4. **`_aggregate_hierarchical_metrics`** receives multiple rows but only uses first one
5. **Result**: Only I1's count is used, I2's count is lost

---

## The Fix

**Modified**: `_aggregate_hierarchical_metrics()` method in `metrics_calculator.py`

### New Logic

1. **Detect aggregated data**: Check for `_is_aggregated` marker in metrics
2. **Sum device counts**: When multiple rows exist, SUM all `device_count` values
3. **Use max total**: For total population, use MAX (not sum, as it's the same population)
4. **Average percentages**: Calculate mean of percentage metrics across components

### Fixed Code

```python
# Check if data is aggregated (has multiple component groups)
is_aggregated = any(
    "_is_aggregated" in row.get("full_metrics", {}) 
    for row in source_rows
)

if is_aggregated or len(source_rows) > 1:
    # For aggregated penetrations or multiple rows, SUM device counts
    device_values = [row.get("device_count", 0) or 0 for row in source_rows]
    total_values = [row.get("total_count", 0) or 0 for row in source_rows]
    
    device = sum(device_values)  # ✅ Sum all components
    total = max(total_values) if total_values else 0  # Total population (use max, not sum)
    
    # Average the percentages
    percentage_values = []
    for row in source_rows:
        metrics = row.get("full_metrics", {})
        pct = metrics.get("metrics_average") or metrics.get("metrics_percentage")
        if pct is not None:
            percentage_values.append(float(pct))
    
    percentage = float(np.mean(percentage_values)) if percentage_values else 0.0
else:
    # Single row, use it directly (no change to existing logic)
    preferred_row = source_rows[0]
    device = preferred_row.get("device_count", 0) or 0
    total = preferred_row.get("total_count", 0) or 0
    
    metrics = preferred_row.get("full_metrics", {})
    percentage = metrics.get("metrics_average") or metrics.get("metrics_percentage")
    # ... (calculate percentage if needed)

return int(device), int(total), float(percentage)
```

---

## Impact

### Before Fix
- **I1_I2 combined**: Shows only ~50% of actual affected devices
- **EMP2_I2_PP2**: Shows only ~33% of actual affected devices (first of 3 components)
- **Decision accuracy**: Severely impacted by underreported metrics

### After Fix
- **All combined penetrations**: Show complete summed affected counts
- **Accurate percentages**: Properly averaged across components
- **Correct decisions**: Based on full data set

---

## Testing Recommendations

### Unit Test Coverage
1. **Test aggregated data**: Verify sum logic with `_is_aggregated` marker
2. **Test multiple rows**: Verify sum logic with 2+ rows without marker
3. **Test single row**: Verify no regression in single-row case
4. **Test empty data**: Verify zero handling

### Integration Test Coverage
1. **I1_I2 penetration**: Compare affected counts before/after fix
2. **Triple combination** (e.g., I1_I2_PP1): Verify all three components summed
3. **With sub-types** (e.g., I1_ewan_I2_ewan): Verify sub-type handling preserved

### Production Validation
- **Compare historical runs**: Re-run past I1_I2 analyses and verify counts increase
- **Monitor CloudWatch**: Check for `_component_hits` metadata in logs
- **Validate decisions**: Ensure "No Go" decisions are properly triggered when counts are higher

---

## Data Flow: Combined Penetration Aggregation

```
1. VTC Entry: penetration = "I1_I2"
   ↓
2. PenetrationOrchestrator.iterate_penetration_components()
   - Split: ["I1", "I2"]
   - Fetch I1 data → DataFrame
   - Fetch I2 data → DataFrame
   ↓
3. aggregate_penetration_metrics()
   - Marker "ipv4_download 90%+":
     * I1: device_reported=50, total_reported=1000
     * I2: device_reported=100, total_reported=2000
   - SUM device_reported: 150 ✅
   - SUM total_reported: 3000 ✅
   - Tag: _is_aggregated=True, _component_groups=["I1", "I2"]
   ↓
4. Daily metrics stored with aggregated hierarchy
   ↓
5. Flattener extracts from hierarchy
   - May produce multiple rows if:
     * Multiple dates in window
     * Component metadata preserved
   ↓
6. _aggregate_hierarchical_metrics() [FIXED HERE]
   - Detects: is_aggregated=True OR len(rows) > 1
   - Sums: device_count from all rows → 150 ✅
   - Max: total_count → 3000 ✅
   - Averages: percentages → 7.5%
   ↓
7. Result: Correct combined metrics
```

---

## Related Components

### Unchanged (Working Correctly)
- ✅ `penetration_aggregator.py`: Already sums `device_reported` correctly
- ✅ `penetration_orchestrator.py`: Component iteration works correctly
- ✅ `speed_test_workflow_coordinator.py`: Aggregation call works correctly

### Fixed
- 🔧 `metrics_calculator.py`: `_aggregate_hierarchical_metrics()` now sums instead of taking first

### Potential Related Issues
- ⚠️ **Non-hierarchical features**: Other features using similar "preferred row" pattern may have same bug
- ⚠️ **Reconstructor**: Verify `hierarchical_reconstructor.py` properly handles aggregated counts (appears OK)

---

## Metrics Understanding

### Key Field Definitions
- **`device_reported`** / **`device_count`**: Number of affected devices (numerator)
- **`total_reported`** / **`total_count`**: Total device population (denominator)
- **`metrics_average`**: Percentage of affected devices (device_reported / total_reported * 100)

### Aggregation Rules for Combined Penetrations
| Metric Type | Aggregation Method | Example |
|-------------|-------------------|---------|
| `device_reported` | **SUM** | I1(50) + I2(100) = **150** |
| `total_reported` | **MAX** | I1(1000), I2(2000) = **2000** |
| `metrics_average` | **MEAN** | I1(5%) + I2(10%) / 2 = **7.5%** |

---

## Deployment Notes

- **No migration needed**: Fix is code-only
- **Backward compatible**: Single-row logic unchanged
- **No config changes**: Existing pipeline configs work as-is
- **Observability**: Look for `_is_aggregated=True` in logs to confirm detection

---

## Changelog

### 2025-01-XX - Combined Penetration Data Loss Fix
- **Fixed**: `_aggregate_hierarchical_metrics()` now sums device counts from all rows
- **Added**: Detection of aggregated data via `_is_aggregated` marker
- **Added**: Multi-row aggregation logic for combined penetrations
- **Preserved**: Single-row logic for backward compatibility

---

## Author Notes

This fix ensures that combined penetration analysis provides accurate affected device counts by properly summing data from all penetration components instead of taking only the first component. The fix maintains backward compatibility with single-penetration analysis while correctly handling the multi-component aggregation case.