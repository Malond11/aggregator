-- Smart Thumbnail Upload Analysis SQL Query Template
-- This query retrieves thumbnail upload metrics for ATA analysis
-- Note: This is a template for future Athena integration

SELECT 
    -- Date and version information
    metrics_date,
    firmware_version AS imageName,
    partner,
    platform,
    
    -- Upload error categorization
    upload_error_code AS code,
    upload_error_name AS marker_name,
    
    -- Device counts
    COUNT(DISTINCT device_id) AS device_reported,
    COUNT(*) AS total_reported,
    
    -- Upload metrics
    SUM(CASE WHEN upload_status = 'SUCCESS' THEN 1 ELSE 0 END) AS successful_uploads,
    SUM(CASE WHEN upload_status = 'FAILED' THEN 1 ELSE 0 END) AS failed_uploads,
    SUM(CASE WHEN upload_status = 'TIMEOUT' THEN 1 ELSE 0 END) AS timeout_uploads,
    
    -- Performance metrics
    AVG(upload_duration_ms) AS avg_upload_duration,
    MAX(upload_duration_ms) AS max_upload_duration,
    MIN(upload_duration_ms) AS min_upload_duration,
    
    -- Error details
    SUM(CASE WHEN error_category = 'NETWORK' THEN 1 ELSE 0 END) AS network_errors,
    SUM(CASE WHEN error_category = 'STORAGE' THEN 1 ELSE 0 END) AS storage_errors,
    SUM(CASE WHEN error_category = 'VALIDATION' THEN 1 ELSE 0 END) AS validation_errors,
    
    -- Success rate calculation
    (SUM(CASE WHEN upload_status = 'SUCCESS' THEN 1 ELSE 0 END) * 100.0 / NULLIF(COUNT(*), 0)) AS success_rate_percentage

FROM 
    smart_thumbnail_upload_metrics

WHERE 
    -- Date filtering (parameterized)
    metrics_date BETWEEN :start_date AND :end_date
    
    -- Partner filtering (optional)
    AND (:partner IS NULL OR partner = :partner)
    
    -- Platform filtering (optional)
    AND (:platform IS NULL OR platform = :platform)
    
    -- Version filtering (for specific version analysis)
    AND firmware_version IN (:base_version, :compare_version)
    
    -- Valid upload attempts only
    AND upload_attempt_id IS NOT NULL

GROUP BY 
    metrics_date,
    firmware_version,
    partner,
    platform,
    upload_error_code,
    upload_error_name

ORDER BY 
    metrics_date DESC,
    firmware_version,
    upload_error_code;

-- Additional query for calculating rolling statistics
-- This would be used for the 15-day moving average calculations

WITH daily_aggregates AS (
    SELECT 
        metrics_date,
        firmware_version,
        upload_error_code,
        COUNT(DISTINCT device_id) AS daily_device_count,
        COUNT(*) AS daily_upload_count,
        AVG(success_rate_percentage) AS daily_success_rate
    FROM 
        smart_thumbnail_upload_metrics
    WHERE 
        metrics_date BETWEEN :window_start_date AND :window_end_date
        AND firmware_version = :base_version
    GROUP BY 
        metrics_date,
        firmware_version,
        upload_error_code
)
SELECT 
    firmware_version,
    upload_error_code,
    AVG(daily_device_count) AS moving_avg_device_count,
    STDDEV(daily_device_count) AS std_dev_device_count,
    AVG(daily_success_rate) AS moving_avg_success_rate,
    COUNT(DISTINCT metrics_date) AS data_days
FROM 
    daily_aggregates
GROUP BY 
    firmware_version,
    upload_error_code;