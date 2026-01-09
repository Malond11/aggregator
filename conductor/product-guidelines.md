# Product Guidelines - Automated Threshold Analysis (ATA)

## Prose Style
- **Technical and Direct:** All documentation, commit messages, and internal communications must be clear, concise, and focused on technical precision. Avoid ambiguity and prioritize information density.

## Design Principles
- **Performance First:** Given the AWS Lambda execution environment, performance is a primary constraint. Vectorized operations using Pandas/Polars are mandatory for data manipulation. Every new feature must be assessed for its impact on execution latency and memory footprint.
- **Modularity and Extensibility:** The system must remain configuration-driven. Business logic should be decoupled from the orchestrator, and new analysis features should be implementable via JSON configurations with minimal code changes.
- **Observability as a First-Class Citizen:** Observability is not an afterthought. Every significant logic branch, data fetch, and analysis step must be wrapped in appropriate OpenTelemetry spans and structured logging. Tracing must allow for end-to-end debugging of a single analysis run.

## Error Handling and Resilience
- **Fail Fast and Explicitly:** When a critical error or data quality issue is encountered, the system should fail immediately and provide explicit, context-rich error logs. It is better to halt and alert than to proceed with potentially corrupted or misleading results.
- **Contextual Logging:** Errors must include relevant metadata (e.g., `feature`, `compare_date`, `run_id`) to facilitate rapid root-cause analysis.
