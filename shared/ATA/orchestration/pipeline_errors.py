"""
Custom exceptions and error handling for the pipeline architecture.

This module defines exceptions specific to pipeline configuration and execution,
as well as error handling strategies.
"""

import traceback
from typing import Dict, Optional

from src.utils.logger import logger, log_operation


class PipelineConfigurationError(Exception):
    """Raised when pipeline configuration is invalid or cannot be loaded."""
    pass


class PipelineExecutionError(Exception):
    """Raised when pipeline execution fails."""
    pass


class PipelineStepError(Exception):
    """Raised when a specific pipeline step fails."""
    
    def __init__(self, step_name: str, message: str, original_error: Optional[Exception] = None):
        self.step_name = step_name
        self.original_error = original_error
        super().__init__(f"Step '{step_name}' failed: {message}")


class PipelineErrorHandler:
    """Handles errors during pipeline execution."""
    
    def __init__(self, logger: None = None):
        """
        Initialize the error handler.
        
        Args:
            logger: Logger instance for error reporting
        """
        self.logger = logger
    
    def should_fail_pipeline(self, error: Exception, step_config: Dict) -> bool:
        """
        Determine if error should fail entire pipeline.
        
        Args:
            error: The exception that occurred
            step_config: Configuration of the step that failed
            
        Returns:
            True if pipeline should fail, False if it should continue
        """
        # Critical errors that should always fail pipeline
        critical_errors = (
            ImportError,
            AttributeError,
            TypeError,
            KeyError,
            PipelineConfigurationError
        )
        
        if isinstance(error, critical_errors):
            return True
        
        # Check step configuration for error handling policy
        error_policy = step_config.get("error_policy", "fail")
        return error_policy == "fail"
    
    def log_recoverable_error(self, error: Exception, step_config: Dict, context: Dict) -> None:
        """
        Log error with full context for debugging.
        
        Args:
            error: The exception that occurred
            step_config: Configuration of the step that failed
            context: Pipeline execution context
        """
        metadata = context.get("_metadata", {})
        
        self.logger.error(
            f"Recoverable error in pipeline step: {step_config.get('step_name', 'unknown')}",
            extra={
                "error_type": type(error).__name__,
                "error_message": str(error),
                "step_name": step_config.get("step_name"),
                "step_module": step_config.get("module"),
                "step_class": step_config.get("class"),
                "step_method": step_config.get("method"),
                "feature": metadata.get("feature"),
                "vtc_id": metadata.get("vtc_id"),
                "correlation_id": metadata.get("correlation_id"),
                "pipeline_name": metadata.get("pipeline_name"),
                "stack_trace": traceback.format_exc()
            }
        )
    
    def log_critical_error(self, error: Exception, step_config: Dict, context: Dict) -> None:
        """
        Log critical error that will fail the pipeline.
        
        Args:
            error: The exception that occurred
            step_config: Configuration of the step that failed
            context: Pipeline execution context
        """
        metadata = context.get("_metadata", {})
        
        self.logger.error(
            f"Critical error in pipeline step: {step_config.get('step_name', 'unknown')}",
            extra={
                "error_type": type(error).__name__,
                "error_message": str(error),
                "step_name": step_config.get("step_name"),
                "step_module": step_config.get("module"),
                "step_class": step_config.get("class"),
                "step_method": step_config.get("method"),
                "feature": metadata.get("feature"),
                "vtc_id": metadata.get("vtc_id"),
                "correlation_id": metadata.get("correlation_id"),
                "pipeline_name": metadata.get("pipeline_name"),
                "critical": True,
                "stack_trace": traceback.format_exc()
            }
        )
    
    def wrap_error(self, error: Exception, step_name: str, message: str) -> PipelineStepError:
        """
        Wrap an error with pipeline-specific context.
        
        Args:
            error: The original exception
            step_name: Name of the step that failed
            message: Additional context message
            
        Returns:
            PipelineStepError with context
        """
        return PipelineStepError(step_name, message, error)