"""
ATA Context Storage for Automatic Log Enrichment

Uses Python's contextvars (stdlib since 3.7) to store ATA-specific context
that will be automatically injected into ALL logs captured by the OTEL layer.

This solves the problem of logs from deep business logic missing ATA context
fields (feature, platform, partner, etc.) without requiring changes to
hundreds of existing logger.info() calls.

Usage in Lambda handler:
    from otel_lambda.ata_context import set_ata_context, clear_ata_context
    
    def lambda_handler(event, context):
        set_ata_context(
            analysis_id=analysis_id,
            feature=feature,
            platform=platform,
            partner=partner,
            ...
        )
        try:
            # All logs in this scope will have context fields
            ...
        finally:
            clear_ata_context()
"""
from contextvars import ContextVar
from typing import Dict, Any, Optional

_ata_context: ContextVar[Dict[str, Any]] = ContextVar('ata_context', default={})


def set_ata_context(**kwargs: Any) -> None:
    """
    Set ATA context fields that will be auto-injected into ALL logs.
    
    Fields are merged with existing context (new values override old).
    None values are filtered out.
    
    Args:
        **kwargs: Key-value pairs to add to context (e.g., feature="crashes")
    """
    current = _ata_context.get().copy()
    current.update({k: v for k, v in kwargs.items() if v is not None})
    _ata_context.set(current)


def get_ata_context() -> Dict[str, Any]:
    """
    Get a copy of the current ATA context.
    
    Returns:
        Dict with all currently set context fields
    """
    return _ata_context.get().copy()


def clear_ata_context() -> None:
    """
    Clear all ATA context fields.
    
    Call this at the end of each Lambda invocation (in finally block)
    to prevent context bleeding across warm starts.
    """
    _ata_context.set({})


def update_ata_context(key: str, value: Any) -> None:
    """
    Update a single context field.
    
    Args:
        key: Field name
        value: Field value (None will remove the key)
    """
    current = _ata_context.get().copy()
    if value is None:
        current.pop(key, None)
    else:
        current[key] = value
    _ata_context.set(current)


def remove_ata_context_key(key: str) -> None:
    """
    Remove a single key from context.
    
    Args:
        key: Field name to remove
    """
    current = _ata_context.get().copy()
    current.pop(key, None)
    _ata_context.set(current)
