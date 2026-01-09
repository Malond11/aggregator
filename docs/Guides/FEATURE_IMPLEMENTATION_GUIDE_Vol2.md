# Complete Feature Implementation Guide for ATA

This guide provides **detailed, step-by-step implementation** for adding a new simple feature (flat schema) to ATA, using the **reflex/relay pattern**. Each file has complete code samples with comprehensive comments.

**Example Feature**: `my_feature`

---

## 🚀 Recommended Usage (READ THIS FIRST!)

**This guide has two companion documents - use them together:**

### **Document 1: ADD_NEW_FEATURE_GUIDE.md**
- **Purpose**: Understand concepts, algorithms, and decision logic
- **Best for**: Learning "why" things work
- **Contains**: Prerequisites, architecture, decision algorithms, penetrations, performance guardrails
- **Read first** to understand the system

### **Document 2: FEATURE_IMPLEMENTATION_GUIDE.md** ← You are here
- **Purpose**: Step-by-step implementation with complete code
- **Best for**: Actually building the feature
- **Contains**: FILE-BY-FILE breakdown, code templates, test examples, deployment checklist
- **Use second** as your action checklist

### **Recommended Reading Flow:**

```
1. Open ADD_NEW_FEATURE_GUIDE.md first
   ↓
2. Read: Prerequisites, Architecture, Decision Algorithms (IMPORTANT!)
   ↓
3. When you understand concepts → Open THIS document (FEATURE_IMPLEMENTATION_GUIDE.md)
   ↓
4. Read: Quick Reference (files to create)
   ↓
5. Implement FILE-BY-FILE in order:
   • FILE #1: metrics_calculator.py ← Copy code from here
   • FILE #2: decision_engine.py ← Copy code from here
   • FILE #3: pipeline.json ← Copy template from here
   • FILE #4: coordinator ← Copy code from here
   • FILE #5: Register in ata_main_service.py ← Copy snippet from here
   • FILE #6: Test data ← Create following examples here
   ↓
6. When confused about "why" an algorithm works → Go back to ADD_NEW_FEATURE_GUIDE.md
   ↓
7. Run tests & deployment checks (at the end of this document)
```

---

## Quick Reference: Files to Create

```
shared/ATA/
├── business_logic/
│   └── my_feature/
│       ├── __init__.py
│       ├── metrics_calculator.py         ← FILE #1 (670 lines)
│       └── decision_engine.py            ← FILE #2 (200 lines)
├── configuration/
│   └── pipelines/
│       └── my_feature.json               ← FILE #3 (60 lines)
└── orchestration/
    └── coordinators/
        └── my_feature_workflow_coordinator.py  ← FILE #4 (100 lines)

shared/ATA/ata_main_service.py             ← FILE #5 (modify 10 lines)
tests/test_data/my_feature/                ← FILE #6 (test data)
```

---

## FILE #1: metrics_calculator.py

**Path**: `shared/ATA/business_logic/my_feature/metrics_calculator.py`

**Purpose**: Calculate metrics (affected counts, percentages, moving averages, std dev) for each error code

**Input**: raw_data (DataFrame), versions, VTC entry, pipeline config
**Output**: Dictionary with `raw_details` list containing per-marker metrics

**Size**: ~670 lines of code

### 1.1: Imports Section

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
# PANDAS & NUMPY - Data Processing (MANDATORY for performance)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

import pandas as pd  # DataFrame operations (vectorized - no loops!)
import numpy as np   # Numerical operations: mean(), std()
# Why: ATA MUST use vectorized operations for performance
# Wrong: for row in df.iterrows(): ...
# Right: df[df['column'] == value]  # Vectorized filtering

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# DATETIME - Time Window Management
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

from datetime import datetime, timedelta
# Why: Calculate 15-day historical windows
# Usage: timedelta(days=15) for backward window, datetime conversions

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TYPE HINTS - Code Quality
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

from typing import Dict, Any, Optional, Iterable, List, Tuple
# Why: IDE autocompletion + static type checking
# Example: def calculate_metrics(...) -> Dict[str, Any]:

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# LOGGING - Observability
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

import logging
# Why: Emit logs to CloudWatch for debugging/monitoring

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ATA FRAMEWORK IMPORTS - Core Infrastructure
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

from ...observability.performance_profiler import profile_operation
# What: Decorator for OpenTelemetry tracing
# Why: Track execution time + MANDATORY for performance audit
# Usage: @profile_operation("metrics_calculation", metadata={"component": "my_feature"})

from shared.ATA.orchestration.penetration_utils import (
    expand_penetration_filters,    # Expand: "I1_I2" → ["I1", "I2"]
    filter_by_penetration,         # Filter DataFrame by penetration groups
)
# Why: Support for strict penetration sub-type mode
# Usage: Required for combined penetrations (e.g., I1_I2_PP1)

from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
# What: Aggregate component DataFrames for combined penetrations
# Why: Combine metrics from I1 + I2 + PP1 into single result
# Usage: aggregate_penetration_metrics(component_frames, total_devices, 'my_feature')

from src.utils.logger import logger, log_operation
# What: ATA-specific logging with structured fields
# Why: Logs include correlation_id, service_name, timestamps
# Usage: log_operation("Description", details={"key": "value"}, status="info")
```

### 1.2: Class Initialization

```python
class MyFeatureMetricsCalculator:
    """
    Calculates metrics for My Feature using 3-sigma statistical methodology.

    STATELESS: No global state. All data passed via parameters.
    This enables parallel execution (ThreadPoolExecutor safety).

    Entry Point: calculate_metrics() method
    """

    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize calculator.

        Args:
            logger: Logger instance (default: standard Python logger)
            time_window: Historical window days (default: 15 for 3-sigma)
                        Configurable via pipeline JSON

        Note: time_window is NOT hardcoded - respects pipeline configuration
        """
        self.window_days = time_window
        self.logger = logger or logging.getLogger(__name__)
        self._window_summary = None  # Stores daily breakdown for logging

    @staticmethod
    def _normalize_partner(partner: Optional[str]) -> Optional[str]:
        """
        Normalize partner to lowercase.

        WHY: Database partner values may have inconsistent casing
             (ComCast, comcast, COMCAST all appear in production data)

        Args:
            partner: Raw partner string (may be None or mixed case)

        Returns:
            Lowercase partner or None

        Example:
            "ComCast" → "comcast"
            None → None
            "  COMCAST  " → "comcast"
        """
        if partner is None:
            return None
        partner_normalized = str(partner).strip().lower()
        return partner_normalized or None
```

### 1.3: Main Entry Point - calculate_metrics()

```python
    @profile_operation("metrics_calculation",
                      metadata={"component": "my_feature_calculator"})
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
        MAIN ENTRY POINT for metrics calculation.

        Called by PipelineEngine via dynamic module loading.

        *** PERFORMANCE NOTES (MANDATORY) ***
        ✓ raw_data is passed ONCE (bulk fetch, not N+1 queries)
        ✓ All filtering done in-memory with pandas vectorization
        ✓ No database queries inside this method
        ✓ Uses @profile_operation decorator for OTEL tracing

        Args:
            raw_data: DataFrame with daily_metrics (passed from WorkflowCoordinator bulk fetch)
                      Columns: [all_fields, code, count, metrics_date, partner, total_count]
                      This is the ONLY data source - use it efficiently!

            base_version: Base version string (exact match required)
                         Example: "SCXI11BEI_VBN_24Q4_sprint_20241113010031sdy"

            compare_version: Compare version string
                            Example: "SCXI11BEI_VBN_24Q4_sprint_20241114010030sdy"

            compare_date: Target comparison date (str or datetime)
                         Used to select current-day data
                         Also used as anchor for 15-day historical window

            base_version_date: Optional specific date for base analysis
                              If None, uses compare_date

            compare_version_date: Optional specific date for compare analysis
                                 If None, uses compare_date

            partner: Optional partner filter (e.g., "cox", "comcast")
                    Used to filter both base and compare data

            vtc_entry: VTC document containing:
                      - base_total_device_count: Total devices on base version
                      - compare_total_device_count: Total devices on compare version
                      - release_type: "pre" or "post" (determines decision algorithm)
                      - platform, partner, base_version, compare_version

            pipeline_parameters: Configuration from pipeline JSON:
                      - affected_device_count_window: 60 for pre-release, 1 for post-release
                      - statistical_analysis_window: Always 15 days (3-sigma)
                      - CONFIG_ATA_STD_MULTIPLIER: 3.0 (or custom)
                      - Other feature-specific thresholds

            buffered_data: Legacy fallback (use raw_data if provided)
            device_count_map: Deprecated (use vtc_entry instead)
            group: Penetration group (if filtering to specific penetration)

        Returns:
            Dict with structure:
            {
                "raw_details": [
                    {
                        "marker": "ERROR_CODE_1",
                        "base_affected_count": 150,
                        "compare_affected_count": 120,
                        "base_metrics": 1.5,         # Percentage
                        "compare_metrics": 1.2,      # Percentage
                        "difference": -20.0,         # R.Freq.Diff
                        "moving_average": 1.45,      # 15-day mean
                        "std_dev": 0.15,            # 15-day stddev
                        "base_moving_average": 1.45,
                        "base_standard_deviation": 0.15,
                        "base_total_device_count": 10000,
                        "compare_total_devices": 10000,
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

        Raises:
            ValueError: If raw_data and buffered_data both missing
        """

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 1: Parameter Compatibility & Validation
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Handle backward compatibility with legacy callers
        if buffered_data is not None and raw_data is None:
            raw_data = buffered_data
        elif raw_data is None:
            raise ValueError("Either raw_data or buffered_data must be provided")

        # Ensure pipeline_parameters exists (may be empty dict)
        if pipeline_parameters is None:
            pipeline_parameters = {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 2: Extract Time Windows from Pipeline Config
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Release type determines decision algorithm (simplified vs 3-sigma)
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        # NEW: Separate windows for different purposes
        if 'affected_device_count_window' in pipeline_parameters:
            # Pre-releases: use 60-day window for averaging base affected counts
            # Post-releases: use 1-day window (current day only)
            self.affected_window_days = pipeline_parameters.get('affected_device_count_window',
                                                                60 if release_type == 'pre' else 1)
            # Statistical analysis always uses 15-day window (3-sigma requirement)
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
            self.window_days = self.statistical_window_days
            self.logger.info(f"Using split windows: affected={self.affected_window_days} days, "
                           f"statistical={self.statistical_window_days} days (release_type='{release_type}')")
        else:
            # Fallback to legacy single time_window config
            time_window_days = pipeline_parameters.get('time_window', 15)
            if release_type == 'pre':
                self.affected_window_days = time_window_days
                self.statistical_window_days = 15
            else:
                self.affected_window_days = 1
                self.statistical_window_days = time_window_days
            self.window_days = self.statistical_window_days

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

        # Ensure metrics_date column exists and is datetime type
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning("No 'metrics_date' column found in data")
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 5: Extract Device Counts (Phase 1: From VTC Entry)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Phase 1 (PREFERRED): Extract directly from VTC entry
        # Why? VTC knows exact device counts per penetration group
        if vtc_entry:
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"Phase 1 VTC device count - Base: {base_total_device_count}, "
                           f"Compare: {compare_total_device_count}")
        # Phase 2 (FALLBACK): Legacy device_count_map
        elif device_count_map:
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"Legacy device_count_map extraction")
        # Error case
        else:
            self.logger.error("No device count source available")
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 6: Validate Device Counts (Non-Zero Check)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(f"Zero device counts: base={base_total_device_count}, "
                              f"compare={compare_total_device_count}")
            return {}

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 7: Normalize Partner & Filter Data
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        partner_normalized = self._normalize_partner(partner)

        # Separate data for current day vs historical (last 15 days)
        compare_day_data = self._filter_compare_day_data(raw_data, compare_date, partner_normalized)
        historical_data = self._filter_historical_data(raw_data, compare_date, partner_normalized)

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 8: Calculate Affected Counts & Historical Statistics
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        # Base: Use pre-release averaging if needed (60-day window)
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data, compare_day_data, base_version, vtc_entry, compare_date
        )

        # Compare: Always use current day only
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)

        # Historical: 15-day moving average & stddev (for 3-sigma)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 9: Build raw_details List
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))

        raw_details = []

        for error_code in all_error_codes:
            # Extract counts for this error code
            base_metrics = base_affected_counts_current.get(error_code, {})
            compare_metrics = compare_affected_counts_current.get(error_code, {})

            # Handle both dict and scalar formats
            if isinstance(base_metrics, dict):
                base_affected_count = base_metrics.get('count', 0)
            else:
                base_affected_count = base_metrics

            if isinstance(compare_metrics, dict):
                compare_affected_count = compare_metrics.get('count', 0)
            else:
                compare_affected_count = compare_metrics

            # Historical stats
            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average = base_stats.get("moving_average", 0.0)
            base_std_dev = base_stats.get("standard_deviation", 0.0)

            # Calculate percentages
            base_percentage = (base_affected_count / base_total_device_count) * 100 \
                            if base_total_device_count > 0 else 0.0
            compare_percentage = (compare_affected_count / compare_total_device_count) * 100 \
                               if compare_total_device_count > 0 else 0.0

            # Calculate R.Freq.Diff (relative frequency difference)
            r_freq_diff = ((compare_percentage - base_percentage) / base_percentage) * 100 \
                        if base_percentage > 0 else 0.0

            raw_details.append({
                "marker": error_code,
                "base_affected_count": base_affected_count,
                "compare_affected_count": compare_affected_count,
                "base_metrics": base_percentage,
                "compare_metrics": compare_percentage,
                "difference": r_freq_diff,
                "moving_average": base_moving_average,
                "std_dev": base_std_dev,
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_std_dev,
                "base_total_device_count": base_total_device_count,
                "compare_total_devices": compare_total_device_count,
                "base_version": base_version,
                "compare_version": compare_version,
                "calculation_mode": "legacy"
            })

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 10: Build Result Object
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

        total_data_days = len(raw_data['metrics_date'].dropna().unique()) \
                        if 'metrics_date' in raw_data.columns else 0

        result: Dict[str, Any] = {
            "raw_details": raw_details,
            "base_total_device_count": base_total_device_count,
            "compare_total_device_count": compare_total_device_count,
            "base_version": base_version,
            "compare_version": compare_version,
            "analysis_days_available": total_data_days,
            "calculation_mode": "legacy",
            "vtc_entry": vtc_entry or {},
            "status": "success"
        }

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # STEP 11: Apply Combined Penetration Adjustments (if applicable)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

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

        return result if result.get("status") != "no_data" else result
```

### 1.4: Helper Methods

Due to length constraints, refer to the original guide (Section 3.5) for complete helper method implementations:
- `_filter_compare_day_data()` - Filter to current day
- `_filter_historical_data()` - Filter to 15-day window
- `_calculate_affected_counts()` - Count affected devices per error code
- `_calculate_legacy_rolling_statistics()` - Calculate 15-day moving average & stddev
- `_calculate_base_affected_with_pre_release_logic()` - Handle pre-release averaging
- `_apply_combined_penetration_adjustments()` - Recalculate for combined penetrations

---

## FILE #2: decision_engine.py

**Path**: `shared/ATA/business_logic/my_feature/decision_engine.py`

**Purpose**: Implement Go/No-Go decision logic (simplified vs 3-sigma)

**Input**: metrics_result (from metrics_calculator), pipeline_parameters
**Output**: Decision per marker + overall decision

**Size**: ~250 lines of code

### 2.1: Class Structure & Imports

```python
"""My Feature decision engine implementing feature-specific decision logic."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import logging


class MyFeatureDecisionEngine:
    """
    Handles My Feature Go/No-Go determinations.

    Supports two decision modes (configurable per release_type):
    1. SIMPLIFIED: compare_percentage >= base_percentage → Go
    2. 3-SIGMA: Statistical analysis using threshold + drop + minimum checks

    Entry Point: calculate_decision_for_all_markers() method
    """

    def __init__(self, logger: Optional[Any] = None) -> None:
        """
        Initialize decision engine.

        Args:
            logger: Logger instance (default: Python logger)
        """
        self.logger = logger or logging.getLogger(__name__)
        self.decision_mode: Optional[str] = None  # Set by calculate_decision_for_all_markers()
```

### 2.2: Main Entry Point

```python
    def calculate_decision_for_all_markers(
        self,
        metrics_result: Dict[str, Any],
        pipeline_parameters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Calculate Go/No-Go decision for all error markers.

        ENTRY POINT called by PipelineEngine after metrics calculation.

        Args:
            metrics_result: Output from MyFeatureMetricsCalculator
                           Contains: raw_details, vtc_entry, device counts, etc.

            pipeline_parameters: Configuration from pipeline JSON:
                           - decision_modes: Config per release_type (pre/post/default)
                           - decision_mode_field: VTC field determining mode (usually "release_type")
                           - parameters: Feature-specific thresholds (CONFIG_ATA_STD_MULTIPLIER, etc.)

        Returns:
            {
                "decision": "Go" | "No Go",
                "parameters": [
                    {
                        "marker": "ERROR_CODE_1",
                        "decision": "Go" | "No Go",
                        "reasoning": "compare_greater_than_or_equal_base" | ...,
                        "decision_metrics": {...},
                        "base_version": "v1.0.0",
                        "compare_version": "v1.0.1",
                        ...
                    }
                ],
                "metadata": {
                    "decision_mode": "simplified" | "3sigma",
                    "algorithm": "...",
                    "release_type": "pre" | "post" | "default",
                    "total_markers": 5,
                    "no_go_markers": 1,
                    ...
                }
            }
        """
        if pipeline_parameters is None:
            pipeline_parameters = {}

        parameters = pipeline_parameters.get("parameters", {})

        # Extract metrics result (handle nested structure)
        if isinstance(metrics_result, dict):
            actual_metrics = metrics_result.get("metrics_result", metrics_result)
        else:
            self.logger.error("Invalid metrics_result type: %s", type(metrics_result))
            return self._create_error_response("Invalid metrics result format")

        raw_details = actual_metrics.get("raw_details", [])
        if not raw_details:
            self.logger.warning("No raw details found in metrics result")
            return self._create_no_data_response()

        # Extract VTC entry and decision configuration
        vtc_entry = actual_metrics.get("vtc_entry", {})
        decision_modes = pipeline_parameters.get("decision_modes", {})
        decision_mode_field = pipeline_parameters.get("decision_mode_field", "release_type")

        # Determine which mode to use (pre/post/default)
        release_type = vtc_entry.get(decision_mode_field, "default")
        mode_config = decision_modes.get(
            release_type,
            decision_modes.get("default", {"algorithm": "simplified", "time_window": 15}),
        )

        # Extract algorithm name
        if isinstance(mode_config, dict):
            self.decision_mode = mode_config.get("algorithm", "simplified")
            time_window = mode_config.get("time_window", 15)
        else:
            self.decision_mode = mode_config
            time_window = 15

        self.logger.info(
            "Using decision mode '%s' for release_type '%s'",
            self.decision_mode,
            release_type,
        )

        # Calculate decision for each marker (error code)
        parameter_decisions: List[Dict[str, Any]] = []
        for entry in raw_details:
            marker = entry.get("marker", "unknown")

            # Choose decision algorithm based on mode
            if self.decision_mode == "3sigma":
                decision, reasoning, decision_metrics = self._calculate_3sigma_decision(entry, parameters)
            else:  # "simplified" or any other mode
                decision, reasoning, decision_metrics = self._calculate_simplified_decision(entry)

            # Build decision object for this marker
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

        # Calculate overall decision (ANY No-Go → overall No-Go)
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
```

### 2.3: Simplified Decision Algorithm

```python
    def _calculate_simplified_decision(self, entry: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """
        Simplified decision: Direct comparison.

        Algorithm:
            IF compare_percentage >= base_percentage THEN
                → "Go"
            ELSE
                → "No Go"

        Special Rule:
            IF base_affected_count == 0 → ALWAYS "No Go" (no baseline)

        Args:
            entry: Single marker metrics from raw_details

        Returns:
            (decision, reasoning, decision_metrics)
        """
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)

        # RULE 1: Zero baseline always fails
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

        marker = entry.get("marker", "unknown")
        self.logger.debug(
            "Simplified Decision - %s: base=%.4f%% compare=%.4f%% → %s",
            marker,
            base_current,
            compare_percentage,
            decision,
        )

        return decision, reasoning, metrics
```

### 2.4: 3-Sigma Decision Algorithm

```python
    def _calculate_3sigma_decision(self, entry: Dict[str, Any], parameters: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """
        3-Sigma statistical decision.

        Formula:
            threshold = base_moving_average - (3 × base_standard_deviation)

            IF (compare < threshold AND
                percentage_decrease > 50% AND
                compare < 95%) THEN
                → "No Go"
            ELSE
                → "Go"

        Why ALL three conditions required?
            ✓ Threshold: Statistically significant deviation (99.7% confidence)
            ✓ Significant drop: Performance degraded by >50%
            ✓ Below minimum: Objectively poor performance (<95%)

            Requiring all three prevents false positives while catching real problems.

        Args:
            entry: Single marker metrics from raw_details
            parameters: Config with CONFIG_ATA_STD_MULTIPLIER

        Returns:
            (decision, reasoning, decision_metrics)
        """
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)
        base_moving_average = entry.get("base_moving_average", 0.0)
        base_standard_deviation = entry.get("base_standard_deviation", 0.0)

        # Configuration
        std_multiplier = parameters.get("CONFIG_ATA_STD_MULTIPLIER", 3.0)
        min_acceptable_success = 95.0  # Customize per feature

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
        threshold = base_moving_average - (std_multiplier * base_standard_deviation)

        if base_current > 0:
            percentage_decrease = ((base_current - compare_percentage) / base_current) * 100
        else:
            percentage_decrease = 0.0

        threshold_breached = compare_percentage < threshold
        significant_drop = percentage_decrease > 50.0
        below_minimum = compare_percentage < min_acceptable_success

        # ALL THREE conditions must be True for "No Go"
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
            "3-Sigma Decision - %s: threshold=%.4f%% compare=%.4f%% [thr:%s drop:%s min:%s] → %s",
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

### 2.5: Helper Methods

```python
    def evaluate_overall_decision(self, parameter_decisions: List[Dict[str, Any]]) -> str:
        """
        Aggregate per-marker decisions into overall decision.

        Rule: If ANY marker is "No Go" → overall is "No Go"
              Otherwise → "Go"

        Args:
            parameter_decisions: List of per-marker decision dicts

        Returns:
            "Go" or "No Go"
        """
        if not parameter_decisions:
            return "Go"
        return "No Go" if any(p.get("decision") == "No Go" for p in parameter_decisions) else "Go"

    def _format_decision(self, decision: str) -> str:
        """
        Normalize decision to canonical form.

        Handles: "Go", "No Go", "Pass", "Fail", "Yes", "No", etc.

        Args:
            decision: Raw decision string

        Returns:
            "Go" or "No Go"
        """
        if not decision:
            return "No Go"
        normalized = str(decision).lower().strip()
        if normalized in {"go", "pass", "success", "yes", "true", "1"}:
            return "Go"
        if normalized in {"no go", "no-go", "nogo", "fail", "failure", "no", "false", "0"}:
            return "No Go"
        self.logger.warning("Unknown decision format: %s", decision)
        return "No Go"

    def _create_error_response(self, error_message: str) -> Dict[str, Any]:
        """Create error response dict."""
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
        """Create response when no metrics data available."""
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

---

## FILE #3: Pipeline Configuration (my_feature.json)

**Path**: `shared/ATA/configuration/pipelines/my_feature.json`

**Purpose**: Define feature pipeline configuration (decision modes, parameters, step definitions)

**Size**: ~70 lines JSON

```json
{
    "description": "My Feature pipeline aligned with Peering Success logic.",

    "decision_modes": {
        "pre": {
            "algorithm": "simplified",
            "affected_device_count_window": 60,
            "statistical_analysis_window": 15,
            "comment": "Pre-release: conservative approach, 60-day affected window"
        },
        "post": {
            "algorithm": "3sigma",
            "affected_device_count_window": 1,
            "statistical_analysis_window": 15,
            "comment": "Post-release: 3-sigma statistical, 1-day affected window"
        },
        "default": {
            "algorithm": "simplified",
            "affected_device_count_window": 1,
            "statistical_analysis_window": 15,
            "comment": "Default: falls back to pre-release config if release_type not specified"
        }
    },

    "decision_mode_field": "release_type",
    "comment_decision_mode_field": "VTC field that determines which decision_mode to use",

    "parameters": {
        "ultra_low_threshold": 0.00021,
        "date_wise_min_threshold": 0.05,
        "percentage_diff_threshold": 100,
        "non_date_wise_diff_threshold": 2,
        "sigma_multiplier": 3,
        "CONFIG_ATA_STD_MULTIPLIER": 3.0,
        "CONFIG_ATA_MIN_DEVICE_THRESHOLD": 0,
        "comment": "Feature-specific thresholds. CONFIG_ATA_STD_MULTIPLIER is passed to decision engine"
    },

    "pipeline": [
        {
            "step_name": "calculate_metrics",
            "description": "Calculates my feature metrics using the standalone calculator",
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
            "description": "Applies decision logic using the standalone decision engine",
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

**Configuration Explained**:
- `decision_modes`: Different algorithms per release type
- `decision_mode_field`: VTC field that determines which mode
- `parameters`: Feature thresholds passed to decision engine
- `pipeline`: Sequential steps (metrics → decisions)

---

## FILE #4: Feature Coordinator

**Path**: `shared/ATA/orchestration/coordinators/my_feature_workflow_coordinator.py`

**Purpose**: Lightweight feature-specific coordinator delegating to shared WorkflowCoordinator

**Size**: ~100 lines

```python
"""
Lightweight My Feature workflow coordinator.

This coordinator is MINIMAL (~100 lines) because it delegates all processing
to the shared WorkflowCoordinator. For simple features (flat schema),
we reuse core infrastructure instead of reimplementing it.

For complex features (crashes, speed_test), coordinators do much more
(custom data separation, hierarchical reconstruction, etc.).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from shared.ATA.orchestration.workflow_coordinator import WorkflowCoordinator
from src.utils.logger import logger


class MyFeatureWorkflowCoordinator:
    """
    Lightweight coordinator for My Feature analysis.

    This is the FEATURE-SPECIFIC ENTRY POINT.

    Flow:
        1. ATAMainService instantiates this coordinator
        2. Calls process_vtc_entries(list of VTC docs, parameters)
        3. This coordinator delegates to WorkflowCoordinator for each VTC
        4. Collects results and returns aggregated response
    """

    def __init__(self, connection_manager: Any, service_registry: Any) -> None:
        """
        Initialize coordinator with shared infrastructure.

        Args:
            connection_manager: MongoDB connection pool
            service_registry: Dependency injection container
        """
        # Delegate to shared workflow coordinator
        # This gives us:
        #   • Bulk data fetching (optimized queries)
        #   • Time window caching
        #   • PipelineEngine (JSON config execution)
        #   • ThreadPoolExecutor (parallel VTC processing)
        self._workflow = WorkflowCoordinator(connection_manager, service_registry)
        self.logger = logger

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters_dict: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries.

        Each VTC entry represents a comparison (version A vs version B).

        Args:
            vtc_entries: List of VTC documents from database
            parameters_dict: Combined parameters including:
                           • feature: "my_feature"
                           • compare_date: "2024-11-14"
                           • platform: "SCXI11BEI"
                           • partner: "cox"
                           • Pipeline config (decision_modes, parameters)

        Returns:
            List of analysis results (one per VTC)
        """
        results: List[Dict[str, Any]] = []

        for vtc_entry in vtc_entries:
            self.logger.debug(f"Processing VTC: base={vtc_entry.get('base_version')}, "
                            f"compare={vtc_entry.get('compare_version')}")

            # Delegate to shared workflow
            result = self._workflow._process_single_vtc_entry(vtc_entry, parameters_dict)

            # Only include successful results
            if result and not result.get('error'):
                results.append(result)

        return results
```

---

## FILE #5: Register Feature in ata_main_service.py

**Path**: `shared/ATA/ata_main_service.py` (modify existing file)

**Location**: Around line 1250 after existing feature coordinators (relay, reflex, etc.)

**What to add**: ~15 lines of code

```python
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ADD THIS BLOCK AFTER relay FEATURE (around line 1250)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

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

**Context**: This block should be at the same indentation level as existing feature checks (relay, reflex, crashes, etc.)

**Pattern**: Copy exactly from relay block and replace:
- `relay` → `my_feature`
- `RelayWorkflowCoordinator` → `MyFeatureWorkflowCoordinator`
- Import path from relay coordinator → your coordinator path

---

## FILE #6: Test Data & Integration Testing

**Path**: `tests/test_data/my_feature/`

### 6.1: Directory Structure

```bash
mkdir -p tests/test_data/my_feature/daily_metrics
mkdir -p tests/test_data/my_feature/vtc
```

### 6.2: VTC Entry

**File**: `tests/test_data/common/vtc_2025-10-23_abc123.json`

```json
{
  "_id": "68fb5df6fc11f3b94728bc44",
  "run_id": "test_my_feature_2025-10-23",
  "base_penetration": "general_population",
  "base_version": "SCXI11BEI_VBN_24Q4_sprint_20241113010031sdy",
  "base_version_date": "2025-10-23",
  "compare_version": "SCXI11BEI_VBN_24Q4_sprint_20241114010030sdy",
  "compare_version_date": "2025-10-23",
  "compare_date": "2025-10-23",
  "current_penetration": "general_population",
  "platform": "SCXI11BEI",
  "partner": "cox",
  "device_type": "SCXI11BEI",
  "base_total_device_count": 10000,
  "compare_total_device_count": 10000,
  "release_type": "post"
}
```

### 6.3: Base Daily Metrics

**File**: `tests/test_data/my_feature/daily_metrics/daily_metrics_base_2025-10-23.json`

```json
{
  "_id": "2caa7d68-4c0f-4a25-9701-4cf817f7ee07",
  "xconf_group": "general_population",
  "attributes": {
    "imageName": "SCXI11BEI_VBN_24Q4_sprint_20241113010031sdy",
    "partner": "cox",
    "model": "SCXI11BEI"
  },
  "metrics_date": "2025-10-23T00:00:00",
  "feature": "my_feature",
  "parameters": {
    "error_timeout": {
      "metrics": {
        "device_reported": 150,
        "total_reported": 10000,
        "metrics_average": 1.5
      }
    },
    "error_crash": {
      "metrics": {
        "device_reported": 50,
        "total_reported": 10000,
        "metrics_average": 0.5
      }
    }
  }
}
```

### 6.4: Compare Daily Metrics

**File**: `tests/test_data/my_feature/daily_metrics/daily_metrics_compare_2025-10-23.json`

```json
{
  "_id": "3dbb8e79-5d1f-5b36-9802-5dg928g8ff08",
  "xconf_group": "general_population",
  "attributes": {
    "imageName": "SCXI11BEI_VBN_24Q4_sprint_20241114010030sdy",
    "partner": "cox",
    "model": "SCXI11BEI"
  },
  "metrics_date": "2025-10-23T00:00:00",
  "feature": "my_feature",
  "parameters": {
    "error_timeout": {
      "metrics": {
        "device_reported": 120,
        "total_reported": 10000,
        "metrics_average": 1.2
      }
    },
    "error_crash": {
      "metrics": {
        "device_reported": 40,
        "total_reported": 10000,
        "metrics_average": 0.4
      }
    }
  }
}
```

### 6.5: Test Execution

```bash
# Run test for my_feature
python tests/test_runner.py --feature my_feature --date 2025-10-23

# Expected output:
# ✓ Loaded 1 VTC entries
# ✓ Loaded 1 base daily metrics
# ✓ Loaded 1 compare daily metrics
# ✓ TEST PASSED: my_feature
```

---

## Testing Strategies

### Unit Tests

**File**: `tests/unit/test_my_feature.py`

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
        'all_fields': ['SCXI11BEI_v1'] * 10,
        'code': ['ERROR_TIMEOUT'] * 10,
        'count': [15] * 10,
        'metrics_date': pd.date_range('2025-10-14', periods=10),
        'partner': ['cox'] * 10,
        'total_count': [10000] * 10
    })

    vtc_entry = {
        'base_version': 'SCXI11BEI_v1',
        'compare_version': 'SCXI11BEI_v2',
        'base_total_device_count': 10000,
        'compare_total_device_count': 10000,
        'release_type': 'post'
    }

    result = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version='SCXI11BEI_v1',
        compare_version='SCXI11BEI_v2',
        compare_date=datetime(2025, 10, 23),
        partner='cox',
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
                'marker': 'ERROR_TIMEOUT',
                'base_affected_count': 150,
                'compare_affected_count': 120,
                'base_metrics': 1.5,
                'compare_metrics': 1.2,
                'difference': -20.0,
                'moving_average': 1.5,
                'std_dev': 0.1,
                'base_moving_average': 1.5,
                'base_standard_deviation': 0.1,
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

    assert result['decision'] in ['Go', 'No Go']
    assert len(result['parameters']) == 1
```

### Integration Testing with test_runner.py

```bash
# Run all features
python tests/test_runner.py --feature all --date 2025-10-23

# Run specific feature
python tests/test_runner.py --feature my_feature --date 2025-10-23

# Custom paths
python tests/test_runner.py \
  --feature my_feature \
  --date 2025-10-23 \
  --test-data-dir tests/test_data \
  --output-dir tests/output
```

**What test_runner.py validates**:
1. Data loading (VTC & daily metrics)
2. Penetration mapping
3. Version matching
4. Business logic
5. Error handling
6. Output schema

---

## Deployment Checklist

- [ ] **Create directories**: `business_logic/my_feature/`, `test_data/my_feature/`
- [ ] **Implement metrics_calculator.py**: ~670 lines with all helper methods
- [ ] **Implement decision_engine.py**: ~250 lines with both algorithms
- [ ] **Create pipeline JSON**: `configuration/pipelines/my_feature.json`
- [ ] **Create lightweight coordinator**: ~100 lines
- [ ] **Register in ata_main_service.py**: ~15 lines
- [ ] **Create test data**: VTC + daily_metrics files
- [ ] **Run unit tests**: `pytest tests/unit/test_my_feature.py`
- [ ] **Run integration test**: `python tests/test_runner.py --feature my_feature --date YYYY-MM-DD`
- [ ] **Run performance audit**: `/ata-performance-auditor` (MANDATORY - blocks deployment if risk > 200)
- [ ] **Code review**: Ensure vectorized pandas, no loops, in-memory caching
- [ ] **Deploy**: Commit and push to main branch

---

## Common Issues & Solutions

| Problem | Cause | Solution |
|---------|-------|----------|
| No results returned | Missing VTC entries | Check `compare_date`, platform, partner match |
| Version mismatch error | `all_fields` ≠ base/compare version | Ensure exact string match in daily_metrics |
| Performance timeout | Python loops in calculator | Use pandas vectorization (groupby, agg, merge) |
| Zero device counts | Invalid VTC entry | Check `base_total_device_count`, `compare_total_device_count` > 0 |
| Penetration not found | Combined penetration not in data | Create separate documents for each component (I1, I2, PP1) |
| Schema validation error | Missing required fields | Ensure all fields in raw_details list |

---

## Next Steps

1. **Copy template files** to your new feature directory
2. **Customize business logic** for your feature's metrics
3. **Add test data** with realistic scenarios
4. **Run unit tests** (`pytest`)
5. **Run integration tests** (`test_runner.py`)
6. **Run performance audit** (`/ata-performance-auditor`)
7. **Code review** & deployment

---

**Generated**: 2025-01-06
**Version**: 2.0.0 (Restructured with complete file-by-file guide)
