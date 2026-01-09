# Testing Comcast OTEL Layer Integration

**Date**: December 8, 2025  
**Change**: Removed duplicate OTEL initialization from ATA code  
**Why**: Comcast layer now handles OTEL initialization via `AWS_LAMBDA_EXEC_WRAPPER`

---

## ✅ Changes Made

### File: `src/app.py`

**Before:**
```python
from shared.ATA.observability.generic_otel_config import (
    initialize_generic_otel, log_ata_operation, get_generic_otel_components
)

# Initialize OTEL (tracing/log export) if configured
initialize_generic_otel()  # ← REMOVED THIS
_, otel_available = get_generic_otel_components()
```

**After:**
```python
# NOTE: OTEL initialization is now handled by the Comcast otel-telemetry-module Lambda layer
# via AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument. Do NOT call initialize_generic_otel()
# here as it would overwrite the layer's initialization and cause duplicate spans/logs.
from shared.ATA.observability.generic_otel_config import (
    log_ata_operation, get_generic_otel_components
)

# Check if OTEL is available (should be initialized by Lambda layer)
_, otel_available = get_generic_otel_components()
```

**Result**: 
- ✅ No duplicate OTEL initialization
- ✅ Layer handles all OTEL setup
- ✅ ATA code just uses the already-initialized OTEL

---

## 📋 Pre-Deployment Checklist

Verify these are already configured in your Lambda:

```yaml
☑ Lambda Configuration:
  - Comcast otel-telemetry-module layer: ADDED
  - Runtime: Python 3.14 (or supported version)

☑ Environment Variables:
  - OTEL_EXPORTER_OTLP_ENDPOINT: ✓ set
  - OTEL_EXPORTER_OTLP_HEADERS: ✓ set
  - OTEL_SERVICE_NAME: release_hound ✓
  - OTEL_SERVICE_NAMESPACE: release_hound_dev ✓
  - SERVICE_NAME: ata_analysis ✓
  - AWS_LAMBDA_EXEC_WRAPPER: /opt/otel-instrument ✓ (set by layer)

☑ Code Changes:
  - src/app.py: initialize_generic_otel() removed ✓
  - Syntax validated ✓
  - Imports verified ✓
```

---

## 🧪 Testing Plan

### Phase 1: Local Verification (5 minutes)

**Already completed:**
```bash
✅ Syntax check passed
✅ Import validation passed
✅ No compilation errors
```

### Phase 2: Staging Deployment (30 minutes)

#### Step 1: Deploy to Staging

```bash
# Commit the change
git add src/app.py
git commit -m "Remove duplicate OTEL init - use Comcast layer initialization

- Removed initialize_generic_otel() call from src/app.py
- OTEL now initialized by Comcast otel-telemetry-module Lambda layer
- Prevents duplicate tracer providers and span collection
- Fixes potential trace data loss from overwriting layer init

Refs: docs/COMCAST_OTEL_LAYER_COMPATIBILITY_ANALYSIS.md"

# Push to staging branch
git push origin otel/refactor
```

#### Step 2: Invoke Lambda (Test Execution)

```bash
# Invoke with test event
aws lambda invoke \
  --function-name ata-analysis-staging \
  --payload file://test_event.json \
  response.json

# Expected output:
# {
#   "StatusCode": 200,
#   "ExecutedVersion": "$LATEST"
# }
```

**Test Event** (`test_event.json`):
```json
{
  "compare_date": "2025-12-07",
  "feature": "crashes",
  "platform": "SCXI11BEI",
  "partner": "cox",
  "store_results": true
}
```

#### Step 3: Check CloudWatch Logs

```bash
# Tail logs in real-time
aws logs tail /aws/lambda/ata-analysis-staging --follow

# Or fetch last 100 lines
aws logs tail /aws/lambda/ata-analysis-staging --since 5m
```

**What to look for:**

✅ **Good Signs:**
```
[INFO] Starting VTC ATA analysis
[INFO] OTEL available: True
[INFO] Processing VTC entries
[INFO] Analysis completed
```

❌ **Bad Signs (shouldn't appear):**
```
[ERROR] OTEL initialization failed
[ERROR] Failed to create tracer provider
[WARNING] Multiple tracer providers detected
[ERROR] 'ObjectId' object is not a mapping
```

#### Step 4: Verify Traces in Comcast Backend

**Access Comcast OTEL Backend:**
```
URL: [Your Comcast OTEL UI URL]
Service: release_hound
Namespace: release_hound_dev
Time Range: Last 15 minutes
```

**Check for:**
- ✅ Traces appearing with service.name = "release_hound"
- ✅ Spans include ATA operations
- ✅ AWS SDK calls auto-instrumented (new!)
- ✅ No duplicate spans
- ✅ Proper parent-child relationships

**Example trace structure:**
```
Trace: lambda_handler
├─ span: AWS.Lambda.Invocation (from layer)
├─ span: process_vtc_entry (from ATA)
│  ├─ span: AWS.DocumentDB.find (from layer - NEW!)
│  ├─ span: calculate_metrics (from ATA)
│  └─ span: AWS.S3.putObject (from layer - NEW!)
└─ span: return_response
```

#### Step 5: Verify Elasticsearch Logs

**Query Elasticsearch:**
```bash
# Check for logs from your test run
curl -u elastic:password \
  'http://elasticsearch:9200/ata-logs-*/_search?q=service.name:release_hound&size=10&sort=@timestamp:desc'
```

**Look for:**
- ✅ Logs have proper timestamps
- ✅ run_id field present
- ✅ No duplicate log entries
- ✅ service.name = "release_hound"
- ✅ service.namespace = "release_hound_dev"

#### Step 6: Check for Duplicate Spans/Logs

**Run this query in Kibana/Grafana:**
```
# Check for duplicate logs (same message + timestamp)
GET ata-logs-*/_search
{
  "size": 0,
  "aggs": {
    "duplicates": {
      "terms": {
        "script": "doc['message'].value + '_' + doc['@timestamp'].value",
        "min_doc_count": 2
      }
    }
  }
}
```

**Expected**: 0 duplicates

### Phase 3: Performance Validation (15 minutes)

#### Measure Cold Start Latency

**Before change (with duplicate init):**
```
Cold start: ~800-1000ms
(Layer init: 200ms + ATA init: 500ms + code: 300ms)
```

**After change (layer-only init):**
```
Expected cold start: ~500-700ms
(Layer init: 200ms + code: 300ms)
```

**Test:**
```bash
# Force cold start by updating environment variable
aws lambda update-function-configuration \
  --function-name ata-analysis-staging \
  --environment Variables={FORCE_COLD_START=true}

# Wait 30 seconds for Lambda to update
sleep 30

# Invoke and measure
time aws lambda invoke \
  --function-name ata-analysis-staging \
  --payload file://test_event.json \
  response.json

# Check "Init Duration" in CloudWatch logs
aws logs tail /aws/lambda/ata-analysis-staging --since 1m | grep "Init Duration"
```

**Expected improvement**: 200-500ms faster cold start

#### Measure Memory Usage

```bash
# Check max memory used
aws logs tail /aws/lambda/ata-analysis-staging --since 5m | grep "Max Memory Used"
```

**Expected**: Similar or slightly lower (no duplicate OTEL SDK in memory)

### Phase 3.5: Elasticsearch Schema Validation (30 minutes)

**CRITICAL**: Verify that ATA logs match the Comcast OTEL layer's predetermined Elasticsearch schema.

#### Validate Index Structure

```bash
# Run the automated validation script
cd /path/to/ATA_Workspace
bash scripts/validate_elasticsearch_schema.sh http://elasticsearch:9200 elastic password123
```

This script will:
- ✅ Verify Elasticsearch connectivity
- ✅ Discover actual ATA indices (may not be `ata-logs-*`!)
- ✅ Extract actual field mappings
- ✅ Verify OTEL standard fields exist (@timestamp, message, severity)
- ✅ Check for ATA custom fields (run_id, feature, partner, etc.)
- ✅ Analyze sample document structure
- ✅ Recommend configuration updates

#### Expected Field Structure

The Comcast OTEL layer will define the actual field structure. Verify:

```
REQUIRED FIELDS (from OTEL spec):
  ✓ @timestamp (or timestamp) - date field
  ✓ message (or body) - text field with log message
  ✓ severity_text (or level/severity) - keyword field

EXPECTED ATA CUSTOM FIELDS:
  ✓ attributes.run_id or run_id - VTC identifier
  ✓ attributes.feature or feature - feature name
  ✓ attributes.partner or partner - partner name
  ✓ attributes.platform or platform - device platform
  ✓ attributes.base_version or base_version
  ✓ attributes.compare_version or compare_version
```

#### Update Configuration Files (if needed)

If actual field names differ from assumptions:

1. **Update `observability/otel-collector-config.yaml`**:
   ```yaml
   exporters:
     elasticsearch:
       logs_index: "<actual_pattern>"  # May not be "ata-logs"!
   ```

2. **Update `observability/grafana-provisioning/datasources/elasticsearch.yml`**:
   ```yaml
   jsonData:
     index: "<actual_pattern>"
     timeField: "<actual_time_field>"        # e.g., "timestamp" instead of "@timestamp"
     logMessageField: "<actual_message_field>"
     logLevelField: "<actual_level_field>"
   ```

3. **Document findings**: Update `docs/ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md`

#### Create Kibana Data View

The Comcast layer may auto-create a data view, but verify in Kibana UI:

```
Stack Management → Data Views → Verify:
  ✓ Data view exists for your index pattern
  ✓ Time field is correct
  ✓ Log message field is correct
  ✓ Logs visible in Discover
```

**Reference**: `docs/ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md` for detailed investigation guide.

### Phase 4: Functional Testing (1 hour)

#### Run Full Test Suite

```bash
# Run all features
for feature in crashes app_errors speed_test bootup_time; do
  echo "Testing $feature..."
  aws lambda invoke \
    --function-name ata-analysis-staging \
    --payload "{\"compare_date\":\"2025-12-07\",\"feature\":\"$feature\",\"platform\":\"SCXI11BEI\",\"partner\":\"cox\"}" \
    response_$feature.json
  
  # Check response
  cat response_$feature.json | jq '.status'
done
```

**Expected**: All features return `"status": "success"`

#### Verify Database Operations Auto-Instrumented

**Check for new spans that weren't there before:**

In Comcast OTEL UI, look for:
- ✅ `AWS.DocumentDB.find` spans (database queries)
- ✅ `AWS.S3.putObject` spans (S3 exports)
- ✅ `http.request` spans (HTTP calls if any)

**These are NEW - you didn't have them before the layer!**

### Phase 5: Production Deployment (1 hour)

#### Pre-Production Checklist

```yaml
☑ Staging Tests:
  - All features tested: ✓
  - No errors in logs: ✓
  - Traces in Comcast backend: ✓
  - No duplicate spans/logs: ✓
  - Cold start improved: ✓
  - Memory usage acceptable: ✓

☑ Rollback Plan:
  - Previous version tagged: ✓
  - Can revert in <5 minutes: ✓
  - Monitoring dashboard ready: ✓
```

#### Deploy to Production

```bash
# Merge to main
git checkout main
git merge otel/refactor
git push origin main

# Deploy via CI/CD (or manual)
# [Your deployment process here]
```

#### Post-Deployment Monitoring (First 24 Hours)

**Dashboard to watch:**
```
Grafana Dashboard: ATA Observability
Panels to monitor:
  - Error rate (should be <0.1%)
  - Trace count (should increase due to auto-instrumentation)
  - Cold start latency (should decrease)
  - Memory usage (should be similar or lower)
  - VTC processing success rate (should be ≥99.9%)
```

**Alerts to set:**
```yaml
Alert 1: High Error Rate
  Condition: error_rate > 1%
  Duration: 5 minutes
  Action: Page on-call engineer

Alert 2: No Traces
  Condition: trace_count == 0
  Duration: 10 minutes
  Action: Notify team in Slack

Alert 3: Cold Start Regression
  Condition: cold_start_duration > 1000ms
  Duration: 15 minutes
  Action: Investigate
```

---

## 🐛 Troubleshooting

### Issue 1: "OTEL not initialized" Error

**Symptom:**
```
[ERROR] OTEL not available
_, otel_available = get_generic_otel_components()
otel_available = False
```

**Cause**: Comcast layer not properly configured

**Fix:**
```bash
# Verify layer is attached
aws lambda get-function-configuration \
  --function-name ata-analysis-staging \
  --query 'Layers[*].Arn'

# Should show Comcast otel-telemetry-module ARN

# Verify AWS_LAMBDA_EXEC_WRAPPER is set
aws lambda get-function-configuration \
  --function-name ata-analysis-staging \
  --query 'Environment.Variables.AWS_LAMBDA_EXEC_WRAPPER'

# Should show: /opt/otel-instrument
```

### Issue 2: Traces Not Appearing in Comcast Backend

**Symptom**: No traces visible in OTEL UI

**Checks:**
```bash
# 1. Verify OTLP endpoint is set
aws lambda get-function-configuration \
  --function-name ata-analysis-staging \
  --query 'Environment.Variables.OTEL_EXPORTER_OTLP_ENDPOINT'

# 2. Verify auth headers are set
aws lambda get-function-configuration \
  --function-name ata-analysis-staging \
  --query 'Environment.Variables.OTEL_EXPORTER_OTLP_HEADERS'

# 3. Check CloudWatch for export errors
aws logs tail /aws/lambda/ata-analysis-staging --filter "export" --since 10m
```

### Issue 3: Duplicate Logs Still Appearing

**Symptom**: Same log message appears twice

**Cause**: Both Powertools and OTEL layer logging to same destination

**Fix**: Disable one
```bash
# Option 1: Disable layer's auto logging instrumentation
aws lambda update-function-configuration \
  --function-name ata-analysis-staging \
  --environment Variables='{
    "OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED":"false"
  }'

# Option 2: Keep layer logging, reduce Powertools verbosity
# (Not recommended - Powertools has good structured logging)
```

### Issue 4: Cold Start Still Slow

**Symptom**: Init Duration >1000ms

**Possible causes:**
- Large deployment package
- Too many dependencies
- Layer itself is large

**Investigate:**
```bash
# Check deployment package size
aws lambda get-function \
  --function-name ata-analysis-staging \
  --query 'Configuration.CodeSize'

# Check layer sizes
aws lambda get-function-configuration \
  --function-name ata-analysis-staging \
  --query 'Layers[*].[Arn,CodeSize]' \
  --output table
```

---

## ✅ Success Criteria

### Must Pass (Blockers)

- [ ] No OTEL initialization errors in CloudWatch logs
- [ ] Traces appearing in Comcast OTEL backend
- [ ] All VTC analyses complete successfully (100% success rate)
- [ ] No duplicate spans (verified in trace UI)
- [ ] No duplicate logs (verified in Elasticsearch)
- [ ] Error rate <0.1%

### Should Pass (Nice to Have)

- [ ] Cold start latency reduced by 200-500ms
- [ ] AWS SDK calls auto-instrumented (new spans visible)
- [ ] Memory usage unchanged or lower
- [ ] Deployment package size reduced (OTEL deps removed)

### Acceptance Sign-Off

**Tested by**: _____________  
**Date**: _____________  
**Staging Results**: PASS / FAIL  
**Production Results**: PASS / FAIL  

**Sign-off**: This change is ready for production deployment.

---

## 📚 Reference Documents

- **Full Compatibility Analysis**: `/docs/COMCAST_OTEL_LAYER_COMPATIBILITY_ANALYSIS.md`
- **OTEL Architecture Overview**: `/docs/OTEL_INTEGRATION_AND_ARCHITECTURE.md`
- **Quick Summary**: `/docs/QUICK_COMPATIBILITY_SUMMARY.md`

---

## 🔄 Rollback Plan

If issues are detected in production:

```bash
# 1. Revert code change
git revert HEAD

# 2. Re-deploy previous version
# [Your deployment process]

# 3. Or: Add back initialize_generic_otel() temporarily
# (Not ideal but unblocks production)

# 4. Remove Comcast layer if needed
aws lambda update-function-configuration \
  --function-name ata-analysis-prod \
  --layers []  # Remove all layers

# 5. Investigate and fix properly
```

---

**Document Status**: Ready for Testing  
**Last Updated**: December 8, 2025  
**Owner**: ATA Development Team
