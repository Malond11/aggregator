-- ATHENA AGGREGATION QUERY

WITH fail_code AS (
    SELECT
        mac,
        MAX(insert_day) AS insert_day,
        MAX(version) AS version,
        MAX(partner) AS partner,
        MAX(WCfailcodename) AS WCfailcodename,
        MAX(WCfailcodenumber) AS WCfailcodenumber,
        MAX(year) AS year,
        MAX(month) AS month,
        MAX(day) AS day
    FROM (
        SELECT DISTINCT
            mac,
            insert_day,
            version,
            partner,
            REGEXP_EXTRACT(marker_value, '^[a-zA-Z]+') AS WCfailcodename,
            array_join(REGEXP_EXTRACT_ALL(marker_value, '[0-9]+'), '') AS WCfailcodenumber,
            year,
            month,
            day
        FROM
            rh2_dev.rdkb_splitmarkers_raw
        WHERE
            year = '{year}'
            AND month = '{month}'
            AND day = '{day}'
            AND marker_name IN ('WCFailCode')
    ) fc
    GROUP BY mac
),
wc_request AS (
    SELECT
        all_fields,
        LOWER(partnerid) AS partnerid,
        COUNT(*) AS total_devices_count
    FROM
        rh2_dev.rdkb_fact_markers
    WHERE
        year = '{year}'
        AND month = '{month}'
        AND day = '{day}'
        AND code = 'SYS_INFO_WCrequest'
    GROUP BY
        all_fields,
        LOWER(partnerid)
)
SELECT
    fc.mac,
    fc.insert_day,
    fc.version AS all_fields,
    fc.partner,
    fc.WCfailcodename,
    fc.WCfailcodenumber,
    wr.total_devices_count,
    fc.year,
    fc.month,
    fc.day
FROM
    fail_code fc
    LEFT JOIN wc_request wr
        ON fc.version = wr.all_fields
        AND LOWER(fc.partner) = LOWER(wr.partnerid);

-- NOTE:
-- This query contains aggregation.
--   - The `wc_request` CTE uses COUNT(*) and GROUP BY to aggregate device counts by all_fields and partnerid.
--   - The `fail_code` CTE uses MAX() and GROUP BY to aggregate the latest fail code info per mac.
-- The final SELECT joins these aggregated results.
-- Therefore, this is an aggregation query.

-- ATHENA DECISION QUERY

SELECT
    compare_date,
    run_id,
    base_version,
    compare_version,
    parameter,
    partner,
    marker,
    comparison_type,
    current_penetration,
    SUM(compare_affected_count) AS compare_affected_count,
    SUM(base_affected_count) AS base_affected_count,
    MAX(base_version_total_devices) AS base_version_total_devices,
    MAX(compare_version_total_devices) AS compare_version_total_devices,
    ROUND(SUM(base_metrics), 3) AS base_metrics,
    ROUND(SUM(compare_metrics), 3) AS compare_metrics,
    COALESCE(
        ROUND(
            (
                (SUM(compare_metrics) - SUM(base_metrics))
                / CASE WHEN SUM(base_metrics) = 0 THEN NULL ELSE SUM(base_metrics) END
            ) * 100,
            4
        ),
        0
    ) AS percentage_diff,
    CASE
        WHEN SUM(base_affected_count) = 0 THEN 'No Go'
        WHEN comparison_type = 'Date Wise Comparison'
            AND ((3 * MAX(std_dev)) + MAX(moving_average)) < ROUND(SUM(compare_metrics), 3)
            AND (
                (
                    (ROUND(SUM(compare_metrics), 3) - ROUND(SUM(base_metrics), 3))
                    / CASE WHEN SUM(base_metrics) = 0 THEN NULL ELSE SUM(base_metrics) END
                ) * 100
            ) > 100
            AND ROUND(SUM(compare_metrics), 3) > 0.05
            THEN 'No Go'
        WHEN ROUND(SUM(compare_metrics), 3) < 0.00021 THEN 'Go'
        WHEN comparison_type != 'Date Wise Comparison'
            AND (ROUND(SUM(compare_metrics), 3) - MAX(moving_average)) > 2
            AND ((3 * MAX(std_dev)) + MAX(moving_average)) < ROUND(SUM(compare_metrics), 3)
            THEN 'No Go'
        ELSE 'Go'
    END AS decision,
    MAX(moving_average) AS moving_average,
    MAX(std_dev) AS std_dev,
    platform
FROM (
    SELECT DISTINCT
        b.compare_date AS compare_date,
        b.run_id AS run_id,
        b.base_version AS base_version,
        b.compare_version AS compare_version,
        'web_config' AS parameter,
        b.partner AS partner,
        b.marker AS marker,
        b.comparison_type AS comparison_type,
        b.current_penetration AS current_penetration,
        b.compare_affected_count AS compare_affected_count,
        b.base_affected_count AS base_affected_count,
        COALESCE(b.base_version_total_devices, 0) AS base_version_total_devices,
        COALESCE(b.compare_version_total_devices, 0) AS compare_version_total_devices,
        ROUND(b.base_metrics, 3) AS base_metrics,
        ROUND(b.compare_metrics, 3) AS compare_metrics,
        ROUND(b.percentage_diff, 4) AS percentage_diff,
        COALESCE(ROUND(avg_data.base_version_avg_data, 4), 0) AS moving_average,
        COALESCE(ROUND(avg_data.base_version_std_data, 4), 0) AS std_dev,
        'rdkb' AS platform
    FROM (
        SELECT
            '{rundate}' AS compare_date,
            a.runid AS run_id,
            COALESCE(base_version.all_fields, vtc.base_version) AS base_version,
            COALESCE(compare_version.all_fields, vtc.compare_version) AS compare_version,
            a.partner,
            a.marker,
            a.error_code,
            a.comparison_type,
            a.current_penetration,
            COALESCE(base_version.base_affected_count, 0) AS base_affected_count,
            COALESCE(compare_version.compare_affected_count, 0) AS compare_affected_count,
            COALESCE(base_version.base_metrics, 0) AS base_metrics,
            COALESCE(compare_version.compare_metrics, 0) AS compare_metrics,
            COALESCE(
                (
                    (
                        COALESCE(compare_version.compare_metrics, 0)
                        - COALESCE(base_version.base_metrics, 0)
                    )
                    / NULLIF(COALESCE(base_version.base_metrics, 0), 0)
                ) * 100,
                0
            ) AS percentage_diff,
            base_version.base_version_total_devices,
            compare_version.compare_version_total_devices
        FROM (
            SELECT
                raw_data.insert_day,
                wcfailcodename AS marker,
                wcfailcodenumber AS error_code,
                vtc.runid,
                raw_data.all_fields,
                raw_data.partner,
                vtc.comparison_type,
                vtc.current_penetration
            FROM
                rh2_dev.web_config_code_raw raw_data
                INNER JOIN rh2_dev.versions_to_compare vtc
                    ON raw_data.all_fields = vtc.lkg_version
                    AND raw_data.insert_day = vtc.insert_day
                    AND LOWER(raw_data.partner) = LOWER(vtc.partner)
            WHERE
                vtc.insert_day = '{rundate}'
                AND wcfailcodename != ''
                AND wcfailcodename IS NOT NULL
            GROUP BY 1, 2, 3, 4, 5, 6, 7, 8

            UNION

            SELECT
                raw_data.insert_day,
                wcfailcodename AS marker,
                wcfailcodenumber AS error_code,
                vtc.runid,
                vtc.version_to_compare,
                raw_data.partner,
                vtc.comparison_type,
                vtc.current_penetration
            FROM
                rh2_dev.web_config_code_raw raw_data
                INNER JOIN rh2_dev.versions_to_compare vtc
                    ON raw_data.all_fields = vtc.version_to_compare
                    AND raw_data.insert_day = vtc.insert_day
                    AND LOWER(raw_data.partner) = LOWER(vtc.partner)
            WHERE
                vtc.insert_day = '{rundate}'
                AND wcfailcodename != ''
                AND wcfailcodename IS NOT NULL
            GROUP BY 1, 2, 3, 4, 5, 6, 7, 8
        ) a
        LEFT JOIN (
            SELECT
                wcfailcodename AS marker,
                wcfailcodenumber AS error_code,
                vtc.runid,
                raw_data.partner,
                raw_data.all_fields,
                COUNT(DISTINCT raw_data.mac) AS base_affected_count,
                MAX(COALESCE(TRY_CAST(raw_data.total_devices_count AS BIGINT), 0)) AS base_version_total_devices,
                ROUND(
                    COUNT(DISTINCT raw_data.mac) * 100.0
                    / MAX(COALESCE(TRY_CAST(raw_data.total_devices_count AS BIGINT), 0)),
                    4
                ) AS base_metrics
            FROM
                rh2_dev.web_config_code_raw raw_data
                INNER JOIN rh2_dev.versions_to_compare vtc
                    ON raw_data.all_fields = vtc.lkg_version
                    AND raw_data.insert_day = vtc.insert_day
                    AND LOWER(raw_data.partner) = LOWER(vtc.partner)
            WHERE
                vtc.insert_day = '{rundate}'
                AND wcfailcodename != ''
                AND wcfailcodename IS NOT NULL
            GROUP BY 1, 2, 3, 4, 5
        ) AS base_version
            ON a.partner = base_version.partner
            AND a.marker = base_version.marker
            AND a.error_code = base_version.error_code
            AND a.runid = base_version.runid
        LEFT JOIN (
            SELECT
                wcfailcodename AS marker,
                wcfailcodenumber AS error_code,
                vtc.runid,
                raw_data.partner,
                raw_data.all_fields,
                COUNT(DISTINCT raw_data.mac) AS compare_affected_count,
                MAX(COALESCE(TRY_CAST(raw_data.total_devices_count AS BIGINT), 0)) AS compare_version_total_devices,
                ROUND(
                    COUNT(DISTINCT raw_data.mac) * 100.0
                    / MAX(COALESCE(TRY_CAST(raw_data.total_devices_count AS BIGINT), 0)),
                    4
                ) AS compare_metrics
            FROM
                rh2_dev.web_config_code_raw raw_data
                INNER JOIN rh2_dev.versions_to_compare vtc
                    ON raw_data.all_fields = vtc.version_to_compare
                    AND raw_data.insert_day = vtc.insert_day
                    AND LOWER(raw_data.partner) = LOWER(vtc.partner)
            WHERE
                vtc.insert_day = '{rundate}'
                AND wcfailcodename != ''
                AND wcfailcodename IS NOT NULL
            GROUP BY 1, 2, 3, 4, 5
        ) AS compare_version
            ON a.partner = compare_version.partner
            AND a.marker = compare_version.marker
            AND a.error_code = compare_version.error_code
            AND a.runid = compare_version.runid
        LEFT JOIN (
            SELECT
                lkg_version AS base_version,
                version_to_compare AS compare_version,
                runid
            FROM
                rh2_dev.versions_to_compare vtc
            WHERE
                vtc.insert_day = '{rundate}'
        ) AS vtc
            ON vtc.runid = a.runid
    ) AS b
    LEFT JOIN (
        SELECT
            aa.marker,
            aa.error_code,
            aa.base_version,
            aa.comparison_type,
            aa.partner,
            STDDEV(TRY_CAST(aa.marker_perc AS DECIMAL(10, 4))) AS base_version_std_data,
            AVG(TRY_CAST(aa.marker_perc AS DECIMAL(10, 4))) AS base_version_avg_data
        FROM (
            SELECT
                b.compare_date,
                b.marker,
                b.error_code,
                b.base_version,
                vtc.comparison_type AS comparison_type,
                b.base_metrics AS marker_perc,
                b.partner
            FROM
                rh2_dev.web_config_code_compare AS b
                LEFT JOIN rh2_dev.versions_to_compare AS vtc
                    ON b.run_id = vtc.runid
                    AND b.base_version = vtc.lkg_version
                    AND b.partner = LOWER(vtc.partner)
            WHERE
                compare_date BETWEEN date_format(date_parse('{rundate}', '%Y-%m-%d') - interval '15' day, '%Y-%m-%d')
                AND '{rundate}'
            GROUP BY 1, 2, 3, 4, 5, 6, 7
        ) AS aa
        GROUP BY 1, 2, 3, 4, 5
    ) AS avg_data
        ON b.marker = avg_data.marker
        AND b.base_version = avg_data.base_version
        AND b.partner = avg_data.partner
        AND avg_data.comparison_type = b.comparison_type
        AND b.error_code = avg_data.error_code
    WHERE
        b.marker != ''
        AND b.marker IS NOT NULL
) AS subquery
GROUP BY
    compare_date,
    run_id,
    base_version,
    compare_version,
    parameter,
    partner,
    marker,
    comparison_type,
    current_penetration,
    platform;

-- DETAILED EXPLANATION:
-- The decision query compares web configuration failure metrics between a "base" and a "compare" version for each partner, marker, and error code.
-- It aggregates affected device counts and calculates penetration percentages for both versions.
-- The query computes the percentage difference between the compare and base metrics.
-- Business rules are applied to determine a "Go" or "No Go" decision based on:
--   * Whether the base affected count is zero
--   * The type of comparison (date-wise or not)
--   * The difference between compare and base metrics, moving average, and standard deviation
--   * Thresholds for metric changes and minimum values
-- The query also joins with historical data to calculate a 15-day moving average and standard deviation for each marker and error code.
-- This provides statistical context to support robust decision making.
-- The final output summarizes all these calculations and decisions for each group.
--
-- NO GO / GO DECISION FORMULAS:
--   'No Go' if:
--     - SUM(base_affected_count) = 0
--     - OR (comparison_type = 'Date Wise Comparison'
--           AND ((3 * MAX(std_dev)) + MAX(moving_average)) < ROUND(SUM(compare_metrics), 3)
--           AND (((ROUND(SUM(compare_metrics), 3) - ROUND(SUM(base_metrics), 3)) / CASE WHEN SUM(base_metrics) = 0 THEN NULL ELSE SUM(base_metrics) END) * 100) > 100
--           AND ROUND(SUM(compare_metrics), 3) > 0.05)
--     - OR (comparison_type != 'Date Wise Comparison'
--           AND (ROUND(SUM(compare_metrics), 3) - MAX(moving_average)) > 2
--           AND ((3 * MAX(std_dev)) + MAX(moving_average)) < ROUND(SUM(compare_metrics), 3))
--   'Go' if:
--     - ROUND(SUM(compare_metrics), 3) < 0.00021
--     - OR none of the above "No Go" conditions are met
