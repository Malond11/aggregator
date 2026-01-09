# ATA Observability, OTEL, and ELK/Grafana Integration

This document describes the **current observability implementation** for ATA:

- How logging and tracing are wired through AWS Lambda Powertools and OpenTelemetry.
- How logs and traces flow to the local OpenTelemetry Collector, Elasticsearch, Kibana, Prometheus, and Grafana.
- What was refactored/removed compared to the previous design.
- How to run ATA locally against a MongoDB container and see observability data end-to-end.

---

## 1. Module & Responsibility Overview

### 1.1 High-Level Module Graph

```mermaid
flowchart TD
    subgraph ATA Application
        APP["src/app.py / Lambda handler"]
        MS["shared/ATA/ata_main_service.py"]
        LOG["src/utils/logger.py\n(Powertools logger)"]
        GOTEL["shared/ATA/observability/generic_otel_config.py"]
        PROF["shared/ATA/observability/performance_profiler.py"]
    end

    subgraph OTEL & Storage
        COL["OpenTelemetry Collector"]
        ES[(Elasticsearch)]
        KIB[Kibana]
        GRAF[Grafana]
        PROM[(Prometheus)]
    end

    APP --> MS
    MS --> LOG
    MS --> GOTEL
    APP --> GOTEL
    MS -.->|optional metrics| PROF

    LOG -->|stdout JSON logs| COL
    GOTEL -->|OTLP traces+logs| COL

    COL -->|logs OTLP| ES
    COL -->|traces OTLP| ES
    COL -->|metrics| PROM

    ES --> KIB
    ES --> GRAF
    PROM --> GRAF


```

### 1.2 Key Modules

- **`src/utils/logger.py`**
  - Single global AWS Lambda Powertools `logger` instance.
  - `log_operation(operation, details, result, status, **kwargs)` structured helper.
  - VTC context helpers (`set_vtc_context`, `vtc_logging_context`) to inject run-level fields.

- **`shared/ATA/observability/generic_otel_config.py`**
  - Unified OTEL integration; no Lambda-layer dependency.
  - Initializes **OTLP traces** and **OTLP logs** if `OTEL_EXPORTER_OTLP_ENDPOINT` is set.
  - Provides:
    - `initialize_generic_otel()` – one-time OTEL init.
    - `log_ata_operation(level, message, **kwargs)` – unified logging entrypoint that:
      - Logs via Powertools (stdout/CloudWatch-style JSON).
      - Mirrors logs into OTLP logs with enriched attributes when enabled.
    - `get_tracer(name)` – returns a tracer when OTEL tracing is configured.

- **`shared/ATA/observability/performance_profiler.py`**
  - Operation timers, DB metrics, and pipeline stage metrics.
  - Intended to emit summaries through the same logging/OTLP path when desired.

---

## 2. What Was Refactored and Removed

### 2.1 Removed Legacy Observability Modules

The following modules were **deleted**:

- `shared/ATA/observability/enhanced_logging.py`
- `shared/ATA/observability/field_processor.py`
- `shared/ATA/observability/otel_core.py`

These previously provided:

- Custom Elasticsearch-style log payloads.
- Tier1 field extraction utilities.
- A second `log_ata_operation` implementation and OTEL shim via `otel_core`.

**Why remove them?**

- Duplicated functionality that can be handled by:
  - AWS Lambda Powertools logger (structured JSON logs, correlation).
  - OpenTelemetry SDK (resources, OTLP exporters, severity mapping).
- Introduced multiple logging entrypoints and code paths, making behavior harder to reason about and configure.
- You explicitly requested:
  - A unified observability path.
  - No fallbacks or mocks.
  - Logs indexed in Elasticsearch with clear fields for Grafana/Kibana.

### 2.2 `generic_otel_config.py` Transformation

Previously, `generic_otel_config.py`:

- Tried to import `otel_lambda.OTEL_GENERIC_LAMBDA` from a Lambda layer.
- Created a **mock OTEL logger** when imports failed (fallback).
- Supported a `USE_ENHANCED_LOGGING` flag to choose between legacy and enhanced formats.
- Had hand-crafted Elasticsearch structures, overlapping with Enhanced Logging.

Now, `generic_otel_config.py`:

- Uses the **pure OpenTelemetry SDK** + OTLP exporters:
  - `opentelemetry-sdk`
  - `opentelemetry-exporter-otlp-proto-http`
- Has **no mocks or fallbacks**:
  - If `OTEL_EXPORTER_OTLP_ENDPOINT` is set and initialization fails, it raises `RuntimeError`.
- Provides a **single, consistent logging API** that integrates with the Powertools logger.

---

## 3. New Observability Architecture

### 3.1 Initialization – `initialize_generic_otel()`

```python
from shared.ATA.observability.generic_otel_config import initialize_generic_otel

# In src/app.py and ata_main_service.py
initialize_generic_otel()
```

Behavior:

- Reads `OTEL_EXPORTER_OTLP_ENDPOINT` (e.g., `http://localhost:4318`).
- If **not** set:
  - Marks observability as initialized.
  - Does **not** configure traces/logs for OTLP.
  - Application still logs via Powertools as before.
- If set:
  - Creates **OTEL resource** with attributes:
    - `service.name` – e.g., `ata-analysis`.
    - `service.namespace` – e.g., `ata-local`.
    - `service.version` – e.g., `1.0.0`.
    - `deployment.environment` – e.g., `local-testing`.
  - Initializes **tracer provider** with `OTLPSpanExporter` and `BatchSpanProcessor`.
  - Initializes **log provider** with `OTLPLogExporter` and `BatchLogRecordProcessor`.
  - Wires a `LoggingHandler` into Python logging (for optional stdlib log forwarding).
  - Sets internal flags `_otel_traces_enabled` / `_otel_logs_enabled`.

If anything in OTEL initialization fails while the endpoint is set, the function **raises** and the application should fail fast.

### 3.2 Logging – `log_ata_operation()`

```python
from shared.ATA.observability.generic_otel_config import log_ata_operation

log_ata_operation(
    "INFO",
    "VTC processing completed",
    feature="crashes",
    partner="cox",
    platform="SCXI11BEI",
    compare_date="2024-11-14",
    base_version="BASE_VER",
    compare_version="COMPARE_VER",
    status="success",
    run_id="...",
    correlation_id="...",
)
```

Steps:

1. **Tier1 enrichment** – `_build_extra(kwargs)` constructs an `extra` dict:
   - Safely JSON-encodes dicts/lists/tuples.
   - Ensures presence of the following fields when they exist in `kwargs`:
     - `feature`, `partner`, `platform`, `compare_date`, `version`, `base_version`, `compare_version`, `operation`, `status`, `correlation_id`, `run_id`.
   - Sets reasonable defaults for `status` and `log_level` (based on `kwargs.get("status", "info")`).

2. **Powertools logging** – always executed:

   ```python
   log_fn = getattr(powertools_logger, level.lower(), powertools_logger.info)
   log_fn(message, extra=extra)
   ```

   - This preserves existing behavior in CloudWatch/stdout.

3. **OTLP log emission** – conditional:

   ```python
   if _otel_logs_enabled and _otel_logger:
       _emit_otlp_log(level, message, extra)
   ```

   - `_emit_otlp_log` builds an OTEL `LogRecord` with `attributes=extra` and sends it through the OTLP log exporter.
   - The OpenTelemetry Collector receives this as an OTLP log and forwards it to Elasticsearch.

### 3.3 Tracing – `get_tracer()`

```python
from shared.ATA.observability.generic_otel_config import get_tracer

tracer = get_tracer("ata-main-service")

with tracer.start_as_current_span("run_analysis"):
    # ... analysis logic
    pass
```

- If OTLP tracing is configured, `get_tracer` returns a tracer bound to the configured tracer provider.
- If not, it returns `None`; code can treat tracing as optional.

At the moment, the codebase primarily uses the logging side of OTEL; you can extend this to more spans as needed.

---

## 4. Runtime Data Flow

### 4.1 End-to-End Flow Diagram

```mermaid
flowchart LR
    subgraph Local ATA Runtime
        A[ATA Handler src/app.py]
        B[ATAMainService
shared/ATA/ata_main_service.py]
        L[Powertools Logger
src/utils/logger.py]
        O[generic_otel_config.log_ata_operation]
    end

    subgraph OTEL Layer
        C[OTLP Traces & Logs
via SDK]
        COL[OTEL Collector
otel-collector-config.yaml]
    end

    subgraph Storage & UI
        ES[(Elasticsearch
ata-logs*, ata-results*)]
        KIB[Kibana]
        GRAF[Grafana
dashboards]
        PROM[(Prometheus)]
    end

    A --> B
    B -->|structured log calls| L
    B -->|high-level ops| O

    L -->|stdout JSON| COL
    O -->|OTLP logs & traces| C --> COL

    COL -->|logs| ES
    COL -->|traces| ES
    COL -->|metrics| PROM

    ES --> KIB
    ES --> GRAF
    PROM --> GRAF
```

### 4.2 Detailed Log Flow

1. **Application event** triggers ATA analysis:
   - `src/app.py` receives the Lambda event.
   - `ATAMainService.run_analysis(...)` orchestrates data fetching and processing.

2. **Application logs**:
   - Anywhere the application calls `logger.info(...)` (Powertools), logs go to stdout.
   - Where we call `log_ata_operation(...)`, logs additionally include Tier1 fields and are mirrored to OTLP logs.

3. **OTEL Collector ingestion**:
   - Collector’s `otlp` receiver accepts OTLP logs and traces on `4317/4318`.
   - Logs go through `memory_limiter`, `batch`, `attributes`, `resourcedetection` processors.

4. **Indices in Elasticsearch**:
   - Logs are written into the `ata-logs` index.
   - ATA analysis results are written into the `ata-results` index (marker-level data for searching).

5. **Exploration & alerting**:
   - **Kibana**: data views `ata-logs*` for logs, `ata-results*` for marker search by `feature`, `partner`, `decision`, `marker_name`, etc.
   - **Grafana**: Elasticsearch datasource uses `@timestamp` as time; dashboards show log counts, error rates, etc.
   - **Prometheus + Grafana**: metrics from collector and services (optional) for SLO-style dashboards.

---

## 5. Local Environment Setup (Recap)

### 5.1 MongoDB

- Local container `local-test` runs MongoDB mapped to `localhost:27017`.
- ATA uses:
  - `MONGO_URI=mongodb://localhost:27017/local-test`

### 5.2 Observability Stack via Docker Compose

- **Services**:
  - `elasticsearch` 8.13.4 – data store for logs & traces.
  - `kibana` 8.13.4 – UI for Elasticsearch.
  - `otel-collector` 0.104.0 – OTLP receiver & exporter.
  - `grafana` 11.1.0 – dashboards and visualizations.
  - `prometheus` 2.52.0 – metrics storage.

### 5.3 Environment Variables (`.env.local-otel`)

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_SERVICE_NAME=ata-analysis
OTEL_SERVICE_NAMESPACE=ata-local
OTEL_SERVICE_VERSION=1.0.0
ENVIRONMENT=local-testing

MONGO_URI=mongodb://localhost:27017/local-test

AWS_LAMBDA_FUNCTION_NAME=ata-analysis-local
AWS_LAMBDA_FUNCTION_VERSION=$LATEST
AWS_LAMBDA_LOG_GROUP_NAME=/aws/lambda/ata-analysis-local
AWS_LAMBDA_REQUEST_ID=local-test-request-id

LOG_LEVEL=DEBUG
```

### 5.4 Running End-to-End

1. Start observability stack:

   ```bash
   docker compose up -d
   ```

2. Activate Python venv and install requirements (once):

   ```bash
   source .venv/bin/activate
   pip install -r src/requirements.txt
   ```

3. Export env vars or use `.env` loading (if implemented) and run ATA:

   ```bash
   export $(cat .env.local-otel | grep -v '^#' | xargs)  # simple example

   python src/app.py  # or your local driver for ATA
   ```

4. Validate:
   - **Kibana** → data view `ata-logs*` → Discover logs; `ata-results*` → search markers.
   - **Grafana** → use `ATA / ATA Monitoring` dashboard or create your own panels.

---

## 6. Design Principles & Guarantees

1. **Single Logging Path**
   - Powertools logger is the source of truth.
   - `log_ata_operation` wraps Powertools and OTLP emission; no alternative implementations.

2. **No Fallbacks / Mocks**
   - If OTLP is configured and cannot be initialized, the application fails fast.
   - If OTLP is not configured, only Powertools is used (no warnings, no mocks).

3. **Searchable Logs**
   - Tier1 fields are always added when present.
   - They exist both in Powertools `extra` and as OTEL log attributes; Elasticsearch indexes them as keywords / dates.

4. **Configurable & Environment-Driven**
   - All OTEL settings are via env vars; no hard-coded endpoints.
   - Works both locally and in Lambda, assuming OTLP exporter is available.

5. **Extendable Tracing**
   - Tracer provider is available via `get_tracer`.
   - You can add spans around key workflows (e.g., VTC fetch, metrics calculation) without changing the logging contract.

---

## 7. Next Steps & Suggestions

- Add **span instrumentation** around:
  - `ATAMainService.run_analysis`
  - `WorkflowCoordinator.run_workflow`
  - Data fetch operations and pipelines.

- Add **structured `log_ata_operation` calls** at critical stages:
  - VTC fetch success/fail.
  - Bulk daily_metrics load summary.
  - Per-feature coordinator entry/exit.

- Add **alerts** in Grafana on:
  - Error log rates by `feature`.
  - Traces with high latency for critical features.
  - Prometheus metrics from OTEL collector (e.g., exporter failures).

This completes the unified view of how observability is implemented for ATA, how data flows through OTEL and ELK/Grafana, and how to operate it locally as a close approximation of a Lambda-based production deployment.
