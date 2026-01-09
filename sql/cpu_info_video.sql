SELECT b.*,
       CASE
           WHEN (b.base_affected_count=0) THEN 'No Go'
           WHEN (avg_data.comparison_type='Date Wise Comparison')
                AND (((3 * avg_data.base_version_std_data) + avg_data.base_version_avg_data) \u003c b.compare_metrics)
                AND (((((b.compare_metrics - b.base_metrics) / b.base_metrics) * 100) \u003e 100.0)
                     AND (b.compare_metrics \u003e 0.05)) THEN 'No Go'
           WHEN b.compare_metrics \u003c 0.00021 THEN 'Go'
           WHEN (avg_data.comparison_type != 'Date Wise Comparison')
                AND ((b.compare_metrics - avg_data.base_version_avg_data) \u003e 2)
                AND (((3 * avg_data.base_version_std_data) + avg_data.base_version_avg_data) \u003c b.compare_metrics) THEN 'No Go'
           ELSE 'Go'
       END AS decision,
       round(cast(avg_data.base_version_avg_data AS DOUBLE), 4) AS moving_average,
       round(cast(avg_data.base_version_std_data AS DOUBLE), 4) AS std_dev
FROM
  (SELECT DISTINCT a.insert_day AS compare_date,
                   a.runid AS run_id,
                   coalesce(base_version.all_fields, vtc.base_version) AS base_version,
                   coalesce(compare_version.all_fields, vtc.compare_version) AS compare_version,
                   'cpu_info_video' AS PARAMETER,
                   a.partner AS partner,
                   a.marker AS marker,
                   '{platform}' AS platform,
                   a.comparison_type,
                   a.current_penetration,
                   coalesce(base_version.lkg_marker_count, 0) AS base_affected_count,
                   coalesce(compare_version.version_marker_count, 0) AS compare_affected_count,
                   coalesce(base_version.lkg_perc, 0) AS base_metrics,
                   coalesce(compare_version.ver_comp_perc, 0) AS compare_metrics,
                   round(coalesce((((coalesce(compare_version.ver_comp_perc, 0) - base_version.lkg_perc) / nullif(base_version.lkg_perc, 0)) * 100), 0), 4) AS percentage_diff,
                   COALESCE(base_version.total_devices, base_td.total_devices) AS base_version_total_devices,
                   COALESCE(compare_version.total_devices, compare_td.total_devices) AS compare_version_total_devices,
                   coalesce(base_version.avg_perc, 0) AS base_avg_perc,
                   coalesce(base_version.perc_25, 0) AS base_perc_25,
                   coalesce(base_version.perc_50, 0) AS base_perc_50,
                   coalesce(base_version.perc_75, 0) AS base_perc_75,
                   coalesce(base_version.perc_90, 0) AS base_perc_90,
                   COALESCE(base_version.perc_99, 0) AS base_perc_99,
                   coalesce(compare_version.avg_perc, 0) AS compare_avg_perc,
                   coalesce(compare_version.perc_25, 0) AS compare_perc_25,
                   coalesce(compare_version.perc_50, 0) AS compare_perc_50,
                   coalesce(compare_version.perc_75, 0) AS compare_perc_75,
                   coalesce(compare_version.perc_90, 0) AS compare_perc_90,
                   COALESCE(compare_version.perc_99, 0) AS compare_perc_99
   FROM
     (SELECT raw_data.insert_day,
             marker,
             vtc.runid,
             raw_data.all_fields,
             raw_data.partner,
             vtc.comparison_type,
             vtc.current_penetration
      FROM \"rh-prod\".cpu_info_video_raw raw_data INNER JOIN \"rh-prod\".versions_to_compare vtc ON raw_data.all_fields=vtc.lkg_version AND raw_data.insert_day=vtc.lkg_version_date AND raw_data.partner=lower(vtc.partner) WHERE raw_data.platform='{platform}' AND vtc.insert_day = '{rundate}' GROUP BY 1,2,3,4,5,6,7 UNION SELECT raw_data.insert_day,marker,vtc.runid,vtc.version_to_compare,raw_data.partner,vtc.comparison_type,vtc.current_penetration FROM \"rh-prod\".cpu_info_video_raw raw_data INNER JOIN \"rh-prod\".versions_to_compare vtc ON raw_data.all_fields=vtc.version_to_compare AND raw_data.insert_day=vtc.version_to_compare_date AND raw_data.partner=lower(vtc.partner) WHERE raw_data.platform='{platform}' AND vtc.insert_day = '{rundate}' GROUP BY 1,2,3,4,5,6,7) a LEFT JOIN (SELECT marker,vtc.runid,raw_data.partner,raw_data.all_fields,sum(cast(raw_data.avg_perc as double)) as avg_perc,sum(cast(raw_data.perc_25 as double)) as perc_25,sum(cast(raw_data.perc_50 as double)) as perc_50,sum(cast(raw_data.perc_75 as double)) as perc_75,sum(cast(raw_data.perc_90 as double)) as perc_90,SUM(CAST(raw_data.perc_99 AS DOUBLE)) AS perc_99,sum(cast(NULLIF(reported_count,'') as integer)) as lkg_marker_count,sum(cast(NULLIF(total_device_count,'') as integer)) as total_devices, sum(cast(avg_perc as double)) as lkg_perc FROM \"rh-prod\".cpu_info_video_raw raw_data INNER JOIN \"rh-prod\".versions_to_compare vtc ON raw_data.all_fields=vtc.lkg_version AND raw_data.insert_day=vtc.lkg_version_date AND raw_data.partner=lower(vtc.partner) WHERE raw_data.platform='{platform}' AND vtc.insert_day = '{rundate}' GROUP BY 1,2,3,4) AS base_version ON a.partner=base_version.partner AND a.marker=base_version.marker AND a.runid=base_version.runid LEFT JOIN (SELECT marker,vtc.runid,raw_data.partner,raw_data.all_fields,sum(cast(raw_data.avg_perc as double)) as avg_perc,sum(cast(raw_data.perc_25 as double)) as perc_25,sum(cast(raw_data.perc_50 as double)) as perc_50,sum(cast(raw_data.perc_75 as double)) as perc_75,sum(cast(raw_data.perc_90 as double)) as perc_90,SUM(CAST(raw_data.perc_99 AS DOUBLE)) AS perc_99,sum(cast(NULLIF(reported_count,'') as integer)) as version_marker_count,sum(cast(NULLIF(total_device_count,'') as integer)) as total_devices,sum(cast(avg_perc as double)) as ver_comp_perc FROM \"rh-prod\".cpu_info_video_raw raw_data INNER JOIN \"rh-prod\".versions_to_compare vtc ON raw_data.all_fields=vtc.version_to_compare AND raw_data.insert_day=vtc.version_to_compare_date AND raw_data.partner=lower(vtc.partner) WHERE raw_data.platform='{platform}' AND vtc.insert_day = '{rundate}' GROUP BY 1,2,3,4) AS compare_version ON a.partner=compare_version.partner AND a.marker=compare_version.marker AND a.runid=compare_version.runid LEFT JOIN ( SELECT lkg_version AS base_version, version_to_compare AS compare_version, runid, lkg_version_date, version_to_compare_date, partner, platform FROM \"rh-prod\".versions_to_compare vtc WHERE vtc.insert_day = '{rundate}' ) AS vtc ON vtc.runid = a.runid LEFT JOIN ( SELECT CAST(total_devices AS integer) AS total_devices, partnerid, platform, insert_day, all_fields FROM \"rh-prod\".total_device_tracker ) AS base_td ON base_td.partnerid = LOWER(vtc.partner) AND base_td.insert_day = vtc.lkg_version_date AND base_td.all_fields = vtc.base_version LEFT JOIN ( SELECT CAST(total_devices AS integer) AS total_devices, partnerid, platform, insert_day, all_fields FROM \"rh-prod\".total_device_tracker ) AS compare_td ON compare_td.partnerid = LOWER(vtc.partner) AND compare_td.insert_day = vtc.version_to_compare_date AND compare_td.all_fields = vtc.compare_version) AS b LEFT JOIN(SELECT aa.marker,aa.base_version,aa.comparison_type,aa.partner,STDDEV(cast(aa.marker_perc as decimal)) as base_version_std_data,AVG(cast(aa.marker_perc as decimal)) as base_version_avg_data FROM (SELECT b.compare_date,b.marker,b.base_version,vtc.comparison_type as comparison_type,b.base_metrics as marker_perc,b.partner FROM \"rh-prod\".cpu_info_video_compare AS b INNER JOIN \"rh-prod\".versions_to_compare AS vtc ON b.run_id=vtc.runid
      AND b.base_version = vtc.lkg_version
      AND b.partner =lower(vtc.partner)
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
            4) AS avg_data ON b.marker=avg_data.marker
AND b.base_version=avg_data.base_version
AND b.partner = avg_data.partner
AND avg_data.comparison_type=b.comparison_type;

/////////////////////////////////////////////////////////////////////////////////////////////////////////////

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