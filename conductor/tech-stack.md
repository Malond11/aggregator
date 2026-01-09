# Technology Stack - Automated Threshold Analysis (ATA)

## Core Technologies
- **Programming Language:** Python 3.9+ (Mandatory for Lambda compatibility and data science library support).
- **Compute:** AWS Lambda (Stateless, event-driven execution environment).

## Data Processing & Analytics
- **Pandas:** Primary library for vectorized data manipulation and statistical analysis.
- **Polars:** High-performance DataFrame library, specifically utilized for optimizing compute-intensive features like `crashes`.
- **PyArrow:** Columnar in-memory analytics engine supporting Polars performance.

## Persistence & Storage
- **Amazon DocumentDB / MongoDB:** Primary datastore for raw telemetry metrics and version test case (VTC) definitions.
- **Amazon S3:** Target for long-term storage and export of analysis results (CSV/JSON formats).

## Observability & Monitoring
- **OpenTelemetry (OTEL):** Standardized framework for distributed tracing and context propagation.
- **AWS Lambda Powertools:** Integrated suite for structured logging, custom metrics, and SQS batch processing.

## Infrastructure & Connectivity
- **Boto3:** AWS SDK for Python, managing interactions with S3 and other AWS services.
- **PyMongo:** Native MongoDB driver for DocumentDB connectivity.
- **Dotenv:** For managing environment-specific configurations during local development and testing.
