SELECT *
FROM
  (SELECT b.*,
          CASE
              WHEN b.submarker = 'Success'
                   AND ((b.compare_metrics - b.base_metrics) / NULLIF(b.base_metrics, 0) < -0.05) THEN 'No Go'
              WHEN b.submarker IN ('Failure',
                                   'Flips')
                   AND ((b.compare_metrics - b.base_metrics) / NULLIF(b.base_metrics, 0) > 0.05) THEN 'No Go'
              ELSE 'Go'
          END AS decision,
          ROUND(CAST(avg_data.base_version_avg_data AS DOUBLE), 3) AS moving_average,
          ROUND(CAST(avg_data.base_version_std_data AS DOUBLE), 3) AS std_dev
   FROM
     (SELECT DISTINCT a.insert_day AS compare_date,
                      a.runid AS run_id,
                      COALESCE(base_version.all_fields, a.all_fields) AS base_version,
                      COALESCE(compare_version.all_fields, a.all_fields) AS compare_version,
                      'storm_ready_deep_level' AS PARAMETER,
                      a.partner AS partner,
                      a.marker AS marker,
                      a.submarker AS submarker,
                      '{platform}' AS platform,
                      a.comparison_type,
                      a.current_penetration,
                      COALESCE(base_version.lkg_marker_count, 0) AS base_affected_count,
                      COALESCE(compare_version.version_marker_count, 0) AS compare_affected_count,
                      COALESCE(base_version.lkg_perc*100, 0) AS base_metrics,
                      COALESCE(compare_version.ver_comp_perc*100, 0) AS compare_metrics,
                      ROUND(COALESCE(((COALESCE(compare_version.ver_comp_perc, 0) - base_version.lkg_perc) / NULLIF(base_version.lkg_perc, 0)) * 100, 0), 3) AS percentage_diff,
                      base_version.total_devices AS base_version_total_devices,
                      compare_version.total_devices AS compare_version_total_devices,
                      ROUND(COALESCE(base_version.avg_perc, 0), 3) AS base_avg_perc,
                      ROUND(COALESCE(base_version.perc_25, 0), 3) AS base_perc_25,
                      ROUND(COALESCE(base_version.perc_50, 0), 3) AS base_perc_50,
                      ROUND(COALESCE(base_version.perc_75, 0), 3) AS base_perc_75,
                      ROUND(COALESCE(base_version.perc_90, 0), 3) AS base_perc_90,
                      ROUND(COALESCE(base_version.perc_99, 0), 3) AS base_perc_99,
                      ROUND(COALESCE(compare_version.avg_perc, 0), 3) AS compare_avg_perc,
                      ROUND(COALESCE(compare_version.perc_25, 0), 3) AS compare_perc_25,
                      ROUND(COALESCE(compare_version.perc_50, 0), 3) AS compare_perc_50,
                      ROUND(COALESCE(compare_version.perc_75, 0), 3) AS compare_perc_75,
                      ROUND(COALESCE(compare_version.perc_90, 0), 3) AS compare_perc_90,
                      ROUND(COALESCE(compare_version.perc_99, 0), 3) AS compare_perc_99
      FROM
        (SELECT raw_data.insert_day,
                marker,
                submarker,
                vtc.runid,
                raw_data.all_fields,
                raw_data.partner,
                vtc.comparison_type,
                vtc.current_penetration
         FROM rh2_dev.storm_ready_deep_level_raw raw_data
         INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version
         AND raw_data.insert_day = vtc.lkg_version_date
         AND raw_data.partner = LOWER(vtc.partner)
         WHERE raw_data.platform = '{platform}'
           AND vtc.insert_day = '{rundate}'
         GROUP BY 1,
                  2,
                  3,
                  4,
                  5,
                  6,
                  7,
                  8
         UNION SELECT raw_data.insert_day,
                      marker,
                      submarker,
                      vtc.runid,
                      vtc.version_to_compare,
                      raw_data.partner,
                      vtc.comparison_type,
                      vtc.current_penetration
         FROM rh2_dev.storm_ready_deep_level_raw raw_data
         INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare
         AND raw_data.insert_day = vtc.version_to_compare_date
         AND raw_data.partner = LOWER(vtc.partner)
         WHERE raw_data.platform = '{platform}'
           AND vtc.insert_day = '{rundate}'
         GROUP BY 1,
                  2,
                  3,
                  4,
                  5,
                  6,
                  7,
                  8) a
      RIGHT JOIN
        (SELECT marker,
                submarker,
                vtc.runid,
                raw_data.partner,
                raw_data.all_fields,
                ROUND(SUM(CAST(raw_data.avg_perc AS DOUBLE)), 3) AS avg_perc,
                ROUND(SUM(CAST(raw_data.perc_25 AS DOUBLE)), 3) AS perc_25,
                ROUND(SUM(CAST(raw_data.perc_50 AS DOUBLE)), 3) AS perc_50,
                ROUND(SUM(CAST(raw_data.perc_75 AS DOUBLE)), 3) AS perc_75,
                ROUND(SUM(CAST(raw_data.perc_90 AS DOUBLE)), 3) AS perc_90,
                ROUND(SUM(CAST(raw_data.perc_99 AS DOUBLE)), 3) AS perc_99,
                SUM(CAST(NULLIF(reported_count, '') AS INTEGER)) AS lkg_marker_count,
                SUM(CAST(NULLIF(total_device_count, '') AS INTEGER)) AS total_devices,
                ROUND(SUM(CAST(avg_perc AS DOUBLE)), 3) AS lkg_perc
         FROM rh2_dev.storm_ready_deep_level_raw raw_data
         INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version
         AND raw_data.insert_day = vtc.lkg_version_date
         AND raw_data.partner = LOWER(vtc.partner)
         WHERE raw_data.platform = '{platform}'
           AND vtc.insert_day = '{rundate}'
         GROUP BY 1,
                  2,
                  3,
                  4,
                  5) AS base_version ON a.partner = base_version.partner
      AND a.marker = base_version.marker
      AND a.submarker = base_version.submarker
      AND a.runid = base_version.runid
      RIGHT JOIN
        (SELECT marker,
                submarker,
                vtc.runid,
                raw_data.partner,
                raw_data.all_fields,
                ROUND(SUM(CAST(raw_data.avg_perc AS DOUBLE)), 3) AS avg_perc,
                ROUND(SUM(CAST(raw_data.perc_25 AS DOUBLE)), 3) AS perc_25,
                ROUND(SUM(CAST(raw_data.perc_50 AS DOUBLE)), 3) AS perc_50,
                ROUND(SUM(CAST(raw_data.perc_75 AS DOUBLE)), 3) AS perc_75,
                ROUND(SUM(CAST(raw_data.perc_90 AS DOUBLE)), 3) AS perc_90,
                ROUND(SUM(CAST(raw_data.perc_99 AS DOUBLE)), 3) AS perc_99,
                SUM(CAST(NULLIF(reported_count, '') AS INTEGER)) AS version_marker_count,
                SUM(CAST(NULLIF(total_device_count, '') AS INTEGER)) AS total_devices,
                ROUND(SUM(CAST(avg_perc AS DOUBLE)), 3) AS ver_comp_perc
         FROM rh2_dev.storm_ready_deep_level_raw raw_data
         INNER JOIN rh2_dev.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare
         AND raw_data.insert_day = vtc.version_to_compare_date
         AND raw_data.partner = LOWER(vtc.partner)
         WHERE raw_data.platform = '{platform}'
           AND vtc.insert_day = '{rundate}'
         GROUP BY 1,
                  2,
                  3,
                  4,
                  5) AS compare_version ON a.partner = compare_version.partner
      AND a.marker = compare_version.marker
      AND a.submarker = compare_version.submarker
      AND a.runid = compare_version.runid) AS b
   LEFT JOIN
     (SELECT aa.marker,
             aa.submarker,
             aa.base_version,
             aa.comparison_type,
             aa.partner,
             ROUND(STDDEV(CAST(aa.marker_perc AS DECIMAL)), 3) AS base_version_std_data,
             ROUND(AVG(CAST(aa.marker_perc AS DECIMAL)), 3) AS base_version_avg_data
      FROM
        (SELECT b.compare_date,
                b.marker,
                b.submarker,
                b.base_version,
                vtc.comparison_type,
                b.base_metrics AS marker_perc,
                b.partner
         FROM rh2_dev.storm_ready_deep_level_compare AS b
         INNER JOIN rh2_dev.versions_to_compare AS vtc ON b.run_id = vtc.runid
         AND b.base_version = vtc.lkg_version
         AND b.partner = LOWER(vtc.partner)
         WHERE compare_date BETWEEN DATE_FORMAT(DATE_PARSE('{rundate}', '%Y-%m-%d') - INTERVAL '15' DAY, '%Y-%m-%d') AND '{rundate}'
         GROUP BY 1,
                  2,
                  3,
                  4,
                  5,
                  6,
                  7) AS aa
      GROUP BY 1,
               2,
               3,
               4,
               5) AS avg_data ON b.marker = avg_data.marker
   AND b.submarker = avg_data.submarker
   AND b.base_version = avg_data.base_version
   AND b.partner = avg_data.partner
   AND avg_data.comparison_type = b.comparison_type) final_result
WHERE final_result.base_affected_count > 0
  OR final_result.compare_affected_count > 0;