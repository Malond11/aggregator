SELECT 
  DISTINCT b.compare_date, 
  b.run_id, 
  b.base_version, 
  b.compare_version, 
  b.parameter, 
  b.partner, 
  b.marker, 
  b.comparison_type, 
  b.current_penetration, 
  b.base_affected_count, 
  b.compare_affected_count, 
  round(b.base_metrics, 4) as base_metrics, 
  round(b.compare_metrics, 4) as compare_metrics, 
  round(b.percentage_diff, 4) as percentage_diff, 
  coalesce(b.base_version_total_devices, 0) as base_version_total_devices, 
  coalesce(
    b.compare_version_total_devices, 
    0
  ) as compare_version_total_devices, 
  CASE WHEN (
    (
      b.compare_metrics - b.base_metrics
    ) > -0.2
  ) THEN 'Go' WHEN (
    (
      b.compare_metrics - b.base_metrics
    ) > -0.2
  ) 
  AND (
    (
      b.compare_metrics - b.base_metrics
    ) < -0.1
  ) THEN 'Requires Investigation' WHEN (
    (
      b.compare_metrics - b.base_metrics
    ) <= -0.1
  ) THEN 'No Go' END as decision, 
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
      'post_tune_success_rate' as parameter, 
      a.partner as partner, 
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
          raw_data.partner, 
          vtc.comparison_type, 
          vtc.current_penetration 
        FROM 
          rh2_dev.post_tune_metrics_success_rate_raw raw_data 
          INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version 
          AND raw_data.insert_day = vtc.lkg_version_date 
          AND raw_data.partner = lower(vtc.partner) 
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
          raw_data.partner, 
          vtc.comparison_type, 
          vtc.current_penetration 
        FROM 
          rh2_dev.post_tune_metrics_success_rate_raw raw_data 
          INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare 
          AND raw_data.insert_day = vtc.version_to_compare_date 
          AND raw_data.partner = lower(vtc.partner) 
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
          raw_data.partner, 
          raw_data.all_fields, 
          sum(0) as lkg_marker_count, 
          sum(
            cast(
              NULLIF(total_device_count, '') as integer
            )
          ) as total_devices, 
          AVG(
            CAST(marker_value as double)
          ) as lkg_perc 
        FROM 
          rh2_dev.post_tune_metrics_success_rate_raw raw_data 
          INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version 
          AND raw_data.insert_day = vtc.lkg_version_date 
          AND raw_data.partner = lower(vtc.partner) 
        WHERE 
          raw_data.platform = '{platform}' 
          AND vtc.insert_day = '{rundate}' 
        GROUP BY 
          1, 
          2, 
          3, 
          4
      ) AS base_version ON a.partner = base_version.partner 
      AND a.marker = base_version.marker 
      AND a.runid = base_version.runid 
      LEFT JOIN (
        SELECT 
          marker, 
          vtc.runid, 
          raw_data.partner, 
          raw_data.all_fields, 
          sum(0) as version_marker_count, 
          sum(
            cast(
              NULLIF(total_device_count, '') as integer
            )
          ) as total_devices, 
          AVG(
            CAST(marker_value as double)
          ) as ver_comp_perc 
        FROM 
          rh2_dev.post_tune_metrics_success_rate_raw raw_data 
          INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare 
          AND raw_data.insert_day = vtc.version_to_compare_date 
          AND raw_data.partner = lower(vtc.partner) 
        WHERE 
          raw_data.platform = '{platform}' 
          AND vtc.insert_day = '{rundate}' 
        GROUP BY 
          1, 
          2, 
          3, 
          4
      ) AS compare_version ON a.partner = compare_version.partner 
      AND a.marker = compare_version.marker 
      AND a.runid = compare_version.runid 
      LEFT JOIN (
        SELECT 
          lkg_version AS base_version, 
          version_to_compare AS compare_version, 
          runid, 
          lkg_version_date, 
          version_to_compare_date, 
          partner, 
          platform 
        FROM 
          rh2_dev.versions_to_compare vtc 
        WHERE 
          vtc.insert_day = '{rundate}'
      ) AS vtc ON vtc.runid = a.runid 
      left join (
        select 
          cast(total_devices as integer) as total_devices, 
          partnerid, 
          platform, 
          insert_day, 
          all_fields 
        from 
          rh2_dev.total_device_tracker
      ) as base_td ON base_td.partnerid = lower(vtc.partner) 
      and base_td.insert_day = vtc.lkg_version_date 
      and base_td.all_fields = vtc.base_version 
      left join (
        select 
          cast(total_devices as integer) as total_devices, 
          partnerid, 
          platform, 
          insert_day, 
          all_fields 
        from 
          rh2_dev.total_device_tracker
      ) as compare_td ON compare_td.partnerid = lower(vtc.partner) 
      and compare_td.insert_day = vtc.version_to_compare_date 
      and compare_td.all_fields = vtc.compare_version
  ) AS b 
  LEFT JOIN(
    SELECT 
      aa.marker, 
      aa.base_version, 
      aa.comparison_type, 
      aa.partner, 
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
          b.partner 
        FROM 
          rh2_dev.post_tune_metrics_success_rate_compare AS b 
          INNER JOIN rh2_dev.versions_to_compare AS vtc ON b.run_id = vtc.runid 
          AND b.base_version = vtc.lkg_version 
          AND b.partner = lower(vtc.partner) 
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
  AND b.partner = avg_data.partner 
  AND avg_data.comparison_type = b.comparison_type;
