# Pod Offline Feature

## Overview
The Pod Offline feature analyzes pod offline events in device telemetry data to determine if firmware versions are causing increased pod offline incidents.

## What It Analyzes
- Pod offline event rates across different firmware versions
- Statistical trends using 15-day moving averages
- Comparison between base and compare firmware versions
- Device-level impact assessment

## Decision Logic

### Simplified Mode (Pre-releases)
- Direct comparison: If compare version has lower or equal pod offline rate than base → **Go**
- Quick feedback for development testing

### 3-Sigma Statistical Mode (Production)
- Calculates statistical threshold: `(3 × std_dev) + moving_average`
- Applies post-processing rules for edge cases
- Conservative approach for production deployments

## Key Metrics
- **device_reported**: Number of devices reporting pod offline events
- **total_reported**: Total number of devices
- **metrics_percentage**: Percentage of devices affected
- **moving_average**: 15-day average for baseline
- **standard_deviation**: Statistical variance measure

## Configuration
See `shared/ATA/configuration/pipelines/pod_offline.json` for:
- Decision mode mappings
- Time window configurations
- Threshold parameters

## Testing
```bash
# Run pod offline analysis
python -m src.app events/pod_offline_test.json
```

## Files
- `metrics_calculator.py` - Core metric calculations
- `decision_engine.py` - Go/No-Go decision logic
- `__init__.py` - Module exports