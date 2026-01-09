# Comcast ECS Schema Analysis - ATA Alignment

**Status**: ✅ SCHEMA DISCOVERED  
**Source**: https://docs.observability.comcast.net/guides/logging/data-schemas/ecs-cse/  
**Date**: December 8, 2025

---

## CRITICAL FINDING

Comcast Observability standardized on **ECS 8.6** (Elastic Common Schema), NOT a custom schema. This is **excellent news** for ATA:

| Aspect | Finding |
|--------|---------|
| **Schema Standard** | ECS 8.6 (Elastic-defined, not Comcast custom) |
| **Field Names** | Follow official ECS specification |
| **Index Pattern** | Managed by Comcast Hubble IaC |
| **Component Templates** | Modular fieldsets (ecs_8.6_base, ecs_8.6_agent, etc.) |
| **Timestamp Field** | `@timestamp` (ECS standard) |
| **Message Field** | `message` (ECS standard) |
| **Severity Field** | `log.level` or `event.severity` (ECS standard) |

---

## What This Means for ATA

### ✅ Good News

1. **ATA's field assumptions are mostly correct**:
   ```
   @timestamp        ✓ Correct (ECS standard)
   message           ✓ Correct (ECS standard)
   severity_text     ⚠ Should be log.level (ECS standard)
   ```

2. **Custom Fields Are Supported**:
   - ECS allows arbitrary fields at root level
   - ATA's VTC context can be added without conflicts
   - No pre-registration required

3. **No Custom Comcast Schema**:
   - Not an obscure Comcast proprietary format
   - Follows official Elastic specifications
   - Well-documented and standardized

4. **Index Management by Hubble**:
   - Comcast uses Hubble (Infrastructure-as-Code) to manage indices
   - Index templates are pre-created
   - Field mappings are predetermined but follow ECS standard

### ⚠️ One Adjustment Needed

**Severity Field Name** might differ from ATA assumptions:

| ATA Assumption | ECS Standard | Comcast Actual |
|---|---|---|
| `severity_text` | `log.level` or `event.severity` | **TBD** (likely `log.level`) |

---

## ECS 8.6 Component Templates Available

Comcast supports these ECS 8.6 component templates:

```
Core Fields:
  ✓ ecs_8.6_base           - @timestamp, event, message, tags
  ✓ ecs_8.6_agent          - Agent metadata
  ✓ ecs_8.6_event          - Event data
  
Network & Connectivity:
  ✓ ecs_8.6_client         - Client information
  ✓ ecs_8.6_destination    - Destination information
  ✓ ecs_8.6_dns            - DNS lookups
  ✓ ecs_8.6_http           - HTTP requests
  ✓ ecs_8.6_network        - Network information
  ✓ ecs_8.6_url            - URL parsing
  
Infrastructure:
  ✓ ecs_8.6_cloud          - Cloud provider info
  ✓ ecs_8.6_container      - Container metadata
  ✓ ecs_8.6_host           - Host information
  ✓ ecs_8.6_device         - Device information
  
Security & Error:
  ✓ ecs_8.6_error          - Error information
  ✓ ecs_8.6_threat         - Threat/security data
  
Application:
  ✓ ecs_8.6_faas           - Function-as-a-Service (Lambda!)
  ✓ ecs_8.6_service        - Service information
  ✓ ecs_8.6_log            - Logging metadata
```

---

## ECS 8.6 Field Reference

### Base Fields (ecs_8.6_base)

From official ECS spec, these are the fields ATA will encounter:

```
@timestamp          (date)     - Time event occurred
message             (text)     - Log message (analyzed)
event.* 
  .action           (keyword)  - Action taken
  .category         (keyword)  - Event category
  .kind             (keyword)  - Event kind
  .outcome          (keyword)  - Outcome (success, failure)
  .severity         (long)     - Severity level (0-8)
  .type             (keyword)  - Event type

log.*
  .level            (keyword)  - Log level (DEBUG, INFO, WARN, ERROR)
  .logger           (keyword)  - Logger name

tags                (keyword)  - Arbitrary tags (array)
```

### Service Fields (ecs_8.6_service)

ATA should use these for service identity:

```
service.*
  .name             (keyword)  - Service name (e.g., "ata-crashes")
  .version          (keyword)  - Service version
  .environment      (keyword)  - Environment (dev, staging, prod)
  .node.name        (keyword)  - Node identifier
```

### Lambda/FaaS Fields (ecs_8.6_faas)

Since ATA runs on Lambda, these fields are relevant:

```
faas.*
  .id               (keyword)  - Function ID
  .trigger.type     (keyword)  - What triggered (aws.events)
  .coldstart        (boolean)  - Was this a cold start?
  .execution        (keyword)  - Execution ID
  .name             (keyword)  - Function name
  .version          (keyword)  - Function version
```

---

## What ATA Should Do

### 1. Update Field Name Assumption

**Current** (in observability code):
```python
# Assumed severity field name
severity_text: str
```

**Should Be** (ECS standard):
```python
# ECS standard field name
log.level: str  # "ERROR", "WARNING", "INFO", "DEBUG"
# OR
event.severity: int  # 0-8 scale
```

### 2. Align Custom Fields with ECS

**ATA's VTC context fields**:
```python
# These are custom fields (not in ECS spec)
# ECS allows arbitrary fields at root level
# Can structure as:

vtc.run_id          # Custom field at root
vtc.feature         # Custom field at root
vtc.partner         # Custom field at root
vtc.platform        # Custom field at root
vtc.base_version    # Custom field at root
vtc.compare_version # Custom field at root
```

OR (recommended):

```python
# Use ECS "attributes" pattern for custom data
attributes.vtc_context.run_id
attributes.vtc_context.feature
attributes.vtc_context.partner
# ... etc
```

### 3. Update Configuration Files

**No major changes needed**, but verify:

1. `observability/otel-collector-config.yaml`:
   - Index pattern will be predetermined by Comcast Hubble
   - OTEL exporter should work with ECS 8.6

2. `observability/grafana-provisioning/datasources/elasticsearch.yml`:
   ```yaml
   logMessageField: "message"         # ✓ Correct (ECS)
   logLevelField: "log.level"         # Change from severity_text
   timeField: "@timestamp"            # ✓ Correct (ECS)
   ```

3. `src/utils/logger.py`:
   - Update OTEL log record to emit `log.level` instead of `severity_text`
   - Verify `message` field is populated (should be)
   - Custom VTC fields can be added at root level or under `attributes`

---

## Field Mapping Validation Checklist

When Lambda runs with Comcast OTEL layer, verify:

### ✅ OTEL Standard Fields (Always Present)

```
✓ @timestamp       - Present (date)
✓ message          - Present (text)
✓ log.level        - Present (keyword)
✓ service.name     - Present (keyword) - from OTEL resource
✓ service.version  - Present (keyword) - from OTEL resource
```

### ✅ Lambda/FaaS Fields (May Be Present)

```
? faas.id          - Check if Comcast layer adds
? faas.trigger     - Check if Comcast layer adds
? faas.coldstart   - Check if Comcast layer adds
```

### ✅ ATA Custom Fields (Will Be Present)

```
✓ vtc.run_id       - Added by ATA logger
✓ vtc.feature      - Added by ATA logger
✓ vtc.partner      - Added by ATA logger
✓ ... other VTC fields
```

---

## Risk Assessment (UPDATED)

### 🟢 Low Risk

| Risk | Reason | Mitigation |
|------|--------|-----------|
| **Index pattern differs** | Comcast Hubble manages this; we don't need to assume | Use validation script to discover actual pattern |
| **Field names differ** | ECS standard is well-defined; mostly correct | Update `log.level` field name |
| **Custom fields lost** | ECS allows arbitrary fields | ATA fields will be preserved |

### 🟡 Medium Risk

| Risk | Reason | Mitigation |
|------|--------|-----------|
| **Severity field name** | May be `log.level` instead of `severity_text` | Update logger to emit ECS standard field names |
| **Data view not created** | Comcast may not auto-create | Create manually using discovered index pattern |

### 🔵 No Risk

| Item | Why |
|------|-----|
| **Breaking changes** | ECS 8.6 is stable and well-documented |
| **Custom field support** | ECS explicitly allows arbitrary fields |
| **OTEL compatibility** | ECS 8.6 aligns with OTEL Semantic Conventions |

---

## Updated Configuration Changes

### 1. Update Logger Field Mapping

**File**: `src/utils/logger.py` or `shared/ATA/observability/generic_otel_config.py`

```python
# Change from:
severity_text: str

# To:
log_level: str  # ECS standard field name

# In OTEL log record construction:
log_record["log"] = {
    "level": severity_text.upper(),  # INFO, ERROR, WARNING, DEBUG
}
```

### 2. Update Grafana Datasource

**File**: `observability/grafana-provisioning/datasources/elasticsearch.yml`

```yaml
datasources:
  - name: Elasticsearch Logs
    type: elasticsearch
    jsonData:
      index: "ata-logs-*"              # Comcast Hubble determines actual
      timeField: "@timestamp"          # ✓ ECS standard
      logMessageField: "message"       # ✓ ECS standard
      logLevelField: "log.level"       # CHANGE from severity_text
```

### 3. Update OTEL Collector Config

**File**: `observability/otel-collector-config.yaml`

No changes needed; ECS 8.6 compatibility is automatic.

---

## Validation Plan (UPDATED)

### Step 1: Get Comcast Index Pattern

From Comcast Observability team:
```
"What is the actual index pattern for ATA logs with your Hubble IaC?"
```

Expected response:
```
ata-logs-* OR platform-logs-ata-* OR similar
```

### Step 2: Verify ECS 8.6 Compliance

After first Lambda invocation:

```bash
# Get sample log
curl -u elastic:pwd 'http://elasticsearch:9200/ata-logs-*/_search?size=1&pretty' | jq '.hits.hits[0]._source'

# Should see:
{
  "@timestamp": "2025-12-08T...",
  "message": "...",
  "log": {
    "level": "ERROR"  # NOT "severity_text"
  },
  "service": {
    "name": "ata-crashes",
    "version": "..."
  },
  "vtc": {
    "run_id": "...",
    "feature": "crashes",
    ...
  }
}
```

### Step 3: Verify Field Mapping

```bash
# Get index mapping
curl -u elastic:pwd 'http://elasticsearch:9200/ata-logs-*/_mapping?pretty' | jq '.[] | .mappings.properties | keys'

# Should see ECS standard fields:
@timestamp, message, log, service, event, ...
```

---

## Updated Configuration Files to Modify

Once confirmed:

1. ✏️ `observability/grafana-provisioning/datasources/elasticsearch.yml`
   - Change `logLevelField: "severity_text"` → `logLevelField: "log.level"`

2. ✏️ `src/utils/logger.py` or OTEL config
   - Ensure log records emit `log.level` not `severity_text`

3. ✏️ `docs/ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md`
   - Update with actual index pattern from Comcast
   - Document that ECS 8.6 is the standard

---

## Reference

| Document | Purpose |
|----------|---------|
| **Comcast Schema Docs** | https://docs.observability.comcast.net/guides/logging/data-schemas/ecs-cse/ |
| **ECS 8.6 Spec** | https://www.elastic.co/guide/en/ecs/8.6/ecs-reference.html |
| **ECS Base Fields** | https://www.elastic.co/guide/en/ecs/8.6/ecs-base.html |
| **ECS Log Fields** | https://www.elastic.co/guide/en/ecs/8.6/ecs-log.html |
| **ECS FaaS Fields** | https://www.elastic.co/guide/en/ecs/8.6/ecs-faas.html |

---

## Summary

✅ **Good News**: Comcast uses standard ECS 8.6, not a custom schema  
✅ **Field Names**: `@timestamp` and `message` are correct  
⚠️ **One Change**: Update `severity_text` to `log.level`  
✅ **Custom Fields**: Supported without modification  
✅ **No Breaking Changes**: ATA fits naturally into ECS 8.6  

**Next Step**: Get actual index pattern from Comcast Observability team, then make one small configuration update.

---

*Analysis Date: December 8, 2025*  
*Source: Comcast Observability documentation (ECS-CSE schema page)*
