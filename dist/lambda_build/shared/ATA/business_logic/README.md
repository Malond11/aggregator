# ATA Business Logic Layer

## Module Interaction Overview

```mermaid
flowchart TD
    subgraph Business Logic Layer
        DP[data_processor.py\nDataProcessor]
        MC[metrics_calculator.py\nMetricsCalculator]
        DE[decision_engine.py\nDecisionEngine]
    end

    subgraph Orchestration Layer
        ORC[ata_main_service.py\nATAMainService]
    end

    ORC --> DP
    ORC --> MC
    ORC --> DE
    DP --> MC
    MC --> DE
    classDef file fill:#e1f5fe,stroke:#0288d1,stroke-width:2px;
    class DP,MC,DE,ORC file;
```

**Data Flow:**
- The orchestrator (`ata_main_service.py`) invokes each business logic module in sequence.
- Data is first cleaned by `data_processor.py`, then passed to `metrics_calculator.py` for statistical analysis.
- Results from metrics calculation are provided to `decision_engine.py` for final Go/No-Go decision logic.




This directory contains the core business logic modules for the Automated Threshold Analysis (ATA) system. Each module is stateless, testable, and focused on a single responsibility, following clean architecture principles. The code is designed for maintainability, extensibility, and production-grade reliability.

The business logic layer is responsible for all data transformation, statistical analysis, and decision-making required for automated deployment readiness assessment. It is decoupled from data access and orchestration, and can be unit tested in isolation.

## Architecture Support

The business logic layer supports **two execution modes**:

### 1. Configuration-Driven Pipeline (New)
- **Dynamic Loading**: Business logic modules loaded dynamically via pipeline engine
- **Dependency Injection**: Services provided through service registry
- **Flexible Invocation**: Methods called based on JSON configuration
- **Feature-Specific Logic**: Organized in feature subdirectories (cir/, speedtest/, legacy/)

### 2. Direct Orchestration (Legacy)
- **Direct Import**: Modules imported and called directly by workflow coordinator
- **Backward Compatibility**: Existing analysis features continue to work unchanged
- **Performance Optimized**: Direct execution path for production workloads

## Modules

### `data_processor.py`

**Purpose:**
Provides pure, stateless functions for cleaning and transforming raw input data. Ensures that all downstream analysis operates on consistent, validated, and normalized data.

**Key Features:**
- Cleans the `all_fields` column and other fields for legacy compatibility.
- Normalizes partner names (e.g., upper/lowercase handling for cross-collection consistency).
- Standardizes date formats to `YYYY-MM-DD HH:MM:SS`.
- Handles type conversions and missing/null values robustly.
- All methods are static and side-effect free, making them easy to test and reuse.

**Typical Usage:**
Used immediately after data is loaded from the database or file, before any metric calculations or business logic is applied.

---

### `metrics_calculator.py`

**Purpose:**
Implements all statistical calculations required for ATA analysis, using the proven legacy 3-sigma methodology. This module is the source of truth for all error rate, moving average, and standard deviation calculations.

**Key Features:**
- Calculates 15-day moving averages and standard deviations for base versions.
- Computes current day error counts and device counts for both base and compare versions.
- Calculates error percentages and other derived metrics, matching the original ATA implementation.
- Accepts a device count map for accurate denominator selection (supports both VTC and fallback extraction).
- Decorated with performance profiling for observability.

**Typical Usage:**
Called by the orchestrator or workflow coordinator after data cleaning, before decision logic is applied. Outputs a dictionary of metrics for each error code and version.

---

### `decision_engine.py`

**Purpose:**
Encapsulates the Go/No-Go decision logic for deployment readiness, using a 3-sigma statistical rule and configurable thresholds.

**Core Formula:**
`final_decision = 3 * b_sd[code] + b_count_perc`

- `b_sd[code]`: Standard deviation of the base version's error rate for a specific error code, over a 15-day window.
- `b_count_perc`: Percentage of affected devices for the base version and error code on the compare date.
- The multiplier `3` implements the 3-sigma rule for statistical significance.

If `final_decision > latest_count_perc` (where `latest_count_perc` is the compare version's error percentage), the decision is **Go**; otherwise, **No Go**.

**Key Features:**
- Applies post-processing rules (frequency difference, minimum device thresholds, etc.).
- Loads all configuration from environment variables, with validation and error handling.
- Logs all decisions and configuration for traceability.
- Designed for easy extension if new business rules are required.

**Typical Usage:**
Called after metrics are calculated, to determine the final deployment decision for each version comparison. Returns structured results for storage and reporting.

---

## Feature-Specific Modules

### `cir/` - Call-In Rate Analysis
**Purpose:**
Specialized business logic for call-in rate analysis with telecommunications-specific metrics and thresholds.

**Modules:**
- `metrics_calculator.py`: CIR-specific statistical calculations
- `decision_engine.py`: Call-in rate threshold decision logic

**Pipeline Integration:**
Used when feature configuration specifies CIR analysis steps.

---

### `speedtest/` - Speed Test Performance Analysis
**Purpose:**
Specialized business logic for internet speed test performance analysis with network-specific metrics.

**Modules:**
- `metrics_calculator.py`: Speed test performance calculations
- `decision_engine.py`: Performance threshold decision logic

**Pipeline Integration:**
Used when feature configuration specifies speedtest analysis steps.

---

### `legacy/` - Legacy Analysis Components
**Purpose:**
Traditional ATA analysis components that provide backward compatibility for existing features.

**Modules:**
- `data_processor.py`: Legacy data cleaning and transformation
- `metrics_calculator.py`: Standard ATA statistical calculations
- `decision_engine.py`: Traditional 3-sigma decision logic

**Pipeline Integration:**
Used as fallback when feature-specific modules are not available or for legacy analysis features.

## Design Principles

- **Stateless:** All classes and methods are stateless and side-effect free, enabling parallel execution and easy unit testing.
- **Modular:** Each module has a single, well-defined responsibility, making the codebase easy to maintain and extend.
- **Legacy Compatible:** Logic matches the original ATA implementation for consistency and reliability, ensuring results are trusted by business stakeholders.
- **Configurable:** All thresholds and business rules are environment-driven, supporting rapid adaptation to new requirements.
- **Observable:** Performance profiling and logging are integrated for production monitoring and debugging.

## Usage

These modules are orchestrated by the main service (`ata_main_service.py`) and are not intended to be run directly. They are imported and used as part of the overall ATA analysis pipeline.

For data engineers: You can extend or modify the data cleaning and normalization logic in `data_processor.py` to support new data sources or schema changes.

For software engineers: You can add new statistical methods or business rules by extending `metrics_calculator.py` and `decision_engine.py`. All modules are fully unit-testable and can be integrated into CI/CD pipelines.

For both roles: All modules are documented and follow best practices for production Python code. Please refer to inline docstrings for detailed API documentation and usage examples.
