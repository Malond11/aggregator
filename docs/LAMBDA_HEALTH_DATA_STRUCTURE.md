# Lambda Health Data Structure & Elasticsearch Integration

## Overview

The Lambda health monitoring system captures detailed metrics at Lambda invocation completion and sends them to Elasticsearch/Grafana for visualization. This document shows the exact data structure and where it originates.

---

## 1. Data Flow Architecture

```
Lambda Handler (src/app.py)
    ↓
[EXECUTION]
    ↓
Finally Block:
  ├─ Capture duration_ms
  ├─ Add CloudWatch metrics (Invocations, Success, DurationMs, LambdaErrors)
  ├─ Build lambda_health dict
  └─ Log: logger.info("Lambda health summary", extra=lambda_health)
    ↓
Logger Bridge (src/utils/logger.py)
  ├─ Sanitize attributes
  ├─ Add ECS fields
  └─ Bridge to OTEL
    ↓
OTEL Bridge (shared/ATA/observability/generic_otel_config.py)
  ├─ Filter None values
  ├─ Convert dicts → JSON strings
  ├─ Promote dotted keys → labels
  ├─ Attach current span context (trace_id/span_id)
  └─ Emit to OTLP exporter
    ↓
OTEL Collector
  └─ Batch and forward to Elasticsearch
    ↓
Elasticsearch Index: ata-logs
    ↓
Grafana Dashboard: ata-lambda-health
```

---

## 2. Source Code: Lambda Handler

**File:** `src/app.py` (lines 627-727)

### 2.1 Initialization

```python
def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    start_perf = time.perf_counter()  # ← Capture start time
    metrics.add_metric(name="Invocations", unit=MetricUnit.Count, value=1)
    success = False  # ← Track execution status
```

### 2.2 Success/Error Tracking

```python
try:
    app = ATALambdaApplication()
    
    if ('compare_date' in event and 'feature' in event) or ...:
        result = app.process_vtc_ata_analysis(event)
        success = True  # ← Set to True on success
        return result
        
except Exception as e:
    metrics.add_metric(name="LambdaErrors", unit=MetricUnit.Count, value=1)
    log_ata_operation("ERROR", f"Lambda handler error: {str(e)}", ...)
    raise
```

### 2.3 Finally Block - Lambda Health Emission

```python
finally:
    # Calculate duration
    duration_ms = (time.perf_counter() - start_perf) * 1000.0
    
    # Add metrics
    metrics.add_metric(name="DurationMs", unit=MetricUnit.Milliseconds, value=duration_ms)
    if success:
        metrics.add_metric(name="Success", unit=MetricUnit.Count, value=1)

    # Build structured health log
    lambda_health = {
        "event.kind": "event",
        "event.category": ["observability"],
        "event.type": ["health"],
        "lambda.invocation_id": context.aws_request_id or "no-context",
        "lambda.function_name": getattr(context, "function_name", service_name),
        "lambda.memory_size": getattr(context, "memory_limit_in_mb", "unknown"),
        "lambda.remaining_ms": context.get_remaining_time_in_millis() or None,
        "lambda.duration_ms": round(duration_ms, 2),
        "lambda.result": "success" if success else "error",
    }
    if not success:
        lambda_health["lambda.error_type"] = "unknown"
    
    # Emit to logger → OTEL → Elasticsearch
    logger.info("Lambda health summary", extra=lambda_health)
```

---

## 3. Elasticsearch Document Structure

### 3.1 Complete Lambda Health Log Entry

```json
{
  "@timestamp": "2025-12-10T17:58:59.338328000Z",
  "Body": "Lambda health summary",
  "SeverityText": "INFO",
  "SeverityNumber": 9,
  
  "Attributes": {
    // Event classification (ECS standard)
    "event": {
      "kind": "event",
      "category": ["observability"],
      "type": ["health"],
      "dataset": "ata",
      "module": "automated_threshold_analysis"
    },
    
    // Service identification
    "service": {
      "name": "ata-analysis",
      "type": "analysis",
      "version": "1.0.0",
      "namespace": "ata-local",
      "environment": "local-testing"
    },
    
    // Logging level
    "log": {
      "level": "info",
      "logger": "ata-analysis"
    },
    
    // **LAMBDA HEALTH METRICS** (Source: src/app.py finally block)
    "lambda": {
      "invocation_id": "local-req-999",
      "function_name": "ata-local",
      "memory_size": 10240,
      "remaining_ms": 300000,
      "duration_ms": 85767.18,
      "result": "success"
    },
    
    // **PROMOTED LABELS** (Source: generic_otel_config.py)
    // Dotted keys converted to labels for Elasticsearch aggregation
    "labels": {
      "event_kind": "event",
      "event_category": ["observability"],
      "event_type": ["health"],
      "lambda_invocation_id": "local-req-999",
      "lambda_function_name": "ata-local",
      "lambda_memory_size": 10240,
      "lambda_remaining_ms": 300000,
      "lambda_duration_ms": 85767.18,
      "lambda_result": "success",
      "log_level": "info",
      "log_logger": "ata-analysis",
      "service_name": "ata-analysis",
      "service_type": "analysis",
      "service_version": "1.0.0",
      "service_environment": "local-testing"
    },
    
    // OTEL Collector metadata
    "ecs": {
      "version": "8.17"
    },
    
    // Environment and deployment info
    "environment": "local-testing",
    "deployment": {
      "environment": "local-testing"
    }
  },
  
  // Resource information (OTEL SDK)
  "Resource": {
    "service": {
      "name": "ata-analysis",
      "namespace": "ata-local",
      "version": "1.0.0"
    },
    "deployment": {
      "environment": "local-testing"
    },
    "host": {
      "name": "0782dc3b7ec6"
    },
    "os": {
      "type": "linux"
    },
    "telemetry": {
      "sdk": {
        "name": "opentelemetry",
        "language": "python",
        "version": "1.39.0"
      }
    }
  },
  
  // Tracing information (OTEL span context)
  "Scope": {
    "name": "ata-analysis",
    "version": ""
  },
  "TraceFlags": 0
}
```

---

## 4. Related Analysis Output Structure

### 4.1 Analysis Results Summary Log

```json
{
  "@timestamp": "2025-12-10T17:58:59.317091000Z",
  "Body": "Analysis results summary",
  "Attributes": {
    "operation": "Analysis results summary",
    "details": "{\"status\": \"success\", \"total_results\": 212, \"stored_ids\": []}"
  }
}
```

### 4.2 Response Summary Log

```json
{
  "@timestamp": "2025-12-10T17:58:59.318155000Z",
  "Body": "Response summary",
  "Attributes": {
    "operation": "Response summary",
    "details": "{
      \"status\": \"success\",
      \"total_results\": 212,
      \"stored_results\": 0,
      \"store_results\": true,
      \"include_full_results\": false,
      \"schema_version\": \"5.0.0\",
      \"database_queries\": 510,
      \"database_duration_seconds\": 7.851,
      \"schema_validation\": \"all_valid\",
      \"s3_export_status\": \"skipped\",
      \"s3_reason\": \"S3_ATA_BUCKET environment variable not configured\"
    }"
  }
}
```

---

## 5. Actual Results Storage

### 5.1 Results Index

**Index:** `ata-results`
**Document Count:** 11,707 (as of last query)

### 5.2 Results Document Structure

```json
{
  "@timestamp": "2025-12-10T17:58:57.863191",
  
  "feature": "all_issues_error_compare",
  "platform": "rdkv",
  "partner": "Xglobal",
  "run_id": "rdkv2025-12-03XUSPTC11MWRXglobal8.0p39s18.0p44s1DateWise",
  
  "base_version": "8.0p39s1",
  "compare_version": "8.0p44s1",
  "compare_date": "2025-12-03 00:00:00",
  
  "marker_name": "SYST_ERR_AUTH-99002",
  "penetration": "general_population",
  
  "base_device_count": 15,
  "base_device_count_total": 153889,
  "base_percentage": 0.0032,
  
  "compare_device_count": 9,
  "compare_device_count_total": 137333,
  "compare_percentage": 0.0022,
  
  "decision": "Go",
  "impact_score": 0,
  
  "comparison_type": "Date Wise Comparison",
  "release_type": null,
  "algorithm": null,
  "std_dev": null,
  "threshold": null,
  "frequency_diff": null,
  "percentage_diff": null,
  "overall_decision": null
}
```

---

## 6. Elasticsearch Indices Summary

| Index | Documents | Purpose | Query Pattern |
|-------|-----------|---------|---------------|
| `ata-logs` | 469,648 | All logs from Lambda execution | Search by Body, @timestamp, service name |
| `ata-results` | 11,707 | Analysis decision results | Query by feature, marker_name, decision |
| `ata-traces` | 7 | Distributed traces | Used for trace correlation via trace_id |

---

## 7. Key Attribute Mappings

### 7.1 From Lambda Handler → Elasticsearch

| Source (src/app.py) | → | Elasticsearch Field | Purpose |
|---|---|---|---|
| `time.perf_counter()` delta | → | `Attributes.lambda.duration_ms` | Execution time |
| `context.aws_request_id` | → | `Attributes.lambda.invocation_id` | Request tracking |
| `context.function_name` | → | `Attributes.lambda.function_name` | Function identity |
| `context.memory_limit_in_mb` | → | `Attributes.lambda.memory_size` | Resource allocation |
| `context.get_remaining_time_in_millis()` | → | `Attributes.lambda.remaining_ms` | Timeout tracking |
| `success` flag | → | `Attributes.lambda.result` | Status (success/error) |

### 7.2 Dotted Key Promotion (generic_otel_config.py)

```python
# Dotted keys are promoted to labels for Elasticsearch aggregation
if "." in k:
    label_key = k.replace(".", "_")
    labels[f"labels.{label_key}"] = otel_safe_attributes[k]
```

**Examples:**
- `lambda.duration_ms` → `labels.lambda_duration_ms`
- `lambda.invocation_id` → `labels.lambda_invocation_id`
- `event.kind` → `labels.event_kind`

This allows Grafana to aggregate and filter by these labels efficiently.

---

## 8. Grafana Dashboard Queries

### 8.1 Lambda Invocations Panel

```
Query: Body:"Lambda health summary" 
  AND Attributes.service_name.keyword:$service 
  AND Attributes.lambda.function_name.keyword:$lambda_function
Metric: count()
```

### 8.2 Success Count Panel

```
Query: Body:"Lambda health summary" 
  AND Attributes.service_name.keyword:$service 
  AND Attributes.lambda.result.keyword:success
Metric: count()
```

### 8.3 Avg Duration Panel

```
Query: Body:"Lambda health summary" 
  AND Attributes.service_name.keyword:$service
Metric: avg(Attributes.lambda.duration_ms)
```

### 8.4 Duration Trend

```
Query: Body:"Lambda health summary"
Aggregation: date_histogram(@timestamp, 1m)
Metric: avg(Attributes.lambda.duration_ms)
```

---

## 9. Complete Execution Timeline

```
T+0ms:    Lambda handler starts
          ├─ start_perf = time.perf_counter()
          ├─ success = False
          └─ Log: "Lambda handler started"

T+50000ms: Process VTC analysis
          ├─ ATAMainService.run_production_ata_analysis()
          ├─ VTC entries processed
          ├─ Results calculated
          └─ Log: "Response summary" + details

T+85000ms: Finally block executes
          ├─ duration_ms = 85000.0
          ├─ Add CloudWatch metrics
          ├─ Build lambda_health dict
          └─ Log: "Lambda health summary" + lambda_health ← PERSISTED TO ES

T+85100ms: Logger bridge
          ├─ Sanitize attributes
          ├─ Add ECS fields
          ├─ Bridge to OTEL

T+85200ms: OTEL configuration
          ├─ Filter None values
          ├─ Promote dotted keys → labels
          ├─ Attach span context
          └─ Emit OTLP LogRecord

T+85300ms: OTLP Exporter
          ├─ Batch logs
          ├─ Send to OTEL Collector
          └─ Forward to Elasticsearch

T+85400ms: Elasticsearch ingestion
          └─ Document indexed in ata-logs

T+85500ms: Available in Grafana
          └─ Dashboard queries can fetch the data
```

---

## 10. Data Retention & Querying

### 10.1 Recent Logs (Last Hour)

```
Query: Body:"Lambda health summary" 
  AND @timestamp:["now-1h" TO "now"]
Count: 3,064 documents
```

### 10.2 Error Cases

```
Query: Body:"Lambda health summary" 
  AND Attributes.lambda.result.keyword:error
Count: 0 (currently no errors in sample)
```

### 10.3 Memory Utilization Analysis

```
Query: Body:"Lambda health summary"
Aggregation: terms(Attributes.lambda.memory_size)
```

---

## 11. Summary: Where Data Comes From

| Data Point | Source File | Source Line | Elasticsearch Path |
|---|---|---|---|
| Duration | `src/app.py` | Line 700 | `Attributes.lambda.duration_ms` |
| Invocation ID | `src/app.py` | Line 706 | `Attributes.lambda.invocation_id` |
| Function Name | `src/app.py` | Line 707 | `Attributes.lambda.function_name` |
| Memory Size | `src/app.py` | Line 708 | `Attributes.lambda.memory_size` |
| Remaining Time | `src/app.py` | Line 709 | `Attributes.lambda.remaining_ms` |
| Result | `src/app.py` | Line 710 | `Attributes.lambda.result` |
| Error Type | `src/app.py` | Line 712 | `Attributes.lambda.error_type` |
| Span Context | `generic_otel_config.py` | Line 207-217 | `TraceId`, `SpanId`, `TraceFlags` |
| ECS Fields | `src/utils/logger.py` | Line 102-140 | `Attributes.ecs.*` |
| Label Promotion | `generic_otel_config.py` | Line 206-211 | `Attributes.labels.*` |

---

## 12. Integration Points

```
┌─────────────────────────────────────────────────────────┐
│  Lambda Handler (src/app.py)                            │
│  ├─ Capture: duration_ms, invocation_id, memory_size    │
│  └─ Log: logger.info("Lambda health summary", ...)      │
└──────────────────┬──────────────────────────────────────┘
                   │
┌──────────────────▼──────────────────────────────────────┐
│  Logger Bridge (src/utils/logger.py)                    │
│  ├─ Sanitize attributes (filter None, JSON strings)     │
│  └─ Bridge to OTEL                                      │
└──────────────────┬──────────────────────────────────────┘
                   │
┌──────────────────▼──────────────────────────────────────┐
│  OTEL Configuration (generic_otel_config.py)            │
│  ├─ Type validation (OTEL-safe types only)              │
│  ├─ Label promotion (dotted keys → labels)              │
│  ├─ Span context attachment (trace_id/span_id)          │
│  └─ Emit OTLP LogRecord                                 │
└──────────────────┬──────────────────────────────────────┘
                   │
┌──────────────────▼──────────────────────────────────────┐
│  OTEL Collector (observability/otel-collector-config)   │
│  ├─ Batch processor (5-second intervals)                │
│  └─ Forward to Elasticsearch                            │
└──────────────────┬──────────────────────────────────────┘
                   │
┌──────────────────▼──────────────────────────────────────┐
│  Elasticsearch (ata-logs index)                         │
│  └─ 469,648 documents indexed                           │
└──────────────────┬──────────────────────────────────────┘
                   │
┌──────────────────▼──────────────────────────────────────┐
│  Grafana Dashboard (ata-lambda-health.json)             │
│  ├─ Lambda Invocations (stat)                           │
│  ├─ Success Count (stat)                                │
│  ├─ Avg Duration (stat)                                 │
│  ├─ Duration Trend (timeseries)                         │
│  └─ Recent Health Logs (logs panel)                     │
└─────────────────────────────────────────────────────────┘
```

---

## 13. Debugging Checklist

- [x] Data captured at Lambda handler finally block
- [x] Attributes logged via logger.info() with extra dict
- [x] Logger sanitizes and bridges to OTEL
- [x] OTEL validates attribute types (filters None, converts dict→JSON)
- [x] Labels promoted for Elasticsearch aggregation
- [x] Span context attached for distributed tracing
- [x] OTLP exporter batches and sends to collector
- [x] Elasticsearch indexes in ata-logs
- [x] Grafana queries and visualizes from ata-logs
- [x] All 3,064 Lambda health summaries present in last hour
