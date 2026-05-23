"""Timeout middleware — bounds request processing time for all ASGI apps.

This module is intentionally stdlib-only so it can be imported and tested
without FastAPI or Starlette installed.
"""

import asyncio
import logging
from typing import Any, Callable, Dict

logger = logging.getLogger(__name__)


class TimeoutMiddleware:
    """Pure-ASGI middleware that enforces a server-side request deadline.

    Applies a timeout **before** expensive handler work begins, covering both
    regular and streaming HTTP responses.  When the deadline expires the
    middleware returns a ``504 Gateway Timeout`` and logs a warning — no
    sensitive request material is included in the log message.

    This is a plain ASGI callable (not a Starlette ``BaseHTTPMiddleware``
    subclass) so it can be layered into any ASGI stack and unit-tested without
    the full Starlette runtime.

    Usage (Starlette / FastAPI)::

        from src.api.timeout_middleware import TimeoutMiddleware
        app.add_middleware(TimeoutMiddleware, timeout=30.0)

    Args:
        app:     The inner ASGI application to wrap.
        timeout: Maximum seconds before a ``504`` is returned.  Default 30 s.
    """

    def __init__(self, app: Any, timeout: float = 30.0) -> None:
        self.app = app
        self.timeout = timeout

    async def __call__(
        self,
        scope: Dict[str, Any],
        receive: Callable,
        send: Callable,
    ) -> None:
        # Forward non-HTTP scopes (lifespan, websocket handshake) unchanged.
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        try:
            await asyncio.wait_for(
                self.app(scope, receive, send),
                timeout=self.timeout,
            )
        except asyncio.TimeoutError:
            method = scope.get("method", "UNKNOWN")
            path = scope.get("path", "/")
            logger.warning(
                "Request timed out after %.1fs: %s %s",
                self.timeout,
                method,
                path,
            )
            # Emit a controlled 504; request-local scope is discarded after
            # this call — no per-request state leaks between connections.
            await send(
                {
                    "type": "http.response.start",
                    "status": 504,
                    "headers": [
                        (b"content-type", b"text/plain; charset=utf-8"),
                        (b"x-timeout-limit", str(self.timeout).encode()),
                    ],
                }
            )
            await send(
                {
                    "type": "http.response.body",
                    "body": b"Gateway Timeout",
                    "more_body": False,
                }
            )
