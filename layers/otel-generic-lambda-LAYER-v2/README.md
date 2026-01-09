# OTEL Generic Lambda Layer v2

OpenTelemetry Lambda Layer for ATA with improved performance and reliability.

**Now includes**: Lambda Platform Monitor Extension v2.0 for capturing Lambda platform events (timeout, OOM, REPORT metrics, cold starts) with full ATA context correlation.

## What's Included

| Component | Purpose | Directory |
|-----------|---------|-----------|
| **OTEL Python SDK** | Application log/trace export to OTLP | `python/opentelemetry/` |
| **OTEL Lambda Instrumentation** | AWS Lambda auto-instrumentation | `python/opentelemetry_instrumentation_aws_lambda/` |
| **ATA Context Module** | Automatic log enrichment | `python/otel_lambda/ata_context.py` |
| **Platform Monitor Extension** | Lambda platform event capture with ATA context | `extensions/ata-platform-monitor` |

## Changes from v1

| Feature | v1 | v2 |
|---------|-----|-----|
| Log Processor | `SimpleLogRecordProcessor` (sync) | `BatchLogRecordProcessor` (async) |
| Flush | Only metrics | Logs + Traces + Metrics |
| Logging Format | `set_logging_format=True` | `set_logging_format=False` |
| Endpoint Check | Silent failure | Fail-fast with clear error |
| Platform Extension | Basic metrics only | Full ATA context + derived metrics |

## Why These Changes?

### 1. BatchLogRecordProcessor
- **v1**: Synchronous export - each log blocks until HTTP request completes
- **v2**: Async batching - logs buffered and sent in batches
- **Impact**: Significantly reduced latency for log-heavy workloads

### 2. Complete flush()
- **v1**: Only flushed metrics, could lose logs/traces on Lambda freeze
- **v2**: Flushes logs, traces, AND metrics
- **Impact**: Ensures all telemetry is exported before Lambda freezes

### 3. set_logging_format=False
- **v1**: Modified Python logging format, could conflict with Powertools
- **v2**: Doesn't modify format, plays nice with Powertools JSON logging
- **Impact**: Clean log output without duplicate formatting

### 4. Fail-fast Endpoint Check
- **v1**: Silently used localhost:4318 if endpoint not set
- **v2**: Raises clear error if `OTEL_EXPORTER_OTLP_ENDPOINT` not set
- **Impact**: Immediate feedback vs mysterious connection failures

## Build

```bash
./build_layer.sh
```

This creates `otel-generic-lambda-LAYER-v2.zip` ready for upload.

## Upload to AWS

### Option 1: AWS CLI
```bash
aws lambda publish-layer-version \
  --layer-name otel-generic-lambda-LAYER-v2 \
  --description 'OTEL Lambda Layer v2 with Platform Monitor + ATA Context' \
  --zip-file fileb://otel-generic-lambda-LAYER-v2.zip \
  --compatible-runtimes python3.10 python3.11 python3.12
```

### Option 2: AWS Console
1. Go to Lambda > Layers > Create layer
2. Upload `otel-generic-lambda-LAYER-v2.zip`
3. Set compatible runtimes: Python 3.10, 3.11, 3.12

## Required Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `OTEL_LAYER_ENABLED` | **Yes** | Set to `true` to enable OTEL layer |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | **Yes** | OTLP collector URL (e.g., `https://collector:4318`) |
| `OTEL_EXPORTER_OTLP_HEADERS` | No | Auth headers (e.g., `Authorization=Basic xxx`) |
| `OTEL_SERVICE_NAME` | No | Service name (default: `ata-analysis`) |
| `OTEL_SERVICE_NAMESPACE` | No | Service namespace (default: `ata`) |
| `OTEL_EXTENSION_TIMEOUT` | No | Extension HTTP timeout in seconds (default: `5`) |

## Usage in Lambda

```python
# In your Lambda handler (e.g., src/app.py)
from otel_lambda import OTEL_GENERIC_LAMBDA

# Initialize at cold start
otel = OTEL_GENERIC_LAMBDA()
otel.instrument()

def lambda_handler(event, context):
    try:
        # Your code here
        return {"statusCode": 200}
    finally:
        # CRITICAL: Flush before Lambda freezes
        otel.flush()
```

---

## Lambda Platform Monitor Extension v2.0

The layer includes a **Lambda Extension** that captures platform events (timeout, OOM, REPORT metrics, cold starts) with **full ATA context correlation** for Grafana dashboards and alerting.

### How It Works

```
┌─────────────────────────────────────────────────────────────────────┐
│                        LAMBDA ENVIRONMENT                           │
├─────────────────────────────────────────────────────────────────────┤
│                                                                     │
│  ┌─────────────────────┐         ┌─────────────────────┐           │
│  │   YOUR APP (app.py) │         │  EXTENSION (separate │           │
│  │                     │         │  Python process)     │           │
│  │  - Runs your code   │         │                      │           │
│  │  - Writes beacon    │         │  - Listens on :9001  │           │
│  │    to /tmp/         │         │  - Receives platform │           │
│  │                     │         │    events from AWS   │           │
│  └─────────────────────┘         └──────────┬───────────┘           │
│           │                                  │                       │
│           │ writes                           │ reads                 │
│           ▼                                  ▼                       │
│  ┌─────────────────────┐         ┌─────────────────────┐           │
│  │ /tmp/ata_context.json│ ◄──────│  Extension reads    │           │
│  │ {feature, partner,  │         │  ATA context to     │           │
│  │  platform, run_id}  │         │  enrich logs        │           │
│  └─────────────────────┘         └─────────────────────┘           │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
                                        │
                                        │ Platform events
                                        ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    AWS LAMBDA TELEMETRY API                         │
│                                                                     │
│  Sends platform events to extension:                                │
│  - platform.start    → Invocation started                           │
│  - platform.runtimeDone → Your code finished                        │
│  - platform.report   → Duration, memory, billed time                │
│  - platform.fault    → Timeout or OOM error                         │
│  - platform.end      → Invocation complete                          │
└─────────────────────────────────────────────────────────────────────┘
                                        │
                                        │ Extension forwards
                                        ▼
┌─────────────────────────────────────────────────────────────────────┐
│                         OTEL ENDPOINT                               │
│                                                                     │
│  Extension sends enriched logs:                                     │
│  {                                                                  │
│    log_type: "lambda_platform",                                     │
│    feature: "crashes",          ← From beacon file                  │
│    partner: "cox",              ← From beacon file                  │
│    lambda_duration_ms: 1234,    ← From platform.report              │
│    lambda_memory_used_mb: 256,  ← From platform.report              │
│    lambda_timed_out: false      ← From platform.fault               │
│  }                                                                  │
└─────────────────────────────────────────────────────────────────────┘
                                        │
                                        ▼
                                  Elasticsearch
                                        │
                                        ▼
                                     Grafana
```

#### Timeline of a Single Invocation

1. **INIT_START** - Lambda cold starts, extension starts in parallel
2. **Extension registers** with Lambda Runtime API
3. **Extension subscribes** to Telemetry API
4. **Your app runs** - writes `/tmp/ata_context.json` with ATA context
5. **App finishes** - AWS sends `platform.runtimeDone` to extension
6. **AWS sends `platform.report`** with metrics (duration, memory, etc.)
7. **Extension reads beacon** - gets feature, partner, run_id
8. **Extension forwards** enriched log to OTEL endpoint → ES → Grafana

#### Key Benefits

- **No code changes** in your app (except writing the beacon)
- **Captures metrics** your app can't see (billed duration, memory used)
- **Detects timeouts/OOM** even when your code can't report them
- **Correlates with ATA runs** via the beacon file for Grafana dashboards

### Key Features

| Feature | Description |
|---------|-------------|
| **ATA Context Correlation** | Reads `/tmp/ata_context.json` to include `feature`, `partner`, `platform`, `run_id` in platform logs |
| **Timeout Detection** | Accurate `lambda_timed_out` flag based on error message parsing |
| **OOM Detection** | Separate `lambda_oom` flag for out-of-memory crashes |
| **Cost Estimation** | `lambda_estimated_cost_usd` and `lambda_gb_seconds` |
| **Timeout Proximity** | `lambda_timeout_proximity_percent` shows how close to timeout limit |
| **Memory Headroom** | `lambda_memory_headroom_percent` predicts OOM risk |
| **Efficiency Score** | Composite 0-100 score for resource utilization |
| **Cold Start Detection** | `lambda_cold_start` and `lambda_init_duration_ms` |
| **SnapStart Support** | `lambda_snapstart_restore` and `lambda_restore_duration_ms` |
| **OTEL Auth Headers** | Respects `OTEL_EXPORTER_OTLP_HEADERS` for authenticated endpoints |
| **OTEL Gating** | Only runs when `OTEL_LAYER_ENABLED=true` and endpoint is set |

### What It Captures

#### Platform Events

| Event Type | When | Key Fields |
|------------|------|------------|
| `platform.report` | After every invocation | Duration, memory, cost, efficiency |
| `platform.fault` | Timeout, OOM, crashes | `lambda_timed_out`, `lambda_oom`, `lambda_fault_type` |
| `platform.start` | Invocation start | `lambda_version` |
| `platform.end` | Invocation end | - |
| `platform.runtimeDone` | Runtime completion | `lambda_status` |

#### Metrics Available

**Core Metrics:**
- `lambda_duration_ms` - Actual execution time
- `lambda_billed_duration_ms` - Billed duration (rounded)
- `lambda_memory_size_mb` - Allocated memory
- `lambda_max_memory_used_mb` - Peak memory usage
- `lambda_memory_utilization_percent` - Memory usage percentage

**Derived Metrics:**
- `lambda_memory_headroom_mb` - Remaining memory before OOM
- `lambda_memory_headroom_percent` - Memory headroom as percentage
- `lambda_timeout_limit_ms` - Function timeout setting
- `lambda_timeout_headroom_ms` - Time remaining before timeout
- `lambda_timeout_proximity_percent` - How close to timeout (0-100%)
- `lambda_near_timeout` - Boolean, true if >80% of timeout
- `lambda_estimated_cost_usd` - Estimated invocation cost
- `lambda_gb_seconds` - GB-seconds consumed
- `lambda_efficiency_score` - Composite efficiency metric (0-100)

**Cold Start / SnapStart:**
- `lambda_cold_start` - Boolean, true if cold start
- `lambda_init_duration_ms` - Cold start initialization time
- `lambda_snapstart_restore` - Boolean, true if SnapStart restore
- `lambda_restore_duration_ms` - SnapStart restore time

**Fault Classification:**
- `lambda_timed_out` - Boolean, true if timeout
- `lambda_oom` - Boolean, true if out-of-memory
- `lambda_fault_type` - String: `timeout`, `oom`, or `error`
- `error_message` - Full error message
- `error_type` - Error type from Lambda runtime

**ATA Context (from beacon file):**
- `feature` - ATA feature name (e.g., `crashes`, `speed_test`)
- `partner` - Partner name
- `platform` - Platform/device type
- `compare_date` - Analysis date
- `run_id` - Unique run identifier for correlation

**Function Identity:**
- `lambda_function_name` - Function name
- `lambda_function_version` - Function version
- `lambda_region` - AWS region

### ATA Context Beacon

The extension reads ATA context from `/tmp/ata_context.json` written by the Lambda handler at invocation start. This enables **direct filtering by feature/partner** in Grafana without complex joins.

**In `src/app.py`** (already implemented):
```python
# Written at handler start
ata_context_beacon = {
    "feature": feature,
    "partner": event.get('partner'),
    "platform": event.get('platform'),
    "compare_date": event.get('compare_date'),
    "run_id": run_id,
    "request_id": context.aws_request_id,
}
with open('/tmp/ata_context.json', 'w') as f:
    json.dump(ata_context_beacon, f)

# Cleaned up in finally block to prevent warm-start bleed
```

### Example Platform Logs

#### Successful Invocation (platform.report)

```json
{
  "@timestamp": "2025-12-19T10:30:02.500Z",
  "log_type": "lambda_platform",
  "lambda_event_type": "platform.report",
  "lambda_request_id": "abc-123",
  
  "feature": "crashes",
  "partner": "cox",
  "platform": "SCXI11BEI",
  "compare_date": "2025-12-19",
  "run_id": "run-456-xyz",
  
  "lambda_duration_ms": 45000.0,
  "lambda_billed_duration_ms": 45100.0,
  "lambda_memory_size_mb": 10240,
  "lambda_max_memory_used_mb": 2048,
  "lambda_memory_utilization_percent": 20.0,
  "lambda_memory_headroom_percent": 80.0,
  "lambda_timeout_proximity_percent": 15.0,
  "lambda_estimated_cost_usd": 0.0075,
  "lambda_efficiency_score": 60.0,
  "lambda_cold_start": false,
  "event_outcome": "success",
  
  "message": "Lambda [crashes] completed: 45000.00ms, Memory: 2048/10240MB"
}
```

#### Timeout Event (platform.fault)

```json
{
  "@timestamp": "2025-12-19T10:35:00.000Z",
  "log_type": "lambda_platform",
  "lambda_event_type": "platform.fault",
  "lambda_request_id": "def-789",
  
  "feature": "speed_test",
  "partner": "comcast",
  "platform": "XG1v4",
  "run_id": "run-timeout-example",
  
  "lambda_timed_out": true,
  "lambda_oom": false,
  "lambda_fault_type": "timeout",
  "event_outcome": "failure",
  "error_message": "Task timed out after 300.00 seconds",
  "error_type": "Runtime.ExitError",
  
  "message": "Lambda [speed_test] fault: Task timed out after 300.00 seconds"
}
```

#### OOM Event (platform.fault)

```json
{
  "@timestamp": "2025-12-19T10:40:00.000Z",
  "log_type": "lambda_platform",
  "lambda_event_type": "platform.fault",
  "lambda_request_id": "ghi-012",
  
  "feature": "subprocess",
  "partner": "charter",
  "run_id": "run-oom-example",
  
  "lambda_timed_out": false,
  "lambda_oom": true,
  "lambda_fault_type": "oom",
  "event_outcome": "failure",
  "error_message": "Runtime exited with error: signal: killed (SIGKILL)",
  "error_type": "Runtime.ExitError",
  
  "message": "Lambda [subprocess] fault: Runtime exited with error: signal: killed (SIGKILL)"
}
```

### Grafana Queries

```lucene
# All platform logs
log_type:lambda_platform

# Timeouts (all features)
log_type:lambda_platform AND lambda_timed_out:true

# Timeouts for specific feature
log_type:lambda_platform AND lambda_timed_out:true AND feature:crashes

# OOM events
log_type:lambda_platform AND lambda_oom:true

# All faults by type
log_type:lambda_platform AND lambda_fault_type:*

# Near-timeout warnings (>80% of limit)
log_type:lambda_platform AND lambda_near_timeout:true

# High memory pressure (<20% headroom)
log_type:lambda_platform AND lambda_memory_headroom_percent:<20

# Cold starts by feature
log_type:lambda_platform AND lambda_cold_start:true | stats count() by feature

# Cost by feature (aggregate)
log_type:lambda_platform AND lambda_estimated_cost_usd:* | stats sum(lambda_estimated_cost_usd) by feature

# Inefficient invocations
log_type:lambda_platform AND lambda_efficiency_score:<50

# All events for a specific ATA run
log_type:lambda_platform AND run_id:"run-456-xyz"

# Correlate app logs with platform logs
lambda_request_id:"abc-123" AND (log_type:marker_result OR log_type:lambda_platform)

# Timeouts by partner
log_type:lambda_platform AND lambda_timed_out:true | stats count() by partner
```

### Grafana Alert Examples

```yaml
# Timeout Alert
Alert: ATA Lambda Timeout
Query: log_type:lambda_platform AND lambda_timed_out:true
Condition: count() > 0 in last 5m
Labels:
  - feature: {{ feature }}
  - partner: {{ partner }}
Message: "Lambda timeout on {{ feature }} for {{ partner }}"

# Memory Pressure Alert  
Alert: ATA Lambda Memory Pressure
Query: log_type:lambda_platform AND lambda_memory_headroom_percent:<15
Condition: count() > 3 in last 15m
Message: "Low memory headroom on {{ feature }} - OOM risk"

# Near-Timeout Warning
Alert: ATA Lambda Near Timeout
Query: log_type:lambda_platform AND lambda_timeout_proximity_percent:>90
Condition: count() > 0 in last 5m
Message: "{{ feature }} invocation at {{ lambda_timeout_proximity_percent }}% of timeout limit"
```

### Technical Details

**No External Dependencies**: The extension uses only Python standard library (`urllib.request`, `http.server`) because Lambda extensions run in a separate process without access to `/opt/python/` packages.

**OTEL Gating**: Extension only subscribes to telemetry when both `OTEL_LAYER_ENABLED=true` AND `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Otherwise, it enters a passive loop to satisfy the extension lifecycle without producing telemetry.

**Auth Headers**: Respects `OTEL_EXPORTER_OTLP_HEADERS` environment variable (comma-separated `key=value` pairs) for authenticated OTLP endpoints.

**No Log Duplication**: Subscribes only to `platform` events, not `function` logs. Application logs go through the OTEL layer's LoggingHandler.

**No IAM Changes Required**: Uses HTTP to the same OTEL endpoint as your application.

### Performance Impact

| Metric | Impact |
|--------|--------|
| Layer size | +~25KB (extension script) |
| Cold start | +50-100ms (extension initialization) |
| Memory | +30-50MB (extension process) |
| Execution time | Negligible (runs in parallel) |

### Troubleshooting

**Extension Not Starting**

Check CloudWatch Logs for:
```
[Extension] Starting ATA Platform Monitor Extension v2.0
[Extension] Registered with ID: xxxxx
[Extension] Subscribed to platform telemetry successfully
```

If missing, verify:
1. Layer is attached: `aws lambda get-function-configuration --function-name your-function`
2. Extension is executable in zip: `unzip -l otel-generic-lambda-LAYER-v2.zip | grep ata-platform-monitor`
3. Environment variables are set: `OTEL_LAYER_ENABLED=true`, `OTEL_EXPORTER_OTLP_ENDPOINT=...`

**No Platform Logs in Elasticsearch**

Check for:
```
[Extension] OTEL error: 401
[Extension] OTEL error: 403
```

Verify `OTEL_EXPORTER_OTLP_HEADERS` matches what your app uses.

**Missing ATA Context in Platform Logs**

Ensure `src/app.py` writes the context beacon at handler start and cleans it up in `finally` block. Check for:
```
[Context Beacon] Write warning: ...
```

**Extension Disabled Message**

```
[Extension] Skipping telemetry subscription (OTEL_LAYER_ENABLED=false, endpoint_set=false)
```

This is expected when OTEL is disabled. Set environment variables to enable.

---

## ATA Integration

ATA uses this layer via environment variables:

```bash
# Required
OTEL_LAYER_ENABLED=true
OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector:4318

# Optional
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic xxxxx
OTEL_SERVICE_NAME=ata-analysis
ENABLE_MARKER_OTEL_EXPORT=true
```

The layer initialization, flush, and context beacon are handled automatically by `src/app.py`.
