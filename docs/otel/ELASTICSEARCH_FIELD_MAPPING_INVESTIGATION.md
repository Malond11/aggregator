# Elasticsearch Field Mapping Investigation

**Status**: CRITICAL VALIDATION REQUIRED  
**Date**: December 8, 2025  
**Context**: Comcast OTEL layer determines Elasticsearch index structure; ATA must conform to predetermined schema

---

## Executive Summary

The user correctly identified that the **Comcast OTEL layer has predetermined Elasticsearch field mappings**. This means:

| Aspect | Implication |
|--------|------------|
| **Index Names** | Layer determines actual index naming (may differ from `ata-logs-*`) |
| **Field Names** | Field structure is predefined (e.g., `message` vs `Body`, `level` vs `severity_text`) |
| **Field Types** | Data types are predetermined (keyword, text, nested, etc.) |
| **Custom Fields** | VTC context fields must fit into layer's field structure |
| **Data Views** | Kibana data views must match actual layer's schema |
| **Query Compatibility** | ATA code assumes certain fields exist and have specific names |

**Current Risk**: ATA code hardcodes field names that may not match Comcast layer's schema.

---

## What We Know (Local Configuration)

### ATA's Local Elasticsearch Configuration

**File**: `observability/otel-collector-config.yaml`
```yaml
exporters:
  elasticsearch:
    endpoints:
      - http://elasticsearch:9200
    logs_index: "ata-logs"  # ← ATA assumes this index name
```

**Expected Fields** (from OTEL spec):
```
@timestamp          (required by OTEL spec)
severity_text       (ERROR, WARNING, INFO, DEBUG)
message             (log message)
attributes.*        (custom fields from ATA)
resource.*          (resource attributes)
```

**ATA Custom Fields** (from `src/utils/logger.py`):
```python
# VTC context injected into every log
{
    "run_id": str,
    "base_version": str,
    "compare_version": str,
    "feature": str,
    "partner": str,
    "platform": str,
    "market": str,
    "xconf_group": str,
    ...
}
```

### Grafana Data View Configuration

**File**: `observability/grafana-provisioning/datasources/elasticsearch.yml`
```yaml
datasources:
  # Logs
  - name: Elasticsearch Logs
    type: elasticsearch
    jsonData:
      index: "ata-logs"              # ← ATA assumes this index pattern
      timeField: "@timestamp"        # ← Must match layer's time field
      logLevelField: "severity_text" # ← Must match layer's level field
      logMessageField: "message"     # ← Must match layer's message field
```

---

## What Needs Investigation

### ❓ Critical Questions for Comcast Observability Team

**Contact**: Comcast CloudOps / Observability team (via Hubble or infra-ops)

1. **Index Structure**
   - [ ] What is the actual index naming pattern? (Is it `ata-logs-*` or something else?)
   - [ ] Are indices created with date suffixes like `ata-logs-2025.12.08`?
   - [ ] What is the Elasticsearch template/mapping that defines these indices?

2. **Field Naming Convention**
   - [ ] What is the **exact field name** for log messages? (`message`, `Body`, `msg`, etc.)
   - [ ] What is the **exact field name** for severity/log level? (`severity_text`, `severity`, `level`, etc.)
   - [ ] What is the **exact field name** for timestamp? (`@timestamp`, `timestamp`, `time`, etc.)
   - [ ] Are custom attributes stored in a nested object (e.g., `attributes.run_id`) or at root level?

3. **Field Mapping Types**
   - [ ] What are the Elasticsearch field type mappings? (keyword, text, nested, etc.)
   - [ ] Is there a component template or index template file we can review?
   - [ ] Are there any required vs optional fields?

4. **Custom Field Support**
   - [ ] Can we add arbitrary fields to logs (our VTC context fields)?
   - [ ] Are there size limits on custom attributes?
   - [ ] Do custom fields need to be pre-registered in the mapping?

5. **Data View Configuration**
   - [ ] Is there a pre-created Kibana data view for ATA logs?
   - [ ] What is its exact name and pattern?
   - [ ] What are the recommended time field and log message field names for dashboards?

6. **Service Name & Resource Attributes**
   - [ ] How should `service.name` be set? (Our code uses `ata-{feature}`)
   - [ ] What other resource attributes are expected? (e.g., `deployment.environment`, `service.version`)
   - [ ] Are there naming conventions for these fields?

---

## Current ATA Field Assumptions

### In `src/utils/logger.py`

The logger assumes logs will have these fields in Elasticsearch:

```python
# Expected OTEL log record structure
{
    "@timestamp": "2025-12-08T...",           # ← MUST match layer's timestamp field
    "severity_text": "ERROR",                 # ← MUST match layer's level field
    "message": "Processing VTC entry",        # ← MUST match layer's message field
    "attributes": {
        "run_id": "...",
        "feature": "crashes",
        "partner": "cox",
        ...
    },
    "resource": {
        "service.name": "ata-crashes",        # ← From our OTEL resource
        "service.version": "...",
        ...
    }
}
```

### In `observability/otel-collector-config.yaml`

```yaml
exporters:
  elasticsearch:
    logs_index: "ata-logs"  # ← Assumes this index exists
    # No mapping configuration - relies on dynamic mapping
```

### In Grafana Datasource

```yaml
jsonData:
  index: "ata-logs"              # ← Hardcoded index pattern
  timeField: "@timestamp"        # ← Assumes this field exists
  logLevelField: "severity_text" # ← Assumes this field exists
  logMessageField: "message"     # ← Assumes this field exists
```

---

## Risk Assessment

### 🔴 High Risk Issues

| Issue | Impact | Mitigation |
|-------|--------|-----------|
| **Wrong index name** | Logs won't appear in Kibana/Grafana | Get correct index pattern from Comcast team |
| **Wrong field names** | Queries fail, dashboards break | Map ATA field assumptions to layer's actual fields |
| **Field type mismatch** | Keyword fields can't be analyzed, text fields can't be sorted | Align with layer's predetermined types |
| **Missing custom fields** | VTC context lost in Elasticsearch | Register custom fields in advance if required |

### 🟡 Medium Risk Issues

| Issue | Impact | Mitigation |
|-------|--------|-----------|
| **Data view doesn't exist** | Kibana won't show logs | Create data view with correct pattern/fields |
| **Time field not indexed** | Timeline queries slow | Use indexed @timestamp field |
| **Field naming conflicts** | Custom fields override layer fields or vice-versa | Use nested attributes object |

---

## Validation Checklist

### Pre-Deployment Verification

- [ ] **Contact Comcast team** for Elasticsearch schema documentation
- [ ] **Get index template** file showing all field mappings
- [ ] **Document actual field names** (message, severity, timestamp)
- [ ] **Verify custom fields** can be added without conflicts
- [ ] **Check data view** name and configuration
- [ ] **Update ATA configuration files** to match actual schema

### Post-Deployment Testing (After first Lambda invocation)

```bash
# 1. Check what indices actually exist
curl -u elastic:password 'http://elasticsearch:9200/_cat/indices?v' | grep ata

# 2. Query index mapping to see actual field structure
curl -u elastic:password 'http://elasticsearch:9200/<actual_index>/_mapping?pretty'

# 3. Get a sample log to verify field names
curl -u elastic:password 'http://elasticsearch:9200/<actual_index>/_search?size=1&pretty'

# 4. Verify VTC context fields are present
curl -u elastic:password 'http://elasticsearch:9200/<actual_index>/_search' -d '{
  "query": { "match_all": {} },
  "size": 1,
  "_source": true
}'

# 5. Confirm data view works in Kibana
# Navigate to: Kibana → Discover → select data view → verify logs appear
```

---

## Required Configuration Updates

### When Comcast team provides actual schema:

1. **Update `observability/otel-collector-config.yaml`**
   ```yaml
   exporters:
     elasticsearch:
       logs_index: "<actual_index_pattern>"  # e.g., "platform-logs-ata"
   ```

2. **Update `observability/grafana-provisioning/datasources/elasticsearch.yml`**
   ```yaml
   jsonData:
     index: "<actual_index_pattern>"
     timeField: "<actual_time_field>"        # e.g., "timestamp" instead of "@timestamp"
     logMessageField: "<actual_message_field>"
     logLevelField: "<actual_level_field>"
   ```

3. **Update documentation**
   - OTEL_INTEGRATION_AND_ARCHITECTURE.md
   - TESTING_COMCAST_LAYER_INTEGRATION.md
   - Add actual field mapping reference

4. **Verify logger field assumptions** (if needed)
   ```python
   # In src/utils/logger.py or generic_otel_config.py
   # Ensure custom fields use correct nesting/naming
   ```

---

## Field Mapping Reference Template

**Once Comcast team responds, fill in this template:**

```yaml
elasticsearch_schema:
  index_pattern: "???"                    # e.g., "ata-logs-*" or "platform-logs-*"
  index_template_name: "???"
  component_template_name: "???"
  
  field_mapping:
    timestamp:
      name: "???"                         # e.g., "@timestamp" or "time"
      type: "date"
    
    message:
      name: "???"                         # e.g., "message" or "body"
      type: "text"
    
    severity:
      name: "???"                         # e.g., "severity_text" or "level"
      type: "keyword"
    
    service_name:
      name: "???"                         # e.g., "service.name"
      type: "keyword"
    
    custom_attributes:
      prefix: "???"                       # e.g., "attributes." or "" (root level)
      storage: "nested_object|flat"       # How custom fields are stored
  
  required_fields: []                     # List of required fields
  read_only_fields: []                    # Fields we can't modify
  custom_field_support: "yes|no"          # Can we add arbitrary fields?
  custom_field_size_limit: "???"          # Max size for custom attributes
```

---

## Next Steps

### IMMEDIATE (This Week)
1. **Contact Comcast Observability Team**
   - Request Elasticsearch template/mapping file
   - Ask about index naming and field structure
   - Get data view name/pattern

2. **Document responses** in this file

3. **Update configuration files** based on actual schema

### BEFORE STAGING DEPLOYMENT
1. **Validate field assumptions** against Comcast schema
2. **Update all configuration files** to match actual indices/fields
3. **Update Grafana datasource** with correct field names
4. **Add validation step** to testing procedures

### AFTER FIRST DEPLOYMENT
1. **Query Elasticsearch** to verify actual field structure
2. **Compare against Comcast schema**
3. **Verify data view works** in Kibana
4. **Update documentation** with actual findings

---

## Related Files to Update

When actual schema is known:

1. ✅ `observability/otel-collector-config.yaml`
2. ✅ `observability/grafana-provisioning/datasources/elasticsearch.yml`
3. ✅ `docs/OTEL_INTEGRATION_AND_ARCHITECTURE.md`
4. ✅ `docs/TESTING_COMCAST_LAYER_INTEGRATION.md`
5. ✅ `shared/ATA/observability/generic_otel_config.py` (if field mappings need adjustment)
6. ✅ `src/utils/logger.py` (if custom field nesting needs adjustment)

---

## Key Insight

**The Comcast OTEL layer is the source of truth for Elasticsearch schema.** ATA must:
- ✅ Accept the predetermined index names
- ✅ Match the predetermined field names
- ✅ Respect the predetermined field types
- ✅ Use predetermined data view configuration

This is not optional—it's fundamental to the Comcast observability ecosystem design.
