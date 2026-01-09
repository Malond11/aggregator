-- AGGREGATION QUERY

WITH
  rdkb_fact_markers AS (
    SELECT
      insert_day,
      all_fields,
      partnerid AS partner,
      code,
      mac
    FROM
      rh-prod.rdkb_bootupfact_markers
    WHERE
      (
        code LIKE '%_reset'
        OR code LIKE '%_reboot'
        OR code LIKE '%_Reboot'
      )
      AND insert_day = '{rundate}'
      AND (
        EXTRACT(
          hour
          FROM
            TRY_CAST(stb_timestamp AS TIMESTAMP)
        ) NOT BETWEEN 6 AND 12
      )
      AND year = '{year}'
      AND month = '{month}'
      AND day = '{day}'
  ),
  rdkb_splitmarkers_raw AS (
    SELECT
      insert_day,
      version,
      partner,
      mac
    FROM
      rh-prod.rdkb_splitmarkers_raw
    WHERE
      marker_name IN ('LT')
      AND insert_day = '{rundate}'
      AND year = '{year}'
      AND month = '{month}'
      AND day = '{day}'
      AND EXTRACT(
        hour
        FROM
          CASE
            WHEN marker_value LIKE '%T%' THEN TRY(FROM_ISO8601_TIMESTAMP(marker_value))
            ELSE TRY_CAST(marker_value AS TIMESTAMP)
          END
      ) NOT BETWEEN 0 AND 5
  ),
  total_device_tracker AS (
    SELECT
      DISTINCT insert_day,
      LOWER(partnerid) AS partner,
      all_fields,
      COALESCE(CAST(NULLIF(total_devices, '') AS INTEGER), 0) AS total_devices
    FROM
      rh-prod.total_device_tracker
    WHERE
      year = '{year}'
      AND month = '{month}'
      AND day = '{day}'
      AND insert_day = '{rundate}'
      AND platform = 'rdkb'
    GROUP BY
      1,
      2,
      3,
      4
  ),
  reboot_counts AS (
    SELECT
      f.insert_day,
      f.all_fields,
      f.partner,
      f.code,
      COUNT(DISTINCT f.mac) AS reboot_count
    FROM
      rdkb_fact_markers AS f
      JOIN rdkb_splitmarkers_raw AS s ON f.all_fields = s.version
      AND f.mac = s.mac
      AND f.partner = s.partner
    GROUP BY
      1,
      2,
      3,
      4
  )
SELECT
  a.insert_day,
  a.code AS marker,
  a.all_fields,
  a.partner,
  COALESCE(a.reboot_count, 0) AS reported_count,
  COALESCE(t.total_devices, 0) AS total_device_count,
  IF(
    t.total_devices = 0,
    NULL,
    CAST(
      CAST(a.reboot_count AS DOUBLE) / CAST(t.total_devices AS DOUBLE) * 100 AS DECIMAL(10, 4)
    )
  ) AS reboot_perc
FROM
  reboot_counts AS a
  LEFT JOIN total_device_tracker AS t ON a.all_fields = t.all_fields
  AND a.partner = t.partner
  AND a.insert_day = t.insert_day;

-- DECISION LOGIC

SELECT
  b.*,
  CASE
    WHEN (b.base_affected_count = 0) THEN 'No Go'
    WHEN (avg_data.comparison_type = 'Date Wise Comparison')
    AND (
      ((3 * avg_data.base_version_std_data) + avg_data.base_version_avg_data) < b.compare_metrics
    )
    AND (
      (
        ((b.compare_metrics - b.base_metrics) / b.base_metrics) * 100
      ) > 100.0
    )
    AND (b.compare_metrics > 0.05) THEN 'No Go'
    WHEN b.compare_metrics < 0.00021 THEN 'Go'
    WHEN (avg_data.comparison_type != 'Date Wise Comparison')
    AND (
      (b.compare_metrics - avg_data.base_version_avg_data) > 2
    )
    AND (
      ((3 * avg_data.base_version_std_data) + avg_data.base_version_avg_data) < b.compare_metrics
    ) THEN 'No Go'
    ELSE 'Go'
  END AS decision,
  round(cast(avg_data.base_version_avg_data as double), 4) as moving_average,
  round(cast(avg_data.base_version_std_data as double), 4) as std_dev,
  '{platform}' as platform
FROM
  (
    SELECT
      DISTINCT '{rundate}' as compare_date,
      a.runid as run_id,
      coalesce(base_version.all_fields, vtc.base_version) as base_version,
      coalesce(compare_version.all_fields, vtc.compare_version) as compare_version,
      'unscheduled_reboots' as parameter,
      a.partner as partner,
      a.marker as marker,
      a.comparison_type,
      a.current_penetration,
      coalesce(base_version.lkg_marker_count, 0) as base_affected_count,
      coalesce(compare_version.version_marker_count, 0) as compare_affected_count,
      coalesce(base_version.lkg_perc, 0) as base_metrics,
      coalesce(compare_version.ver_comp_perc, 0) as compare_metrics,
      coalesce(
        (
          (
            (
              coalesce(compare_version.ver_comp_perc, 0) - base_version.lkg_perc
            ) / nullif(base_version.lkg_perc, 0)
          ) * 100
        ),
        0
      ) as percentage_diff,
      base_version.total_devices AS base_version_total_devices,
      compare_version.total_devices AS compare_version_total_devices
    FROM
      (
        SELECT
          raw_data.insert_day,
          marker,
          vtc.runid,
          raw_data.all_fields,
          raw_data.partner,
          vtc.comparison_type,
          vtc.current_penetration
        FROM
          rh-prod.usr_raw raw_data
          INNER JOIN rh-prod.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version
          AND raw_data.insert_day = vtc.lkg_version_date
          AND raw_data.partner = lower(vtc.Partner)
        WHERE
          raw_data.platform = '{platform}'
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
          rh-prod.usr_raw raw_data
          INNER JOIN rh-prod.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare
          AND raw_data.insert_day = vtc.version_to_compare_date
          AND raw_data.partner = lower(vtc.Partner)
        WHERE
          raw_data.platform = '{platform}'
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
          sum(cast(nullif(reboot_perc, '') as double)) as lkg_perc
        FROM
          rh-prod.usr_raw raw_data
          INNER JOIN rh-prod.versions_to_compare vtc ON raw_data.all_fields = vtc.lkg_version
          AND raw_data.insert_day = vtc.lkg_version_date
          AND raw_data.partner = lower(vtc.Partner)
        WHERE
          raw_data.platform = '{platform}'
          AND vtc.insert_day = '{rundate}'
        GROUP BY
          1, 2, 3, 4
      ) AS base_version ON a.partner = base_version.partner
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
          sum(cast(nullif(reboot_perc, '') as double)) as ver_comp_perc
        FROM
          rh-prod.usr_raw raw_data
          INNER JOIN rh-prod.versions_to_compare vtc ON raw_data.all_fields = vtc.version_to_compare
          AND raw_data.insert_day = vtc.version_to_compare_date
          AND raw_data.partner = lower(vtc.Partner)
        WHERE
          raw_data.platform = '{platform}'
          AND vtc.insert_day = '{rundate}'
        GROUP BY
          1, 2, 3, 4
      ) AS compare_version ON a.partner = compare_version.partner
      AND a.marker = compare_version.marker
      AND a.runid = compare_version.runid
      LEFT JOIN (
        SELECT
          lkg_version AS base_version,
          version_to_compare AS compare_version,
          runid
        FROM
          rh-prod.versions_to_compare vtc
        WHERE
          vtc.insert_day = '{rundate}'
      ) AS vtc ON vtc.runid = a.runid
  ) AS b
  LEFT JOIN (
    SELECT
      aa.marker,
      aa.base_version,
      aa.comparison_type,
      aa.partner,
      STDDEV(CAST(NULLIF(aa.marker_perc, '') AS DECIMAL(18, 6))) AS base_version_std_data,
      AVG(CAST(NULLIF(aa.marker_perc, '') AS DECIMAL(18, 6))) AS base_version_avg_data
    FROM
      (
        SELECT
          b.compare_date,
          b.marker,
          b.base_version,
          vtc.comparison_type as comparison_type,
          b.base_metrics as marker_perc,
          b.partner
        FROM
          rh-prod.usr_compare AS b
          INNER JOIN rh-prod.versions_to_compare AS vtc ON b.run_id = vtc.runid
          AND b.base_version = vtc.lkg_version
          AND b.partner = lower(vtc.Partner)
        WHERE
          compare_date BETWEEN date_format(
            date_parse('{rundate}', '%Y-%m-%d') - interval '15' day,
            '%Y-%m-%d'
          ) AND '{rundate}'
        GROUP BY
          1, 2, 3, 4, 5, 6
      ) AS aa
    GROUP BY
      1, 2, 3, 4
  ) AS avg_data ON b.marker = avg_data.marker
  AND b.base_version = avg_data.base_version
  AND b.partner = avg_data.partner
  AND avg_data.comparison_type = b.comparison_type;