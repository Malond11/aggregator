-- Relay Analysis SQL Query Template
-- This query template is used to extract relay-related metrics from the database
-- It follows the same structure as other ATA feature queries

-- Query placeholder for relay data extraction
-- This file serves as a template for future SQL-based data retrieval if needed

/*
Example query structure for relay metrics:

SELECT 
    insert_day,
    attributes.imageName as all_fields,
    parameters.RELAY_ERROR_001.metrics.device_reported as count,
    'RELAY_ERROR_001' as code,
    attributes.partner as partner
FROM daily_metrics
WHERE 
    feature = 'relay'
    AND metrics_date >= :start_date
    AND metrics_date <= :end_date
    AND attributes.partner = :partner
    AND attributes.imageName IN (:versions)

Note: This is a placeholder template. The actual query structure will depend on:
1. The specific relay metrics being tracked in the daily_metrics collection
2. The parameter names used for relay telemetry
3. The hierarchical structure of the relay data

Currently, the ATA system uses MongoDB queries directly through the data_fetcher module,
so this SQL file may not be actively used but is included for completeness and future compatibility.
*/