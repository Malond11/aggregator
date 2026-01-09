# ATA Feature Configurations

## Overview

This directory contains JSON configuration files that define pipeline execution for different ATA analysis features. Each configuration specifies the sequence of steps, parameters, and business logic modules required for a specific type of analysis.

## Configuration Structure

Each feature configuration follows this JSON schema:

```json
{
  "description": "Human-readable description of the analysis feature",
  "parameters": {
    "PARAMETER_NAME": "default_value",
    "THRESHOLD_HIGH": 0.05,
    "THRESHOLD_LOW": 0.01
  },
  "pipeline": [
    {
      "step_name": "unique_step_identifier",
      "module": "python.module.path",
      "class": "ClassName",
      "method": "method_name",
      "inputs": ["input_param1", "input_param2"],
      "outputs": ["output_param1", "output_param2"],
      "dependencies": ["service_name"],
      "error_policy": "fail"
    }
  ]
}
```

## Available Configurations

### `cir.json`
**Call-In Rate Analysis Pipeline**
- Analyzes call-in rates for deployment readiness assessment
- Implements CIR-specific thresholds and business logic
- Uses specialized CIR metrics calculator and decision engine

### `speedtest.json`
**Speed Test Performance Analysis Pipeline**
- Analyzes speed test performance metrics
- Implements performance-specific thresholds and validation
- Uses specialized speed test metrics and decision logic

### `legacy.json`
**Legacy Analysis Pipeline**
- Provides backward compatibility for existing analysis features
- Uses traditional data processor, metrics calculator, and decision engine
- Serves as fallback configuration for unknown features

### `invalid_json_feature.json`
**Test Configuration (Invalid JSON)**
- Used for testing JSON parsing error handling
- Contains intentionally malformed JSON for validation testing
- Demonstrates fallback behavior when configuration loading fails

## Configuration Elements

### Parameters
Define default values and feature-specific settings:
- **Thresholds**: Statistical thresholds for analysis (e.g., `CIR_THRESHOLD_HIGH`)
- **Multipliers**: Scaling factors for calculations (e.g., `CONFIG_ATA_STD_MULTIPLIER`)
- **Behavioral Flags**: Control analysis behavior (e.g., `ENABLE_DEVICE_COUNT_VALIDATION`)

### Pipeline Steps
Each step defines a specific operation in the analysis pipeline:
- **step_name**: Unique identifier for the step
- **module**: Python module path containing the implementation
- **class**: Class name within the module
- **method**: Method to invoke on the class
- **inputs**: List of context variables required as input
- **outputs**: List of context variables produced as output
- **dependencies**: Optional services from the service registry
- **error_policy**: How to handle step failures ("fail" or "continue")

### Input/Output Mapping
The pipeline engine manages context flow between steps:
- **Context Variables**: Shared data passed between steps
- **Dynamic Resolution**: Input parameters resolved from previous step outputs
- **Type Safety**: Automatic validation of required inputs

## Adding New Features

To add a new analysis feature:

1. **Create Configuration File**:
   ```bash
   touch shared/ATA/configuration/pipelines/my_feature.json
   ```

2. **Define Pipeline Structure**:
   ```json
   {
     "description": "My Feature Analysis Pipeline",
     "parameters": {
       "MY_THRESHOLD": 0.1
     },
     "pipeline": [
       {
         "step_name": "preprocess",
         "module": "shared.ATA.business_logic.my_feature.processor",
         "class": "MyFeatureProcessor",
         "method": "preprocess",
         "inputs": ["raw_data"],
         "outputs": ["processed_data"]
       }
     ]
   }
   ```

3. **Implement Business Logic**:
   - Create module: `shared/ATA/business_logic/my_feature/`
   - Implement classes with required methods
   - Follow existing patterns for consistency

4. **Test Configuration**:
   ```bash
   # Create scenario test
   mkdir test_framework/tests/test_scenarios/my_feature_test/
   # Add test files: event.json, mock_*.json, expected_result.json
   ```

## Configuration Loading

The system loads configurations with this priority:
1. **Feature-Specific**: `{feature}.json` (e.g., `cir.json`)
2. **Legacy Fallback**: `legacy.json` for unknown features
3. **Error Handling**: Graceful fallback when JSON parsing fails

## Validation

All configurations are validated during loading:
- **JSON Syntax**: Valid JSON structure
- **Required Fields**: All mandatory fields present
- **Parameter Types**: Correct data types for parameters
- **Module Existence**: Validation that specified modules exist
- **Dependency Resolution**: All required services available

## Best Practices

### Configuration Design
- Use descriptive step names that clearly indicate purpose
- Group related parameters with consistent naming conventions
- Include comprehensive error handling and validation steps

### Module Implementation
- Implement stateless classes with clear method signatures
- Accept **kwargs for flexibility and forward compatibility
- Return structured dictionaries with consistent field names
- Handle edge cases and provide meaningful error messages

### Testing
- Create scenario tests for each new configuration
- Test both success and failure paths
- Validate input/output mappings work correctly
- Ensure fallback behavior functions as expected

## Performance Considerations

- **Configuration Caching**: Configurations are loaded once and cached
- **Lazy Loading**: Modules loaded only when needed
- **Dependency Injection**: Shared services reduce instantiation overhead
- **Error Recovery**: Continue policies allow pipeline progression despite individual step failures

This configuration-driven approach enables rapid development of new analysis features while maintaining backward compatibility and ensuring robust error handling.