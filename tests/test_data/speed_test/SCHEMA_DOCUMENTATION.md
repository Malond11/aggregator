# Speed Test Daily Metrics Schema Documentation

## Overview

This document describes the schema structure for speed_test feature data in the `daily_metrics` collection. The speed_test feature tracks network performance metrics for devices, measuring download and upload speeds across different speed tiers, performance ranges, and protocols.

---

## Document Structure

### Top-Level Fields

```json
{
  "_id": "7bf0a256-a519-441e-95b7-3e4ae4160474",
  "xconf_group": "general_population",
  "attributes": { ... },
  "metrics_date": "2025-10-30T00:00:00",
  "feature": "speed_test",
  "created_date": "2025-11-04T00:00:00",
  "parameters": { ... },
  "rdk_type": "string",
  "tenant_id": "string",
  "timestamp": "2025-11-04T00:00:00",
  "uuid": "string"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `_id` | String (UUID) | Unique identifier for this daily metrics record |
| `xconf_group` | String | Penetration group (e.g., "general_population", "I1", "I2", etc.) |
| `attributes` | Object | Device and version metadata |
| `metrics_date` | ISO DateTime | Date when metrics were collected |
| `feature` | String | Always "speed_test" for this feature |
| `created_date` | ISO DateTime | When this record was created |
| `parameters` | Object | Hierarchical metrics data (see below) |
| `rdk_type` | String | RDK device type identifier |
| `tenant_id` | String | Tenant identifier |
| `timestamp` | ISO DateTime | Record timestamp |
| `uuid` | String (UUID) | Alternative unique identifier |

---

## Attributes Object

Device and firmware version metadata:

```json
"attributes": {
  "partner": "comcast",
  "imageName": "CGA4332COM_8.1p8s2_PROD_sey",
  "model": "CGA4332COM",
  "version": "8.1p8s2",
  "cmts_type": "n/a",
  "region": "n/a",
  "division": "n/a",
  "tenure": "n/a"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `partner` | String | Partner/MSO name (e.g., "comcast", "cox") |
| `imageName` | String | Full firmware image name |
| `model` | String | Device model identifier |
| `version` | String | Firmware version |
| `cmts_type` | String | Cable Modem Termination System type (or "n/a") |
| `region` | String | Geographic region (or "n/a") |
| `division` | String | Business division (or "n/a") |
| `tenure` | String | Customer tenure category (or "n/a") |

---

## Hierarchical Parameters Structure

### ⚠️ Important: Non-Standard Level Naming

The speed_test schema uses **non-intuitive level names** that don't match the semantic hierarchy:

- `levelone` = Speed Tier (2nd level)
- `levelthree` = Performance Range (3rd level)
- `leveltwo` = Protocol Type (4th level, deepest)

**Processing Note:** The `SmartHierarchyFixer` component corrects this ordering during schema reconstruction.

---

## Complete Hierarchy (5 Levels)

### Level 0: Root - Test Direction

**Location:** `parameters.Download` or `parameters.Upload`

```json
"parameters": {
  "Download": {
    "parameter": "Download",
    "metrics": { ... },
    "levelone": [ ... ]
  },
  "Upload": {
    "parameter": "Upload",
    "metrics": { ... },
    "levelone": [ ... ]
  }
}
```

**Values:**
- `Download` - Download speed tests
- `Upload` - Upload speed tests

---

### Level 1: Speed Tier (levelone)

**Location:** `parameters.Download.levelone[]` or `parameters.Upload.levelone[]`

```json
"levelone": [
  {
    "parameter": "150 Mbps",
    "metrics": { ... },
    "levelthree": [ ... ]
  },
  {
    "parameter": "800 Mbps",
    "metrics": { ... },
    "levelthree": [ ... ]
  }
]
```

**Common Values:**
- `150 Mbps` - 150 Megabits per second tier
- `800 Mbps` - 800 Megabits per second tier
- `1 Gbps` - 1 Gigabit per second tier
- Other speed tiers as defined by service plans

**Semantic Meaning:** The subscribed speed tier or service plan level for the device.

---

### Level 2: Performance Range (levelthree)

**Location:** `parameters.Download.levelone[].levelthree[]`

```json
"levelthree": [
  {
    "parameter": "90%+",
    "metrics": { ... },
    "leveltwo": [ ... ]
  },
  {
    "parameter": "between 20%-90%",
    "metrics": { ... },
    "leveltwo": [ ... ]
  },
  {
    "parameter": "less than 20%",
    "metrics": { ... },
    "leveltwo": [ ... ]
  }
]
```

**Values:**
- `90%+` - Devices achieving 90% or more of expected speed
- `between 20%-90%` - Devices achieving 20% to 90% of expected speed
- `less than 20%` - Devices achieving less than 20% of expected speed

**Semantic Meaning:** Performance bucket showing what percentage of the expected speed tier was achieved during the test.

---

### Level 3: Protocol Type (leveltwo)

**Location:** `parameters.Download.levelone[].levelthree[].leveltwo[]`

```json
"leveltwo": [
  {
    "parameter": "ipv4_download CBR",
    "metrics": { ... }
  },
  {
    "parameter": "ipv6_download CBR",
    "metrics": { ... }
  }
]
```

**Common Values:**
- `ipv4_download CBR` - IPv4 download with Constant Bit Rate
- `ipv4_upload CBR` - IPv4 upload with Constant Bit Rate
- `ipv6_download CBR` - IPv6 download with Constant Bit Rate
- `ipv6_upload CBR` - IPv6 upload with Constant Bit Rate

**Semantic Meaning:** The network protocol (IPv4 vs IPv6) and test methodology (CBR = Constant Bit Rate) used for the speed test.

---

## Metrics Object Structure

Every hierarchical level includes a `metrics` object with statistical data:

```json
"metrics": {
  "device_reported": 24,
  "total_reported": 771102,
  "metrics_percentage": 8000.0,
  "metrics_average": 80.0,
  "metrics_sum": 80.0,
  "metrics_25_percentile": 0.0,
  "metrics_50_percentile": 0.0,
  "metrics_75_percentile": 0.0,
  "metrics_90_percentile": 0.0,
  "metrics_95_percentile": 0.0,
  "metrics_99_percentile": 0.0
}
```

| Field | Type | Description |
|-------|------|-------------|
| `device_reported` | Integer | Number of devices reporting this specific metric combination |
| `total_reported` | Integer | Total number of devices in the population |
| `metrics_percentage` | Float | Calculated percentage (often `device_reported / total_reported * 10000`) |
| `metrics_average` | Float | Average value for this metric |
| `metrics_sum` | Float | Sum of all values |
| `metrics_25_percentile` | Float | 25th percentile value |
| `metrics_50_percentile` | Float | Median (50th percentile) value |
| `metrics_75_percentile` | Float | 75th percentile value |
| `metrics_90_percentile` | Float | 90th percentile value |
| `metrics_95_percentile` | Float | 95th percentile value |
| `metrics_99_percentile` | Float | 99th percentile value |

**Note:** Percentile values may be 0.0 when insufficient data points exist for calculation.

---

## Complete Hierarchy Example

```json
{
  "parameters": {
    "Download": {
      "parameter": "Download",
      "metrics": { "device_reported": 43, "total_reported": 771102, ... },
      "levelone": [
        {
          "parameter": "800 Mbps",
          "metrics": { "device_reported": 24, "total_reported": 771102, ... },
          "levelthree": [
            {
              "parameter": "90%+",
              "metrics": { "device_reported": 24, "total_reported": 771102, ... },
              "leveltwo": [
                {
                  "parameter": "ipv4_download CBR",
                  "metrics": { "device_reported": 24, "total_reported": 771102, ... }
                }
              ]
            }
          ]
        }
      ]
    }
  }
}
```

**Interpretation:** 24 devices on an 800 Mbps download tier achieved 90%+ of expected speed using IPv4 CBR protocol.

---

## Hierarchy Path Visualization

```
parameters
  ├── Download (Test Direction)
  │   ├── metrics (aggregated across all speed tiers)
  │   └── levelone[] (Speed Tiers)
  │       ├── "150 Mbps"
  │       │   ├── metrics (aggregated for this speed tier)
  │       │   └── levelthree[] (Performance Ranges)
  │       │       ├── "90%+"
  │       │       │   ├── metrics (aggregated for this performance range)
  │       │       │   └── leveltwo[] (Protocols)
  │       │       │       └── "ipv4_download CBR"
  │       │       │           └── metrics (final granular data)
  │       │       ├── "between 20%-90%"
  │       │       └── "less than 20%"
  │       ├── "800 Mbps"
  │       └── "1 Gbps"
  └── Upload (Test Direction)
      └── (same structure as Download)
```

---

## Data Aggregation Pattern

Metrics aggregate from the deepest level upward:

1. **Level 3 (Protocol)**: Raw device counts for specific protocol tests
2. **Level 2 (Performance Range)**: Sum of all protocols in this performance bucket
3. **Level 1 (Speed Tier)**: Sum of all performance ranges for this speed tier
4. **Root (Test Direction)**: Sum of all speed tiers for this direction

**Example:**
- 24 devices: 800 Mbps, 90%+, IPv4 CBR
- 24 devices total for: 800 Mbps, 90%+ (all protocols)
- 30 devices total for: 800 Mbps (all performance ranges)
- 43 devices total for: Download (all speed tiers)

---

## Schema Reconstruction Process

### SmartHierarchyFixer Role

The ATA system uses `SmartHierarchyFixer` to correct the non-standard level naming:

1. **Input:** Raw daily_metrics with confusing level names
2. **Semantic Analysis:** Identifies actual hierarchy based on parameter content
3. **Reordering:** Restructures to logical hierarchy
4. **Output:** Correctly ordered 5-level structure for analysis

### Expected Output Structure

After `SmartHierarchyFixer` processing:

```
Root → Speed Tier → Performance Range → Protocol → [End]
```

Instead of the raw storage structure:

```
Root → levelone → levelthree → leveltwo → [End]
```

---

## Common Queries and Access Patterns

### Query 1: Get all devices on 800 Mbps achieving 90%+ download speed

```javascript
// MongoDB aggregation example
{
  "parameters.Download.levelone": {
    "$elemMatch": {
      "parameter": "800 Mbps",
      "levelthree": {
        "$elemMatch": {
          "parameter": "90%+"
        }
      }
    }
  }
}
```

### Query 2: Count devices by speed tier and performance range

Navigate through the hierarchy and sum `device_reported` values from the metrics objects.

### Query 3: Compare IPv4 vs IPv6 performance

Access `leveltwo` array and compare metrics for protocols starting with "ipv4_" vs "ipv6_".

---

## Data Validation Rules

1. **Unique Combinations:** Each combination of (Test Direction, Speed Tier, Performance Range, Protocol) should appear at most once
2. **Metrics Aggregation:** Parent level `device_reported` should equal sum of child level `device_reported` values
3. **Total Reported:** Should be consistent across all metrics objects in the same document
4. **Percentile Ordering:** `metrics_25_percentile` ≤ `metrics_50_percentile` ≤ `metrics_75_percentile` ≤ `metrics_90_percentile` ≤ `metrics_95_percentile` ≤ `metrics_99_percentile`
5. **Non-negative Values:** All metric values should be ≥ 0

---

## Integration with ATA System

### DataFetcher Usage

```python
# Fetch speed_test daily_metrics
data_fetcher = DataFetcher(connection_manager)
daily_metrics = data_fetcher.fetch_daily_metrics(
    feature="speed_test",
    version="8.1p8s2",
    start_date="2025-10-20",
    end_date="2025-10-30"
)
```

### MetricsCalculator Processing

The `SpeedTestMetricsCalculator` processes this hierarchical data:

1. Flattens hierarchy to create slice-specific metrics
2. Calculates aggregations per (Speed Tier, Performance Range, Protocol)
3. Applies penetration filtering if configured
4. Outputs comparison metrics for base vs compare versions

### DecisionEngine Evaluation

`SpeedTestDecisionEngine` evaluates:
- Performance degradation across speed tiers
- Protocol-specific issues (IPv4 vs IPv6)
- Performance range distribution shifts
- Statistical significance using 3-sigma rules

---

## Performance Considerations

### Document Size

- Typical document: ~7,000 lines (as seen in test data)
- Multiple arrays at each level increase document size
- Consider projection when fetching to reduce memory usage

### Query Optimization

1. **Index Recommendations:**
   - `{ feature: 1, metrics_date: 1, "attributes.version": 1 }`
   - `{ xconf_group: 1, metrics_date: 1 }`
   - `{ "attributes.partner": 1, "attributes.model": 1, metrics_date: 1 }`

2. **Bulk Fetching:**
   - Pre-fetch all daily_metrics for date range
   - Cache in memory for in-memory filtering
   - Avoid N+1 query patterns

3. **Aggregation Pipeline:**
   - Use `$unwind` to flatten hierarchy for analysis
   - Apply `$match` early to reduce document set
   - Use `$project` to limit fields

---

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 1.0 | 2025-01-10 | Initial schema documentation |

---

## Related Documentation

- `ATA_Workspace/shared/ATA/schema/README.md` - Schema transformation overview
- `ATA_Workspace/shared/ATA/schema/smart_hierarchy_fixer.py` - Level reordering implementation
- `ATA_Workspace/shared/ATA/business_logic/speed_test/` - Feature-specific logic
- `ATA_Workspace/CLAUDE.md` - System architecture overview

---

## Contact

For questions about this schema or the speed_test feature:
- See `ATA_Workspace/CLAUDE.md` for ATA system architecture
- Review test data in `tests/test_data/speed_test/daily_metrics/`
