# Crashes Feature - Verbose Logging Analysis

## Summary
The crashes feature generates excessive logs in Elasticsearch, primarily from:
1. Coordinator penetration filter processing
2. Metrics calculator data filtering  
3. Decision engine rule evaluation

## Detailed Analysis

### 1. Crashes Workflow Coordinator (`shared/ATA/orchestration/coordinators/crashes_workflow_coordinator.py`)

#### High-Volume Logs (per VTC):
- **Line 543**: `self.logger.debug(f"Fetching crashes data for version {version} with penetration {penetration}")`
  - Frequency: 2x per VTC (base + compare)
  - Volume: ~50 bytes per log
  - **Recommendation**: Comment out - not needed in ES

- **Lines 563-570**: Data format detection logs
  ```python
  self.logger.info(f"Fetched crashes data for {version}: {len(data)} documents (list format)")
  self.logger.info(f"Fetched crashes data for {version}: {data.shape[0]} rows (DataFrame format)")
  ```
  - Frequency: 2x per VTC  
  - **Recommendation**: Comment out - internal format details

- **Line 734**: JSON dump of penetration mapping
  ```python
  self.logger.debug(json.dumps({"event": "penetration_mapping", "vtc_id": ..., "base": ..., "compare": ...}))
  ```
  - Frequency: 1x per VTC
  - Volume: ~200-500 bytes (contains full filter arrays)
  - **Recommendation**: Comment out - redundant with log_operation calls

- **Lines 957-977**: Large JSON dump with data_filtered event
  ```python
  self.logger.info(json.dumps({"event": "data_filtered", "vtc_id": ..., "results": {...}}))
  ```
  - Frequency: 1x per VTC
  - Volume: ~300-800 bytes (contains counts, versions, filters)
  - **Recommendation**: Keep summary counts only, remove JSON dump

- **Lines 1097-1126**: `log_operation("penetration_context_resolved", details={...})`
  - Frequency: 1x per VTC
  - Volume: ~400-700 bytes (full filter context)
  - **Recommendation**: Comment out - too detailed for ES

- **Lines 1148-1173**: `log_operation("penetration_filters_built", details={...})`
  - Frequency: 1x per VTC
  - Volume: ~400-700 bytes (duplicate of above)
  - **Recommendation**: Comment out - redundant

### 2. Crashes Metrics Calculator (`shared/ATA/business_logic/crashes/metrics_calculator.py`)

#### High-Volume Logs (per VTC):
- **Lines 180-196**: Debug log at metrics calculation start
  ```python
  self.logger.debug("calculate_metrics_start", event="calculate_metrics_start", vtc_id=vtc_id, 
                    data_counts={...}, versions={...})
  ```
  - Frequency: 1x per VTC
  - Volume: ~200-300 bytes
  - **Recommendation**: Comment out - too verbose for ES

- **Line 456**: Penetration filter resolution log
  ```python
  self.logger.debug("Resolved penetration filters", extra={"vtc_id": ..., "base_filters": ..., ...})
  ```
  - Frequency: 1x per VTC
  - Volume: ~300-500 bytes (full filter payloads)
  - **Recommendation**: Comment out - redundant with coordinator logs

- **Line 513**: Pre-fetched data log
  ```python
  self.logger.debug(f"[CRASHES_FIX] Using pre-fetched data: {len(base_raw_data)} base, ...")
  ```
  - Frequency: 1x per VTC
  - **Recommendation**: Comment out - debug artifact

- **Lines 1059-1081**: Per-document filter diagnostics in `_filter_input_documents`
  ```python
  self.logger.info("Crashes input filter summary", extra={"stage": ..., "rows_before": ..., ...})
  ```
  - Frequency: 2x per VTC (base + compare)
  - Volume: ~200-400 bytes each (includes before/after groups)
  - **Recommendation**: Comment out - too granular for ES

### 3. Crashes Decision Engine (`shared/ATA/business_logic/crashes/decision_engine.py`)

#### High-Volume Logs (per marker per VTC):
- **Lines 251-280**: Simplified decision logic debug logs
  ```python
  self.logger.debug(f"Simplified decision: Go (negligible rate: {compare_metrics:.4f}% < 0.05%)")
  self.logger.debug(f"Simplified decision: No Go (base_affected_count = 0, new crashes)")
  # ... more variations
  ```
  - Frequency: 1x per crash marker (could be 10-100+ per VTC)
  - Volume: ~100-200 bytes per marker
  - **Recommendation**: Comment out all except final decision

- **Lines 353-438**: 3-sigma SQL rule matching logs
  ```python
  self.logger.debug(f"CRASHES SQL RULE 1 [No Go] - Date Wise: 3-sigma exceeded (...), ...")
  self.logger.debug(f"CRASHES SQL RULE 2 [Go]: Ultra low crash rate (...)")
  # ... 4 different rule logs per marker
  ```
  - Frequency: 1x per crash marker (10-100+ per VTC)
  - Volume: ~200-400 bytes per marker (detailed rule explanation)
  - **Recommendation**: Comment out all rule detail logs

### 4. Hierarchical Reconstructor (`shared/ATA/business_logic/crashes/hierarchical_reconstructor.py`)

This file uses a custom `log()` method that checks for logger existence, so it's less problematic. Logs are minimal.

## Recommendations by Priority

### Priority 1: Comment Out (Highest Volume)
1. Decision engine rule-level debug logs (lines 251-280, 353-438) - **PER MARKER**
2. Metrics calculator filter diagnostics (lines 1059-1081) - Large payloads
3. Coordinator penetration operation logs (lines 1097-1173) - Redundant details

### Priority 2: Comment Out (Medium Volume)  
4. Coordinator JSON dumps (lines 734, 957-977)
5. Metrics calculator debug logs (lines 180-196, 456, 513)
6. Coordinator data format logs (lines 563-570)

### Priority 3: Keep But Simplify
7. Keep final decision summary (already at INFO level)
8. Keep high-level metrics calculation success/failure
9. Keep VTC processing start/complete (already minimal)

## Estimated Impact

**Current Volume per VTC (100 crash markers)**:
- Coordinator: ~2-3 KB
- Metrics Calculator: ~1-2 KB  
- Decision Engine: ~10-20 KB (100 markers × 200 bytes each)
- **Total**: ~15-25 KB per VTC

**After Suppression**:
- Coordinator: ~0.5 KB
- Metrics Calculator: ~0.3 KB
- Decision Engine: ~0.2 KB
- **Total**: ~1 KB per VTC
- **Reduction**: ~90-95%

## Implementation Plan

1. Comment out all Priority 1 logs (decision engine per-marker logs)
2. Comment out all Priority 2 logs (coordinator/calculator verbose logs)
3. Keep essential INFO-level summary logs
4. Add comment explaining why logs are suppressed: `# Too verbose for CloudWatch - logged in ES via OTEL`
