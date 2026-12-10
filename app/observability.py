"""Optional GlassFlow Rius observability integration."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import get_settings

logger = logging.getLogger(__name__)
_initialized = False


def init_observability() -> bool:
    """Initialize Rius tracing if enabled and configured."""
    global _initialized
    settings = get_settings()
    if settings.rius_disabled or not settings.rius_api_key:
        return False
    if _initialized:
        return True
    try:
        # Optional SDK integration: only active when installed and configured.
        import rius  # type: ignore[import-not-found]

        rius.init(
            api_key=settings.rius_api_key,
            service_name=settings.rius_service_name,
            capture_content=settings.rius_capture_content,
        )
        _initialized = True
        return True
    except ImportError:
        logger.info("Rius SDK not installed; continuing without external tracing.")
        return False
    except Exception as exc:
        logger.warning("Failed to initialize Rius observability: %s", exc)
        return False


@contextmanager
def trace_span(name: str, attributes: dict[str, Any] | None = None) -> Iterator[None]:
    """Wrap an execution block in a Rius span when active, otherwise no-op."""
    if not _initialized:
        yield
        return
    try:
        import rius  # type: ignore[import-not-found]

        with rius.span(name, attributes=attributes or {}):
            yield
    except Exception:
        yield
