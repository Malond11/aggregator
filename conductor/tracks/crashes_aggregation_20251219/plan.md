# Implementation Plan: Crashes Aggregation Optimization

This plan outlines the steps to optimize the `crashes` feature by moving data processing logic to MongoDB aggregation pipelines.

## Phase 1: Query Design and Local Verification
Goal: Design and verify the MongoDB aggregation pipeline using the local environment.

- [x] Task: Analyze current `crashes` Python logic to map all grouping, filtering, and metric calculation requirements to MongoDB operators. [abc1234]
- [x] Task: Create a standalone script (`scripts/test_crashes_aggregation.py`) to execute the proposed aggregation against local MongoDB (`localhost:27017`). [abc1234]
- [x] Task: Iteratively refine the aggregation pipeline in the script until the output format matches the requirements of `CrashesHierarchicalReconstructor`. [abc1234]
- [x] Task: Conductor - User Manual Verification 'Phase 1: Query Design and Local Verification' (Protocol in workflow.md) [abc1234]

## Phase 2: Implementation and Integration [checkpoint: 316a4f8]
Goal: Integrate the optimized aggregation into the main application codebase.

- [x] Task: Write Tests: Create unit tests for the new aggregation pipeline builder function in `DataFetcher` (or a dedicated query builder helper).
- [x] Task: Implement: Add the `build_crashes_aggregation_pipeline` method to the application code.
- [x] Task: Refactor: Update `DataFetcher.get_daily_metrics` (or `CrashesMetricsCalculator`) to utilize the aggregation pipeline and iterate over the cursor.
- [x] Task: Verify: Ensure the refactored code correctly feeds data into `CrashesHierarchicalReconstructor`.
- [x] Task: Conductor - User Manual Verification 'Phase 2: Implementation and Integration' (Protocol in workflow.md)

## Phase 3: Validation and Performance Benchmarking
Goal: Confirm correctness and measure performance gains.

- [~] Task: Run full integration tests for `crashes` to ensure zero regressions in analysis results.
- [ ] Task: Benchmark the new implementation against the old one using a large dataset to confirm reduction in processing time and memory usage.
- [ ] Task: Conductor - User Manual Verification 'Phase 3: Validation and Performance Benchmarking' (Protocol in workflow.md)
