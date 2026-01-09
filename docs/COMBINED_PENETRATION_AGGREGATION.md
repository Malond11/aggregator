# Combined Penetration Aggregation Guide

## Overview

This document explains how the ATA system handles combined penetration groups (e.g., `PP1_PP2_I1_I2`) when aggregating metrics across multiple penetration components. Combined penetrations are critical for analyzing deployment readiness across multiple device populations simultaneously.

**Core Principle**: When multiple penetration components are combined, device counts are **SUMMED** and percentages are **AVERAGED** across contributing component groups.

---

## Table of Contents

1. [What is Combined Penetration](#what-is-combined-penetration)
2. [Aggregation Strategy](#aggregation-strategy)
3. [Implementation Architecture](#implementation-architecture)
4. [Metric Classification](#metric-classification)
5. [DataFrame Aggregation](#dataframe-aggregation)
6. [Document Aggregation](#document-aggregation)
7. [Hierarchical Aggregation](#hierarchical-aggregation)
8. [Component Tracking](#component-tracking)
9. [Special Cases and Exceptions](#special-cases-and-exceptions)
10. [Code Examples](#code-examples)
11. [Best Practices](#best-practices)

---

## What is Combined Penetration

### Definition

A **combined penetration** is a penetration string containing multiple components separated by underscores. Each component represents a distinct device population segment.

**Examples**:
- `PP1_PP2` - Two production pilot groups
- `I1_I2_PP1` - Two internal groups plus one pilot group
- `EMP2_I2_PP2` - Employee, internal, and pilot populations
- `general_population_ewan` - General population with sub-type suffixes

### Detection

Combined penetrations are identified using `is_combined_penetration()` from `penetration_utils.py`:

```python
from shared.ATA.orchestration.penetration_utils import is_combined_penetration

is_combined_penetration("PP1_PP2")  # True
is_combined_penetration("I1")       # False
is_combined_penetration("25")       # False (numeric, normalizes to general_population)
```

### Component Splitting

Components are extracted using `split_penetration()`:

```python
from shared.ATA.orchestration.penetration_utils import split_penetration

components = split_penetration("PP1_PP2_I1_I2")
# Result: ["PP1", "PP2", "I1", "I2"]

components = split_penetration("I1")
# Result: ["I1"]  # Single component
```

---

## Aggregation Strategy

### Mathematical Rules

When aggregating metrics from multiple penetration components:

| Metric Type | Aggregation Method | Formula |
|------------|-------------------|---------|
| Device Counts | **SUM** | `total = sum(component_counts)` |
| Percentages | **AVERAGE** | `avg = sum(component_percentages) / num_components` |

### Rationale

**Why SUM device counts?**
- Each component represents a distinct device population
- Devices in PP1 and PP2 are different physical devices
- Total affected devices = sum of all component-specific affected devices

**Why AVERAGE percentages?**
- Each component group has its own baseline population
- Direct summation of percentages is statistically invalid
- Averaging preserves the rate behavior across component groups
- Prevents double-counting and maintains statistical validity

### Example Calculation

```
Component Data:
┌───────────┬─────────────────┬──────────────────┐
│ Component │ Device Reported │ Metrics Average  │
├───────────┼─────────────────┼──────────────────┤
│ PP1       │ 50              │ 5.0%             │
│ PP2       │ 100             │ 10.0%            │
│ I1        │ 30              │ 3.0%             │
└───────────┴─────────────────┴──────────────────┘

Aggregated Result:
- device_reported = 50 + 100 + 30 = 180 (SUMMED)
- metrics_average = (5.0 + 10.0 + 3.0) / 3 = 6.0% (AVERAGED)
- _component_groups = ["I1", "PP1", "PP2"] (sorted)
- _component_hits = 3
```

---

## Implementation Architecture

### Key Components

The combined penetration aggregation system consists of three main modules:

#### 1. **penetration_utils.py**
- Low-level penetration parsing and normalization
- Sub-type handling and suffix management
- Filter building and component extraction

#### 2. **penetration_orchestrator.py**
- High-level workflow coordination
- `PenetrationContext` dataclass for state management
- `PenetrationOrchestrator` class for component iteration

#### 3. **penetration_aggregator.py**
- Core aggregation logic
- Two aggregation functions: DataFrame and Document-based
- Hierarchical aggregation support

### Data Flow

```
VTC Entry with Combined Penetration ("PP1_PP2_I1")
    ↓
penetration_orchestrator.prepare_penetration_context()
    ↓
Splits into components: ["PP1", "PP2", "I1"]
    ↓
penetration_orchestrator.iterate_penetration_components()
    ↓
Fetches data for each component independently
    ↓
Returns List[DataFrame] or List[Dict]
    ↓
penetration_aggregator.aggregate_penetration_metrics()
  OR
penetration_aggregator.aggregate_penetration_results()
    ↓
Aggregated Result with summed counts and averaged percentages
```

---

## Metric Classification

### Sum Metrics

These metrics are **SUMMED** across all contributing components:

```python
SUM_METRIC_KEYS = {
    "device_reported",      # Primary device count field
    "total_reported",
    "metrics_sum",
    "total_device_count",
    "count",
    "reported_count",
    "device_count",
}
```

**Usage**: Represents absolute counts of devices or events.

### Average Metrics

These metrics are **AVERAGED** across contributing component groups:

```python
AVG_METRIC_KEYS = {
    "metrics_average",      # Primary percentage field
    "metrics_percentage",
    "percentage",
    "affected_percentage",
}
```

**Usage**: Represents rates, percentages, or proportions.

### Other Metrics

Metrics not in either category are preserved from the first component's template without aggregation.

---

## DataFrame Aggregation

### Function Signature

```python
def aggregate_penetration_metrics(
    component_dataframes: List[pd.DataFrame],
    vtc_total_devices: int,
    marker_col: str = None,
    feature_name: str = None,
) -> pd.DataFrame
```

### Parameters

- **component_dataframes**: List of DataFrames, one per penetration component
- **vtc_total_devices**: Total device count from VTC (for context, not recalculation)
- **marker_col**: Column identifying unique metrics (auto-detected if None)
- **feature_name**: Feature name for logging context

### Auto-Detection

The function automatically detects:

1. **Marker Column**: Tries `metric_path`, `parameter`, `marker`, `code` in order
2. **Count Column**: Tries `device_reported`, `count`, `reported_count`, `device_count`
3. **Temporal Columns**: `metrics_date`, `insert_day`, `metrics_day`
4. **Version Columns**: `version`, `all_fields`, `attributes.imageName`

### Grouping Strategy

Data is grouped by:
- Marker column (error code, metric path, etc.)
- Temporal columns (to preserve daily granularity)
- Version columns (to keep base/compare data separate)

This ensures that base version data and compare version data remain distinct during aggregation.

### Output Format

```python
# Input: 3 component DataFrames
# Output: Single aggregated DataFrame with:
result_df = pd.DataFrame({
    'marker': ['ERROR_1', 'ERROR_2'],
    'device_reported': [180, 75],              # SUMMED
    'metrics_average': [6.0, 4.5],             # AVERAGED
    '_component_hits': [3, 3],                 # Number of contributing components
    '_component_groups': [['I1','PP1','PP2'], ['I1','PP1','PP2']],
    '_is_aggregated': [True, True],
    '_component_count': [3, 3],
    'xconf_group': ['I1_PP1_PP2', 'I1_PP1_PP2']
})
```

---

## Document Aggregation

### Function Signature

```python
def aggregate_penetration_results(
    results: List[Dict[str, Any]],
    *,
    feature_name: Optional[str] = None,
    vtc_total_devices: Optional[int] = None,
) -> Dict[str, Dict[str, Any]]
```

### Parameters

- **results**: List of daily_metrics documents, one per penetration component
- **feature_name**: Feature name for logging
- **vtc_total_devices**: Total devices (for API parity, not used in aggregation)

### Input Structure

```python
results = [
    {
        "xconf_group": "PP1",
        "parameters": {
            "ERROR_CODE_1": {
                "metrics": {
                    "device_reported": 50,
                    "metrics_average": 5.0
                }
            },
            "ERROR_CODE_2": {
                "metrics": {
                    "device_reported": 30,
                    "metrics_average": 3.0
                }
            }
        }
    },
    {
        "xconf_group": "PP2",
        "parameters": {
            "ERROR_CODE_1": {
                "metrics": {
                    "device_reported": 100,
                    "metrics_average": 10.0
                }
            }
        }
    }
]
```

### Output Structure

```python
aggregated = {
    "ERROR_CODE_1": {
        "metrics": {
            "device_reported": 150,              # SUMMED: 50 + 100
            "metrics_average": 7.5,              # AVERAGED: (5.0 + 10.0) / 2
            "_component_groups": ["PP1", "PP2"],
            "_component_hits": 2
        }
    },
    "ERROR_CODE_2": {
        "metrics": {
            "device_reported": 30,               # Only PP1 had this error
            "metrics_average": 3.0,
            "_component_groups": ["PP1"],
            "_component_hits": 1
        }
    }
}
```

---

## Hierarchical Aggregation

### Multi-Level Support

The aggregation system supports up to 5 levels of nested hierarchy:

```python
LEVEL_KEYS = [
    "levelone",
    "leveltwo",
    "levelthree",
    "levelfour",
    "levelfive"
]
```

### Recursive Processing

Each hierarchical level is aggregated independently using the same sum/average logic:

```python
# Example hierarchical structure
{
    "ERROR_X": {
        "metrics": {"device_reported": 180, "metrics_average": 6.0},
        "levelone": [
            {
                "parameter": "SEVERITY_HIGH",
                "metrics": {"device_reported": 100, "metrics_average": 5.5},
                "leveltwo": [
                    {
                        "parameter": "REGION_WEST",
                        "metrics": {"device_reported": 60, "metrics_average": 6.0}
                    }
                ]
            }
        ]
    }
}
```

### Key Extraction

The system identifies nested entries using these fields (in order):
1. `parameter`
2. `metric_path`
3. `marker`
4. `code`
5. `id`

---

## Component Tracking

### Metadata Fields

Every aggregated result includes tracking metadata:

| Field | Type | Description |
|-------|------|-------------|
| `_component_groups` | List[str] | Sorted list of component identifiers that contributed |
| `_component_hits` | int | Number of components that provided data |
| `_is_aggregated` | bool | Flag indicating this is an aggregated result |
| `_component_count` | int | Total number of component records aggregated |

### Example Tracking

```python
# Three components contributed to ERROR_X:
{
    "ERROR_X": {
        "metrics": {
            "device_reported": 180,
            "metrics_average": 6.0,
            "_component_groups": ["I1", "PP1", "PP2"],  # Alphabetically sorted
            "_component_hits": 3
        },
        "_is_aggregated": True,
        "_component_count": 3
    }
}
```

### Component Identification

Components are identified by:
1. `xconf_group` field (if present)
2. `attributes.penetration` field (fallback)
3. `component_{index}` (auto-generated fallback)

---

## Special Cases and Exceptions

### ⚠️ IMPORTANT: Percentage Recalculation Exceptions

**CRITICAL**: Two features calculate percentages differently and are **excluded** from the standard averaging approach:

#### 1. **all_issues_error_compare**

This feature recalculates percentages using direct division:

```python
# Standard approach (all other features):
metrics_average = (comp1_pct + comp2_pct + comp3_pct) / 3

# all_issues_error_compare approach:
total_affected = sum(all_component_device_counts)
total_population = vtc_total_devices
metrics_average = (total_affected / total_population) * 100
```

**Reason**: This feature requires population-level percentage calculation for accurate issue comparison across the entire deployment base.

#### 2. **unscheduled_reboots**

This feature also uses direct percentage recalculation:

```python
# Recalculates based on summed counts
recalculated_percentage = (summed_device_reported / vtc_total_devices) * 100
```

**Reason**: Reboot analysis requires exact population-level percentages for accurate threshold comparisons.

### Implementation Location

The recalculation logic for these features is implemented in their respective calculators:
- `shared/ATA/business_logic/all_issues_error_compare/metrics_calculator.py`
- `shared/ATA/business_logic/unscheduled_reboots/metrics_calculator.py`

### All Other Features

**All other features** (crashes, app_errors, performance_metrics, cpu_info_video, subprocess, tune_latency_time, tune_metrics_success_rate, post_tune_success_rate, xfinitywifi_tonnage, speed_test, storm_ready, reflex, cir, web_config, relay, pod_offline, aamp_error, etc.) use the standard **AVERAGE** approach for percentages.

### Empty Components

If a component returns no data:
- It is skipped in aggregation
- `_component_hits` reflects only components that provided data
- `_component_groups` lists only contributing components

### Single Component

If only one component provides data:
- Aggregation still runs (for consistency)
- `_component_hits` = 1
- Values remain unchanged but tracking metadata is added

### Missing Metrics

If a metric exists in some components but not others:
- **Sum metrics**: Missing values treated as 0
- **Average metrics**: Only non-null values contribute to average
- Partial data is still aggregated

---

## Code Examples

### Example 1: Basic DataFrame Aggregation

```python
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
import pandas as pd

# Component data
pp1_df = pd.DataFrame({
    'error_code': ['ERR_1', 'ERR_2'],
    'device_reported': [50, 30],
    'metrics_average': [5.0, 3.0],
    'xconf_group': ['PP1', 'PP1']
})

pp2_df = pd.DataFrame({
    'error_code': ['ERR_1', 'ERR_2'],
    'device_reported': [100, 20],
    'metrics_average': [10.0, 2.0],
    'xconf_group': ['PP2', 'PP2']
})

# Aggregate
result = aggregate_penetration_metrics(
    component_dataframes=[pp1_df, pp2_df],
    vtc_total_devices=10000,
    marker_col='error_code',
    feature_name='crashes'
)

# Result:
# error_code  device_reported  metrics_average  _component_hits
# ERR_1       150              7.5              2
# ERR_2       50               2.5              2
```

### Example 2: Document-Based Aggregation

```python
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_results

results = [
    {
        "xconf_group": "I1",
        "parameters": {
            "CRASH_X": {
                "metrics": {
                    "device_reported": 25,
                    "metrics_average": 2.5
                }
            }
        }
    },
    {
        "xconf_group": "PP1",
        "parameters": {
            "CRASH_X": {
                "metrics": {
                    "device_reported": 75,
                    "metrics_average": 7.5
                }
            }
        }
    }
]

aggregated = aggregate_penetration_results(
    results=results,
    feature_name="crashes"
)

# Result:
# {
#     "CRASH_X": {
#         "metrics": {
#             "device_reported": 100,  # 25 + 75
#             "metrics_average": 5.0,   # (2.5 + 7.5) / 2
#             "_component_groups": ["I1", "PP1"],
#             "_component_hits": 2
#         }
#     }
# }
```

### Example 3: Using PenetrationOrchestrator

```python
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator

orchestrator = PenetrationOrchestrator(logger)

# Prepare context
context = orchestrator.prepare_penetration_context(
    vtc_entry={
        "base_penetration": "PP1_PP2_I1",
        "current_penetration": "PP1_PP2_I1"
    }
)

# Check if combined
if context.is_base_combined:
    # Iterate through components
    component_results = orchestrator.iterate_penetration_components(
        components=context.base_components,  # ["PP1", "PP2", "I1"]
        sub_type=context.sub_type_name,
        fetch_callback=data_fetcher.fetch_daily_metrics,
        run_id="run_123",
        vtc_id="vtc_456",
        context="base"
    )

    # Aggregate
    aggregated = aggregate_penetration_metrics(
        component_dataframes=component_results,
        vtc_total_devices=10000,
        feature_name="crashes"
    )
```

---

## Best Practices

### 1. Always Use Orchestrator for Combined Penetrations

```python
# ✅ GOOD: Use PenetrationOrchestrator
context = orchestrator.prepare_penetration_context(vtc_entry)
if context.is_base_combined:
    component_results = orchestrator.iterate_penetration_components(...)

# ❌ BAD: Manual splitting and iteration
components = vtc_entry['base_penetration'].split('_')
for comp in components:
    fetch_data(comp)  # Misses sub-type handling, normalization, etc.
```

### 2. Preserve Component Tracking Metadata

```python
# Always include tracking fields in your output
result = {
    "metrics": {...},
    "_component_groups": sorted(contributing_components),
    "_component_hits": len(contributing_components),
    "_is_aggregated": True
}
```

### 3. Use Feature-Specific Logging

```python
feature_log = f"[{feature_name}] " if feature_name else ""
logger.info(f"{feature_log}Aggregating {len(components)} components")
```

### 4. Validate Input Data

```python
from shared.ATA.orchestration.penetration_aggregator import validate_aggregation_input

if not validate_aggregation_input(results):
    logger.error("Invalid aggregation input")
    return {}
```

### 5. Handle Empty Results Gracefully

```python
component_results = [df for df in component_results if df is not None and not df.empty]
if not component_results:
    logger.warning("No component data available for aggregation")
    return pd.DataFrame()
```

### 6. Maintain Temporal and Version Separation

```python
# DataFrame aggregation automatically groups by:
# - marker_col (error code, metric path)
# - temporal columns (metrics_date, insert_day)
# - version columns (version, all_fields)
# This prevents mixing base and compare data
```

### 7. Document Exceptions to Standard Rules

```python
# If your feature uses recalculated percentages (like all_issues_error_compare):
# 1. Document it in the feature's README
# 2. Implement in metrics_calculator.py, not in aggregator
# 3. Add logging to indicate non-standard calculation
logger.info(f"[{feature_name}] Using direct percentage recalculation for combined penetration")
```

---

## Performance Considerations

### Memory Efficiency

- Component DataFrames are concatenated once, not copied repeatedly
- Groupby operations use pandas compiled C code
- No Python loops for metric calculation (vectorized operations only)

### Query Optimization

- Each component fetched in parallel where possible
- Bulk fetching reduces database round-trips
- In-memory aggregation eliminates additional queries

### Lambda Timeout Prevention

- Early exit if no component data available
- Bulk pre-fetch of all VTC entries
- Parallel component processing via ThreadPoolExecutor
- Efficient vectorized aggregation (no iterrows)

---

## Troubleshooting

### Issue: Aggregated Counts Don't Match Expected

**Cause**: Components may have overlapping or missing data.

**Solution**: Check `_component_groups` and `_component_hits` to see which components contributed.

### Issue: Percentages Seem Wrong

**Cause 1**: Feature uses recalculated percentages (all_issues_error_compare, unscheduled_reboots).
**Solution**: Verify if feature is in the exception list.

**Cause 2**: Missing data in some components.
**Solution**: Verify all components have percentage fields populated.

### Issue: Base and Compare Data Mixed

**Cause**: Grouping columns not including version identifiers.

**Solution**: Ensure version columns are detected and used in groupby operations.

### Issue: Hierarchical Levels Not Aggregated

**Cause**: Recursive aggregation not traversing all levels.

**Solution**: Verify LEVEL_KEYS are present in data structure and `_accumulate_entry` is called recursively.

---

## Related Documentation

- **Penetration Sub-Types**: See `CLAUDE.md` section on "Penetration Sub-Types (Strict Suffix Mode)"
- **Performance Requirements**: See `CLAUDE.md` section on "MANDATORY Performance Requirements"
- **Pipeline Configuration**: `shared/ATA/configuration/pipelines/README.md`
- **Orchestration Patterns**: `shared/ATA/orchestration/README.md`
- **Test Framework**: `tests/unit/test_penetration_phase2_filters.py`

---

## Appendix: Feature Coverage

### Features Using Standard Aggregation (Averaged Percentages)

- crashes
- app_errors
- performance_metrics
- cpu_info_video
- subprocess
- tune_latency_time
- tune_metrics_success_rate
- post_tune_success_rate
- xfinitywifi_tonnage
- speed_test
- storm_ready
- reflex
- cir
- web_config
- relay
- pod_offline
- aamp_error

### Features Using Recalculated Percentages (EXCEPTIONS)

- **all_issues_error_compare** - Direct percentage recalculation from summed counts
- **unscheduled_reboots** - Direct percentage recalculation from summed counts

---

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 1.0 | 2025-01-XX | Initial documentation |

---

**Maintained by**: ATA Engineering Team
**Last Updated**: 2025-01-XX
**Related Skills**: `/ata-penetration-analyzer`, `/ata-performance-auditor`
