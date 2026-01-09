# Specification: Crashes Feature Aggregation Query Optimization

## 1. Overview
This feature focuses on optimizing the `crashes` analysis pipeline by offloading data processing from Python to the MongoDB (DocumentDB) layer. By implementing advanced aggregation pipelines, we aim to significantly reduce the data transfer volume and CPU load on the AWS Lambda environment, thereby preventing timeout errors during the analysis of large datasets.

## 2. Functional Requirements

### 2.1 Database Aggregation Pipeline
- **Target Collection:** `daily_metrics`
- **Filtering:** The pipeline must filter records by:
    -   `feature` (e.g., "crashes")
    -   `metrics_date` (specific date or range)
    -   Relevant attributes (e.g., `model`, `firmware_version`) as defined in the VTC.
- **Hierarchical Grouping:** The pipeline must perform multi-level grouping to generate metrics for:
    -   **Level 1:** Process Name
    -   **Level 2:** Crash ID / Signature
    -   **Level 3:** Error Detail (if applicable)
- **Metric Calculation:** Calculate the following metrics directly in the DB for each group:
    -   Device Counts (Base vs. Compare)
    -   Occurrence Counts
- **Projection:** Project only the necessary fields required by the downstream logic.

### 2.2 Output Format & Integration
- **Structure:** The aggregation output must match the flat list of parameters expected by `shared/ATA/business_logic/crashes/hierarchical_reconstructor.py`.
- **Fields:** Each result document must typically include:
    -   `metric_path` (e.g., "process/crash_id")
    -   `hierarchy_level`
    -   `marker`
    -   `base_device_count`, `compare_device_count`, etc.
- **Data Handling:** The Python `DataFetcher` must be updated to execute this aggregation and yield results via a MongoDB cursor (streaming) rather than loading the full dataset into memory.

## 3. Non-Functional Requirements
- **Performance:** The aggregation query must execute efficiently on DocumentDB.
- **Scalability:** The solution must handle large result sets using cursors to stay within Lambda memory limits.
- **Compatibility:** The new output must be fully compatible with the existing `CrashesHierarchicalReconstructor` class.

## 4. Testing & Verification
- **Environment:** All query development and initial testing MUST be performed against the local MongoDB setup (`localhost:27017`).
- **Test Data:**
    -   **Collection:** `daily_metrics`
    -   **VTC Collection:** `vtc`
    -   **Feature:** `crashes`
    -   **Target Date:** `2025-12-03`
- **Validation:** The results from the aggregation query running locally must match the expected output format and values.

## 5. Acceptance Criteria
- [ ] A new MongoDB aggregation pipeline is implemented for `crashes`.
- [ ] The pipeline is verified against the local MongoDB instance using the specified test data.
- [ ] The Python `DataFetcher` or `CrashesMetricsCalculator` uses this pipeline via a cursor.
- [ ] Analysis results for the test date (`2025-12-03`) are identical (within floating-point tolerance) to the previous Python-based implementation.
- [ ] Processing time for large datasets is measurably reduced.
- [ ] Lambda timeouts are eliminated for the target load.

## 6. Out of Scope
- Optimizing features other than `crashes`.
- Changing the final `hierarchical_reconstructor.py` logic (unless minor adjustments are needed for type compatibility).
