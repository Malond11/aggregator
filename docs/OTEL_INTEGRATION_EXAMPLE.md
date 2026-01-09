# How to Use OTEL Status Checker in Your Lambda

## Quick Start - Add to src/app.py

```python
# At the top of your Lambda handler
from shared.ATA.observability.otel_status_checker import (
    log_otel_status, 
    verify_otel_delivery,
    check_attribute_types
)

def lambda_handler(event, context):
    # 1. Log OTEL status on first invocation (cold start)
    if context.invoked_function_arn and 'LAMBDA_INIT' not in os.environ:
        os.environ['LAMBDA_INIT'] = 'true'
        log_otel_status()  # This prints human-readable status
    
    # 2. Your normal processing
    try:
        result = run_analysis(event)
        
        # 3. Verify OTEL can export logs
        verify_otel_delivery()
        
        return result
        
    except Exception as e:
        verify_otel_delivery()  # Still verify even on error
        raise
```

**Output in CloudWatch:**
```
=======================================================================
OTEL CONFIGURATION STATUS
=======================================================================
✅ OTEL is ENABLED and configured
   Endpoint: https://otel-collector.us-east-1.example.com
   Service: ata-app_errors
   → Logs will be sent to Elasticsearch
=======================================================================

...processing logs...

=======================================================================
OTEL DELIVERY VERIFICATION
=======================================================================
✅ OTEL logs are ENABLED
✅ Log provider is READY
   → Logs should be exported on function exit
   → Check Elasticsearch in 30-60 seconds
=======================================================================
```

---

## Before Logging - Validate Attributes

```python
from shared.ATA.observability.otel_status_checker import check_attribute_types

# Validate attributes before logging them
my_attrs = {
    "run_id": "run123",
    "sub_type": None,      # ❌ Invalid
    "tag_type": None,      # ❌ Invalid  
    "details": {"key": "value"},  # ❌ Should be JSON
    "filters": ["I1", "I2"],  # ✅ Valid
}

check_attribute_types(my_attrs)

# Output:
# Total attributes: 5
# Valid: 2 ✅
# Invalid: 3 ❌
#
# Invalid attributes:
#   - sub_type: NoneType (None values not allowed in OTEL)
#   - tag_type: NoneType (None values not allowed in OTEL)
#   - details: dict (Dict should be converted to JSON string)
```

---

## Full Example: Add to ATAMainService

```python
# In shared/ATA/ata_main_service.py
from shared.ATA.observability.otel_status_checker import (
    log_otel_status, 
    verify_otel_delivery
)

class ATAMainService:
    def run_production_ata_analysis(self, event, context=None):
        """Main service with OTEL verification"""
        
        # Log OTEL status once per cold start
        if not hasattr(self, '_otel_status_logged'):
            log_otel_status()
            self._otel_status_logged = True
        
        try:
            # Your normal analysis code
            result = self.analyze(event)
            return result
            
        finally:
            # ALWAYS verify OTEL can export before returning
            # This ensures logs are exported on Lambda exit
            verify_otel_delivery()
```

---

## Real Example: Check if Logs Arrived

After running a Lambda with OTEL enabled, check Elasticsearch for logs:

### 1. Wait 30-60 seconds for batch export

```bash
# Batch processor exports every 5 seconds, but network delay adds up
sleep 45
```

### 2. Query Elasticsearch for your logs

```bash
curl -s -u elastic:password "https://elasticsearch.example.com/_search" \
  -H "Content-Type: application/json" \
  -d '{
    "query": {
      "bool": {
        "must": [
          { "match": { "service.name": "ata-app_errors" } },
          { "range": { "@timestamp": { "gte": "now-5m" } } }
        ]
      }
    },
    "sort": [{ "@timestamp": { "order": "desc" } }],
    "size": 20,
    "_source": ["@timestamp", "message", "run_id", "operation"]
  }' | jq '.hits.hits[] | ._source'
```

**Expected output:**
```json
{
  "@timestamp": "2025-12-08T21:30:45.123Z",
  "message": "OTEL_STATUS_CHECK",
  "run_id": "rdkv2025-12-02SCXI11BEI...",
  "operation": "OTEL_STATUS_CHECK"
}
{
  "@timestamp": "2025-12-08T21:30:45.456Z",
  "message": "Processing VTC entry",
  "run_id": "rdkv2025-12-02SCXI11BEI...",
  "operation": "Fetching compare penetration component"
}
```

---

## Troubleshooting Based on OTEL Status Output

### Scenario 1: "OTEL is NOT CONFIGURED"

```
❌ OTEL is NOT CONFIGURED
   → OTEL_EXPORTER_OTLP_ENDPOINT is missing
   → Logs will only go to CloudWatch
```

**Fix:**
```bash
# In Lambda console, set environment variable
OTEL_EXPORTER_OTLP_ENDPOINT = https://otel-collector.example.com
OTEL_SERVICE_NAME = ata-${feature_name}
```

### Scenario 2: "OTEL is BYPASSED"

```
⚠️  OTEL is BYPASSED (BYPASS_OTEL=true)
   → Logs will NOT be sent to Elasticsearch
```

**Fix:**
```bash
# Remove BYPASS_OTEL environment variable or set to 'false'
BYPASS_OTEL = false
```

### Scenario 3: "Log provider is NOT ready"

```
⚠️  OTEL logs are DISABLED
   → Check OTEL_EXPORTER_OTLP_ENDPOINT and BYPASS_OTEL
```

**Debug:**
```bash
# Check CloudWatch for OTEL initialization errors
aws logs tail /aws/lambda/test_zia_1 --follow | grep -i "OTEL"
```

### Scenario 4: "OTEL is ENABLED" but logs don't appear in Elasticsearch

**Possible causes:**

1. **Logs not exported yet** → Wait 60 seconds, batch processor exports periodically
2. **Wrong service name** → Check `OTEL_SERVICE_NAME` matches what you're searching for
3. **Authentication fails** → Check `OTEL_EXPORTER_OTLP_HEADERS` has valid credentials
4. **Invalid types still being sent** → Check CloudWatch for `Invalid type` warnings

**Debug commands:**

```bash
# 1. Check OTEL initialization in CloudWatch
aws logs filter-log-events \
  --log-group-name /aws/lambda/test_zia_1 \
  --filter-pattern "OTEL_STATUS_CHECK" \
  --query 'events[0].message' | jq .

# 2. Check for type warnings
aws logs filter-log-events \
  --log-group-name /aws/lambda/test_zia_1 \
  --filter-pattern "Invalid type" \
  --query 'events[] | length'

# 3. Check batch export logs
aws logs filter-log-events \
  --log-group-name /aws/lambda/test_zia_1 \
  --filter-pattern "Batch" \
  --query 'events[] | .[message]'
```

---

## Monitor OTEL Health in CloudWatch Insights

```
fields @timestamp, @message, service, operation, run_id
| filter ispresent(service)
| stats count() as total_logs, 
         count(operation) as with_operation,
         count(run_id) as with_run_id
         by service
| sort total_logs desc
```

**Interpretation:**
- `total_logs` = Total logs sent to CloudWatch
- `with_operation` = Logs that have operation context (should be close to total)
- `with_run_id` = Logs that have run_id context (indicates OTEL export attempted)

---

## Verify No Type Errors (After Fix)

```bash
# Should return 0 results (no warnings)
aws logs filter-log-events \
  --log-group-name /aws/lambda/test_zia_1 \
  --filter-pattern "Invalid type" \
  --query 'events | length'
```

**Expected output:**
```
0
```

If you see non-zero, the fix may not be deployed or logs are still using old code.

---

## Summary: How to Know Logs Are in Elasticsearch

| Check | Command | Success Indicator |
|-------|---------|-------------------|
| OTEL enabled? | `log_otel_status()` | "✅ OTEL is ENABLED" |
| Provider ready? | `verify_otel_delivery()` | "✅ Log provider is READY" |
| Logs in ES? | ES query service.name | Documents > 0 |
| No type errors? | CloudWatch "Invalid type" | Results = 0 |
| Correct service name? | ES query aggregation | Service matches Lambda |
| Recent logs? | ES query @timestamp | Within last 5 minutes |

All green? → **Logs are successfully exported to Elasticsearch** ✅
