# Web Config — Bottom-Up Aggregation Example and Guide

This document demonstrates a concrete example of bottom-up aggregation for the `web_config` feature using two daily_metrics documents (base and compare), the corrected ATA result produced by a proper bottom-up roll-up, and a developer-focused explanation of how to implement bottom-up calculations safely and efficiently.

## Summary
- Problem: Some historical outputs showed incorrect parent metrics because child rows were naively summed or used inconsistent denominators and percentage units.
- Goal: Demonstrate correct bottom-up logic that (1) deduplicates devices, (2) uses consistent denominators pulled from the VTC (`base_total_count` = 6003, `compare_total_count` = 1546 in this example) instead of the daily_metrics `total_reported` fields, and (3) recomputes parent-level numerics from descendant raw device sets.

## Example Inputs (Daily Metrics)

Below are minimal, representative daily_metrics documents for the compare and base versions used in this example.

### Compare daily_metrics (compare version)

```json
{
  "metrics_date": "2025-11-02T00:00:00",
  "feature": "web_config",
  "created_date": "2025-11-03T00:00:00",
  "parameters": {
    "hotspot": {
      "parameter": "hotspot",
      "metrics": {
        "device_reported": 2,
        "total_reported": 2070,
        "metrics_percentage": 9.66,
        "metrics_average": 0.0966, // 2 ÷ 2070 expressed in percent (0.0966)
        "metrics_sum": 0.0966
      },
      "levelone": [
        {
          "parameter": 307,
          "metrics": {
            "device_reported": 2,
            "total_reported": 2070,
            "metrics_percentage": 9.66,
            "metrics_average": 0.0966,
            "metrics_sum": 0.0966
          },
          "leveltwo": [
            {
              "parameter": "meshAgent#BlobExecutionTimedout",
              "metrics": {
                "device_reported": 2,
                "total_reported": 2070,
                "metrics_percentage": 9.66,
                "metrics_average": 0.0966,
                "metrics_sum": 0.0966
              }
            }
          ]
        },
        {
          "parameter": 307,
          "metrics": {
            "device_reported": 366,
            "total_reported": 2070,
            "metrics_percentage": 1768.12,
            "metrics_average": 17.6812,
            "metrics_sum": 17.6812
          },
          "leveltwo": [
            {
              "parameter": "CcspPandMSsp#InvalidPrimaryEndpointIP",
              "metrics": {
                "device_reported": 366, // number of compare devices with this WC code
                "total_reported": 2070,
                "metrics_percentage": 1768.12,
                "metrics_average": 17.6812, // 366 ÷ 2070 × 100
                "metrics_sum": 17.6812
              }
            }
          ]
        }
      ]
    }
  },
  "rdk_type": "rdkb",
  "tenant_id": "default",
  "timestamp": 1762128000000,
  "uuid": "0482419a-9b41-427e-af64-284803b8e58b"
}
```

> **Note:** The `total_reported` values embedded in the daily_metrics documents (2070 for compare, 8260 for base) often differ from the authoritative VTC totals. Bottom-up aggregation must always use the VTC-provided `*_total_count` values when recomputing percentages so parents stay consistent with the deployment decision inputs.

### Base daily_metrics (base version)

```json
{
  "_id": "eb66b505-710e-4f11-8e36-e74d27c27027",
  "xconf_group": "general_population",
  "attributes": {
    "partner": "cox",
    "imageName": "SCER11BEL_8.1p22s1_PROD_sey",
    "model": "SCER11BEL",
    "version": "8.1p22s1"
  },
  "metrics_date": "2025-11-02T00:00:00",
  "feature": "web_config",
  "created_date": "2025-11-03T00:00:00",
  "parameters": {
    "hotspot": {
      "parameter": "hotspot",
      "metrics": {
        "device_reported": 2,
        "total_reported": 8260,
        "metrics_percentage": 2.42,
        "metrics_average": 0.0242, // 2 ÷ 8260 × 100
        "metrics_sum": 0.0242
      },
      "levelone": [
        {
          "parameter": 307,
          "metrics": {
            "device_reported": 2,
            "total_reported": 8260,
            "metrics_percentage": 2.42,
            "metrics_average": 0.0242,
            "metrics_sum": 0.0242
          },
          "leveltwo": [
            {
              "parameter": "meshAgent#BlobExecutionTimedout",
              "metrics": {
                "device_reported": 2,
                "total_reported": 8260,
                "metrics_percentage": 2.42,
                "metrics_average": 0.0242,
                "metrics_sum": 0.0242
              }
            }
          ]
        },
        {
          "parameter": 307,
          "metrics": {
            "device_reported": 1367,
            "total_reported": 8260,
            "metrics_percentage": 1654.96,
            "metrics_average": 16.5496,
            "metrics_sum": 16.5496
          },
          "leveltwo": [
            {
              "parameter": "CcspPandMSsp#InvalidPrimaryEndpointIP",
              "metrics": {
                "device_reported": 1367, // base devices with InvalidPrimaryEndpointIP
                "total_reported": 8260,
                "metrics_percentage": 1654.96,
                "metrics_average": 16.5496, // 1367 ÷ 8260 × 100
                "metrics_sum": 16.5496
              }
            }
          ]
        }
      ]
    }
  },
  "rdk_type": "rdkb",
  "tenant_id": "default",
  "timestamp": 1762128000000,
  "uuid": "0480f894-c198-44ce-87b1-cb4cd4e382a8"
}
```

## Correct ATA Output (bottom-up recomputation)

This output shows correct aggregated counts and percentages when parent-level metrics are computed as the union of descendant unique device counts and percentages are computed using consistent denominators.

```json
{
  "created_date": "2025-11-02 00:00:00",
  "timestamp": 1762041600000,
  "rdk_type": "rdkb",
  "xconf_group": "general_population",
  "tenant_id": "default_tenant",
  "feature": "web_config",
  "metrics_date": "2025-11-02 00:00:00",
  "run_id": "rdkb2025-11-02SCER11BELCox8.1p22s18.1p24s2DateWise",
  "comparison_type": "Date Wise Comparison",
  "attributes": {
    "base_image_name": "SCER11BEL_8.1p22s1_PROD_sey",
    "compare_image_name": "SCER11BEL_8.1p24s2_PROD_sey",
    "model": "SCER11BEL",
    "base_version": "8.1p22s1",
    "compare_version": "8.1p24s2",
    "cmts_type": "unknown",
    "partner": "Cox",
    "region": "unknown",
    "division": "unknown",
    "tenure": "unknown",
    "base_total_count": 6003, // authoritative base denominator from VTC (not daily_metrics)
    "compare_total_count": 1546 // authoritative compare denominator from VTC
  },
  "parameters": {
        "hotspot": {
          "parameter": "",
          "metrics": {
            "base_device_count": 1369, // deduped union of all hotspot descendants on the base side (1367 + 2)
            "compare_device_count": 368, // deduped union of all hotspot descendants on the compare side (366 + 2)
            "metrics_percentage": 0.9981, // compare_percentage - base_percentage after recomputation
            "base_percentage": 22.8053, // (1369 ÷ 6003) × 100 using VTC totals
            "compare_percentage": 23.8034, // (368 ÷ 1546) × 100 using VTC totals
            "base_moving_average": 6.3395,
            "base_standard_deviation": 8.1852,
            "decision": "Go",
            "tickets": "n/a",
            "moving_average": 6.3395,
            "std_dev": 8.1852,
            "difference": 0.9981,
            "impact_score": 0.0
          },
      "levelone": [
            {
              "parameter": 307,
              "metrics": {
                "base_device_count": 1369, // union of this node's descendants (1367 + 2)
                "compare_device_count": 368, // union of this node's descendants (366 + 2)
                "metrics_percentage": 0.9981, // compare_percentage - base_percentage
                "base_percentage": 22.8053, // 1369 ÷ 6003 × 100
                "compare_percentage": 23.8034, // 368 ÷ 1546 × 100
                "base_moving_average": 347.1424,
                "base_standard_deviation": 122.1712,
                "decision": "Go",
                "tickets": "n/a",
                "moving_average": 347.1424,
                "std_dev": 122.1712,
                "difference": 0.9981
              },
          "leveltwo": [
                {
                  "parameter": "CcspPandMSsp#InvalidPrimaryEndpointIP",
                  "metrics": {
                    "base_device_count": 1367,
                    "compare_device_count": 366,
                    "metrics_percentage": 0.9021, 
                    "base_percentage": 22.7719, 
                    "compare_percentage": 23.6740, 
                    "base_moving_average": 15.9544,
                    "base_standard_deviation": 0.907,
                    "decision": "Go",
                    "tickets": "n/a",
                    "moving_average": 15.9544,
                    "std_dev": 0.907,
                    "difference": 0.9021
                  }
                },
                {
                  "parameter": "meshAgent#BlobExecutionTimedout",
                  "metrics": {
                    "base_device_count": 2,
                    "compare_device_count": 2,
                    "metrics_percentage": 0.0960, 
                    "base_percentage": 0.0333, 
                    "compare_percentage": 0.1294, 
                    "base_moving_average": 0.0145,
                    "base_standard_deviation": 0.0059,
                    "decision": "No Go",
                    "tickets": "n/a",
                    "moving_average": 0.0145,
                    "std_dev": 0.0059,
                    "difference": 0.0960
                  }
                }
          ]
        }
      ]
    }
  },
  "decision": "No Go",
  "_id": "691e8f0bc75819e42a7a58db"
}
```

In this reference output, `metrics_percentage` represents `compare_percentage - base_percentage` (the incremental lift), which is why it is close to 1% even though the absolute compare percentage is ~23.8%.

### How the root (`hotspot`) metrics extend when multiple error codes exist

When additional level-one entries (e.g., `307`, `308`, `309`) appear under the same root, the bottom-up engine recomputes the parent metrics as follows:

1. **Union of descendant counts:** `base_device_count` / `compare_device_count` at the root are the sums of the deduped device counts from every descendant under that root. If two error codes contribute 200 and 50 affected devices respectively, the root stores 250 (not an average).
2. **VTC denominators:** `base_percentage` and `compare_percentage` divide the union counts by the single VTC totals (`base_total_count`, `compare_total_count`), guaranteeing consistency with the deployment decision inputs.
3. **Incremental lift:** `metrics_percentage` (and `difference`) remain `compare_percentage - base_percentage`, so the root impact automatically reflects the combined effect of every contributing error code.
4. **Single child case:** When there is only one level-one entry, the root naturally matches that child because its union counts are identical.

This union-based approach ensures the top-level story is a true bottom-up roll-up rather than an arithmetic blend of child percentages.

### Combined penetrations (e.g., `I1_I2`)

Bottom-up behaves the same way when the VTC defines a combined penetration:

1. **Component expansion:** `_extract_penetration_filters` → `penetration_utils` splits `I1_I2` into `I1` and `I2`, normalizes each (respecting subtype suffixes), and the coordinator fetches per-component daily_metrics slices.
2. **Per-component aggregation:** Each component runs through the same flatten → dedupe cycle, so leaf metrics (e.g., `hotspot/307/Ccsp…`) retain accurate counts per component.
3. **Union across components:** When assembling level-one and root nodes, device IDs from all contributing components that share the same `metric_path` are unioned before counting. Devices appearing in both `I1` and `I2` are counted once.
4. **Single denominator:** The VTC already stores the combined `base_total_count` / `compare_total_count` for `I1_I2`, so parent percentages still divide by those single values even though multiple components fed the numerators.
5. **Decision metrics:** `metrics_percentage` and `difference` continue to reflect `compare_percentage - base_percentage`, so a combined penetration’s lift captures the total effect across every component/error-code combination that reached that ancestor.

This guarantees that combined penetrations roll up consistently with single penetrations—the only difference is that the unique-device unions span multiple component cohorts.

## Developer Explanation: How Bottom-Up Calculation Works (Web Config)

This section is written for software engineers who will implement or maintain web_config's bottom-up aggregation.

1) Input shape expected from `SchemaTransformer` / flattened rows:
   - `metric_path` (e.g., `hotspot/307/CcspPandMSsp#InvalidPrimaryEndpointIP`), already ordered from root→leaf by the transformer so you can split on `'/'` without extra sorting
   - `device_id` (preferred) or the injected `_doc_id` from `_add_data_source_identifiers` so you can deduplicate reliably even if the upstream payload lacks hardware identifiers
   - `is_affected` flag or `device_reported` indicator
   - `timestamp` (metrics_date)
   - `_data_source` (`base` or `compare`)

2) Deduplication (critical)
   - Deduplicate at the (metric_path, device_id) level before counting to avoid inflated counts produced by hierarchical flattening.
   - In pandas: `dedup = df[['metric_path','device_id','timestamp','is_affected']].drop_duplicates()`

3) Ancestor explosion (vectorized)
   - Create ancestor paths for each metric_path by splitting on `/` and generating prefix paths.
   - Use `str.split('/')` + `apply(list of prefixes)` + `explode('ancestors')` pattern. Keep this step limited to a single column to avoid memory blowups.

4) Compute per-ancestor unique device counts
   - After explosion, dedupe by `['ancestor_path','device_id']` and run `groupby('ancestor_path')['device_id'].nunique()` to get unique device counts at each ancestor.

5) Recompute per-ancestor numerators (affected) per timestamp
   - For time-series based moving averages/std, compute per-ancestor-per-timestamp affected counts by grouping on `['ancestor_path','timestamp']` and summing `is_affected` or counting unique device hits.

6) Recompute percentages using consistent denominators
   - Always use a single `total_count` per version (pulled from VTC/attributes) when computing `percentage = device_count / total_count * 100`.
   - Avoid mixing `total_reported` values from the daily documents with `attributes.*_total_count`; when they differ (as in this example), the VTC numbers win because they feed directly into the deployment decision thresholds.

7) Moving average and std dev
   - Compute these metrics from the recomputed per-ancestor time series using `groupby('ancestor_path').rolling(window=n).mean()` (with the timestamp as the index).

8) Decision application
   - You may choose either:
     - Conservative propagation: any descendant `No Go` → ancestor `No Go` (recommended when severity must be preserved and risk must be minimized).
     - Recomputed decision: apply the decision engine to recomputed parent stats and record the parent decision separately. If mixing both, document precedence clearly.

9) Output formatting
   - Use `WebConfigHierarchicalReconstructor` to map the final flat ancestor metrics into the hierarchical ATA result `parameters` structure.
   - Ensure percentage fields are consistently expressed (pick 0–100 or 0–1 across the feature).

## Implementation Tips and Performance

- Prefetch daily metrics for all VTCs in a single bulk query where possible (the repo's architecture already expects this). Avoid DB queries inside per-VTC loops.
- Use vectorized pandas operations; avoid Python loops across rows.
- If device cardinality is large and exact unique counting becomes expensive, consider approximate counting (HyperLogLog) for dashboards only — do not use approximations for gating decisions without product approval.
- Preserve `_doc_id` and `_data_source` fields early in the pipeline so deduplication and contamination checks are reliable.

## Next Steps / Automation

- If you want, I can add a unit test under `tests/unit/` that asserts the example daily_metrics inputs produce the corrected ATA output via a new `calculate_bottom_up_metrics` helper in `metrics_calculator.py`.
- I can also add a concise README snippet to `shared/ATA/business_logic/web_config/README.md` linking to this document.

---
Document created by an automated assistant to illustrate bottom-up aggregation for `web_config`.
