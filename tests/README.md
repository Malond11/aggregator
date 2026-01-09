# ATA Testing Framework

Simple, file-based testing for ATA features. No artificial scenarios, no complex stubs - just real test data and error detection.

## Philosophy

Testing ATA should be straightforward:
1. Provide **VTC entries** (version comparisons to test)
2. Provide **daily metrics** for base and compare versions
3. Run ATA and catch any errors, mapping issues, or logic problems

**No go/nogo scenarios needed** - the test data itself defines what should happen. ATA processes it and reports any issues.

## Directory Structure

```
tests/
├── test_runner.py              # Main test runner
├── test_data/                  # Test data organized by feature
│   ├── common/                 # Shared VTC entries
│   │   └── vtc_2025-10-23_*.json
│   └── unscheduled_reboots/    # Feature-specific test data
│       ├── daily_metrics/
│       │   ├── daily_metrics_base_2025-10-23.json
│       │   └── daily_metrics_compare_2025-10-23.json
│       └── README.md           # Feature-specific test documentation
└── output/                     # Test results (generated)
```

## Test Data Format

### VTC Entry (Version to Compare)

Single VTC entry that defines the comparison:

```json
{
  "_id": "68fb5df6fc11f3b94728bc44",
  "run_id": "rdkb2025-10-23CGM4981COMComcast8.2p5s18.1p11s1DateWise_POD",
  "base_penetration": "LKG",
  "base_version": "CGM4981COM_8.2p5s1_PROD_sey",
  "base_version_date": "2025-10-23",
  "compare_version": "CGM4981COM_8.1p11s1_PROD_sey",
  "compare_version_date": "2025-10-23",
  "compare_date": "2025-10-23",
  "current_penetration": "EMP2_I2_PP2",
  "platform": "rdkb",
  "partner": "Comcast",
  "device_type": "CGM4981COM"
}
```

### Daily Metrics - Base Version

Single document with base version metrics (LKG/general_population):

```json
{
  "_id": "2caa7d68-4c0f-4a25-9701-4cf817f7ee07",
  "xconf_group": "general_population",
  "attributes": {
    "imageName": "CGM4981COM_8.2p5s1_PROD_sey",
    "partner": "comcast",
    "model": "CGM4981COM"
  },
  "metrics_date": "2025-10-23T00:00:00",
  "feature": "unscheduled_reboots",
  "parameters": {
    "power-on-reset": {
      "metrics": { "device_reported": 139939, ... }
    },
    "webpa-reboot": {
      "metrics": { "device_reported": 24403, ... }
    }
  }
}
```

### Daily Metrics - Compare Version

Array of documents for each penetration in the combined group:

```json
[
  {
    "xconf_group": "PP2",
    "attributes": { "imageName": "CGM4981COM_8.1p11s1_PROD_sey", ... },
    "parameters": { "power-on-reset": { "metrics": {...} } }
  },
  {
    "xconf_group": "I2",
    "attributes": { "imageName": "CGM4981COM_8.1p11s1_PROD_sey", ... },
    "parameters": { "unknown": { "metrics": {...} } }
  },
  {
    "xconf_group": "EMP2",
    "attributes": { "imageName": "CGM4981COM_8.1p11s1_PROD_sey", ... },
    "parameters": { "power-on-reset": { "metrics": {...} } }
  }
]
```

**Key Point:** When testing combined penetrations (e.g., `EMP2_I2_PP2`), split the data into separate documents for each component penetration. This tests the aggregation logic.

## Running Tests

### Single Feature

```bash
python tests/test_runner.py --feature unscheduled_reboots --date 2025-10-23
```

### All Features

```bash
python tests/test_runner.py --feature all --date 2025-10-23
```

### With Custom Paths

```bash
python tests/test_runner.py \
  --feature unscheduled_reboots \
  --date 2025-10-23 \
  --test-data-dir /path/to/test_data \
  --output-dir /path/to/output
```

## What Gets Tested

The test runner validates:

1. **Data Loading** - VTC and daily metrics load correctly
2. **Penetration Mapping** - Combined penetrations split and aggregate properly
3. **Version Matching** - Base/compare versions match between VTC and daily metrics
4. **Business Logic** - Metrics calculation, decision engine, schema processing
5. **Error Handling** - Graceful handling of missing data, invalid schemas
6. **Output Format** - Results match expected schema

## Test Output

### Console Output

```
================================================================================
Testing Feature: unscheduled_reboots
Compare Date: 2025-10-23
================================================================================

✓ Loaded 1 VTC entries from vtc_2025-10-23_a5c32794.json
✓ Loaded 1 base daily metrics from daily_metrics_base_2025-10-23.json
✓ Loaded 3 compare daily metrics from daily_metrics_compare_2025-10-23.json

================================================================================
✓ TEST PASSED: unscheduled_reboots
================================================================================
Summary: {'total_results': 1, 'stored_results': 1}
```

### Result Files

- **Individual Results**: `output/results_unscheduled_reboots_20250115_143022.json`
- **Test Summary**: `output/test_summary_20250115_143022.json`

## Creating Test Data for a New Feature

### Step 1: Create Feature Directory

```bash
mkdir -p tests/test_data/my_feature/daily_metrics
```

### Step 2: Create VTC Entry

Either create feature-specific VTC or use common VTC:

```bash
# Option 1: Feature-specific
tests/test_data/my_feature/vtc/vtc_2025-10-23.json

# Option 2: Common (shared across features)
tests/test_data/common/vtc_2025-10-23_abc123.json
```

### Step 3: Create Daily Metrics

**Base Version** (single document):
```bash
tests/test_data/my_feature/daily_metrics/daily_metrics_base_2025-10-23.json
```

**Compare Version** (array of documents for each penetration):
```bash
tests/test_data/my_feature/daily_metrics/daily_metrics_compare_2025-10-23.json
```

### Step 4: Document the Test

Create `tests/test_data/my_feature/README.md`:

```markdown
# My Feature Test Data

## Test Scenario

Testing version CGM_8.2 (base) vs CGM_8.1 (compare) for combined penetration I1_I2.

## Expected Behavior

- Base version shows 1000 devices with 50 errors (5% error rate)
- Compare split across I1 (10 devices, 1 error) and I2 (20 devices, 0 errors)
- Expected decision: GO (compare error rate lower than base)

## Data Details

- Base: general_population with comprehensive metrics
- Compare: I1 + I2 penetrations with split data
- Date: 2025-10-23
```

### Step 5: Run Test

```bash
python tests/test_runner.py --feature my_feature --date 2025-10-23
```

## Testing Combined Penetrations

For combined penetrations like `EMP2_I2_PP2`:

1. **VTC Entry**: Set `current_penetration: "EMP2_I2_PP2"`
2. **Base Metrics**: Single document with `xconf_group: "general_population"` or `"LKG"`
3. **Compare Metrics**: Separate documents for EACH penetration:
   - Document 1: `xconf_group: "EMP2"`
   - Document 2: `xconf_group: "I2"`
   - Document 3: `xconf_group: "PP2"`

This tests that ATA correctly:
- Recognizes the combined penetration
- Splits it into components
- Aggregates metrics across all components
- Handles missing data in some components

## Best Practices

### 1. Keep Test Data Minimal

Only include the fields needed for the test. Don't copy entire production documents.

### 2. One VTC Per Test

Each test scenario should have exactly one VTC entry. This makes tests focused and debuggable.

### 3. Match Versions Exactly

Ensure `imageName` in daily metrics matches `base_version`/`compare_version` in VTC.

### 4. Test Real Scenarios

Use actual production data patterns, not artificial perfect data.

### 5. Document Expected Behavior

Add README files explaining what each test validates and expected outcomes.

## Troubleshooting

### Test Skipped: Missing test data

**Problem**: No VTC or daily metrics files found for the date.

**Solution**: Check file naming matches pattern `vtc_YYYY-MM-DD*.json` and `daily_metrics_{base|compare}_YYYY-MM-DD.json`

### Test Failed: Version mismatch

**Problem**: Versions in VTC don't match daily metrics `imageName`.

**Solution**: Verify `base_version` in VTC matches base daily metrics `attributes.imageName`, and same for compare.

### Test Error: Penetration mapping failed

**Problem**: Combined penetration components don't have matching daily metrics.

**Solution**: Ensure compare daily metrics has documents for EACH component (e.g., for `I1_I2`, need both `xconf_group: "I1"` and `xconf_group: "I2"`).

### Empty Results

**Problem**: ATA runs but produces no results.

**Solution**: Check that:
- Daily metrics have actual data in `parameters` section
- `device_reported` values are non-zero
- Penetration mapping is correct (check `shared/ATA/configuration/mappings/penetration_map.json`)

## Comparison with Production

This test framework mimics production behavior:

| Production | Test Framework |
|------------|----------------|
| MongoDB queries | File reads from `test_data/` |
| DocumentDB collections | JSON files |
| S3 export | Local file save to `output/` |
| Lambda environment | Local Python execution |

**Key Difference**: Tests use file-based data fetcher that loads from JSON instead of querying databases. All business logic, orchestration, and processing remains identical.

## Next Steps

1. **Add more features**: Create test data for each ATA feature
2. **Add edge cases**: Missing data, malformed inputs, boundary conditions
3. **Automate**: Run tests in CI/CD pipeline
4. **Regression suite**: Lock in current behavior as baseline for changes

## Questions?

See feature-specific README files in `tests/test_data/<feature>/README.md` for detailed examples.