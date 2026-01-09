## Pre-release Base Window Averaging Framework

### Purpose
When a Version-To-Compare (VTC) entry is labeled with a pre-release `release_type`, ATA must normalize base-side affected metrics across a historical window (commonly 60 days). This document describes the framework-wide contract for that averaging so that any feature can implement the behavior consistently.

### Inputs
1. **Historical dataset**: Base-version telemetry rows filtered to the configured `affected_device_count_window` immediately preceding the compare day.
2. **Markers**: Feature-specific identifiers (errors, reboot reasons, etc.) derived from the dataset.
3. **Total devices**: VTC-provided base total device count used to convert averaged counts into percentages.

### Processing Steps
1. **Group by day** (`metrics_date`): aggregate each marker’s affected counts (and any ancillary statistics such as percentiles) per day within the window.
2. **Average only observed days**: compute the arithmetic mean of the per-day aggregates across the **days that actually have data**. Missing days (no telemetry rows) do **not** contribute to the denominator.
3. **Ceiling counts**: ceiling the averaged count to ensure downstream decision logic receives whole-device values while retaining the raw floating-point average for diagnostics.
4. **Recalculate percentages**: derive `raw_average_percentage = raw_average_count / total_devices * 100` and `percentage = ceil_count / total_devices * 100`; both inherit the “observed days” denominator implicitly.
5. **Ancillary statistics**: for metrics such as occurrence percentiles, compute simple means across the available days (or grouped daily means first, then average) using the same observed-day denominator.

### Outputs
For every marker:
- `count`: ceiling of the observed-day average device count.
- `raw_average_count`: unrounded average device count.
- `percentage`: ceiling-derived rate (% of total devices).
- `raw_average_percentage`: percentage based on the raw average.
- Optional supplemental metrics (e.g., percentiles) averaged with the same rule set.
- **Implementation Reference (current fixes):**
  - `shared/ATA/business_logic/performance_metrics/metrics_calculator.py` now divides by the number of observed daily slices instead of a hard-coded 60-day window when computing pre-release base averages.
  - `shared/ATA/business_logic/all_issues_error_compare/metrics_calculator.py` routes no-date fallbacks through `_average_counts_without_dates`, ensuring the denominator reflects actual populated rows.

### Contractual Guarantees
1. **Window size vs. denominator**: The configured `affected_device_count_window` defines the maximum lookback range only. The denominator for averages is **not** the raw window length but the number of days that produced data after filtering.
2. **Data separation**: Base and compare datasets must be fetched independently so that averaging only touches base-side telemetry.
3. **Deterministic behavior**: Given identical telemetry inputs, the averaging process must be purely vectorized and free of per-row loops to preserve performance guarantees enforced by ATA’s auditors.
4. **Graceful empty handling**: If no days have data, return zeros for counts, percentages, and supplemental metrics, explicitly tagging the calculation method as `pre_release_average` for downstream awareness.

### Implementation Notes
- Use pandas group-by and aggregation operations (`groupby('metrics_date').sum().mean()`) to remain vectorized.
- Maintain metadata about the number of observed days for logging/validation.
- Ensure downstream decision engines treat pre-release averaged outputs the same as day-level metrics; the `calc_method` flag is the only differentiator.
