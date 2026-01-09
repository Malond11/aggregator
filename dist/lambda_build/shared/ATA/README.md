# Automated Threshold Analysis (ATA) - Shared Architecture Overview

## Architecture Overview

The ATA system now supports **two execution modes**:
1. **Configuration-Driven Pipeline** (New) - JSON-driven pipeline with dynamic module loading
2. **Legacy Direct Execution** (Existing) - Direct module invocation for backward compatibility

## Configuration-Driven Pipeline Architecture

```mermaid
flowchart TD
    subgraph Pipeline Architecture
        PE[pipeline_engine.py\nPipelineEngine]
        SR[service_registry.py\nServiceRegistry]
        PV[pipeline_validator.py\nPipelineValidator]
        PE_ERR[pipeline_errors.py\nPipelineErrors]
    end

    subgraph Feature Configs
        FC[configuration/pipelines/\nJSON Configurations]
        FC_CIR[cir.json]
        FC_ST[speedtest.json]
        FC_LEG[legacy.json]
    end

    subgraph Main Service
        MS[ata_main_service.py\nATAMainService]
        WC[workflow_coordinator.py\nWorkflowCoordinator]
    end

    subgraph Data Layer
        CM[connection_manager.py]
        DF[data_fetcher.py]
        DV[data_validator.py]
    end

    subgraph Business Logic Layer
        DP[data_processor.py]
        MC[metrics_calculator.py]
        DE[decision_engine.py]
        CIR[cir/]
        ST[speedtest/]
        LEG[legacy/]
    end

    subgraph Orchestration Layer
        PP[parameter_processor.py]
        SM[storage_manager.py]
    end

    subgraph Observability Layer
        EL[enhanced_logging.py]
        FP[field_processor.py]
        OC[otel_core.py]
        GO[generic_otel_config.py]
        PPf[performance_profiler.py]
    end

    RS[ata_result_schema.py\nATAResultSchema]

    MS --> WC
    WC --> PE
    WC --> FC
    PE --> SR
    PE --> PV
    PE --> PE_ERR
    SR --> CM
    SR --> DF
    SR --> DV
    SR --> EL
    PE --> DP
    PE --> MC
    PE --> DE
    PE --> CIR
    PE --> ST
    PE --> LEG
    WC --> PP
    WC --> SM
    WC --> RS
    FC --> FC_CIR
    FC --> FC_ST
    FC --> FC_LEG
    classDef newArch fill:#e8f5e8,stroke:#2e7d32,stroke-width:3px;
    classDef file fill:#e1f5fe,stroke:#0288d1,stroke-width:2px;
    class PE,SR,PV,PE_ERR,FC newArch;
    class MS,WC,CM,DF,DV,DP,MC,DE,PP,SM,EL,FP,OC,GO,PPf,RS,CIR,ST,LEG file;
```

## Execution Modes

### 1. Configuration-Driven Pipeline (New)
- **JSON Configuration**: Pipeline steps defined in `configuration/pipelines/*.json`
- **Dynamic Loading**: Modules loaded dynamically based on configuration
- **Dependency Injection**: Service registry provides dependencies
- **Error Handling**: Comprehensive error recovery and validation
- **Fallback Support**: Automatic fallback to legacy configuration

**Example Pipeline Configuration:**
```json
{
  "description": "CIR Analysis Pipeline",
  "parameters": {
    "CIR_THRESHOLD_HIGH": 0.05,
    "CIR_THRESHOLD_LOW": 0.01
  },
  "pipeline": [
    {
      "step_name": "preprocess_data",
      "module": "shared.ATA.business_logic.cir.data_processor", 
      "class": "CirDataProcessor",
      "method": "preprocess",
      "inputs": ["raw_data"],
      "outputs": ["processed_data"]
    }
  ]
}
```

### 2. Legacy Direct Execution (Existing)
- **Direct Invocation**: Modules called directly by workflow coordinator
- **Backward Compatibility**: Preserves all existing functionality
- **Performance**: Optimized execution path for production workloads

**Data Flow:**
- **New Features**: Use configuration-driven pipeline with JSON configs
- **Existing Features**: Continue using legacy direct execution
- **Automatic Detection**: System automatically chooses execution mode based on feature configuration availability

---

This directory contains all shared modules for the Automated Threshold Analysis (ATA) system, including the main service, data access, business logic, orchestration, observability, and schema definition. Each module is stateless, testable, and focused on a single responsibility, following clean architecture principles. The code is designed for maintainability, extensibility, and production-grade reliability.

## Key Modules

- **ata_main_service.py**: Main entry point and orchestrator for the ATA analysis pipeline. Delegates all logic to modular components and manages the end-to-end workflow.
- **ata_result_schema.py**: Defines the schema structure and validation for ATA analysis results. Ensures all stored and exported results are compliant and versioned.
- **data_layer/**: Handles all database connections, data fetching, and validation.
- **business_logic/**: Implements all data processing, metric calculations, and decision logic.
- **orchestration/**: Coordinates the workflow, parameter handling, and result storage.
- **observability/**: Provides logging, tracing, and performance profiling for the entire pipeline.

## Design Principles

- **Stateless:** All classes and methods are stateless and side-effect free, enabling parallel execution and easy unit testing.
- **Modular:** Each module has a single, well-defined responsibility, making the codebase easy to maintain and extend.
- **Observable:** All logging, tracing, and profiling operations are integrated for monitoring and debugging.
- **Production-Ready:** Supports robust error handling, environment-driven configuration, and compatibility with AWS Lambda and OTEL standards.

## Usage

All modules are orchestrated by the main service (`ata_main_service.py`) and are not intended to be run directly. They are imported and used as part of the overall ATA analysis pipeline.

For data engineers: You can extend or modify data access, schema, or workflow logic as needed for new requirements.

For software engineers: You can add new business rules, observability features, or result validation logic. All modules are fully unit-testable and can be integrated into CI/CD pipelines.

For both roles: All modules are documented and follow best practices for production Python code. Please refer to inline docstrings for detailed API documentation and usage examples.
