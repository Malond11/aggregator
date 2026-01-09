# Tickets Analysis Feature

## Overview

The Tickets Analysis feature is part of the Automated Threshold Analysis (ATA) system, which evaluates customer support ticket data to determine if new software versions cause an increase in customer support tickets. This analysis serves as a key indicator for software version readiness.

## Analysis Methodology

### Data Source

- The analysis utilizes pre-aggregated ticket data from the `rh2_dev.pre_aggr_tickets` table
- Only analyzes RDKB (Reference Design Kit - Broadband) platform data

### Metrics Calculation

1. **Base Metrics**: Percentage of affected devices for the base version (LKG/Last Known Good version)
   - Calculated as: `(base_affected_count / total_base_affected) * 100`

2. **Compare Metrics**: Percentage of affected devices for the comparison version
   - Calculated as: `(compare_affected_count / total_compare_affected) * 100`

3. **Difference**: The difference between compare metrics and base metrics
   - Calculated as: `compare_metrics - base_metrics`

### Decision Logic

- **Go/No Go Decision**: Determines if a software version is ready for deployment
  - **No Go**: If the difference in metrics exceeds 1% (compare version has >1% higher ticket rate)
  - **Go**: If the difference is less than or equal to 1%

### Data Aggregation

- Data is aggregated by partner and line of business (LOB)
- For base version:
  - Groups by `compare_date`, `lkg_version`, and `partner`
  - Sums `base_affected_count` for distinct LOBs

- For compare version:
  - Groups by `compare_date`, `compare_version`, and `partner`
  - Sums `compare_affected_count` for distinct LOBs

## Query Structure

1. **Main Query**: Selects core data from `pre_aggr_tickets` table with detailed metadata
   - Includes dates, versions, counts, and calculated metrics
   - Filters by specified date and platform (RDKB)

2. **Base Version Subquery (b)**:
   - Aggregates total base affected counts across all LOBs
   - Handles distinct LOBs to prevent double-counting

3. **Compare Version Subquery (c)**:
   - Aggregates total compare affected counts across all LOBs
   - Handles distinct LOBs to prevent double-counting

## Integration with ATA System

This SQL query is part of the business logic layer in the ATA system and is designed to:

- Be executed as part of a pipeline defined in a configuration file
- Accept a date parameter via the `{date}` placeholder
- Return structured results compatible with the ATA result schema
- Provide clear Go/No Go decisions based on ticket data analysis

## Usage

The query is executed with a specific date parameter:

```bash
# Example of execution with Lambda
{
  "compare_date": "2025-07-02",
  "feature": "tickets",
  "platform": "rdkb",
  "partner": "Cox"
}
```

## Decision Thresholds

The current implementation uses a 1% threshold for Go/No Go decisions:

- If compare version shows >1% higher ticket rates than base version: **No Go**
- Otherwise: **Go**

## Related Resources

- AWS Lambda Function: [RH_Query_Trigger_Test](https://us-east-1.console.aws.amazon.com/lambda/home?region=us-east-1#/functions/RH_Query_Trigger_Test?tab=code)
