-- Reflex Analysis SQL Reference
-- This query demonstrates the type of analysis performed by the reflex feature

WITH base_version_stats AS (
    -- Calculate statistics for base version over the analysis window
    SELECT 
        firmware_version,
        'reflex_latency' as metric_name,
        AVG(reflex_latency_value) as avg_value,
        STDDEV(reflex_latency_value) as std_value,
        MIN(reflex_latency_value) as min_value,
        MAX(reflex_latency_value) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{base_version}'
        AND metrics_date BETWEEN DATE_SUB('{compare_date}', INTERVAL 7 DAY) AND '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'reflex_error_rate' as metric_name,
        AVG(reflex_error_rate) as avg_value,
        STDDEV(reflex_error_rate) as std_value,
        MIN(reflex_error_rate) as min_value,
        MAX(reflex_error_rate) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{base_version}'
        AND metrics_date BETWEEN DATE_SUB('{compare_date}', INTERVAL 7 DAY) AND '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'reflex_timeout_count' as metric_name,
        SUM(reflex_timeout_events) as total_events,
        AVG(reflex_timeout_events) as avg_value,
        STDDEV(reflex_timeout_events) as std_value,
        MIN(reflex_timeout_events) as min_value,
        MAX(reflex_timeout_events) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{base_version}'
        AND metrics_date BETWEEN DATE_SUB('{compare_date}', INTERVAL 7 DAY) AND '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'reflex_success_rate' as metric_name,
        AVG(reflex_success_rate) as avg_value,
        STDDEV(reflex_success_rate) as std_value,
        MIN(reflex_success_rate) as min_value,
        MAX(reflex_success_rate) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{base_version}'
        AND metrics_date BETWEEN DATE_SUB('{compare_date}', INTERVAL 7 DAY) AND '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
),

compare_version_stats AS (
    -- Calculate statistics for compare version on the analysis date
    SELECT 
        firmware_version,
        'reflex_latency' as metric_name,
        AVG(reflex_latency_value) as avg_value,
        STDDEV(reflex_latency_value) as std_value,
        MIN(reflex_latency_value) as min_value,
        MAX(reflex_latency_value) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{compare_version}'
        AND metrics_date = '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'reflex_error_rate' as metric_name,
        AVG(reflex_error_rate) as avg_value,
        STDDEV(reflex_error_rate) as std_value,
        MIN(reflex_error_rate) as min_value,
        MAX(reflex_error_rate) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{compare_version}'
        AND metrics_date = '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'reflex_timeout_count' as metric_name,
        SUM(reflex_timeout_events) as total_events,
        AVG(reflex_timeout_events) as avg_value,
        STDDEV(reflex_timeout_events) as std_value,
        MIN(reflex_timeout_events) as min_value,
        MAX(reflex_timeout_events) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{compare_version}'
        AND metrics_date = '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'reflex_success_rate' as metric_name,
        AVG(reflex_success_rate) as avg_value,
        STDDEV(reflex_success_rate) as std_value,
        MIN(reflex_success_rate) as min_value,
        MAX(reflex_success_rate) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{compare_version}'
        AND metrics_date = '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
)

-- Final analysis combining base and compare statistics
SELECT 
    b.metric_name,
    '{base_version}' as base_version,
    '{compare_version}' as compare_version,
    ROUND(b.avg_value, 2) as base_average,
    ROUND(b.std_value, 2) as base_std_dev,
    b.device_count as base_device_count,
    ROUND(c.avg_value, 2) as compare_average,
    ROUND(c.std_value, 2) as compare_std_dev,
    c.device_count as compare_device_count,
    ROUND(((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100, 2) as percentage_diff,
    ROUND(c.avg_value - b.avg_value, 2) as absolute_diff,
    CASE
        -- Reflex Latency Decision Logic
        WHEN b.metric_name = 'reflex_latency' AND c.avg_value > 500 THEN 'No Go - Exceeds threshold'
        WHEN b.metric_name = 'reflex_latency' AND ((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100 > 15 THEN 'No Go - Increased >15%'
        
        -- Reflex Error Rate Decision Logic
        WHEN b.metric_name = 'reflex_error_rate' AND c.avg_value > 5 THEN 'No Go - Exceeds threshold'
        WHEN b.metric_name = 'reflex_error_rate' AND ((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100 > 20 THEN 'No Go - Increased >20%'
        
        -- Reflex Timeout Decision Logic
        WHEN b.metric_name = 'reflex_timeout_count' AND c.total_events > 1000 THEN 'No Go - Exceeds threshold'
        WHEN b.metric_name = 'reflex_timeout_count' AND ((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100 > 25 THEN 'No Go - Increased >25%'
        
        -- Reflex Success Rate Decision Logic (inverse - lower is worse)
        WHEN b.metric_name = 'reflex_success_rate' AND c.avg_value < 95 THEN 'No Go - Below threshold'
        WHEN b.metric_name = 'reflex_success_rate' AND ((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100 < -5 THEN 'No Go - Decreased >5%'
        
        -- Default
        ELSE 'Go'
    END as decision,
    '{compare_date}' as analysis_date,
    '{partner}' as partner
FROM base_version_stats b
LEFT JOIN compare_version_stats c ON b.metric_name = c.metric_name
ORDER BY b.metric_name;

-- Additional query for historical trend analysis
WITH historical_trend AS (
    SELECT 
        firmware_version,
        metrics_date,
        AVG(reflex_latency_value) as daily_avg_latency,
        AVG(reflex_error_rate) as daily_avg_error_rate,
        SUM(reflex_timeout_events) as daily_timeout_count,
        AVG(reflex_success_rate) as daily_success_rate,
        COUNT(DISTINCT device_id) as daily_device_count
    FROM daily_metrics
    WHERE firmware_version IN ('{base_version}', '{compare_version}')
        AND metrics_date BETWEEN DATE_SUB('{compare_date}', INTERVAL 30 DAY) AND '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version, metrics_date
)

SELECT 
    firmware_version,
    metrics_date,
    daily_avg_latency,
    daily_avg_error_rate,
    daily_timeout_count,
    daily_success_rate,
    daily_device_count,
    -- Calculate 7-day moving averages
    AVG(daily_avg_latency) OVER (
        PARTITION BY firmware_version 
        ORDER BY metrics_date 
        ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
    ) as latency_7day_ma,
    AVG(daily_avg_error_rate) OVER (
        PARTITION BY firmware_version 
        ORDER BY metrics_date 
        ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
    ) as error_rate_7day_ma,
    AVG(daily_success_rate) OVER (
        PARTITION BY firmware_version 
        ORDER BY metrics_date 
        ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
    ) as success_rate_7day_ma
FROM historical_trend
ORDER BY firmware_version, metrics_date;