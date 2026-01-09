# Lambda Extension Simulator

Simulates what the real `ata-platform-monitor` extension does to help diagnose why platform logs aren't appearing in Elasticsearch.

## What It Does

1. **Reads beacon file** (`/tmp/ata_context.json`) written by `run_ata_local.py`
2. **Generates mock platform events** with the same schema as the real extension:
   - `platform.report` - Success with metrics (duration, memory, cost)
   - `platform.fault` - Timeout or OOM errors
3. **Sends to OTEL endpoint** using OTLP/HTTP logs protocol
4. **Verifies logs appear in ES** with `log_type:lambda_platform`

## Prerequisites

```bash
# 1. Local OTEL collector + Elasticsearch running
docker-compose up -d

# 2. .env.local-otel configured with:
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
ELASTICSEARCH_ENDPOINT=http://localhost:9200

# 3. Install requests (if not already installed)
pip install requests python-dotenv
```

## Usage

### Basic Test (After run_ata_local.py)

```bash
# Terminal 1: Run ATA locally (generates beacon file)
python -m dotenv -f .env.local-otel run -- python scripts/run_ata_local.py

# Terminal 2: Simulate extension logs
python scripts/simulate_extension_logs.py
```

**Expected output:**
```
======================================================================
Lambda Extension Simulator
======================================================================

1️⃣  Reading beacon file: /tmp/ata_context.json
   ✅ Feature: all_issues_error_compare
   ✅ Partner: cox
   ✅ Run ID: 2bc838e9-b980-42b3-ac42-fbf9908a61a1

2️⃣  Generating platform event(s): all

3️⃣  Sending to OTEL endpoint: http://localhost:4318
   Event: platform.report
✅ Sent to OTEL: 200
   Event: platform.fault (timeout)
✅ Sent to OTEL: 200
   Event: platform.fault (OOM)
✅ Sent to OTEL: 200

4️⃣  Verifying in Elasticsearch: http://localhost:9200
⏳ Waiting 3s for ES indexing...
✅ Found 3 platform log(s) in ES!

📊 ES Query to view:
   log_type:lambda_platform AND run_id:"2bc838e9-b980-42b3-ac42-fbf9908a61a1"

📝 Sample log attributes:
   Attributes.event_kind: event
   Attributes.feature: all_issues_error_compare
   Attributes.lambda_duration_ms: 45000.0
   Attributes.lambda_timed_out: false
   Attributes.log_type: lambda_platform
   ...

🎉 SUCCESS! Platform logs are working correctly.
======================================================================
```

### Generate Specific Event Types

```bash
# Only platform.report (success)
python scripts/simulate_extension_logs.py --event report

# Only timeout event
python scripts/simulate_extension_logs.py --event timeout

# Only OOM event
python scripts/simulate_extension_logs.py --event oom
```

### Use Custom Beacon File

```bash
# Create custom beacon
cat > /tmp/custom_beacon.json <<EOF
{
  "feature": "crashes",
  "partner": "charter",
  "platform": "XG1v4",
  "run_id": "test-run-123",
  "request_id": "test-req-456"
}
EOF

# Use it
python scripts/simulate_extension_logs.py --beacon /tmp/custom_beacon.json
```

### Skip ES Verification (Just Send to OTEL)

```bash
python scripts/simulate_extension_logs.py --skip-verify
```

## What to Check

### ✅ Success Scenario

If everything works, you should see:
1. `✅ Sent to OTEL: 200` for each event
2. `✅ Found N platform log(s) in ES!`
3. Sample attributes displayed

**This means:**
- Log schema is correct ✅
- OTEL endpoint accepts logs ✅
- Logs reach Elasticsearch ✅
- Beacon file correlation works ✅

**Next step:** Check why the real Lambda extension isn't emitting similar logs.

### ❌ Failure Scenarios

#### Scenario 1: OTEL Connection Failed
```
❌ Cannot connect to OTEL endpoint: http://localhost:4318
   Make sure your local OTEL collector is running.
```

**Fix:** Start OTEL collector with `docker-compose up -d`

#### Scenario 2: OTEL Rejects Logs
```
❌ OTEL error: 401 - Unauthorized
```

**Fix:** Check `OTEL_EXPORTER_OTLP_HEADERS` auth credentials

#### Scenario 3: Logs Don't Reach ES
```
✅ Sent to OTEL: 200
❌ No platform logs found in ES
```

**Fix:** Check OTEL collector → ES pipeline configuration

#### Scenario 4: Beacon File Missing
```
⚠️  Beacon file not found: /tmp/ata_context.json
   Run run_ata_local.py first to generate the beacon file.
```

**Fix:** Run `run_ata_local.py` first to generate the beacon

## Diagnostic Value

This simulator helps answer:

| Question | How Simulator Helps |
|----------|-------------------|
| Is the log schema correct? | ✅ Uses exact same schema as real extension |
| Does beacon correlation work? | ✅ Reads real beacon file from ATA run |
| Is OTEL accepting logs? | ✅ Shows HTTP status codes |
| Do logs reach ES? | ✅ Queries ES and shows results |
| Are attribute names correct? | ✅ Displays actual ES field names |

## Example ES Queries (After Success)

```bash
# View all platform logs
curl "http://localhost:9200/logs/_search?q=log_type:lambda_platform&pretty"

# Filter by feature
curl "http://localhost:9200/logs/_search?q=log_type:lambda_platform+AND+feature:crashes&pretty"

# View timeout events
curl "http://localhost:9200/logs/_search?q=lambda_timed_out:true&pretty"

# View OOM events
curl "http://localhost:9200/logs/_search?q=lambda_oom:true&pretty"
```

## Comparing with Real Lambda Extension

After running the simulator successfully locally, compare with real Lambda:

1. **Local (simulator):**
   ```lucene
   log_type:lambda_platform AND run_id:"local-run-xyz"
   ```

2. **Lambda (real extension):**
   ```lucene
   log_type:lambda_platform AND feature:all_issues_error_compare
   ```

If local works but Lambda doesn't:
- Extension not running in Lambda ❌
- Extension not sending to OTEL ❌
- Different auth headers needed ❌
- Beacon file not being written in Lambda ❌

## Troubleshooting

### Check OTEL Collector Status
```bash
docker ps | grep otel
docker logs <otel-container-id>
```

### Check ES Indices
```bash
curl "http://localhost:9200/_cat/indices?v"
```

### View Raw ES Documents
```bash
curl "http://localhost:9200/logs/_search?size=1&pretty"
```

### Check Beacon File Content
```bash
cat /tmp/ata_context.json | jq .
```
