# Automated Threshold Analysis (ATA) Workspace

This repository contains the full development workspace for the Automated Threshold Analysis (ATA) system—an advanced AWS Lambda-based analytics platform for automated deployment readiness assessment using telemetry data from RDK supported devices.

## Project Overview

The ATA system is an advanced AWS Lambda-based analytics platform for automated deployment readiness assessment. It processes time-series telemetry data from video streaming devices (e.g., set-top boxes) to compare firmware/software versions across various features (e.g., crashes, bootup time, memory, speed test). Utilizing statistical analysis (3-sigma methodology), ATA provides "Go/No Go" decisions and detailed metrics to determine the safety of new software deployments.

### Key Project Characteristics

| Characteristic      | Description                                                                                                                                                                                                                                                         |
| :------------------ | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Purpose**         | Automated Threshold Analysis for deployment readiness.                                                                                                                                                                                                              |
| **Core Functionality** | Compares "latest" software versions against baselines for multiple features, platforms, and partners using bulk-optimized, vectorized analytics.                                                                                                                               |
| **Technologies**    | Python 3.9+, AWS Lambda, MongoDB/DocumentDB, Pandas, Polars, OpenTelemetry, AWS Lambda Powertools.                                                                                                                                                                      |
| **Architecture**    | Stateless, event-driven, microservice-oriented (Lambda functions), data analysis heavily relies on Pandas DataFrames for vectorized operations, and features are defined via configuration-driven pipelines. |

## Architecture Highlights

The system is highly modular, with clear separation of concerns:

*   **AWS Lambda:** Serves as the primary execution environment for both ATA analysis (`ATA_Summary` Lambda) and DocumentDB querying (`DocDB_inspect` Lambda).
*   **DocumentDB/MongoDB:** Acts as the bulk data backend for storing telemetry and analysis results.
*   **Data Processing:** Employs `Pandas` and `Polars` for efficient, vectorized data manipulation and analysis, avoiding traditional Python row-based loops.
*   **Observability:** Leverages `OpenTelemetry` and `AWS Lambda Powertools` for comprehensive logging, tracing, and metrics.
*   **Configuration-Driven Pipelines:** Each analysis feature is defined by a JSON configuration file, enabling modularity, extensibility, and dynamic workflow orchestration.

### High-Level Architecture

```mermaid
graph TD
    A[Scheduler / User] -->|Triggers Lambda Event (JSON)| B(AWS Lambda - ATA_Summary)
    B --> C{Lambda Handler in app.py}
    C -->|Instantiates| D[ATALambdaApplication]
    D -->|Calls| E[ATAMainService (Orchestrator)]

    E --> F{Fetch VTC Entries & Bulk Metrics}
    F -->|Queries| G[DocumentDB / MongoDB]

    E --> H{Feature-Specific Workflow Coordinators}
    H -->|Uses| I[Business Logic Modules]

    I -->|Analyzes Data| J[Pandas / Polars]

    E --> K{Store Results & Export to S3}
    K -->|Writes to| L[DocumentDB / MongoDB]
    K -->|Uploads to| M[Amazon S3]

    G --> F
    L --> K
    M --> K

    subgraph Observability
        N(OpenTelemetry)
        O(AWS Lambda Powertools)
    end
    B --- N
    B --- O
    E --- N
    E --- O

    style A fill:#f9f,stroke:#333,stroke-width:2px
    style B fill:#bbf,stroke:#333,stroke-width:2px
    style G fill:#bbf,stroke:#333,stroke-width:2px
    style M fill:#bbf,stroke:#333,stroke-width:2px
```

### Key Directories and Components

| Directory/Component    | Description                                                                                                                                                                                                                                                                                                                                                                                    |
| :--------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/app.py`           | The main Lambda handler and entry point for processing events. It dispatches requests to the core ATA services.                                                                                                                                                                                                                                                                     |
| `shared/ATA/`          | Contains the core application logic.                                                                                                                                                                                                                                                                                                                                                     |
| `shared/ATA/ata_main_service.py` | The central orchestrator that manages the entire analysis pipeline, from VTC (Version Test Case) entry fetching to result storage.                                                                                                                                                                                                                                    |
| `shared/ATA/ata_result_schema.py` | Defines the schema for ATA analysis results.                                                                                                                                                                                                                                                                                                                                   |
| `shared/ATA/business_logic/` | Houses feature-specific analytics modules.                                                                                                                                                                                                                                                                                                                                                     |
| `shared/ATA/configuration/` | Stores JSON pipeline configurations for each feature (e.g., `crashes.json`, `speed_test.json`).                                                                                                                                                                                                                                                                                     |
| `shared/ATA/data_layer/` | Handles database connections (`ConnectionManager`) and data fetching operations (`DataFetcher`, `DataValidator`).                                                                                                                                                                                                                                                                  |
| `shared/ATA/observability/` | Contains OpenTelemetry and logging configurations.                                                                                                                                                                                                                                                                                                                                     |
| `shared/ATA/orchestration/` | Manages workflow coordination (`WorkflowCoordinator`), parameter processing (`ParameterProcessor`), storage (`StorageManager`), and service registration (`ServiceRegistry`). It also includes specialized coordinators for complex features (e.g., `crashes_workflow_coordinator.py`). |
| `src/utils/`           | Provides utility functions, including logger configuration (`logger.py`) and S3 export functionality.                                                                                                                                                                                                                                                                                       |
| `tests/`               | Comprehensive test suite, including unit, integration, and smoke tests.                                                                                                                                                                                                                                                                                                                |

## Building and Running

### Prerequisites

*   Python 3.9 or higher
*   Pip for package management

### Installation

To set up the development environment:

```bash
git clone https://github.com/your-username/ATA_Workspace.git
pip install -r src/requirements.txt
```

### Running the Application

The ATA system is designed to run within AWS Lambda.

*   **ATA Analysis:** The `ATA_Summary` Lambda function handles the core analysis. Deploy your code to this Lambda and trigger it with a JSON event containing `compare_date` and `feature` parameters.
    *   **Example Event:**
        ```json
        {
          "compare_date": "2024-11-14",
          "feature": "crashes"
        }
        ```
*   **DocumentDB Querying:** The `DocDB_inspect` Lambda allows for safe, read-only queries against DocumentDB.
    *   **Example Query Event:**
        ```json
        {
          "queryMongoDB": true,
          "database": "release_hound_2_0",
          "collection": "daily_metrics",
          "query": {
            "metrics_date": "2025-10-01",
            "feature": "all_issues_error_compare"
          },
          "query_strategy": "proper_range",
          "storeToS3": false,
          "limit": 1
        }
        ```
    *   Results and exports are typically stored in the S3 bucket `dev-rdkapi` under the prefix `ATA_Summary/`.

### Testing

*   **Unit Tests:** Can be run locally using a Python test runner (e.g., `pytest`).
*   **Integration Tests:** Involve deploying to the `ATA_Summary` Lambda and triggering it with specific test events to validate end-to-end functionality.
*   **Test Data:** The `tests/test_data/` directory contains various test configurations and mock data.

## Development Conventions

*   **Modular Design:** Code is organized into small, focused modules with clear responsibilities, facilitating maintenance and testing.
*   **Vectorized Operations:** All analytics logic prioritizes `Pandas` and `Polars` vectorized operations over Python loops for performance.
*   **Configuration-Driven:** New features are added by creating JSON pipeline configurations, promoting extensibility without code changes to the core orchestrator.
*   **Observability:** Structured logging and OpenTelemetry tracing are integrated throughout the application for enhanced monitoring and debugging.
*   **Dependency Injection:** Key services are often injected, especially for testing flexibility.
*   **Hierarchical Result Processing:** For certain features, results undergo consolidation and semantic fixing to ensure correct hierarchical structure.

## Further Reading

*   `CLAUDE.md`: For deep architectural details, performance requirements, and extension guides.
*   `shared/ATA/README.md`: Provides module-specific documentation for the core ATA logic.
*   `shared/ATA/configuration/pipelines/README.md`: Explains the structure and usage of feature configuration files.
*   `scripts/query_docdb.py`: For advanced DocumentDB query examples and usage.
