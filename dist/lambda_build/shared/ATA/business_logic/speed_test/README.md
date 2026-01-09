# Speed Test Feature - Comprehensive Documentation

## Overview

The **speed_test** feature is a sophisticated hierarchical analysis system that evaluates network speed test performance across multiple dimensions. It achieves **full functional parity with web_config** while implementing SQL-based decision logic specific to speed test performance metrics.

This feature processes network performance telemetry data through a 4-level hierarchical structure, applying statistical analysis and performance-based decision rules to support deployment Go/No-Go decisions.

---

## 🏗️ Architecture Components

### 1. Pipeline Configuration (`speed_test.json`)

Located at: `shared/ATA/configuration/pipelines/speed_test.json`

**Key Configuration Features:**

#### Decision Modes
```json
{
  "decision_modes": {
    "pre": {
      "algorithm": "simplified",
      "affected_device_count_window": 60,
      "statistical_analysis_window": 15
    },
    "post": {
      "algorithm": "3sigma",
      "affected_device_count_window": 1,
      "statistical_analysis_window": 15
    }
  }
}
```

- **Pre-release Mode**: 60-day averaging for base version, simplified decision algorithm
- **Post-release Mode**: 1-day affected count, 15-day statistical window, 3-sigma analysis

#### Hierarchical Settings
```json
{
  "hierarchical_settings": {
    "enabled": true,
    "max_depth": 4,
    "path_separator": "/",
    "aggregation_mode": "conservative",
    "preserve_structure": true
  }
}
```

#### Performance Parameters
```json
{
  "parameters": {
    "high_range_threshold": 20.0,
    "low_range_threshold": -20.0,
    "performance_range_categories": {
      "low_middle_ranges": ["less than 20%", "between 20%-90%"],
      "high_ranges": ["90%+"]
    }
  }
}
```

---

### 2. Workflow Coordinator (`SpeedTestWorkflowCoordinator`)

**File**: `shared/ATA/orchestration/speed_test_workflow_coordinator.py`

**Purpose**: Orchestrates the entire speed_test analysis pipeline with data integrity safeguards.

#### Key Responsibilities

**Data Fetching Strategy:**
- **Separated Base/Compare Fetching**: Fetches base and compare version data separately to prevent contamination
- **xconf_group Filtering**: Filters data by normalized penetration groups (e.g., `general_population`, `market_trials`)
- **Version-Specific Date Resolution**: Uses `VersionDateResolver` to determine correct date ranges for each version
- **Bulk Data Optimization**: Supports bulk fetching for multiple VTC entries to reduce database queries (N+1 problem prevention)

**Penetration Handling:**
```python
# Examples of penetration normalization:
base_penetration = "LKG" → normalized to "general_population"
base_penetration = "25" → normalized to "general_population" (numeric)
current_penetration = "I1_I2" → split and normalized to ["i1", "i2"]
current_penetration = "MarketTrials" → normalized to "market_trials"
```

**Gate Wise Override Support:**
```python
# Gate Wise comparison can override base_penetration
comparison_type = "Gate Wise Comparison"
base_penetration = "LKG" (normalizes to general_population)
current_penetration = "I2" (specific gate)
→ Effective base_penetration = "I2" (override applied)
```

#### Pipeline Execution Flow

```
1. Extract VTC entry details
   ├── Versions (base_version, compare_version)
   ├── Dates (compare_date, base_version_date, compare_version_date)
   ├── Penetrations (base_penetration, current_penetration)
   └── Release type (pre/post)

2. Resolve version-specific dates
   └── Uses VersionDateResolver for accurate temporal analysis

3. Fetch/filter base and compare data separately
   ├── Base: 60-day or 15-day window (based on release_type)
   ├── Compare: 1-day or 15-day window
   └── Filter by xconf_group (normalized penetrations)

4. Call metrics_calculator.calculate_metrics()
   └── Pass separated base_raw_data and compare_raw_data

5. Call decision_engine.make_decision()
   └── Apply performance range-based rules

6. Apply hierarchical reconstruction
   └── Transform flat parameters to nested hierarchy

7. Format as ATA result document
   ├── Apply xconf_group (from base_penetration)
   ├── Add attributes (versions, dates, counts)
   └── Store in automated_threshold_analysis collection
```

---

### 3. Metrics Calculator (`SpeedTestMetricsCalculator`)

**File**: `shared/ATA/business_logic/speed_test/metrics_calculator.py`

**Purpose**: Calculates performance metrics with statistical analysis and data integrity safeguards.

#### Input Data Structure (from daily_metrics)

```json
{
  "all_fields": "SCXI11BEI_037.025.00.8.1p25s1_PROD_sdy_XOE",
  "xconf_group": "general_population",
  "metrics_date": "2025-10-05",
  "levelone": {
    "parameter": "Download",
    "leveltwo": {
      "parameter": "2 Gbps",
      "levelthree": {
        "parameter": "ipv4_download E6K",
        "levelfour": {
          "parameter": "90%+",
          "metrics": {
            "metrics_average": 85.3,
            "total_reported": 1234
          }
        }
      }
    }
  }
}
```

#### Processing Pipeline

**Step 0: Version-Date Filtering (2025-10 update)**
- All base/compare datasets are filtered using the version-specific dates resolved from the VTC (`base_version_date`, `compare_version_date`).
- **Post-release (default):** counts and percentages are taken strictly from the resolved single day.
- **Pre-release base:** uses the configured averaging window (e.g., 60 days) for counts/percentages, while compare remains single-day; this mirrors the crashes feature behaviour.
- Daily metrics rows carry their `metrics_date`, which is preserved during flattening to ensure precise day selection even after hierarchical processing.

**Step 1: Data Separation**
```python
# Mark each record with source identifier
item['_data_source'] = 'base'  # or 'compare'
item['_batch_id'] = 'abc123'   # unique batch identifier
```

**Purpose**: Prevents data contamination between base and compare versions throughout processing.

**Step 2: Hierarchical Flattening**

Transforms nested 4-level structure into flat records for analysis:

```python
# Flattened record example:
{
  "proto_type": "Download",           # Level 1
  "speed_tier": "2 Gbps",             # Level 2
  "marker": "ipv4_download E6K",      # Level 3 (protocol-cmts)
  "performance_range": "90%+",        # Level 4
  "metrics_average": 85.3,
  "total_reported": 1234,
  "_data_source": "base"
}
```

**Step 3: Percentage Calculation** (Fixed 2025-09-26)

**Priority Order for Percentage Values:**

```python
# Priority 1: Use metrics_average from daily_metrics (MOST ACCURATE)
base_percentage = daily_metrics_record['metrics']['metrics_average']

# Priority 2: Calculate from total_reported if available
if 'total_reported' in record:
    base_percentage = (total_reported / base_total_device_count) * 100

# Priority 3: Use VTC total counts (WITH WARNING)
base_percentage = (vtc_affected_count / vtc_total_count) * 100
# ⚠️ Logs warning: "Using VTC totals as fallback"
```

**Issue Fixed**: Previously used VTC totals directly, causing inflated percentages (2000%+). Now prioritizes daily_metrics values.

**Step 4: Statistical Analysis**

```python
# Calculate moving averages over statistical window (15 days default)
base_moving_average = mean(base_percentages_last_15_days)
base_standard_deviation = std(base_percentages_last_15_days)

# Compute differences
percentage_diff = compare_percentage - base_percentage
```

**Step 5: Output Format**

```python
{
  "status": "success",
  "flat_parameters": [
    {
      "marker": "ipv4_download E6K",
      "proto_type": "Download",
      "speed_tier": "2 Gbps",
      "performance_range": "90%+",

      # Metrics
      "base_percentage": 85.3,
      "compare_percentage": 83.1,
      "base_device_count": 1234,
      "compare_device_count": 1256,

      # Statistics
      "base_moving_average": 84.7,
      "base_standard_deviation": 2.1,
      "percentage_diff": -2.2,

      # Decision (added by decision engine)
      "decision": "Go"
    }
  ]
}
```

---

### 4. Decision Engine (`SpeedTestDecisionEngine`)

**File**: `shared/ATA/business_logic/speed_test/decision_engine.py`

**Purpose**: Applies Go/No-Go decision rules based on performance ranges, matching production SQL logic.

#### Performance Range Categories

```
1. "less than 20%" - Low performance (BAD)
2. "between 20%-90%" - Middle performance (BAD)
3. "90%+" - High performance (GOOD)
```

#### Decision Rules (Exact SQL Match)

**Rule 1: Low and Middle Performance Ranges**
```python
# Applies to: "less than 20%" AND "between 20%-90%"
if percentage_diff > 20:
    decision = "No Go"  # Too many devices with poor/medium performance
else:
    decision = "Go"
```

**Rule 2: High Performance Range (90%+)**
```python
# Inverse logic for high performers
if percentage_diff > -20:
    decision = "Go"
else:
    decision = "No Go"  # Lost too many high performers (decrease > 20%)
```

**Rule 3: Unknown Markers**
```python
# Safety net for unexpected data
decision = "Requires Investigation"
```

#### Overall Decision Aggregation (Conservative)

```python
# Priority order (most restrictive wins):
if any marker has "No Go":
    overall_decision = "No Go"
elif any marker has "Requires Investigation":
    overall_decision = "Requires Investigation"
else:
    overall_decision = "Go"
```

**Example Scenario:**
```
Marker 1: "ipv4_download E6K 90%+" → Go
Marker 2: "ipv6_upload VCMTS between 20%-90%" → No Go
Marker 3: "ipv4_download CBR less than 20%" → Go

Overall Decision: No Go (due to Marker 2)
```

**Issue Fixed (2025-09-26)**: Decision engine was checking `marker` field instead of `performance_range` field, causing all decisions to show "Requires Investigation".

---

### 5. Hierarchical Reconstructor (`SpeedTestHierarchicalReconstructor`)

**File**: `shared/ATA/business_logic/speed_test/hierarchical_reconstructor.py`

**Purpose**: Transforms flat analysis results back into 4-level nested hierarchy for ATA result storage.

#### Output Hierarchy Structure

```
Level 0 (Root): Download / Upload
  ├── metrics (aggregated from all children)
  ├── parameter: "Download" or "Upload"
  │
  ├── levelone: Speed Tiers
  │     ├── metrics (aggregated from tier data)
  │     ├── parameter: "2 Gbps", "500 Mbps", etc.
  │     │
  │     ├── leveltwo: Protocol-CMTS Combinations
  │     │     ├── metrics (aggregated from marker data)
  │     │     ├── parameter: "ipv4_download E6K", "ipv6_upload VCMTS"
  │     │     │
  │     │     ├── levelthree: Performance Ranges
  │     │     │     ├── metrics (leaf-level actual values)
  │     │     │     └── parameter: "90%+", "between 20%-90%", "less than 20%"
```

#### Metrics Aggregation Strategy

**Device Counts** (All Levels):
```python
# Simple summation across all children
total_base_count = sum(child['base_device_count'] for child in children)
total_compare_count = sum(child['compare_device_count'] for child in children)
```

**Percentages** (Prioritized Selection - Fixed 2025-09-26):

```python
# Priority-based selection (not averaging):
if '90%+' data exists:
    use_percentage_from_90_plus_range
elif 'between 20%-90%' data exists:
    use_percentage_from_middle_range
elif 'less than 20%' data exists:
    use_percentage_from_low_range
else:
    average_all_available_percentages  # Fallback only
```

**Issue Fixed**: Level two was averaging all performance ranges, producing non-representative metrics. Now uses 90%+ range percentages for more accurate representation.

**Decision Aggregation**:
```python
# Conservative approach (same as overall aggregation)
if any child is "No Go":
    parent_decision = "No Go"
elif any child is "Requires Investigation":
    parent_decision = "Requires Investigation"
else:
    parent_decision = "Go"
```

#### Example Output

```json
{
  "Download": {
    "parameter": "Download",
    "metrics": {
      "base_device_count": 5000,
      "compare_device_count": 5100,
      "base_percentage": 85.2,
      "compare_percentage": 83.5,
      "decision": "Go"
    },
    "levelone": [
      {
        "parameter": "2 Gbps",
        "metrics": { "..." },
        "leveltwo": [
          {
            "parameter": "ipv4_download E6K",
            "metrics": { "..." },
            "levelthree": [
              {
                "parameter": "90%+",
                "metrics": {
                  "base_percentage": 87.3,
                  "compare_percentage": 85.1,
                  "percentage_diff": -2.2,
                  "decision": "Go"
                }
              }
            ]
          }
        ]
      }
    ]
  }
}
```

---

## 🔄 Complete Data Flow Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│ 1. VTC Entry Input                                              │
│    - base_version, compare_version, compare_date                │
│    - base_penetration, current_penetration, comparison_type     │
│    - release_type (pre/post)                                    │
└────────────────────────┬────────────────────────────────────────┘
                         ↓
┌─────────────────────────────────────────────────────────────────┐
│ 2. SpeedTestWorkflowCoordinator                                 │
│    ├── Resolve dates (VersionDateResolver)                      │
│    ├── Normalize penetrations (penetration_utils)               │
│    ├── Apply Gate Wise override if needed                       │
│    ├── Fetch base data (60-day or 15-day window)                │
│    └── Fetch compare data (1-day or 15-day window)              │
└────────────────────────┬────────────────────────────────────────┘
                         ↓
┌─────────────────────────────────────────────────────────────────┐
│ 3. SpeedTestMetricsCalculator                                   │
│    ├── Tag data sources (_data_source: 'base'/'compare')        │
│    ├── Flatten 4-level hierarchy → flat records                 │
│    ├── Calculate percentages (daily_metrics priority)           │
│    ├── Compute statistics (moving avg, std dev)                 │
│    └── Output: flat_parameters list                             │
└────────────────────────┬────────────────────────────────────────┘
                         ↓
┌─────────────────────────────────────────────────────────────────┐
│ 4. SpeedTestDecisionEngine                                      │
│    ├── Iterate through each flat parameter                      │
│    ├── Check performance_range field                            │
│    ├── Apply range-specific decision rules:                     │
│    │   • Low/Middle: diff > 20 → No Go                          │
│    │   • High (90%+): diff > -20 → Go                           │
│    ├── Assign Go/No Go/Requires Investigation                   │
│    └── Aggregate overall decision (conservative)                │
└────────────────────────┬────────────────────────────────────────┘
                         ↓
┌─────────────────────────────────────────────────────────────────┐
│ 5. SpeedTestHierarchicalReconstructor                           │
│    ├── Group by proto_type (Download/Upload)                    │
│    ├── Group by speed_tier (levelone)                           │
│    ├── Group by marker/protocol-cmts (leveltwo)                 │
│    ├── Group by performance_range (levelthree)                  │
│    ├── Aggregate metrics at each level (prioritized)            │
│    └── Output: nested 4-level hierarchy                         │
└────────────────────────┬────────────────────────────────────────┘
                         ↓
┌─────────────────────────────────────────────────────────────────┐
│ 6. Format as ATA Result Document                                │
│    ├── Apply xconf_group (from base_penetration)                │
│    ├── Add attributes (versions, dates, counts)                 │
│    ├── Attach decision and parameters                           │
│    ├── Add metadata (timestamps, feature name)                  │
│    └── Store in automated_threshold_analysis collection         │
└─────────────────────────────────────────────────────────────────┘
```

---

## 🐛 Recent Fixes and Issues (2025-09-26)

### Issue 1: Inflated Percentages (2000%+)

**Symptoms:**
- Percentages showing 2000%+ in results
- Impossible values in base_percentage and compare_percentage

**Root Cause:**
- Metrics calculator was using VTC total device counts instead of daily_metrics values
- VTC counts are often cumulative or aggregated differently, causing miscalculation

**Fix Applied:**
```python
# OLD (Incorrect):
base_percentage = (vtc_affected_count / vtc_total_count) * 100

# NEW (Correct):
# Priority 1: Use daily_metrics metrics_average
base_percentage = daily_metrics_record['metrics']['metrics_average']

# Priority 2: Calculate from total_reported
base_percentage = (total_reported / total_device_count) * 100

# Priority 3: VTC totals (with warning)
base_percentage = (vtc_count / vtc_total) * 100  # Logs warning
```

**Location**: `metrics_calculator.py` percentage calculation logic

---

### Issue 2: All Decisions Showing "Requires Investigation"

**Symptoms:**
- Every marker decision = "Requires Investigation"
- No Go/No Go decisions being generated

**Root Cause:**
- Decision engine was checking `marker` field to determine performance range
- Should check `performance_range` field instead
- Since `marker` contains protocol-cmts (e.g., "ipv4_download E6K"), it never matched the performance range categories

**Fix Applied:**
```python
# OLD (Incorrect):
performance_range = param.get('marker', '')  # Wrong field!

# NEW (Correct):
performance_range = param.get('performance_range', '')  # Correct field

# Then apply rules:
if performance_range in ['less than 20%', 'between 20%-90%']:
    # Low/middle logic
elif performance_range == '90%+':
    # High performance logic
```

**Location**: `decision_engine.py:174` (approximately)

---

### Issue 3: Level Two Non-Representative Percentages

**Symptoms:**
- Level two (protocol-cmts) metrics showing averaged percentages
- Not representative of actual performance (e.g., averaging 10%, 50%, and 90% = 50%)

**Root Cause:**
- Hierarchical reconstructor was averaging ALL performance range percentages at level two
- This produces misleading metrics (averaging poor and excellent performance)

**Fix Applied:**
```python
# OLD (Incorrect):
base_percentage = average([low_perf, middle_perf, high_perf])

# NEW (Correct - Prioritized Selection):
if '90%+' data exists:
    base_percentage = high_perf_base
elif 'between 20%-90%' data exists:
    base_percentage = middle_perf_base
elif 'less than 20%' data exists:
    base_percentage = low_perf_base
else:
    base_percentage = average(all_available)  # Fallback only
```

**Location**: `hierarchical_reconstructor.py` `_create_metrics_object()` method

---

## 📋 Configuration Reference

### Pipeline Configuration (`speed_test.json`)

```json
{
  "description": "Speed Test Analysis Pipeline",
  "decision_modes": {
    "pre": {
      "algorithm": "simplified",
      "affected_device_count_window": 60,
      "statistical_analysis_window": 15
    },
    "post": {
      "algorithm": "3sigma",
      "affected_device_count_window": 1,
      "statistical_analysis_window": 15
    },
    "default": {
      "algorithm": "simplified",
      "affected_device_count_window": 1,
      "statistical_analysis_window": 15
    }
  },
  "decision_mode_field": "release_type",
  "hierarchical_settings": {
    "enabled": true,
    "max_depth": 4,
    "path_separator": "/",
    "aggregation_mode": "conservative",
    "preserve_structure": true
  },
  "parameters": {
    "high_range_threshold": 20.0,
    "low_range_threshold": -20.0,
    "investigation_upper": 20.0,
    "investigation_lower": 0.0,
    "sigma_multiplier": 3.0,
    "min_device_count": 0,
    "performance_range_categories": {
      "low_middle_ranges": ["less than 20%", "between 20%-90%"],
      "high_ranges": ["90%+"]
    }
  }
}
```

### Feature-Specific Constants

**Performance Ranges** (3-tier system):
```python
['less than 20%', 'between 20%-90%', '90%+']
```

**Protocols**:
```python
['ipv4_download', 'ipv6_download', 'ipv4_upload', 'ipv6_upload']
```

**CMTS Types**:
```python
['E6K', 'VCMTS', 'CBR']
```

**Speed Tiers** (examples):
```python
['2 Gbps', '1 Gbps', '500 Mbps', '200 Mbps', '100 Mbps', '50 Mbps']
```

---

## 🧪 Testing

### Local Testing

```bash
# Set environment for local execution
export RUN_LOCAL=true
export ATA_COLLECTION_NAME=automated_threshold_analysis

# Optional: Enable debug logging
export ATA_LOG_LEVEL=DEBUG

# Run with test event
python -m src.app events/speed_test_event.json
```

### Scenario-Based Testing (Recommended)

```bash
# Run specific speed_test scenario
python test_framework/tests/run_scenario.py --scenario speed_test_test

# Run all speed_test scenarios
python test_framework/tests/run_all_scenarios.py --feature speed_test
```

### Hierarchical Testing (Advanced)

```bash
# Test hierarchical reconstruction logic
cd tests/speed_test_feature/
python3 test_specific_run_id_hierarchical.py

# Test with specific VTC entry
python3 test_specific_run_id_hierarchical.py --vtc_id 68e094fcfc11f318c86914a6
```

### Unit Testing

```bash
# Test metrics calculator
python -m pytest tests/speed_test_feature/test_metrics_calculator.py -v

# Test decision engine
python -m pytest tests/speed_test_feature/test_decision_engine.py -v

# Test hierarchical reconstructor
python -m pytest tests/speed_test_feature/test_hierarchical_reconstructor.py -v
```

---

## 📊 Key Architectural Patterns

### 1. Separation of Concerns
- **Coordinator**: Handles orchestration and data fetching
- **Metrics Calculator**: Handles mathematical calculations
- **Decision Engine**: Handles business rules
- **Hierarchical Reconstructor**: Handles data structure transformation

### 2. Data Integrity Protection
```python
# Source tagging prevents contamination
base_data = [{'_data_source': 'base', '_batch_id': 'abc123', ...}]
compare_data = [{'_data_source': 'compare', '_batch_id': 'xyz789', ...}]

# Can safely merge for processing without losing origin
all_data = base_data + compare_data
```

### 3. Penetration Awareness
- Full support for single penetrations (`LKG`, `MarketTrials`)
- Combined penetration splitting (`I1_I2` → `['i1', 'i2']`)
- Gate Wise comparison override support
- Automatic normalization to `xconf_group` values

### 4. Hierarchical Schema Transformation
```
Input:  levelone → leveltwo → levelthree → levelfour
           ↓          ↓           ↓            ↓
Process: Flatten → Calculate → Decide → Reconstruct
           ↓          ↓           ↓            ↓
Output: levelone → leveltwo → levelthree (nested hierarchy)
```

### 5. Conservative Decision Logic
```
Any "No Go" → Overall: "No Go"
Else if any "Requires Investigation" → Overall: "Requires Investigation"
Else → Overall: "Go"
```

### 6. Statistical Robustness
- 15-day moving averages for stability
- Standard deviation calculations for variance detection
- Configurable time windows based on release type
- Prevents reactivity to single-day anomalies

---

## 🗄️ Database Patterns

### Date Format Requirements

**VTC Collection** (String Format):
```python
query = {
    "base_version_date": "2025-07-21",      # STRING
    "compare_version_date": "2025-07-21",   # STRING
    "compare_date": "2025-07-21"            # STRING
}
```

**Daily Metrics Collection** (Datetime Format):
```python
query = {
    "metrics_date": datetime(2025, 7, 21)   # DATETIME OBJECT
}
```

### xconf_group Determination

**ALWAYS uses base_penetration from VTC:**
```python
{
  "base_penetration": "LKG",      # ← This determines xconf_group
  "current_penetration": "I2",    # ← NOT used for xconf_group
}
# Result: {"xconf_group": "general_population"}
```

**Gate Wise Override Exception:**
```python
{
  "comparison_type": "Gate Wise Comparison",
  "base_penetration": "LKG",          # Normalizes to general_population
  "current_penetration": "I2",        # Specific gate
}
# Result: base_penetration overridden to "I2"
# xconf_group = "i2"
```

### Query Optimization

**N+1 Prevention:**
```python
# BAD: Individual queries per version (N+1 problem)
for vtc_entry in vtc_entries:
    data = fetch_data(vtc_entry['base_version'])

# GOOD: Bulk fetch with version list
all_versions = [vtc['base_version'] for vtc in vtc_entries]
bulk_data = fetch_daily_metrics_bulk_enhanced(versions=all_versions)
```

---

## 🔗 Dependencies

### Internal Dependencies
```python
from shared.ATA.business_logic.base import BaseMetricsCalculator
from shared.ATA.business_logic.base import BaseDecisionEngine
from shared.ATA.ata_result_schema import ATAResultSchema
from shared.ATA.ata_result_schema import SchemaTransformer
from shared.ATA.orchestration.penetration_utils import (
    normalize_penetration,
    is_combined_penetration,
    split_penetration,
    normalize_penetration_components,
    resolve_xconf_group_from_vtc
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_results
```

### External Dependencies
```python
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import logging
```

---

## 📝 SQL Reference

The decision logic is derived from `rh_speedtest_ata.sql`, which defines:

### Performance Range Categorization
```sql
-- Low and middle performance (same logic)
CASE
  WHEN performance_range IN ('less than 20%', 'between 20%-90%')
    AND percentage_diff > 20 THEN 'No Go'
  WHEN performance_range IN ('less than 20%', 'between 20%-90%')
    THEN 'Go'
```

### High Performance Logic
```sql
-- High performance (inverse logic)
CASE
  WHEN performance_range = '90%+'
    AND percentage_diff <= -20 THEN 'No Go'
  WHEN performance_range = '90%+'
    THEN 'Go'
```

### Decision Aggregation
```sql
-- Conservative aggregation
CASE
  WHEN SUM(CASE WHEN decision = 'No Go' THEN 1 ELSE 0 END) > 0
    THEN 'No Go'
  WHEN SUM(CASE WHEN decision = 'Requires Investigation' THEN 1 ELSE 0 END) > 0
    THEN 'Requires Investigation'
  ELSE 'Go'
END as overall_decision
```

---

## 🎯 Parity Statement

This feature achieves **100% functional parity with web_config** while maintaining its own SQL-based decision logic. All architectural patterns, data handling methods, and orchestration flows match web_config implementation exactly:

✅ Separated base/compare data fetching
✅ xconf_group filtering and validation
✅ Version-specific date resolution
✅ Combined penetration support
✅ Hierarchical structure handling
✅ Statistical metrics calculation
✅ Conservative decision aggregation
✅ ATA schema integration

---

## 🚨 Important Notes

### Data Anomalies Handled

1. **Anomalous Level Ordering**: Source data sometimes has `levelone → levelthree → leveltwo` ordering. The reconstructor handles this automatically.

2. **Duplicate Entries**: HierarchyConsolidator merges duplicate entries at the same level during reconstruction.

3. **Missing Performance Ranges**: If a performance range has no data, it's gracefully skipped without errors.

4. **Empty Metrics**: All levels return valid metric objects even with no data (zeros and "Go" decision).

### Performance Considerations

- **Memory**: Speed test can process large datasets; recommend 2048MB Lambda memory
- **Execution Time**: Typically 30-60 seconds per VTC entry with full statistical analysis
- **Database Queries**: Bulk fetching reduces queries from ~1000 to ~2-3 per feature run

### Common Pitfalls

❌ **Don't** use VTC total counts for percentage calculations
✅ **Do** use daily_metrics `metrics_average` values

❌ **Don't** check `marker` field for performance ranges
✅ **Do** check `performance_range` field

❌ **Don't** average percentages across performance ranges
✅ **Do** use prioritized selection (90%+ first)

---

## 📞 Support and Debugging

### Common Issues

**Issue: No data returned**
- Check xconf_group filtering is correct
- Verify version exists in daily_metrics for the date range
- Confirm penetration normalization matches database values

**Issue: Incorrect decisions**
- Verify `performance_range` field exists in flat parameters
- Check decision thresholds in pipeline configuration
- Review logs for decision calculation details

**Issue: Hierarchy missing levels**
- Check that all required fields exist: proto_type, speed_tier, marker, performance_range
- Verify data isn't being filtered out during xconf_group filtering

### Debug Logging

```bash
export ATA_LOG_LEVEL=DEBUG
```

Look for these log patterns:
- `[SPEED_TEST_SEPARATED]` - Data separation info
- `[SPEED_TEST_HIERARCHY]` - Hierarchical reconstruction
- `[XCONF_GROUP_FIX]` - Penetration filtering
- `[GATE_WISE]` - Gate Wise override application

---

## 🔄 Version History

- **2025-09-26**: Fixed percentage calculation, decision field checking, and level two aggregation
- **2025-09**: Added Gate Wise override support, combined penetration handling
- **2025-08**: Implemented hierarchical reconstructor matching web_config format
- **2025-07**: Achieved full web_config parity with separated data fetching
- **2025-06**: Initial implementation with basic metrics calculation

---

This documentation is maintained as the **authoritative reference** for the speed_test feature architecture and implementation patterns.
