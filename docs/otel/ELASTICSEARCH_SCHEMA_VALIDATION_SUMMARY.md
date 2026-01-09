# Elasticsearch Schema Validation - Complete Summary

**Status**: ⚠️ CRITICAL VALIDATION REQUIRED  
**Date**: December 8, 2025  
**Owner**: Comcast Observability Team (for schema definition)

---

## What You Identified

You correctly pointed out that the **Comcast OTEL layer has predetermined Elasticsearch field mappings**, and ATA needs to work within that schema.

This is a critical architectural constraint because:

| Constraint | Impact |
|-----------|--------|
| **Index naming** | ATA hardcodes `ata-logs-*` but layer may use different pattern |
| **Field names** | ATA assumes `message`, `severity_text` but layer may use different names |
| **Field types** | Layer defines keyword/text/nested types; ATA queries must match |
| **Data views** | Kibana data view must match actual layer's field structure |
| **Custom fields** | ATA's VTC context (run_id, feature, etc.) must fit in layer's schema |

---

## Current ATA Assumptions

### Index Pattern
```yaml
Expected: ata-logs-*
Actual:   ❓ (To be determined by Comcast layer)
```

### Field Names
```yaml
timestamp:
  Expected: @timestamp
  Actual:   ❓ (Could be @timestamp, timestamp, time, etc.)

message:
  Expected: message
  Actual:   ❓ (Could be message, body, msg, etc.)

severity:
  Expected: severity_text
  Actual:   ❓ (Could be severity_text, level, severity, etc.)

custom_fields:
  Expected: attributes.run_id, attributes.feature, etc.
  Actual:   ❓ (Could be nested in attributes or at root level)
```

### Configuration Files
```
observability/otel-collector-config.yaml
  ├─ Hardcodes: logs_index: "ata-logs"

observability/grafana-provisioning/datasources/elasticsearch.yml
  ├─ Hardcodes: index: "ata-logs"
  ├─ Hardcodes: timeField: "@timestamp"
  ├─ Hardcodes: logMessageField: "message"
  └─ Hardcodes: logLevelField: "severity_text"
```

---

## Investigation Files Created

### 1. **ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md**
   - **Purpose**: Detailed investigation guide for Comcast schema discovery
   - **Contains**: 
     - Critical questions for Comcast team
     - Field mapping reference template
     - Risk assessment matrix
     - Configuration update instructions
   - **Next Step**: Share with Comcast Observability team

### 2. **validate_elasticsearch_schema.sh** (script)
   - **Purpose**: Automated validation after first Lambda deployment
   - **Capabilities**:
     - Checks Elasticsearch connectivity
     - Lists all ATA indices
     - Extracts actual field mappings
     - Verifies OTEL standard fields
     - Checks for custom fields
     - Analyzes sample documents
     - Recommends config updates
   - **Usage**: `bash scripts/validate_elasticsearch_schema.sh http://elasticsearch:9200 elastic password`

### 3. **Phase 3.5 in TESTING_COMCAST_LAYER_INTEGRATION.md**
   - **Purpose**: Integrated schema validation into testing pipeline
   - **When**: After first Lambda invocation, before functional testing
   - **What**: Run validation script, check field structure, update configs if needed

---

## Action Items

### IMMEDIATE (Before Staging Deployment)

- [ ] **Contact Comcast Observability Team**
  - Ask for Elasticsearch index template / mapping file
  - Request information on:
    - Actual index naming pattern
    - Field names (timestamp, message, severity)
    - Custom field support
    - Data view configuration
  - Share: `docs/ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md`

- [ ] **Document Comcast Response**
  - Fill in template in ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md
  - Create mapping reference

### BEFORE FIRST STAGING INVOCATION

- [ ] **Review Comcast Schema**
- [ ] **Update ATA configuration** (if schema differs):
  - `observability/otel-collector-config.yaml`
  - `observability/grafana-provisioning/datasources/elasticsearch.yml`
- [ ] **Ready validation script**:
  - Make `scripts/validate_elasticsearch_schema.sh` executable
  - Test with staging Elasticsearch

### AFTER FIRST STAGING INVOCATION

- [ ] **Run validation script**
  ```bash
  bash scripts/validate_elasticsearch_schema.sh http://es:9200 elastic pwd
  ```

- [ ] **Compare actual vs expected**
  - Review script output
  - Update ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md with findings

- [ ] **Verify data appears in Kibana**
  - Check indices exist
  - Confirm data view works
  - See logs in Discover

- [ ] **Confirm field compatibility**
  - VTC context fields present
  - No missing critical fields
  - Custom fields preserved

### BEFORE FUNCTIONAL TESTING

- [ ] **Fix configuration** (if schema differs from assumptions)
- [ ] **Restart Lambda** with updated config
- [ ] **Re-run validation script** to confirm
- [ ] **Proceed to Phase 4 testing**

---

## Key Decision Points

### Decision 1: Schema Differences
**If Comcast layer uses different field names:**
- Update `otel-collector-config.yaml` with actual index name
- Update `grafana-provisioning/datasources/elasticsearch.yml` with actual field names
- Verify logger can still emit required fields
- No code changes needed (only configuration)

### Decision 2: Custom Field Support
**If Comcast layer doesn't support arbitrary custom fields:**
- Contact Comcast team about field registration
- Determine which VTC fields are critical vs optional
- May need to pre-register custom fields in Hubble

### Decision 3: Data View Creation
**If Comcast layer doesn't auto-create data view:**
- Create manually in Kibana UI
- Use actual index pattern and field names from schema
- Configure correct time/message/level fields

---

## Testing Integration

The validation is now integrated into the 5-phase testing plan:

```
Phase 1: Parameter & Environment Validation
  ↓
Phase 2: Lambda Layer Verification
  ↓
Phase 3: Performance Testing
  ↓
Phase 3.5: ✨ ELASTICSEARCH SCHEMA VALIDATION ✨ (NEW)
  ├─ Run automated validation script
  ├─ Verify index structure
  ├─ Check field names
  ├─ Validate custom fields
  ├─ Update configs if needed
  └─ Create data view if missing
  ↓
Phase 4: Functional Testing
  ↓
Phase 5: Production Deployment
```

---

## Documentation Files

| File | Purpose | Status |
|------|---------|--------|
| `ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md` | Investigation guide | ✅ Created |
| `validate_elasticsearch_schema.sh` | Validation script | ✅ Created |
| `TESTING_COMCAST_LAYER_INTEGRATION.md` | Updated with Phase 3.5 | ✅ Updated |
| `OTEL_INTEGRATION_AND_ARCHITECTURE.md` | Architecture reference | ✅ Already covers structure |
| `ELASTICSEARCH_SCHEMA_VALIDATION_SUMMARY.md` | This summary | ✅ Created |

---

## Risk Mitigation

| Risk | Mitigation |
|------|-----------|
| **Wrong index pattern** | Automated script discovers actual indices |
| **Wrong field names** | Automated script extracts field mappings |
| **Missing fields** | Validation checks for critical OTEL fields |
| **Custom fields lost** | Script verifies VTC fields present |
| **Data view broken** | Script recommends correct pattern/fields |

---

## Success Criteria

After investigation and validation:

✅ Comcast schema is documented  
✅ Actual field names identified  
✅ Index pattern confirmed  
✅ ATA configuration updated  
✅ Kibana data view created  
✅ Sample logs verified in Elasticsearch  
✅ VTC context fields present  
✅ Grafana dashboards working  
✅ Phase 4 functional testing can proceed  

---

## Contacts & Resources

### Internal
- **Observability Lead**: [Your org's observability team]
- **Lambda Deployment**: [Your DevOps contact]

### Comcast
- **Observability Team**: Contact via Hubble/infra-ops
- **Documentation**: Hubble index templates, OTEL layer docs
- **Support**: OTEL layer release notes

### References
- OpenTelemetry Spec: https://opentelemetry.io/docs/specs/
- Elasticsearch Mappings: https://www.elastic.co/guide/en/elasticsearch/reference/8.0/mapping.html
- OTEL Collector Config: https://opentelemetry.io/docs/collector/configuration/

---

## Next Steps

1. **Today**: Read `ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md`
2. **This week**: Contact Comcast Observability team
3. **Next week**: Receive schema documentation
4. **Before staging**: Update ATA configs based on schema
5. **During staging**: Run validation script after first invocation
6. **Post-validation**: Proceed to functional testing

**Timeline**: Schema validation shouldn't add more than 2 hours to the deployment schedule once you have Comcast's schema documentation.

---

*Document Created: December 8, 2025*  
*For questions, see: docs/ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md*
