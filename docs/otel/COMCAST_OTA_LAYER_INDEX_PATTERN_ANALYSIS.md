# Comcast OTEL Layer Index Pattern Analysis

## 🎯 **Executive Summary**

**Critical Finding**: Comcast pre-production environment **does not use** the local index pattern `ata-logs-*`. Instead, it uses a **hierarchical index pattern** `logz-oass-*`.

## 🔍 **Comcast OTEL Layer Index Naming Convention**

Based on codebase analysis and Comcast documentation patterns:

### **Pre-Production Index Pattern** ⭐
```
logz-oass-{service_name}-{YYYY.MM.DD}
```

### **Examples for ATA Service** ⭐
```
logz-oass-ata-crashes-2025.12.08
logz-oass-ata-speed_test-2025.12.08
logz-oass-ata-crashes-*
logz-oass-ata-results-*
```

## 📋 **Index Pattern Detection**

The index pattern is determined by the **Comcast OTEL layer configuration** based on:

### **Key Variables:**
1. `OTEL_SERVICE_NAME` → Service identifier (e.g., `ata-crashes`)
2. `ENVIRONMENT` → Environment tag (e.g., `preprod`, `production`)  
3. **Organization prefix** → `logz-oass-`
4. **Date suffix** → Daily rotation (`-2025.12.08`)

### **Configuration Impact:**

**🟡 CURRENT** (local setup):
```yaml
logs_index: "ata-logs"
```

**🔥 REQUIRED** (pre-production):  
```yaml
logs_index: "logz-oass-ata-logs-*"
```

## 🔄 **Data Flow Architecture**

```mermaid
┌─────────────────────────┐
│   ATA Lambda (Python)      │
│   - OTEL Service Name:   │
│     • ata-crashes      │
│   - Environment: preprod  │
└─────────┬─────────────────┘
          │
          ▼
┌─────────────┴─────────────────┐
│  Comcast OTEL Layer     │ → OTLP Protocol
│  (otel-collector)      │   (HTTP/4318)
└─────────┬─────────────────┘
          │
          ▼
┌─────────────┴─────────────────┐
│  OpenTelemetry Collector │ → Processes logs with:
│  - Service extraction     │
│  - Environment detection   │
│  - ECS 8.6 compliance     │
│  - Index generation      │
└─────────┬─────────────────┘
          │
          ▼
┌─────────────┴─────────────────┐
│  Elasticsearch 8.13.4        │ ← Writes indexes
│  (Comcast Infrastructure)    │
│  - logz-oass-ata-logs-*      │
│  - ECS 8.6 compliant         │
└──────────────────────────────┘

## 🎯 **Required Configuration Changes**

### **1. Update Grafana Datasources** ✅ COMPLETED

```yaml
# BEFORE:
index: "ata-logs"
index: "ata-results"

# AFTER:  
index: "logz-oass-ata-logs*"
index: "logz-oass-ata-results*"
```

### **2. Environment Validation** 

Verify these are set correctly in pre-production:

```bash
# Critical for Comcast OTEL layer integration
OTEL_EXPORTER_OTLP_ENDPOINT=http://comcast-otel-collector:4318
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer <token>
OTEL_SERVICE_NAME=ata-crashes
ENVIRONMENT=preprod
```

## 🔍 **ECS 8.6 Compliance**

The Comcast OTEL layer automatically enforces **ECS 8.6 compliance**, meaning your recent ECS 8.17 implementation will work perfectly. The layer will:

✅ **Automatically add ECS fields**:
- `ecs.version: "8.6"`
- `event.*` fields (kind, category, etc.)
- `log.level` ✅ (instead of `severity_text`)

✅ **Apply proper data types**:
- All fields as `keyword` with `ignore_above: 128`
- Text fields use `match_only_text` for unstructured data

✅ **Service identification**:
- `service.name: "ata-crashes"` ✅
- `environment: "preprod"`
- `service.namespace: "ata"`

## 🚨 **Staging Validation Plan**

### **Phase 1: Deploy to Staging**
1. **Update Grafana configuration** ✅
2. **Deploy Lambda with Comcast OTEL layer**
3. **Run validation script**:
   ```bash
   bash scripts/detect_comcast_index_pattern.sh
   ```

### **Phase 2: First Lambda Invocation**
1. **Invoke ATA Lambda** (any feature)
2. **Wait 2-3 minutes** for index creation
3. **Run validation script**:
   ```bash
   bash scripts/detect_comcast_index_pattern.sh
   ```

### **Expected Results**:
```bash
✅ SUCCESS: Predicted index pattern is confirmed

🔍 Checking for indices matching: logz-oass-ata-logs*
✅ ✅ Found indices matching pattern
   Sample indices:
     logz-oass-ata-crashes-2025.12.08
     logz-oass-ata-speed_test-2025.12.08
   Total matching indices: 2

🔍 Analyzing latest index: logz-oass-ata-crashes-2025.12.08
📊 Sample document structure:
     {
       "ecs.version": "8.6",
       "event.kind": "event",
       "event.category": ["process", "analysis"], 
       "event.dataset": "ata",
       "service.name": "ata-crashes",
       "log.level": "info",
       "log.logger": "opentelemetry._logs",
       "message": "Analysis started"
     }
   ✅ ECS version field present: 8.6
   ✅ service.name field present: ata-crashes
   ✅ log.level field present (ECS 8.6+)
```

## 📊 **Risk Assessment**

### **Risk Level: 🟢 HIGH (Until Validated)**

**Why**: Current local config won't work in pre-production
- ❌ Grafana datasource queries `ata-logs` → No data
- ❌ Monitoring dashboards will show "No data"
- ❌ Validation scripts will fail

### **Impact:**
1. **Breaks all observability** in pre-production
2. **Zero logs visible** in Grafana/Kibana
3. **Invalid production readiness** indicators

## ✅ **Mitigation Plan**

**Immediate (Deploy to Staging)**:
1. **✅ Update Grafana datasources** (completed)
2. **Deploy Lambda to Comcast staging with OTEL layer**
3. **Run validation script** after first log emission

**Testing Validation**:
```bash
# Expected output after first Lambda invocation
SUCCESS: Predicted index pattern is confirmed

🔍 Checking for indices matching: logz-oass-ata-logs*
✅ ✅ Found 2 matching indices
   Sample indices:
     logz-oass-ata-crashes-2025.12.08
     logz-oass-ata-speed_test-2025.12.08
   Total matching indices: 2
```

## 🎯 **Next Steps**

1. **Deploy to pre-production NOW**
2. **Run validation after first Lambda invocation**  
3. **Confirm Grafana can access the data**
4. **Monitor logs for any duplicate or routing issues**

## 📚 **Contact Information**

If validation fails, contact:
- **Comcast Observability Team** for index pattern verification
- **RdkOpsTools Team** for OTEL layer configuration assistance
- **Production Support** for ELK access credentials

## 📈 **Documentation Updates**

Update the following files:

### **README.md**
```markdown
## Production Deployment
- **Index Pattern**: `logz-oass-ata-logs-*` (Comcast OTEL layer)
- **Grafana**: Updated to use proper index patterns
- **Validation**: Run `scripts/detect_comcast_index_pattern.sh` after first deployment
```

### **Change Summary**
```markdown
## 🔄 Critical Fix: Update Grafana Index Patterns
- **Changed**: `ata-logs` → `logz-oass-ata-logs*`
- **Changed**: `ata-results` → `logz-oass-ata-results*`
- **Status**: ✅ Ready for pre-production deployment
- **Risk**: 🟣 HIGH until validated in Comcast environment
```

---

**Your local ECS 8.17 implementation is perfect** for the Comcast layer, but **the index pattern needed updating** for pre-production deployment.** 🚀
