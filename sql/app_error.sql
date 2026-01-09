-- AGGREGATION_ATHENA_QUERY: App Errors Analysis with Go/No Go Decision Logic
SELECT DISTINCT
    b.compare_date,
    b.run_id,
    b.base_version,
    b.compare_version,
    b.parameter,
    b.partner,
    b.error_code,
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
        WHEN (b.compare_affected_count > 2)
            AND ((b.compare_metrics - b.base_metrics) / b.base_metrics * 100 > 30)
            AND (b.compare_metrics > 0.02)
        THEN 'No Go'
        ELSE 'Go'
    END AS decision,
    ROUND(CAST(avg_data.base_version_avg_data AS DOUBLE), 4) AS moving_average,
    ROUND(CAST(avg_data.base_version_std_data AS DOUBLE), 4) AS std_dev,
    '{platform}' AS platform
FROM (
    SELECT DISTINCT
        '{rundate}' AS compare_date,
        a.runid AS run_id,
        COALESCE(base_version.all_fields, vtc.base_version) AS base_version,
        COALESCE(compare_version.all_fields, vtc.compare_version) AS compare_version,
        'app_errors' AS parameter,
        a.partner AS partner,
        a.error_code AS error_code,
        a.comparison_type,
        a.current_penetration,
        COALESCE(base_version.lkg_marker_count, 0) AS base_affected_count,
        COALESCE(compare_version.version_marker_count, 0) AS compare_affected_count,
        COALESCE(base_version.lkg_perc, 0) AS base_metrics,
        COALESCE(compare_version.ver_comp_perc, 0) AS compare_metrics,
        COALESCE(
            ((COALESCE(compare_version.ver_comp_perc, 0) - base_version.lkg_perc) / NULLIF(base_version.lkg_perc, 0) * 100),
            0
        ) AS percentage_diff,
        COALESCE(base_version.total_devices, base_td.total_devices) AS base_version_total_devices,
        COALESCE(compare_version.total_devices, compare_td.total_devices) AS compare_version_total_devices
    FROM (
        -- Base version data union
        SELECT
            raw_data.insert_day,
            error_code,
            vtc.runid,
            raw_data.all_fields,
            raw_data.partner,
            vtc.comparison_type,
            vtc.current_penetration
        FROM "rh-prod".app_errors_raw raw_data
        INNER JOIN "rh-prod".versions_to_compare vtc
            ON raw_data.all_fields = vtc.lkg_version
            AND raw_data.insert_day = vtc.lkg_version_date
            AND raw_data.partner = LOWER(vtc.Partner)
        WHERE raw_data.platform = '{platform}'
            AND vtc.insert_day = '{rundate}'
        GROUP BY 1, 2, 3, 4, 5, 6, 7

        UNION

        -- Compare version data union
        SELECT
            raw_data.insert_day,
            error_code,
            vtc.runid,
            vtc.version_to_compare,
            raw_data.partner,
            vtc.comparison_type,
            vtc.current_penetration
        FROM "rh-prod".app_errors_raw raw_data
        INNER JOIN "rh-prod".versions_to_compare vtc
            ON raw_data.all_fields = vtc.version_to_compare
            AND raw_data.insert_day = vtc.version_to_compare_date
            AND raw_data.partner = LOWER(vtc.Partner)
        WHERE raw_data.platform = '{platform}'
            AND vtc.insert_day = '{rundate}'
        GROUP BY 1, 2, 3, 4, 5, 6, 7
    ) a
    -- Base version metrics
    LEFT JOIN (
        SELECT
            error_code,
            vtc.runid,
            raw_data.partner,
            raw_data.all_fields,
            SUM(CAST(NULLIF(reported_count, '') AS INTEGER)) AS lkg_marker_count,
            SUM(CAST(NULLIF(total_device_count, '') AS INTEGER)) AS total_devices,
            SUM(CAST(NULLIF(marker_perc, '') AS DOUBLE)) AS lkg_perc
        FROM "rh-prod".app_errors_raw raw_data
        INNER JOIN "rh-prod".versions_to_compare vtc
            ON raw_data.all_fields = vtc.lkg_version
            AND raw_data.insert_day = vtc.lkg_version_date
            AND raw_data.partner = LOWER(vtc.Partner)
        WHERE raw_data.platform = '{platform}'
            AND vtc.insert_day = '{rundate}'
        GROUP BY 1, 2, 3, 4
    ) AS base_version
        ON a.partner = base_version.partner
        AND a.error_code = base_version.error_code
        AND a.runid = base_version.runid
    -- Compare version metrics
    LEFT JOIN (
        SELECT
            error_code,
            vtc.runid,
            raw_data.partner,
            raw_data.all_fields,
            SUM(CAST(NULLIF(reported_count, '') AS INTEGER)) AS version_marker_count,
            SUM(CAST(NULLIF(total_device_count, '') AS INTEGER)) AS total_devices,
            SUM(CAST(NULLIF(marker_perc, '') AS DOUBLE)) AS ver_comp_perc
        FROM "rh-prod".app_errors_raw raw_data
        INNER JOIN "rh-prod".versions_to_compare vtc
            ON raw_data.all_fields = vtc.version_to_compare
            AND raw_data.insert_day = vtc.version_to_compare_date
            AND raw_data.partner = LOWER(vtc.Partner)
        WHERE raw_data.platform = '{platform}'
            AND vtc.insert_day = '{rundate}'
        GROUP BY 1, 2, 3, 4
    ) AS compare_version
        ON a.partner = compare_version.partner
        AND a.error_code = compare_version.error_code
        AND a.runid = compare_version.runid
    -- Version comparison metadata
    LEFT JOIN (
        SELECT
            lkg_version AS base_version,
            version_to_compare AS compare_version,
            runid,
            lkg_version_date,
            version_to_compare_date,
            partner,
            platform
        FROM "rh-prod".versions_to_compare vtc
        WHERE vtc.insert_day = '{rundate}'
    ) AS vtc
        ON vtc.runid = a.runid
    -- Base version total device counts
    LEFT JOIN (
        SELECT
            CAST(total_devices AS INTEGER) AS total_devices,
            partnerid,
            platform,
            insert_day,
            all_fields
        FROM "rh-prod".total_device_tracker
    ) AS base_td
        ON base_td.partnerid = LOWER(vtc.partner)
        AND base_td.insert_day = vtc.lkg_version_date
        AND base_td.all_fields = vtc.base_version
    -- Compare version total device counts
    LEFT JOIN (
        SELECT
            CAST(total_devices AS INTEGER) AS total_devices,
            partnerid,
            platform,
            insert_day,
            all_fields
        FROM "rh-prod".total_device_tracker
    ) AS compare_td
        ON compare_td.partnerid = LOWER(vtc.partner)
        AND compare_td.insert_day = vtc.version_to_compare_date
        AND compare_td.all_fields = vtc.compare_version
) AS b
-- Historical moving average and standard deviation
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
        FROM "rh-prod".app_errors_compare AS b
        INNER JOIN "rh-prod".versions_to_compare AS vtc
            ON b.run_id = vtc.runid
            AND b.base_version = vtc.lkg_version
            AND b.partner = LOWER(vtc.Partner)
        WHERE compare_date BETWEEN DATE_FORMAT(DATE_PARSE('{rundate}', '%Y-%m-%d') - INTERVAL '15' DAY, '%Y-%m-%d')
            AND '{rundate}'
        GROUP BY 1, 2, 3, 4, 5, 6
    ) AS aa
    GROUP BY 1, 2, 3, 4
) AS avg_data
    ON b.error_code = avg_data.marker
    AND b.base_version = avg_data.base_version
    AND b.partner = avg_data.partner
    AND avg_data.comparison_type = b.comparison_type;

-- ATHENA_QUERY: Raw Data Extraction and Marker Percentage Calculation
WITH unique_versions AS (
    SELECT DISTINCT
        version_to_compare AS version,
        insert_day AS version_date,
        LOWER(partner) AS partner
    FROM "rh-prod".versions_to_compare
    WHERE insert_day = '{rundate}'
        AND platform = '{platform}'
    
    UNION
    
    SELECT DISTINCT
        lkg_version AS all_fields,
        insert_day,
        LOWER(partner) AS partner
    FROM "rh-prod".versions_to_compare
    WHERE insert_day = '{rundate}'
        AND platform = '{platform}'
),
total_devices AS (
    SELECT DISTINCT
        insert_day,
        LOWER(partnerid) AS partner,
        all_fields,
        total_devices
    FROM "rh-prod".total_device_tracker
    WHERE platform = '{platform}'
        AND insert_day = '{rundate}'
    GROUP BY 1, 2, 3, 4
),
raw_data AS (
    SELECT
        vtc.version AS all_fields,
        sift_data.app_name AS error_code,
        sift_data.partner_id AS partner,
        sift_data.code AS code,
        sift_data.insert_date AS insert_day,
        SUM(sift_data.reported_count) AS reported_count
    FROM (
        SELECT
            CAST(a.app_name AS VARCHAR) AS app_name,
            CAST(a.event_code AS VARCHAR) AS event_code,
            CAST(a.partner_id AS VARCHAR) AS partner_id,
            CAST(a.code AS VARCHAR) AS code,
            a.insert_date,
            SPLIT_PART(CONCAT(CAST(a.device_model AS VARCHAR), '_', SUBSTRING(CAST(a.device_os_version AS VARCHAR), 3, LENGTH(CAST(a.device_os_version AS VARCHAR)))), 'P', 1) AS partial_firmware,
            COUNT(DISTINCT(CAST(a.device_serial AS VARCHAR))) AS reported_count
        FROM (
            SELECT
                JSON_EXTRACT(data, '$.partner_id') AS partner_id,
                JSON_EXTRACT(data, '$.event_code') AS event_code,
                JSON_EXTRACT(data, '$.code') AS code,
                JSON_EXTRACT(data, '$.device_serial') AS device_serial,
                JSON_EXTRACT(data, '$.device_model') AS device_model,
                JSON_EXTRACT(data, '$.device_os_version') AS device_os_version,
                JSON_EXTRACT(data, '$.durable_app_id') AS app_name,
                DATE_FORMAT(FROM_UNIXTIME(CAST(REPLACE(CAST(JSON_EXTRACT(data, '$.timestamp') AS VARCHAR), '\"', '') AS DOUBLE)/1000), '%Y-%m-%d') AS insert_date
            FROM "rh-prod".sift2_raw_data
            WHERE year = '{year}'
                AND month = '{month}'
                AND day = '{day}'
        ) AS a
        GROUP BY 1, 2, 3, 4, 5, 6
    ) AS sift_data
    INNER JOIN unique_versions vtc
        ON vtc.version LIKE CONCAT('', CONCAT(sift_data.partial_firmware, '%'))
        AND DATE(vtc.version_date) = DATE(sift_data.insert_date)
        AND LOWER(vtc.partner) = sift_data.partner_id
    WHERE vtc.version_date = '{rundate}'
        AND sift_data.event_code = 'app_error'
    GROUP BY 1, 2, 3, 4, 5
)
SELECT
    t1.insert_day,
    t1.error_code,
    t1.all_fields,
    t1.partner,
    t1.reported_count,
    t.total_devices AS total_device_count,
    CAST(CAST(t1.reported_count AS DOUBLE) / CAST(t.total_devices AS DOUBLE) * 100 AS DECIMAL(10, 4)) AS marker_perc
FROM raw_data AS t1
LEFT JOIN (
    SELECT * FROM total_devices
) AS t
    ON t1.insert_day = t.insert_day
    AND t1.all_fields = t.all_fields
    AND t1.partner = t.partner;
