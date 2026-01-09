# ATA Observability Layer

Unified observability for ATA with configurable attribute registry, automatic correlation context propagation, and Elasticsearch mapping generation.

## Core Components

### Logging & Tracing
- **`generic_otel_config.py`**: Logging/tracing configuration using AWS Powertools logger for stdout/CloudWatch and OTLP exporters for traces and logs. All correlation fields (feature, partner, platform, versions, run_id, etc.) are attached for Elasticsearch/Grafana searchability.
- **`performance_profiler.py`**: Profiling utilities (timers, DB ops, pipeline stage metrics) with optional emission through the unified logger path.

### Attribute Registry System
- **`config/otel_attributes.yaml`**: Single source of truth for all OTEL attributes. Defines attribute names, types, descriptions, and target destinations (log/marker/both).
- **`otel_attribute_registry.py`**: Python class that loads the YAML registry, validates attributes, and provides query methods (`get_attributes_for_feature()`, `generate_es_mapping()`).
- **`ata_context_builder.py`**: Unified context builder that aggregates context from Lambda event, VTC entry, and Lambda context into a flat dictionary for consistent log enrichment.
- **`es_mapping_generator.py`**: CLI script that auto-generates Elasticsearch mapping JSON from the YAML registry.

## Architecture Overview

```
Lambda Handler (src/app.py)
    ↓
build_ata_context() → Builds unified context with ALL correlation fields
    ↓
set_ata_context(**context) → Sets ContextVars (auto-propagates to all logs)
    ↓
┌─────────────────────────────────────────────────────────────┐
│ All logs automatically include correlation context:          │
│ - run_id, feature, partner, platform, compare_date         │
│ - base_version, compare_version, release_type, penetration  │
│ - lambda_request_id, device_counts, etc.                   │
└─────────────────────────────────────────────────────────────┘
    ↓
Workflow Coordinators → set_vtc_context() for VTC-specific context
    ↓
Feature Modules → All logs have full correlation context
    ↓
emit_marker_result() → Emits marker decisions with complete context
    ↓
OTEL Layer → Exports to OTLP → Elasticsearch → Grafana Dashboards
```

## Usage

### Basic Logging (Automatic Context)

```python
from src.utils.logger import logger, log_operation

# All logs automatically include correlation context set in Lambda handler
logger.info("Processing VTC entry", extra={"vtc_count": 42})

log_operation("Data fetch complete", details={"query_count": 3})
```

### Building Context in Lambda Handler

```python
from shared.ATA.observability.ata_context_builder import build_ata_context
from otel_lambda.ata_context import set_ata_context

# In src/app.py lambda_handler
context_dict = build_ata_context(
    event=event,
    lambda_context=context,
    feature=event.get('feature'),
)
set_ata_context(**context_dict)
```

### Setting VTC-Specific Context

```python
from src.utils.logger import set_vtc_context

# In workflow coordinators when processing VTC entries
set_vtc_context(vtc_entry, feature="crashes")

# All subsequent logs include VTC correlation fields
logger.info("Analyzing VTC")  # Automatically includes run_id, versions, etc.
```

### Emitting Marker Results

```python
from shared.ATA.observability.generic_otel_config import emit_marker_result

# Marker results include ALL correlation fields automatically
emit_marker_result(
    marker_data={
        "marker_name": "app_crash",
        "decision": "Go",
        "base_percentage": 0.5,
        "compare_percentage": 0.3,
    },
    vtc_context=vtc_context,  # Built via build_vtc_context()
)
```

### Querying the Attribute Registry

```python
from shared.ATA.observability.otel_attribute_registry import get_attribute_registry

registry = get_attribute_registry()

# Get attributes for a specific feature
attrs = registry.get_attributes_for_feature("crashes", target="marker")

# Validate attributes against registry
validation = registry.validate_attributes(context_dict, feature="crashes")
if validation["errors"]:
    logger.warning(f"Invalid attributes: {validation['errors']}")

# Generate ES mapping
mapping = registry.generate_es_mapping(target="both")
```

### Generating ES Mapping

```bash
# Regenerate ES mapping from YAML registry
python -m shared.ATA.observability.es_mapping_generator

# With custom output path
python -m shared.ATA.observability.es_mapping_generator --output /path/to/mapping.json

# Show statistics without writing
python -m shared.ATA.observability.es_mapping_generator --dry-run

# Compare with existing mapping
python -m shared.ATA.observability.es_mapping_generator --compare
```

## Adding New Attributes

### Step 1: Update YAML Registry

Edit `shared/ATA/observability/config/otel_attributes.yaml`:

```yaml
attribute_groups:
  your_new_group:
    - name: your_attribute
      type: keyword
      description: "Your attribute description"
      target: [log, marker]
      required: false
```

### Step 2: Regenerate ES Mapping

```bash
python -m shared.ATA.observability.es_mapping_generator
```

Or push to main - GitHub Actions workflow `.github/workflows/sync_otel_config.yml` will auto-sync the mapping.

### Step 3: Use in Code

```python
# The attribute is now available for all features
logger.info("Message", extra={"your_attribute": "value"})

# Or add feature-specific attributes
feature_overrides:
  your_feature:
    extra_attributes:
      - name: feature_specific_attr
        type: double
        description: "Feature-specific metric"
```

## Design Notes

### Deterministic Resource Attributes
- `service.name`, `service.namespace`, `service.version`, `deployment.environment` are sourced from environment variables.
- ECS 8.17 compliance for standardized field naming.

### Fail-Closed Initialization
- If OTLP endpoint is configured but OTEL dependencies are missing or exporter init fails, initialization raises (no silent downgrade).
- This prevents partial observability in production.

### Context Propagation via ContextVars
- Python `contextvars` automatically propagates correlation context to all threads and child calls.
- Setting context once in `app.py` ensures all logs (including from feature coordinators) have the context.
- No changes needed for the 29 feature coordinators in `shared/ATA/orchestration/coordinators/`.

### Flat JSON Structure
- All correlation fields are at the top level of marker result logs (no nesting).
- Enables simple filtering in Grafana dashboards (e.g., `base_version: "v1.0.0"`).

### Auto-Sync Configuration
- GitHub Actions workflow automatically regenerates ES mapping when `otel_attributes.yaml` changes.
- Single source of truth: YAML registry drives ES mapping, Python code, and Grafana dashboards.

## Environment Variables

### Required for OTEL Export
- `OTEL_EXPORTER_OTLP_ENDPOINT`: OTLP endpoint (e.g., `https://oaas-otel-dev.comcast.net:4319/`)
- `OTEL_SERVICE_NAME`: Service name (e.g., `ata-crashes`)
- `OTEL_SERVICE_NAMESPACE`: Service namespace (default: `ata`)

### Optional OTEL Configuration
- `OTEL_EXPORTER_OTLP_HEADERS`: Optional headers for OTLP exporters (e.g., `Authorization=Basic ...`)
- `OTEL_SERVICE_VERSION`: Service version
- `ENVIRONMENT`: Deployment environment (production, development)
- `ENABLE_MARKER_OTEL_EXPORT`: Enable per-marker result export (set to `true` or `1`)

### Logging Configuration
- `LOG_LEVEL`: Base logger level for OTEL intake (default: INFO)
- `CLOUDWATCH_LOG_LEVEL`: CloudWatch stdout handler level (default: same as LOG_LEVEL). Set to WARNING to suppress INFO/DEBUG from CloudWatch while OTEL captures everything.

### Database
- `MONGO_URI`: MongoDB/DocumentDB connection string (e.g., `mongodb://localhost:27017/local-test`)

## File Structure

```
shared/ATA/observability/
├── config/
│   └── otel_attributes.yaml      # Attribute registry (single source of truth)
├── ata_context_builder.py          # Unified context builder
├── es_mapping_generator.py         # ES mapping CLI generator
├── generic_otel_config.py          # Logging/tracing configuration
├── otel_attribute_registry.py      # Registry loader/validator
├── otel_status_checker.py          # OTEL layer status utilities
├── performance_profiler.py         # Profiling decorators
└── README.md                       # This file
```

## Marker Result JSON Structure

```json
{
  "message": "ATA marker result",
  "log_type": "marker_result",

  // Primary correlation fields (flat, for filtering)
  "run_id": "run-12345",
  "feature": "crashes",
  "partner": "comcast",
  "platform": "SCXI11BEI",
  "compare_date": "2024-11-14",

  // Version correlation - ALL in one flat JSON
  "base_version": "v1.0.0",
  "compare_version": "v1.1.0",
  "release_type": "post",
  "comparison_type": "standard",
  "penetration": "I1",
  "base_device_count_total": 50000,
  "compare_device_count_total": 52000,

  // Marker-specific data
  "marker_name": "app_crash",
  "decision": "Go",
  "base_percentage": 0.5,
  "compare_percentage": 0.3,
  "threshold": 1.5,
  "std_dev": 0.3,
  "percentage_diff": -0.2,

  // ECS standard fields
  "service_name": "ata-crashes",
  "event_kind": "event",
  "log_level": "info"
}
```

## Troubleshooting

### Check OTEL Layer Status
```python
from shared.ATA.observability.otel_status_checker import log_otel_status
log_otel_status()  # Prints status to stdout
```

### Validate Attributes
```python
from shared.ATA.observability.otel_attribute_registry import get_attribute_registry
registry = get_attribute_registry()
validation = registry.validate_attributes(your_context, feature="crashes")
print(validation)  # Shows errors, warnings, unknown attributes
```

### Verify ES Mapping
```bash
# Show mapping statistics
python -m shared.ATA.observability.es_mapping_generator --dry-run

# Compare with existing mapping
python -m shared.ATA.observability.es_mapping_generator --compare
```
