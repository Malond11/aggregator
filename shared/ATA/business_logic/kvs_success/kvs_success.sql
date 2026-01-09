/// QUERY 2

SELECT 
  DISTINCT b.compare_date, 
  b.run_id, 
  b.base_version, 
  b.compare_version, 
  b.parameter, 
  LOWER(b.partner) as partner, 
  b.marker, 
  b.comparison_type, 
  b.current_penetration, 
  b.base_affected_count, 
  b.compare_affected_count, 
  round(b.base_metrics, 4) as base_metrics, 
  round(b.compare_metrics, 4) as compare_metrics, 
  round(b.percentage_diff, 4) as percentage_diff, 
  b.base_version_total_devices, 
  b.compare_version_total_devices, 
  CASE WHEN (b.base_affected_count = 0) THEN 'No Go' WHEN (
    avg_data.comparison_type = 'Date Wise Comparison'
  ) 
  AND (
    (
      (
        3 * avg_data.base_version_std_data
      ) + avg_data.base_version_avg_data
    ) < b.compare_metrics
  ) 
  AND (
    (
      (
        (
          b.compare_metrics - b.base_metrics
        ) / b.base_metrics
      ) * 100
    ) > 100.0
  ) 
  AND (b.compare_metrics > 0.05) THEN 'No Go' WHEN b.compare_metrics < 0.00021 THEN 'Go' WHEN (
    avg_data.comparison_type != 'Date Wise Comparison'
  ) 
  AND (
    (
      b.compare_metrics - avg_data.base_version_avg_data
    ) > 2
  ) 
  AND (
    (
      (
        3 * avg_data.base_version_std_data
      ) + avg_data.base_version_avg_data
    ) < b.compare_metrics
  ) THEN 'No Go' ELSE 'Go' END as decision, 
  round(
    cast(
      avg_data.base_version_avg_data as double
    ), 
    4
  ) as moving_average, 
  round(
    cast(
      avg_data.base_version_std_data as double
    ), 
    4
  ) as std_dev, 
  '{platform}' as platform 
FROM 
  (
    SELECT 
      DISTINCT '{rundate}' as compare_date, 
      a.runid as run_id, 
      coalesce(
        base_version.all_fields, vtc.base_version
      ) as base_version, 
      coalesce(
        compare_version.all_fields, vtc.compare_version
      ) as compare_version, 
      'kvs_error' as parameter, 
      LOWER(a.partner) as partner, 
      a.marker as marker, 
      a.comparison_type, 
      a.current_penetration, 
      coalesce(
        base_version.lkg_marker_count, 0
      ) as base_affected_count, 
      coalesce(
        compare_version.version_marker_count, 
        0
      ) as compare_affected_count, 
      coalesce(base_version.lkg_perc, 0) as base_metrics, 
      coalesce(
        compare_version.ver_comp_perc, 0
      ) as compare_metrics, 
      coalesce(
        (
          (
            (
              coalesce(
                compare_version.ver_comp_perc, 0
              ) - base_version.lkg_perc
            ) / nullif(base_version.lkg_perc, 0)
          ) * 100
        ), 
        0
      ) as percentage_diff, 
      coalesce(
        base_version.total_devices, base_td.total_devices
      ) AS base_version_total_devices, 
      coalesce(
        compare_version.total_devices, compare_td.total_devices
      ) AS compare_version_total_devices, 
      'Requires Investigation' as decision 
    FROM 
      (
        SELECT 
          raw_data.insert_day, 
          marker, 
          vtc.runid, 
          raw_data.all_fields, 
          LOWER(raw_data.partner) as partner, 
          vtc.comparison_type, 
          vtc.current_penetration 
        FROM 
          rh2_dev.kvs_error_raw raw_data 
          INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version 
          AND raw_data.insert_day = vtc.lkg_version_date 
          AND LOWER(raw_data.partner) = LOWER(vtc.partner) 
        WHERE 
          raw_data.platform = '{platform}' 
          AND vtc.insert_day = '{rundate}' 
        GROUP BY 
          1, 
          2, 
          3, 
          4, 
          5, 
          6, 
          7 
        UNION 
        SELECT 
          raw_data.insert_day, 
          marker, 
          vtc.runid, 
          vtc.version_to_compare, 
          LOWER(raw_data.partner) as partner, 
          vtc.comparison_type, 
          vtc.current_penetration 
        FROM 
          rh2_dev.kvs_error_raw raw_data 
          INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare 
          AND raw_data.insert_day = vtc.version_to_compare_date 
          AND LOWER(raw_data.partner) = LOWER(vtc.partner) 
        WHERE 
          raw_data.platform = '{platform}' 
          AND vtc.insert_day = '{rundate}' 
        GROUP BY 
          1, 
          2, 
          3, 
          4, 
          5, 
          6, 
          7
      ) a 
      LEFT JOIN (
        SELECT 
          DISTINCT marker, 
          vtc.runid, 
          LOWER(raw_data.partner) as partner, 
          raw_data.all_fields, 
          sum(
            cast(
              NULLIF(reported_count, '') as integer
            )
          ) as lkg_marker_count, 
          sum(
            cast(
              NULLIF(total_device_count, '') as integer
            )
          ) as total_devices, 
          (
            sum(
              cast(reported_count as double)
            ) / nullif(
              sum(
                cast(
                  NULLIF(total_device_count, '') as integer
                )
              ), 
              0
            )
          ) as lkg_perc 
        FROM 
          rh2_dev.kvs_error_raw raw_data 
          INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version 
          AND raw_data.insert_day = vtc.lkg_version_date 
          AND LOWER(raw_data.partner) = LOWER(vtc.partner) 
        WHERE 
          raw_data.platform = '{platform}' 
          AND vtc.insert_day = '{rundate}' 
        GROUP BY 
          1, 
          2, 
          3, 
          4
      ) AS base_version ON LOWER(a.partner) = lower(base_version.partner) 
      AND a.marker = base_version.marker 
      AND a.runid = base_version.runid 
      LEFT JOIN (
        SELECT 
          marker, 
          vtc.runid, 
          LOWER(raw_data.partner) as partner, 
          raw_data.all_fields, 
          sum(
            cast(
              NULLIF(reported_count, '') as integer
            )
          ) as version_marker_count, 
          sum(
            cast(
              NULLIF(total_device_count, '') as integer
            )
          ) as total_devices, 
          (
            sum(
              cast(reported_count as double)
            ) / nullif(
              sum(
                cast(
                  NULLIF(total_device_count, '') as integer
                )
              ), 
              0
            )
          ) as ver_comp_perc 
        FROM 
          rh2_dev.kvs_error_raw raw_data 
          INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare 
          AND raw_data.insert_day = vtc.version_to_compare_date 
          AND LOWER(raw_data.partner) = LOWER(vtc.partner) 
        WHERE 
          raw_data.platform = '{platform}' 
          AND vtc.insert_day = '{rundate}' 
        GROUP BY 
          1, 
          2, 
          3, 
          4
      ) AS compare_version ON LOWER(a.partner) = lower(compare_version.partner) 
      AND a.marker = compare_version.marker 
      AND a.runid = compare_version.runid 
      LEFT JOIN (
        SELECT 
          lkg_version AS base_version, 
          version_to_compare AS compare_version, 
          runid, 
          lkg_version_date, 
          version_to_compare_date, 
          LOWER(partner) as partner, 
          platform 
        FROM 
          rh2_dev.versions_to_compare vtc 
        WHERE 
          vtc.insert_day = '{rundate}'
      ) AS vtc ON vtc.runid = a.runid 
      LEFT JOIN (
        SELECT 
          cast(total_devices as integer) as total_devices, 
          LOWER(partnerid) as partnerid, 
          platform, 
          insert_day, 
          all_fields 
        FROM 
          rh2_dev.total_device_tracker
      ) AS base_td ON lower(base_td.partnerid) = LOWER(vtc.partner) 
      AND base_td.insert_day = vtc.lkg_version_date 
      AND base_td.all_fields = vtc.base_version 
      LEFT JOIN (
        SELECT 
          cast(total_devices as integer) as total_devices, 
          LOWER(partnerid) as partnerid, 
          platform, 
          insert_day, 
          all_fields 
        FROM 
          rh2_dev.total_device_tracker
      ) AS compare_td ON lower(compare_td.partnerid) = LOWER(vtc.partner) 
      AND compare_td.insert_day = vtc.version_to_compare_date 
      AND compare_td.all_fields = vtc.compare_version
  ) AS b 
  LEFT JOIN (
    SELECT 
      aa.marker, 
      aa.base_version, 
      aa.comparison_type, 
      LOWER(aa.partner) as partner, 
      STDDEV(
        cast(
          aa.marker_perc as decimal(10, 4)
        )
      ) as base_version_std_data, 
      AVG(
        cast(
          aa.marker_perc as decimal(10, 4)
        )
      ) as base_version_avg_data 
    FROM 
      (
        SELECT 
          b.compare_date, 
          b.marker, 
          b.base_version, 
          vtc.comparison_type as comparison_type, 
          b.base_metrics as marker_perc, 
          LOWER(b.partner) as partner 
        FROM 
          rh2_dev.all_issues_compare AS b 
          INNER JOIN rh2_dev.versions_to_compare AS vtc ON b.run_id = vtc.runid 
          AND b.base_version = vtc.lkg_version 
          AND LOWER(b.partner) = LOWER(vtc.partner) 
        WHERE 
          compare_date BETWEEN date_format(
            date_parse('{rundate}', '%Y-%m-%d') - interval '15' day, 
            '%Y-%m-%d'
          ) 
          AND '{rundate}' 
        GROUP BY 
          1, 
          2, 
          3, 
          4, 
          5, 
          6
      ) AS aa 
    GROUP BY 
      1, 
      2, 
      3, 
      4
  ) AS avg_data ON b.marker = avg_data.marker 
  AND b.base_version = avg_data.base_version 
  AND LOWER(b.partner) = lower(avg_data.partner) 
  AND avg_data.comparison_type = b.comparison_type

/*
DECISION LOGIC EXPLANATION (3-Sigma Statistical Analysis):

This decision engine implements a multi-layered statistical approach for error rate analysis:

1. BASE ZERO RULE (Line 18):
   - IF base_affected_count = 0 → 'No Go'
   - Rationale: No baseline data means we cannot make reliable comparisons

2. DATE WISE COMPARISON MODE - POST (Lines 19-34):
   - Condition: avg_data.comparison_type = 'Date Wise Comparison'
   - All three sub-conditions must be TRUE for 'No Go':
     a) 3-Sigma Threshold: (3 × std_dev) + moving_average < compare_metrics
     b) Percentage Increase: ((compare_metrics - base_metrics) / base_metrics) × 100 > 100%
        (i.e., compare_metrics doubled from base_metrics)
     c) Significance Filter: compare_metrics > 0.05 (5% minimum threshold)

3. ULTRA-LOW THRESHOLD RULE (Line 35):
   - IF compare_metrics < 0.00021 → 'Go'
   - Rationale: Negligible impact filter - values this low are considered noise

4. NON-DATE-WISE COMPARISON MODE - PRE (Lines 36-52):
   - Condition: avg_data.comparison_type != 'Date Wise Comparison'
   - Both sub-conditions must be TRUE for 'No Go':
     a) Absolute Difference: (compare_metrics - moving_average) > 2
     b) 3-Sigma Threshold: (3 × std_dev) + moving_average < compare_metrics
5. DEFAULT FALLBACK (Line 53):  
   - ELSE → 'Go'
   - Applied when none of the above conditions trigger a 'No Go'

KEY STATISTICAL CONCEPTS:
- moving_average: 15-day rolling average of base version error rates
- std_dev: Standard deviation of base version error rates over 15-day window
- 3-Sigma Rule: 99.7% confidence interval - values beyond this are statistically significant
- Layered Post-Processing: Multiple conditions prevent false positives from statistical noise

This logic applies to ERROR RATE analysis across multiple ATA features (crashes, kvs_error, etc.)
where higher values indicate degradation and should trigger 'No Go' decisions.
*/
