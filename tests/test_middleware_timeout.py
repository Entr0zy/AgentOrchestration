"""Tests for TimeoutMiddleware (#2550).

TimeoutMiddleware is a pure-ASGI class; these tests drive it directly via
mock scope / receive / send callables so no Starlette / FastAPI runtime is
required.  The module is loaded via importlib to bypass the src.api package
__init__ which has FastAPI as a hard dependency.
"""

import asyncio
import importlib.util
import logging
import pathlib
import pytest
from unittest.mock import AsyncMock, MagicMock

# Load timeout_middleware.py directly — avoids pulling in src/api/__init__.py
# (which imports fastapi/starlette, not installed in the CI test environment).
_mw_path = pathlib.Path(__file__).parent.parent / "src" / "api" / "timeout_middleware.py"
_spec = importlib.util.spec_from_file_location("_timeout_mw", str(_mw_path))
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
TimeoutMiddleware = _mod.TimeoutMiddleware


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def http_scope(method: str = "GET", path: str = "/") -> dict:
    return {"type": "http", "method": method, "path": path}


async def run(coro):
    """Run a coroutine on a fresh event loop (works regardless of pytest mode)."""
    return await coro


def run_sync(coro):
    return asyncio.run(coro)


class EventCollector:
    """Async callable that records every ASGI send event."""

    def __init__(self):
        self.events = []

    async def __call__(self, event):
        self.events.append(event)

    @property
    def start_event(self):
        return next((e for e in self.events if e["type"] == "http.response.start"), None)

    @property
    def body_event(self):
        return next((e for e in self.events if e["type"] == "http.response.body"), None)


# ---------------------------------------------------------------------------
# Normal request — passes through unchanged
# ---------------------------------------------------------------------------


class TestTimeoutMiddlewareNormal:

    def test_fast_request_passes_through(self):
        async def fast_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"OK", "more_body": False})

        collector = EventCollector()
        mw = TimeoutMiddleware(fast_app, timeout=5.0)
        run_sync(mw(http_scope(), None, collector))

        assert collector.start_event["status"] == 200

    def test_fast_request_body_forwarded(self):
        async def fast_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"hello", "more_body": False})

        collector = EventCollector()
        mw = TimeoutMiddleware(fast_app, timeout=5.0)
        run_sync(mw(http_scope(), None, collector))

        assert collector.body_event["body"] == b"hello"

    def test_timeout_attribute_stored(self):
        mw = TimeoutMiddleware(MagicMock(), timeout=15.0)
        assert mw.timeout == 15.0

    def test_default_timeout_is_30_seconds(self):
        mw = TimeoutMiddleware(MagicMock())
        assert mw.timeout == 30.0

    def test_non_http_scope_bypasses_timeout(self):
        """Lifespan and other scope types must be forwarded untouched."""
        received_scopes = []

        async def app(scope, receive, send):
            received_scopes.append(scope["type"])

        mw = TimeoutMiddleware(app, timeout=0.001)
        lifespan_scope = {"type": "lifespan"}
        run_sync(mw(lifespan_scope, None, None))

        assert received_scopes == ["lifespan"]


# ---------------------------------------------------------------------------
# Timeout — 504 response emitted
# ---------------------------------------------------------------------------


class TestTimeoutMiddlewareTimeout:

    def test_slow_request_returns_504(self):
        async def slow_app(scope, receive, send):
            await asyncio.sleep(10)

        collector = EventCollector()
        mw = TimeoutMiddleware(slow_app, timeout=0.01)
        run_sync(mw(http_scope(), None, collector))

        assert collector.start_event is not None
        assert collector.start_event["status"] == 504

    def test_slow_request_body_is_gateway_timeout(self):
        async def slow_app(scope, receive, send):
            await asyncio.sleep(10)

        collector = EventCollector()
        mw = TimeoutMiddleware(slow_app, timeout=0.01)
        run_sync(mw(http_scope(), None, collector))

        assert b"Gateway Timeout" in collector.body_event["body"]

    def test_504_includes_x_timeout_limit_header(self):
        async def slow_app(scope, receive, send):
            await asyncio.sleep(10)

        collector = EventCollector()
        mw = TimeoutMiddleware(slow_app, timeout=2.5)
        run_sync(mw(http_scope(), None, collector))

        headers = dict(collector.start_event["headers"])
        assert b"x-timeout-limit" in headers
        assert b"2.5" in headers[b"x-timeout-limit"]

    def test_504_more_body_is_false(self):
        async def slow_app(scope, receive, send):
            await asyncio.sleep(10)

        collector = EventCollector()
        mw = TimeoutMiddleware(slow_app, timeout=0.01)
        run_sync(mw(http_scope(), None, collector))

        assert collector.body_event.get("more_body") is False

    def test_timeout_logs_warning(self, caplog):
        async def slow_app(scope, receive, send):
            await asyncio.sleep(10)

        with caplog.at_level(logging.WARNING, logger="src.api.middleware"):
            collector = EventCollector()
            mw = TimeoutMiddleware(slow_app, timeout=0.01)
            run_sync(mw(http_scope("POST", "/heavy"), None, collector))

        assert any("timed out" in r.message.lower() for r in caplog.records)

    def test_timeout_log_does_not_expose_headers_or_body(self, caplog):
        """Ensure log records contain only method/path, not request payload."""
        secret = "super-secret-token"

        async def slow_app(scope, receive, send):
            await asyncio.sleep(10)

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/process",
            "headers": [(b"authorization", secret.encode())],
        }

        with caplog.at_level(logging.WARNING, logger="src.api.middleware"):
            collector = EventCollector()
            mw = TimeoutMiddleware(slow_app, timeout=0.01)
            run_sync(mw(scope, None, collector))

        for record in caplog.records:
            assert secret not in record.getMessage()


# ---------------------------------------------------------------------------
# State isolation — independent requests do not share state
# ---------------------------------------------------------------------------


class TestTimeoutMiddlewareIsolation:

    def test_first_request_timeout_does_not_affect_second(self):
        calls = []

        async def app(scope, receive, send):
            if scope["path"] == "/slow":
                await asyncio.sleep(10)
            else:
                calls.append("fast")
                await send({"type": "http.response.start", "status": 200, "headers": []})
                await send({"type": "http.response.body", "body": b"OK", "more_body": False})

        mw = TimeoutMiddleware(app, timeout=0.01)

        # First request times out
        c1 = EventCollector()
        run_sync(mw(http_scope("GET", "/slow"), None, c1))
        assert c1.start_event["status"] == 504

        # Second request succeeds
        c2 = EventCollector()
        run_sync(mw(http_scope("GET", "/fast"), None, c2))
        assert c2.start_event["status"] == 200
        assert calls == ["fast"]

    def test_multiple_concurrent_requests_independent(self):
        async def _run():
            results = []

            async def app(scope, receive, send):
                if scope["path"] == "/slow":
                    await asyncio.sleep(5)
                else:
                    await send({"type": "http.response.start", "status": 200, "headers": []})
                    await send({"type": "http.response.body", "body": b"OK", "more_body": False})

            mw = TimeoutMiddleware(app, timeout=0.02)
            c1 = EventCollector()
            c2 = EventCollector()
            await asyncio.gather(
                mw(http_scope("GET", "/slow"), None, c1),
                mw(http_scope("GET", "/fast"), None, c2),
            )
            return c1.start_event["status"], c2.start_event["status"]

        s1, s2 = asyncio.run(_run())
        assert s1 == 504
        assert s2 == 200
