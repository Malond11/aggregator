SELECT
    t.compare_date,
    t.RunID AS run_id,
    'rdkb' AS platform,
    'Truckroll' AS parameter,
    t.lob AS marker,
    t.partner,
    t.lkg_version AS base_version,
    t.compare_version,
    t.current_penetration,
    t.comparison_type,
    t.lkg_version_date,
    t.version_to_compare_date,
    t.base_affected_count,
    t.compare_affected_count,
    t.base_total_device_count,
    t.compare_total_device_count,
    t.base_affected_count * 100.0 / NULLIF(b.total_base_affected, 0) AS base_metrics,
    t.compare_affected_count * 100.0 / NULLIF(c.total_compare_affected, 0) AS compare_metrics,
    ((t.compare_affected_count * 100.0 / NULLIF(c.total_compare_affected, 0)) - (t.base_affected_count * 100.0 / NULLIF(b.total_base_affected, 0))) / NULLIF((t.base_affected_count * 100.0 / NULLIF(b.total_base_affected, 0)), 0) * 100 AS difference,
    CASE
        WHEN ((t.compare_affected_count * 100.0 / NULLIF(c.total_compare_affected, 0)) - (t.base_affected_count * 100.0 / NULLIF(b.total_base_affected, 0))) / NULLIF((t.base_affected_count * 100.0 / NULLIF(b.total_base_affected, 0)), 0) * 100 > 5 THEN 'No Go'
        ELSE 'Go'
    END AS decision,
    t.std_dev,
    t.moving_average,
    t.partner AS tenant_id
FROM
    rh2_dev.pre_aggr_truckroll t
LEFT JOIN (
    SELECT
        compare_date,
        lkg_version,
        partner,
        SUM(base_affected_count) AS total_base_affected
    FROM (
        SELECT DISTINCT
            compare_date,
            lkg_version,
            partner,
            lob AS marker,
            base_affected_count
        FROM rh2_dev.pre_aggr_truckroll
        WHERE
            compare_date = '{date}' AND platform = 'rdkb'
    ) AS distinct_base
    GROUP BY
        compare_date,
        lkg_version,
        partner
) b
    ON t.compare_date = b.compare_date
    AND t.lkg_version = b.lkg_version
    AND t.partner = b.partner
LEFT JOIN (
    SELECT
        compare_date,
        compare_version,
        partner,
        SUM(compare_affected_count) AS total_compare_affected
    FROM (
        SELECT DISTINCT
            compare_date,
            compare_version,
            partner,
            lob AS marker,
            compare_affected_count
        FROM rh2_dev.pre_aggr_truckroll
        WHERE
            compare_date = '{date}' AND platform = 'rdkb'
    ) AS distinct_compare
    GROUP BY
        compare_date,
        compare_version,
        partner
) c
    ON t.compare_date = c.compare_date
    AND t.compare_version = c.compare_version
    AND t.partner = c.partner
WHERE
    t.compare_date = '{date}' AND t.platform = 'rdkb';

-- LINK: https://us-east-1.console.aws.amazon.com/lambda/home?region=us-east-1#/functions/RH_Query_Trigger_Test?tab=code