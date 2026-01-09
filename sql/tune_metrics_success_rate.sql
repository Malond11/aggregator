-- This SQL aggregates tune metrics success rate for various markers and joins with total device counts.

WITH total_devices AS (
    SELECT DISTINCT
        insert_day,
        LOWER(partnerid) AS partner,
        all_fields,
        total_devices
    FROM
        rh2_dev.total_device_tracker
    WHERE
        platform = '{platform}'
        AND insert_day = '{rundate}'
    GROUP BY
        insert_day, partner, all_fields, total_devices
)
SELECT DISTINCT
    t1.*,
    COALESCE(CAST(NULLIF(t.total_devices, '') AS INTEGER), 0) AS total_devices
FROM (
    SELECT
        insert_day,
        all_fields,
        LOWER(partner) AS partner,
        'QAM LINEAR success' AS marker,
        'tune_metrics_success_rate' AS parameter,
        CAST(qam_linear_tv AS DECIMAL(16,4)) AS marker_value
    FROM
        rh2_dev.tune_success_rate_raw
    WHERE
        insert_day = '{rundate}'
        AND CAST(qam_linear_tv AS DOUBLE) <> 0
) AS t1
LEFT JOIN total_devices AS t
    ON t1.insert_day = t.insert_day
    AND t1.all_fields = t.all_fields
    AND t1.partner = t.partner

UNION

SELECT DISTINCT
    t1.*,
    COALESCE(CAST(NULLIF(t.total_devices, '') AS INTEGER), 0) AS total_devices
FROM (
    SELECT
        insert_day,
        all_fields,
        LOWER(partner) AS partner,
        'QAM MDVR success' AS marker,
        'tune_metrics_success_rate' AS parameter,
        CAST(qam_mdvr AS DECIMAL(16,4)) AS marker_value
    FROM
        rh2_dev.tune_success_rate_raw
    WHERE
        insert_day = '{rundate}'
        AND CAST(qam_mdvr AS DOUBLE) <> 0
) AS t1
LEFT JOIN total_devices AS t
    ON t1.insert_day = t.insert_day
    AND t1.all_fields = t.all_fields
    AND t1.partner = t.partner

UNION

SELECT DISTINCT
    t1.*,
    COALESCE(CAST(NULLIF(t.total_devices, '') AS INTEGER), 0) AS total_devices
FROM (
    SELECT
        insert_day,
        all_fields,
        LOWER(partner) AS partner,
        'IP LINEAR success' AS marker,
        'tune_metrics_success_rate' AS parameter,
        CAST(ip_linear_tv AS DECIMAL(16,4)) AS marker_value
    FROM
        rh2_dev.tune_success_rate_raw
    WHERE
        insert_day = '{rundate}'
        AND CAST(ip_linear_tv AS DOUBLE) <> 0
) AS t1
LEFT JOIN total_devices AS t
    ON t1.insert_day = t.insert_day
    AND t1.all_fields = t.all_fields
    AND t1.partner = t.partner

UNION

SELECT DISTINCT
    t1.*,
    COALESCE(CAST(NULLIF(t.total_devices, '') AS INTEGER), 0) AS total_devices
FROM (
    SELECT
        insert_day,
        all_fields,
        LOWER(partner) AS partner,
        'INSTANT VOD success' AS marker,
        'tune_metrics_success_rate' AS parameter,
        CAST(ip_ivod AS DECIMAL(16,4)) AS marker_value
    FROM
        rh2_dev.tune_success_rate_raw
    WHERE
        insert_day = '{rundate}'
        AND CAST(ip_ivod AS DOUBLE) <> 0
) AS t1
LEFT JOIN total_devices AS t
    ON t1.insert_day = t.insert_day
    AND t1.all_fields = t.all_fields
    AND t1.partner = t.partner

UNION

SELECT DISTINCT
    t1.*,
    COALESCE(CAST(NULLIF(t.total_devices, '') AS INTEGER), 0) AS total_devices
FROM (
    SELECT
        insert_day,
        all_fields,
        LOWER(partner) AS partner,
        'IP VOD success' AS marker,
        'tune_metrics_success_rate' AS parameter,
        CAST(ip_vod AS DECIMAL(16,4)) AS marker_value
    FROM
        rh2_dev.tune_success_rate_raw
    WHERE
        insert_day = '{rundate}'
        AND CAST(ip_vod AS DOUBLE) <> 0
) AS t1
LEFT JOIN total_devices AS t
    ON t1.insert_day = t.insert_day
    AND t1.all_fields = t.all_fields
    AND t1.partner = t.partner

UNION

SELECT DISTINCT
    t1.*,
    COALESCE(CAST(NULLIF(t.total_devices, '') AS INTEGER), 0) AS total_devices
FROM (
    SELECT
        insert_day,
        all_fields,
        LOWER(partner) AS partner,
        'IP EAS success' AS marker,
        'tune_metrics_success_rate' AS parameter,
        CAST(ip_eas AS DECIMAL(16,4)) AS marker_value
    FROM
        rh2_dev.tune_success_rate_raw
    WHERE
        insert_day = '{rundate}'
        AND CAST(ip_eas AS DOUBLE) <> 0
) AS t1
LEFT JOIN total_devices AS t
    ON t1.insert_day = t.insert_day
    AND t1.all_fields = t.all_fields
    AND t1.partner = t.partner

UNION

SELECT DISTINCT
    t1.*,
    COALESCE(CAST(NULLIF(t.total_devices, '') AS INTEGER), 0) AS total_devices
FROM (
    SELECT
        insert_day,
        all_fields,
        LOWER(partner) AS partner,
        'IP CDVR success' AS marker,
        'tune_metrics_success_rate' AS parameter,
        CAST(ip_cdvr AS DECIMAL(16,4)) AS marker_value
    FROM
        rh2_dev.tune_success_rate_raw
    WHERE
        insert_day = '{rundate}'
        AND CAST(ip_cdvr AS DOUBLE) <> 0
) AS t1
LEFT JOIN total_devices AS t
    ON t1.insert_day = t.insert_day
    AND t1.all_fields = t.all_fields
    AND t1.partner = t.partner;


-- DECISION LOGIC ---------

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
    COALESCE(b.base_version_total_devices, 0) AS base_version_total_devices,
    COALESCE(b.compare_version_total_devices, 0) AS compare_version_total_devices,
    CASE
        WHEN ((b.compare_metrics - b.base_metrics) > -0.2) THEN 'Go'
        WHEN ((b.compare_metrics - b.base_metrics) > -0.2)
            AND ((b.compare_metrics - b.base_metrics) < -0.1) THEN 'Requires Investigation'
        WHEN ((b.compare_metrics - b.base_metrics) <= -0.1) THEN 'No Go'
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
        'tune_metrics_success_rate' AS parameter,
        a.partner AS partner,
        a.marker AS marker,
        a.comparison_type,
        a.current_penetration,
        COALESCE(base_version.lkg_marker_count, 0) AS base_affected_count,
        COALESCE(compare_version.version_marker_count, 0) AS compare_affected_count,
        COALESCE(base_version.lkg_perc, 0) AS base_metrics,
        COALESCE(compare_version.ver_comp_perc, 0) AS compare_metrics,
        COALESCE(
            (
                (
                    COALESCE(compare_version.ver_comp_perc, 0) - base_version.lkg_perc
                ) / NULLIF(base_version.lkg_perc, 0)
            ) * 100,
            0
        ) AS percentage_diff,
        COALESCE(base_version.total_devices, base_td.total_devices) AS base_version_total_devices,
        COALESCE(compare_version.total_devices, compare_td.total_devices) AS compare_version_total_devices,
        'Requires Investigation' AS decision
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
            rh2_dev.tune_metrics_success_rate_raw raw_data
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
            rh2_dev.tune_metrics_success_rate_raw raw_data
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
        SELECT DISTINCT
            marker,
            vtc.runid,
            raw_data.partner,
            raw_data.all_fields,
            SUM(0) AS lkg_marker_count,
            SUM(CAST(NULLIF(total_device_count, '') AS INTEGER)) AS total_devices,
            AVG(CAST(marker_value AS DOUBLE)) AS lkg_perc
        FROM
            rh2_dev.tune_metrics_success_rate_raw raw_data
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
            SUM(0) AS version_marker_count,
            SUM(CAST(NULLIF(total_device_count, '') AS INTEGER)) AS total_devices,
            AVG(CAST(marker_value AS DOUBLE)) AS ver_comp_perc
        FROM
            rh2_dev.tune_metrics_success_rate_raw raw_data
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
        STDDEV(CAST(aa.marker_perc AS DECIMAL(10, 4))) AS base_version_std_data,
        AVG(CAST(aa.marker_perc AS DECIMAL(10, 4))) AS base_version_avg_data
    FROM (
        SELECT
            b.compare_date,
            b.marker,
            b.base_version,
            vtc.comparison_type AS comparison_type,
            b.base_metrics AS marker_perc,
            b.partner
        FROM
            rh2_dev.tune_metrics_success_rate_compare AS b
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

-- SUMMARY
-- This SQL file aggregates tune metrics success rate for various markers and joins with total device counts.
-- The decision logic compares base and compare metrics for each marker and partner, and assigns a decision based on the difference.

-- DECISION FORMULA
-- Decision is determined as follows:
--   IF (compare_metrics - base_metrics) > -0.2 THEN 'Go'
--   ELSE IF (compare_metrics - base_metrics) > -0.2 AND < -0.1 THEN 'Requires Investigation'
--   ELSE IF (compare_metrics - base_metrics) <= -0.1 THEN 'No Go'