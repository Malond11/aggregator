-- Data Receiver CPU and Mem Analysis SQL Reference
-- This query demonstrates the type of analysis performed by the data_receiver_cpu_and_mem feature

WITH base_version_stats AS (
    -- Calculate statistics for base version over the analysis window
    SELECT 
        firmware_version,
        'cpu_usage' as metric_name,
        AVG(cpu_usage_value) as avg_value,
        STDDEV(cpu_usage_value) as std_value,
        MIN(cpu_usage_value) as min_value,
        MAX(cpu_usage_value) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{base_version}'
        AND metrics_date BETWEEN DATE_SUB('{compare_date}', INTERVAL 7 DAY) AND '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'memory_usage' as metric_name,
        AVG(memory_usage_value) as avg_value,
        STDDEV(memory_usage_value) as std_value,
        MIN(memory_usage_value) as min_value,
        MAX(memory_usage_value) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{base_version}'
        AND metrics_date BETWEEN DATE_SUB('{compare_date}', INTERVAL 7 DAY) AND '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'response_time' as metric_name,
        AVG(response_time_value) as avg_value,
        STDDEV(response_time_value) as std_value,
        MIN(response_time_value) as min_value,
        MAX(response_time_value) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{base_version}'
        AND metrics_date BETWEEN DATE_SUB('{compare_date}', INTERVAL 7 DAY) AND '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'throughput' as metric_name,
        AVG(throughput_value) as avg_value,
        STDDEV(throughput_value) as std_value,
        MIN(throughput_value) as min_value,
        MAX(throughput_value) as max_value,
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
        'cpu_usage' as metric_name,
        AVG(cpu_usage_value) as avg_value,
        STDDEV(cpu_usage_value) as std_value,
        MIN(cpu_usage_value) as min_value,
        MAX(cpu_usage_value) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{compare_version}'
        AND metrics_date = '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'memory_usage' as metric_name,
        AVG(memory_usage_value) as avg_value,
        STDDEV(memory_usage_value) as std_value,
        MIN(memory_usage_value) as min_value,
        MAX(memory_usage_value) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{compare_version}'
        AND metrics_date = '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'response_time' as metric_name,
        AVG(response_time_value) as avg_value,
        STDDEV(response_time_value) as std_value,
        MIN(response_time_value) as min_value,
        MAX(response_time_value) as max_value,
        COUNT(DISTINCT device_id) as device_count
    FROM daily_metrics
    WHERE firmware_version = '{compare_version}'
        AND metrics_date = '{compare_date}'
        AND partner = '{partner}'
    GROUP BY firmware_version
    
    UNION ALL
    
    SELECT 
        firmware_version,
        'throughput' as metric_name,
        AVG(throughput_value) as avg_value,
        STDDEV(throughput_value) as std_value,
        MIN(throughput_value) as min_value,
        MAX(throughput_value) as max_value,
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
        -- CPU Usage Decision Logic
        WHEN b.metric_name = 'cpu_usage' AND c.avg_value > 80 THEN 'No Go - Exceeds threshold'
        WHEN b.metric_name = 'cpu_usage' AND ((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100 > 20 THEN 'No Go - Increased >20%'
        
        -- Memory Usage Decision Logic
        WHEN b.metric_name = 'memory_usage' AND c.avg_value > 85 THEN 'No Go - Exceeds threshold'
        WHEN b.metric_name = 'memory_usage' AND ((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100 > 15 THEN 'No Go - Increased >15%'
        
        -- Response Time Decision Logic
        WHEN b.metric_name = 'response_time' AND c.avg_value > 1000 THEN 'No Go - Exceeds threshold'
        WHEN b.metric_name = 'response_time' AND ((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100 > 10 THEN 'No Go - Degraded >10%'
        
        -- Throughput Decision Logic
        WHEN b.metric_name = 'throughput' AND ((c.avg_value - b.avg_value) / NULLIF(b.avg_value, 0)) * 100 < -10 THEN 'No Go - Decreased >10%'
        
        -- Default
        ELSE 'Go'
    END as decision,
    '{compare_date}' as analysis_date,
    '{partner}' as partner
FROM base_version_stats b
LEFT JOIN compare_version_stats c ON b.metric_name = c.metric_name
ORDER BY b.metric_name;