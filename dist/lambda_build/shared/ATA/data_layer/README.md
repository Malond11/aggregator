# ATA Data Layer

## Module Interaction Overview

```mermaid
flowchart TD
    subgraph Data Layer
        CM[connection_manager.py\nConnectionManager]
        DF[data_fetcher.py\nDataFetcher]
        DV[data_validator.py\nDataValidator]
    end

    subgraph Orchestration Layer
        ORC[ata_main_service.py\nATAMainService]
    end

    ORC --> CM
    ORC --> DF
    ORC --> DV
    DF --> CM
    DV --> CM
    classDef file fill:#e1f5fe,stroke:#0288d1,stroke-width:2px;
    class CM,DF,DV,ORC file;
```

**Data Flow:**
- The orchestrator (`ata_main_service.py`) uses the data layer for all database access and validation.
- `connection_manager.py` manages all MongoDB/DocumentDB connections and pooling.
- `data_fetcher.py` performs optimized queries and data retrieval, using the connection manager.
- `data_validator.py` validates data quality and schema, also using the connection manager.

---

This directory contains the data access and validation modules for the Automated Threshold Analysis (ATA) system. Each module is stateless, testable, and focused on a single responsibility, following clean architecture principles. The code is designed for reliability, observability, and production-scale performance.

The data layer is responsible for all database connections, data fetching, and validation required for ATA analysis. It is decoupled from business logic and orchestration, and can be unit tested in isolation.

## Architecture Integration

The data layer integrates with both execution modes:

### Configuration-Driven Pipeline Integration
- **Service Registry**: Data layer services registered for dependency injection
- **Dynamic Access**: Business logic modules access data services through pipeline engine
- **Consistent Interface**: All data access follows the same patterns regardless of execution mode

### Legacy Direct Access
- **Direct Import**: Existing code continues to import and use data layer modules directly
- **Backward Compatibility**: All existing functionality preserved without changes

## Modules

### `connection_manager.py`

**Purpose:**
Centralizes all MongoDB/DocumentDB connection logic, including pooling, retry, and environment detection.

**Key Features:**
- Manages a single connection pool for all database operations.
- Automatic retry with exponential backoff for connection robustness.
- Monitors connection health and logs configuration.
- Detects production vs. development environments and configures URIs accordingly.
- Supports both AWS DocumentDB and local MongoDB.

**Typical Usage:**
Instantiated once and shared with all data access and validation modules.

---

### `data_fetcher.py`

**Purpose:**
Handles all data retrieval from the database, with query optimization and monitoring.

**Key Features:**
- Optimized batch queries for high performance.
- Date-based query optimization for DocumentDB.
- Converts query results to pandas DataFrames for downstream analysis.
- Optional in-memory query result caching.
- Integrated with performance profiling and error handling.

**Typical Usage:**
Used by the orchestrator to fetch VTC entries, daily metrics, and other data required for analysis.

---

### `data_validator.py`

**Purpose:**
Validates data availability, quality, and schema compliance.

**Key Features:**
- Validates that VTC entries have corresponding data in `daily_metrics`.
- Performs data quality checks and missing data detection.
- Validates schema compliance for all critical collections.
- Logs validation operations for traceability.

**Typical Usage:**
Used before analysis to ensure all required data is present and valid.

## Design Principles

- **Stateless:** All classes and methods are stateless and side-effect free, enabling parallel execution and easy unit testing.
- **Modular:** Each module has a single, well-defined responsibility, making the codebase easy to maintain and extend.
- **Observable:** Connection and query operations are logged for monitoring and debugging.
- **Production-Ready:** Supports robust error handling, retry logic, and environment-driven configuration.

## Usage

These modules are orchestrated by the main service (`ata_main_service.py`) and are not intended to be run directly. They are imported and used as part of the overall ATA analysis pipeline.

For data engineers: You can extend or modify the connection and query logic in `connection_manager.py` and `data_fetcher.py` to support new data sources or performance requirements.

For software engineers: You can add new validation rules or schema checks by extending `data_validator.py`. All modules are fully unit-testable and can be integrated into CI/CD pipelines.

For both roles: All modules are documented and follow best practices for production Python code. Please refer to inline docstrings for detailed API documentation and usage examples.
