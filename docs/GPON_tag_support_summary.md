# GPON Tag Support Implementation Specification

## Overview

This specification defines how to implement tag-qualified penetration support (e.g., GPON) in the ATA system. Tags are case-sensitive suffixes (e.g., `_GPON`) appended to penetration identifiers to isolate specific cohorts without treating them as combined penetrations.

## 1. Configuration Layer

### File: `shared/ATA/configuration/mappings/penetration_map.json`

**Add tag types to configuration:**

```json
{
    "penetration_map": { ... },
    "sub_types": ["ewan", "mapt", "pod", "fdx"],
    "tag_types": ["gpon"]
}
```

**Requirements:**

- Tag tokens are stored as lowercase strings in config
- Multiple tag types can be defined as an array
- Tags are distinct from sub-types (different semantic meaning)

## 2. Penetration Utilities Layer

### File: `shared/ATA/orchestration/penetration_utils.py`

**Implement tag type management functions:**

```python
# Cache and load tag types
_TAG_TYPES: Optional[Set[str]] = None
_TAG_TYPE_CONFIG_AVAILABLE: Optional[bool] = None
_UNRECOGNIZED_TAGTYPE_LOG: Set[str] = set()

def load_tag_types() -> Set[str]:
    """Return configured tag types as uppercase set."""
    # Load from config, convert to uppercase for case-insensitive matching
    # Cache result in _TAG_TYPES global

def is_tag_type_config_available() -> bool:
    """Return True when at least one tag type is configured."""

def normalize_tag_type(raw: Optional[str]) -> Optional[str]:
    """Normalize and validate a tag type token.
    
    Returns:
        Uppercase tag type if valid, None otherwise
    
    Side effects:
        Logs unrecognized tags to _UNRECOGNIZED_TAGTYPE_LOG (once per token)
        Emits PENETRATION_TAGTYPE_UNRECOGNIZED telemetry
    """
```

**Implement tag token detection and construction:**

```python
def is_tag_qualified_token(token: Optional[str]) -> bool:
    """Return True when token ends with _<TAG> where TAG is a known tag type.
    
    Example: "general_population_GPON" -> True (if gpon is configured)
    """
    # Split on last underscore
    # Validate suffix against normalized tag types

def build_tag_qualified_tokens(components: Iterable[str], tag: str) -> List[str]:
    """Append uppercase tag suffix to each component.
    
    Args:
        components: Base penetration identifiers
        tag: Raw tag name (will be normalized to uppercase)
    
    Returns:
        List of suffixed tokens (e.g., ["general_population_GPON"])
    """
```

**Update filter building logic in `build_penetration_filter_sets()`:**

```python
def build_penetration_filter_sets(
    vtc_entry: Optional[Dict[str, Any]],
    strategy_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, List[str]]:
    """Build penetration filters respecting tag precedence.
    
    Tag Precedence Rules:
    1. Tags take precedence over sub-types when both present
    2. Tag-qualified tokens skip combined penetration logic
    3. Tag suffixes use uppercase (e.g., _GPON) for case preservation
    
    VTC Enrichment (mutates vtc_entry):
        - _penetration_tag_active: bool
        - _penetration_tag_type: str (uppercase)
        - _normalized_tag_type: str (alias for compatibility)
    
    Telemetry:
        Emits PENETRATION_TAG_QUALIFICATION with:
        - tag_name, tag_active, base/compare filters
        - token_count, tokens_truncated
        - tag_config_available
    """
    # Extract tag_name from VTC
    # Normalize via normalize_tag_type()
    # Build tag-qualified tokens for base/compare
    # Store metadata on vtc_entry
    # Emit telemetry
    # Return filter sets with tag metadata
```

**Token limit enforcement:**

Apply `_apply_subtype_token_limit()` to tag-qualified tokens using tag name as limit_token (max 12 tokens).

**Update helper functions:**

```python
def _strip_all_known_tag_suffixes(value: Optional[str]) -> str:
    """Remove all known tag suffixes from a penetration token."""
    # Use _strip_suffix_tokens with load_tag_types()

def get_component_filter_sequence(...) -> List[Dict[str, Any]]:
    """Include tag_type field in component metadata."""
    # Add "tag_type": tag_name to each component dict
```

## 3. Data Layer

### File: `shared/ATA/data_layer/data_fetcher.py`

**Implement tag token collection:**

```python
@staticmethod
def _collect_tag_tokens(values: Optional[Union[str, Sequence[Any]]]) -> List[str]:
    """Extract tag-qualified tokens preserving original case.
    
    Returns:
        Unique list of tokens matching is_tag_qualified_token()
    """
```

**Update `_inject_penetration_filter()` method:**

```python
def _inject_penetration_filter(
    self,
    base_query: Dict[str, Any],
    effective_penetration: Optional[Union[str, Sequence[Any]]],
    *,
    context: str,
    run_id: Optional[Union[str, Sequence[Any]]] = None,
) -> bool:
    """Inject xconf_group filter respecting tag qualification.
    
    Tag Handling Priority:
    1. Check for tag tokens via _collect_tag_tokens()
    2. If tags found, use them directly (case-sensitive)
    3. Otherwise, fall back to subtype/standard normalization
    
    Query Construction:
        Single token: base_query["xconf_group"] = token
        Multiple: base_query["xconf_group"] = {"$in": tokens}
    """
```

**Apply to all query methods:**
- `fetch_daily_metrics_data()`
- `fetch_daily_metrics_bulk()`
- `fetch_daily_metrics_bulk_raw()`
- `fetch_device_counts_batch()`
- `fetch_vtc_entries()`

**Data normalization columns:**

When processing daily_metrics documents, emit normalized columns:
```python
row_data = {
    "xconf_group": raw_penetration,  # Original from DB
    "xconf_group_original": raw_penetration,
    "xconf_group_normalized": normalized_penetration_lower,  # Normalized lowercase
    # ... other fields
}
```

## 4. Orchestration Layer

### File: `shared/ATA/orchestration/penetration_orchestrator.py`

**Update `prepare_penetration_context()` method:**

```python
def prepare_penetration_context(
    self,
    vtc_entry: Dict[str, Any],
    parameters: Dict[str, Any],
) -> PenetrationContext:
    """Build penetration context with tag support.
    
    Extracts and normalizes:
        - tag_name from vtc_entry["tag_name"]
        - Sets tag_active = bool(normalized_tag_name)
    
    Pipeline parameters injected:
        - penetration_tag_type: str
        - penetration_tag_active: bool
        - penetration_tag_type_v1: str (alias)
        - penetration_tag_active_v1: bool (alias)
    
    Returns PenetrationContext with:
        - tag_name: Optional[str]
        - tag_active: bool
        - base_filters/compare_filters (tag-qualified if applicable)
    """
```

### File: `shared/ATA/orchestration/workflow_coordinator.py`

**Update VTC processing context builders:**

In `_prepare_initial_context()` and `_prepare_hierarchical_initial_context()`:

```python
# Extract tag metadata from penetration context
parameters['penetration_tag_type'] = pen_context.tag_name
parameters['penetration_tag_active'] = pen_context.tag_active
parameters['penetration_tag_type_v1'] = pen_context.tag_name  # Alias
parameters['penetration_tag_active_v1'] = pen_context.tag_active

# Include in shared context metadata
shared_metadata = {
    "penetration_tag_type": pen_context.tag_name,
    "penetration_tag_active": pen_context.tag_active,
    # ... other fields
}
```

### Feature Coordinators

**All feature coordinators must propagate tag metadata:**

Files to update:

- `shared/ATA/orchestration/coordinators/speed_test_coordinator.py`
- `shared/ATA/orchestration/coordinators/crashes_coordinator.py`
- `shared/ATA/orchestration/coordinators/web_config_coordinator.py`
- `shared/ATA/orchestration/coordinators/app_errors_coordinator.py`
- `shared/ATA/orchestration/coordinators/all_issues_coordinator.py`
- `shared/ATA/orchestration/coordinators/unscheduled_reboots_coordinator.py`
- (All other feature coordinators)

**Pattern to implement:**

```python
# Extract tag metadata from parameters
tag_type = parameters.get('penetration_tag_type')
tag_active = parameters.get('penetration_tag_active', False)

# Pass through to component iteration
context_metadata = {
    'penetration_tag_type': tag_type,
    'penetration_tag_active': tag_active,
    # ... other fields
}

# Log tag qualification when active
if tag_active:
    self.logger.info(
        f"Processing with tag qualification: {tag_type}",
        extra={"tag_type": tag_type, "run_id": run_id}
    )
```

## 5. Result Schema Layer

### File: `shared/ATA/ata_result_schema.py`

**Current State:**

Tag metadata is **NOT** currently persisted in result documents. Tags are only tracked in:

- VTC entries (`_penetration_tag_type`, `_penetration_tag_active`)
- Pipeline parameters during execution
- Coordinator logs

**To Implement Tag Persistence (Optional):**

If tag metadata should be stored in result documents:

```python
@classmethod
def create_ata_result_document(
    cls,
    sample_daily_metrics_doc: Dict,
    vtc_entry: Dict,
    attributes: Dict,
    parameters: Dict,
    analysis_date: str = None,
) -> Optional[Dict]:
    """Create result document with optional tag metadata.
    
    Add tag fields to result document:
    """
    result = {
        # ... existing fields ...
        "attributes": attributes,
        "parameters": parameters,
    }
    
    # Optional: Add tag metadata from VTC
    if vtc_entry.get('_penetration_tag_active'):
        result['penetration_tag_type'] = vtc_entry.get('_penetration_tag_type')
        result['penetration_tag_active'] = True
        result['penetration_tag_type_v1'] = vtc_entry.get('_penetration_tag_type')
        result['penetration_tag_active_v1'] = True
    
    return result
```

**Note:** This is not currently implemented. Implement only if tag metadata persistence in `automated_threshold_analysis` collection is required.

## 6. Testing Requirements

### File: `tests/unit/test_penetration_orchestrator.py`

**Required test cases:**

```python
def test_prepare_penetration_context_with_tag_suffix():
    """Verify tag metadata propagates to context."""
    vtc_entry = {
        "base_penetration": "general_population",
        "tag_name": "gpon",
    }
    context = orchestrator.prepare_penetration_context(vtc_entry, {})
    
    assert context.tag_name == "GPON"
    assert context.tag_active is True
    assert context.base_filters == ["general_population_GPON"]
    assert context.pipeline_parameters["penetration_tag_type"] == "GPON"
    assert context.pipeline_parameters["penetration_tag_active"] is True

def test_iterate_penetration_components_applies_tag_suffix():
    """Verify tag suffixes apply to component iteration."""
    # Test component filtering with tag qualification
```

### Additional Test Files (Optional)

- `tests/unit/test_tag_qualified_queries.py` - DataFetcher query construction
- `tests/integration/test_gpon_end_to_end.py` - Full pipeline with GPON data

## 7. Implementation Checklist

When adding a new tag type (e.g., "fiber", "docsis4"):

- [ ] Add tag to `penetration_map.json` under `tag_types`
- [ ] Verify `load_tag_types()` caches new tag
- [ ] Test `normalize_tag_type()` with new tag value
- [ ] Confirm `is_tag_qualified_token()` detects `_<TAG>` suffix
- [ ] Verify `build_tag_qualified_tokens()` constructs correct format
- [ ] Test `DataFetcher._collect_tag_tokens()` extracts tokens
- [ ] Confirm `_inject_penetration_filter()` uses tag tokens directly
- [ ] Verify `PenetrationOrchestrator` propagates tag metadata
- [ ] Check all feature coordinators receive tag parameters
- [ ] Validate `PENETRATION_TAG_QUALIFICATION` telemetry emitted
- [ ] Add unit tests for new tag type
- [ ] Test with real VTC entries containing tag_name field
- [ ] Verify xconf_group queries use case-sensitive tag suffix
- [ ] (Optional) Implement result document tag persistence

## 8. Key Design Principles

1. **Case Sensitivity**: Tag suffixes are uppercase (e.g., `_GPON`), preserved through query pipeline
2. **Precedence**: Tags take priority over sub-types when both present in VTC
3. **No Combined Logic**: Tag-qualified tokens skip combined penetration splitting
4. **Telemetry**: Emit structured logs for tag qualification events
5. **Token Limits**: Apply 12-token limit to tag-qualified filter lists
6. **Immutability**: Tag configuration is cached at module load time
7. **Validation**: Unknown tags log once per unique token (suppress spam)
8. **Metadata Flow**: Tags propagate through VTC → orchestrator → coordinators → pipeline
9. **Schema Independence**: Result documents do not currently persist tag metadata

## 9. Example Data Flow

**Input VTC Entry:**

```json
{
  "run_id": "RUN123",
  "base_penetration": "general_population",
  "tag_name": "gpon",
  "platform": "SCXI11BEI",
  "partner": "cox"
}
```

**After `build_penetration_filter_sets()`:**

```json
{
  "_penetration_tag_active": true,
  "_penetration_tag_type": "GPON",
  "_resolved_base_penetrations": ["general_population_GPON"],
  "_resolved_compare_penetrations": ["general_population_GPON"]
}
```

**DataFetcher Query:**

```json
{
  "xconf_group": "general_population_GPON",
  "attributes.partner": "cox",
  "feature": "crashes"
}
```

**Pipeline Parameters:**

```json
{
  "penetration_tag_type": "GPON",
  "penetration_tag_active": true,
  "penetration_tag_type_v1": "GPON",
  "penetration_tag_active_v1": true
}
```

## 10. Troubleshooting

**Tag tokens not matching data:**

- Check `xconf_group` values in daily_metrics match expected case (`_GPON`)
- Verify tag is configured in `penetration_map.json`
- Check `PENETRATION_TAG_QUALIFICATION` logs for token construction

**Tags not detected:**

- Ensure VTC entry has `tag_name` field
- Verify `normalize_tag_type()` returns non-None value
- Check `_UNRECOGNIZED_TAGTYPE_LOG` for validation failures

**Filters return zero documents:**

- Confirm daily_metrics contains matching `xconf_group` values
- Verify case sensitivity (tags are uppercase in filters)
- Check DataFetcher logs for actual query sent to MongoDB
