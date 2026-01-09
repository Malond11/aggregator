SELECT b.compare_date,
       b.run_id,
       b.base_version,
       b.compare_version,
       b.parameter,
       b.marker,
       b.comparison_type,
       b.current_penetration,
       b.base_affected_count,
       b.compare_affected_count,
       b.base_metrics,
       b.compare_metrics,
       b.percentage_diff,
       b.base_version_total_devices,
       b.compare_version_total_devices,
       b.base_avg_perc,
       b.base_perc_25,
       b.base_perc_50,
       b.base_perc_75,
       b.base_perc_90,
       b.base_perc_99,
       b.compare_avg_perc,
       b.compare_perc_25,
       b.compare_perc_50,
       b.compare_perc_75,
       b.compare_perc_90,
       b.compare_perc_99,
       CASE
           WHEN (b.base_affected_count = 0) THEN 'No Go'
           WHEN (avg_data.comparison_type = 'Date Wise Comparison'
                 AND ((3 * avg_data.base_version_std_data) + avg_data.base_version_avg_data) \u003c b.compare_metrics
                 AND (((b.compare_metrics - b.base_metrics) / b.base_metrics) * 100 \u003e 100.0)
                 AND (b.compare_metrics \u003e 0.05)) THEN 'No Go'
           WHEN b.compare_metrics \u003c 0.00021 THEN 'Go'
           WHEN (avg_data.comparison_type != 'Date Wise Comparison'
                 AND (b.compare_metrics - avg_data.base_version_avg_data) \u003e 2
                 AND ((3 * avg_data.base_version_std_data) + avg_data.base_version_avg_data) \u003c b.compare_metrics) THEN 'No Go'
           ELSE 'Go'
       END AS decision,
       round(cast(avg_data.base_version_avg_data AS DOUBLE), 4) AS moving_average,
       round(cast(avg_data.base_version_std_data AS DOUBLE), 4) AS std_dev,
       b.partner,
       b.platform
FROM
  (SELECT DISTINCT a.insert_day AS compare_date,
                   a.runid AS run_id,
                   COALESCE(base_version.all_fields, vtc.base_version) AS base_version,
                   COALESCE(compare_version.all_fields, vtc.compare_version) AS compare_version,
                   'rss_memory' AS PARAMETER,
                   a.marker AS marker,
                   a.comparison_type,
                   a.current_penetration,
                   COALESCE(base_version.lkg_marker_count, 0) AS base_affected_count,
                   COALESCE(compare_version.version_marker_count, 0) AS compare_affected_count,
                   COALESCE(base_version.lkg_perc, 0) AS base_metrics,
                   COALESCE(compare_version.ver_comp_perc, 0) AS compare_metrics,
                   round(COALESCE((((COALESCE(compare_version.ver_comp_perc, 0) - base_version.lkg_perc) / NULLIF(base_version.lkg_perc, 0)) * 100), 0), 4) AS percentage_diff,
                   COALESCE(base_version.total_devices, base_td.total_devices) AS base_version_total_devices,
                   COALESCE(compare_version.total_devices, compare_td.total_devices) AS compare_version_total_devices,
                   COALESCE(base_version.avg_perc, 0) AS base_avg_perc,
                   COALESCE(base_version.perc_25, 0) AS base_perc_25,
                   COALESCE(base_version.perc_50, 0) AS base_perc_50,
                   COALESCE(base_version.perc_75, 0) AS base_perc_75,
                   COALESCE(base_version.perc_90, 0) AS base_perc_90,
                   COALESCE(base_version.perc_99, 0) AS base_perc_99,
                   COALESCE(compare_version.avg_perc, 0) AS compare_avg_perc,
                   COALESCE(compare_version.perc_25, 0) AS compare_perc_25,
                   COALESCE(compare_version.perc_50, 0) AS compare_perc_50,
                   COALESCE(compare_version.perc_75, 0) AS compare_perc_75,
                   COALESCE(compare_version.perc_90, 0) AS compare_perc_90,
                   COALESCE(compare_version.perc_99, 0) AS compare_perc_99,
                   a.partner,
                   '{platform}' AS platform
   FROM
     (SELECT raw_data.insert_day,
             marker,
             vtc.runid,
             raw_data.all_fields,
             raw_data.partner,
             vtc.comparison_type,
             vtc.current_penetration
      FROM "rh-prod".rss_memory_raw raw_data
      INNER JOIN "rh-prod".versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version
      AND raw_data.insert_day = vtc.lkg_version_date
      AND raw_data.partner = lower(vtc.partner)
      WHERE raw_data.platform = '{platform}'
        AND vtc.insert_day = '{rundate}'
      GROUP BY 1,
               2,
               3,
               4,
               5,
               6,
               7
      UNION SELECT raw_data.insert_day,
                   marker,
                   vtc.runid,
                   vtc.version_to_compare,
                   raw_data.partner,
                   vtc.comparison_type,
                   vtc.current_penetration
      FROM "rh-prod".rss_memory_raw raw_data
      INNER JOIN "rh-prod".versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare
      AND raw_data.insert_day = vtc.version_to_compare_date
      AND raw_data.partner = lower(vtc.partner)
      WHERE raw_data.platform = '{platform}'
        AND vtc.insert_day = '{rundate}'
      GROUP BY 1,
               2,
               3,
               4,
               5,
               6,
               7) a
   LEFT JOIN
     (SELECT marker,
             vtc.runid,
             raw_data.partner,
             raw_data.all_fields,
             sum(cast(raw_data.avg_perc AS DOUBLE)) AS avg_perc,
             sum(cast(raw_data.perc_25 AS DOUBLE)) AS perc_25,
             sum(cast(raw_data.perc_50 AS DOUBLE)) AS perc_50,
             sum(cast(raw_data.perc_75 AS DOUBLE)) AS perc_75,
             sum(cast(raw_data.perc_90 AS DOUBLE)) AS perc_90,
             sum(cast(raw_data.perc_99 AS DOUBLE)) AS perc_99,
             sum(cast(NULLIF(reported_count, '') AS integer)) AS lkg_marker_count,
             sum(cast(NULLIF(total_device_count, '') AS integer)) AS total_devices,
             sum(cast(avg_perc AS DOUBLE)) AS lkg_perc
      FROM "rh-prod".rss_memory_raw raw_data
      INNER JOIN "rh-prod".versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version
      AND raw_data.insert_day = vtc.lkg_version_date
      AND raw_data.partner = lower(vtc.partner)
      WHERE raw_data.platform = '{platform}'
        AND vtc.insert_day = '{rundate}'
      GROUP BY 1,
               2,
               3,
               4) AS base_version ON a.partner = base_version.partner
   AND a.marker = base_version.marker
   AND a.runid = base_version.runid
   LEFT JOIN
     (SELECT marker,
             vtc.runid,
             raw_data.partner,
             raw_data.all_fields,
             sum(cast(raw_data.avg_perc AS DOUBLE)) AS avg_perc,
             sum(cast(raw_data.perc_25 AS DOUBLE)) AS perc_25,
             sum(cast(raw_data.perc_50 AS DOUBLE)) AS perc_50,
             sum(cast(raw_data.perc_75 AS DOUBLE)) AS perc_75,
             sum(cast(raw_data.perc_90 AS DOUBLE)) AS perc_90,
             sum(cast(raw_data.perc_99 AS DOUBLE)) AS perc_99,
             sum(cast(NULLIF(reported_count, '') AS integer)) AS version_marker_count,
             sum(cast(NULLIF(total_device_count, '') AS integer)) AS total_devices,
             sum(cast(avg_perc AS DOUBLE)) AS ver_comp_perc
      FROM "rh-prod".rss_memory_raw raw_data
      INNER JOIN "rh-prod".versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare
      AND raw_data.insert_day = vtc.version_to_compare_date
      AND raw_data.partner = lower(vtc.partner)
      WHERE raw_data.platform = '{platform}'
        AND vtc.insert_day = '{rundate}'
      GROUP BY 1,
               2,
               3,
               4) AS compare_version ON a.partner = compare_version.partner
   AND a.marker = compare_version.marker
   AND a.runid = compare_version.runid
   LEFT JOIN
     (SELECT lkg_version AS base_version,
             version_to_compare AS compare_version,
             runid,
             lkg_version_date,
             version_to_compare_date,
             partner,
             platform
      FROM "rh-prod".versions_to_compare vtc
      WHERE vtc.insert_day = '{rundate}') AS vtc ON vtc.runid = a.runid
   LEFT JOIN
     (SELECT cast(total_devices AS integer) AS total_devices,
             partnerid,
             platform,
             insert_day,
             all_fields
      FROM "rh-prod".total_device_tracker) AS base_td ON base_td.partnerid = lower(vtc.partner)
   AND base_td.insert_day = vtc.lkg_version_date
   AND base_td.all_fields = vtc.base_version
   LEFT JOIN
     (SELECT cast(total_devices AS integer) AS total_devices,
             partnerid,
             platform,
             insert_day,
             all_fields
      FROM "rh-prod".total_device_tracker) AS compare_td ON compare_td.partnerid = lower(vtc.partner)
   AND compare_td.insert_day = vtc.version_to_compare_date
   AND compare_td.all_fields = vtc.compare_version) AS b
LEFT JOIN
  (SELECT aa.marker,
          aa.base_version,
          aa.comparison_type,
          aa.partner,
          round(stddev(cast(aa.marker_perc AS decimal)), 2) AS base_version_std_data,
          round(avg(cast(aa.marker_perc AS decimal)), 2) AS base_version_avg_data
   FROM
     (SELECT b.compare_date,
             b.marker,
             b.base_version,
             vtc.comparison_type AS comparison_type,
             b.base_metrics AS marker_perc,
             b.partner
      FROM "rh-prod".rss_memory_compare AS b
      INNER JOIN "rh-prod".versions_to_compare AS vtc ON b.run_id = vtc.runid
      AND b.base_version = vtc.lkg_version
      AND b.partner = lower(vtc.partner)
      WHERE compare_date BETWEEN date_format(date_parse('{rundate}', '%Y-%m-%d') - interval '15' DAY, '%Y-%m-%d') AND '{rundate}'
      GROUP BY 1,
               2,
               3,
               4,
               5,
               6) AS aa
   GROUP BY 1,
            2,
            3,
            4) AS avg_data ON b.marker = avg_data.marker
AND b.base_version = avg_data.base_version
AND b.partner = avg_data.partner
AND avg_data.comparison_type = b.comparison_type