"""
Pipeline configuration validation.

This module validates pipeline configuration files to ensure they have the
required structure and fields before execution.
"""

from typing import Dict, List, Any, Optional


class PipelineConfigValidator:
    """Validates pipeline configuration structure and content."""
    
    REQUIRED_CONFIG_FIELDS = ["description", "parameters", "pipeline"]
    REQUIRED_STEP_FIELDS = ["step_name", "module", "class", "method", "inputs", "outputs"]
    OPTIONAL_STEP_FIELDS = ["description", "dependencies", "error_policy"]
    
    @classmethod
    def validate_config(cls, config: Dict[str, Any]) -> List[str]:
        """
        Validate pipeline configuration and return list of errors.
        
        Args:
            config: Pipeline configuration dictionary
            
        Returns:
            List of validation error messages (empty if valid)
        """
        errors = []
        
        # Check top-level fields
        for field in cls.REQUIRED_CONFIG_FIELDS:
            if field not in config:
                errors.append(f"Missing required field: {field}")
        
        # Validate description
        if "description" in config and not isinstance(config["description"], str):
            errors.append("'description' must be a string")
        
        # Validate parameters
        if "parameters" in config:
            if not isinstance(config["parameters"], dict):
                errors.append("'parameters' must be a dictionary")
            else:
                # Validate parameter values
                for param_name, param_value in config["parameters"].items():
                    if not isinstance(param_name, str):
                        errors.append(f"Parameter name must be a string, got: {type(param_name).__name__}")
                    if param_value is None:
                        errors.append(f"Parameter '{param_name}' has null value")
        
        # Validate pipeline steps
        if "pipeline" in config:
            if not isinstance(config["pipeline"], list):
                errors.append("'pipeline' must be a list")
            elif len(config["pipeline"]) == 0:
                errors.append("'pipeline' must contain at least one step")
            else:
                for i, step in enumerate(config["pipeline"]):
                    step_errors = cls._validate_step(step, i)
                    errors.extend(step_errors)
        
        return errors
    
    @classmethod
    def _validate_step(cls, step: Dict[str, Any], index: int) -> List[str]:
        """
        Validate individual pipeline step.
        
        Args:
            step: Step configuration dictionary
            index: Step index in pipeline
            
        Returns:
            List of validation error messages
        """
        errors = []
        step_prefix = f"Pipeline step {index}"
        
        if not isinstance(step, dict):
            errors.append(f"{step_prefix}: Step must be a dictionary")
            return errors
        
        # Check required fields
        for field in cls.REQUIRED_STEP_FIELDS:
            if field not in step:
                errors.append(f"{step_prefix}: Missing required field '{field}'")
        
        # Validate field types
        if "step_name" in step and not isinstance(step["step_name"], str):
            errors.append(f"{step_prefix}: 'step_name' must be a string")
        
        if "module" in step and not isinstance(step["module"], str):
            errors.append(f"{step_prefix}: 'module' must be a string")
        
        if "class" in step and not isinstance(step["class"], str):
            errors.append(f"{step_prefix}: 'class' must be a string")
        
        if "method" in step and not isinstance(step["method"], str):
            errors.append(f"{step_prefix}: 'method' must be a string")
        
        if "inputs" in step:
            if not isinstance(step["inputs"], list):
                errors.append(f"{step_prefix}: 'inputs' must be a list")
            else:
                for i, input_name in enumerate(step["inputs"]):
                    if not isinstance(input_name, str):
                        errors.append(f"{step_prefix}: Input {i} must be a string")
        
        if "outputs" in step:
            if not isinstance(step["outputs"], list):
                errors.append(f"{step_prefix}: 'outputs' must be a list")
            elif len(step["outputs"]) == 0:
                errors.append(f"{step_prefix}: 'outputs' must contain at least one output")
            else:
                for i, output_name in enumerate(step["outputs"]):
                    if not isinstance(output_name, str):
                        errors.append(f"{step_prefix}: Output {i} must be a string")
        
        # Validate optional fields
        if "dependencies" in step:
            if not isinstance(step["dependencies"], list):
                errors.append(f"{step_prefix}: 'dependencies' must be a list")
            else:
                for i, dep in enumerate(step["dependencies"]):
                    if not isinstance(dep, str):
                        errors.append(f"{step_prefix}: Dependency {i} must be a string")
        
        if "error_policy" in step:
            if step["error_policy"] not in ["fail", "continue"]:
                errors.append(f"{step_prefix}: 'error_policy' must be 'fail' or 'continue'")
        
        # Check for unknown fields
        known_fields = set(cls.REQUIRED_STEP_FIELDS + cls.OPTIONAL_STEP_FIELDS)
        unknown_fields = set(step.keys()) - known_fields
        if unknown_fields:
            # This is a warning, not an error
            pass  # Could log warning about unknown fields
        
        return errors
    
    @classmethod
    def validate_context_inputs(cls, step_config: Dict[str, Any], context: Dict[str, Any]) -> List[str]:
        """
        Validate that required inputs are available in context.
        
        Args:
            step_config: Step configuration
            context: Execution context
            
        Returns:
            List of missing input errors
        """
        errors = []
        step_name = step_config.get("step_name", "unknown")
        
        for input_key in step_config.get("inputs", []):
            # Special handling for pipeline_parameters
            if input_key == "pipeline_parameters":
                if "_pipeline_parameters" not in context:
                    errors.append(f"Step '{step_name}': Missing pipeline parameters in context")
            elif input_key not in context:
                # Check if it might be in _services
                if input_key in ["connection_manager", "data_fetcher", "logger"]:
                    if "_services" not in context or input_key not in context["_services"]:
                        errors.append(f"Step '{step_name}': Missing service '{input_key}'")
                else:
                    errors.append(f"Step '{step_name}': Missing required input '{input_key}'")
        
        return errors