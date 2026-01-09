# Pod Offline Feature — File‑Based Test Guide

This guide shows how to run the file‑based test runner for the `pod_offline` feature using the provided fixtures. It uses only local JSON files and does not hit MongoDB.

## What the test does
- Loads VTC and daily_metrics JSON from `tests/test_data/pod_offline/...`
- Runs `ATAMainService` end‑to‑end in test mode
- Validates mapping: ensures `device_reported` counts from daily_metrics match ATA result counts (base vs compare)
- Saves the full ATA response and results under `tests/output/`

## Prerequisites
- Python venv at `venv/`
- Dependencies installed (only needed once):
  ```bash
  ./venv/bin/python -m pip install -r src/requirements.txt
  ```

## Required test data
Place files at:
- `tests/test_data/pod_offline/daily_metrics/daily_metrics_base_2025-10-16.json`
- `tests/test_data/pod_offline/daily_metrics/daily_metrics_compare_2025-10-16.json`
- `tests/test_data/pod_offline/vtc/vtc.json`

Notes:
- The runner aligns expected counts by the VTC versions (`base_version` / `compare_version`) using `attributes.imageName` from each daily_metrics document. It will work even if the base/compare files were swapped as long as the versions in VTC are correct.

## Configuration
`tests/test_data/test_runner_config.json` already has dynamic templates for `pod_offline`:
```json
{
  "features": {
    "pod_offline": {
      "vtc_path": "tests/test_data/pod_offline/vtc/vtc.json",
      "daily_metrics": {
        "base_path_template": "tests/test_data/pod_offline/daily_metrics/daily_metrics_base_{compare_date}.json",
        "compare_path_template": "tests/test_data/pod_offline/daily_metrics/daily_metrics_compare_{compare_date}.json"
      }
    }
  }
}
```

## Run the test
```bash
./venv/bin/python tests/test_runner.py --feature pod_offline --date 2025-10-16
```

## Run the full pipeline test
The same command executes the full ATA pipeline (PipelineEngine + Decision Engine) and then performs mapping validation:
```bash
./venv/bin/python tests/test_runner.py --feature pod_offline --date 2025-10-16
```

Artifacts saved on success:
- `tests/output/results_pod_offline_<timestamp>.json` — stored results from StorageManager
- `tests/output/ata_response_pod_offline_<date>_<timestamp>.json` — full ATA response envelope
- `tests/output/pod_offline_<date>_<timestamp>.json` — validated result documents
- `tests/output/test_summary_<timestamp>.json` — run summary

Pipeline‑only (skip mapping validation): set in `tests/test_data/test_runner_config.json` under the feature options:
```json
{
  "features": {
    "pod_offline": {
      "options": { "skip_mapping_validation": true }
    }
  }
}
```

## Interpreting output
- Console summary shows PASSED/FAILED and mapping validation, e.g.:
  - Base Mapping: 1/1 matched
  - Compare Mapping: 1/1 matched
- Artifacts are saved to `tests/output/`:
  - `ata_response_pod_offline_<date>_<timestamp>.json` — full ATA response envelope
  - `pod_offline_<date>_<timestamp>.json` — validated result documents
  - `test_summary_<timestamp>.json` — consolidated test summary

## Common issues and fixes
- ModuleNotFoundError: pandas — install deps: `./venv/bin/python -m pip install -r src/requirements.txt`
- AccessDenied PutMetricData — benign in local mode; logged and ignored
- Early exit: no data — ensure daily_metrics `metrics_date` matches the `--date` (runner supports ISO strings like `2025-10-16T00:00:00`)
- Version mismatches — ensure VTC `base_version`/`compare_version` match `attributes.imageName` in daily_metrics; runner uses these to separate base vs compare counts

## Different dates
Provide fixtures with the desired date and pass it via `--date YYYY-MM-DD`. The dynamic path templates will resolve the correct files.

## Testing other similar (flat‑schema) features
For other flat‑schema features (e.g., relay, performance_metrics, unscheduled_reboots):

1) Create fixtures (same pattern as pod_offline):
   - `tests/test_data/<feature>/daily_metrics/daily_metrics_base_<date>.json`
   - `tests/test_data/<feature>/daily_metrics/daily_metrics_compare_<date>.json`
   - `tests/test_data/<feature>/vtc/vtc.json`
   - Ensure `attributes.imageName` values match VTC `base_version` and `compare_version`.

2) Add a config entry in `tests/test_data/test_runner_config.json`:
   ```json
   {
     "features": {
       "<feature>": {
         "vtc_path": "tests/test_data/<feature>/vtc/vtc.json",
         "daily_metrics": {
           "base_path_template": "tests/test_data/<feature>/daily_metrics/daily_metrics_base_{compare_date}.json",
           "compare_path_template": "tests/test_data/<feature>/daily_metrics/daily_metrics_compare_{compare_date}.json"
         },
         "options": {
           "flatten_daily_metrics": true,
           "normalize_vtc_sub_type": true,
           "normalize_xconf_group": true
         }
       }
     }
   }
   ```

3) Run the test:
   ```bash
   ./venv/bin/python tests/test_runner.py --feature <feature> --date YYYY-MM-DD
   ```

Notes:
- Mapping validation is version‑aware: the runner partitions expected counts by VTC versions to prevent swapped base/compare files from causing false mismatches.
- You can disable mapping validation per feature by adding: `"options": { "skip_mapping_validation": true }`.

## Hierarchical features
- For hierarchical outputs (e.g., speed_test), set `"flatten_daily_metrics": false` in the feature’s options so raw documents are passed through; the runner already has special validation for speed_test’s hierarchy.
- For subprocess markers, the runner also flattens child markers from `parameters[*].marker[]` into rows when `flatten_daily_metrics` is true.

## What changed in tests/test_runner.py (so you don’t have to)
- Added `FileBasedDataFetcher._expand_penetration_query_values` for compatibility with production workflow code.
- Mapping validation aligns daily_metrics expected counts to VTC `base_version`/`compare_version` automatically.
- DataFrame flattening preserves percentile fields and includes child markers when present.
- With these changes, adding fixtures and a feature entry in `test_runner_config.json` is typically sufficient—no code edits required to test another flat‑schema feature.
