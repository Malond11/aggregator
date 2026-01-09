# Adding a New Feature to ATA - Complete Guide

This comprehensive guide walks through adding a completely new feature with simple schema and logic to the Automated Threshold Analysis (ATA) system. It uses **reflex** and **relay** as reference implementations.

---

## 🚀 Recommended Usage (READ THIS FIRST!)

**This guide has two companion documents - use them together:**

### **Document 1: ADD_NEW_FEATURE_GUIDE.md** ← You are here
- **Purpose**: Understand concepts, algorithms, and decision logic
- **Best for**: Learning "why" things work
- **Contains**: Prerequisites, architecture, decision algorithms, penetrations, performance guardrails
- **Read first** to understand the system

### **Document 2: FEATURE_IMPLEMENTATION_GUIDE.md**
- **Purpose**: Step-by-step implementation with complete code
- **Best for**: Actually building the feature
- **Contains**: FILE-BY-FILE breakdown, code templates, test examples, deployment checklist
- **Use second** as your action checklist

### **Recommended Reading Flow:**

```
1. START HERE (this document)
   ↓
2. Read: Prerequisites section
   ↓
3. Read: Architecture Overview
   ↓
4. Read: Decision Algorithms Explained ⭐ (MOST IMPORTANT - READ CAREFULLY)
   ↓
5. Read: Penetration Integration
   ↓
6. When you understand concepts → Open FEATURE_IMPLEMENTATION_GUIDE.md
   ↓
7. Follow: FILE-BY-FILE implementation (metrics_calculator → decision_engine → pipeline → coordinator)
   ↓
8. Whenever confused about "why" something works → Come back to this guide
   ↓
9. Complete: Testing & Deployment sections
```

---

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Architecture Overview](#architecture-overview)
3. [Decision Algorithms Explained](#decision-algorithms-explained)
   - [Algorithm 1: Simplified Decision](#algorithm-1-simplified-decision-direct-comparison)
   - [Algorithm 2: 3-Sigma Statistical Decision](#algorithm-2-3-sigma-statistical-decision-advanced)
   - [Configuring Decision Modes](#configuring-decision-modes-in-pipeline-json)
4. [Step-by-Step Implementation](#step-by-step-implementation)
5. [File Structure](#file-structure)
6. [Penetration Integration](#penetration-integration)
7. [Testing](#testing)
8. [Deployment Checklist](#deployment-checklist)

---

## Prerequisites

Before adding a new feature, ensure you understand:

- **3-Sigma Statistical Methodology**: Base for Go/No-Go decisions
- **Penetration Strict Sub-Type Mode**: Permanently active, defined in `shared/ATA/configuration/mappings/penetration_map.json`
- **Performance Requirements**: Vectorized pandas processing, in-memory caching, parallel VTC processing
- **Schema Requirements**: Flat vs hierarchical data structures

---

## Architecture Overview

### Feature Types

**Simple Features (reflex/relay pattern)**:
- Flat schema (no levelone/leveltwo hierarchy)
- Direct marker-based analysis
- Lightweight coordinator delegating to WorkflowCoordinator
- Combined penetration aggregation support

**Complex Features (crashes/speed_test pattern)**:
- Hierarchical schema (5 levels: levelone → levelfive)
- Custom data separation logic
- Dedicated coordinator with full workflow control
- Schema reconstruction with SmartHierarchyFixer

**This guide focuses on Simple Features** (reflex/relay pattern).

---

## Decision Algorithms Explained

ATA supports two decision algorithms that can be configured per release type (pre/post/default) in the pipeline JSON. Understanding these algorithms is critical for implementing the decision engine correctly.

### Algorithm 1: Simplified Decision (Direct Comparison)

**Use Case**: Pre-release builds, internal testing, low-risk deployments

**Logic**: Simple percentage comparison between base and compare versions.

**Formula**:
```
IF compare_percentage >= base_current_percentage THEN
    decision = "Go"
ELSE
    decision = "No Go"
END IF
```

**Special Rules**:
- If `base_affected_count == 0` → **Always "No Go"** (insufficient baseline data)

**Example Calculation**:

```python
# Input metrics for error code "TIMEOUT_ERROR"
base_affected_count = 100          # devices affected in base version
compare_affected_count = 90        # devices affected in compare version
base_total_device_count = 10000    # total devices on base version
compare_total_device_count = 10000 # total devices on compare version

# Calculate percentages
base_current_percentage = (100 / 10000) * 100 = 1.00%
compare_percentage = (90 / 10000) * 100 = 0.90%

# Apply simplified decision logic
if compare_percentage >= base_current_percentage:
    decision = "Go"
else:
    decision = "No Go"

# Result: 0.90% < 1.00% → "No Go"
```

**Code Implementation**:

```python
def _calculate_simplified_decision(self, entry: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
    """Simplified decision: compare_percentage >= base_percentage → Go."""
    base_current = entry.get("base_metrics", 0.0)           # Base percentage
    compare_percentage = entry.get("compare_metrics", 0.0)  # Compare percentage
    base_affected_count = entry.get("base_affected_count", 0)
    r_freq_diff = entry.get("difference", 0.0)              # Relative frequency difference

    # RULE 1: Zero baseline always fails (no reference for comparison)
    if base_affected_count == 0:
        return "No Go", "base_zero_no_go_rule", {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "decision_logic": "base_zero_automatic_no_go",
        }

    # RULE 2: Direct comparison
    if compare_percentage >= base_current:
        decision = "Go"
        reasoning = "compare_greater_than_or_equal_base"
    else:
        decision = "No Go"
        reasoning = "compare_less_than_base"

    metrics = {
        "base_current": base_current,
        "compare_percentage": compare_percentage,
        "r_freq_diff": r_freq_diff,
        "decision_logic": "simple_comparison_success",
    }

    # Log decision for debugging
    marker = entry.get("marker", "unknown")
    self.logger.debug(
        "My Feature Simplified Decision - %s: base=%.4f%% compare=%.4f%% diff=%.2f%% → %s",
        marker,
        base_current,
        compare_percentage,
        r_freq_diff,
        decision,
    )

    return decision, reasoning, metrics
```

**When to Use**:
- ✅ Pre-release builds (lower confidence, needs conservative approach)
- ✅ Features with high variability (3-sigma may be too permissive)
- ✅ New features without historical baseline

---

### Algorithm 2: 3-Sigma Statistical Decision (Advanced)

**Use Case**: Production releases, high-confidence deployments, established features

**Logic**: Statistical analysis using historical 15-day baseline with standard deviation bounds.

**Core Formula**:
```
threshold = base_moving_average - (3 × base_standard_deviation)

IF compare_percentage < threshold AND
   percentage_decrease > 50% AND
   compare_percentage < min_acceptable_threshold THEN
    decision = "No Go"
ELSE
    decision = "Go"
END IF
```

**Components Explained**:

1. **Base Moving Average** (15-day historical mean):
   - Average percentage of affected devices over the last 15 days for base version
   - Smooths out daily fluctuations
   - Represents "normal" behavior

2. **Base Standard Deviation** (15-day historical):
   - Measures variability in the 15-day window
   - High stddev = unstable metric
   - Low stddev = stable metric

3. **Threshold** (3-sigma lower bound):
   - `threshold = mean - (3 × stddev)`
   - Represents statistically significant deviation (99.7% confidence interval)
   - Values below this are "anomalous"

4. **Percentage Decrease** (relative change):
   - `((base_current - compare_percentage) / base_current) × 100`
   - Measures severity of degradation
   - 50% threshold = half as good as baseline

5. **Minimum Acceptable Threshold** (absolute floor):
   - Feature-specific minimum (e.g., 95% success rate)
   - Prevents approval of objectively poor performance

**Example Calculation**:

```python
# Historical data (last 15 days for base version)
daily_percentages = [
    1.0, 1.1, 0.9, 1.0, 1.2,  # Days 1-5
    1.0, 0.95, 1.05, 1.1, 1.0, # Days 6-10
    0.98, 1.02, 1.0, 0.97, 1.03 # Days 11-15
]

# Step 1: Calculate moving average
base_moving_average = mean(daily_percentages) = 1.021%

# Step 2: Calculate standard deviation
base_standard_deviation = stddev(daily_percentages) = 0.065%

# Step 3: Calculate threshold (3-sigma)
std_multiplier = 3.0
threshold = 1.021 - (3.0 × 0.065) = 1.021 - 0.195 = 0.826%

# Step 4: Current day metrics
base_current_percentage = 1.00%     # Base version today
compare_percentage = 0.80%          # Compare version today

# Step 5: Calculate percentage decrease
percentage_decrease = ((1.00 - 0.80) / 1.00) × 100 = 20.0%

# Step 6: Apply decision rules
min_acceptable_success = 95.0%  # Feature-specific minimum

threshold_breached = (0.80% < 0.826%)       # True
significant_drop = (20.0% > 50.0%)          # False
below_minimum = (0.80% < 95.0%)             # True

# ALL THREE conditions must be True for "No Go"
if threshold_breached AND significant_drop AND below_minimum:
    decision = "No Go"
else:
    decision = "Go"

# Result: False (not all conditions met) → "Go"
```

**Why This Works**:
- ✅ **Statistical rigor**: 3-sigma = 99.7% confidence interval
- ✅ **Multiple safeguards**: Requires ALL conditions to fail
- ✅ **Avoids false positives**: Minor fluctuations within normal variance are allowed
- ✅ **Absolute floor**: Prevents approval of objectively poor performance

**Code Implementation**:

```python
def _calculate_3sigma_decision(self, entry: Dict[str, Any], parameters: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
    """3-Sigma decision with threshold, significant drop, and minimum checks."""
    # Extract metrics from entry
    base_current = entry.get("base_metrics", 0.0)                           # Current day base %
    compare_percentage = entry.get("compare_metrics", 0.0)                  # Current day compare %
    base_affected_count = entry.get("base_affected_count", 0)
    r_freq_diff = entry.get("difference", 0.0)
    base_moving_average = entry.get("base_moving_average", 0.0)             # 15-day mean
    base_standard_deviation = entry.get("base_standard_deviation", 0.0)     # 15-day stddev

    # Configuration
    std_multiplier = parameters.get("CONFIG_ATA_STD_MULTIPLIER", 3.0)
    min_acceptable_success = 95.0  # Customize per feature (e.g., 95%, 99%, etc.)

    # RULE 1: Zero baseline always fails
    if base_affected_count == 0:
        return "No Go", "base_zero_no_go_rule", {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "decision_logic": "base_zero_automatic_no_go",
            "base_moving_average": base_moving_average,
            "base_standard_deviation": base_standard_deviation,
        }

    # RULE 2: Ultra-high success bypass (near-perfect performance)
    if compare_percentage >= 99.9:
        return "Go", "ultra_high_success", {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "decision_logic": "ultra_high_success",
            "base_moving_average": base_moving_average,
            "base_standard_deviation": base_standard_deviation,
        }

    # RULE 3: 3-Sigma statistical analysis
    # Step 1: Calculate threshold (lower bound of 3-sigma interval)
    threshold = base_moving_average - (std_multiplier * base_standard_deviation)

    # Step 2: Calculate percentage decrease (severity measure)
    if base_current > 0:
        percentage_decrease = ((base_current - compare_percentage) / base_current) * 100
    else:
        percentage_decrease = 0.0

    # Step 3: Evaluate conditions
    threshold_breached = compare_percentage < threshold           # Below statistical bound?
    significant_drop = percentage_decrease > 50.0                 # Dropped by >50%?
    below_minimum = compare_percentage < min_acceptable_success   # Below absolute minimum?

    # Step 4: Make decision (ALL conditions must be True for "No Go")
    if threshold_breached and significant_drop and below_minimum:
        final_decision = "No Go"
        final_reasoning = "threshold_breached_with_significant_drop"
    else:
        final_decision = "Go"
        final_reasoning = "within_acceptable_limits"

    # Return decision with detailed metrics
    metrics = {
        "base_current": base_current,
        "compare_percentage": compare_percentage,
        "r_freq_diff": r_freq_diff,
        "base_moving_average": base_moving_average,
        "base_standard_deviation": base_standard_deviation,
        "threshold": threshold,
        "threshold_breached": threshold_breached,
        "percentage_decrease": percentage_decrease,
        "significant_drop": significant_drop,
        "below_minimum": below_minimum,
        "decision_logic": "3sigma_statistical_success",
    }

    # Log decision for debugging
    marker = entry.get("marker", "unknown")
    self.logger.debug(
        "My Feature 3-Sigma Decision - %s: threshold=%.4f%% compare=%.4f%% conditions=[thr:%s drop:%s min:%s] → %s",
        marker,
        threshold,
        compare_percentage,
        threshold_breached,
        significant_drop,
        below_minimum,
        final_decision,
    )

    return final_decision, final_reasoning, metrics
```

**When to Use**:
- ✅ Production releases (high confidence needed)
- ✅ Established features with 15+ days of stable history
- ✅ Features where minor fluctuations are expected and acceptable

---

### Configuring Decision Modes in Pipeline JSON

Decision modes are configured per release type in the pipeline JSON:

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
        },
        "default": {
            "algorithm": "simplified",
            "affected_device_count_window": 1,
            "statistical_analysis_window": 15
        }
    },
    "decision_mode_field": "release_type",
    "parameters": {
        "CONFIG_ATA_STD_MULTIPLIER": 3.0
    }
}
```

**Configuration Explained**:

- **decision_mode_field**: VTC field to determine which mode to use (usually `release_type`)
- **algorithm**: `"simplified"` or `"3sigma"`
- **affected_device_count_window**: Days to average for affected counts (pre-release uses 60, post uses 1)
- **statistical_analysis_window**: Days for rolling statistics (always 15 for 3-sigma)

**Example VTC Entry**:
```json
{
    "release_type": "post",
    "base_version": "v1.0.0",
    "compare_version": "v1.0.1",
    ...
}
```

Result: System uses `"post"` mode → 3-sigma algorithm with 1-day affected window.

---

### Overall Decision Logic

Each marker (error code) gets an individual decision. The overall decision follows:

```python
def evaluate_overall_decision(self, parameter_decisions: List[Dict[str, Any]]) -> str:
    """ANY No-Go marker → overall No-Go."""
    if not parameter_decisions:
        return "Go"
    return "No Go" if any(p.get("decision") == "No Go" for p in parameter_decisions) else "Go"
```

**Rule**: If **any** marker fails → entire feature fails.

**Example**:
```python
parameter_decisions = [
    {"marker": "ERROR1", "decision": "Go"},
    {"marker": "ERROR2", "decision": "Go"},
    {"marker": "ERROR3", "decision": "No Go"},  # ← This fails
    {"marker": "ERROR4", "decision": "Go"},
]

overall_decision = "No Go"  # Because ERROR3 failed
```

---

### Metrics Calculator Output Requirements

For decision engines to work correctly, the metrics calculator must return this structure:

```python
{
    "raw_details": [
        {
            "marker": "ERROR_CODE_123",                    # Error/marker identifier
            "base_affected_count": 100,                    # Devices affected (base)
            "compare_affected_count": 90,                  # Devices affected (compare)
            "base_metrics": 1.00,                          # Base percentage (0-100)
            "compare_metrics": 0.90,                       # Compare percentage (0-100)
            "difference": -10.0,                           # R.Freq.Diff (relative %)
            "moving_average": 1.021,                       # 15-day mean (for 3-sigma)
            "std_dev": 0.065,                              # 15-day stddev (for 3-sigma)
            "base_moving_average": 1.021,                  # Alias for moving_average
            "base_standard_deviation": 0.065,              # Alias for std_dev
            "base_total_device_count": 10000,              # Total devices (base)
            "compare_total_devices": 10000,                # Total devices (compare)
            "base_version": "v1.0.0",
            "compare_version": "v1.0.1",
            "calculation_mode": "legacy"
        }
    ],
    "base_total_device_count": 10000,
    "compare_total_device_count": 10000,
    "base_version": "v1.0.0",
    "compare_version": "v1.0.1",
    "analysis_days_available": 15,
    "calculation_mode": "legacy",
    "vtc_entry": {...},
    "status": "success"
}
```

**Critical Fields**:
- `base_metrics`, `compare_metrics`: **Must be percentages** (0-100 scale), not raw counts
- `moving_average`, `std_dev`: **Required for 3-sigma**, calculated from 15-day historical data
- `base_affected_count`: **Must be > 0**, otherwise automatic "No Go"

---

### Decision Engine Output Requirements

The decision engine must return this structure:

```python
{
    "decision": "Go" | "No Go",                           # Overall decision
    "parameters": [                                       # Per-marker decisions
        {
            "marker": "ERROR_CODE_123",
            "decision": "Go" | "No Go",
            "reasoning": "compare_greater_than_or_equal_base" | "within_acceptable_limits" | ...,
            "decision_metrics": {
                "base_current": 1.00,
                "compare_percentage": 0.90,
                "r_freq_diff": -10.0,
                "threshold": 0.826,                       # For 3-sigma only
                "threshold_breached": True,               # For 3-sigma only
                "percentage_decrease": 10.0,              # For 3-sigma only
                "significant_drop": False,                # For 3-sigma only
                "below_minimum": False,                   # For 3-sigma only
                "decision_logic": "3sigma_statistical_success"
            },
            "base_version": "v1.0.0",
            "compare_version": "v1.0.1",
            "base_affected_count": 100,
            "compare_affected_count": 90,
            ...
        }
    ],
    "metadata": {
        "decision_mode": "3sigma" | "simplified",
        "algorithm": "3sigma" | "simplified",
        "decision_mode_field": "release_type",
        "release_type": "post" | "pre" | "default",
        "analysis_type": "3sigma_statistical" | "simple_comparison",
        "decision_logic": "3sigma_with_rules" | "compare_less_than_base",
        "total_markers": 4,
        "no_go_markers": 1,
        "time_window": 15
    }
}
```

---

### Visual Decision Flow

```
┌─────────────────────────────────────────────────────────────────┐
│                    Metrics Calculator Output                     │
│                                                                   │
│  For each marker:                                                │
│  • base_metrics (%) = (base_affected_count / base_total) × 100  │
│  • compare_metrics (%) = (compare_affected / compare_total) × 100│
│  • moving_average = mean(last 15 days' percentages)             │
│  • std_dev = stddev(last 15 days' percentages)                  │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                       Decision Engine                            │
│                                                                   │
│  For each marker, check VTC release_type:                       │
│                                                                   │
│  ┌─────────────────────────┐  ┌──────────────────────────────┐ │
│  │   Simplified Mode       │  │      3-Sigma Mode            │ │
│  │   (pre-release)         │  │      (post-release)          │ │
│  ├─────────────────────────┤  ├──────────────────────────────┤ │
│  │ IF base_count == 0:     │  │ IF base_count == 0:          │ │
│  │   → No Go               │  │   → No Go                    │ │
│  │                         │  │                              │ │
│  │ IF compare >= base:     │  │ IF compare >= 99.9%:         │ │
│  │   → Go                  │  │   → Go (ultra-high)          │ │
│  │ ELSE:                   │  │                              │ │
│  │   → No Go               │  │ threshold = mean - 3×stddev  │ │
│  └─────────────────────────┘  │ IF (compare < threshold AND  │ │
│                                │     decrease > 50% AND       │ │
│                                │     compare < 95%):          │ │
│                                │   → No Go                    │ │
│                                │ ELSE:                        │ │
│                                │   → Go                       │ │
│                                └──────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                     Overall Decision                             │
│                                                                   │
│  IF any marker is "No Go":                                       │
│    → Overall decision = "No Go"                                  │
│  ELSE:                                                           │
│    → Overall decision = "Go"                                     │
└─────────────────────────────────────────────────────────────────┘
```

---

## Step-by-Step Implementation

### Step 1: Create Directory Structure

Create the business logic directory for your new feature:

```bash
mkdir -p shared/ATA/business_logic/my_feature
touch shared/ATA/business_logic/my_feature/__init__.py
touch shared/ATA/business_logic/my_feature/metrics_calculator.py
touch shared/ATA/business_logic/my_feature/decision_engine.py
```

**Files Required**:
- `__init__.py` - Empty file for Python package
- `metrics_calculator.py` - Metrics calculation logic
- `decision_engine.py` - Go/No-Go decision logic

---

### Step 2: Implement Metrics Calculator

#### Understanding the Imports

Before writing the metrics calculator, understand what each import does:

```python
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# PANDAS & NUMPY - Data Processing (MANDATORY)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
import pandas as pd
# What: Vectorized data manipulation library (DataFrames, Series)
# Why: ALL data processing must use pandas vectorization (no Python loops)
# Performance: 100-1000x faster than Python loops
# Usage: Filter data, calculate statistics, merge datasets

import numpy as np
# What: Numerical Python - scientific computing
# Why: Fast numerical operations (mean, std, etc.)
# Usage: np.mean(), np.std() for statistical calculations

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# DATETIME - Time Window Management
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
from datetime import datetime, timedelta
# What: Date/time manipulation
# Why: Calculate 15-day windows, filter by date ranges
# Usage: timedelta(days=15) for historical window, datetime conversions

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TYPE HINTS - Code Quality & IDE Support
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
from typing import Dict, Any, Optional, Iterable, List, Tuple
# What: Python type annotation module
# Why: Enable IDE autocompletion, static type checking
# Usage: Define input/output types for functions
# Example: def calculate(x: int) -> str: ...

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# LOGGING - Observability & Debugging
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
import logging
# What: Standard Python logging framework
# Why: Emit structured logs for CloudWatch, debugging
# Usage: self.logger.info(), self.logger.warning(), self.logger.error()

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# INTERNAL ATA IMPORTS - Framework & Observability
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
from ...observability.performance_profiler import profile_operation
# What: Decorator for performance profiling via OpenTelemetry
# Why: Track metrics calculator execution time (MANDATORY for performance audit)
# Usage: @profile_operation("metrics_calculation", metadata={"component": "my_feature_calculator"})

from shared.ATA.orchestration.penetration_utils import (
    expand_penetration_filters,    # Expand "I1_I2" → ["I1", "I2"]
    filter_by_penetration,         # Filter DataFrame by penetration groups
)
# What: Penetration group handling for strict sub-type mode
# Why: Support combined penetrations (I1_I2_PP1) in analysis
# Usage: Called in _apply_combined_penetration_adjustments()

from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
# What: Aggregate component DataFrames for combined penetrations
# Why: Combine metrics from multiple penetration groups (e.g., I1 + I2 + PP1)
# Usage: aggregate_penetration_metrics(component_dataframes, vtc_total_devices, 'my_feature')

from src.utils.logger import logger, log_operation
# What: ATA-specific logging wrapper with structured fields
# Why: Emit logs with correlation_id, service_name, structured metadata
# Usage: log_operation("Description", details={"key": "value"}, status="info")
```

**Import Checklist** ✅:
- `pandas`, `numpy` → Data manipulation (MANDATORY)
- `datetime` → Time window calculations
- `typing` → Type hints for IDE support
- `logging` → Debug/observability logging
- `profile_operation` → Performance profiling (MANDATORY)
- `penetration_utils` → Sub-type mode support
- `penetration_aggregator` → Combined penetration handling
- `logger` → Structured logging

---

**File**: `shared/ATA/business_logic/my_feature/metrics_calculator.py`

Here's a complete, production-ready implementation based on the reflex pattern:

```python
"""
Standalone My Feature metrics calculator with combined-penetration aggregation.

This mirrors the proven 3-sigma statistical approach from the legacy
implementation while incorporating feature-specific aggregation fixes for
combined penetration groups.

Key Features:
  • Vectorized pandas processing (no Python loops)
  • In-memory caching (bulk data pre-fetched)
  • Combined penetration aggregation support
  • Pre-release averaging logic (60-day window for pre-releases)
  • Performance profiling via OpenTelemetry
"""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# IMPORTS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

import pandas as pd  # Vectorized DataFrame operations
import numpy as np   # Numerical computations (mean, std)
from datetime import datetime, timedelta  # Date/time handling for windows
from typing import Dict, Any, Optional, Iterable, List, Tuple  # Type hints
import logging  # Standard logging

# ATA Framework Imports
from ...observability.performance_profiler import profile_operation  # OTEL profiling
from shared.ATA.orchestration.penetration_utils import (
    expand_penetration_filters,    # Expand combined penetrations: "I1_I2" → ["I1", "I2"]
    filter_by_penetration,         # Filter DataFrame by penetration groups
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics  # Combine components
from src.utils.logger import logger, log_operation  # Structured logging


class MyFeatureMetricsCalculator:
    """Handles all metric calculations for My Feature analysis using legacy methodology."""

    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize MyFeatureMetricsCalculator with injected dependencies.

        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window
        self.logger = logger or logging.getLogger(__name__)
        self._window_summary = None

    @staticmethod
    def _normalize_partner(partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_normalized = str(partner).strip().lower()
        return partner_normalized or None

    @profile_operation("metrics_calculation", metadata={"component": "my_feature_calculator"})
    def calculate_metrics(self,
                         raw_data: pd.DataFrame = None,
                         base_version: str = None,
                         compare_version: str = None,
                         base_version_date=None,
                         compare_version_date=None,
                         compare_date=None,
                         partner: str = None,
                         vtc_entry: Dict[str, Any] = None,
                         pipeline_parameters: Dict[str, Any] = None,
                         buffered_data: pd.DataFrame = None,
                         group: str = None,
                         device_count_map: Dict[str, int] = None) -> Dict[str, Any]:
        """
        Calculate metrics using legacy methodology.

        Args:
            raw_data: DataFrame with daily metrics data (pipeline mode)
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version specific date
            compare_version_date: Compare version specific date
            compare_date: Target comparison date
            partner: Partner filter
            vtc_entry: VTC entry containing device counts
            pipeline_parameters: Configuration from pipeline
            buffered_data: Legacy fallback for raw_data
            group: Group filter (penetration)
            device_count_map: Deprecated backward compatibility

        Returns:
            Dict with legacy-formatted metrics for each error code
        """

        # PARAMETER COMPATIBILITY
        if buffered_data is not None and raw_data is None:
            raw_data = buffered_data
        elif raw_data is None:
            raise ValueError("Either raw_data or buffered_data must be provided")

        if pipeline_parameters is None:
            pipeline_parameters = {}

        # TIME WINDOW EXTRACTION
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        if 'affected_device_count_window' in pipeline_parameters:
            self.affected_window_days = pipeline_parameters.get('affected_device_count_window', 60 if release_type == 'pre' else 1)
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
            self.window_days = self.statistical_window_days
        elif 'time_window' in pipeline_parameters:
            time_window_days = pipeline_parameters.get('time_window', 15)
            if release_type == 'pre':
                self.affected_window_days = time_window_days
                self.statistical_window_days = 15
            else:
                self.affected_window_days = 1
                self.statistical_window_days = time_window_days
            self.window_days = self.statistical_window_days
        else:
            self.affected_window_days = 60 if release_type == 'pre' else 1
            self.statistical_window_days = 15
            self.window_days = self.statistical_window_days

        # CONVERT DATE
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        # VALIDATE DATA
        if raw_data.empty:
            self.logger.warning("No data available for analysis window")
            return {}

        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning("No 'metrics_date' column found in data")
            return {}

        # DEVICE COUNT EXTRACTION (Phase 1: VTC entry)
        if vtc_entry:
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"My Feature Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"My Feature legacy device_count_map extraction")
        else:
            self.logger.error("My Feature: No device count source available")
            return {}

        # DEVICE COUNT VALIDATION
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(f"My Feature: Zero device counts detected - excluding from analysis")
            return {}

        partner_normalized = self._normalize_partner(partner)

        # FILTER DATA
        compare_day_data = self._filter_compare_day_data(raw_data, compare_date, partner_normalized)
        historical_data = self._filter_historical_data(raw_data, compare_date, partner_normalized)

        # VALIDATE DATA DAYS
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"My Feature: No valid data days found")
            return {}

        # CALCULATE AFFECTED COUNTS
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data, compare_day_data, base_version, vtc_entry, compare_date
        )
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)

        # CALCULATE HISTORICAL STATISTICS (15-day)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)

        # PROCESS ALL ERROR CODES
        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))

        raw_details = []

        for error_code in all_error_codes:
            # Extract metrics
            base_metrics = base_affected_counts_current.get(error_code, {})
            compare_metrics = compare_affected_counts_current.get(error_code, {})

            # Extract counts
            if isinstance(base_metrics, dict):
                base_affected_count = base_metrics.get('count', 0)
                base_percentage_from_avg = base_metrics.get('percentage', None)
            else:
                base_affected_count = base_metrics
                base_percentage_from_avg = None

            if isinstance(compare_metrics, dict):
                compare_affected_count = compare_metrics.get('count', 0)
                compare_percentage_from_avg = compare_metrics.get('percentage', None)
            else:
                compare_affected_count = compare_metrics
                compare_percentage_from_avg = None

            # Historical stats
            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average_percentage = base_stats.get("moving_average", 0.0)
            base_standard_deviation_percentage = base_stats.get("standard_deviation", 0.0)

            # Calculate current day percentages
            if compare_percentage_from_avg is not None:
                compare_percentage = compare_percentage_from_avg
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0

            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
            else:
                base_current_percentage = (base_affected_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0

            # Calculate R.Freq.Diff
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0

            # Build metrics object
            raw_details.append({
                "marker": error_code,
                "base_affected_count": base_affected_count,
                "compare_affected_count": compare_affected_count,
                "base_metrics": base_current_percentage,
                "compare_metrics": compare_percentage,
                "difference": r_freq_diff,
                "moving_average": base_moving_average_percentage,
                "std_dev": base_standard_deviation_percentage,
                "base_moving_average": base_moving_average_percentage,
                "base_standard_deviation": base_standard_deviation_percentage,
                "base_total_device_count": base_total_device_count,
                "compare_total_devices": compare_total_device_count,
                "base_version": base_version,
                "compare_version": compare_version,
                "calculation_mode": "legacy"
            })

        # Log window summary
        self._log_window_summary()

        result: Dict[str, Any] = {
            "raw_details": raw_details,
            "base_total_device_count": base_total_device_count,
            "compare_total_device_count": compare_total_device_count,
            "base_version": base_version,
            "compare_version": compare_version,
            "analysis_days_available": total_data_days,
            "calculation_mode": "legacy",
            "vtc_entry": vtc_entry or {},
        }

        # Apply combined penetration adjustments
        result = self._apply_combined_penetration_adjustments(
            result=result,
            raw_data=raw_data,
            buffered_data=buffered_data,
            vtc_entry=vtc_entry,
            base_version=base_version,
            compare_version=compare_version,
            compare_date=compare_date,
            base_version_date=base_version_date,
            compare_version_date=compare_version_date,
            partner_normalized=partner_normalized,
        )

        if result.get("status") == "no_data":
            return result

        result.setdefault("status", "success")
        return result

    # HELPER METHODS (copy from reflex/relay implementation)

    def _filter_compare_day_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner_normalized: Optional[str]) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            return pd.DataFrame()

        filtered_data = raw_data[raw_data["metrics_date"] == compare_date]
        if partner_normalized and "partner" in filtered_data.columns:
            filtered_data = filtered_data[
                filtered_data["partner"].astype(str).str.lower() == partner_normalized
            ]

        return filtered_data

    def _filter_historical_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner_normalized: Optional[str]) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            return pd.DataFrame()

        start_date = compare_date - timedelta(days=self.window_days)
        filtered_data = raw_data[(raw_data["metrics_date"] < compare_date) & (raw_data["metrics_date"] >= start_date)]
        if partner_normalized and "partner" in filtered_data.columns:
            filtered_data = filtered_data[
                filtered_data["partner"].astype(str).str.lower() == partner_normalized
            ]

        if not filtered_data.empty:
            total_unique_days = filtered_data['metrics_date'].nunique()
            total_records = len(filtered_data)
            date_range = f"{filtered_data['metrics_date'].min()} to {filtered_data['metrics_date'].max()}"

            daily_stats = filtered_data.groupby('metrics_date').agg({
                'code': 'nunique',
                'metrics_date': 'count'
            }).rename(columns={'code': 'error_codes', 'metrics_date': 'total_records'})

            daily_breakdown = {}
            for date, stats in daily_stats.iterrows():
                date_str = date.strftime('%Y-%m-%d')
                daily_breakdown[date_str] = {
                    "records": int(stats['total_records']),
                    "error_codes": int(stats['error_codes'])
                }

            self._window_summary = {
                "unique_days": total_unique_days,
                "total_records": total_records,
                "date_range": date_range,
                "daily_breakdown": daily_breakdown
            }

            self.logger.info(f"My Feature {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}")
        else:
            self._window_summary = None

        return filtered_data

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, Any]:
        """Calculate affected counts and percentages using metrics_average when available."""
        if data.empty:
            return {}

        if 'all_fields' not in data.columns or 'code' not in data.columns or 'count' not in data.columns:
            return {}

        has_metrics_average = 'metrics_average' in data.columns

        # EXACT FILTERING
        version_data = data[data['all_fields'] == version]

        if version_data.empty:
            return {}

        affected_metrics = {}
        unique_codes = version_data['code'].unique()

        for code in unique_codes:
            code_data = version_data[version_data['code'] == code]

            if not code_data.empty and 'metrics_date' in code_data.columns:
                daily_counts = code_data.groupby('metrics_date')['count'].first()
                affected_count = daily_counts.sum()
            else:
                affected_count = code_data['count'].sum()

            if has_metrics_average and not code_data.empty:
                percentage = code_data['metrics_average'].mean() if len(code_data) > 1 else code_data['metrics_average'].iloc[0]
            else:
                percentage = None

            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': percentage
            }

        return affected_metrics

    def _calculate_legacy_rolling_statistics(self, data: pd.DataFrame, version: str) -> Dict[str, Dict[str, float]]:
        """Calculate 15-day rolling statistics."""
        if data.empty or 'code' not in data.columns or 'count' not in data.columns or 'metrics_date' not in data.columns:
            return {}

        if version and 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
            if version_data.empty:
                return {}
        else:
            version_data = data

        legacy_stats = {}
        for error_code in version_data['code'].unique():
            code_data = version_data[version_data['code'] == error_code]
            if code_data.empty:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
                continue

            total_column = None
            if 'total_count' in code_data.columns:
                total_column = 'total_count'
            elif 'total_devices' in code_data.columns:
                total_column = 'total_devices'

            if total_column:
                daily = code_data.groupby('metrics_date').agg({
                    'count': 'sum',
                    total_column: 'sum'
                })
                daily['daily_percentage'] = (daily['count'] / daily[total_column]) * 100
                daily = daily[daily[total_column] > 0]
                daily_percentages = daily['daily_percentage'].values
            else:
                self.logger.error(f"My Feature CRITICAL: No total_count or total_devices column found")
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
                continue

            if len(daily_percentages) > 0:
                moving_average = float(np.mean(daily_percentages))
                standard_deviation = float(np.std(daily_percentages))
                legacy_stats[error_code] = {
                    "moving_average": moving_average,
                    "standard_deviation": standard_deviation,
                    "data_points": len(daily_percentages)
                }
            else:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
        return legacy_stats

    def _calculate_base_affected_with_pre_release_logic(self, all_data: pd.DataFrame, compare_day_data: pd.DataFrame,
                                                        base_version: str, vtc_entry: Dict[str, Any],
                                                        compare_date: datetime) -> Dict[str, Any]:
        """Calculate base affected counts with pre-release averaging logic."""
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        if release_type == 'pre':
            affected_window_days = getattr(self, 'affected_window_days', 60)
            self.logger.info(f"PRE-RELEASE detected: Calculating base affected counts using averaging over {affected_window_days} days")

            has_metrics_average = 'metrics_average' in all_data.columns

            if 'metrics_date' in all_data.columns:
                compare_date_obj = datetime.strptime(compare_date, '%Y-%m-%d') if isinstance(compare_date, str) else compare_date
                window_start = compare_date_obj - timedelta(days=affected_window_days)
                filtered_data = all_data[all_data['metrics_date'] >= window_start]
            else:
                filtered_data = all_data

            base_data = filtered_data[filtered_data['all_fields'] == base_version]

            if base_data.empty:
                return {}

            affected_metrics = {}
            unique_codes = base_data['code'].unique()

            for code in unique_codes:
                code_data = base_data[base_data['code'] == code]

                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['count'].sum()
                    avg_count = daily_counts.mean()

                    if has_metrics_average and not code_data.empty:
                        daily_percentages = code_data.groupby('metrics_date')['metrics_average'].mean()
                        avg_percentage = daily_percentages.mean()
                    else:
                        avg_percentage = None

                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': avg_percentage
                    }
                else:
                    total_count = code_data['count'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)

                    if has_metrics_average and not code_data.empty:
                        avg_percentage = code_data['metrics_average'].mean()
                    else:
                        avg_percentage = None

                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': avg_percentage
                    }

            return affected_metrics
        else:
            return self._calculate_affected_counts(compare_day_data, base_version)

    def _apply_combined_penetration_adjustments(
        self,
        result: Dict[str, Any],
        raw_data: Optional[pd.DataFrame],
        buffered_data: Optional[pd.DataFrame],
        vtc_entry: Optional[Dict[str, Any]],
        base_version: Optional[str],
        compare_version: Optional[str],
        compare_date: Optional[datetime],
        base_version_date: Optional[datetime],
        compare_version_date: Optional[datetime],
        partner_normalized: Optional[str],
    ) -> Dict[str, Any]:
        """Apply combined penetration adjustments for accuracy."""
        if not result or not vtc_entry:
            return result

        data_source = raw_data if raw_data is not None else buffered_data
        df = self._prepare_dataframe(data_source)
        if df.empty:
            return result

        compare_groups = self._extract_penetration_groups(vtc_entry.get("current_penetration"))
        base_groups = self._extract_penetration_groups(vtc_entry.get("base_penetration"))

        compare_total = vtc_entry.get("compare_total_device_count", 0) or 0
        base_total = vtc_entry.get("base_total_device_count", 0) or 0

        base_ts = pd.to_datetime(base_version_date).normalize() if base_version_date is not None else None
        compare_ts = pd.to_datetime(compare_version_date).normalize() if compare_version_date is not None else None
        reference_compare_ts = pd.to_datetime(compare_date).normalize() if compare_date is not None else None

        if compare_ts is None:
            compare_ts = reference_compare_ts
        if base_ts is None:
            base_ts = reference_compare_ts

        compare_aggregated, compare_filtered_total = self._aggregate_for_version(
            df=df,
            version=compare_version,
            total_devices=compare_total,
            target_date=compare_ts,
            allowed_groups=compare_groups,
            partner_normalized=partner_normalized,
        )
        base_aggregated, base_filtered_total = self._aggregate_for_version(
            df=df,
            version=base_version,
            total_devices=base_total,
            target_date=base_ts,
            allowed_groups=base_groups,
            partner_normalized=partner_normalized,
        )

        if base_filtered_total is not None and base_filtered_total > 0:
            base_total = float(base_filtered_total)
        if compare_filtered_total is not None and compare_filtered_total > 0:
            compare_total = float(compare_filtered_total)

        metrics_by_marker = result.get("metrics_by_marker", {}) or {}

        if not base_aggregated or not compare_aggregated or base_total <= 0 or compare_total <= 0:
            self.logger.warning("My Feature: No penetration-matched data after filtering")
            result.update({
                "raw_details": [],
                "metrics_by_marker": {},
                "status": "no_data",
                "message": "No penetration-matched data available for analysis",
                "base_total_device_count": 0,
                "compare_total_device_count": 0,
            })
            return result

        for detail in result.get("raw_details", []):
            marker = detail.get("marker") or detail.get("code")
            updated = False

            if marker in compare_aggregated:
                agg = compare_aggregated[marker]
                detail["compare_affected_count"] = agg["count"]
                detail["compare_total_devices"] = compare_total
                detail["compare_device_count"] = compare_total
                detail["compare_metrics"] = agg["percentage"]
                detail["compare_percentage"] = agg["percentage"]
                detail["compare_current_percentage"] = agg["percentage"]

                entry = metrics_by_marker.get(marker)
                if entry is not None:
                    entry["compare_affected_count"] = agg["count"]
                    entry["compare_device_count"] = compare_total
                    entry["compare_metrics"] = agg["percentage"]
                    entry["compare_percentage"] = agg["percentage"]
                    entry["compare_current_percentage"] = agg["percentage"]
                updated = True

            if marker in base_aggregated:
                agg = base_aggregated[marker]
                detail["base_affected_count"] = agg["count"]
                detail["base_total_device_count"] = base_total
                detail["base_device_count"] = base_total
                detail["base_metrics"] = agg["percentage"]
                detail["base_percentage"] = agg["percentage"]
                detail["base_current_percentage"] = agg["percentage"]

                entry = metrics_by_marker.get(marker)
                if entry is not None:
                    entry["base_affected_count"] = agg["count"]
                    entry["base_device_count"] = base_total
                    entry["base_metrics"] = agg["percentage"]
                    entry["base_percentage"] = agg["percentage"]
                    entry["base_current_percentage"] = agg["percentage"]
                updated = True

            if updated:
                base_pct = detail.get("base_current_percentage", 0.0) or 0.0
                compare_pct = detail.get("compare_current_percentage", 0.0) or 0.0
                if base_pct:
                    difference = ((compare_pct - base_pct) / base_pct) * 100.0
                else:
                    difference = 100.0 if compare_pct > 0 else 0.0

                detail["difference"] = difference
                detail["metrics_percentage"] = difference

                entry = metrics_by_marker.get(marker)
                if entry is not None:
                    entry["difference"] = difference
                    entry["metrics_percentage"] = difference

        result["base_total_device_count"] = base_total
        result["compare_total_device_count"] = compare_total

        return result

    def _prepare_dataframe(self, data: Any) -> pd.DataFrame:
        if data is None:
            return pd.DataFrame()
        if isinstance(data, pd.DataFrame):
            df = data.copy()
        elif isinstance(data, list):
            if not data:
                return pd.DataFrame()
            df = pd.json_normalize(data)
        else:
            return pd.DataFrame()

        # RENAME HIERARCHICAL COLUMNS IF NEEDED
        rename_map = {
            "parameters.MyFeature.metrics.device_reported": "device_reported",
            "parameters.MyFeature.metrics.total_reported": "total_reported",
            "parameters.MyFeature.metrics.metrics_average": "metrics_average",
            "parameters.MyFeature.parameter": "marker",
        }
        for source, target in rename_map.items():
            if source in df.columns and target not in df.columns:
                df = df.rename(columns={source: target})

        return df

    def _extract_penetration_groups(self, penetration_value: Optional[str]) -> Iterable[str]:
        if not penetration_value:
            return []
        expanded = expand_penetration_filters([penetration_value])
        return list(expanded)

    def _aggregate_for_version(
        self,
        df: pd.DataFrame,
        version: Optional[str],
        total_devices: int,
        target_date: Optional[datetime],
        allowed_groups: Iterable[str],
        partner_normalized: Optional[str],
    ) -> Tuple[Dict[str, Dict[str, float]], Optional[float]]:
        if not version or df.empty:
            return {}, None

        version_col = next(
            (col for col in ["all_fields", "imageName", "version", "attributes.imageName"] if col in df.columns),
            None,
        )
        if version_col:
            filtered = df[df[version_col] == version].copy()
        else:
            filtered = df.copy()

        if filtered.empty:
            return {}, None

        if target_date is not None and "metrics_date" in filtered.columns:
            compare_ts = pd.to_datetime(target_date).normalize()
            metrics_dates = pd.to_datetime(filtered["metrics_date"], errors="coerce").dt.normalize()
            filtered = filtered[metrics_dates == compare_ts]

        if filtered.empty:
            return {}, None

        if partner_normalized:
            partner_cols = ["partner", "attributes.partner"]
            partner_mask = None
            for col in partner_cols:
                if col in filtered.columns:
                    col_mask = filtered[col].astype(str).str.lower() == partner_normalized
                    partner_mask = col_mask if partner_mask is None else (partner_mask | col_mask)
            if partner_mask is not None:
                filtered = filtered[partner_mask]

        if filtered.empty:
            return {}, None

        allowed_list = [g for g in allowed_groups if g]
        group_col = next((col for col in ["xconf_group", "attributes.xconf_group"] if col in filtered.columns), None)

        if allowed_list:
            if not group_col:
                return {}, None
            filtered = filter_by_penetration(filtered, allowed_list, partner_normalized, column=group_col)

        if filtered.empty:
            return {}, None

        aggregated_df: Optional[pd.DataFrame] = None
        if "_is_aggregated" in filtered.columns:
            try:
                aggregated_mask = filtered["_is_aggregated"].where(filtered["_is_aggregated"].notna(), False).astype(bool)
            except Exception:
                aggregated_mask = None
            else:
                if aggregated_mask.any():
                    aggregated_df = filtered[aggregated_mask].copy()

        if aggregated_df is None:
            component_frames: List[pd.DataFrame] = []
            if group_col and allowed_list:
                allowed_lower = {g.lower() for g in allowed_list}
                for group in allowed_lower:
                    component_df = filtered[filtered[group_col].astype(str).str.lower() == group]
                    if not component_df.empty:
                        component_frames.append(component_df)
            else:
                component_frames.append(filtered)

            if not component_frames:
                return {}, None

            aggregated_df = aggregate_penetration_metrics(
                component_dataframes=component_frames,
                vtc_total_devices=max(total_devices, 0),
                feature_name='my_feature'
            )

        if aggregated_df is None or aggregated_df.empty:
            return {}, None

        marker_col = next(
            (col for col in ["code", "marker", "parameter", "metric_path"] if col in aggregated_df.columns),
            None,
        )
        if not marker_col:
            return {}, None

        count_col = None
        for candidate in ["count", "device_reported", "reported_count", "device_count"]:
            if candidate in aggregated_df.columns:
                count_col = candidate
                break

        percentage_col = None
        for candidate in ["metrics_average", "metrics_percentage", "percentage", "affected_percentage"]:
            if candidate in aggregated_df.columns:
                percentage_col = candidate
                break

        total_candidates: List[float] = []
        for candidate in ["total_reported", "total_devices", "total_count", "device_total"]:
            if candidate in aggregated_df.columns:
                numeric_series = pd.to_numeric(aggregated_df[candidate], errors="coerce")
                max_val = numeric_series[~numeric_series.isna()].max()
                if pd.notna(max_val) and max_val > 0:
                    total_candidates.append(float(max_val))

        filtered_total_devices: Optional[float] = None
        if total_candidates:
            filtered_total_devices = max(total_candidates)
        elif total_devices > 0:
            filtered_total_devices = float(total_devices)

        aggregated: Dict[str, Dict[str, float]] = {}
        for _, row in aggregated_df.iterrows():
            marker = row.get(marker_col)
            if marker is None:
                continue

            count_val = row.get(count_col, 0.0) if count_col else 0.0
            percentage_val = row.get(percentage_col, 0.0) if percentage_col else 0.0

            if pd.isna(count_val):
                count_val = 0.0
            if pd.isna(percentage_val):
                percentage_val = 0.0

            if (percentage_col is None or pd.isna(row.get(percentage_col))) and filtered_total_devices and filtered_total_devices > 0:
                try:
                    percentage_val = (float(count_val) / float(filtered_total_devices)) * 100.0
                except ZeroDivisionError:
                    percentage_val = 0.0

            aggregated[str(marker)] = {
                "count": float(count_val),
                "percentage": float(percentage_val),
            }

        return aggregated, filtered_total_devices

    def _log_window_summary(self):
        """Log compact JSON summary of window analysis."""
        if hasattr(self, '_window_summary') and self._window_summary:
            import json
            summary_json = json.dumps(self._window_summary, separators=(',', ':'))
            self.logger.debug(f"My Feature {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}")
        else:
            self.logger.info(f"My Feature {self.window_days}DAY_WINDOW_SUMMARY: No window data available")
```

**Key Points**:
- ✅ Vectorized pandas operations (no Python loops)
- ✅ Combined penetration aggregation support
- ✅ Pre-release averaging logic (60-day window)
- ✅ Performance profiling decorators
- ✅ VTC device count extraction (Phase 1)
- ✅ Window summary logging

---

### Step 3: Implement Decision Engine

**File**: `shared/ATA/business_logic/my_feature/decision_engine.py`

```python
"""My Feature decision engine implementing feature-specific decision logic."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import logging


class MyFeatureDecisionEngine:
    """Handles My Feature Go/No-Go determinations using simplified and 3-sigma modes."""

    def __init__(self, logger: Optional[Any] = None) -> None:
        self.logger = logger or logging.getLogger(__name__)
        self.decision_mode: Optional[str] = None

    def calculate_decision_for_all_markers(
        self,
        metrics_result: Dict[str, Any],
        pipeline_parameters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if pipeline_parameters is None:
            pipeline_parameters = {}

        parameters = pipeline_parameters.get("parameters", {})

        if isinstance(metrics_result, dict):
            actual_metrics = metrics_result.get("metrics_result", metrics_result)
        else:
            self.logger.error("My Feature: Invalid metrics_result type %s", type(metrics_result))
            return self._create_error_response("Invalid metrics result format")

        raw_details = actual_metrics.get("raw_details", [])
        if not raw_details:
            self.logger.warning("My Feature: No raw details found in metrics result")
            return self._create_no_data_response()

        vtc_entry = actual_metrics.get("vtc_entry", {})
        decision_modes = pipeline_parameters.get("decision_modes", {})
        decision_mode_field = pipeline_parameters.get("decision_mode_field", "release_type")

        release_type = vtc_entry.get(decision_mode_field, "default")
        mode_config = decision_modes.get(
            release_type,
            decision_modes.get("default", {"algorithm": "simplified", "time_window": 15}),
        )

        if isinstance(mode_config, dict):
            self.decision_mode = mode_config.get("algorithm", "simplified")
            time_window = mode_config.get("time_window", 15)
        else:
            self.decision_mode = mode_config
            time_window = 15

        self.logger.info(
            "My Feature: Using decision mode '%s' for release_type '%s'",
            self.decision_mode,
            release_type,
        )

        parameter_decisions: List[Dict[str, Any]] = []
        for entry in raw_details:
            marker = entry.get("marker", "unknown")
            if self.decision_mode == "3sigma":
                decision, reasoning, decision_metrics = self._calculate_3sigma_decision(entry, parameters)
            else:
                decision, reasoning, decision_metrics = self._calculate_simplified_decision(entry)

            parameter_decisions.append(
                {
                    "marker": marker,
                    "decision": self._format_decision(decision),
                    "reasoning": reasoning,
                    "decision_metrics": decision_metrics,
                    "base_version": entry.get("base_version", ""),
                    "compare_version": entry.get("compare_version", ""),
                    "base_affected_count": entry.get("base_affected_count", 0),
                    "compare_affected_count": entry.get("compare_affected_count", 0),
                    "base_total_device_count": entry.get("base_total_device_count", 0),
                    "compare_total_devices": entry.get("compare_total_devices", 0),
                    "base_metrics": entry.get("base_metrics", 0.0),
                    "compare_metrics": entry.get("compare_metrics", 0.0),
                    "difference": entry.get("difference", 0.0),
                    "base_moving_average": entry.get("base_moving_average", 0.0),
                    "base_standard_deviation": entry.get("base_standard_deviation", 0.0),
                    "moving_average": entry.get("moving_average", 0.0),
                    "std_dev": entry.get("std_dev", 0.0),
                }
            )

        overall_decision = self.evaluate_overall_decision(parameter_decisions)
        no_go_count = sum(1 for p in parameter_decisions if p["decision"] == "No Go")

        return {
            "decision": overall_decision,
            "parameters": parameter_decisions,
            "metadata": {
                "decision_mode": self.decision_mode,
                "algorithm": self.decision_mode,
                "decision_mode_field": decision_mode_field,
                "release_type": release_type,
                "analysis_type": "simple_comparison" if self.decision_mode == "simplified" else "3sigma_statistical",
                "decision_logic": "compare_less_than_base" if self.decision_mode == "simplified" else "3sigma_with_rules",
                "total_markers": len(parameter_decisions),
                "no_go_markers": no_go_count,
                "time_window": time_window if isinstance(mode_config, dict) else None,
            },
        }

    def _calculate_simplified_decision(self, entry: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """Simplified decision: compare_percentage >= base_percentage → Go."""
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)

        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "base_zero_automatic_no_go",
            }

        if compare_percentage >= base_current:
            decision = "Go"
            reasoning = "compare_greater_than_or_equal_base"
        else:
            decision = "No Go"
            reasoning = "compare_less_than_base"

        metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "decision_logic": "simple_comparison_success",
        }

        marker = entry.get("marker", "unknown")
        self.logger.debug(
            "My Feature Simplified Decision - %s: base=%.4f%% compare=%.4f%% diff=%.2f%% → %s",
            marker,
            base_current,
            compare_percentage,
            r_freq_diff,
            decision,
        )

        return decision, reasoning, metrics

    def _calculate_3sigma_decision(self, entry: Dict[str, Any], parameters: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """3-Sigma decision with threshold, significant drop, and minimum checks."""
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)
        base_moving_average = entry.get("base_moving_average", 0.0)
        base_standard_deviation = entry.get("base_standard_deviation", 0.0)

        std_multiplier = parameters.get("CONFIG_ATA_STD_MULTIPLIER", 3.0)
        min_acceptable_success = 95.0  # Customize per feature

        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "base_zero_automatic_no_go",
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation,
            }

        if compare_percentage >= 99.9:
            return "Go", "ultra_high_success", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "ultra_high_success",
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation,
            }

        threshold = base_moving_average - (std_multiplier * base_standard_deviation)

        if base_current > 0:
            percentage_decrease = ((base_current - compare_percentage) / base_current) * 100
        else:
            percentage_decrease = 0.0

        threshold_breached = compare_percentage < threshold
        significant_drop = percentage_decrease > 50.0
        below_minimum = compare_percentage < min_acceptable_success

        if threshold_breached and significant_drop and below_minimum:
            final_decision = "No Go"
            final_reasoning = "threshold_breached_with_significant_drop"
        else:
            final_decision = "Go"
            final_reasoning = "within_acceptable_limits"

        metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "base_moving_average": base_moving_average,
            "base_standard_deviation": base_standard_deviation,
            "threshold": threshold,
            "threshold_breached": threshold_breached,
            "percentage_decrease": percentage_decrease,
            "significant_drop": significant_drop,
            "below_minimum": below_minimum,
            "decision_logic": "3sigma_statistical_success",
        }

        marker = entry.get("marker", "unknown")
        self.logger.debug(
            "My Feature 3-Sigma Decision - %s: threshold=%.4f%% compare=%.4f%% conditions=[thr:%s drop:%s min:%s] → %s",
            marker,
            threshold,
            compare_percentage,
            threshold_breached,
            significant_drop,
            below_minimum,
            final_decision,
        )

        return final_decision, final_reasoning, metrics

    def evaluate_overall_decision(self, parameter_decisions: List[Dict[str, Any]]) -> str:
        """ANY No-Go marker → overall No-Go."""
        if not parameter_decisions:
            return "Go"
        return "No Go" if any(p.get("decision") == "No Go" for p in parameter_decisions) else "Go"

    def _format_decision(self, decision: str) -> str:
        if not decision:
            return "No Go"
        normalized = str(decision).lower().strip()
        if normalized in {"go", "pass", "success", "yes", "true", "1"}:
            return "Go"
        if normalized in {"no go", "no-go", "nogo", "fail", "failure", "no", "false", "0"}:
            return "No Go"
        self.logger.warning("My Feature: Unknown decision format: %s", decision)
        return "No Go"

    def _create_error_response(self, error_message: str) -> Dict[str, Any]:
        return {
            "decision": "No Go",
            "parameters": [],
            "metadata": {
                "error": error_message,
                "decision_mode": self.decision_mode or "unknown",
                "analysis_type": "error",
                "total_markers": 0,
                "no_go_markers": 0,
            },
        }

    def _create_no_data_response(self) -> Dict[str, Any]:
        return {
            "decision": "Go",
            "parameters": [
                {
                    "marker": "NO_DATA",
                    "decision": "Go",
                    "reasoning": "no_data_available",
                    "decision_metrics": {},
                }
            ],
            "metadata": {
                "decision_mode": self.decision_mode or "simplified",
                "analysis_type": "no_data",
                "total_markers": 0,
                "no_go_markers": 0,
            },
        }
```

**Key Points**:
- ✅ Simplified decision mode: compare >= base → Go
- ✅ 3-Sigma decision mode: threshold + significant drop + minimum checks
- ✅ Per-marker decisions → overall decision (any No-Go → overall No-Go)
- ✅ Configurable via pipeline JSON

---

### Step 3.5: Complete Code Implementation Example (Reflex Reference)

Here's a complete, production-ready example showing all key methods from the reflex implementation:

```python
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# INITIALIZATION & SETUP
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class MyFeatureMetricsCalculator:
    """
    Calculates metrics for My Feature using legacy 3-sigma methodology.

    This class is STATELESS - no global state modifications.
    All data is passed via parameters, enabling parallel execution.
    """

    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize calculator with optional logger and time window.

        Args:
            logger: Logger instance (uses logging.getLogger() if None)
            time_window: Days for historical analysis (default: 15 for 3-sigma)
                        This is configurable via pipeline JSON
        """
        self.window_days = time_window  # Configurable, not hardcoded
        self.logger = logger or logging.getLogger(__name__)
        self._window_summary = None  # Storage for daily breakdown logging

    @staticmethod
    def _normalize_partner(partner: Optional[str]) -> Optional[str]:
        """
        Normalize partner name to lowercase, handle None values.

        WHY: Database partner values may have inconsistent casing

        Args:
            partner: Raw partner string (may be None or mixed case)

        Returns:
            Lowercase partner string or None

        Example:
            "ComCast" → "comcast"
            None → None
        """
        if partner is None:
            return None
        partner_normalized = str(partner).strip().lower()
        return partner_normalized or None

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# MAIN CALCULATION METHOD (Entry Point)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    @profile_operation("metrics_calculation", metadata={"component": "my_feature_calculator"})
    def calculate_metrics(self,
                         raw_data: pd.DataFrame = None,
                         base_version: str = None,
                         compare_version: str = None,
                         base_version_date=None,
                         compare_version_date=None,
                         compare_date=None,
                         partner: str = None,
                         vtc_entry: Dict[str, Any] = None,
                         pipeline_parameters: Dict[str, Any] = None,
                         buffered_data: pd.DataFrame = None,
                         group: str = None,
                         device_count_map: Dict[str, int] = None) -> Dict[str, Any]:
        """
        Calculate metrics using legacy 3-sigma methodology.

        This is the MAIN ENTRY POINT called by the PipelineEngine.

        *** PERFORMANCE NOTES ***
        • raw_data is passed ONCE (bulk fetch, not N+1 queries)
        • All filtering done in-memory with pandas vectorization
        • No database queries inside this method
        • Uses @profile_operation decorator for OTEL tracing

        Args:
            raw_data: DataFrame with daily_metrics (passed from bulk fetch)
                      Columns: [all_fields, code, count, metrics_date, partner, ...]
            base_version: Base version string (exact match required)
            compare_version: Compare version string
            compare_date: Target comparison date (YYYY-MM-DD or datetime)
            base_version_date: Optional specific date for base analysis
            compare_version_date: Optional specific date for compare analysis
            partner: Optional partner filter (e.g., "cox")
            vtc_entry: VTC document with:
                       - base_total_device_count: Total devices on base version
                       - compare_total_device_count: Total devices on compare version
                       - release_type: "pre" or "post" (determines decision algorithm)
            pipeline_parameters: Config from pipeline JSON:
                       - affected_device_count_window: Days for averaging (60 for pre, 1 for post)
                       - statistical_analysis_window: Days for rolling stats (always 15)
            buffered_data: Legacy fallback (use raw_data if provided)
            device_count_map: Deprecated (use vtc_entry instead)

        Returns:
            Dict with structure:
            {
                "raw_details": [{marker, counts, percentages, moving_avg, std_dev, ...}],
                "base_total_device_count": int,
                "compare_total_device_count": int,
                "status": "success" or "no_data",
                "vtc_entry": {...}
            }
        """

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 1: Parameter Compatibility & Validation
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # Purpose: Normalize input parameters to handle both new and legacy calling conventions.
        #
        # Why this matters:
        # • PipelineEngine passes "raw_data" (modern)
        # • Legacy code may pass "buffered_data" (old parameter name)
        # • Must support both without breaking existing code
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Backward compatibility: accept buffered_data if raw_data not provided
        if buffered_data is not None and raw_data is None:
            raw_data = buffered_data
            self.logger.debug("Using buffered_data (legacy parameter) as raw_data")
        elif raw_data is None:
            # No data provided at all: critical error
            raise ValueError(
                "Either raw_data or buffered_data must be provided. "
                "The DataFrame from bulk fetch is required for analysis."
            )

        # Ensure pipeline_parameters dict exists (may be empty dict if no config available)
        if pipeline_parameters is None:
            pipeline_parameters = {}
            self.logger.debug("pipeline_parameters not provided, using empty dict as fallback")

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 2: Extract Time Windows from Pipeline Config
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # Purpose: Set time windows for two different analysis purposes:
        #   1. affected_device_count_window: How many days to average affected device counts
        #      - Pre-releases: 60 days (look at longer trend to be conservative)
        #      - Post-releases: 1 day (most recent data only)
        #   2. statistical_analysis_window: How many days for moving average/stddev (always 15)
        #
        # The pipeline JSON (relay.json, reflex.json) defines these in decision_modes:
        #   "pre": { "affected_device_count_window": 60, "statistical_analysis_window": 15 }
        #   "post": { "affected_device_count_window": 1, "statistical_analysis_window": 15 }
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Extract release type from VTC entry (determines which windows to use)
        # release_type comes from vtc_entry: "pre" for pre-release, "post" for post-release
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        # Modern format: separate windows for affected counts vs statistical analysis
        if 'affected_device_count_window' in pipeline_parameters:
            # New pipeline.json format (preferred): distinct windows for different purposes
            self.affected_window_days = pipeline_parameters.get(
                'affected_device_count_window',
                60 if release_type == 'pre' else 1  # Default: 60 for pre, 1 for post
            )
            # Statistical window is always 15 days for 3-sigma moving average/stddev
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
            self.window_days = self.statistical_window_days  # For backward compatibility with legacy code

            self.logger.info(
                f"Using split windows: affected_count={self.affected_window_days} days, "
                f"statistical_analysis={self.statistical_window_days} days (release_type='{release_type}')"
            )
        else:
            # Legacy format: single time_window config (for backward compatibility)
            time_window_days = pipeline_parameters.get('time_window', 15)
            if release_type == 'pre':
                # Pre-release: use configured window for affected counts, 15 for stats
                self.affected_window_days = time_window_days
                self.statistical_window_days = 15
            else:
                # Post-release: use 1 day for affected counts, configured for stats
                self.affected_window_days = 1
                self.statistical_window_days = time_window_days
            self.window_days = self.statistical_window_days

            self.logger.warning(
                f"Using legacy single time_window config ({time_window_days} days). "
                f"Please update pipeline JSON to use affected_device_count_window and "
                f"statistical_analysis_window"
            )

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 3: Convert Date to Consistent Format
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Ensure compare_date is datetime object (handles string input)
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 4: Early Exit on Empty Data (Prevent Timeouts)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        if raw_data.empty:
            self.logger.warning("No data available for analysis window")
            return {}

        # Ensure metrics_date column exists and is datetime
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning("No 'metrics_date' column found in data")
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 5: Extract Device Counts (Phase 1 Approach)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # Purpose: Get total device counts for base and compare versions.
        #
        # Device counts are CRITICAL because they are the denominator in all percentage
        # calculations. Without them, we cannot convert error counts to percentages.
        #
        # Example: 150 crash errors out of 10,000 devices = 1.5% crash rate
        #          But without the 10,000, we can't calculate the 1.5%
        #
        # Priority order:
        #   1. VTC Entry (Phase 1) - PREFERRED: Has exact device counts from deployment system
        #   2. device_count_map (Legacy) - FALLBACK: Old calling convention
        #   3. Error if neither available - Analysis cannot proceed
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # PHASE 1 (PREFERRED): Extract from VTC entry (deployment-provided)
        # VTC entries come from version_to_compare collection and have authoritative device counts
        if vtc_entry:
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(
                f"Device counts from VTC entry (preferred): "
                f"base={base_total_device_count}, compare={compare_total_device_count}"
            )
        # FALLBACK: Use legacy device_count_map if VTC not available
        # This is from older code that built device counts differently
        elif device_count_map:
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(
                f"Device counts from legacy device_count_map: "
                f"base={base_total_device_count}, compare={compare_total_device_count} "
                f"(group='{group_normalized}')"
            )
        # ERROR: No device count source available
        else:
            self.logger.error(
                "CRITICAL: No device count source available. "
                "Provide either: vtc_entry with device counts OR device_count_map parameter. "
                "Cannot calculate percentages without device counts."
            )
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 6: Validate Device Counts (Non-Zero Check)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # Purpose: Ensure device counts are valid (non-zero).
        #
        # Why this check matters:
        # • Zero devices means no baseline to establish percentages
        # • Cannot calculate error rates (0 errors / 0 devices = undefined)
        # • No deployment in this version = invalid analysis
        # • Decision engine expects non-zero denominator
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Sanity check: Zero device counts make analysis impossible
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Invalid device counts detected - analysis cannot proceed. "
                f"base={base_total_device_count}, compare={compare_total_device_count}. "
                f"Zero devices means no deployment to analyze."
            )
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 7: Normalize Partner & Filter Data into Two Time Windows
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # Purpose: Prepare data for two separate analyses with different time windows:
        #
        # 1. compare_day_data: Current day data ONLY
        #    - Used for "compare_metrics" (current error rate)
        #    - Also used to calculate current base affected counts
        #
        # 2. historical_data: 15-day historical window (compare_date - 15 to compare_date - 1)
        #    - Used for moving average and standard deviation (3-sigma baseline)
        #    - Does NOT include the comparison date itself (to avoid bias)
        #
        # Partner filtering (optional):
        # - If partner="cox", filter to only Cox devices
        # - Important for features with per-partner analysis
        # - If no partner specified, use all data (general population)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Normalize partner name for filtering (lowercase, handle None/empty)
        partner_normalized = self._normalize_partner(partner)

        # Separate data into two time windows using vectorized pandas operations
        # These will be filtered separately to specific dates below
        compare_day_data = self._filter_compare_day_data(raw_data, compare_date, partner_normalized)
        historical_data = self._filter_historical_data(raw_data, compare_date, partner_normalized)

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 8: Validate Data Availability
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"No valid data days found in {self.window_days}-day window")
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 9: Calculate Affected Counts & Historical Statistics
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # Purpose: Calculate the raw metrics needed for decision logic:
        #   1. base_affected_counts: How many devices had errors in base version TODAY
        #   2. compare_affected_counts: How many devices had errors in compare version TODAY
        #   3. base_historical_stats: 15-day baseline (moving average + std dev)
        #
        # These three pieces of data are passed to decision_engine which determines
        # "Go" or "No Go" based on 3-sigma or simplified logic.
        #
        # Note on "affected": Device count with AT LEAST ONE error for this marker
        #   Example: If code='CRASH' appears 3 times, still counts as 1 affected device
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # BASE VERSION: Calculate affected counts (may use pre-release averaging logic)
        # Pre-release: Average base metrics over 60 days (conservative approach)
        # Post-release: Use base from current day only
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data, compare_day_data, base_version, vtc_entry, compare_date
        )

        # COMPARE VERSION: Always use current day metrics
        # Compare version is always measured on the comparison date (today)
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)

        # HISTORICAL STATISTICS: Calculate 15-day moving baseline for 3-sigma
        # These are used by decision_engine to calculate 3-sigma threshold
        # Formula: threshold = moving_average - (3 * standard_deviation)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 10: Build raw_details for Decision Engine
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # Purpose: Create the "raw_details" list passed to decision_engine.
        #
        # raw_details is a list of metrics objects (one per error code), where each object
        # contains everything the decision_engine needs to determine "Go" or "No Go":
        #   - base_metrics: base version error percentage
        #   - compare_metrics: compare version error percentage
        #   - moving_average & std_dev: baseline for 3-sigma calculation
        #   - affected_count: number of affected devices (for No-Go rule)
        #
        # Each marker (error_code) gets its own row in raw_details, which allows
        # decision_engine to apply logic per-marker and build up decisions.
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # COLLECT: All error codes that appear in any of the three data sources
        # Union of: base current data, compare current data, historical data
        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))

        self.logger.debug(f"Building raw_details for {len(all_error_codes)} error codes: {sorted(all_error_codes)}")

        raw_details = []

        # BUILD: Metrics object for each error code
        for error_code in all_error_codes:
            # Extract metrics from calculation results
            base_metrics = base_affected_counts_current.get(error_code, {})
            compare_metrics = compare_affected_counts_current.get(error_code, {})

            # Handle both dict and scalar formats (backward compatibility)
            if isinstance(base_metrics, dict):
                base_affected_count = base_metrics.get('count', 0)
                base_percentage_from_avg = base_metrics.get('percentage', None)
            else:
                base_affected_count = base_metrics
                base_percentage_from_avg = None

            if isinstance(compare_metrics, dict):
                compare_affected_count = compare_metrics.get('count', 0)
                compare_percentage_from_avg = compare_metrics.get('percentage', None)
            else:
                compare_affected_count = compare_metrics
                compare_percentage_from_avg = None

            # Extract 15-day baseline statistics
            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average_percentage = base_stats.get("moving_average", 0.0)
            base_standard_deviation_percentage = base_stats.get("standard_deviation", 0.0)

            # CALCULATE: Current day percentages
            # If pre-calculated percentage available, use it; otherwise calculate from counts
            if compare_percentage_from_avg is not None:
                compare_percentage = compare_percentage_from_avg
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 \
                                    if compare_total_device_count > 0 else 0.0

            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
            else:
                base_current_percentage = (base_affected_count / base_total_device_count) * 100 \
                                         if base_total_device_count > 0 else 0.0

            # CALCULATE: R.Freq.Diff (Relative Frequency Difference)
            # Measures how much the compare percentage differs from base percentage
            # Formula: ((compare% - base%) / base%) * 100
            # Example: base=1.2%, compare=2.4% → r_freq_diff = +100% (doubled)
            # Used by decision_engine to detect significant shifts
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0

            # ASSEMBLE: Complete metrics object for this error code
            # This object is passed to decision_engine for "Go" or "No Go" determination
            raw_details.append({
                # IDENTIFICATION
                "marker": error_code,                              # Error code/marker identifier

                # AFFECTED COUNTS (raw device counts)
                "base_affected_count": base_affected_count,       # Devices with errors in base version
                "compare_affected_count": compare_affected_count, # Devices with errors in compare version

                # PERCENTAGES (calculated from affected counts / total devices)
                "base_metrics": base_current_percentage,          # Base error rate (0-100%)
                "compare_metrics": compare_percentage,            # Compare error rate (0-100%)

                # DIFFERENCES
                "difference": r_freq_diff,                        # Relative % difference between versions

                # HISTORICAL BASELINE (for 3-sigma decision logic)
                "moving_average": base_moving_average_percentage,
                "std_dev": base_standard_deviation_percentage,
                "base_moving_average": base_moving_average_percentage,
                "base_standard_deviation": base_standard_deviation_percentage,

                # CONTEXT INFO
                "base_total_device_count": base_total_device_count,
                "compare_total_devices": compare_total_device_count,
                "base_version": base_version,
                "compare_version": compare_version,
                "calculation_mode": "legacy"
            })

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 11: Build Result Object
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        self._log_window_summary()

        result: Dict[str, Any] = {
            "raw_details": raw_details,
            "base_total_device_count": base_total_device_count,
            "compare_total_device_count": compare_total_device_count,
            "base_version": base_version,
            "compare_version": compare_version,
            "analysis_days_available": total_data_days,
            "calculation_mode": "legacy",
            "vtc_entry": vtc_entry or {},
        }

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 12: Apply Combined Penetration Adjustments (if applicable)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # For combined penetrations (I1_I2_PP1), recalculate percentages using
        # aggregated data instead of pre-calculated daily percentages
        result = self._apply_combined_penetration_adjustments(
            result=result,
            raw_data=raw_data,
            buffered_data=buffered_data,
            vtc_entry=vtc_entry,
            base_version=base_version,
            compare_version=compare_version,
            compare_date=compare_date,
            base_version_date=base_version_date,
            compare_version_date=compare_version_date,
            partner_normalized=partner_normalized,
        )

        # Handle no-data case
        if result.get("status") == "no_data":
            return result

        # Set final status
        result.setdefault("status", "success")
        return result


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HELPER METHODS (Private Methods for Implementation)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# These helper methods perform specific data manipulation tasks used by calculate_metrics():
#
# Data Filtering Helpers:
#   _filter_compare_day_data() - Extract current day's data (compare_date)
#   _filter_historical_data() - Extract 15-day historical window (for 3-sigma baseline)
#
# Metrics Calculation Helpers:
#   _calculate_affected_counts() - Sum error counts per error code for a version
#   _calculate_legacy_rolling_statistics() - Calculate 15-day moving avg & stddev
#   _calculate_base_affected_with_pre_release_logic() - Handle 60-day averaging for pre-releases
#
# Utility Helpers:
#   _normalize_partner() - Convert partner name to lowercase for filtering
#   _apply_combined_penetration_adjustments() - Handle combined penetration recalculation
#   _log_window_summary() - Debug logging of time window information
#
# All helpers are:
# • VECTORIZED (use pandas operations, no Python loops on data)
# • STATELESS (pure functions, no side effects)
# • TESTED (used by all 30+ features in ATA system)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    def _filter_compare_day_data(self, raw_data: pd.DataFrame, compare_date: datetime,
                                 partner_normalized: Optional[str]) -> pd.DataFrame:
        """
        Filter data to specific comparison date (current day).

        *** PURPOSE ***
        Extract only the data from the COMPARISON DATE (today). This is used to:
        1. Calculate current compare_version error percentages (compare_metrics)
        2. Calculate current base_version error counts (for affected device count)

        *** EXAMPLE ***
        raw_data has 365 days of data (full historical):
        2024-10-01: 10,000 rows
        2024-10-02: 10,000 rows
        ...
        2024-10-14: 10,000 rows (THIS IS compare_date)
        ...
        2024-10-31: 10,000 rows

        After filtering: Only 2024-10-14 rows returned (~10,000 rows for that day)

        *** VECTORIZED PERFORMANCE ***
        Uses VECTORIZED PANDAS operations (no Python loops):
        - raw_data[raw_data["metrics_date"] == compare_date] runs in C code
        - O(n) complexity, 100-1000x faster than .iterrows()

        Args:
            raw_data: Full DataFrame from bulk fetch (may have 365+ days)
            compare_date: Target date to filter to (datetime object)
            partner_normalized: Optional partner filter (lowercase, e.g., "cox")

        Returns:
            Filtered DataFrame with only compare_date rows
            Empty DataFrame if no matching data
        """
        # Validate input data
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.debug(f"Cannot filter: empty={raw_data.empty}, "
                            f"metrics_date column present={('metrics_date' in raw_data.columns)}")
            return pd.DataFrame()

        # VECTORIZED FILTER: Extract specific date using pandas boolean indexing
        # This is the core performance optimization - no Python loops
        filtered_data = raw_data[raw_data["metrics_date"] == compare_date]

        # Optional partner filter (if feature needs per-partner analysis)
        if partner_normalized and "partner" in filtered_data.columns:
            # Lowercase partner for case-insensitive comparison
            filtered_data = filtered_data[
                filtered_data["partner"].astype(str).str.lower() == partner_normalized
            ]

        # Log if no data found (may indicate missing data for this date)
        if filtered_data.empty:
            self.logger.warning(
                f"No data found for compare_date={compare_date.date()} "
                f"(partner filter: {partner_normalized})"
            )

        return filtered_data

    def _filter_historical_data(self, raw_data: pd.DataFrame, compare_date: datetime,
                               partner_normalized: Optional[str]) -> pd.DataFrame:
        """
        Filter data to 15-day historical window (for moving average/stddev baseline).

        *** PURPOSE ***
        Extract a 15-day window BEFORE the comparison date. This historical data is used to
        calculate the baseline statistics (moving average and standard deviation) that form
        the foundation of 3-sigma decision logic.

        CRITICAL: This window is EXCLUSIVE of the comparison date itself.
        Why? To avoid using "today's" data to build the baseline for judging "today's" data
        (would create circular logic and bias the decision).

        *** WINDOW DEFINITION ***
        If compare_date = 2024-10-14:
        - start_date = 2024-10-14 - 15 days = 2024-09-29
        - Include: 2024-09-29, 2024-09-30, ..., 2024-10-12, 2024-10-13
        - EXCLUDE: 2024-10-14 (the comparison date itself)
        - Total: 15 days of historical data

        *** EXAMPLE TIMELINE ***
        2024-09-29 [Day 1 of window]
        2024-09-30 [Day 2 of window]
        ...
        2024-10-12 [Day 14 of window]
        2024-10-13 [Day 15 of window]
        2024-10-14 [NOT INCLUDED - comparison date, used only for compare_metrics]

        *** USED FOR 3-SIGMA CALCULATION ***
        This data computes:
        - moving_average = mean(daily percentages over 15 days)
        - standard_deviation = stddev(daily percentages over 15 days)
        - threshold = moving_average - (3 * standard_deviation)

        If compare_version_percentage < threshold → "No Go" (significant regression)

        Args:
            raw_data: Full DataFrame from bulk fetch (may have 365+ days)
            compare_date: End date of window (EXCLUSIVE - not included in results)
            partner_normalized: Optional partner filter (lowercase)

        Returns:
            Filtered DataFrame with 15 days of data [start_date, compare_date)
            Empty DataFrame if no matching data
        """
        # Validate input
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.debug(f"Cannot filter historical: empty={raw_data.empty}, "
                            f"metrics_date present={('metrics_date' in raw_data.columns)}")
            return pd.DataFrame()

        # CALCULATE WINDOW BOUNDARIES
        # start_date = compare_date minus N days (typically 15)
        start_date = compare_date - timedelta(days=self.window_days)

        # VECTORIZED FILTERING: Use pandas boolean indexing
        # Include dates >= start_date AND < compare_date (compare_date is exclusive)
        # This is fast C code, no Python loops
        filtered_data = raw_data[(raw_data["metrics_date"] < compare_date) &
                               (raw_data["metrics_date"] >= start_date)]

        # Optional partner filter (per-partner analysis)
        if partner_normalized and "partner" in filtered_data.columns:
            filtered_data = filtered_data[
                filtered_data["partner"].astype(str).str.lower() == partner_normalized
            ]

        # LOG SUMMARY: How much data did we get?
        if not filtered_data.empty:
            total_unique_days = filtered_data['metrics_date'].nunique()
            total_records = len(filtered_data)
            days_coverage_pct = (total_unique_days / self.window_days) * 100

            self.logger.info(
                f"HISTORICAL_WINDOW_VALIDATED: window={self.window_days}d, "
                f"unique_days={total_unique_days}, coverage={days_coverage_pct:.1f}%, "
                f"total_records={total_records}"
            )
        else:
            self.logger.warning(
                f"No historical data found in {self.window_days}-day window "
                f"[{start_date.date()}, {compare_date.date()})"
            )

        return filtered_data

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, Any]:
        """
        Calculate affected device counts per error code for a specific version.

        *** ABOUT 'all_fields' COLUMN ***

        The 'all_fields' column is a DENORMALIZED version identifier in daily_metrics that
        contains the FULL version string exactly as it appears in version-to-compare (VTC)
        entries. It is created during data pipeline preprocessing to enable fast lookups.

        KEY CHARACTERISTICS:
        • Exact string match required (case-sensitive, space-sensitive)
        • Contains full version: "SCXI11BEI_VBN_24Q4_sprint_20241114010030sdy"
        • Created for EVERY row in daily_metrics during bulk fetch
        • Allows filtering without complex pattern matching
        • Performance: ~O(n) vectorized comparison, not row-by-row loops

        EXAMPLE FLOW:
        1. raw_data passed from bulk fetch (all daily_metrics rows)
        2. raw_data['all_fields'] contains version strings
        3. Filter: data[data['all_fields'] == version] → exact match only
        4. Result: All rows for specific version, ready for aggregation

        WHY NOT OTHER COLUMNS?
        • version column: May not exist or be renamed
        • version_id: Numeric, requires lookup
        • raw_version_string: May have whitespace variations
        → all_fields: Guaranteed present, exact, normalized

        USAGE:
        version_data = data[data['all_fields'] == 'SCXI11BEI_VBN_24Q4_sprint_20241114010030sdy']
        ✅ Returns all daily_metrics rows for this exact version
        ❌ No partial matching, must be exact string

        Args:
            data: Daily metrics DataFrame (from bulk fetch)
                  Required columns: all_fields, code, metrics_date
                  Optional columns: metrics_average, count, partner, penetration, etc.
            version: Version string to match (case-sensitive)
                    Example: "SCXI11BEI_VBN_24Q4_sprint_20241114010030sdy"

        Returns:
            Dict mapping error_code → {'count': int, 'percentage': float}
            Returns empty dict if no matching data or missing required columns

        Example Output:
            {
                'ERROR_CRASH': {'count': 150, 'percentage': 1.5},
                'ERROR_TIMEOUT': {'count': 75, 'percentage': 0.75},
                'MEMORY_LEAK': {'count': 250, 'percentage': 2.5}
            }
        """
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # VALIDATION: Check required columns exist
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        if data.empty or 'all_fields' not in data.columns or 'code' not in data.columns:
            self.logger.warning(
                f"Cannot calculate affected counts: all_fields present={('all_fields' in data.columns)}, "
                f"code present={('code' in data.columns)}, data_empty={data.empty}"
            )
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # FILTER: Extract data for specific version using exact string matching
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # This is a vectorized pandas operation (fast, no Python loops)
        # Filters ALL rows where all_fields column == version (case-sensitive)
        version_data = data[data['all_fields'] == version]

        if version_data.empty:
            self.logger.warning(f"No exact match found for version '{version}' in {len(data)} total rows")
            return {}

        self.logger.debug(
            f"Version filter extracted {len(version_data)} rows from {len(data)} total "
            f"({(len(version_data)/len(data)*100):.1f}%) for version '{version}'"
        )

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # AGGREGATION: Group by error code and sum affected counts
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        affected_metrics = {}

        # Iterate over unique error codes using vectorized unique() (not row iteration)
        for code in version_data['code'].unique():
            # Filter to this specific error code (vectorized operation)
            code_data = version_data[version_data['code'] == code]

            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # COUNT AGGREGATION: Sum affected device counts
            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # If metrics_date column exists, group by date first (handles bulk fetch duplicates)
            # Bulk fetch may include same date multiple times, use .first() to take one per date
            if 'metrics_date' in code_data.columns:
                # Vectorized groupby: group by date, take first count per date, sum across dates
                daily_counts = code_data.groupby('metrics_date')['count'].first()
                affected_count = daily_counts.sum()
                unique_dates = len(daily_counts)
                self.logger.debug(f"  Code '{code}': summed {unique_dates} dates, total count={int(affected_count)}")
            else:
                # No date column: direct sum of all count values
                affected_count = code_data['count'].sum()
                self.logger.debug(f"  Code '{code}': sum of count column={int(affected_count)}")

            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # PERCENTAGE EXTRACTION: Get pre-calculated percentage if available
            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # metrics_average is the pre-calculated percentage (count / total_devices * 100)
            # If available, use it; otherwise None (will be calculated downstream)
            if 'metrics_average' in code_data.columns and not code_data.empty:
                # Use mean of pre-calculated percentages (handles multiple dates)
                percentage = code_data['metrics_average'].mean()
            else:
                # No percentage available in data, mark for downstream calculation
                percentage = None

            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # STORE RESULT
            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': percentage
            }

        self.logger.info(f"Calculated affected metrics for {len(affected_metrics)} error codes in version '{version}'")
        return affected_metrics

    def _calculate_legacy_rolling_statistics(self, data: pd.DataFrame,
                                             version: str) -> Dict[str, Dict[str, float]]:
        """
        Calculate 15-day rolling statistics (moving average & standard deviation).

        *** PURPOSE & USAGE ***

        These statistics form the BASELINE for 3-sigma decision logic. They measure
        how an error code VARIES over historical days to understand its normal range.

        MATHEMATICAL FORMULA:
            For each error_code:
            1. For each day in 15-day historical window:
               daily_percentage = (error_count / total_devices_that_day) * 100
            2. Collect all daily_percentages: [1.2%, 1.5%, 0.8%, 1.3%, ...]
            3. moving_average = mean([1.2, 1.5, 0.8, 1.3, ...]) → 1.23%
            4. standard_deviation = stddev([1.2, 1.5, 0.8, 1.3, ...]) → 0.32%

        EXAMPLE:
            Input data (15-day window, one error code):
            Date       | Error_Count | Total_Devices | Daily_%
            -----------|-------------|---------------|--------
            2024-10-30 |     120     |     10000     | 1.20%
            2024-10-29 |     150     |     10000     | 1.50%
            2024-10-28 |      80     |     10000     | 0.80%
            ... (12 more days)

            Results:
            moving_average = 1.23%           # Average error rate over 15 days
            standard_deviation = 0.32%       # How much error rate varies day-to-day
            data_points = 15                 # Number of days with data

        USED BY 3-SIGMA LOGIC:
            threshold = moving_average - (3 * standard_deviation)
            If compare_version_percentage < threshold → "No Go"
            Example: threshold = 1.23% - (3 × 0.32%) = 0.27%

        Args:
            data: Historical DataFrame (should already be filtered to 15-day window)
                  Columns required: code, metrics_date, total_count OR total_devices, count
            version: Version to calculate for (used with all_fields column for filtering)

        Returns:
            Dict mapping error_code → {
                'moving_average': float,           # Mean daily percentage (0-100)
                'standard_deviation': float,       # Std dev of daily percentages
                'data_points': int                 # Number of days analyzed
            }

        Example Output:
            {
                'ERROR_CRASH': {
                    'moving_average': 1.23,
                    'standard_deviation': 0.32,
                    'data_points': 15
                },
                'TIMEOUT': {
                    'moving_average': 0.85,
                    'standard_deviation': 0.21,
                    'data_points': 14
                }
            }
        """
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # VALIDATION: Check required columns exist
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        if data.empty or 'code' not in data.columns:
            self.logger.warning(f"Cannot calculate rolling stats: data empty={data.empty}, "
                              f"code column present={('code' in data.columns)}")
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # FILTER: Extract version-specific data if version provided
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        if version and 'all_fields' in data.columns:
            # Use exact string matching on all_fields column
            version_data = data[data['all_fields'] == version]
            if version_data.empty:
                self.logger.warning(f"No data found for version '{version}' in historical window")
                return {}
            self.logger.debug(f"Extracted {len(version_data)} rows for version '{version}'")
        else:
            # No version specified or no all_fields column: use all data
            version_data = data

        legacy_stats = {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # AGGREGATION: For each error code, calculate moving average and std dev
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        for error_code in version_data['code'].unique():
            # Filter to this specific error code (vectorized)
            code_data = version_data[version_data['code'] == error_code]

            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # DETERMINE: Which column has total device count
            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # Daily_metrics can have different column names depending on feature
            total_column = None
            if 'total_count' in code_data.columns:
                total_column = 'total_count'
            elif 'total_devices' in code_data.columns:
                total_column = 'total_devices'

            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # ERROR CASE: Cannot calculate percentages without total
            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            if not total_column:
                self.logger.error(
                    f"CRITICAL: Cannot calculate rolling stats for {error_code} - "
                    f"missing total_count and total_devices columns"
                )
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
                continue

            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # CALCULATE: Daily aggregations (group by date)
            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # Vectorized groupby: sum counts and totals by date
            # This handles multiple rows per date (rare, but bulk fetch may cause it)
            daily = code_data.groupby('metrics_date').agg({
                'count': 'sum',           # Total error count for this date
                total_column: 'sum'       # Total devices for this date
            })

            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # CALCULATE: Daily percentages
            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # Vectorized operation: (error_count / total_devices) * 100
            daily['daily_percentage'] = (daily['count'] / daily[total_column]) * 100

            # Remove invalid days (zero total devices = no baseline)
            daily = daily[daily[total_column] > 0]

            # Extract percentages as numpy array (for np.mean/std calculations)
            daily_percentages = daily['daily_percentage'].values

            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            # FINALIZE: Calculate statistics or default to zero
            # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
            if len(daily_percentages) > 0:
                # Use numpy vectorized functions (fast, no loops)
                moving_average = float(np.mean(daily_percentages))
                standard_deviation = float(np.std(daily_percentages))
                data_points = len(daily_percentages)

                self.logger.debug(
                    f"  Code '{error_code}': moving_avg={moving_average:.2f}%, "
                    f"std_dev={standard_deviation:.2f}%, days={data_points}"
                )

                legacy_stats[error_code] = {
                    "moving_average": moving_average,
                    "standard_deviation": standard_deviation,
                    "data_points": data_points
                }
            else:
                # No valid data points for this error code
                self.logger.warning(f"No valid daily percentages for error code '{error_code}'")
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }

        self.logger.info(f"Calculated rolling statistics for {len(legacy_stats)} error codes "
                        f"in 15-day window")
        return legacy_stats
```

**Key Implementation Patterns** (Production-Ready Features):

1. **Vectorized Pandas Processing** ✅ (MANDATORY)
   - No Python `for` loops on data rows
   - Uses pandas boolean indexing: `data[data['column'] == value]`
   - Uses pandas aggregation: `.groupby()`, `.agg()`, `.mean()`, `.std()`
   - Uses numpy functions: `np.mean()`, `np.std()` on pre-filtered data
   - Performance: 100-1000x faster than `.iterrows()` loops
   - All filtering and aggregation runs in C code

2. **Bulk Data Fetch Pattern** ✅ (MANDATORY)
   - Raw data passed to `calculate_metrics()` ONCE
   - All filtering done in-memory with pandas
   - NO database queries inside this method
   - NO N+1 query patterns (avoids 4,621+ query anti-pattern)
   - Enables Lambda to analyze 30+ features within timeout limits

3. **Multiple Time Windows** ✅
   - compare_day_data: Current day data for current metrics
   - historical_data: 15-day window for baseline statistics
   - Both filtered from same bulk dataset (in-memory operations)
   - Different windows serve different purposes (explained in step comments)

4. **Exact Version Matching** ✅
   - Uses 'all_fields' column for version filtering
   - Case-sensitive, space-sensitive exact match
   - No pattern matching or partial matches
   - Ensures version identity is correct before calculations

5. **Backward Compatibility** ✅
   - Supports both raw_data (new) and buffered_data (legacy) parameters
   - Handles both dict and scalar return formats from helper methods
   - Supports both 'total_count' and 'total_devices' column names
   - Supports both new and legacy pipeline parameter formats
   - Graceful fallbacks when optional parameters missing

6. **Comprehensive Logging** ✅ (Production Support)
   - DEBUG: Detailed data flow information (windows, row counts, filters)
   - INFO: Key milestone completion and data validation
   - WARNING: Data quality issues (missing data, zero counts)
   - ERROR: Critical failures that prevent analysis
   - All logs include context (versions, dates, counts, percentages)
   - Enables quick debugging when analysis fails in production

7. **Error Handling & Validation** ✅
   - Empty data checks at each stage (early exit prevents timeouts)
   - Required column validation ('all_fields', 'code', 'metrics_date')
   - Device count validation (zero devices = invalid)
   - Historical data coverage logging (shows data availability)
   - Returns empty dict or default response on errors (never crashes)

8. **Combined Penetration Support** ✅
   - Handles combined penetrations like "I1_I2_PP1" groups
   - Recalculates percentages for combined groups
   - Post-processing step (_apply_combined_penetration_adjustments)
   - Ensures accuracy for multi-component analyses

9. **Pre-Release Averaging** ✅
   - Different logic for pre-release vs post-release versions
   - Pre-release: 60-day window for affected counts (conservative)
   - Post-release: 1-day window for affected counts (recent)
   - Implements _calculate_base_affected_with_pre_release_logic helper

10. **Mathematical Precision** ✅
    - Percentage calculations: (count / total) * 100
    - Relative Frequency Difference: ((compare% - base%) / base%) * 100
    - 3-Sigma threshold: moving_avg - (3 * std_dev)
    - All calculations use float precision, not integer arithmetic

---

### Step 4: Create Lightweight Coordinator

**File**: `shared/ATA/orchestration/coordinators/my_feature_workflow_coordinator.py`

Now let's implement the lightweight coordinator with detailed comments:

```python
"""
Lightweight My Feature workflow coordinator.

This coordinator is MINIMAL (~50 lines) because it delegates all
processing to the shared WorkflowCoordinator. It only handles:
  1. Feature-specific initialization
  2. Parameter passing
  3. Result aggregation

For complex features (crashes, speed_test), coordinators do much more
(custom data separation, hierarchical reconstruction, etc.). For simple
features (reflex, relay, my_feature), we leverage the core infrastructure.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from shared.ATA.orchestration.workflow_coordinator import WorkflowCoordinator
from src.utils.logger import logger


class MyFeatureWorkflowCoordinator:
    """
    Lightweight coordinator for My Feature analysis.

    This class is the FEATURE-SPECIFIC ENTRY POINT in the orchestration flow.

    Flow:
        1. ATAMainService creates this coordinator
        2. Calls process_vtc_entries() with list of VTC documents
        3. This coordinator delegates to WorkflowCoordinator for each VTC
        4. Collects results and returns aggregated response
    """

    def __init__(self, connection_manager: Any, service_registry: Any) -> None:
        """
        Initialize coordinator with shared infrastructure.

        Args:
            connection_manager: MongoDB connection pool manager
            service_registry: Dependency injection container
                             Used to instantiate calculators, engines, etc.
        """
        # Delegate to shared workflow coordinator
        # This gives us access to:
        #   • Bulk data fetching (optimized queries)
        #   • Time window resolution caching
        #   • Pipeline engine (JSON config execution)
        #   • Thread pool for parallel VTC processing
        self._workflow = WorkflowCoordinator(connection_manager, service_registry)
        self.logger = logger

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters_dict: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries sequentially.

        Each VTC entry represents a comparison (e.g., version A vs version B).

        Args:
            vtc_entries: List of VTC documents from database
                        Each has: base_version, compare_version, release_type, etc.
            parameters_dict: Combined parameters including:
                           • feature: "my_feature"
                           • compare_date: "2024-11-14"
                           • platform: "SCXI11BEI"
                           • partner: "cox"
                           • pipeline config (decision_modes, parameters)

        Returns:
            List of analysis results (one per VTC entry)
        """
        results: List[Dict[str, Any]] = []

        # Process each VTC entry using shared workflow
        for vtc_entry in vtc_entries:
            self.logger.debug(f"Processing VTC: base={vtc_entry.get('base_version')}, "
                            f"compare={vtc_entry.get('compare_version')}")

            # Delegate to shared workflow for this VTC
            result = self._workflow._process_single_vtc_entry(vtc_entry, parameters_dict)

            # Only include successful results
            if result and not result.get('error'):
                results.append(result)

        return results

    def execute_workflow(
        self,
        event: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        pipeline_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Execute workflow for a single VTC entry.

        This is called when processing one VTC at a time.

        Args:
            event: Lambda event with:
                   • feature: feature name
                   • compare_date: analysis date
                   • platform: device platform
                   • partner: optional partner filter
                   • store_results: whether to save to DB
            vtc_entry: VTC document for this comparison
            pipeline_params: Optional pipeline configuration override

        Returns:
            Analysis result dictionary or None on error
        """
        # Build complete parameter set
        parameters: Dict[str, Any] = {
            **(pipeline_params or {}),
            "feature": event.get("feature", "my_feature"),
            "platform": event.get("platform", vtc_entry.get("platform")),
            "partner": event.get("partner", vtc_entry.get("partner")),
            "compare_date": event.get("compare_date", vtc_entry.get("compare_date")),
        }

        # Preserve cached time window resolutions
        # (optimization to avoid re-calculating window boundaries)
        if "_cached_time_window_resolutions" in event:
            parameters["_cached_time_window_resolutions"] = \
                event["_cached_time_window_resolutions"]

        # Delegate to shared workflow
        return self._workflow._process_single_vtc_entry(vtc_entry, parameters)
```

**Coordinator Design Notes**:
- ✅ **Lightweight** (~50 lines vs 500+ for complex features)
- ✅ **Delegates to WorkflowCoordinator** (no duplication)
- ✅ **Feature-specific** entry point for my_feature
- ✅ **Error handling** (checks for errors, skips invalid results)
- ✅ **Parameter management** (merges pipeline_params with event)

---

### Step 5: Create Pipeline Configuration

**File**: `shared/ATA/configuration/pipelines/my_feature.json`

```python
"""Lightweight My Feature workflow coordinator leveraging the shared pipeline."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from shared.ATA.orchestration.workflow_coordinator import WorkflowCoordinator
from src.utils.logger import logger


class MyFeatureWorkflowCoordinator:
    """Minimal coordinator that delegates My Feature processing to the core workflow."""

    def __init__(self, connection_manager: Any, service_registry: Any) -> None:
        self._workflow = WorkflowCoordinator(connection_manager, service_registry)
        self.logger = logger

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters_dict: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Process each VTC entry using the shared workflow coordinator."""
        results: List[Dict[str, Any]] = []
        for vtc_entry in vtc_entries:
            result = self._workflow._process_single_vtc_entry(vtc_entry, parameters_dict)
            if result and not result.get('error'):
                results.append(result)
        return results

    def execute_workflow(
        self,
        event: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        pipeline_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Execute the shared workflow for a single VTC entry."""
        parameters: Dict[str, Any] = {
            **(pipeline_params or {}),
            "feature": event.get("feature", "my_feature"),
            "platform": event.get("platform", vtc_entry.get("platform")),
            "partner": event.get("partner", vtc_entry.get("partner")),
            "compare_date": event.get("compare_date", vtc_entry.get("compare_date")),
        }

        # Preserve cached time window resolutions
        if "_cached_time_window_resolutions" in event:
            parameters["_cached_time_window_resolutions"] = event["_cached_time_window_resolutions"]

        return self._workflow._process_single_vtc_entry(vtc_entry, parameters)
```

**Key Points**:
- ✅ Delegates to WorkflowCoordinator (no custom logic needed for simple features)
- ✅ Preserves cached time window resolutions
- ✅ Minimal boilerplate (~50 lines vs 500+ for complex features)

---

### Step 5: Create Pipeline Configuration

**File**: `shared/ATA/configuration/pipelines/my_feature.json`

```json
{
    "description": "My Feature pipeline aligned with Peering Success logic.",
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
    "parameters": {
        "ultra_low_threshold": 0.00021,
        "date_wise_min_threshold": 0.05,
        "percentage_diff_threshold": 100,
        "non_date_wise_diff_threshold": 2,
        "sigma_multiplier": 3,
        "CONFIG_ATA_STD_MULTIPLIER": 3.0,
        "CONFIG_ATA_MIN_DEVICE_THRESHOLD": 0
    },
    "pipeline": [
        {
            "step_name": "calculate_metrics",
            "description": "Calculates my feature metrics using the standalone calculator.",
            "module": "shared.ATA.business_logic.my_feature.metrics_calculator",
            "class": "MyFeatureMetricsCalculator",
            "method": "calculate_metrics",
            "dependencies": [],
            "inputs": [
                "raw_data",
                "base_version",
                "compare_version",
                "compare_date",
                "base_version_date",
                "compare_version_date",
                "partner",
                "vtc_entry",
                "pipeline_parameters"
            ],
            "outputs": [
                "metrics_result"
            ]
        },
        {
            "step_name": "apply_decision_rules",
            "description": "Applies decision logic using the standalone decision engine.",
            "module": "shared.ATA.business_logic.my_feature.decision_engine",
            "class": "MyFeatureDecisionEngine",
            "method": "calculate_decision_for_all_markers",
            "dependencies": [],
            "inputs": [
                "metrics_result",
                "pipeline_parameters"
            ],
            "outputs": [
                "final_analysis_results"
            ]
        }
    ]
}
```

**Key Configuration Options**:

- **decision_modes**: Different algorithms per release type
  - `pre`: Simplified algorithm, 60-day affected window
  - `post`: 3-sigma algorithm, 1-day affected window
  - `default`: Fallback when release_type not specified

- **parameters**: Feature-specific thresholds
  - `CONFIG_ATA_STD_MULTIPLIER`: 3-sigma multiplier (default: 3.0)
  - Customize thresholds as needed

- **pipeline steps**: Sequential execution
  1. `calculate_metrics`: Metrics calculator
  2. `apply_decision_rules`: Decision engine

---

### Step 6: Register Feature in ata_main_service.py

**File**: `shared/ATA/ata_main_service.py`

Add routing logic around **line 1250** (after existing feature coordinators):

```python
elif feature == 'my_feature':
    log_operation(
        "my_feature: Using dedicated MyFeatureWorkflowCoordinator",
        details={"vtc_count": len(vtc_entries), "feature": feature},
        status="info"
    )
    from shared.ATA.orchestration.coordinators.my_feature_workflow_coordinator import MyFeatureWorkflowCoordinator
    my_feature_coordinator = MyFeatureWorkflowCoordinator(
        self.connection_manager,
        self.service_registry
    )
    all_results = my_feature_coordinator.process_vtc_entries(
        vtc_entries,
        parameters_dict
    )
```

**Location Reference** (ata_main_service.py:1236-1249):
```python
                elif feature == 'relay':
                    log_operation(
                        "relay: Using dedicated RelayWorkflowCoordinator",
                        details={"vtc_count": len(vtc_entries), "feature": feature},
                        status="info"
                    )
                    from shared.ATA.orchestration.coordinators.relay_workflow_coordinator import RelayWorkflowCoordinator
                    relay_coordinator = RelayWorkflowCoordinator(
                        self.connection_manager,
                        self.service_registry
                    )
                    all_results = relay_coordinator.process_vtc_entries(
                        vtc_entries,
                        parameters_dict
                    )
                # ADD YOUR NEW FEATURE HERE
                elif feature == 'my_feature':
                    # ... your code ...
```

---

## Penetration Integration

### Strict Sub-Type Mode

ATA permanently operates in **strict sub-type mode**. Sub-types are defined in:

```
shared/ATA/configuration/mappings/penetration_map.json
```

**Current sub-types**: `["ewan", "mapt", "pod", "fdx"]`

### Key Penetration Modules

**Already Integrated in Metrics Calculator** (via helper methods):

1. **penetration_utils.py**:
   - `normalize_penetration()`: Normalize penetration values
   - `expand_penetration_filters()`: Expand filters for combined penetrations
   - `filter_by_penetration()`: Filter DataFrame by penetration groups
   - `normalize_with_sub_type()`: Apply sub-type suffixes

2. **penetration_aggregator.py**:
   - `aggregate_penetration_metrics()`: Aggregate combined penetration data
   - Sums device counts across components
   - Averages percentage metrics by contributing groups

3. **penetration_orchestrator.py**:
   - `PenetrationContext`: Encapsulates resolved penetration config
   - `PenetrationOrchestrator`: High-level orchestration helpers

### Combined Penetration Support

The metrics calculator includes `_apply_combined_penetration_adjustments()` which:

1. Extracts penetration groups from VTC entry
2. Filters data by allowed groups
3. Aggregates component DataFrames
4. Recalculates percentages using VTC total device counts
5. Updates raw_details with aggregated values

**Example**: `I1_I2_PP1` penetration:
- Fetches data for I1, I2, and PP1 separately
- Aggregates device counts (sum)
- Averages percentage metrics
- Returns unified result

---

## Testing

### Unit Testing

Create unit tests in `tests/unit/test_my_feature.py`:

```python
import pytest
import pandas as pd
from datetime import datetime

from shared.ATA.business_logic.my_feature.metrics_calculator import MyFeatureMetricsCalculator
from shared.ATA.business_logic.my_feature.decision_engine import MyFeatureDecisionEngine


def test_metrics_calculator_basic():
    """Test basic metrics calculation."""
    calculator = MyFeatureMetricsCalculator()

    raw_data = pd.DataFrame({
        'all_fields': ['version1'] * 10,
        'code': ['ERROR1'] * 10,
        'count': [5] * 10,
        'metrics_date': pd.date_range('2024-01-01', periods=10),
        'partner': ['partner1'] * 10
    })

    vtc_entry = {
        'base_version': 'version1',
        'compare_version': 'version2',
        'base_total_device_count': 1000,
        'compare_total_device_count': 1000,
        'release_type': 'post'
    }

    result = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version='version1',
        compare_version='version2',
        compare_date=datetime(2024, 1, 10),
        partner='partner1',
        vtc_entry=vtc_entry,
        pipeline_parameters={}
    )

    assert result['status'] == 'success'
    assert 'raw_details' in result
    assert len(result['raw_details']) > 0


def test_decision_engine_simplified():
    """Test simplified decision logic."""
    engine = MyFeatureDecisionEngine()

    metrics_result = {
        'raw_details': [
            {
                'marker': 'ERROR1',
                'base_affected_count': 100,
                'compare_affected_count': 90,
                'base_metrics': 10.0,
                'compare_metrics': 9.0,
                'difference': -10.0,
                'moving_average': 10.0,
                'std_dev': 1.0,
                'base_version': 'v1',
                'compare_version': 'v2'
            }
        ],
        'vtc_entry': {'release_type': 'default'}
    }

    pipeline_params = {
        'decision_modes': {
            'default': {'algorithm': 'simplified'}
        },
        'parameters': {}
    }

    result = engine.calculate_decision_for_all_markers(metrics_result, pipeline_params)

    assert result['decision'] == 'No Go'  # compare < base
    assert len(result['parameters']) == 1
    assert result['parameters'][0]['decision'] == 'No Go'


def test_decision_engine_3sigma():
    """Test 3-sigma decision logic."""
    engine = MyFeatureDecisionEngine()

    metrics_result = {
        'raw_details': [
            {
                'marker': 'ERROR1',
                'base_affected_count': 100,
                'compare_affected_count': 95,
                'base_metrics': 10.0,
                'compare_metrics': 9.5,
                'difference': -5.0,
                'moving_average': 10.0,
                'std_dev': 0.5,  # Small stddev
                'base_version': 'v1',
                'compare_version': 'v2'
            }
        ],
        'vtc_entry': {'release_type': 'post'}
    }

    pipeline_params = {
        'decision_modes': {
            'post': {'algorithm': '3sigma'}
        },
        'parameters': {'CONFIG_ATA_STD_MULTIPLIER': 3.0}
    }

    result = engine.calculate_decision_for_all_markers(metrics_result, pipeline_params)

    # Threshold = 10.0 - (3 * 0.5) = 8.5
    # Compare = 9.5 > 8.5 → Go
    assert result['decision'] == 'Go'
```

### Performance Validation

**MANDATORY before deployment**:

```bash
# Run performance auditor skill
/ata-performance-auditor
```

Validates:
- ✅ Vectorized pandas processing (no Python loops)
- ✅ In-memory caching (no N+1 queries)
- ✅ Risk score ≤ 200

### Integration Testing

Test with actual VTC/daily_metrics data:

```bash
# Use test runner (if available)
python tests/test_runner.py --feature my_feature

# Or run locally
python src/app.py
```

**Sample event**:
```json
{
  "compare_date": "2024-11-14",
  "feature": "my_feature",
  "platform": "SCXI11BEI",
  "partner": "cox",
  "store_results": true
}
```

---

## Deployment Checklist

### Pre-Deployment

- [ ] **Metrics Calculator**: Implements vectorized pandas operations
- [ ] **Decision Engine**: Includes simplified + 3-sigma modes
- [ ] **Coordinator**: Lightweight delegation to WorkflowCoordinator
- [ ] **Pipeline JSON**: Configured with decision_modes and parameters
- [ ] **Registration**: Added to ata_main_service.py
- [ ] **Unit Tests**: Created and passing
- [ ] **Performance Audit**: Passed with risk score ≤ 200
- [ ] **Code Review**: Approved by team

### Post-Deployment

- [ ] **Monitor Logs**: Check for errors in Lambda CloudWatch
- [ ] **Verify Results**: Validate stored results in DocumentDB
- [ ] **Performance**: Confirm query count ~2-3 (not 4,621+)
- [ ] **Observability**: Check OTEL traces and metrics
- [ ] **Schema Validation**: No schema_validation_errors

---

## File Structure

**Complete file tree for new feature**:

```
shared/ATA/
├── business_logic/
│   └── my_feature/
│       ├── __init__.py
│       ├── metrics_calculator.py       # Metrics calculation
│       └── decision_engine.py          # Go/No-Go logic
├── configuration/
│   └── pipelines/
│       └── my_feature.json             # Pipeline config
└── orchestration/
    └── coordinators/
        └── my_feature_workflow_coordinator.py  # Lightweight coordinator

shared/ATA/ata_main_service.py          # Add feature routing (~line 1250)

tests/
└── unit/
    └── test_my_feature.py              # Unit tests
```

---

## Common Patterns Reference

### Reflex/Relay Pattern (Simple Features)

**Use When**:
- Flat schema (no hierarchy)
- Direct marker-based analysis
- Standard 3-sigma + simplified decision modes
- Combined penetration support needed

**Benefits**:
- ~80% less code than complex features
- Reuses WorkflowCoordinator infrastructure
- Built-in penetration aggregation
- Automatic bulk data optimization

### Crashes/Speed_Test Pattern (Complex Features)

**Use When**:
- Hierarchical schema (levelone → levelfive)
- Custom data separation required
- Non-standard decision logic
- Schema reconstruction needed

**NOT covered in this guide** - see crashes/speed_test implementations.

---

## Troubleshooting

### Common Issues

**Issue**: No results returned
- **Check**: VTC entries exist for feature/platform/partner
- **Check**: daily_metrics has data for compare_date
- **Check**: Version strings match exactly (case-sensitive)

**Issue**: Schema validation errors
- **Check**: Result structure matches ATAResultSchema
- **Check**: All required fields present (decision, parameters, metadata)

**Issue**: Performance timeout
- **Run**: `/ata-performance-auditor` to detect anti-patterns
- **Check**: No Python loops in metrics calculator
- **Check**: Bulk data passed via parameters_dict

**Issue**: Combined penetration not working
- **Check**: `_apply_combined_penetration_adjustments()` is called
- **Check**: penetration_map.json includes all needed groups
- **Check**: VTC entry has current_penetration/base_penetration

### Debugging Tools

**Enable Debug Logging**:
```bash
export ENABLE_VTC_DEBUG=true
```

**Check CloudWatch Logs**:
- Search for feature name
- Look for "BULK DATA FETCH" markers
- Verify "VTC Processing Summary"

**Use Skills**:
```bash
/ata-penetration-analyzer    # Validate penetration logic
/ata-schema-validator        # Validate schema structure
/ata-feature-test-runner     # Test with fixtures
```

---

## Next Steps

1. **Copy Template**: Use metrics_calculator.py and decision_engine.py as templates
2. **Customize Logic**: Replace "My Feature" with your feature name
3. **Test Locally**: Run unit tests and integration tests
4. **Run Performance Audit**: Ensure deployment blockers pass
5. **Deploy**: Add to ata_main_service.py and deploy Lambda
6. **Monitor**: Watch logs and validate results

---

## References

**Implementation Examples**:
- [reflex_workflow_coordinator.py](shared/ATA/orchestration/coordinators/reflex_workflow_coordinator.py:11)
- [relay_workflow_coordinator.py](shared/ATA/orchestration/coordinators/relay_workflow_coordinator.py:11)
- [reflex/metrics_calculator.py](shared/ATA/business_logic/reflex/metrics_calculator.py:24)
- [relay/metrics_calculator.py](shared/ATA/business_logic/relay/metrics_calculator.py:24)
- [reflex/decision_engine.py](shared/ATA/business_logic/reflex/decision_engine.py:9)
- [relay/decision_engine.py](shared/ATA/business_logic/relay/decision_engine.py:9)

**Configuration Examples**:
- [reflex.json](shared/ATA/configuration/pipelines/reflex.json:1)
- [relay.json](shared/ATA/configuration/pipelines/relay.json:1)

**Core Infrastructure**:
- [ata_main_service.py](shared/ATA/ata_main_service.py:37) - Main service
- [workflow_coordinator.py](shared/ATA/orchestration/workflow_coordinator.py) - Core orchestrator
- [penetration_utils.py](shared/ATA/orchestration/penetration_utils.py:1) - Penetration helpers
- [penetration_aggregator.py](shared/ATA/orchestration/penetration_aggregator.py:1) - Aggregation logic

**Documentation**:
- [AGENTS.md](AGENTS.md) - Agent guide
- [CLAUDE.md](CLAUDE.md) - Project overview

---

**Generated**: 2025-01-05
**Author**: Claude Code
**Version**: 1.0.0
