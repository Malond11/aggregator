--- AGGREGATE QUERY
SELECT
    a.insert_day,
    a.marker_name AS marker,
    a.partner,
    a.all_fields,
    a.avg_perc,
    a.devices_reported,
    a.perc_25,
    a.perc_50,
    a.perc_75,
    a.perc_90,
    a.perc_99,
    t.total_devices AS total_device_count
FROM (
    SELECT
        sp.insert_day,
        sp.marker_name,
        sp.partner,
        sp.version AS all_fields,
        CAST(AVG(sp.mean) AS DECIMAL(38, 2)) AS avg_perc,
        COUNT(*) AS devices_reported,
        ROUND(approx_percentile(sp.mean, 0.25), 2) AS perc_25,
        ROUND(approx_percentile(sp.mean, 0.50), 2) AS perc_50,
        ROUND(approx_percentile(sp.mean, 0.75), 2) AS perc_75,
        ROUND(approx_percentile(sp.mean, 0.90), 2) AS perc_90,
        ROUND(approx_percentile(sp.mean, 0.99), 2) AS perc_99
    FROM
        rh2_dev.rdkb_splitmarkers_raw sp
    WHERE
        sp.year = '{year}'
        AND sp.month = '{month}'
        AND sp.day = '{day}'
        AND sp.insert_day = '{rundate}'
        AND sp.marker_name IN (
            'btime_cpenter', 'btime_cpexit', 'btime_eth', 'btime_laninit',
            'btime_mesh', 'btime_moca', 'btime_oprtnl', 'btime_wanup',
            'btime_wcpenter', 'btime_wcpexit', 'btime_webpa',
            'btime_wifibcast', 'btime_xhome'
        )
        AND sp.mean < 1000
    GROUP BY
        sp.insert_day, sp.marker_name, sp.partner, sp.version
) AS a
LEFT JOIN (
    SELECT
        DISTINCT insert_day,
        LOWER(partnerid) AS partner,
        all_fields,
        COALESCE(CAST(NULLIF(total_devices, '') AS INTEGER), 0) AS total_devices
    FROM
        rh2_dev.total_device_tracker
    WHERE
        year = '{year}'
        AND month = '{month}'
        AND day = '{day}'
        AND insert_day = '{rundate}'
        AND platform = 'rdkb'
    GROUP BY
        insert_day, partner, all_fields, total_devices
) AS t
ON
    a.all_fields = t.all_fields
    AND a.partner = t.partner
    AND a.insert_day = t.insert_day;

-- DECISION LOGIC QUERY

SELECT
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
    b.base_metrics,
    b.compare_metrics,
    b.percentage_diff,
    b.base_version_total_devices,
    b.compare_version_total_devices,
    CASE
        WHEN (b.base_affected_count = 0) THEN 'No Go'
        WHEN (
            avg_data.comparison_type = 'Date Wise Comparison'
            AND ((3 * avg_data.base_version_std_data + avg_data.base_version_avg_data) < b.compare_metrics)
            AND (((b.compare_metrics - b.base_metrics) / b.base_metrics) * 100 > 100.0)
            AND (b.compare_metrics > 0.05)
        ) THEN 'No Go'
        WHEN b.compare_metrics < 0.00021 THEN 'Go'
        WHEN (
            avg_data.comparison_type != 'Date Wise Comparison'
            AND ((b.compare_metrics - avg_data.base_version_avg_data) > 2)
            AND ((3 * avg_data.base_version_std_data + avg_data.base_version_avg_data) < b.compare_metrics)
        ) THEN 'No Go'
        ELSE 'Go'
    END AS decision,
    ROUND(CAST(avg_data.base_version_avg_data AS DOUBLE), 4) AS moving_average,
    ROUND(CAST(avg_data.base_version_std_data AS DOUBLE), 4) AS std_dev,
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
    b.platform
FROM (
    SELECT DISTINCT
        '{rundate}' AS compare_date,
        a.runid AS run_id,
        COALESCE(base_version.all_fields, vtc.base_version) AS base_version,
        COALESCE(compare_version.all_fields, vtc.compare_version) AS compare_version,
        'bootup_time' AS parameter,
        a.partner AS partner,
        a.marker AS marker,
        a.comparison_type,
        a.current_penetration,
        COALESCE(base_version.lkg_marker_count, 0) AS base_affected_count,
        COALESCE(compare_version.version_marker_count, 0) AS compare_affected_count,
        COALESCE(base_version.lkg_perc, 0) AS base_metrics,
        COALESCE(compare_version.ver_comp_perc, 0) AS compare_metrics,
        COALESCE(
            ((COALESCE(compare_version.ver_comp_perc, 0) - base_version.lkg_perc) / NULLIF(base_version.lkg_perc, 0)) * 100,
            0
        ) AS percentage_diff,
        COALESCE(base_version.total_devices, base_td.total_devices) AS base_version_total_devices,
        COALESCE(compare_version.total_devices, compare_td.total_devices) AS compare_version_total_devices,
        COALESCE(base_version.lkg_perc, 0) AS base_avg_perc,
        COALESCE(base_version.perc_25, 0) AS base_perc_25,
        COALESCE(base_version.perc_50, 0) AS base_perc_50,
        COALESCE(base_version.perc_75, 0) AS base_perc_75,
        COALESCE(base_version.perc_90, 0) AS base_perc_90,
        COALESCE(base_version.perc_99, 0) AS base_perc_99,
        COALESCE(compare_version.ver_comp_perc, 0) AS compare_avg_perc,
        COALESCE(compare_version.perc_25, 0) AS compare_perc_25,
        COALESCE(compare_version.perc_50, 0) AS compare_perc_50,
        COALESCE(compare_version.perc_75, 0) AS compare_perc_75,
        COALESCE(compare_version.perc_90, 0) AS compare_perc_90,
        COALESCE(compare_version.perc_99, 0) AS compare_perc_99,
        '{platform}' AS platform
    FROM (
        SELECT
            raw_data.insert_day,
            marker,
            vtc.runid,
            raw_data.all_fields,
            raw_data.partner,
            vtc.comparison_type,
            vtc.current_penetration
        FROM
            rh2_dev.bootuptime_raw raw_data
            INNER JOIN rh2_dev.versions_to_compare vtc
                ON raw_data.all_fields = vtc.lkg_version
                AND raw_data.insert_day = vtc.lkg_version_date
                AND raw_data.partner = LOWER(vtc.partner)
        WHERE
            raw_data.platform = '{platform}'
            AND vtc.insert_day = '{rundate}'
        GROUP BY 1, 2, 3, 4, 5, 6, 7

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
            rh2_dev.bootuptime_raw raw_data
            INNER JOIN rh2_dev.versions_to_compare vtc
                ON raw_data.all_fields = vtc.version_to_compare
                AND raw_data.insert_day = vtc.version_to_compare_date
                AND raw_data.partner = LOWER(vtc.partner)
        WHERE
            raw_data.platform = '{platform}'
            AND vtc.insert_day = '{rundate}'
        GROUP BY 1, 2, 3, 4, 5, 6, 7
    ) a
    LEFT JOIN (
        SELECT
            marker,
            vtc.runid,
            raw_data.partner,
            raw_data.all_fields,
            SUM(CAST(NULLIF(reported_count, '') AS INTEGER)) AS lkg_marker_count,
            SUM(CAST(NULLIF(total_device_count, '') AS INTEGER)) AS total_devices,
            SUM(CAST(avg_perc AS DOUBLE)) AS lkg_perc,
            SUM(CAST(raw_data.perc_25 AS DOUBLE)) AS perc_25,
            SUM(CAST(raw_data.perc_50 AS DOUBLE)) AS perc_50,
            SUM(CAST(raw_data.perc_75 AS DOUBLE)) AS perc_75,
            SUM(CAST(raw_data.perc_90 AS DOUBLE)) AS perc_90,
            SUM(CAST(raw_data.perc_99 AS DOUBLE)) AS perc_99
        FROM
            rh2_dev.bootuptime_raw raw_data
            INNER JOIN rh2_dev.versions_to_compare vtc
                ON raw_data.all_fields = vtc.lkg_version
                AND raw_data.insert_day = vtc.lkg_version_date
                AND raw_data.partner = LOWER(vtc.partner)
        WHERE
            raw_data.platform = '{platform}'
            AND vtc.insert_day = '{rundate}'
        GROUP BY 1, 2, 3, 4
    ) AS base_version
        ON a.partner = base_version.partner
        AND a.marker = base_version.marker
        AND a.runid = base_version.runid
    LEFT JOIN (
        SELECT
            marker,
            vtc.runid,
            raw_data.partner,
            raw_data.all_fields,
            SUM(CAST(NULLIF(reported_count, '') AS INTEGER)) AS version_marker_count,
            SUM(CAST(NULLIF(total_device_count, '') AS INTEGER)) AS total_devices,
            SUM(CAST(avg_perc AS DOUBLE)) AS ver_comp_perc,
            SUM(CAST(raw_data.perc_25 AS DOUBLE)) AS perc_25,
            SUM(CAST(raw_data.perc_50 AS DOUBLE)) AS perc_50,
            SUM(CAST(raw_data.perc_75 AS DOUBLE)) AS perc_75,
            SUM(CAST(raw_data.perc_90 AS DOUBLE)) AS perc_90,
            SUM(CAST(raw_data.perc_99 AS DOUBLE)) AS perc_99
        FROM
            rh2_dev.bootuptime_raw raw_data
            INNER JOIN rh2_dev.versions_to_compare vtc
                ON raw_data.all_fields = vtc.version_to_compare
                AND raw_data.insert_day = vtc.version_to_compare_date
                AND raw_data.partner = LOWER(vtc.partner)
        WHERE
            raw_data.platform = '{platform}'
            AND vtc.insert_day = '{rundate}'
        GROUP BY 1, 2, 3, 4
    ) AS compare_version
        ON a.partner = compare_version.partner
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
    ) AS vtc
        ON vtc.runid = a.runid
    LEFT JOIN (
        SELECT
            CAST(total_devices AS INTEGER) AS total_devices,
            partnerid,
            platform,
            insert_day,
            all_fields
        FROM
            rh2_dev.total_device_tracker
    ) AS base_td
        ON base_td.partnerid = LOWER(vtc.partner)
        AND base_td.insert_day = vtc.lkg_version_date
        AND base_td.all_fields = vtc.base_version
    LEFT JOIN (
        SELECT
            CAST(total_devices AS INTEGER) AS total_devices,
            partnerid,
            platform,
            insert_day,
            all_fields
        FROM
            rh2_dev.total_device_tracker
    ) AS compare_td
        ON compare_td.partnerid = LOWER(vtc.partner)
        AND compare_td.insert_day = vtc.version_to_compare_date
        AND compare_td.all_fields = vtc.compare_version
) AS b
LEFT JOIN (
    SELECT
        aa.marker,
        aa.base_version,
        aa.comparison_type,
        aa.partner,
        STDDEV(CAST(NULLIF(aa.marker_perc, '') AS DECIMAL(18,6))) AS base_version_std_data,
        AVG(CAST(NULLIF(aa.marker_perc, '') AS DECIMAL(18,6))) AS base_version_avg_data
    FROM (
        SELECT
            b.compare_date,
            b.marker,
            b.base_version,
            vtc.comparison_type AS comparison_type,
            b.base_metrics AS marker_perc,
            b.partner
        FROM
            rh2_dev.bootuptime_compare AS b
            INNER JOIN rh2_dev.versions_to_compare AS vtc
                ON b.run_id = vtc.runid
                AND b.base_version = vtc.lkg_version
                AND b.partner = LOWER(vtc.partner)
        WHERE
            compare_date BETWEEN DATE_FORMAT(DATE_PARSE('{rundate}', '%Y-%m-%d') - INTERVAL '15' DAY, '%Y-%m-%d')
            AND '{rundate}'
        GROUP BY 1, 2, 3, 4, 5, 6
    ) AS aa
    GROUP BY 1, 2, 3, 4
) AS avg_data
ON
    b.marker = avg_data.marker
    AND b.base_version = avg_data.base_version
    AND b.partner = avg_data.partner
    AND avg_data.comparison_type = b.comparison_type;


-- LOGIC SUMMARY
-- Decision logic determines if the bootup time comparison between base and compare versions is a "Go" or "No Go".
-- The decision is based on the following rules:
--   1. If base_affected_count = 0, then 'No Go'
--   2. If comparison_type is 'Date Wise Comparison' and:
--        (3 * base_version_std_data + base_version_avg_data) < compare_metrics
--        AND percentage_diff > 100%
--        AND compare_metrics > 0.05
--      then 'No Go'
--   3. If compare_metrics < 0.00021, then 'Go'
--   4. If comparison_type is not 'Date Wise Comparison' and:
--        (compare_metrics - base_version_avg_data) > 2
--        AND (3 * base_version_std_data + base_version_avg_data) < compare_metrics
--      then 'No Go'
--   5. Otherwise, 'Go'

-- Formula for percentage_diff:
--   percentage_diff = ((compare_metrics - base_metrics) / base_metrics) * 100

-- Formula for threshold:
--   threshold = 3 * base_version_std_data + base_version_avg_data

-- Decision formula (simplified):
--   IF base_affected_count = 0 THEN 'No Go'
--   ELSE IF comparison_type = 'Date Wise Comparison' AND threshold < compare_metrics AND percentage_diff > 100 AND compare_metrics > 0.05 THEN 'No Go'
--   ELSE IF compare_metrics < 0.00021 THEN 'Go'
--   ELSE IF comparison_type != 'Date Wise Comparison' AND (compare_metrics - base_version_avg_data) > 2 AND threshold < compare_metrics THEN 'No Go'
--   ELSE 'Go'