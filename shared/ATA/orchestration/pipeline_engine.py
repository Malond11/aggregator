"""
Pipeline Engine for executing configuration-driven analysis pipelines.

This module provides the core engine that interprets pipeline configurations
and executes the defined steps dynamically.
"""

import importlib
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from src.utils.logger import logger, log_operation
from .pipeline_errors import (
    PipelineConfigurationError,
    PipelineExecutionError,
    PipelineErrorHandler,
    PipelineStepError
)
from .pipeline_validator import PipelineConfigValidator
from .service_registry import ServiceRegistry
from .time_window_resolver import TimeWindowResolver
from .comparison_strategies import ComparisonStrategyFactory


class PipelineEngine:
    """
    Executes analysis pipelines based on configuration.
    
    The PipelineEngine is responsible for:
    - Loading and validating pipeline configurations
    - Managing execution context
    - Dynamically loading and executing pipeline steps
    - Handling errors and logging
    """
    
    def __init__(self, 
                 config: Dict[str, Any],
                 service_registry: ServiceRegistry,
                 logger: None = None):
        """
        Initialize the pipeline engine.
        
        Args:
            config: Pipeline configuration dictionary
            service_registry: Registry containing available services
            logger: Logger instance for pipeline logging
            
        Raises:
            PipelineConfigurationError: If configuration is invalid
        """
        self.config = config
        self.service_registry = service_registry
        self.logger = logger
        self.error_handler = PipelineErrorHandler(self.logger)
        
        # Validate configuration on initialization
        validation_errors = PipelineConfigValidator.validate_config(self.config)
        if validation_errors:
            raise PipelineConfigurationError(
                f"Invalid pipeline configuration: {validation_errors}"
            )
        
        # Cache for instantiated step classes
        self._step_instances: Dict[str, Any] = {}
    
    def run_pipeline(self, initial_context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute the pipeline with the given initial context.
        
        Args:
            initial_context: Initial data and parameters for pipeline execution
            
        Returns:
            Final context after all pipeline steps have executed
            
        Raises:
            PipelineExecutionError: If pipeline execution fails
        """
        # Initialize execution context
        context = self._initialize_context(initial_context)
        
        
        # Execute pipeline steps
        pipeline_start_time = time.time()
        try:
            for step_index, step_config in enumerate(self.config.get("pipeline", [])):
                context["_metadata"]["current_step"] = step_config["step_name"]
                context["_metadata"]["step_index"] = step_index
                
                try:
                    self._execute_step_with_monitoring(step_config, context, step_index)
                except Exception as e:
                    if self.error_handler.should_fail_pipeline(e, step_config):
                        self.error_handler.log_critical_error(e, step_config, context)
                        raise PipelineExecutionError(
                            f"Pipeline failed at step '{step_config['step_name']}': {str(e)}"
                        ) from e
                    else:
                        # Log error but continue pipeline
                        self.error_handler.log_recoverable_error(e, step_config, context)
        
        finally:
            # Update metadata with execution timing
            pipeline_duration = time.time() - pipeline_start_time
            context["_metadata"]["end_time"] = datetime.utcnow().isoformat()
            context["_metadata"]["execution_time_ms"] = round(pipeline_duration * 1000, 2)
            context["_metadata"]["success"] = "final_analysis_results" in context
            
            # Log pipeline completion
            self.logger.debug(
                f"Pipeline completed: {self.config.get('description', 'unnamed')}",
                extra={
                    "pipeline_name": self.config.get("description"),
                    "feature": context["_metadata"]["feature"],
                    "vtc_id": context["_metadata"]["vtc_id"],
                    "correlation_id": context["_metadata"]["correlation_id"],
                    "duration_seconds": pipeline_duration,
                    "execution_time_ms": context["_metadata"]["execution_time_ms"],
                    "success": context["_metadata"]["success"]
                }
            )
        
        return context
    
    def _initialize_context(self, initial_context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Initialize the execution context with metadata and parameters.
        
        Args:
            initial_context: Initial context data
            
        Returns:
            Initialized context with required structure
        """
        context = initial_context.copy()
        
        # Initialize metadata with comprehensive VTC and analysis information
        vtc_entry = context.get("vtc_entry", {})
        context["_metadata"] = {
            "feature": context.get("feature", "unknown"),
            "vtc_id": vtc_entry.get("id", vtc_entry.get("_id", "unknown")),
            "correlation_id": context.get("correlation_id", str(uuid.uuid4())),
            "pipeline_name": self.config.get("description", "unnamed"),
            "start_time": datetime.utcnow().isoformat(),
            "current_step": None,
            "step_index": 0,
            "total_steps": len(self.config.get("pipeline", [])),
            "base_version": context.get("base_version"),
            "compare_version": context.get("compare_version"),
            "partner": context.get("partner"),
            "platform": context.get("platform"),
            "compare_date": context.get("compare_date"),
            "execution_mode": "pipeline"
        }
        
        # Load pipeline parameters from configuration
        config_parameters = self.config.get("parameters", {})
        # Structure parameters for decision engine compatibility
        context["_pipeline_parameters"] = {
            "parameters": config_parameters  # Decision engine expects nested structure
        }
        
        # Resolve dynamic time window and decision mode configuration
        self._resolve_dynamic_configuration(context)
        
        # Initialize services container
        if "_services" not in context:
            context["_services"] = {}
        
        # Add available services from registry
        for service_name in ["logger", "connection_manager", "data_fetcher"]:
            if self.service_registry.has_service(service_name):
                context["_services"][service_name] = self.service_registry.get_service(service_name)
        
        # Always include logger
        context["_services"]["logger"] = self.logger
        
        return context
    
    def _resolve_dynamic_configuration(self, context: Dict[str, Any]) -> None:
        """
        Resolve dynamic time window and decision mode configuration.
        Also applies Gate Wise comparison override when applicable.

        Args:
            context: Execution context (modified in place)
        """
        vtc_entry = context.get("vtc_entry", {})
        vtc_id = str(vtc_entry.get('_id', 'unknown'))

        # Apply comparison strategy preparation (Gate Wise override, temporal asymmetry detection)
        comparison_type = vtc_entry.get('comparison_type', 'Date Wise Comparison')
        strategy = ComparisonStrategyFactory.get_strategy(comparison_type)

        strategy_metadata = context.get("comparison_strategy_metadata")
        temporal_config = context.get("comparison_temporal_config")
        strategy_prepared_flag = context.get("_comparison_strategy_prepared", False)
        comparison_windows = context.get("comparison_windows")

        if not strategy_prepared_flag:
            override_applied = strategy.prepare_vtc_entry(vtc_entry)
            if override_applied:
                context["_comparison_strategy_prepared"] = True
                self.logger.info(
                    f"Comparison strategy '{comparison_type}' modified VTC entry for vtc_id={vtc_id}",
                    extra={
                        "comparison_type": comparison_type,
                        "vtc_id": vtc_id,
                        "override_applied": True,
                        "strategy_class": strategy.__class__.__name__
                    }
                )

        if not strategy_metadata:
            strategy_metadata = strategy.get_comparison_metadata(vtc_entry)
            context["comparison_strategy_metadata"] = strategy_metadata

        context.setdefault("_metadata", {}).setdefault("comparison_strategy", {})
        context["_metadata"]["comparison_strategy"].update({
            "comparison_type": comparison_type,
            "strategy_class": strategy.__class__.__name__
        })

        # Check for temporal asymmetry (Gate Wise with different version dates)
        if comparison_type.lower().strip() == 'gate wise comparison' and not temporal_config:
            base_version_date = vtc_entry.get('base_version_date')
            compare_version_date = vtc_entry.get('compare_version_date')

            if base_version_date and compare_version_date:
                temporal_config = strategy.should_use_compare_historical(
                    base_version_date,
                    compare_version_date
                )

                if temporal_config.get('use_compare_historical'):
                    self.logger.warning(
                        f"Temporal asymmetry detected: {temporal_config['warning']}",
                        extra={
                            "vtc_id": vtc_id,
                            "temporal_gap_days": temporal_config['temporal_gap_days'],
                            "base_version_date": base_version_date,
                            "compare_version_date": compare_version_date,
                            "recommendation": "Use compare version date for historical stats"
                        }
                    )
                    # Store temporal config for downstream use
                context["_temporal_asymmetry_config"] = temporal_config

        if temporal_config:
            context["comparison_temporal_config"] = temporal_config

        # Check for cached time window resolution first (from pre-bulk resolution)
        cached_resolutions = context.get("_cached_time_window_resolutions", {})
        if vtc_id in cached_resolutions:
            resolved_config = cached_resolutions[vtc_id]
            
            # Use cached resolution - extract both window types
            affected_window = resolved_config.get("affected_device_count_window", resolved_config.get("time_window", 60))
            statistical_window = resolved_config.get("statistical_analysis_window", 15)
            
            # Store both old format (for backward compatibility) and new format
            context["_pipeline_parameters"]["time_window"] = resolved_config.get("time_window", affected_window)  # Legacy support
            context["_pipeline_parameters"]["affected_device_count_window"] = affected_window
            context["_pipeline_parameters"]["statistical_analysis_window"] = statistical_window
            context["_pipeline_parameters"]["decision_modes"] = self.config.get("decision_modes", {})
            context["_pipeline_parameters"]["decision_mode_field"] = self.config.get("decision_mode_field", "release_type")
            context["_pipeline_parameters"]["vtc_entry"] = vtc_entry
            if strategy_metadata:
                context["_pipeline_parameters"]["comparison_strategy_metadata"] = strategy_metadata
            if temporal_config:
                context["_pipeline_parameters"]["comparison_temporal_config"] = temporal_config
            if comparison_windows:
                context["_pipeline_parameters"]["comparison_windows"] = comparison_windows
            
            # Add resolution details to metadata
            context["_metadata"]["dynamic_time_window"] = {
                "resolved_time_window": resolved_config.get("time_window", affected_window),  # Legacy
                "affected_device_count_window": affected_window,
                "statistical_analysis_window": statistical_window,
                "release_type": resolved_config["release_type"],
                "algorithm": resolved_config["algorithm"],
                "resolved_from": resolved_config["resolved_from"],
                "resolution_source": "cached_pre_bulk"
            }
            
            # Log cached resolution usage
            self.logger.debug(
                f"Using cached time window resolution: affected={affected_window} days, statistical={statistical_window} days",
                extra={
                    "feature": context["_metadata"]["feature"],
                    "vtc_id": vtc_id,
                    "release_type": resolved_config["release_type"],
                    "algorithm": resolved_config["algorithm"],
                    "affected_device_count_window": affected_window,
                    "statistical_analysis_window": statistical_window,
                    "time_window": resolved_config.get("time_window", affected_window),  # Legacy
                    "resolution_source": "cached_pre_bulk"
                }
            )
            return
        
        # Check if we have enhanced decision_modes configuration
        decision_modes = self.config.get("decision_modes", {})
        if not decision_modes:
            # No decision modes configuration - use legacy approach
            if "time_window" in self.config:
                context["_pipeline_parameters"]["time_window"] = self.config["time_window"]
            return
        
        try:
            # Resolve dynamic time window and mode (fallback for uncached)
            resolved_config = self._resolve_dynamic_time_window(vtc_entry, self.config)
            
            # Update pipeline parameters with resolved values
            context["_pipeline_parameters"]["time_window"] = resolved_config.get("time_window", resolved_config["affected_device_count_window"])  # Legacy
            context["_pipeline_parameters"]["affected_device_count_window"] = resolved_config["affected_device_count_window"]
            context["_pipeline_parameters"]["statistical_analysis_window"] = resolved_config["statistical_analysis_window"]
            context["_pipeline_parameters"]["decision_modes"] = decision_modes
            context["_pipeline_parameters"]["decision_mode_field"] = self.config.get("decision_mode_field", "release_type")
            context["_pipeline_parameters"]["vtc_entry"] = vtc_entry
            if strategy_metadata:
                context["_pipeline_parameters"]["comparison_strategy_metadata"] = strategy_metadata
            if temporal_config:
                context["_pipeline_parameters"]["comparison_temporal_config"] = temporal_config
            if comparison_windows:
                context["_pipeline_parameters"]["comparison_windows"] = comparison_windows
            
            # Add resolution details to metadata
            context["_metadata"]["dynamic_time_window"] = {
                "resolved_time_window": resolved_config.get("time_window", resolved_config["affected_device_count_window"]),  # Legacy
                "affected_device_count_window": resolved_config["affected_device_count_window"],
                "statistical_analysis_window": resolved_config["statistical_analysis_window"],
                "release_type": resolved_config["release_type"],
                "algorithm": resolved_config["algorithm"],
                "resolved_from": resolved_config["resolved_from"],
                "resolution_source": "dynamic_fallback"
            }
            
            # Log dynamic resolution (fallback)
            self.logger.warning(
                f"Dynamic time window resolved (fallback): affected={resolved_config['affected_device_count_window']} days, statistical={resolved_config['statistical_analysis_window']} days",
                extra={
                    "feature": context["_metadata"]["feature"],
                    "vtc_id": context["_metadata"]["vtc_id"],
                    "release_type": resolved_config["release_type"],
                    "algorithm": resolved_config["algorithm"],
                    "affected_device_count_window": resolved_config["affected_device_count_window"],
                    "statistical_analysis_window": resolved_config["statistical_analysis_window"],
                    "time_window": resolved_config.get("time_window", resolved_config["affected_device_count_window"]),  # Legacy
                    "resolved_from": resolved_config["resolved_from"],
                    "resolution_source": "dynamic_fallback",
                    "warning": "Using fallback resolution instead of cached pre-bulk resolution"
                }
            )
            
        except Exception as e:
            # Log error and fail loudly - no silent fallbacks
            self.logger.error(
                f"Dynamic time window resolution failed: {str(e)}",
                extra={
                    "feature": context["_metadata"]["feature"],
                    "vtc_id": context["_metadata"]["vtc_id"],
                    "error_type": type(e).__name__,
                    "error_message": str(e)
                }
            )
            raise
    
    def _resolve_dynamic_time_window(self, vtc_entry: Dict[str, Any], pipeline_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Resolve dynamic time_window based on VTC release_type and decision_modes config.
        
        Args:
            vtc_entry: VTC entry containing release_type
            pipeline_config: Feature configuration with decision_modes
            
        Returns:
            Dict containing resolved mode info and time windows
            
        Raises:
            ValueError: If decision mode cannot be determined (no fallbacks)
        """
        decision_mode_field = pipeline_config.get("decision_mode_field", "release_type")
        decision_modes = pipeline_config.get("decision_modes", {})
        
        # Extract release type from VTC
        release_type = vtc_entry.get(decision_mode_field)
        if not release_type:
            raise ValueError(f"Missing {decision_mode_field} in VTC entry for dynamic time window resolution")
        
        # Resolve decision mode
        mode_config = decision_modes.get(release_type)
        if not mode_config:
            mode_config = decision_modes.get("default")
            if not mode_config:
                raise ValueError(f"No decision mode configuration found for release_type='{release_type}' and no default mode defined")
        
        # Use TimeWindowResolver to handle both old and new formats
        affected_window, statistical_window = TimeWindowResolver.resolve_from_mode_config(
            mode_config, release_type, self.logger
        )
        
        return {
            "release_type": release_type,
            "algorithm": mode_config.get("algorithm"),
            "time_window": mode_config.get("time_window", affected_window),  # Legacy support
            "affected_device_count_window": affected_window,
            "statistical_analysis_window": statistical_window,
            "resolved_from": release_type if release_type in decision_modes else "default"
        }
    
    @staticmethod
    def resolve_bulk_fetch_time_window(vtc_entries: List[Dict[str, Any]], pipeline_config: Dict[str, Any]) -> Tuple[int, Dict[str, Dict[str, Any]]]:
        """
        Resolve the maximum time window needed for bulk fetch and cache individual resolutions.
        
        Args:
            vtc_entries: List of VTC entries
            pipeline_config: Feature configuration with decision_modes
            
        Returns:
            Tuple of (max_time_window, cached_resolutions)
            where cached_resolutions maps vtc_id -> resolution_info
            
        Raises:
            ValueError: If any VTC entry cannot resolve time window
        """
        decision_modes = pipeline_config.get("decision_modes", {})
        
        # If no enhanced decision modes, use static time window
        if not decision_modes:
            static_time_window = pipeline_config.get("time_window", 15)
            cached_resolutions = {}
            for vtc in vtc_entries:
                vtc_id = str(vtc.get('_id', 'unknown'))
                cached_resolutions[vtc_id] = {
                    "time_window": static_time_window,
                    "affected_device_count_window": static_time_window,  # Use same value for compatibility
                    "statistical_analysis_window": static_time_window,   # Use same value for compatibility
                    "algorithm": "legacy",
                    "release_type": "unknown",
                    "resolved_from": "static_config"
                }
            return static_time_window, cached_resolutions
        
        max_time_window = 0  # Start with 0 to find actual maximum
        cached_resolutions = {}
        decision_mode_field = pipeline_config.get("decision_mode_field", "release_type")
        
        for vtc in vtc_entries:
            vtc_id = str(vtc.get('_id', 'unknown'))
            
            try:
                # Extract release type from VTC
                release_type = vtc.get(decision_mode_field)
                if not release_type:
                    raise ValueError(f"Missing {decision_mode_field} in VTC entry for dynamic time window resolution")
                
                # Resolve decision mode
                mode_config = decision_modes.get(release_type)
                if not mode_config:
                    mode_config = decision_modes.get("default")
                    if not mode_config:
                        raise ValueError(f"No decision mode configuration found for release_type='{release_type}' and no default mode defined")
                
                # Use TimeWindowResolver to handle both old and new formats
                affected_window, statistical_window = TimeWindowResolver.resolve_from_mode_config(
                    mode_config, release_type, None  # Logger is optional in static method
                )
                
                resolution = {
                    "release_type": release_type,
                    "algorithm": mode_config.get("algorithm"),
                    "time_window": mode_config.get("time_window", affected_window),  # Legacy support
                    "affected_device_count_window": affected_window,
                    "statistical_analysis_window": statistical_window,
                    "resolved_from": release_type if release_type in decision_modes else "default"
                }
                
                cached_resolutions[vtc_id] = resolution
                # For bulk fetch, use the maximum window needed for analysis (both affected and statistical)
                window_for_fetch = max(affected_window, statistical_window)
                max_time_window = max(max_time_window, window_for_fetch)
                
            except Exception as e:
                # Re-raise with VTC context for better error reporting
                raise ValueError(f"Failed to resolve time window for VTC {vtc_id}: {str(e)}")
        
        # Add warning if no VTC entries were processed or all had 0 time window
        if max_time_window == 0:
            from src.utils.logger import logger, log_operation
            log_operation(
                "BULK FETCH TIME WINDOW WARNING: No valid VTC resolutions found",
                details={
                    "vtc_entries_count": len(vtc_entries),
                    "cached_resolutions_count": len(cached_resolutions),
                    "warning": "All VTC entries resolved to 0 time window or no entries processed"
                },
                status="warning",
                # Top-level attribute for ES/Grafana queries
                max_time_window=max_time_window
            )
        
        # Count release types for logging
        release_type_counts = {}
        window_distribution = {}
        for resolution in cached_resolutions.values():
            rt = resolution.get('release_type', 'unknown')
            release_type_counts[rt] = release_type_counts.get(rt, 0) + 1
            
            # Track window distribution
            window = max(resolution['affected_device_count_window'], 
                        resolution['statistical_analysis_window'])
            if window not in window_distribution:
                window_distribution[window] = []
            window_distribution[window].append(rt)
        
        # Log distribution if mixed types or large window
        if (max_time_window > 15 and len(release_type_counts) > 0) or len(release_type_counts) > 1:
            from src.utils.logger import logger, log_operation
            # Convert release_type_distribution to string for ES keyword field
            release_type_dist_str = ",".join(f"{k}:{v}" for k, v in release_type_counts.items())
            log_operation(
                "BULK FETCH TIME WINDOW: Release type distribution analysis",
                details={
                    "window_distribution": {k: len(v) for k, v in window_distribution.items()},
                    "total_vtcs": len(vtc_entries),
                    "note": "Pre-release VTCs require 60-day window" if max_time_window >= 60 else "Using optimized window"
                },
                status="info",
                # Top-level attributes for ES/Grafana queries
                max_time_window=max_time_window,
                release_type_distribution=release_type_dist_str
            )
        
        return max_time_window, cached_resolutions
    
    def _execute_step_with_monitoring(self, step_config: Dict[str, Any], 
                                     context: Dict[str, Any], 
                                     step_index: int) -> None:
        """
        Execute a pipeline step with performance monitoring and logging.
        
        Args:
            step_config: Step configuration
            context: Execution context
            step_index: Index of step in pipeline
        """
        step_name = step_config["step_name"]
        start_time = time.time()
        
        
        try:
            # Validate inputs are available
            validation_errors = PipelineConfigValidator.validate_context_inputs(step_config, context)
            if validation_errors:
                raise PipelineConfigurationError(f"Input validation failed: {validation_errors}")
            
            # Execute the step
            self._execute_step(step_config, context)

            duration = time.time() - start_time

            # Log successful step completion with OTEL attributes
            self.logger.info(
                f"Completed pipeline step: {step_name}",
                extra={
                    "step_name": step_name,
                    "feature": context["_metadata"]["feature"],
                    "vtc_id": context["_metadata"]["vtc_id"],
                    "correlation_id": context["_metadata"]["correlation_id"],
                    # Top-level attributes for ES/Grafana queries
                    "step_status": "success",
                    "step_duration_seconds": round(duration, 3)
                }
            )

        except Exception as e:
            duration = time.time() - start_time
            self.logger.error(
                f"Failed pipeline step: {step_name}",
                extra={
                    "step_name": step_name,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                    "feature": context["_metadata"]["feature"],
                    "vtc_id": context["_metadata"]["vtc_id"],
                    "correlation_id": context["_metadata"]["correlation_id"],
                    # Top-level attributes for ES/Grafana queries
                    "step_status": "failed",
                    "step_duration_seconds": round(duration, 3)
                }
            )
            raise
    
    def _prepare_pipeline_data(self, raw_data: Any, context: Dict[str, Any]) -> Any:
        """
        Prepare data for pipeline processing, handling hierarchical if needed.
        
        Args:
            raw_data: Raw input data (DataFrame, list, etc.)
            context: Execution context
            
        Returns:
            Prepared data for pipeline processing
        """
        hierarchical_settings = self.config.get('hierarchical_settings', {})
        
        if hierarchical_settings.get('enabled', False):
            # Data should already be flattened by workflow coordinator
            # Just ensure proper structure
            if isinstance(raw_data, pd.DataFrame):
                # Add metric_path if missing
                if 'metric_path' not in raw_data.columns:
                    # Try to build metric_path from available columns
                    if 'parameter' in raw_data.columns:
                        raw_data['metric_path'] = raw_data['parameter']
                    else:
                        self.logger.warning("No metric_path or parameter column found in hierarchical data")
                
                # Ensure metric_level exists
                if 'metric_level' not in raw_data.columns:
                    raw_data['metric_level'] = 0
                    
            return raw_data
        else:
            # Traditional flat processing
            return raw_data
    
    def _execute_step(self, step_config: Dict[str, Any], context: Dict[str, Any]) -> None:
        """
        Execute a single pipeline step with proper I/O mapping.
        
        Args:
            step_config: Step configuration
            context: Execution context (modified in place)
        """
        # Get or create step instance
        step_instance = self._get_or_create_step_instance(step_config, context)
        
        # Get the method to execute
        method_name = step_config["method"]
        if not hasattr(step_instance, method_name):
            raise AttributeError(
                f"Class {step_config['class']} does not have method '{method_name}'"
            )
        method = getattr(step_instance, method_name)
        
        # Prepare input arguments from context
        input_args = {}
        for input_key in step_config.get("inputs", []):
            if input_key in context:
                input_args[input_key] = context[input_key]
            elif input_key == "pipeline_parameters":
                input_args[input_key] = context["_pipeline_parameters"]
            else:
                raise ValueError(
                    f"Required input '{input_key}' not found in context for step '{step_config['step_name']}'"
                )
        
        # Execute the method
        try:
            output = method(**input_args)
        except Exception as e:
            raise PipelineStepError(
                step_config["step_name"],
                f"Method execution failed: {str(e)}",
                e
            )
        
        # Map outputs back to context
        outputs = step_config.get("outputs", [])
        if outputs:
            if len(outputs) == 1:
                # Single output - store directly
                context[outputs[0]] = output
            elif isinstance(output, dict):
                # Multiple outputs - map from dictionary
                for output_key in outputs:
                    if output_key in output:
                        context[output_key] = output[output_key]
                    else:
                        # If output doesn't contain expected key, store entire output
                        context[output_key] = output
                        break
            else:
                # Non-dict output with multiple expected outputs
                # Store the same output under all keys
                for output_key in outputs:
                    context[output_key] = output
    
    def _get_or_create_step_instance(self, step_config: Dict[str, Any], 
                                    context: Dict[str, Any]) -> Any:
        """
        Get cached instance or create new instance for step class.
        
        Args:
            step_config: Step configuration
            context: Execution context
            
        Returns:
            Instance of the step class
        """
        cache_key = f"{step_config['module']}.{step_config['class']}"
        
        if cache_key in self._step_instances:
            return self._step_instances[cache_key]
        
        # Dynamically import module
        try:
            module = importlib.import_module(step_config["module"])
        except ImportError as e:
            raise ImportError(
                f"Cannot import module '{step_config['module']}': {str(e)}"
            )
        
        # Get class from module
        if not hasattr(module, step_config["class"]):
            raise AttributeError(
                f"Module '{step_config['module']}' does not have class '{step_config['class']}'"
            )
        cls = getattr(module, step_config["class"])
        
        # Prepare dependencies for instantiation
        dependencies = {}
        for dep_name in step_config.get("dependencies", []):
            if dep_name in context["_services"]:
                dependencies[dep_name] = context["_services"][dep_name]
            elif self.service_registry.has_service(dep_name):
                dependencies[dep_name] = self.service_registry.get_service(dep_name)
        
        # Instantiate class with dependencies
        try:
            instance = cls(**dependencies)
        except Exception as e:
            raise PipelineConfigurationError(
                f"Cannot instantiate class {step_config['class']}: {str(e)}"
            )
        
        # Cache instance
        self._step_instances[cache_key] = instance
        return instance