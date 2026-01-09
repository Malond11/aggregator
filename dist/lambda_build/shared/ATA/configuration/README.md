# ATA Configuration Hub

> Central source of truth for feature pipeline definitions, dynamic decision modes, hierarchical schema, and deployment cohort (penetration) mappings.

## Purpose

This directory drives the configuration‑first execution model of ATA. It decouples feature behavior from code by declaring:

- Pipeline step orchestration (order, dependencies, error policies)
- Dynamic time window & decision mode strategies (`decision_modes`)
- Hierarchical metric structures (multi‑level aggregation)
- Penetration / cohort normalization (`penetration_map.json`)
- Data & validation requirements per feature
- Parity/version statements for feature evolution tracking

## Directory Map

```text
configuration/
  app/                # (Reserved / future app-global settings)
  pipelines/          # Feature pipeline JSON definitions
  mappings/           # Cross-feature normalization maps (penetration_map.json)
  schemas/            # JSON schemas (hierarchical_schema.json)
  README.md           # This documentation
```

## Core Concepts

| Concept | File(s) | Role |
|---------|---------|------|
| Pipeline Config | `pipelines/*.json` | Declares steps, parameters, dynamic modes |
| Decision Modes | inside each pipeline JSON | Release-type keyed time window logic |
| Hierarchical Metrics | `schemas/hierarchical_schema.json` | Multi-depth parameter & metric nesting |
| Penetration Mapping | `mappings/penetration_map.json` | Normalizes deployment cohort labels |
| Validation & Requirements | per pipeline (`data_requirements`, `validation`) | Enforces data and quality constraints |
| Parity Statement | optional `parity_statement` | Documents alignment to reference feature |

## Pipeline Configuration Schema (Composite)

A superset of observed fields across existing configs:

```jsonc
{
  "description": "Human-readable summary",
  "feature_name": "optional canonical feature id",
  "hierarchical_enabled": false,                 // legacy flag (some features)
  "decision_modes": {
    "pre": {"algorithm": "simplified", "affected_device_count_window": 60, "statistical_analysis_window": 15},
    "post": {"algorithm": "3sigma", "affected_device_count_window": 1, "statistical_analysis_window": 15},
    "default": {"algorithm": "simplified", "affected_device_count_window": 1, "statistical_analysis_window": 15}
  },
  "decision_mode_field": "release_type",        // VTC field used to select mode
  "hierarchical_settings": {                     // when hierarchical metrics are enabled
    "enabled": true,
    "max_depth": 4,
    "path_separator": "/",
    "aggregation_mode": "conservative",
    "preserve_structure": true,
    "levels": {"0": "speed_metric", "1": "performance_tier", "2": "regional_breakdown"}
  },
  "parameters": {                                // Feature thresholds & flags
    "CIR_THRESHOLD": 5.0,
    "CONFIG_ATA_STD_MULTIPLIER": 3.0,
    "CONFIG_ATA_MIN_DEVICE_THRESHOLD": 0,
    "use_separated_workflow": true,
    "enable_data_validation": true
  },
  "pipeline": [                                  // Ordered execution steps
    {
      "step_name": "calculate_metrics",
      "description": "Calculates metrics for base/compare versions",
      "module": "shared.ATA.business_logic.cir.metrics_calculator",
      "class": "CirMetricsCalculator",
      "method": "calculate_metrics_separated",
      "dependencies": ["data_fetcher", "logger"],
      "inputs": ["base_raw_data", "compare_raw_data", "compare_date", "partner", "vtc_entry", "pipeline_parameters"],
      "outputs": ["metrics_result"],
      "error_policy": "fail",                   // fail | continue
      "metadata": {"supports_percentage_statistics": true}
    },
    {
      "step_name": "apply_decision_rules",
      "module": "shared.ATA.business_logic.cir.decision_engine",
      "class": "CirDecisionEngine",
      "method": "calculate_decision_for_all_markers",
      "inputs": ["metrics_result", "pipeline_parameters"],
      "outputs": ["final_analysis_results"],
      "error_policy": "fail"
    }
  ],
  "workflow_coordinator": {                      // Optional specialized coordinator
    "class": "CirWorkflowCoordinator",
    "module": "shared.ATA.orchestration.coordinators.cir_workflow_coordinator",
    "features": ["separated_data_fetching", "validation_enforcement"]
  },
  "data_requirements": {
    "collections": ["daily_metrics", "vtc"],
    "fields_required": {
      "daily_metrics": ["metrics_date", "attributes", "parameters", "feature"],
      "vtc": ["base_version", "compare_version"]
    },
    "time_range": "dynamic_based_on_release_type"
  },
  "validation": {
    "data_separation": true,
    "zero_count_filtering": true,
    "duplicate_handling": "first_value",
    "missing_data_policy": "warn_and_continue"
  },
  "parity_statement": {
    "reference_feature": "all_issues_error_compare",
    "parity_version": "1.0.0",
    "parity_components": ["data_separation"],
    "differences": ["Uses absolute CIR threshold"]
  }
}
```

### Step Object Fields

| Field | Purpose | Notes |
|-------|---------|-------|
| step_name | Unique identifier | Must be stable for logging & tracing |
| module | Python import path | Should map to `shared.ATA.business_logic.<feature>.…` |
| class | Class containing method | Stateless preferred |
| method | Callable executed | Should not mutate global state |
| dependencies | Service names from registry | e.g. `data_fetcher`, `logger`, `connection_manager` |
| inputs | Context keys required | Provided by earlier steps or orchestration context |
| outputs | Context keys produced | Added back to context for later steps |
| error_policy | Failure behavior | `fail` aborts pipeline step; `continue` logs warning |
| metadata | Optional capabilities | Used by specialized coordinators or optimization |

## Hierarchical Schema

Defined in `schemas/hierarchical_schema.json` supporting up to five nested levels with a consistent `metricsObject` at every node:

```jsonc
{
  "metrics": {
    "device_reported": 123,
    "total_reported": 456,
    "metrics_percentage": 27.0,
    "metrics_average": 12.3,
    "metrics_sum": 987.6,
    "decision": "Go"
  },
  "levelone": [ { "parameter": "tierA", "metrics": {"device_reported": 10} } ]
}
```

Usage Guidance:

- Keep depth < `max_depth` (configured per feature)
- Preserve structural integrity (`preserve_structure: true`) for consistent traversal
- Provide aggregation strategy (conservative / optimistic / neutral) in feature parameters or hierarchical settings

## Penetration Mapping

`mappings/penetration_map.json` normalizes cohort identifiers (xconf groups) so pipeline logic treats variants consistently.

Excerpt:

```json
{
  "penetration_map": {
    "PI30": "pi30",
    "ILKG": "internals_lkg",
    "LKG": "general_population"
  }
}
```

Guidelines:

- Map all uppercase or legacy codes to a single canonical snake_case form
- Avoid collisions (two distinct cohorts mapping to identical target unless intentional merge)
- Document new mappings in CHANGELOG when analysis semantics change

## Naming Conventions

| Item | Convention | Example |
|------|------------|---------|
| Feature config file | snake_case | `speed_test.json` |
| Step names | lower_snake_case verbs | `calculate_metrics`, `apply_decision_rules` |
| Parameters | UPPER_SNAKE for constants / thresholds | `CIR_THRESHOLD`, `CONFIG_ATA_STD_MULTIPLIER` |
| Dynamic flags | lower_snake_case booleans | `enable_data_validation` |
| Metadata keys | lower_snake_case | `supports_percentage_statistics` |

## Versioning & Parity

Use `parity_statement` to record alignment to a reference feature and enumerate intentional differences. Increment `parity_version` when logic reaches a new equivalence milestone.

## Validation & Fallback Order

1. Attempt `pipelines/<feature>.json`
2. Fallback to `pipelines/legacy.json`
3. Minimal default (internal) if both missing or invalid (logs warning)

Configuration validation checks:

- JSON syntax
- Mandatory keys (`description`, `pipeline`)
- Step structural integrity
- Decision modes completeness (`default` required)
- Module import viability (logged; may mark step recoverable)

## Extending Configuration (Checklist)

1. Create new file in `pipelines/`.
2. Add `decision_modes` if release-type specific windows needed.
3. (Optional) Add `hierarchical_settings` for multi-level metrics.
4. Define clear `parameters` with thresholds & flags.
5. Specify steps with minimal dependencies first (promote reuse).
6. Include `data_requirements` & `validation` for resilience.
7. Add `parity_statement` if migrating from existing feature.
8. Write scenario tests (success + failure paths).
9. Update top-level README cross-links if substantial new pattern introduced.

## Security Considerations

- Do not store secrets or credentials in JSON configs.
- Validate numeric thresholds server-side before use (avoid extremely large multipliers).
- Treat unrecognized fields as non-executable metadata (no dynamic code eval).

## Examples

### Minimal Feature Config

```json
{
  "description": "Example minimal feature",
  "parameters": {"THRESHOLD": 1.5},
  "pipeline": [
    {"step_name": "calculate_metrics", "module": "shared.ATA.business_logic.example.metrics_calculator", "class": "ExampleMetricsCalculator", "method": "calculate", "inputs": ["raw_data"], "outputs": ["metrics_result"], "error_policy": "fail"},
    {"step_name": "apply_decision_rules", "module": "shared.ATA.business_logic.example.decision_engine", "class": "ExampleDecisionEngine", "method": "decide", "inputs": ["metrics_result"], "outputs": ["final_analysis_results"], "error_policy": "fail"}
  ]
}
```

### Advanced Hierarchical Feature (Excerpt)

```json
{
  "description": "Speed Test Analysis Pipeline",
  "hierarchical_settings": {"enabled": true, "max_depth": 4, "aggregation_mode": "conservative"},
  "decision_modes": {"pre": {"algorithm": "simplified", "affected_device_count_window": 60, "statistical_analysis_window": 15}, "default": {"algorithm": "simplified", "affected_device_count_window": 1, "statistical_analysis_window": 15}},
  "parameters": {"sigma_multiplier": 3.0, "min_device_count": 0},
  "pipeline": [ {"step_name": "calculate_metrics", "module": "shared.ATA.business_logic.speed_test.metrics_calculator", "class": "SpeedTestMetricsCalculator", "method": "calculate_metrics", "inputs": ["raw_data"], "outputs": ["metrics_result"], "error_policy": "fail"} ]
}
```

## Troubleshooting

| Symptom | Cause | Remedy |
|---------|-------|--------|
| Pipeline aborts early | Step `error_policy: fail` triggered | Inspect logs (correlation_id) & fix inputs or module path |
| Missing dynamic windows | `decision_modes` absent or malformed | Add `default` and mode-specific entries |
| Hierarchical data flattened | `preserve_structure` false or not set | Enable `preserve_structure` in `hierarchical_settings` |
| Penetration mismatch | Cohort not mapped | Add mapping entry & deploy |
| Unexpected thresholds applied | Old config cached | Clear cache / force redeploy, verify parameters |

## Future Improvements

- Formal JSON Schema for pipeline & parity_statement
- Config diff tool for deployment validation
- Declarative retry policies per step
- Configuration provenance (signed commit hash embedding)
- Hierarchical aggregation strategy plugins

## Cross-Links

- Top-level architecture: `shared/ATA/README.md`
- Data access layer details: `shared/ATA/data_layer/README.md`

---

For questions or proposing schema changes, open a PR with updated README sections and include justification in the description.
