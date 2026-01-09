"""
ATA Context Builder - Unified context building for OpenTelemetry log enrichment.

This module provides a centralized way to build ATA correlation context from
multiple sources (Lambda event, VTC entry, Lambda context) and ensures all
required fields are present.

The context builder:
1. Merges VTC context, ATA context, and feature-specific context
2. Validates against the attribute registry
3. Returns flat dict structure for Grafana dashboard correlation
4. Integrates with otel_lambda.ata_context for automatic log injection

Usage in Lambda handler (src/app.py):
    from shared.ATA.observability.ata_context_builder import build_ata_context

    # Build context from Lambda event and context
    context_dict = build_ata_context(
        event=event,
        lambda_context=context,
        feature=event.get('feature'),
    )

    # Set context via OTEL layer (propagates to all logs automatically)
    from otel_lambda.ata_context import set_ata_context
    set_ata_context(**context_dict)

Usage in workflow coordinator (for VTC-specific context):
    from shared.ATA.observability.ata_context_builder import build_vtc_context

    vtc_context = build_vtc_context(vtc_entry, feature="crashes")
    set_ata_context(**vtc_context)
"""

import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Union
from dataclasses import dataclass, field


# Import registry for validation
try:
    from .otel_attribute_registry import get_attribute_registry
    REGISTRY_AVAILABLE = True
except ImportError:
    REGISTRY_AVAILABLE = False


@dataclass
class ATAContextBuilder:
    """
    Builder for unified ATA correlation context.

    Aggregates context from multiple sources:
    - Lambda event parameters (feature, partner, platform, compare_date)
    - AWS Lambda context (request_id, function name, memory, timeout)
    - VTC entry (run_id, versions, penetrations, device counts)
    - Pipeline configuration (release_type, comparison_type)

    All fields are returned as flat key-value pairs for easy serialization
    and Grafana dashboard filtering.
    """

    feature: str
    event: Dict[str, Any]
    lambda_context: Optional[Any] = None
    vtc_entry: Optional[Dict[str, Any]] = None
    pipeline_params: Optional[Dict[str, Any]] = None

    # Built context storage
    _context: Dict[str, Any] = field(default_factory=dict)
    _validation_errors: List[str] = field(default_factory=list)

    def __post_init__(self):
        """Initialize the builder with event-derived fields."""
        # Extract basic event fields
        self._context['feature'] = self.feature
        self._context['partner'] = self._sanitize(self.event.get('partner'))
        self._context['platform'] = self._sanitize(self.event.get('platform'))
        self._context['compare_date'] = self._sanitize(self.event.get('compare_date'))

    @staticmethod
    def _sanitize(value: Any) -> str:
        """Sanitize a value to string, handling None and special types."""
        if value is None:
            return 'unknown'
        if hasattr(value, '__class__') and value.__class__.__name__ == 'ObjectId':
            return str(value)
        return str(value)

    @staticmethod
    def _extract_aws_request_id(lambda_context: Any) -> Optional[str]:
        """Extract AWS request ID from Lambda context."""
        if lambda_context is None:
            return None
        return getattr(lambda_context, 'request_id', None) or getattr(lambda_context, 'aws_request_id', None)

    @staticmethod
    def _extract_function_name(lambda_context: Any) -> Optional[str]:
        """Extract function name from Lambda context."""
        if lambda_context is None:
            return None
        return getattr(lambda_context, 'function_name', None) or getattr(lambda_context, 'function_name', None)

    @staticmethod
    def _extract_memory_size(lambda_context: Any) -> Optional[int]:
        """Extract memory size from Lambda context."""
        if lambda_context is None:
            return None
        return getattr(lambda_context, 'memory_limit_in_mb', None)

    @staticmethod
    def _extract_remaining_time(lambda_context: Any) -> Optional[float]:
        """Extract remaining time in milliseconds from Lambda context."""
        if lambda_context is None:
            return None
        return getattr(lambda_context, 'get_remaining_time_in_millis', lambda: None)()

    def add_lambda_context(self) -> 'ATAContextBuilder':
        """
        Add AWS Lambda execution context fields.

        Uses dot notation to match existing ES mapping:
        - lambda.invocation_id: AWS request ID for tracing
        - lambda.function_name: Function name
        - lambda.memory_size: Allocated memory in MB
        - lambda.remaining_ms: Remaining time before timeout
        """
        if self.lambda_context:
            request_id = self._extract_aws_request_id(self.lambda_context)
            if request_id:
                self._context['lambda.invocation_id'] = request_id

            function_name = self._extract_function_name(self.lambda_context)
            if function_name:
                self._context['lambda.function_name'] = function_name

            memory_size = self._extract_memory_size(self.lambda_context)
            if memory_size:
                self._context['lambda.memory_size'] = memory_size

            remaining_ms = self._extract_remaining_time(self.lambda_context)
            if remaining_ms is not None:
                self._context['lambda.remaining_ms'] = remaining_ms

        return self

    def add_vtc_context(self, vtc_entry: Dict[str, Any]) -> 'ATAContextBuilder':
        """
        Add VTC (Version to Compare) entry context fields.

        Adds:
        - run_id: Unique analysis run identifier (from VTC _id or run_id field)
        - base_version: Base firmware version for comparison
        - compare_version: Version being evaluated
        - base_image_name: Alternative base version field
        - compare_image_name: Alternative compare version field
        - release_type: pre or post release
        - comparison_type: standard, gate_wise, etc.
        - penetration: User penetration group
        - base_device_count_total: Total devices in base population
        - compare_device_count_total: Total devices in compare population

        Args:
            vtc_entry: VTC entry dictionary from version_to_compare collection
        """
        self.vtc_entry = vtc_entry

        # Extract run_id (prefer explicit field, fall back to _id)
        run_id = vtc_entry.get('run_id') or vtc_entry.get('_id')
        if run_id:
            self._context['run_id'] = self._sanitize(run_id)

        # Version fields
        if vtc_entry.get('base_version'):
            self._context['base_version'] = str(vtc_entry['base_version'])
        if vtc_entry.get('compare_version'):
            self._context['compare_version'] = str(vtc_entry['compare_version'])

        # Alternative image name fields
        if vtc_entry.get('base_image_name'):
            self._context['base_image_name'] = str(vtc_entry['base_image_name'])
        if vtc_entry.get('compare_image_name'):
            self._context['compare_image_name'] = str(vtc_entry['compare_image_name'])

        # Release classification
        if vtc_entry.get('release_type'):
            self._context['release_type'] = str(vtc_entry['release_type'])
        if vtc_entry.get('comparison_type'):
            self._context['comparison_type'] = str(vtc_entry['comparison_type'])

        # Penetration
        penetration = vtc_entry.get('penetration') or vtc_entry.get('current_penetration')
        if penetration:
            self._context['penetration'] = str(penetration)

        # Device counts
        if vtc_entry.get('base_device_count_total'):
            self._context['base_device_count_total'] = int(vtc_entry['base_device_count_total'])
        if vtc_entry.get('compare_device_count_total'):
            self._context['compare_device_count_total'] = int(vtc_entry['compare_device_count_total'])

        # Store VTC entry for later reference
        self.vtc_entry = vtc_entry

        return self

    def add_pipeline_context(self, pipeline_params: Dict[str, Any]) -> 'ATAContextBuilder':
        """
        Add pipeline execution context fields.

        Adds:
        - algorithm: Algorithm used (3_sigma, etc.)
        - operation: Current operation being performed
        - status: Status of the operation

        Args:
            pipeline_params: Pipeline parameters dictionary
        """
        self.pipeline_params = pipeline_params

        if pipeline_params.get('algorithm'):
            self._context['algorithm'] = str(pipeline_params['algorithm'])
        if pipeline_params.get('operation'):
            self._context['operation'] = str(pipeline_params['operation'])
        if pipeline_params.get('status'):
            self._context['status'] = str(pipeline_params['status'])

        return self

    def add_service_context(self) -> 'ATAContextBuilder':
        """
        Add ECS service context fields.

        Uses dot notation to match existing ES mapping:
        - service.name: Service name (ata-{feature})
        - service.type: Service type (analysis)
        - service.environment: Environment (production, development)
        - service.version: Service version
        - service.namespace: Service namespace
        - deployment.environment: Deployment environment
        """
        self._context['service.name'] = f"ata-{self.feature}"
        self._context['service.type'] = 'analysis'
        self._context['service.environment'] = os.environ.get('ENVIRONMENT', 'development')
        self._context['service.version'] = os.environ.get('SERVICE_VERSION', '1.0.0')
        self._context['service.namespace'] = 'ata'
        self._context['deployment.environment'] = os.environ.get('ENVIRONMENT', 'development')

        return self

    def add_ecs_fields(self) -> 'ATAContextBuilder':
        """
        Add ECS (Elastic Common Schema) standard fields.

        Uses dot notation to match existing ES mapping:
        - event.kind: Event kind (event)
        - event.category: Event category (process, analysis)
        - event.type: Event type (info)
        - event.dataset: Dataset name (ata)
        - event.module: Module name (automated_threshold_analysis)
        - log.level: Log level (info)
        """
        self._context['event.kind'] = 'event'
        self._context['event.category'] = ['process', 'analysis']
        self._context['event.type'] = 'info'
        self._context['event.dataset'] = 'ata'
        self._context['event.module'] = 'automated_threshold_analysis'
        self._context['log.level'] = 'info'

        return self

    def add_custom_fields(self, **kwargs: Any) -> 'ATAContextBuilder':
        """
        Add custom fields to the context.

        Args:
            **kwargs: Key-value pairs to add to context.
                     None values are filtered out.
        """
        for key, value in kwargs.items():
            if value is not None:
                self._context[key] = self._sanitize(value) if isinstance(value, (str, int, float, bool)) else value

        return self

    def build(self, validate: bool = True) -> Dict[str, Any]:
        """
        Build and return the complete context dictionary.

        Args:
            validate: If True, validate against attribute registry (when available)

        Returns:
            Flat dictionary with all correlation fields
        """
        # Add service context if not already present (check for dot notation)
        if 'service.name' not in self._context:
            self.add_service_context()

        # Add ECS fields if not already present (check for dot notation)
        if 'event.kind' not in self._context:
            self.add_ecs_fields()

        # Validate against registry if requested and available
        if validate and REGISTRY_AVAILABLE:
            registry = get_attribute_registry()
            validation = registry.validate_attributes(self._context, self.feature)

            if validation['errors']:
                self._validation_errors.extend(validation['errors'])

        return dict(self._context)

    def get_validation_errors(self) -> List[str]:
        """Return any validation errors from the last build."""
        return self._validation_errors.copy()

    def get_context(self) -> Dict[str, Any]:
        """Get the current context without building (for partial builds)."""
        return dict(self._context)


# =============================================================================
# Convenience Functions
# =============================================================================

def build_ata_context(
    event: Dict[str, Any],
    lambda_context: Optional[Any] = None,
    feature: Optional[str] = None,
    vtc_entry: Optional[Dict[str, Any]] = None,
    pipeline_params: Optional[Dict[str, Any]] = None,
    include_ecs: bool = True,
    validate: bool = False,
) -> Dict[str, Any]:
    """
    Build complete ATA context from Lambda event and context.

    This is the primary entry point for setting ATA context in the Lambda handler.
    Call this once at Lambda start, then pass the result to set_ata_context().

    Args:
        event: Lambda event dictionary
        lambda_context: AWS Lambda context object
        feature: Feature name (extracted from event if not provided)
        vtc_entry: Optional VTC entry for version correlation fields
        pipeline_params: Optional pipeline parameters
        include_ecs: Include ECS standard fields (default: True)
        validate: Validate against attribute registry (default: False)

    Returns:
        Flat dictionary with all correlation fields

    Example:
        from shared.ATA.observability.ata_context_builder import build_ata_context
        from otel_lambda.ata_context import set_ata_context

        context = build_ata_context(event, lambda_context)
        set_ata_context(**context)
    """
    # Extract feature from event if not provided
    if feature is None:
        feature = event.get('feature', 'unknown')

    # Create builder and add all context sources
    builder = ATAContextBuilder(feature=feature, event=event, lambda_context=lambda_context)

    builder.add_lambda_context()

    if vtc_entry:
        builder.add_vtc_context(vtc_entry)

    if pipeline_params:
        builder.add_pipeline_context(pipeline_params)

    if include_ecs:
        builder.add_ecs_fields()
        builder.add_service_context()

    return builder.build(validate=validate)


def build_vtc_context(
    vtc_entry: Dict[str, Any],
    feature: str,
    include_ecs: bool = False,
) -> Dict[str, Any]:
    """
    Build VTC-specific context for correlation in marker results.

    Use this in workflow coordinators when processing individual VTC entries.
    The context is merged with existing ATA context via set_ata_context.

    Args:
        vtc_entry: VTC entry dictionary
        feature: Feature name
        include_ecs: Include ECS fields (default: False for marker results)

    Returns:
        Flat dictionary with VTC correlation fields

    Example:
        from shared.ATA.observability.ata_context_builder import build_vtc_context
        from otel_lambda.ata_context import set_ata_context

        vtc_ctx = build_vtc_context(vtc_entry, feature="crashes")
        set_ata_context(**vtc_ctx)
    """
    context = {
        'run_id': ATAContextBuilder._sanitize(vtc_entry.get('run_id') or vtc_entry.get('_id', 'unknown')),
        'base_version': str(vtc_entry.get('base_version', 'unknown')),
        'compare_version': str(vtc_entry.get('compare_version', 'unknown')),
        'compare_date': str(vtc_entry.get('compare_date', 'unknown')),
        'partner': str(vtc_entry.get('partner', 'unknown')),
        'platform': str(vtc_entry.get('platform', 'unknown')),
        'feature': feature,
    }

    # Add optional fields
    if vtc_entry.get('base_image_name'):
        context['base_image_name'] = str(vtc_entry['base_image_name'])
    if vtc_entry.get('compare_image_name'):
        context['compare_image_name'] = str(vtc_entry['compare_image_name'])
    if vtc_entry.get('release_type'):
        context['release_type'] = str(vtc_entry['release_type'])
    if vtc_entry.get('comparison_type'):
        context['comparison_type'] = str(vtc_entry['comparison_type'])
    if vtc_entry.get('penetration') or vtc_entry.get('current_penetration'):
        context['penetration'] = str(vtc_entry.get('penetration') or vtc_entry.get('current_penetration'))
    if vtc_entry.get('base_device_count_total'):
        context['base_device_count_total'] = int(vtc_entry['base_device_count_total'])
    if vtc_entry.get('compare_device_count_total'):
        context['compare_device_count_total'] = int(vtc_entry['compare_device_count_total'])

    return context


def get_correlation_fields(context: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract only correlation fields from a context dictionary.

    Useful for including in marker results where you want key correlation
    fields but not the entire context.

    Args:
        context: Full context dictionary

    Returns:
        Dictionary with only correlation fields:
        - run_id, feature, partner, platform, compare_date
        - base_version, compare_version
        - release_type, comparison_type, penetration
    """
    correlation_keys = {
        'run_id', 'feature', 'partner', 'platform', 'compare_date',
        'base_version', 'compare_version', 'base_image_name', 'compare_image_name',
        'release_type', 'comparison_type', 'penetration',
        'base_device_count_total', 'compare_device_count_total',
        'lambda.invocation_id',  # Dot notation to match ES mapping
    }

    return {k: v for k, v in context.items() if k in correlation_keys and v is not None}


def merge_contexts(*contexts: Dict[str, Any]) -> Dict[str, Any]:
    """
    Merge multiple context dictionaries.

    Later contexts override earlier ones for duplicate keys.
    None values are filtered out.

    Args:
        *contexts: Context dictionaries to merge

    Returns:
        Merged context dictionary
    """
    merged = {}
    for ctx in contexts:
        if ctx:
            for key, value in ctx.items():
                if value is not None:
                    merged[key] = value
    return merged


# CLI for testing
if __name__ == "__main__":
    # Simulate Lambda event
    test_event = {
        'feature': 'crashes',
        'partner': 'comcast',
        'platform': 'SCXI11BEI',
        'compare_date': '2024-11-14',
    }

    # Simulate VTC entry
    test_vtc = {
        '_id': 'test-run-id-123',
        'base_version': 'v1.0.0',
        'compare_version': 'v1.1.0',
        'release_type': 'post',
        'comparison_type': 'standard',
        'penetration': 'I1',
        'base_device_count_total': 50000,
        'compare_device_count_total': 52000,
    }

    # Build context
    context = build_ata_context(
        event=test_event,
        feature='crashes',
        vtc_entry=test_vtc,
        include_ecs=True,
    )

    print("\n" + "=" * 70)
    print("ATA CONTEXT BUILDER TEST")
    print("=" * 70)
    print("\nBuilt context:")
    for key, value in sorted(context.items()):
        print(f"  {key}: {value}")

    # Test correlation fields extraction
    correlation = get_correlation_fields(context)
    print("\nCorrelation fields only:")
    for key, value in sorted(correlation.items()):
        print(f"  {key}: {value}")

    print("\n" + "=" * 70)
