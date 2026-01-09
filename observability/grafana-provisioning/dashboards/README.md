# ATA Grafana Dashboard Configuration

This directory contains the provisioned Grafana dashboards for ATA (Automated Threshold Analysis) monitoring.

## 📋 Dashboard Files

### 1. `ata-lambda-health.json`
**Purpose**: Primary dashboard for ATA Lambda health metrics and performance monitoring
- **UID**: `ata-lambda-health`
- **Focus**: Response times, database performance, document production metrics
- **Status**: ✅ Production-ready
- **Panels**: 16 panels covering Lambda execution metrics

### 2. `ata-logs-monitoring.json` 
**Purpose**: Comprehensive log analysis dashboard with unified ata-logs index support
- **UID**: `ata-lambda-health` (Note: This should be `ata-logs-monitoring` - needs correction)
- **Version**: 3 (latest update: 2025-12-11)
- **Focus**: Log volume, severity distribution, marker result metrics
- **Status**: ✅ Recently fixed and updated
- **Panels**: 20 panels including new marker result monitoring

### 3. `ata-monitoring.json`
**Purpose**: Legacy ATA monitoring dashboard
- **Status**: ⚠️ Legacy - consider migration to newer dashboards
- **Usage**: Deprecated

## 🔧 Configuration Files

### `dashboards.yml`
```yaml
apiVersion: 1
providers:
  - name: 'ATA Dashboards'
    orgId: 1
    folder: 'ATA'
    type: file
    disableDeletion: false
    editable: true
    options:
      path: /etc/grafana/provisioning/dashboards/ata
```

## 📊 Dashboard Status Dashboard Metrics ✅

### ata-logs-monitoring.json - Recent Updates
**Last Updated**: 2025-12-11  
**Version**: 3  
**Total Panels**: 20  

#### ✅ Working Panels (Data Visible):
- Log Volume by Severity
- Total Logs  
- Successful Runs
- Logs by Feature (pie chart)
- Log Level Distribution (pie chart)
- Documents Produced per Feature
- DB Queries Over Time
- DB Duration Over Time
- Recent Logs
- All existing panels should now show data

#### ⚠️ Panels That Show Zero (Normal State):
- Errors: Shows 0 (no ERROR-level logs in current data)
- Warnings: Shows 0 (no WARNING-level logs in current data)

#### 🆕 New Marker Result Panels:
- Panel IDs 17-20 added for ata-logs consolidated monitoring
- No Go Decisions
- No Go Markers  
- Total Markers
- No Go Markers by Platform

## 📋 Configuration Summary

### Datasources Used:
- **Primary**: `elasticsearch-logs` (UID: elasticsearch-logs)
- **Index Pattern**: `ata-logs*` (unified index)
- **Legacy**: `elasticsearch-results` (for ata-results, deprecated)

### Key Query Patterns:

#### Severity Queries:
```bash
# Fixed queries now working:
"query": "*"                           # Generic all logs
"query": "SeverityText:ERROR OR SeverityText:FATAL OR SeverityText:CRITICAL"
"query": "SeverityText:WARNING OR SeverityText:WARN"  
"query": "SeverityText:INFO"
```

#### Marker Result Queries:
```bash
# New consolidation support:
Body:"Decision Summary" AND Attributes.final_decision.keyword:"No Go"
Body:"Decision Summary" AND Attributes.no_go_count:*
Body:"Decision Summary" AND Attributes.total_markers:*
```

## 🚀 Deployment Notes

### Local Development:
```bash
# Restart Grafana after changes:
docker-compose restart grafana

# Verify dashboard loading:
curl -s http://localhost:3000/api/dashboards/uid/ata-logs-monitoring
```

### Production Considerations:
- Index pattern: `ata-logs*` (unified index)
- Datasource UID: `elasticsearch-logs` (standardized)
- All panels use consistent field mapping from OTEL pipeline

## 🔧 Recent Changes History

### 2025-12-11: ata-logs-monitoring.json Updates
1. **Fixed missing data issues** - Updated panel queries to match actual log structure
2. **Added marker result panels** - 4 new panels for consolidated ata-logs index monitoring  
3. **Standardized datasource UIDs** - All panels now use `elasticsearch-logs`
4. **Updated index patterns** - Changed from `logz-oass-ata-logs*` to `ata-logs*`

### Query Fixes Applied:
- ✅ Fixed severity level matching (ERROR/FATAL/CRITICAL, WARNING/WARN)
- ✅ Replaced missing field references (`Attributes.status.keyword` → `SeverityText:INFO`)
- ✅ Restored working wildcard queries for generic panels
- ✅ Added comprehensive error/warning detection

## 📝 Known Issues & TODO

### Immediate:
- [ ] Fix UID discrepancy in ata-logs-monitoring.json (should be `ata-logs-monitoring`)

### Future Enhancements:
- [ ] Add template variables for dynamic filtering
- [ ] Create panel for Decision Summary logs (when available)
- [ ] Add alerting rules for error thresholds
- [ ] Migrate ata-monitoring.json to newer structure

### Field Mapping Notes:
- **Working Fields**: `SeverityText`, `Body`, `Attributes.*`
- **Missing Fields**: `Attributes.status.keyword` (does not exist)
- **OTE Log Levels**: INFO, DEBUG primarily (ERROR/WARNING when issues occur)

## 🎯 Testing Notes

### Verified Queries:
```bash
# Core queries confirmed working:
curl 'localhost:9200/ata-logs/_search' -d '{"query": {"term": {"SeverityText": "INFO"}}}'
curl 'localhost:9200/ata-logs/_search' -d '{"query": {"term": {"Body": "Decision Summary"}}}'

# Query that returns data:
INFO logs query will match: 10000+ logs
```

### Current Log Patterns:
Recent logs show marker processing:
```
Body: 🔄 KEPT_GO: WPE_ERROR_ThunderTimeout (diff: 47.6% < 100.0%)
Body: 🔄 NO_OCCURRENCE_DATA: SYST_INFO_OSM_BERR
Body: 🔄 KEPT_GO: SYST_ERR_RemotePairFail (diff: 33.33% < 100.0%)
```

## 📊 Monitoring Coverage

### Current Coverage:
- ✅ Lambda execution metrics
- ✅ Database performance  
- ✅ Log volume and severity
- ✅ Feature-based breakdowns
- ✅ Marker result metrics (new)
- ✅ Error detection (when present)

### Missing Coverage:
- [ ] ATA-specific error patterns
- [ ] Performance threshold alerts
- [ ] Long-term trend analysis
- [ ] Comparative analysis between runs

---

**Last Updated**: 2025-12-11  
**Maintainer**: ATA Observability Team  
**Dashboard Version**: ata-logs-monitoring v3
