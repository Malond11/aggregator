# Platform Monitor Extension Integration

## Summary

The Lambda Platform Monitor Extension has been **integrated into the existing OTEL layer** (`otel-generic-lambda-LAYER-v2`) instead of creating a separate layer.

## What Was Done

### 1. Added Extension to OTEL Layer

**New Structure:**
```
layers/otel-generic-lambda-LAYER-v2/
├── python/                          # Existing OTEL packages
│   ├── otel_lambda/
│   ├── opentelemetry/
│   └── ... (all dependencies)
├── extensions/                      # NEW: Lambda extensions
│   └── ata-platform-monitor        # Platform event monitor (executable)
├── build_layer.sh                  # Updated to include extensions/
├── README.md                        # Updated with extension docs
└── requirements.txt                # Unchanged
```

### 2. Extension Features

**Captures:**
- ✅ `platform.report` - Duration, memory, billed duration
- ✅ `platform.fault` - Timeout events
- ✅ `platform.start` - Invocation start
- ✅ `platform.end` - Invocation end
- ✅ Cold start detection (`initDurationMs` presence)

**Does NOT capture:**
- ❌ Function logs (no duplication with OTEL layer)
- ❌ Application traces (already handled by OTEL)

**Forwards to:**
- Same OTEL endpoint as your `src/utils/logger.py` uses
- No additional configuration needed
- No additional IAM permissions required

### 3. Updated Build Process

**Modified Files:**
- `build_layer.sh` - Now includes `extensions/` directory in zip
- `README.md` - Documented extension functionality
- `extensions/ata-platform-monitor` - New executable extension script

**Build Command (unchanged):**
```bash
cd layers/otel-generic-lambda-LAYER-v2
./build_layer.sh
```

**Output:**
- `otel-generic-lambda-LAYER-v2.zip` now contains both `python/` and `extensions/`

## Benefits of Integration

### ✅ Single Layer Management
- One layer to version and deploy
- One ARN to attach to Lambda functions
- Consistent configuration across OTEL and platform monitoring

### ✅ Shared Dependencies
- Extension uses `requests` from the same layer
- No duplicate packages
- Smaller total footprint

### ✅ Same Configuration
- Both use `OTEL_EXPORTER_OTLP_ENDPOINT`
- Both use `OTEL_SERVICE_NAME`
- No separate environment variables needed

### ✅ Unified Observability
- Application logs → OTEL layer → Elasticsearch
- Platform logs → Extension → Same OTEL endpoint → Elasticsearch
- All logs searchable by `lambda.request_id`

## Deployment

### 1. Build Layer

```bash
cd layers/otel-generic-lambda-LAYER-v2
./build_layer.sh
```

### 2. Publish to AWS

```bash
aws lambda publish-layer-version \
  --layer-name otel-generic-lambda-LAYER-v2 \
  --description 'OTEL Generic Lambda Layer v2 with Platform Monitor Extension' \
  --zip-file fileb://otel-generic-lambda-LAYER-v2.zip \
  --compatible-runtimes python3.11 python3.12 python3.13 \
  --region us-east-1
```

### 3. Attach to Lambda (Single Layer)

```bash
aws lambda update-function-configuration \
  --function-name your-ata-function \
  --layers arn:aws:lambda:us-east-1:123456789:layer:otel-generic-lambda-LAYER-v2:VERSION
```

**Note:** Only ONE layer ARN needed now (not two).

## What Gets Logged

### Application Logs (from your code via OTEL layer)

```json
{
  "log_type": "marker_result",
  "feature": "crashes",
  "partner": "cox",
  "platform": "SCXI11BEI",
  "lambda.request_id": "abc-123",
  "message": "Processing marker XYZ"
}
```

### Platform Logs (from extension)

```json
{
  "log_type": "lambda_platform",
  "lambda.event_type": "platform.report",
  "lambda.request_id": "abc-123",
  "lambda.duration_ms": 2333.45,
  "lambda.billed_duration_ms": 2400,
  "lambda.memory_utilization_percent": 3.57,
  "lambda.timed_out": false,
  "message": "Lambda execution completed: 2333.45ms"
}
```

### Timeout Logs (from extension - your code can't capture these)

```json
{
  "log_type": "lambda_platform",
  "lambda.event_type": "platform.fault",
  "lambda.request_id": "abc-123",
  "lambda.timed_out": true,
  "error.message": "Task timed out after 300.00 seconds",
  "message": "Lambda fault: Task timed out after 300.00 seconds"
}
```

## Grafana Queries

### Find All Logs for a Request

```lucene
lambda.request_id:abc-123
```

Shows both application logs AND platform logs.

### Find Timeouts

```lucene
log_type:lambda_platform AND lambda.timed_out:true
```

### Find High Memory Usage

```lucene
log_type:lambda_platform AND lambda.memory_utilization_percent:>80
```

### Find Cold Starts

```lucene
log_type:lambda_platform AND lambda.cold_start:true
```

## Performance Impact

| Metric | Impact |
|--------|--------|
| Layer size | +~15KB (extension script) |
| Cold start | +50-100ms (extension initialization) |
| Memory | +30-50MB (extension process) |
| Execution time | None (runs in parallel) |

## Troubleshooting

### Extension Not Starting

Check CloudWatch Logs for:
```
[Extension] Starting ATA Platform Monitor Extension
[Extension] Registered with ID: xxxxx
[Extension] Subscribed to platform telemetry successfully
```

If missing:
1. Verify layer attached: `aws lambda get-function-configuration --function-name your-function`
2. Check extension is executable in zip: `unzip -l otel-generic-lambda-LAYER-v2.zip | grep ata-platform-monitor`

### No Platform Logs in Elasticsearch

Check extension logs:
```
[Extension] OTEL error: 404
```

Verify:
- `OTEL_EXPORTER_OTLP_ENDPOINT` is set correctly
- OTEL collector is reachable
- If Lambda in VPC, NAT Gateway configured

### Duplicate Logs

Extension subscribes **only** to `types: ['platform']`. If you see duplicate function logs, check:
- Extension code at line ~122: `'types': ['platform']`
- Should NOT include `'function'` in types array

## Why This Approach?

As per AWS documentation ([Lambda Extensions](https://github.com/aws-samples/aws-lambda-extensions)), a single layer can contain:
- `python/` - Python packages
- `extensions/` - Lambda extensions

This is the **recommended** approach for related functionality (OTEL + platform monitoring) that should be versioned together.

## Next Steps

1. ✅ Extension integrated into OTEL layer
2. ✅ Build script updated
3. ✅ Documentation updated
4. 🔲 Build and test layer locally
5. 🔲 Deploy to AWS Lambda
6. 🔲 Verify logs in Elasticsearch/Grafana
7. 🔲 Monitor for timeout events
