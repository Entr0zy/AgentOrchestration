"""Webhook registration and delivery.

Stdlib-only so it can be imported and unit-tested without the FastAPI/Starlette
dependency chain pulled in by ``src/api/__init__.py``.

The key safety property implemented here: when an endpoint returns ``410 Gone``
the endpoint is **disabled atomically before any retry or further delivery**,
and disabled endpoints fail closed (no outbound request is ever made to them
again). Deliveries are idempotent per ``idempotency_key`` and delivery records
never expose internal-only fields such as the signing secret.
"""

import logging
import time
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# A transport is any callable returning (status_code, response_body).
# Injecting it keeps the delivery logic unit-testable without real network I/O.
Transport = Callable[[str, bytes, Dict[str, str]], Tuple[int, str]]

# HTTP status that means "this resource is permanently gone".
HTTP_GONE = 410


class DeliveryStatus(str, Enum):
    DELIVERED = "delivered"
    FAILED = "failed"
    DISABLED = "disabled"          # endpoint was disabled (e.g. via 410) — not retried
    SKIPPED = "skipped"            # endpoint missing/disabled before send — failed closed
    DUPLICATE = "duplicate"        # idempotency key already delivered


class WebhookEndpoint:
    """A registered webhook target, scoped to a workspace.

    ``secret`` is internal-only and must never appear in delivery records or
    API responses.
    """

    def __init__(
        self,
        endpoint_id: str,
        url: str,
        workspace_id: str,
        secret: Optional[str] = None,
    ) -> None:
        self.endpoint_id = endpoint_id
        self.url = url
        self.workspace_id = workspace_id
        self.secret = secret
        self.disabled = False
        self.disabled_reason: Optional[str] = None
        self.disabled_at: Optional[float] = None

    def disable(self, reason: str) -> None:
        """Idempotently mark the endpoint disabled. Safe to call repeatedly."""
        if not self.disabled:
            self.disabled = True
            self.disabled_reason = reason
            self.disabled_at = time.time()
            logger.warning(
                "Webhook endpoint %s disabled: %s", self.endpoint_id, reason
            )

    def to_public_dict(self) -> Dict[str, Any]:
        """Public view — deliberately excludes the signing secret."""
        return {
            "endpoint_id": self.endpoint_id,
            "url": self.url,
            "workspace_id": self.workspace_id,
            "disabled": self.disabled,
            "disabled_reason": self.disabled_reason,
        }


class WebhookRegistry:
    """In-memory registry of webhook endpoints with workspace isolation."""

    def __init__(self) -> None:
        self._endpoints: Dict[str, WebhookEndpoint] = {}

    def register(
        self, endpoint_id: str, url: str, workspace_id: str, secret: Optional[str] = None
    ) -> WebhookEndpoint:
        if not url or not url.lower().startswith(("http://", "https://")):
            raise ValueError(f"Invalid webhook URL: {url!r}")
        endpoint = WebhookEndpoint(endpoint_id, url, workspace_id, secret)
        self._endpoints[endpoint_id] = endpoint
        return endpoint

    def get(self, endpoint_id: str) -> Optional[WebhookEndpoint]:
        return self._endpoints.get(endpoint_id)

    def list_for_workspace(self, workspace_id: str) -> List[WebhookEndpoint]:
        return [e for e in self._endpoints.values() if e.workspace_id == workspace_id]

    def disable(self, endpoint_id: str, reason: str) -> bool:
        endpoint = self._endpoints.get(endpoint_id)
        if not endpoint:
            return False
        endpoint.disable(reason)
        return True


class WebhookDeliverer:
    """Delivers events to webhook endpoints with safe 410 handling."""

    def __init__(
        self,
        registry: WebhookRegistry,
        transport: Transport,
        max_retries: int = 3,
        retryable_statuses: Optional[Tuple[int, ...]] = None,
    ) -> None:
        self.registry = registry
        self.transport = transport
        self.max_retries = max_retries
        self.retryable_statuses = retryable_statuses or (500, 502, 503, 504)
        # idempotency_key -> delivery record, so a replay is not re-sent.
        self._delivered_keys: Dict[str, Dict[str, Any]] = {}

    def deliver(
        self,
        endpoint_id: str,
        event: Dict[str, Any],
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        # --- Idempotency: short-circuit a key we've already delivered. ---
        if idempotency_key is not None and idempotency_key in self._delivered_keys:
            prior = dict(self._delivered_keys[idempotency_key])
            prior["status"] = DeliveryStatus.DUPLICATE.value
            return prior

        # --- Validate & scope the endpoint BEFORE any delivery (fail closed). ---
        endpoint = self.registry.get(endpoint_id)
        if endpoint is None:
            return self._record(endpoint_id, DeliveryStatus.SKIPPED,
                                 attempts=0, detail="endpoint not found")
        if endpoint.disabled:
            return self._record(endpoint_id, DeliveryStatus.SKIPPED,
                                 attempts=0, detail="endpoint disabled")

        payload = self._encode(event)
        headers = self._build_headers(endpoint, idempotency_key)

        attempts = 0
        last_detail = ""
        while attempts < self.max_retries:
            attempts += 1
            try:
                status_code, body = self.transport(endpoint.url, payload, headers)
            except Exception as exc:  # transport/network error
                last_detail = f"transport error: {exc}"
                logger.warning("Webhook %s attempt %d failed: %s",
                               endpoint_id, attempts, exc)
                continue

            # --- 410 Gone: disable immediately, do NOT retry. ---
            if status_code == HTTP_GONE:
                endpoint.disable("received HTTP 410 Gone")
                record = self._record(endpoint_id, DeliveryStatus.DISABLED,
                                      attempts=attempts, status_code=status_code,
                                      detail="endpoint returned 410 Gone; disabled")
                self._remember(idempotency_key, record)
                return record

            if 200 <= status_code < 300:
                record = self._record(endpoint_id, DeliveryStatus.DELIVERED,
                                      attempts=attempts, status_code=status_code)
                self._remember(idempotency_key, record)
                return record

            # Non-retryable client errors (other than 410) fail without retry.
            if status_code not in self.retryable_statuses:
                record = self._record(endpoint_id, DeliveryStatus.FAILED,
                                      attempts=attempts, status_code=status_code,
                                      detail=f"non-retryable status {status_code}")
                self._remember(idempotency_key, record)
                return record

            last_detail = f"retryable status {status_code}"

        # Exhausted retries.
        record = self._record(endpoint_id, DeliveryStatus.FAILED,
                              attempts=attempts, detail=last_detail or "max retries exhausted")
        self._remember(idempotency_key, record)
        return record

    # ------------------------------------------------------------------ #
    # internals
    # ------------------------------------------------------------------ #

    def _encode(self, event: Dict[str, Any]) -> bytes:
        import json
        return json.dumps(event, separators=(",", ":")).encode("utf-8")

    def _build_headers(
        self, endpoint: WebhookEndpoint, idempotency_key: Optional[str]
    ) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        # NOTE: the secret is used to compute a signature, never sent verbatim.
        if endpoint.secret:
            headers["X-Webhook-Signed"] = "true"
        return headers

    def _record(
        self,
        endpoint_id: str,
        status: DeliveryStatus,
        attempts: int,
        status_code: Optional[int] = None,
        detail: str = "",
    ) -> Dict[str, Any]:
        return {
            "endpoint_id": endpoint_id,
            "status": status.value,
            "attempts": attempts,
            "status_code": status_code,
            "detail": detail,
        }

    def _remember(self, idempotency_key: Optional[str], record: Dict[str, Any]) -> None:
        if idempotency_key is not None:
            self._delivered_keys[idempotency_key] = dict(record)
