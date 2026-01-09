SELECT DISTINCT b.compare_date,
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
                round(b.base_metrics, 4) AS base_metrics,
                round(b.compare_metrics, 4) AS compare_metrics,
                round(b.percentage_diff, 4) AS percentage_diff,
                b.base_version_total_devices,
                b.compare_version_total_devices,
                CASE
                    WHEN b.base_affected_count = 0 THEN 'No Go'
                    WHEN LOWER(b.marker) IN ('moca',
                                             'ethernet') THEN ''
                    WHEN LOWER(b.marker) = 'great'
                         AND b.percentage_diff > 0 THEN 'Go'
                    WHEN LOWER(b.marker) = 'great'
                         AND b.percentage_diff < 0 THEN 'No Go'
                    WHEN b.percentage_diff > 0 THEN 'No Go'
                    WHEN b.percentage_diff < 0 THEN 'Go'
                    ELSE ''
                END AS decision,
                round(cast(avg_data.base_version_avg_data AS DOUBLE), 4) AS moving_average,
                round(cast(avg_data.base_version_std_data AS DOUBLE), 4) AS std_dev,
                '{platform}' AS platform
FROM
  (SELECT DISTINCT '{rundate}' AS compare_date,
                   a.runid AS run_id,
                   coalesce(base_version.all_fields, vtc.base_version) AS base_version,
                   coalesce(compare_version.all_fields, vtc.compare_version) AS compare_version,
                   'wifi_blaster' AS PARAMETER,
                   a.partner AS partner,
                   a.marker AS marker,
                   a.comparison_type,
                   a.current_penetration,
                   coalesce(base_version.lkg_marker_count, 0) AS base_affected_count,
                   coalesce(compare_version.version_marker_count, 0) AS compare_affected_count,
                   coalesce(base_version.lkg_perc, 0) AS base_metrics,
                   coalesce(compare_version.ver_comp_perc, 0) AS compare_metrics,
                   coalesce(((coalesce(compare_version.ver_comp_perc, 0) - base_version.lkg_perc) / nullif(base_version.lkg_perc, 0)) * 100, 0) AS percentage_diff,
                   coalesce(base_version.total_devices, 0) AS base_version_total_devices,
                   coalesce(compare_version.total_devices, 0) AS compare_version_total_devices,
                   round(cast(0 AS DOUBLE), 4) AS moving_average,
                   round(cast(0 AS DOUBLE), 4) AS std_dev,
                   'Requires Investigation' AS decision,
                   '{platform}' AS platform
   FROM
     (SELECT raw_data.insert_day,
             result_type AS marker,
             vtc.runid,
             raw_data.all_fields,
             raw_data.partner,
             vtc.comparison_type,
             vtc.current_penetration
      FROM rh2_dev.wifi_blasters_raw raw_data
      INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version
      AND raw_data.insert_day = vtc.lkg_version_date
      AND raw_data.partner = lower(vtc.partner)
      WHERE raw_data.platform = '{platform}'
        AND vtc.insert_day = '{rundate}'
        AND result_type NOT IN ('moca',
                                'ethernet')
      GROUP BY 1,
               2,
               3,
               4,
               5,
               6,
               7
      UNION SELECT raw_data.insert_day,
                   result_type AS marker,
                   vtc.runid,
                   vtc.version_to_compare,
                   raw_data.partner,
                   vtc.comparison_type,
                   vtc.current_penetration
      FROM rh2_dev.wifi_blasters_raw raw_data
      INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare
      AND raw_data.insert_day = vtc.version_to_compare_date
      AND raw_data.partner = lower(vtc.partner)
      WHERE raw_data.platform = '{platform}'
        AND vtc.insert_day = '{rundate}'
        AND result_type NOT IN ('moca',
                                'ethernet')
      GROUP BY 1,
               2,
               3,
               4,
               5,
               6,
               7) a
   LEFT JOIN
     (SELECT result_type AS marker,
             vtc.runid,
             raw_data.partner,
             raw_data.all_fields,
             sum(cast(nullif(affected_count, '') AS integer)) AS lkg_marker_count,
             sum(cast(nullif(total_device_count, '') AS integer)) AS total_devices,
             sum(cast(blaster_percentage AS DOUBLE)) AS lkg_perc
      FROM rh2_dev.wifi_blasters_raw raw_data
      INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version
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
     (SELECT result_type AS marker,
             vtc.runid,
             raw_data.partner,
             raw_data.all_fields,
             sum(cast(nullif(affected_count, '') AS integer)) AS version_marker_count,
             sum(cast(nullif(total_device_count, '') AS integer)) AS total_devices,
             sum(cast(blaster_percentage AS DOUBLE)) AS ver_comp_perc
      FROM rh2_dev.wifi_blasters_raw raw_data
      INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare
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
             lower(partner) AS partner,
             platform
      FROM rh2_dev.versions_to_compare vtc
      WHERE vtc.insert_day = '{rundate}') AS vtc ON vtc.runid = a.runid
   LEFT JOIN
     (SELECT cast(total_devices AS integer) AS total_devices,
             lower(partnerid) AS partnerid,
             platform,
             insert_day,
             all_fields
      FROM rh2_dev.total_device_tracker) AS base_td ON lower(base_td.partnerid) = lower(vtc.partner)
   AND base_td.insert_day = vtc.lkg_version_date
   AND base_td.all_fields = vtc.base_version
   LEFT JOIN
     (SELECT cast(total_devices AS integer) AS total_devices,
             lower(partnerid) AS partnerid,
             platform,
             insert_day,
             all_fields
      FROM rh2_dev.total_device_tracker) AS compare_td ON lower(compare_td.partnerid) = lower(vtc.partner)
   AND compare_td.insert_day = vtc.version_to_compare_date
   AND compare_td.all_fields = vtc.compare_version) AS b
LEFT JOIN
  (SELECT aa.marker,
          aa.base_version,
          aa.comparison_type,
          aa.partner,
          STDDEV(cast(aa.marker_perc AS decimal(10, 4))) AS base_version_std_data,
          AVG(cast(aa.marker_perc AS decimal(10, 4))) AS base_version_avg_data
   FROM
     (SELECT b.compare_date,
             b.marker,
             b.base_version,
             vtc.comparison_type AS comparison_type,
             b.base_metrics AS marker_perc,
             b.partner
      FROM rh2_dev.wifi_blasters_compare AS b
      INNER JOIN rh2_dev.versions_to_compare AS vtc ON b.run_id = vtc.runid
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
AND avg_data.comparison_type = b.comparison_type;