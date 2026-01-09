ATHENA_QUERY = {
  "ATHENA_QUERY": """
WITH avg_crash_data AS (
    SELECT
        aa.submarker,
        aa.base_version,
        aa.comparison_type,
        STDDEV(aa.base_metrics) AS base_version_std_data,
        AVG(aa.base_metrics)    AS base_version_avg_data
    FROM (
        SELECT
            ac.compare_date,
            ac.submarker,
            ac.base_version,
            ac.comparison_type,
            ac.base_metrics
        FROM rh2_dev.pre_aggr_fingerprint AS ac
        INNER JOIN rh2_dev.versions_to_compare AS vtc
            ON ac.run_id = vtc.runid
           AND ac.base_version = vtc.lkg_version
        WHERE date_diff('day', DATE(ac.compare_date), current_date) <= 15
          AND ac.platform = 'rdkv'
        GROUP BY
            ac.compare_date,
            ac.submarker,
            ac.base_version,
            ac.comparison_type,
            ac.base_metrics
    ) AS aa
    GROUP BY
        aa.submarker,
        aa.base_version,
        aa.comparison_type
)
SELECT
    ac.compare_date,
    ac.parameter,
    ac.marker,
    ac.submarker,
    ac.platform,
    ac.partner,
    ac.run_id,
    ac.comparison_type,
    ac.base_version,
    ac.compare_version,
    ac.current_penetration,
    ac.base_crash_count,
    ac.compare_crash_count,
    ac.base_affected_count,
    ac.compare_affected_count,
    ac.base_total_device_count,
    ac.compare_total_device_count,
    CAST(ac.base_metrics    AS REAL) AS base_metrics,
    CAST(ac.compare_metrics AS REAL) AS compare_metrics,
    CAST(ac.difference      AS REAL) AS difference,
    CASE
        WHEN ac.platform = 'rdkv' THEN
            CASE
                WHEN avg_crash_data.submarker IS NOT NULL
                  AND ( (3 * avg_crash_data.base_version_std_data + avg_crash_data.base_version_avg_data) < ac.compare_metrics )
                  AND ( ( (ac.compare_metrics - ac.base_metrics) / ac.base_metrics ) * 100 > 100.0 )
                  AND ac.compare_metrics > 0.05
                  THEN 'No Go'
                WHEN ac.compare_metrics < 0.00021
                  THEN 'Go'
                WHEN ( (ac.compare_metrics - avg_crash_data.base_version_avg_data) > 2 )
                  AND ( (3 * avg_crash_data.base_version_std_data + avg_crash_data.base_version_avg_data) < ac.compare_metrics )
                  THEN 'No Go'
                ELSE 'Go'
            END
    END AS decision
FROM rh2_dev.pre_aggr_fingerprint AS ac
LEFT JOIN avg_crash_data
       ON ac.submarker       = avg_crash_data.submarker
      AND ac.base_version    = avg_crash_data.base_version
      AND ac.comparison_type = avg_crash_data.comparison_type
WHERE ac.platform = 'rdkv'
  AND ac.compare_date = '{date}';
""",
  "FILE_PATH": "fingerprint"
}