# ATA Schema Module

## Overview

The ATA Schema module provides universal schema transformation, validation, and hierarchy management capabilities for the Automated Threshold Analysis (ATA) system. It handles complex hierarchical data structures with up to 5 levels of nesting and automatically corrects semantic ordering issues without hardcoded feature-specific logic.

## Why This Module Exists

### Problem Statement
The ATA system processes telemetry data from various features (speed_test, crashes, web_config, etc.) that often arrives with:
- **Mixed hierarchical structures** - Data levels appearing in wrong order
- **Semantic misplacement** - Content at incorrect hierarchy levels (e.g., percentages at level 2 when they should be at level 3)
- **Inconsistent schemas** - Different features using different data structures
- **Complex nesting** - Up to 5 levels of hierarchical data

### Solution
This module provides a universal, intelligent approach to:
1. **Detect** structural and semantic issues automatically
2. **Transform** data to match expected schemas
3. **Preserve** data integrity and relationships
4. **Support** any feature without hardcoded rules

## Required Output Structure

### ⚠️ CRITICAL: Expected Hierarchical Structure

All features using this module **MUST** produce results with the following standardized structure:

#### Speed Test Results Structure
```json
{
  "Download": {
    "parameter": "Download",
    "metrics": {
      "base_device_count": 5000,
      "compare_device_count": 4800,
      "decision": "Go"
    },
    "levelone": [
      {
        "parameter": "1 Gbps",
        "metrics": {...},
        "leveltwo": [
          {
            "parameter": "ipv4_download CBR",
            "metrics": {...},
            "levelthree": [
              {
                "parameter": "90%+",
                "metrics": {...}
              },
              {
                "parameter": "between 20%-90%",
                "metrics": {...}
              },
              {
                "parameter": "less than 20%",
                "metrics": {...}
              }
            ]
          },
          {
            "parameter": "ipv4_download VCMTS",
            "metrics": {...},
            "levelthree": [...]
          },
          {
            "parameter": "ipv6_download E6K",
            "metrics": {...},
            "levelthree": [...]
          }
        ]
      }
    ]
  },
  "Upload": {
    "parameter": "Upload",
    "metrics": {...},
    "levelone": [...]
  }
}
```

#### Key Requirements:
1. **NO DUPLICATE PROTOCOLS** - Each protocol (e.g., "ipv4_download CBR") appears only once at level 2
2. **4-Level Hierarchy**: Root → Speed Tier → Protocol → Performance Range
3. **Proper Nesting**: Each level contains only appropriate content types
4. **Complete Coverage**: All performance ranges (90%+, between 20%-90%, less than 20%) at level 3

#### Validation Criteria:
- ✅ Each protocol appears exactly once per speed tier
- ✅ Performance ranges are consistently at level 3
- ✅ Speed tiers group related protocols at level 1
- ✅ All metrics preserved during transformation

## Core Components

### 1. `smart_hierarchy_fixer.py`
**Purpose:** Intelligently fixes semantic content ordering without hardcoded rules

**Key Features:**
- Uses **specificity scoring** to determine where content belongs
- Automatically detects when content is at wrong levels
- Swaps misplaced content while preserving structure
- Works universally for any feature

**How it Works:**
```python
# Calculates specificity scores - higher scores = deeper in hierarchy
# Example: "90%+" (score: 10.0) should be deeper than "ipv4_download" (score: 3.0)
```

**Used By:** Storage Manager before saving to MongoDB

### 2. `universal_schema_reconstructor.py`
**Purpose:** Main orchestrator for schema transformation and validation

**Key Features:**
- Detects if data needs reconstruction
- Handles both flat and hierarchical data
- Integrates with Pydantic for validation
- Coordinates with other schema components

**Dependencies:**
- Optional: Pydantic for enhanced validation
- Works without Pydantic with reduced functionality

### 3. `hierarchy_builder.py`
**Purpose:** Builds and manages hierarchical structures

**Key Features:**
- Constructs nested hierarchies from flat data
- Handles parameter aggregation and metrics
- Supports up to 5 levels of nesting
- Provides `reorder_mixed_levels()` for structural fixes
- Provides `fix_semantic_content_order()` for content fixes

**Primary Functions:**
- `build_hierarchical_structure()` - Creates hierarchy from flat data
- `reorder_mixed_levels()` - Fixes structural issues (levelthree before leveltwo)
- `fix_semantic_content_order()` - Fixes semantic issues (percentages at wrong level)

### 4. `schema_mapper.py`
**Purpose:** Maps between different schema formats

**Key Features:**
- Transforms data between MongoDB schema and internal formats
- Handles field name mappings
- Preserves data types and relationships

### 5. `schemas.py`
**Purpose:** Defines schema models and validation rules

**Key Features:**
- Pydantic models for type safety
- Validation rules for each data level
- Ensures data consistency

### 6. `universal_hierarchy_fixer.py`
**Purpose:** Schema-driven reconstruction based on defined structure

**Key Features:**
- Uses JSON schema definitions
- Reconstructs any mixed hierarchy to match schema
- No content analysis - pure structural reconstruction

## Features Using This Module

### Primary Users
1. **speed_test** - Hierarchical network performance data
   - Levels: Speed Tier → Protocol → Percentage
   - Example: "500 Mbps" → "ipv4_download CBR" → "90%+"

2. **crashes** - Application stability metrics
   - Hierarchical crash data organization

3. **web_config** - Configuration error tracking
   - Nested error categorization

4. **app_errors** - Application error hierarchies
   - Multi-level error classification

5. **All hierarchical features** - Any feature with nested data benefits from automatic correction

## How It Works

### Data Flow
```
1. Raw Data Input
   ↓
2. Universal Schema Reconstructor (detection)
   ↓
3. Hierarchy Builder (structure creation)
   ↓
4. Smart Hierarchy Fixer (semantic correction)
   ↓
5. Validated Output
```

### Semantic Ordering Detection

The module uses **specificity scoring** to determine correct placement:

```python
# Specificity Score Calculation
Percentages (90%+):        10.0  → Level 3 (most specific)
Ranges (80-90%):           8.0   → Level 3
Technical terms (ipv4_):   3.0   → Level 2
Units (500 Mbps):          1.0   → Level 1 (least specific)
```

When Level 2 content has higher specificity than Level 3, they are automatically swapped.

## Usage Example

```python
from shared.ATA.schema.smart_hierarchy_fixer import SmartHierarchyFixer

# Initialize fixer
fixer = SmartHierarchyFixer(logger=logger)

# Fix hierarchical data
data = {
    "Download": {
        "parameter": "Download",
        "metrics": {...},
        "levelone": [
            {
                "parameter": "500 Mbps",
                "leveltwo": [
                    {
                        "parameter": "90%+",  # Wrong! Should be protocol
                        "levelthree": [
                            {
                                "parameter": "ipv4_download"  # Wrong! Should be percentage
                            }
                        ]
                    }
                ]
            }
        ]
    }
}

# Automatically fixes to correct ordering
fixed_data = fixer.detect_and_fix(data)
# Result: 500 Mbps → ipv4_download → 90%+
```

## Configuration

### Hierarchical Schema Definition
Located in `/shared/ATA/configuration/schemas/hierarchical_schema.json`

Defines expected structure for validation:
- Level definitions
- Required fields
- Metric objects
- Nesting rules

## Benefits

### 1. **Universal Application**
- No hardcoded feature logic
- Works with any hierarchical data
- Adapts to new features automatically

### 2. **Intelligent Detection**
- Automatically identifies misplaced content
- No manual configuration needed
- Self-learning from data patterns

### 3. **Data Integrity**
- Preserves all metrics and relationships
- Maintains parameter names
- No data loss during transformation

### 4. **Performance**
- Lightweight processing
- Minimal overhead
- Scales with data volume

### 5. **Maintainability**
- Clean separation of concerns
- Easy to extend
- Well-documented algorithms

## Integration Points

### Storage Manager
```python
# Applied before storing to MongoDB
from shared.ATA.schema.smart_hierarchy_fixer import SmartHierarchyFixer
fixer = SmartHierarchyFixer(logger=self.logger)
fixed_params = fixer.detect_and_fix(result['parameters'])
```

### Pipeline Processing
- Integrated at orchestration layer
- Automatic for all hierarchical features
- Transparent to business logic

## Testing

### Test Files
- `test_semantic_reorder.py` - Tests semantic reordering
- `test_complete_pipeline_with_storage.py` - End-to-end testing

### Validation
```bash
# Run semantic ordering test
python test_semantic_reorder.py

# Verify stored results
python verify_semantic_ordering.py
```

## Future Enhancements

1. **Machine Learning Integration**
   - Learn patterns from historical data
   - Improve specificity scoring

2. **Custom Rules Engine**
   - Allow feature-specific overrides
   - Support business rules

3. **Schema Evolution**
   - Automatic schema migration
   - Version management

4. **Performance Optimization**
   - Caching of patterns
   - Batch processing improvements

## Troubleshooting

### Common Issues

1. **Empty root parameters**
   - Fixed in SmartHierarchyFixer v1.1
   - Automatically uses key name if parameter empty

2. **Mixed levels not detected**
   - Check specificity scores
   - Verify threshold settings

3. **Wrong semantic ordering**
   - Review specificity calculation
   - Check for new content patterns

### Debug Logging
Enable debug logging to see specificity scores:
```python
logger.setLevel(logging.DEBUG)
```

## Contributing

When adding new features:
1. Ensure universal compatibility
2. Avoid hardcoded values
3. Add comprehensive tests
4. Update this documentation

## Authors

- ATA Development Team
- Schema Module Enhancement: 2024-2025

## License

Internal use only - Proprietary