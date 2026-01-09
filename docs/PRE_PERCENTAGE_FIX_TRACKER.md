# PRE Percentage Calculation Fix Tracker

## Issue

Features incorrectly average `metrics_average` (pre-calculated percentages from daily_metrics) directly for PRE releases instead of following the all_issues golden pattern.

### Incorrect Pattern (Found in Multiple Features)
```python
if has_metrics_average:
    daily_percentages = code_data.groupby('metrics_date')['metrics_average'].mean()
    avg_percentage = daily_percentages.mean()  # WRONG: Averaging percentages directly
else:
    avg_percentage = None
```

### Correct Pattern (all_issues golden standard)
```python
# Step 1: Average COUNTS across days
daily_counts = code_data.groupby('metrics_date')['count'].first()
avg_count = daily_counts.sum() / max(len(daily_counts), 1)

# Step 2: Calculate percentage from averaged count (done in main method)
percentage = (avg_count / total_device_count) * 100
```

### Why This Matters

The VTC's `total_device_count` may differ from daily `total_count` values. Using the all_issues pattern ensures:
- Consistent denominator (VTC total_device_count)
- Proper averaging of device counts, not percentages
- Alignment with the golden standard implementation

---

## Progress

### High Priority
- [x] **pa_events** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **cpu_info_video** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **reflex** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **relay** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **subprocess** - `metrics_calculator.py` - FIXED 2025-11-30

### Medium Priority
- [x] **rss_memory** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **rss_cpu** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **app_launch_failure** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **wifi_blaster** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **thumbnail_upload** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **smart_thumbnail_upload** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **kvs_cvr_gen_upload** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **viper_cvr_gen_upload** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **kvs_cvr_success** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **viper_cvr_success** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **pod_offline** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **peering_success** - `metrics_calculator.py` - FIXED 2025-11-30
- [x] **data_receiver_cpu_and_mem** - `metrics_calculator.py` - FIXED 2025-11-30

### Low Priority
- [x] **performance_metrics** - `metrics_calculator.py` - FIXED 2025-11-30 (old `_calculate_pre_release_average` method)

---

## Completed

| Feature | Date | Verified | Notes |
|---------|------|----------|-------|
| pa_events | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| cpu_info_video | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| reflex | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| relay | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| subprocess | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| rss_memory | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| rss_cpu | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| app_launch_failure | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| wifi_blaster | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| thumbnail_upload | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| smart_thumbnail_upload | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| kvs_cvr_gen_upload | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| viper_cvr_gen_upload | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| kvs_cvr_success | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| viper_cvr_success | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| pod_offline | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| peering_success | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| data_receiver_cpu_and_mem | 2025-11-30 | ✓ | Removed metrics_average averaging, returns percentage=None |
| performance_metrics (legacy method) | 2025-11-30 | ✓ | `_calculate_pre_release_average()` fixed |
| performance_metrics (new method) | 2025-11-30 | ✓ | `calculate_metrics_separated()` fixed |
| data_load_average | 2025-11-30 | ✓ | Previously fixed |
| all_issues_error_compare | N/A | ✓ | Golden standard - reference implementation |

---

## Verification Checklist

For each fixed feature:
- [ ] Removed direct `metrics_average` averaging for PRE releases
- [ ] PRE release averages COUNTS first
- [ ] Percentage calculated as `avg_count / total_device_count * 100`
- [ ] Syntax compiles (`python3 -m py_compile <file>`)
- [ ] Existing tests pass (if applicable)

---

## References

- **Golden Standard**: `shared/ATA/business_logic/all_issues_error_compare/metrics_calculator.py`
- **Fixed Example**: `shared/ATA/business_logic/performance_metrics/metrics_calculator.py` (`calculate_metrics_separated` method)
- **Documentation**: `shared/ATA/business_logic/performance_metrics/README.md` (PRE Percentage Calculation section)
