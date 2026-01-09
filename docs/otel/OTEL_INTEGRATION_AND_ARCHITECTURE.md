# OTEL Integration & Architecture - ATA Observability Analysis

**Document Version:** 1.0  
**Last Updated:** December 2025  
**Scope:** Complete analysis of OpenTelemetry integration with ATA logging, Elasticsearch, and Grafana stack.

---

## Executive Summary

ATA implements a **unified observability architecture** combining:
- **AWS Lambda Powertools** for structured JSON logging to CloudWatch
- **OpenTelemetry SDK** for OTLP traces and logs export
- **Elasticsearch** as centralized storage for logs and traces
- **Kibana** and **Grafana** for querying and visualization

The architecture ensures:
1. **Single logging path**: All logs flow through Powertools logger
2. **No fallbacks**: Misconfigured OTEL raises errors instead of silently degrading
3. **Searchable fields**: Tier1 fields (feature, partner, platform, versions, etc.) indexed for fast filtering
4. **Bidirectional paths**: CloudWatch (for Lambda) + OTLP (for Elasticsearch) simultaneously
5. **Type safety**: Automatic sanitization of MongoDB ObjectId, datetime, and other non-serializable types

This document describes the current architecture, integration points, and best practices for maintaining and extending the system.

---

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [Component Breakdown](#component-breakdown)
3. [Logging Pipeline](#logging-pipeline)
4. [Elasticsearch Integration](#elasticsearch-integration)
5. [Logger Improvements (Latest Fix)](#logger-improvements-latest-fix)
6. [Comcast Observability Ecosystem](#comcast-observability-ecosystem)
7. [Local Development Setup](#local-development-setup)
8. [Best Practices](#best-practices)
9. [Troubleshooting](#troubleshooting)
10. [Future Enhancements](#future-enhancements)

---

## 1. Architecture Overview

### 1.1 High-Level System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    AWS Lambda Environment                       │
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │  ATA Application (src/app.py)                            │  │
│  │  ├─ Lambda handler entry                                │  │
│  │  ├─ initialize_generic_otel()                           │  │
│  │  └─ ATAMainService orchestration                        │  │
│  └──────────────────────────────────────────────────────────┘  │
│           ↓              ↓              ↓                       │
│  ┌─────────────────────────────────────────────────────────┐  │
│  │  Observability Layer                                    │  │
│  │  ┌────────────────────────────────────────────────────┐ │  │
│  │  │ src/utils/logger.py                                │ │  │
│  │  │ ├─ Powertools Logger (CloudWatch)                 │ │  │
│  │  │ ├─ OTELBridgedLogger wrapper                      │ │  │
│  │  │ ├─ VTC context management                         │ │  │
│  │  │ └─ Type sanitization (ObjectId, datetime, etc.)   │ │  │
│  │  └────────────────────────────────────────────────────┘ │  │
│  │  ┌────────────────────────────────────────────────────┐ │  │
│  │  │ generic_otel_config.py                             │ │  │
│  │  │ ├─ OTLP Tracer Provider                           │ │  │
│  │  │ ├─ OTLP Log Provider                              │ │  │
│  │  │ ├─ Resource attributes injection                  │ │  │
│  │  │ └─ Tier1 field enrichment                         │ │  │
│  │  └────────────────────────────────────────────────────┘ │  │
│  │  ┌────────────────────────────────────────────────────┐ │  │
│  │  │ performance_profiler.py                            │ │  │
│  │  │ ├─ Operation timing                               │ │  │
│  │  │ ├─ Database metrics                               │ │  │
│  │  │ └─ Pipeline stage analytics                       │ │  │
│  │  └────────────────────────────────────────────────────┘ │  │
│  └─────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
                    ↓ stdout JSON         ↓ OTLP gRPC/HTTP
            ┌───────────────┬──────────────────────┐
            ↓               ↓                      ↓
      ┌──────────────┐  ┌──────────────────┐  ┌─────────────┐
      │  CloudWatch  │  │ OTEL Collector   │  │  Lambda     │
      │  Logs        │  │                  │  │  Layer      │
      └──────────────┘  │ ┌──────────────┐ │  │  (OTEL SDK) │
                        │ │ Processors   │ │  └─────────────┘
                        │ │ (batch,attr) │ │
                        │ └──────────────┘ │
                        └──────────────────┘
                             ↓
            ┌────────────────────────────────┐
            │   Elasticsearch 8.x            │
            │   ┌──────────────────────────┐ │
            │   │ ata-logs-* indices       │ │ (logs)
            │   ├──────────────────────────┤ │
            │   │ ata-results-* indices    │ │ (analysis)
            │   ├──────────────────────────┤ │
            │   │ ata-traces-* indices     │ │ (traces)
            │   └──────────────────────────┘ │
            └────────────────────────────────┘
                    ↓                  ↓
            ┌──────────────────┐  ┌──────────────────┐
            │  Kibana 8.x      │  │  Grafana 11.x    │
            │  (exploration)   │  │  (dashboards)    │
            └──────────────────┘  └──────────────────┘
```

### 1.2 Key Characteristics

| Aspect | Detail |
|--------|--------|
| **Logging Framework** | AWS Lambda Powertools |
| **OTEL Version** | OpenTelemetry SDK 1.x |
| **Export Protocol** | OTLP HTTP/gRPC |
| **Primary Storage** | Elasticsearch 8.x |
| **Query Interfaces** | Kibana, Grafana |
| **Schema** | ECS (Elastic Common Schema) compatible |
| **Service Discovery** | Manual via env vars (no auto-discovery) |
| **Failure Mode** | Fail-fast (no fallbacks) |

---

## 2. Component Breakdown

### 2.1 src/utils/logger.py

**Purpose**: Central logging abstraction providing dual-path logging (CloudWatch + OTLP).

**Key Classes**:

```python
class OTELBridgedLogger:
    """
    Wrapper around Powertools Logger that simultaneously:
    1. Logs to CloudWatch via Powertools (stdout JSON)
    2. Bridges logs to OTLP for Elasticsearch export
    """
    
    def info(self, message: str, *args, extra: dict = None, **kwargs)
    def error(self, message: str, *args, extra: dict = None, exc_info=None, **kwargs)
    def warning(self, message: str, *args, extra: dict = None, **kwargs)
    def debug(self, message: str, *args, extra: dict = None, **kwargs)
```

**Features**:

1. **Printf-style args support**:
   ```python
   logger.warning("Temporal asymmetry detected for run_id=%s: %s", run_id, warning_msg)
   ```

2. **Type sanitization** (NEW - December 2025):
   ```python
   # Automatically converts:
   # - MongoDB ObjectId → string
   # - datetime → ISO format
   # - bytes → UTF-8 string
   # - nested dicts/lists → recursive sanitization
   ```

3. **VTC context injection**:
   ```python
   set_vtc_context(vtc_entry)  # Auto-attached to all logs
   logger.info("Processing")  # Includes run_id, versions, etc.
   clear_vtc_context()  # Cleanup to prevent bleeding
   ```

4. **Safe extra dict handling**:
   ```python
   logger.info("msg", extra={
       "oid": ObjectId("..."),  # Auto-converted to string
       "timestamp": datetime.now(),  # Auto-converted to ISO
       "nested": {"key": ObjectId("...")}  # Recursive sanitization
   })
   ```

**Initialization**:

```python
# In src/app.py
from src.utils.logger import logger, log_operation, set_vtc_context

_base_logger = Logger(
    service=os.environ.get("SERVICE_NAME", "ata-analysis"),
    level=os.environ.get("LOG_LEVEL", "INFO"),
    sample_rate=float(os.environ.get("LOG_SAMPLE_RATE", "0.1"))
)
logger = OTELBridgedLogger(_base_logger)  # Wrapped with OTEL bridge
```

### 2.2 shared/ATA/observability/generic_otel_config.py

**Purpose**: Unified OpenTelemetry initialization and configuration.

**Main Functions**:

```python
def initialize_generic_otel() -> Tuple[Optional[Any], bool]:
    """
    Initialize OTLP tracing and logging if OTEL_EXPORTER_OTLP_ENDPOINT is set.
    Raises RuntimeError if endpoint is set but initialization fails.
    Returns (tracer_provider, enabled_flag)
    """

def log_ata_operation(level: str, message: str, **kwargs: Any) -> None:
    """
    Primary logging entrypoint. Logs via Powertools and OTLP.
    - Tier1 field enrichment (feature, partner, platform, etc.)
    - Field sanitization
    - OTLP emission
    """

def get_tracer(name: str = "ata-analysis") -> Optional[Any]:
    """Get tracer for distributed tracing. Returns None if OTEL not enabled."""

def shutdown_otel() -> None:
    """Flush and shutdown OTEL providers (call on handler exit)."""
```

**OTEL Initialization Flow**:

```python
# 1. Check BYPASS_OTEL env var (allows disabling OTEL)
if os.environ.get("BYPASS_OTEL").lower() == "true":
    return None, False

# 2. Check OTEL_EXPORTER_OTLP_ENDPOINT (if not set, OTEL remains disabled)
endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
if not endpoint:
    return None, False

# 3. Create Resource with service metadata
resource = Resource.create({
    "service.name": os.environ.get("OTEL_SERVICE_NAME", "ata-analysis"),
    "service.namespace": os.environ.get("OTEL_SERVICE_NAMESPACE", "ata"),
    "service.version": os.environ.get("OTEL_SERVICE_VERSION", "dev"),
    "deployment.environment": os.environ.get("ENVIRONMENT", "local"),
})

# 4. Initialize TracerProvider + OTLPSpanExporter
tracer_provider = TracerProvider(resource=resource)
span_exporter = OTLPSpanExporter(headers=_parse_headers())
tracer_provider.add_span_processor(BatchSpanProcessor(span_exporter))

# 5. Initialize LoggerProvider + OTLPLogExporter
log_provider = LoggerProvider(resource=resource)
log_exporter = OTLPLogExporter(headers=_parse_headers())
log_provider.add_log_record_processor(BatchLogRecordProcessor(log_exporter))

return tracer_provider, True  # enabled
```

**Resource Attributes**:

These are attached to every log record and span:

```python
{
    "service.name": "ata-analysis",           # From OTEL_SERVICE_NAME
    "service.namespace": "ata",               # From OTEL_SERVICE_NAMESPACE
    "service.version": "1.0.0",               # From OTEL_SERVICE_VERSION
    "deployment.environment": "production"    # From ENVIRONMENT
}
```

### 2.3 shared/ATA/observability/performance_profiler.py

**Purpose**: Optional performance metrics collection (timing, memory, DB operations).

**Classes**:

- `PerformanceMetrics` – operation timing, memory, CPU
- `DatabaseMetrics` – query duration, documents scanned, index usage
- `PipelineStageMetrics` – stage throughput, error rates

**Usage**:

```python
from shared.ATA.observability.performance_profiler import get_profiler

profiler = get_profiler()

# Timer context manager
with profiler.timer("vtc_fetch", metadata={"vtc_id": "123"}):
    # ... fetch operation
    pass

# Record database operation
profiler.record_database_operation(
    query_type="find",
    collection="daily_metrics",
    duration_ms=45.2,
    documents_returned=1000,
    index_used=True
)

# Generate report
report = profiler.generate_comprehensive_report()
```

Currently **not integrated with OTEL** but can emit summaries via `log_operation()` calls.

---

## 3. Logging Pipeline

### 3.1 Single Log Entry - Complete Data Flow

**Example**: Processing an app_errors VTC entry

```python
# 1. SETUP: Set VTC context
vtc_entry = {
    "_id": ObjectId("5f5f5f5f5f5f5f5f5f5f5f5f"),
    "compare_date": datetime(2025, 12, 7),
    "base_version": "COESST11AEI_038.030.01.8.2p30s1",
    "compare_version": "COESST11AEI_039.008.00.8.3p6s1",
    "partner": "Xglobal",
    "platform": "rdkv",
}
set_vtc_context(vtc_entry)  # Injects into _shared_vtc_context
```

**Flow**:

```
┌─────────────────────────────────────────────────────────┐
│ Application Code                                        │
│ logger.warning("msg %s", arg, extra={"key": "val"})   │
└─────────────────────────────────────────────────────────┘
                       ↓
┌─────────────────────────────────────────────────────────┐
│ OTELBridgedLogger.warning()                             │
│ 1. Sanitize extra dict (_sanitize_dict)                │
│ 2. Call self._logger.warning(msg, *args, extra=...)    │
│ 3. Call _bridge_to_otel("WARNING", formatted_msg, ...) │
└─────────────────────────────────────────────────────────┘
        ↓                           ↓
    ┌───────────────────┐    ┌──────────────────┐
    │ Powertools Logger │    │ OTEL Bridge      │
    │                   │    │                  │
    │ • Formats JSON    │    │ • Get shared VTC │
    │ • Adds lambda ctx │    │   context        │
    │ • Prints to stdo  │    │ • Sanitize attrs │
    │                   │    │ • Create LogRec  │
    └───────────────────┘    │ • Emit via OTLP  │
            ↓                 └──────────────────┘
    ┌───────────────────┐            ↓
    │ Lambda stdout     │    ┌────────────────────┐
    │ (captured as JSON)│    │ OTLP Log Record    │
    └───────────────────┘    │ ┌────────────────┐ │
            ↓                 │ │ Attributes:    │ │
    ┌───────────────────┐    │ │ - severity     │ │
    │ CloudWatch Logs   │    │ │ - timestamp    │ │
    │ ata-analysis      │    │ │ - service.name │ │
    │ function logs     │    │ │ - run_id       │ │
    └───────────────────┘    │ │ - versions     │ │
                             │ │ - key (from ex)│ │
                             │ └────────────────┘ │
                             └────────────────────┘
                                     ↓
                             ┌────────────────────┐
                             │ OTLPLogExporter    │
                             │ (BatchProcessor)   │
                             └────────────────────┘
                                     ↓
                         HTTP POST to OTLP endpoint
                         (localhost:4318 or AWS)
                                     ↓
                             ┌────────────────────┐
                             │ OTEL Collector     │
                             │ /v1/logs           │
                             └────────────────────┘
                                     ↓
                         ┌─────────────────────────┐
                         │ Processor chain:        │
                         │ • memory_limiter        │
                         │ • batch (30 records)    │
                         │ • attributes            │
                         │ • resourcedetection     │
                         └─────────────────────────┘
                                     ↓
                             ┌────────────────────┐
                             │ Elasticsearch       │
                             │ exporter            │
                             └────────────────────┘
                                     ↓
                    ┌────────────────────────────────┐
                    │ Elasticsearch ata-logs indices │
                    │ (time-series, daily rotation)  │
                    └────────────────────────────────┘
                         ↓                   ↓
                    ┌──────────┐        ┌──────────┐
                    │ Kibana   │        │ Grafana  │
                    │ (browse) │        │ (query)  │
                    └──────────┘        └──────────┘
```

### 3.2 Type Sanitization

**Problem (Before Fix)**:
```python
vtc_entry = {"_id": ObjectId("..."), ...}
set_vtc_context(vtc_entry)
logger.error("Error %s", vtc_id)  # TypeError: 'ObjectId' object is not a mapping
```

**Solution (After Fix)**:
```python
def _sanitize_value(value: Any) -> Any:
    """Convert non-JSON-serializable types."""
    if hasattr(value, '__class__') and value.__class__.__name__ == 'ObjectId':
        return str(value)  # "5f5f5f5f5f5f5f5f5f5f5f5f"
    if hasattr(value, 'isoformat'):
        return value.isoformat()  # "2025-12-07T16:45:11.478Z"
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    if isinstance(value, dict):
        return {k: _sanitize_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item) for item in value]
    return value

# Applied in set_vtc_context:
context = {
    'run_id': _sanitize_value(run_id),  # ObjectId → string
    'compare_date': str(vtc_entry.get('compare_date', 'unknown')),  # datetime → ISO
    ...
}
```

**Coverage**:

- ✅ MongoDB ObjectId
- ✅ Python datetime objects
- ✅ bytes/bytearray
- ✅ Nested dicts (recursive)
- ✅ Lists/tuples/sets
- ✅ Mixed structures

---

## 4. Elasticsearch Integration

### 4.1 Index Strategy

**Log Indices** (from OTEL logs):

```
ata-logs-2025.12.08
ata-logs-2025.12.09
...
```

**Schema Example**:

```json
{
  "@timestamp": "2025-12-08T16:45:11.478Z",
  "message": "Error processing VTC abc123",
  "severity_text": "ERROR",
  "service": {
    "name": "ata-analysis",
    "namespace": "ata",
    "version": "1.0.0"
  },
  "deployment": {
    "environment": "production"
  },
  "run_id": "abc123def456",
  "base_version": "COESST11AEI_038.030.01.8.2p30s1",
  "compare_version": "COESST11AEI_039.008.00.8.3p6s1",
  "compare_date": "2025-12-07",
  "partner": "Xglobal",
  "platform": "rdkv",
  "status": "error",
  "operation": "Error processing VTC",
  "custom_field": "value"
}
```

**Tier1 Fields** (Guaranteed Searchable):

These fields have highest priority for indexing/searching:

```
feature, partner, platform, compare_date, version,
base_version, compare_version, operation, status,
correlation_id, run_id, @timestamp, message, severity_text
```

### 4.2 Mapping Requirements

For fast filtering and aggregation:

```yaml
mappings:
  properties:
    "@timestamp":
      type: date
    
    run_id:
      type: keyword
    
    base_version:
      type: keyword
    
    compare_version:
      type: keyword
    
    compare_date:
      type: date
    
    partner:
      type: keyword
    
    platform:
      type: keyword
    
    feature:
      type: keyword
    
    status:
      type: keyword
    
    message:
      type: text
    
    severity_text:
      type: keyword
    
    # Service metadata
    "service.name":
      type: keyword
    
    "deployment.environment":
      type: keyword
    
    # Custom fields (flexible)
    "*":
      type: keyword  # or text, depending on content
```

### 4.3 Kibana Data Views

**Setup for ata-logs***:

```
Name: ATA Logs
Pattern: ata-logs-*
Time field: @timestamp
```

**Common Searches**:

```
# All errors for a feature
feature: "crashes" AND status: "error"

# Errors during a specific date range
compare_date: "2025-12-07" AND severity_text: "ERROR"

# All entries for a partner
partner: "Xglobal"

# Errors with specific version comparison
base_version: "COESST*" AND compare_version: "COESST*"
```

### 4.4 Grafana Dashboards

**Elasticsearch Datasource Config**:

```yaml
datasource:
  type: elasticsearch
  url: http://elasticsearch:9200
  database: ata-logs-*
  esVersion: 8.0.0
  logLevelField: severity_text
  logMessageField: message
  timeField: @timestamp
```

**Sample Panels**:

1. **Error Rate by Feature**:
   ```
   Query: feature:* | stats count() by feature
   Visualization: Bar chart
   ```

2. **VTC Processing Timeline**:
   ```
   Query: run_id:* AND (operation:*START* OR operation:*SUCCESS* OR operation:*ERROR*)
   Visualization: Timeline
   Time field: @timestamp
   ```

3. **Partner Performance**:
   ```
   Query: status:error | stats count() as error_count by partner
   Visualization: Pie chart
   ```

---

## 5. Logger Improvements (Latest Fix)

### 5.1 Problem Statement (December 2025)

**Bug 1**: Missing `*args` support for printf-style logging

```python
# This failed with: "TypeError: warning() takes from 2 to 3 positional arguments but 4 were given"
logger.warning("[STRATEGY] Detected: %s - %s", run_id, message)
```

**Bug 2**: MongoDB ObjectId not sanitized

```python
# This failed with: "TypeError: 'ObjectId' object is not a mapping"
vtc_entry = {"_id": ObjectId("..."), ...}
set_vtc_context(vtc_entry)
logger.error("Error %s", vtc_id)
```

### 5.2 Solution Implementation

**File**: `src/utils/logger.py`

**Changes**:

1. **Added sanitization helpers** (~50 lines):
   ```python
   def _sanitize_value(value: Any) -> Any:
       """Convert non-JSON-serializable types to strings."""
       
   def _sanitize_dict(d: Optional[Dict[str, Any]]) -> Dict[str, Any]:
       """Sanitize all values in a dict."""
   ```

2. **Updated OTELBridgedLogger methods** (all 4 logging methods):
   ```python
   def info(self, message: str, *args, extra: dict = None, **kwargs):
       safe_extra = _sanitize_dict(extra)
       safe_kwargs = _sanitize_dict(kwargs)
       self._logger.info(message, *args, extra=safe_extra, **safe_kwargs)
       try:
           formatted_msg = message % args if args else message
       except (TypeError, ValueError):
           formatted_msg = message
       self._bridge_to_otel("INFO", formatted_msg, safe_extra or safe_kwargs)
   ```

3. **Updated Mock Logger** (for local development):
   - Added `*args` support
   - Apply sanitization in `_emit`

4. **Updated set_vtc_context()**:
   ```python
   run_id = vtc_entry.get('run_id') or vtc_entry.get('_id', 'unknown')
   context = {
       'run_id': _sanitize_value(run_id),  # ObjectId → string
       'compare_date': str(vtc_entry.get('compare_date', 'unknown')),
       ...
   }
   ```

5. **Updated log_operation()**:
   ```python
   extra["details"] = _sanitize_value(details)
   extra["result"] = _sanitize_value(result)
   # ... sanitize all kwargs
   ```

### 5.3 Verification

All test scenarios pass:

```
✅ Printf-style logging with *args
✅ Extra dict with ObjectId values
✅ Nested dict/list sanitization
✅ DateTime handling
✅ VTC context with ObjectId
✅ Mixed extra + ObjectId
✅ OTEL bridge still active
```

---

## 6. Comcast Observability Ecosystem

### 6.1 Hubble Automation Framework

**What is Hubble?**

Hubble is Comcast's automation framework for managing Elasticsearch clusters through Infrastructure-as-Code (IaC). It:

- Manages cluster indices, mappings, and index lifecycle policies
- Controls access control (users, roles, SSO groups)
- Provisions Kibana spaces and index patterns
- Configures Vector for log shipping

**Structure** (from docs):

```
observability-clients/TEAM/
├── es/indices/               # Index definitions
│   ├── ata-logs.index       # Index template
│   └── ata-logs.component   # Component template (field mappings)
├── es/acl/dedicated/        # Access control
│   ├── ingest-user.user     # Service account for vector
│   └── analyzer-role.role   # Permissions for role
├── es/kibana/ata/           # Kibana spaces & patterns
│   ├── space                # Space config
│   └── index-patterns.objects
└── vector/                  # Log shipping config
    ├── sources.toml         # Input definitions
    ├── transforms.toml      # Processing rules
    └── sinks.toml           # Output to Elasticsearch
```

### 6.2 Vector Integration

**Vector** is Comcast's log shipping agent (similar to Fluentd/Logstash).

**ATA Integration Point**:

Instead of direct CloudWatch → Elasticsearch, Comcast typically uses:

```
Lambda (stdout JSON)
    ↓
CloudWatch Logs
    ↓
Vector agent (ships to Elasticsearch)
    ↓
Elasticsearch ata-logs indices
```

**However**, ATA now uses **OTEL Collector** directly, providing a more modern telemetry path:

```
Lambda (Powertools + OTEL)
    ↓ OTLP
OTEL Collector
    ↓ (with Elasticsearch exporter)
Elasticsearch
```

### 6.3 Comcast Observability Stack Components

**From docs.observability.comcast.net**:

| Component | Purpose | ATA Usage |
|-----------|---------|-----------|
| **Hubble** | IaC management for ES clusters | Optional (manual setup for now) |
| **Vector** | Log shipping | Alternative to OTEL Collector |
| **Elasticsearch** | Log storage | Primary backend ✅ |
| **Kibana** | Log exploration | ✅ Included |
| **Prometheus** | Metrics storage | Optional |
| **Grafana** | Visualization | ✅ Included |

### 6.4 Alignment with Comcast Standards

**ECS (Elastic Common Schema)**:

ATA logs should follow ECS standards for Comcast compatibility:

```json
{
  "@timestamp": "2025-12-08T16:45:11Z",  // ISO 8601
  "ecs": {
    "version": "1.12.0"
  },
  "log": {
    "level": "error",
    "logger": "ata-analysis"
  },
  "service": {
    "name": "ata-analysis",
    "namespace": "ata",
    "version": "1.0.0"
  },
  "deployment": {
    "environment": "production"
  }
}
```

**Tier1 Fields** (Comcast standard for fast querying):

ATA implements these for Comcast compliance:

```
feature, partner, platform, compare_date, version,
base_version, compare_version, operation, status,
correlation_id, run_id
```

---

## 7. Local Development Setup

### 7.1 Quick Start

**Start Observability Stack**:

```bash
cd /path/to/ATA_Workspace

# Load environment
export $(cat .env.local-otel | xargs)

# Start services
docker-compose up -d

# Wait for health checks (30-60 seconds)
docker-compose ps
```

**Verify Services**:

```bash
# Elasticsearch
curl -u elastic:ata-elastic-password http://localhost:9200/_cluster/health

# Kibana
open http://localhost:5601  # elastic / ata-elastic-password

# Grafana
open http://localhost:3000  # admin / ata-grafana-admin

# Prometheus
open http://localhost:9090
```

### 7.2 Running ATA with OTEL

**Configure Environment**:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_SERVICE_NAME=ata-analysis
export OTEL_SERVICE_NAMESPACE=ata-local
export ENVIRONMENT=local-testing
export LOG_LEVEL=DEBUG
```

**Run ATA**:

```bash
python src/app.py <<< '{
  "compare_date": "2025-12-07",
  "feature": "crashes",
  "partner": "cox",
  "platform": "SCXI11BEI",
  "store_results": true
}'
```

**View Logs**:

```bash
# Kibana: Discover tab → ata-logs-* → filter by run_id
# Or query directly:
curl -u elastic:ata-elastic-password 'http://localhost:9200/ata-logs-*/_search?q=status:error'
```

---

## 8. Best Practices

### 8.1 Logging in Coordinators

**Good Pattern**:

```python
# With VTC context (auto-enriched)
with vtc_logging_context(vtc_entry):
    logger.info("Starting feature analysis", extra={"stage": "fetch"})
    # All logs automatically include: run_id, versions, dates, partner, platform
    
    try:
        data = self._fetch_data()
        logger.info("Data fetched", extra={"count": len(data)})
    except Exception as exc:
        logger.error("Fetch failed: %s", str(exc), extra={"error_type": type(exc).__name__})
        raise
    finally:
        # Context automatically cleared on exit
```

**Bad Pattern**:

```python
# Without context
logger.info("Fetching data for run_id=%s" % run_id)  # Hard to search!

# Manual exception handling loses context
try:
    ...
except:
    logger.error("Error")  # No run_id info!

# Passing ObjectId directly
logger.warning("VTC error", extra={"vtc_id": ObjectId("...")})  # Fails!
```

### 8.2 OTEL Tracing Points

**Recommended spans** for future instrumentation:

```python
from shared.ATA.observability.generic_otel_config import get_tracer

tracer = get_tracer(__name__)

# Top-level analysis
with tracer.start_as_current_span("analyze_vtc_entry") as span:
    span.set_attribute("run_id", run_id)
    span.set_attribute("feature", feature)
    
    # Data fetch
    with tracer.start_as_current_span("fetch_daily_metrics") as span:
        span.set_attribute("collection", "daily_metrics")
        span.set_attribute("query_window", window_days)
        # ... fetch logic
    
    # Processing
    with tracer.start_as_current_span("calculate_metrics") as span:
        span.set_attribute("marker_count", len(markers))
        # ... calculation
```

### 8.3 Performance Profiling

**Usage**:

```python
from shared.ATA.observability.performance_profiler import get_profiler

profiler = get_profiler()

with profiler.timer("vtc_processing", metadata={"vtc_id": run_id}):
    # ... processing logic

profiler.record_database_operation(
    query_type="find",
    collection="daily_metrics",
    duration_ms=45.2,
    documents_returned=1000,
    index_used=True
)

# Emit report summary via logging
report = profiler.get_database_statistics()
logger.info("Database performance report", extra=report)
```

### 8.4 Error Handling with Context

**Preserve context on errors**:

```python
try:
    logger.info("Processing started")
    result = do_something()
except Exception as exc:
    logger.error(
        "Processing failed: %s",
        str(exc),
        extra={
            "error_type": type(exc).__name__,
            "traceback": traceback.format_exc()
        },
        exc_info=True  # Includes traceback
    )
    raise
finally:
    # Context auto-clears if using vtc_logging_context()
```

---

## 9. Troubleshooting

### 9.1 "TypeError: 'ObjectId' object is not a mapping"

**Cause**: ObjectId in extra dict or VTC context.

**Solution**: This should be fixed by the latest logger.py changes. If you still see it:

```python
# Verify sanitization is working
from src.utils.logger import _sanitize_value
from bson import ObjectId

oid = ObjectId()
print(_sanitize_value(oid))  # Should print string, not ObjectId
```

### 9.2 Logs Not Appearing in Elasticsearch

**Checklist**:

1. **OTEL Collector is running**:
   ```bash
   docker-compose ps otel-collector  # Should be "Up"
   docker-compose logs otel-collector | grep "Received"
   ```

2. **OTEL_EXPORTER_OTLP_ENDPOINT is set**:
   ```bash
   echo $OTEL_EXPORTER_OTLP_ENDPOINT  # Should be http://localhost:4318
   ```

3. **Elasticsearch is healthy**:
   ```bash
   curl -u elastic:ata-elastic-password http://localhost:9200/_cluster/health
   # Should show "status": "green"
   ```

4. **Data is actually being sent**:
   ```bash
   # Check collector's OTLP endpoint
   curl http://localhost:4318/v1/logs  # Should accept POST
   
   # Check receiver in collector config
   grep -A 5 "otlp:" observability/otel-collector-config.yaml
   ```

5. **Elasticsearch has indices**:
   ```bash
   curl -u elastic:ata-elastic-password http://localhost:9200/_cat/indices | grep ata
   # Should show: ata-logs-2025.12.08, etc.
   ```

### 9.3 "OTEL initialization failed"

**Cause**: `OTEL_EXPORTER_OTLP_ENDPOINT` is set but OTEL packages missing or endpoint unreachable.

**Solution**:

```bash
# Verify packages installed
pip list | grep opentelemetry

# Verify endpoint is reachable
curl http://localhost:4318  # Should respond (even with empty POST)

# Or disable OTEL
export BYPASS_OTEL=true
```

### 9.4 Kibana Can't Find ata-logs Indices

**Solution**:

1. Go to Kibana: http://localhost:5601
2. Stack Management → Data Views
3. Create new data view:
   - Name: ATA Logs
   - Pattern: ata-logs-*
   - Time field: @timestamp
4. Save and try Discover

---

## 10. Future Enhancements

### 10.1 Distributed Tracing

**Current**: Logging only (good for debugging specific errors)

**Future**: Full distributed traces across all ATA components

```python
# Proposed span instrumentation
@profile_operation("vtc_analysis")
def process_vtc_entry(vtc_entry):
    with tracer.start_as_current_span("load_vtc_data"):
        # ...
    
    with tracer.start_as_current_span("run_pipeline"):
        # ...
    
    with tracer.start_as_current_span("store_results"):
        # ...
```

**Benefits**:
- Visualize end-to-end latency in Grafana
- Find bottlenecks across components
- Trace errors through all layers

### 10.2 Metrics Export

**Current**: Performance profiler collects metrics, not exported

**Future**: Emit structured metrics to Prometheus

```python
from opentelemetry import metrics

meter = metrics.get_meter(__name__)
vtc_counter = meter.create_counter(
    "ata.vtc.processed",
    description="VTCs processed",
)
duration_histogram = meter.create_histogram(
    "ata.vtc.duration_ms",
    description="VTC processing duration",
)

# In processing loop
vtc_counter.add(1, {"feature": feature, "status": "success"})
duration_histogram.record(duration_ms, {"feature": feature})
```

### 10.3 Hubble Integration

**Current**: Manual Elasticsearch/Kibana setup

**Future**: Declarative IaC through Hubble

```yaml
# es/indices/ata-logs.index
mappings:
  properties:
    "@timestamp":
      type: date
    run_id:
      type: keyword
    feature:
      type: keyword
    # ... more fields
```

**Benefits**:
- Version-controlled index definitions
- Automated index lifecycle management
- Consistent across Comcast teams

### 10.4 Enhanced Alerting

**Current**: Manual Grafana dashboards

**Future**: Automated alert rules

```yaml
# Proposed alert: high error rate
alert_rule:
  name: ATA_HighErrorRate
  condition: >
    rate(ata.errors[5m]) / rate(ata.total[5m]) > 0.05
  actions:
    - slack_channel: #ata-alerts
    - pagerduty: escalate
```

### 10.5 Custom Business Metrics

**Example**: VTC decision distribution

```python
# Log at end of analysis
log_ata_operation(
    "INFO",
    "VTC analysis complete",
    feature=feature,
    decision="Go",  # or "No Go"
    decision_confidence=0.95,
    processing_time_ms=1234,
    marker_count=50,
)

# Query in Kibana/Grafana
decision: "Go" | stats count() by feature
# Visualize as pie chart by feature
```

---

## Appendix A: Environment Variables

### Required

```bash
OTEL_EXPORTER_OTLP_ENDPOINT    # http://localhost:4318 (local) or AWS endpoint
MONGO_URI                       # mongodb://localhost:27017/local-test
```

### Optional OTEL

```bash
OTEL_SERVICE_NAME              # ata-analysis (default)
OTEL_SERVICE_NAMESPACE         # ata (default)
OTEL_SERVICE_VERSION           # dev (default)
OTEL_EXPORTER_OTLP_HEADERS     # api-key=xxx,other=yyy (comma-separated)
ENVIRONMENT                    # production / local (default: local)
BYPASS_OTEL                    # true (disables OTEL entirely)
```

### Logging

```bash
LOG_LEVEL                      # DEBUG / INFO (default)
LOG_SAMPLE_RATE                # 0.1 (10% sampling, default)
SERVICE_NAME                   # ata-analysis (default)
```

### Lambda-Specific

```bash
AWS_LAMBDA_FUNCTION_NAME       # test-zia-1
AWS_LAMBDA_FUNCTION_VERSION    # $LATEST
AWS_LAMBDA_LOG_GROUP_NAME      # /aws/lambda/test-zia-1
AWS_LAMBDA_REQUEST_ID          # correlation ID
```

---

## Appendix B: Quick Reference

### Logging in Code

```python
from src.utils.logger import logger, log_operation, set_vtc_context, vtc_logging_context

# Method 1: Direct logging (with VTC context)
with vtc_logging_context(vtc_entry):
    logger.info("Processing")  # Auto-enriched

# Method 2: Manual context
set_vtc_context(vtc_entry)
logger.info("Processing")
clear_vtc_context()

# Method 3: Structured operations
log_operation(
    "analyze_vtc",
    details={"vtc_id": "123"},
    status="success",
    duration_ms=1234
)
```

### OTEL in Code

```python
from shared.ATA.observability.generic_otel_config import (
    initialize_generic_otel, get_tracer
)

# Initialize (do once in handler)
initialize_generic_otel()

# Get tracer
tracer = get_tracer("my-module")

# Create spans
with tracer.start_as_current_span("operation_name") as span:
    span.set_attribute("key", "value")
    # ... work
```

### Kibana Queries

```
# All errors
status: "error"

# For a specific feature
feature: "crashes"

# For a specific run
run_id: "abc123def456"

# Time range
@timestamp: ["2025-12-07T00:00:00" TO "2025-12-07T23:59:59"]

# Combined
feature: "crashes" AND partner: "Xglobal" AND status: "error"
```

---

## Appendix C: References

- [OpenTelemetry Python Docs](https://opentelemetry.io/docs/instrumentation/python/)
- [OTLP Specification](https://github.com/open-telemetry/opentelemetry-specification/blob/main/protocol/README.md)
- [Elastic Common Schema (ECS)](https://www.elastic.co/guide/en/ecs/)
- [AWS Lambda Powertools](https://docs.powertools.aws.dev/lambda/python/)
- [Comcast Observability Docs](https://docs.observability.comcast.net/)

---

**Document End**

Last updated: December 8, 2025  
Maintainer: ATA Development Team  
Status: Active - Under Review
