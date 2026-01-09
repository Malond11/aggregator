WITH base_version AS (
    SELECT DISTINCT
        pa_04002_data.insert_day AS calander_date,
        pa_04002_data.marker,
        pa_04002_data.partner,
        pa_04002_data.runid,
        pa_04002_data.all_fields AS lkg_version,
        NULLIF(pa_04004_data.total_count, 0) AS lkg_version_affected_count,
        pa_04002_data.total_count + NULLIF(pa_04004_data.total_count, 0) AS lkg_version_total_count,
        CAST(
            (pa_04004_data.total_count / CAST((pa_04002_data.total_count + pa_04004_data.total_count) AS DOUBLE))
            AS DECIMAL(10,4)
        ) * 100 AS lkg_verc_perc
    FROM (
        SELECT DISTINCT
            marker,
            vtc.runid,
            all_fields,
            event_code,
            vtc.insert_day,
            raw_data.partner,
            SUM(CAST(reported_count AS INTEGER)) AS total_count
        FROM "rh-prod".app_launch_failure_raw raw_data
        INNER JOIN "rh-prod".versions_to_compare vtc
            ON raw_data.all_fields = vtc.lkg_version
           AND raw_data.insert_day = vtc.lkg_version_date
           AND raw_data.partner = LOWER(vtc.partner)
        WHERE vtc.insert_day = '{rundate}'
          AND raw_data.event_code IN ('pa_04002')
        GROUP BY 1,2,3,4,5,6
    ) pa_04002_data
    LEFT JOIN (
        SELECT
            marker,
            vtc.runid,
            raw_data.all_fields,
            event_code,
            SUM(CAST(reported_count AS INTEGER)) AS total_count
        FROM "rh-prod".app_launch_failure_raw raw_data
        INNER JOIN "rh-prod".versions_to_compare vtc
            ON raw_data.all_fields = vtc.lkg_version
           AND raw_data.insert_day = vtc.lkg_version_date
           AND raw_data.partner = LOWER(vtc.partner)
        WHERE vtc.insert_day = '{rundate}'
          AND raw_data.event_code IN ('pa_04004')
        GROUP BY 1,2,3,4
    ) pa_04004_data
      ON pa_04002_data.marker = pa_04004_data.marker
     AND pa_04002_data.runid = pa_04004_data.runid
     AND pa_04002_data.all_fields = pa_04004_data.all_fields
),
compare_version AS (
    SELECT DISTINCT
        pa_04002_data.insert_day AS calander_date,
        pa_04002_data.marker,
        pa_04002_data.partner,
        pa_04002_data.runid,
        pa_04002_data.all_fields AS version_to_compare,
        NULLIF(pa_04004_data.total_count, 0) AS compare_version_affected_count,
        pa_04002_data.total_count + NULLIF(pa_04004_data.total_count, 0) AS compare_version_total_count,
        CAST(
            (pa_04004_data.total_count / CAST((pa_04002_data.total_count + pa_04004_data.total_count) AS DOUBLE))
            AS DECIMAL(10,4)
        ) * 100 AS comp_verc_perc
    FROM (
        SELECT DISTINCT
            marker,
            vtc.runid,
            all_fields,
            event_code,
            vtc.insert_day,
            raw_data.partner,
            SUM(CAST(reported_count AS INTEGER)) AS total_count
        FROM "rh-prod".app_launch_failure_raw raw_data
        INNER JOIN "rh-prod".versions_to_compare vtc
            ON raw_data.all_fields = vtc.version_to_compare
           AND raw_data.insert_day = vtc.version_to_compare_date
           AND raw_data.partner = LOWER(vtc.partner)
        WHERE vtc.insert_day = '{rundate}'
          AND raw_data.event_code IN ('pa_04002')
        GROUP BY 1,2,3,4,5,6
    ) pa_04002_data
    LEFT JOIN (
        SELECT
            marker,
            vtc.runid,
            raw_data.all_fields,
            event_code,
            SUM(CAST(reported_count AS INTEGER)) AS total_count
        FROM "rh-prod".app_launch_failure_raw raw_data
        INNER JOIN "rh-prod".versions_to_compare vtc
            ON raw_data.all_fields = vtc.version_to_compare
           AND raw_data.insert_day = vtc.version_to_compare_date
           AND raw_data.partner = LOWER(vtc.partner)
        WHERE vtc.insert_day = '{rundate}'
          AND raw_data.event_code IN ('pa_04004')
        GROUP BY 1,2,3,4
    ) pa_04004_data
      ON pa_04002_data.marker = pa_04004_data.marker
     AND pa_04002_data.runid = pa_04004_data.runid
     AND pa_04002_data.all_fields = pa_04004_data.all_fields
)
SELECT DISTINCT
    b.compare_date,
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
    ROUND(b.base_metrics, 4) AS base_metrics,
    ROUND(b.compare_metrics, 4) AS compare_metrics,
    ROUND(b.percentage_diff, 4) AS percentage_diff,
    b.base_version_total_devices,
    b.compare_version_total_devices,
    CASE
        WHEN b.base_affected_count = 0 THEN 'No Go'
        WHEN (avg_data.comparison_type = 'Date Wise Comparison')
             AND ((3 * avg_data.base_version_std_data) + avg_data.base_version_avg_data) < b.compare_metrics
             AND ( ( ( (CASE WHEN b.base_metrics = 0 THEN NULL ELSE (b.compare_metrics - b.base_metrics) / b.base_metrics END) * 100 ) > 100.0 )
                   AND b.compare_metrics > 0.05 )
             THEN 'No Go'
        WHEN b.compare_metrics < 0.00021 THEN 'Go'
        WHEN (avg_data.comparison_type != 'Date Wise Comparison')
             AND (b.compare_metrics - avg_data.base_version_avg_data) > 2
             AND ((3 * avg_data.base_version_std_data) + avg_data.base_version_avg_data) < b.compare_metrics
             THEN 'No Go'
        ELSE 'Go'
    END AS decision,
    ROUND(CAST(avg_data.base_version_avg_data AS DOUBLE),4) AS moving_average,
    ROUND(CAST(avg_data.base_version_std_data AS DOUBLE),4) AS std_dev,
    '{platform}' AS platform
FROM (
    SELECT
        a.compare_date,
        a.runid AS run_id,
        a.base_version,
        a.compare_version,
        a.parameter,
        a.partner,
        a.marker,
        vtc.comparison_type,
        vtc.current_penetration,
        COALESCE(a.base_affected_count,0) AS base_affected_count,
        COALESCE(a.compare_affected_count,0) AS compare_affected_count,
        COALESCE(a.base_metrics,0) AS base_metrics,
        COALESCE(a.compare_metrics,0) AS compare_metrics,
        COALESCE(a.percentage_diff,0) AS percentage_diff,
        COALESCE(a.base_version_total_devices,0) AS base_version_total_devices,
        COALESCE(a.compare_version_total_devices,0) AS compare_version_total_devices
    FROM (
        SELECT
            '{rundate}' AS compare_date,
            base.runid,
            base.lkg_version AS base_version,
            compare.version_to_compare AS compare_version,
            'app_launch_failure' AS parameter,
            base.partner AS partner,
            base.marker AS marker,
            NULLIF(base.lkg_version_affected_count,0) AS base_affected_count,
            COALESCE(compare.compare_version_affected_count, 0) AS compare_affected_count,
            COALESCE(base.lkg_verc_perc,0) AS base_metrics,
            COALESCE(compare.comp_verc_perc,0) AS compare_metrics,
            COALESCE(
                (
                    (NULLIF(compare.comp_verc_perc,0) - NULLIF(base.lkg_verc_perc,0))
                    / NULLIF(base.lkg_verc_perc,0)
                ) * 100,
                0
            ) AS percentage_diff,
            COALESCE(base.lkg_version_total_count,0) AS base_version_total_devices,
            COALESCE(compare.compare_version_total_count,0) AS compare_version_total_devices
        FROM base_version base
        JOIN compare_version compare
          ON base.runid = compare.runid
         AND base.marker = compare.marker
    ) a
    LEFT JOIN (
        SELECT
            lkg_version AS base_version,
            version_to_compare AS compare_version,
            current_penetration,
            comparison_type,
            runid
        FROM "rh-prod".versions_to_compare vtc
        WHERE vtc.insert_day = '{rundate}'
    ) vtc
      ON vtc.runid = a.runid
     AND vtc.base_version = a.base_version
     AND vtc.compare_version = a.compare_version
) b
LEFT JOIN (
    SELECT
        aa.marker,
        aa.base_version,
        aa.comparison_type,
        aa.partner,
        STDDEV(CAST(NULLIF(aa.marker_perc,'') AS DECIMAL(10,4))) AS base_version_std_data,
        AVG(CAST(NULLIF(aa.marker_perc,'') AS DECIMAL(10,4))) AS base_version_avg_data
    FROM (
        SELECT
            b.compare_date,
            b.marker,
            b.base_version,
            vtc.comparison_type AS comparison_type,
            b.base_metrics AS marker_perc,
            b.partner
        FROM "rh-prod".app_launch_failure_compare b
        INNER JOIN "rh-prod".versions_to_compare vtc
          ON b.run_id = vtc.runid
         AND b.base_version = vtc.lkg_version
         AND b.partner = LOWER(vtc.partner)
        WHERE compare_date BETWEEN date_format(date_parse('{rundate}','%Y-%m-%d') - INTERVAL '15' DAY,'%Y-%m-%d')
                              AND '{rundate}'
        GROUP BY 1,2,3,4,5,6
    ) aa
    GROUP BY 1,2,3,4
) avg_data
  ON b.marker = avg_data.marker
 AND b.base_version = avg_data.base_version
 And b.partner = avg_data.partner
 AND avg_data.comparison_type = b.comparison_type;