"""Minimal logging utilities for test environments.

This module is intentionally lightweight so unit tests that expect
``src.utils.logger_config`` can import a simple StructuredLogger without
pulling in the production logging dependencies.
"""

from __future__ import annotations

import logging
from typing import Optional


class StructuredLogger:
    """Tiny StructuredLogger replacement backed by ``logging.getLogger``."""

    def __init__(self, name: Optional[str] = None) -> None:
        self._logger = logging.getLogger(name or "ATA-Test")

    def info(self, msg: str, *args, **kwargs) -> None:  # pragma: no cover - passthrough
        self._logger.info(msg, *args, **kwargs)

    def warning(self, msg: str, *args, **kwargs) -> None:  # pragma: no cover
        self._logger.warning(msg, *args, **kwargs)

    def error(self, msg: str, *args, **kwargs) -> None:  # pragma: no cover
        self._logger.error(msg, *args, **kwargs)

    def debug(self, msg: str, *args, **kwargs) -> None:  # pragma: no cover
        self._logger.debug(msg, *args, **kwargs)


def get_logger(name: Optional[str] = None) -> StructuredLogger:
    """Return a :class:`StructuredLogger` instance for compatibility."""

    return StructuredLogger(name)
