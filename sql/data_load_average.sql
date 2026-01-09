-- aggregation query to calculate average system load
WITH averaged_markers AS (
    SELECT 
        insert_day, 
        partner, 
        version AS all_fields, 
        marker_name, 
        mac, 
        AVG(CAST(sp.max AS DECIMAL(38, 2))) AS avg_max_value 
    FROM 
        lightweight_telemetry.rdkv_performance_markers_raw sp 
    WHERE 
        sp.year = '{year}' 
        AND sp.month = '{month}' 
        AND sp.day = '{day}' 
        AND sp.insert_day = '{rundate}' 
        AND sp.marker_name IN ('Load_Average') 
    GROUP BY 
        1, 2, 3, 4, 5
),
categorized_markers AS (
    SELECT 
        insert_day, 
        partner, 
        all_fields, 
        marker_name, 
        CASE 
            WHEN ROUND(avg_max_value, 2) < 1 THEN 'System Load Average 0-1' 
            WHEN ROUND(avg_max_value, 2) >= 1 AND ROUND(avg_max_value, 2) < 2 THEN 'System Load Average 1-2' 
            WHEN ROUND(avg_max_value, 2) >= 2 AND ROUND(avg_max_value, 2) < 3 THEN 'System Load Average 2-3' 
            WHEN ROUND(avg_max_value, 2) >= 3 AND ROUND(avg_max_value, 2) < 4 THEN 'System Load Average 3-4' 
            WHEN ROUND(avg_max_value, 2) >= 4 THEN 'System Load Average 4+' 
        END AS marker, 
        COUNT(DISTINCT(mac)) AS mac_count 
    FROM 
        averaged_markers 
    GROUP BY 
        1, 2, 3, 4, 5
)
SELECT 
    a.insert_day, 
    a.marker, 
    a.all_fields, 
    a.partner, 
    'data_load_average' AS parameter, 
    a.mac_count AS reported_count, 
    t.total_devices AS total_device_count, 
    IF(
        t.total_devices = 0, 
        NULL, 
        CAST(
            CAST(a.mac_count AS DOUBLE) / CAST(t.total_devices AS DOUBLE) * 100 AS DECIMAL(10, 4)
        )
    ) AS marker_perc 
FROM 
    categorized_markers a 
LEFT JOIN (
    SELECT DISTINCT 
        insert_day, 
        LOWER(partnerid) AS partner, 
        all_fields, 
        COALESCE(CAST(NULLIF(total_devices, '') AS INTEGER), 0) AS total_devices 
    FROM 
        "rh-prod".total_device_tracker 
    WHERE 
        year = '{year}' 
        AND month = '{month}' 
        AND day = '{day}' 
        AND insert_day = '{rundate}' 
        AND platform = 'rdkv' 
    GROUP BY 
        1, 2, 3, 4
) t 
ON 
    a.all_fields = t.all_fields 
    AND a.partner = t.partner 
    AND a.insert_day = t.insert_day;

"BUCKET":"rdk-rh-data",
"COLLECTION_NAME":"data_load_average",
"DATA_SOURCES_CHECK":[
    "SELECT COUNT(*) from lightweight_telemetry.rdkv_performance_markers_raw WHERE insert_day = '{rundate}' and year='{year}' and month='{month}' and day='{day}';"
]


-- DECISION QUERY

SELECT 
    b.*,
    CASE 
        WHEN b.percentage_diff >= 10 THEN 'No Go' 
        WHEN b.percentage_diff < 10 THEN 'Go' 
    END as decision,
    round(cast(avg_data.base_version_avg_data as double), 4) as moving_average,
    round(cast(avg_data.base_version_std_data as double), 4) as std_dev 
FROM (
    SELECT DISTINCT 
        '{rundate}' as compare_date,
        a.runid as run_id,
        coalesce(base_version.all_fields, vtc.base_version) as base_version,
        coalesce(compare_version.all_fields, vtc.compare_version) as compare_version,
        'data_load_average' as parameter,
        a.partner as partner,
        a.marker as marker,
        '{platform}' as platform,
        a.comparison_type,
        a.current_penetration,
        coalesce(base_version.lkg_marker_count, 0) as base_affected_count,
        coalesce(compare_version.version_marker_count, 0) as compare_affected_count,
        coalesce(base_version.lkg_perc, 0) as base_metrics,
        coalesce(compare_version.ver_comp_perc, 0) as compare_metrics,
        coalesce((((coalesce(compare_version.ver_comp_perc, 0) - base_version.lkg_perc) / nullif(base_version.lkg_perc, 0)) * 100), 0) as percentage_diff,
        COALESCE(base_version.total_devices, base_td.total_devices) AS base_version_total_devices,
        COALESCE(compare_version.total_devices, compare_td.total_devices) AS compare_version_total_devices 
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
            \"rh-prod\".data_load_average_raw raw_data 
        INNER JOIN 
            \"rh-prod\".versions_to_compare vtc 
        ON 
            raw_data.all_fields = vtc.lkg_version 
            AND raw_data.insert_day = vtc.lkg_version_date 
            AND raw_data.partner = lower(vtc.partner) 
        WHERE 
            raw_data.platform = '{platform}' 
            AND raw_data.parameter = 'data_load_average' 
            AND vtc.insert_day = '{rundate}' 
        GROUP BY 
            1, 2, 3, 4, 5, 6, 7 
        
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
            \"rh-prod\".data_load_average_raw raw_data 
        INNER JOIN 
            \"rh-prod\".versions_to_compare vtc 
        ON 
            raw_data.all_fields = vtc.version_to_compare 
            AND raw_data.insert_day = vtc.version_to_compare_date 
            AND raw_data.partner = lower(vtc.partner) 
        WHERE 
            raw_data.platform = '{platform}' 
            AND raw_data.parameter = 'data_load_average' 
            AND vtc.insert_day = '{rundate}' 
        GROUP BY 
            1, 2, 3, 4, 5, 6, 7
    ) a 
    LEFT JOIN (
        SELECT 
            marker,
            vtc.runid,
            raw_data.partner,
            raw_data.all_fields,
            sum(cast(nullif(reported_count, '') as integer)) as lkg_marker_count,
            sum(cast(nullif(total_device_count, '') as integer)) as total_devices, 
            sum(cast(NULLIF(marker_perc, '') as double)) as lkg_perc 
        FROM 
            \"rh-prod\".data_load_average_raw raw_data 
        INNER JOIN 
            \"rh-prod\".versions_to_compare vtc 
        ON 
            raw_data.all_fields = vtc.lkg_version 
            AND raw_data.insert_day = vtc.lkg_version_date 
            AND raw_data.partner = lower(vtc.partner) 
        WHERE 
            raw_data.platform = '{platform}' 
            AND raw_data.parameter = 'data_load_average' 
            AND vtc.insert_day = '{rundate}' 
        GROUP BY 
            1, 2, 3, 4
    ) AS base_version 
    ON 
        a.partner = base_version.partner 
        AND a.marker = base_version.marker 
        AND a.runid = base_version.runid 
    LEFT JOIN (
        SELECT 
            marker,
            vtc.runid,
            raw_data.partner,
            raw_data.all_fields,
            sum(cast(nullif(reported_count, '') as integer)) as version_marker_count,
            sum(cast(nullif(total_device_count, '') as integer)) as total_devices,
            sum(cast(NULLIF(marker_perc, '') as double)) as ver_comp_perc 
        FROM 
            \"rh-prod\".data_load_average_raw raw_data 
        INNER JOIN 
            \"rh-prod\".versions_to_compare vtc 
        ON 
            raw_data.all_fields = vtc.version_to_compare 
            AND raw_data.insert_day = vtc.version_to_compare_date 
            AND raw_data.partner = lower(vtc.partner) 
        WHERE 
            raw_data.platform = '{platform}' 
            AND raw_data.parameter = 'data_load_average' 
            AND vtc.insert_day = '{rundate}' 
        GROUP BY 
            1, 2, 3, 4
    ) AS compare_version 
    ON 
        a.partner = compare_version.partner 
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
            \"rh-prod\".versions_to_compare vtc 
        WHERE 
            vtc.insert_day = '{rundate}'
    ) AS vtc 
    ON 
        vtc.runid = a.runid 
    LEFT JOIN (
        SELECT 
            CAST(total_devices AS integer) AS total_devices, 
            partnerid, 
            platform, 
            insert_day, 
            all_fields 
        FROM 
            \"rh-prod\".total_device_tracker
    ) AS base_td 
    ON 
        base_td.partnerid = LOWER(vtc.partner) 
        AND base_td.insert_day = vtc.lkg_version_date 
        AND base_td.all_fields = vtc.base_version 
    LEFT JOIN (
        SELECT 
            CAST(total_devices AS integer) AS total_devices, 
            partnerid, 
            platform, 
            insert_day, 
            all_fields 
        FROM 
            \"rh-prod\".total_device_tracker
    ) AS compare_td 
    ON 
        compare_td.partnerid = LOWER(vtc.partner) 
        AND compare_td.insert_day = vtc.version_to_compare_date 
        AND compare_td.all_fields = vtc.compare_version
) AS b 
LEFT JOIN (
    SELECT 
        aa.marker,
        aa.base_version,
        aa.comparison_type,
        aa.partner,
        STDDEV(cast(aa.marker_perc as decimal)) as base_version_std_data,
        AVG(cast(aa.marker_perc as decimal)) as base_version_avg_data 
    FROM (
        SELECT 
            b.compare_date,
            b.marker,
            b.base_version,
            vtc.comparison_type as comparison_type,
            b.base_metrics as marker_perc,
            b.partner 
        FROM 
            \"rh-prod\".data_load_average_compare AS b 
        INNER JOIN 
            \"rh-prod\".versions_to_compare AS vtc 
        ON 
            b.run_id = vtc.runid 
            AND b.base_version = vtc.lkg_version 
            AND b.partner = lower(vtc.partner) 
        WHERE 
            b.parameter = 'data_load_average' 
            AND compare_date BETWEEN date_format(date_parse('{rundate}', '%Y-%m-%d') - interval '15' day, '%Y-%m-%d') AND '{rundate}' 
        GROUP BY 
            1, 2, 3, 4, 5, 6
    ) AS aa 
    GROUP BY 
        1, 2, 3, 4
) AS avg_data 
ON 
    b.marker = avg_data.marker 
    AND b.base_version = avg_data.base_version 
    AND b.partner = avg_data.partner 
    AND avg_data.comparison_type = b.comparison_type;


-- DECISION QUERY SUMMARY
-- This query determines whether a software version is suitable for deployment based on system load metrics.
-- It compares the data_load_average metrics between a base version and comparison version to make a "Go" or "No Go" decision.
--
-- DECISION FORMULA EXPLANATION:
-- 1. When percentage_diff >= 10: Decision = "No Go"
--    This means if the new version shows 10% or more increase in system load compared to base version, it's rejected
--
-- 2. When percentage_diff < 10: Decision = "Go"
--    If the increase is less than 10%, the new version is approved for deployment
--
-- The query also calculates:
-- - moving_average: The 15-day rolling average of base version metrics (for stability comparison)
-- - std_dev: Standard deviation to measure variability in the base metrics
--
-- Percentage difference calculation:
-- percentage_diff = ((compare_metrics - base_metrics) / base_metrics) * 100
--
-- This approach ensures new software versions don't introduce significant performance degradation
-- in terms of system load before being approved for deployment.