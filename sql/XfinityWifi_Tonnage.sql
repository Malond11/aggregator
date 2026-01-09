WITH base_version AS (
    SELECT
        raw_data.calendar_date,
        raw_data.ssid,
        vtc.RunID,
        vtc.lkg_version AS base_version,
        vtc.partner,
        SUM(raw_data.called_mac_count) AS lkg_marker_count,
        SUM(raw_data.total_device_count) AS total_devices,
        SUM(raw_data.tonnage) AS lkg_perc,
        SUM(CAST(raw_data.perc_25 AS DOUBLE)) AS perc_25,
        SUM(CAST(raw_data.perc_50 AS DOUBLE)) AS perc_50,
        SUM(CAST(raw_data.perc_75 AS DOUBLE)) AS perc_75,
        SUM(CAST(raw_data.perc_90 AS DOUBLE)) AS perc_90,
        SUM(CAST(raw_data.perc_99 AS DOUBLE)) AS perc_99
    FROM
        rh2_dev.pre_aggr_tonnage AS raw_data
        INNER JOIN rh2_dev.versions_to_compare AS vtc
            ON raw_data.all_fields = UPPER(vtc.lkg_version)
            AND raw_data.calendar_date = vtc.insert_day
    WHERE
        vtc.insert_day = '{date}'
        AND vtc.partner = 'Comcast'
    GROUP BY
        raw_data.calendar_date,
        raw_data.ssid,
        vtc.RunID,
        vtc.lkg_version,
        vtc.partner
),
compare_version AS (
    SELECT
        raw_data.calendar_date,
        raw_data.ssid,
        vtc.RunID,
        vtc.version_to_compare AS compare_version,
        vtc.partner,
        vtc.comparison_type,
        vtc.current_penetration,
        SUM(raw_data.called_mac_count) AS version_marker_count,
        SUM(raw_data.total_device_count) AS total_devices,
        SUM(raw_data.tonnage) AS ver_comp_perc,
        SUM(CAST(raw_data.perc_25 AS DOUBLE)) AS perc_25,
        SUM(CAST(raw_data.perc_50 AS DOUBLE)) AS perc_50,
        SUM(CAST(raw_data.perc_75 AS DOUBLE)) AS perc_75,
        SUM(CAST(raw_data.perc_90 AS DOUBLE)) AS perc_90,
        SUM(CAST(raw_data.perc_99 AS DOUBLE)) AS perc_99
    FROM
        rh2_dev.pre_aggr_tonnage AS raw_data
        INNER JOIN rh2_dev.versions_to_compare AS vtc
            ON raw_data.all_fields = UPPER(vtc.version_to_compare)
            AND raw_data.calendar_date = vtc.insert_day
    WHERE
        vtc.insert_day = '{date}'
        AND vtc.partner = 'Comcast'
    GROUP BY
        raw_data.calendar_date,
        raw_data.ssid,
        vtc.RunID,
        vtc.version_to_compare,
        vtc.partner,
        vtc.comparison_type,
        vtc.current_penetration
),
avg_data AS (
    SELECT
        aa.ssid,
        aa.lkg_version,
        aa.comparison_type,
        aa.current_penetration,
        STDDEV(aa.marker_perc) AS base_version_std_data,
        AVG(aa.marker_perc) AS base_version_avg_data
    FROM (
        SELECT
            b.calendar_date,
            b.ssid,
            vtc.lkg_version,
            vtc.comparison_type AS comparison_type,
            vtc.current_penetration AS current_penetration,
            b.tonnage AS marker_perc
        FROM
            rh2_dev.pre_aggr_tonnage AS b
            INNER JOIN rh2_dev.versions_to_compare vtc
                ON b.all_fields = UPPER(vtc.lkg_version)
        WHERE
            date_diff('day', DATE(b.calendar_date), DATE('{date}')) <= 15
        GROUP BY
            b.calendar_date,
            b.ssid,
            vtc.lkg_version,
            vtc.comparison_type,
            b.tonnage,
            vtc.current_penetration
    ) AS aa
    GROUP BY
        aa.ssid,
        aa.lkg_version,
        aa.comparison_type,
        aa.current_penetration
)
SELECT DISTINCT
    base_version.calendar_date AS compare_date,
    'Wifi_Tonnage' AS parameter,
    CASE
        WHEN base_version.ssid = 'Open' THEN 'Unsecured'
        ELSE base_version.ssid
    END AS marker,
    'rdkb' AS platform,
    base_version.partner,
    base_version.RunID AS run_id,
    base_version.base_version,
    compare_version.compare_version,
    compare_version.comparison_type,
    compare_version.current_penetration,
    CAST(base_version.lkg_marker_count AS BIGINT) AS base_affected_count,
    CAST(compare_version.version_marker_count AS BIGINT) AS compare_affected_count,
    CAST(base_version.total_devices AS BIGINT) AS base_total_device_count,
    CAST(compare_version.total_devices AS BIGINT) AS compare_total_device_count,
    CAST(base_version.lkg_perc AS REAL) AS base_metrics,
    CAST(compare_version.ver_comp_perc AS REAL) AS compare_metrics,
    COALESCE(base_version.perc_25, 0) AS base_perc_25,
    COALESCE(base_version.perc_50, 0) AS base_perc_50,
    COALESCE(base_version.perc_75, 0) AS base_perc_75,
    COALESCE(base_version.perc_90, 0) AS base_perc_90,
    COALESCE(base_version.perc_99, 0) AS base_perc_99,
    COALESCE(compare_version.perc_25, 0) AS compare_perc_25,
    COALESCE(compare_version.perc_50, 0) AS compare_perc_50,
    COALESCE(compare_version.perc_75, 0) AS compare_perc_75,
    COALESCE(compare_version.perc_90, 0) AS compare_perc_90,
    COALESCE(compare_version.perc_99, 0) AS compare_perc_99,
    CAST(
        ABS(
            base_version.lkg_perc / NULLIF(base_version.lkg_marker_count, 0)
            - compare_version.ver_comp_perc / NULLIF(compare_version.version_marker_count, 0)
        ) AS REAL
    ) * 100 AS difference,
    CASE
        WHEN ABS(
            base_version.lkg_perc / NULLIF(base_version.lkg_marker_count, 0)
            - compare_version.ver_comp_perc / NULLIF(compare_version.version_marker_count, 0)
        ) > 25 THEN 'No Go'
        ELSE 'Go'
    END AS decision
FROM
    compare_version
    LEFT JOIN base_version
        ON base_version.ssid = compare_version.ssid
        AND base_version.RunID = compare_version.RunID
    LEFT JOIN avg_data
        ON base_version.ssid = avg_data.ssid
        AND base_version.base_version = avg_data.lkg_version
GROUP BY
    base_version.calendar_date,
    base_version.RunID,
    base_version.base_version,
    compare_version.compare_version,
    base_version.partner,
    base_version.ssid,
    base_version.lkg_marker_count,
    compare_version.version_marker_count,
    base_version.total_devices,
    compare_version.total_devices,
    base_version.lkg_perc,
    compare_version.ver_comp_perc,
    avg_data.base_version_std_data,
    avg_data.base_version_avg_data,
    compare_version.comparison_type,
    compare_version.current_penetration,
    COALESCE(compare_version.perc_25, 0),
    COALESCE(compare_version.perc_50, 0),
    COALESCE(compare_version.perc_75, 0),
    COALESCE(compare_version.perc_90, 0),
    COALESCE(compare_version.perc_99, 0),
    COALESCE(base_version.perc_25, 0),
    COALESCE(base_version.perc_50, 0),
    COALESCE(base_version.perc_75, 0),
    COALESCE(base_version.perc_90, 0),
    COALESCE(base_version.perc_99, 0)
;