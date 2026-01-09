# How to Verify Logs Are Sent to OTEL/Elasticsearch

## 1. Check Environment Variables (First Step)

```bash
# Check if OTEL is configured in Lambda
aws lambda get-function-configuration --function-name test_zia_1 \
  --query 'Environment.Variables' | grep -i otel
```

**Expected output:**
```json
{
  "OTEL_EXPORTER_OTLP_ENDPOINT": "https://otel-collector.example.com",
  "OTEL_SERVICE_NAME": "ata-app_errors",
  "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Bearer...",
  "OTEL_SERVICE_NAMESPACE": "ata",
  "OTEL_SERVICE_VERSION": "1.0.0"
}
```

**If missing or `BYPASS_OTEL=true`:** Logs will NOT go to OTEL.

---

## 2. Check Initialization Messages in CloudWatch Logs

### ✅ Success Indicators

Look for these log messages in CloudWatch:

```log
[INFO]  OTEL initialization bypassed via BYPASS_OTEL
```
→ **Meaning**: OTEL is disabled intentionally

```log
[INFO]  OTEL exporter configured successfully
       endpoint=https://otel-collector.example.com
       service_name=ata-app_errors
```
→ **Meaning**: OTEL is ENABLED ✅

### ❌ Error Indicators

```log
[ERROR] OTEL initialization failed: missing required packages
```
→ **Problem**: OTEL packages not available in Lambda layer

```log
[ERROR] OTEL initialization failed: connection refused
        endpoint=https://otel-collector.example.com
```
→ **Problem**: Cannot reach OTEL collector endpoint

---

## 3. Check Log Records Have OTEL Context

Look at your actual log output in CloudWatch. If logs are going to OTEL, you should see:

### ✅ Logs WITH OTEL Context
```json
{
  "level": "INFO",
  "message": "Fetching compare penetration component",
  "timestamp": "2025-12-08 20:25:48,441+0000",
  "service": "ata-app_errors",
  "run_id": "rdkv2025-12-02SCXI11BEI...",
  "xray_trace_id": "1-693732d2-400b0e25171e74712cf1f54f",
  "operation": "test_op",
  "details": "{\"key\": \"value\"}"
}
```

**Key indicators that logs are sent to OTEL:**
- ✅ `xray_trace_id` present
- ✅ `run_id` enriched
- ✅ `details` is JSON string (not dict)
- ✅ **NO `Invalid type NoneType` warnings** (after your fix)

### ❌ Logs WITHOUT OTEL Context
```json
{
  "level": "INFO",
  "message": "Fetching compare penetration component"
}
```
→ **Problem**: OTEL is not configured or disabled

---

## 4. Check for Batch Processor Activity Logs

When OTEL is enabled, the BatchLogRecordProcessor will periodically export batches:

```log
[DEBUG] BatchLogRecordProcessor: Exporting batch of 25 log records
[DEBUG] OTLPLogExporter: Sending batch to https://otel-collector.example.com/v1/logs
[DEBUG] OTLPLogExporter: Batch export status: 200 OK
```

→ **Meaning**: Logs are successfully exported to OTEL

---

## 5. Verify in Elasticsearch

### Query 1: Check if logs arrived

```bash
curl -u elastic:password "https://elasticsearch.example.com/_search" \
  -H "Content-Type: application/json" \
  -d '{
    "query": {
      "bool": {
        "must": [
          { "match": { "service.name": "ata-app_errors" } },
          { "range": { "timestamp": { "gte": "2025-12-08T20:00:00Z" } } }
        ]
      }
    },
    "size": 10
  }'
```

### Query 2: Check for specific run_id

```bash
curl -u elastic:password "https://elasticsearch.example.com/_search" \
  -H "Content-Type: application/json" \
  -d '{
    "query": {
      "match": { "run_id": "rdkv2025-12-02SCXI11BEI..." }
    },
    "size": 100
  }'
```

### Query 3: Check for type warnings (BEFORE the fix)

```bash
curl -u elastic:password "https://elasticsearch.example.com/_search" \
  -H "Content-Type: application/json" \
  -d '{
    "query": {
      "match": { "message": "Invalid type" }
    }
  }'
```

**If results empty:** ✅ No type validation warnings (fix working!)

### Query 4: Verify attributes were sanitized

```bash
curl -u elastic:password "https://elasticsearch.example.com/_search" \
  -H "Content-Type: application/json" \
  -d '{
    "query": {
      "bool": {
        "must": [
          { "match": { "service.name": "ata-app_errors" } }
        ]
      }
    },
    "_source": ["run_id", "operation", "details", "sub_type", "tag_type"],
    "size": 5
  }'
```

**Expected output:**
```json
{
  "_source": {
    "run_id": "rdkv2025-12-02...",
    "operation": "Fetching compare penetration component",
    "details": "{\"key\": \"value\"}",  // ← JSON string
    // sub_type and tag_type should NOT appear if they were None
  }
}
```

---

## 6. Local Testing - Enable Debug Logging

To see OTEL activity during local testing:

```bash
# Set debug environment variables
export OTEL_LOG_LEVEL=DEBUG
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_SERVICE_NAME=ata-test-local

# Run your Lambda locally with Python debugging
python3 -c "
import os
os.environ['OTEL_LOG_LEVEL'] = 'DEBUG'

from shared.ATA.observability.generic_otel_config import initialize_generic_otel
tracer_provider, enabled = initialize_generic_otel()
print(f'OTEL enabled: {enabled}')
print(f'Tracer provider: {tracer_provider}')

from src.utils.logger import logger, log_operation

log_operation(
    'Test operation',
    details={'test': 'data'},
    sub_type=None,  # This should be filtered out now
    tag_type=None,  # This should be filtered out now
    run_id='test123'
)
"
```

**Expected output:**
- No `Invalid type` warnings
- Logs appear with sanitized attributes

---

## 7. Lambda Cloudwatch Insights Query

Get a summary of OTEL status for a function:

```
fields @timestamp, @message, service, run_id, operation
| filter ispresent(xray_trace_id)
| stats count() as otel_logs by service
| sort otel_logs descending
```

**Result interpretation:**
- If `count() > 0` → Logs are going to OTEL ✅
- If `count() = 0` → Logs are not being exported ❌

---

## 8. Check Actual Bytes Sent (Network Level)

For Lambda, you can check HTTP/network activity:

```bash
# Check Lambda logs for HTTP export attempts
aws logs filter-log-events \
  --log-group-name /aws/lambda/test_zia_1 \
  --filter-pattern "OTLP" \
  --start-time $(date -d '1 hour ago' +%s)000
```

**Expected output:**
```
OTLPLogExporter: Sending batch to https://otel-collector.example.com/v1/logs
OTLPLogExporter: Successfully exported batch (200 OK)
```

---

## Troubleshooting Checklist

| Check | Command | Expected | If Failed |
|-------|---------|----------|-----------|
| OTEL enabled? | `echo $OTEL_EXPORTER_OTLP_ENDPOINT` | URL present | Set env var in Lambda |
| Initialization OK? | CloudWatch logs | "configured successfully" | Check logs for errors |
| Logs have trace ID? | CloudWatch logs | `xray_trace_id` field | Check OTEL_SERVICE_NAME |
| Elasticsearch has docs? | ES query `service.name:ata-*` | Results > 0 | Check endpoint, auth |
| Type warnings gone? | ES query `Invalid type` | Results = 0 | Verify fix deployed |
| Batch processor active? | CloudWatch logs | "Exporting batch" | Check BatchLogRecordProcessor |

---

## Quick Status Check Script

```bash
#!/bin/bash
# Quick OTEL verification script

echo "=== OTEL Configuration Status ==="

# Check environment
ENDPOINT=${OTEL_EXPORTER_OTLP_ENDPOINT:-"NOT SET"}
SERVICE=${OTEL_SERVICE_NAME:-"NOT SET"}
BYPASS=${BYPASS_OTEL:-"false"}

echo "Endpoint: $ENDPOINT"
echo "Service: $SERVICE"
echo "Bypass: $BYPASS"

if [ "$ENDPOINT" = "NOT SET" ] && [ "$BYPASS" = "false" ]; then
    echo "❌ OTEL is NOT configured"
    exit 1
fi

if [ "$BYPASS" = "true" ]; then
    echo "⚠️  OTEL is BYPASSED"
    exit 0
fi

echo "✅ OTEL is configured and enabled"

# Test connectivity (if endpoint is reachable)
if command -v curl &> /dev/null; then
    echo ""
    echo "Testing endpoint connectivity..."
    HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" \
        -H "Content-Type: application/json" \
        "$ENDPOINT/v1/logs" 2>/dev/null)
    
    if [ "$HTTP_CODE" = "400" ] || [ "$HTTP_CODE" = "401" ] || [ "$HTTP_CODE" = "200" ]; then
        echo "✅ Endpoint is reachable (HTTP $HTTP_CODE)"
    else
        echo "❌ Endpoint returned HTTP $HTTP_CODE"
    fi
fi
```

Run it:
```bash
chmod +x check_otel.sh
./check_otel.sh
```

---

## Summary

**Logs are being sent to OTEL/Elasticsearch if:**

1. ✅ `OTEL_EXPORTER_OTLP_ENDPOINT` is set in Lambda environment
2. ✅ CloudWatch shows "OTEL initialization configured successfully"
3. ✅ Logs contain `xray_trace_id` field
4. ✅ **NO** `Invalid type NoneType/dict` warnings (with your fix)
5. ✅ Elasticsearch contains documents with `service.name: ata-*`
6. ✅ Batch processor logs show "Exporting batch" messages

If any step fails, check the troubleshooting section above.
