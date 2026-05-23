"""Tests for safe 410 Gone handling in webhook delivery (issue #2832).

The webhook module lives in src/api/webhook.py but is loaded directly via
importlib so the FastAPI/Starlette import chain in src/api/__init__.py is not
triggered (FastAPI is not a test dependency).
"""

import importlib.util
import os
import unittest
from typing import Dict, List, Tuple


# ---------------------------------------------------------------------------
# Load src/api/webhook.py without importing the src.api package
# ---------------------------------------------------------------------------

_WEBHOOK_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "src", "api", "webhook.py",
)
_spec = importlib.util.spec_from_file_location("ao_webhook_under_test", _WEBHOOK_PATH)
webhook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(webhook)

WebhookRegistry = webhook.WebhookRegistry
WebhookDeliverer = webhook.WebhookDeliverer
WebhookEndpoint = webhook.WebhookEndpoint
DeliveryStatus = webhook.DeliveryStatus
HTTP_GONE = webhook.HTTP_GONE


# ---------------------------------------------------------------------------
# Fake transports
# ---------------------------------------------------------------------------

class RecordingTransport:
    """Records every call and returns a scripted (status, body) sequence."""

    def __init__(self, responses: List[Tuple[int, str]]):
        self.responses = list(responses)
        self.calls: List[Tuple[str, bytes, Dict[str, str]]] = []

    def __call__(self, url: str, payload: bytes, headers: Dict[str, str]):
        self.calls.append((url, payload, dict(headers)))
        if self.responses:
            return self.responses.pop(0)
        return (200, "ok")


def _make(registry_responses, endpoint_id="ep-1", workspace="ws-1", **kwargs):
    registry = WebhookRegistry()
    registry.register(endpoint_id, "https://example.com/hook", workspace, secret="s3cr3t")
    transport = RecordingTransport(registry_responses)
    deliverer = WebhookDeliverer(registry, transport, **kwargs)
    return registry, transport, deliverer


# ---------------------------------------------------------------------------
# Registration & validation
# ---------------------------------------------------------------------------

class TestRegistration(unittest.TestCase):
    def test_register_returns_endpoint(self):
        reg = WebhookRegistry()
        ep = reg.register("e1", "https://x.io/h", "ws-1")
        self.assertEqual(ep.endpoint_id, "e1")
        self.assertFalse(ep.disabled)

    def test_register_rejects_invalid_url(self):
        reg = WebhookRegistry()
        with self.assertRaises(ValueError):
            reg.register("e1", "ftp://bad", "ws-1")

    def test_register_rejects_empty_url(self):
        reg = WebhookRegistry()
        with self.assertRaises(ValueError):
            reg.register("e1", "", "ws-1")

    def test_workspace_isolation(self):
        reg = WebhookRegistry()
        reg.register("a", "https://x.io/a", "ws-1")
        reg.register("b", "https://x.io/b", "ws-2")
        reg.register("c", "https://x.io/c", "ws-1")
        ws1 = reg.list_for_workspace("ws-1")
        self.assertEqual({e.endpoint_id for e in ws1}, {"a", "c"})


# ---------------------------------------------------------------------------
# Secret is never exposed
# ---------------------------------------------------------------------------

class TestSecretNotExposed(unittest.TestCase):
    def test_public_dict_omits_secret(self):
        ep = WebhookEndpoint("e1", "https://x.io/h", "ws-1", secret="TOPSECRET")
        public = ep.to_public_dict()
        self.assertNotIn("secret", public)
        self.assertNotIn("TOPSECRET", str(public))

    def test_delivery_record_omits_secret(self):
        _, _, deliverer = _make([(200, "ok")])
        rec = deliverer.deliver("ep-1", {"event": "x"})
        self.assertNotIn("secret", rec)
        self.assertNotIn("s3cr3t", str(rec))


# ---------------------------------------------------------------------------
# 410 Gone handling — the core of the issue
# ---------------------------------------------------------------------------

class TestGoneHandling(unittest.TestCase):
    def test_410_disables_endpoint(self):
        registry, _, deliverer = _make([(HTTP_GONE, "gone")])
        rec = deliverer.deliver("ep-1", {"event": "x"})
        self.assertEqual(rec["status"], DeliveryStatus.DISABLED.value)
        self.assertTrue(registry.get("ep-1").disabled)
        self.assertIn("410", registry.get("ep-1").disabled_reason)

    def test_410_is_not_retried(self):
        """A 410 must stop immediately — exactly one transport call."""
        _, transport, deliverer = _make([(HTTP_GONE, "gone")], max_retries=5)
        deliverer.deliver("ep-1", {"event": "x"})
        self.assertEqual(len(transport.calls), 1,
                         "410 must not trigger retries")

    def test_disabled_endpoint_fails_closed_on_next_delivery(self):
        """After a 410 disables an endpoint, later deliveries make NO request."""
        _, transport, deliverer = _make([(HTTP_GONE, "gone")])
        deliverer.deliver("ep-1", {"event": "first"})
        calls_after_first = len(transport.calls)
        rec2 = deliverer.deliver("ep-1", {"event": "second"})
        self.assertEqual(rec2["status"], DeliveryStatus.SKIPPED.value)
        self.assertEqual(len(transport.calls), calls_after_first,
                         "no outbound request may be made to a disabled endpoint")

    def test_disable_is_idempotent(self):
        ep = WebhookEndpoint("e1", "https://x.io/h", "ws-1")
        ep.disable("reason A")
        first_at = ep.disabled_at
        ep.disable("reason B")
        # Reason and timestamp must not change on repeat disable
        self.assertEqual(ep.disabled_reason, "reason A")
        self.assertEqual(ep.disabled_at, first_at)


# ---------------------------------------------------------------------------
# Successful delivery & retry behaviour
# ---------------------------------------------------------------------------

class TestDeliveryAndRetry(unittest.TestCase):
    def test_successful_delivery(self):
        _, transport, deliverer = _make([(200, "ok")])
        rec = deliverer.deliver("ep-1", {"event": "x"})
        self.assertEqual(rec["status"], DeliveryStatus.DELIVERED.value)
        self.assertEqual(rec["attempts"], 1)
        self.assertEqual(len(transport.calls), 1)

    def test_retries_on_5xx_then_succeeds(self):
        _, transport, deliverer = _make([(503, "busy"), (502, "bad"), (200, "ok")],
                                         max_retries=5)
        rec = deliverer.deliver("ep-1", {"event": "x"})
        self.assertEqual(rec["status"], DeliveryStatus.DELIVERED.value)
        self.assertEqual(rec["attempts"], 3)
        self.assertEqual(len(transport.calls), 3)

    def test_exhausts_retries_on_persistent_5xx(self):
        _, transport, deliverer = _make([(503, "busy")] * 10, max_retries=3)
        rec = deliverer.deliver("ep-1", {"event": "x"})
        self.assertEqual(rec["status"], DeliveryStatus.FAILED.value)
        self.assertEqual(len(transport.calls), 3)

    def test_non_retryable_4xx_fails_without_retry(self):
        _, transport, deliverer = _make([(400, "bad request")], max_retries=5)
        rec = deliverer.deliver("ep-1", {"event": "x"})
        self.assertEqual(rec["status"], DeliveryStatus.FAILED.value)
        self.assertEqual(len(transport.calls), 1)

    def test_transport_exception_is_retried(self):
        class FlakyTransport:
            def __init__(self):
                self.n = 0
            def __call__(self, url, payload, headers):
                self.n += 1
                if self.n < 2:
                    raise ConnectionError("boom")
                return (200, "ok")

        registry = WebhookRegistry()
        registry.register("ep-1", "https://x.io/h", "ws-1")
        flaky = FlakyTransport()
        deliverer = WebhookDeliverer(registry, flaky, max_retries=5)
        rec = deliverer.deliver("ep-1", {"event": "x"})
        self.assertEqual(rec["status"], DeliveryStatus.DELIVERED.value)
        self.assertEqual(flaky.n, 2)


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------

class TestIdempotency(unittest.TestCase):
    def test_duplicate_key_not_resent(self):
        _, transport, deliverer = _make([(200, "ok"), (200, "ok")])
        rec1 = deliverer.deliver("ep-1", {"event": "x"}, idempotency_key="k-1")
        rec2 = deliverer.deliver("ep-1", {"event": "x"}, idempotency_key="k-1")
        self.assertEqual(rec1["status"], DeliveryStatus.DELIVERED.value)
        self.assertEqual(rec2["status"], DeliveryStatus.DUPLICATE.value)
        # Only one outbound request despite two deliver() calls
        self.assertEqual(len(transport.calls), 1)

    def test_idempotency_key_in_headers(self):
        _, transport, deliverer = _make([(200, "ok")])
        deliverer.deliver("ep-1", {"event": "x"}, idempotency_key="abc-123")
        _, _, headers = transport.calls[0]
        self.assertEqual(headers.get("Idempotency-Key"), "abc-123")

    def test_different_keys_both_sent(self):
        _, transport, deliverer = _make([(200, "ok"), (200, "ok")])
        deliverer.deliver("ep-1", {"event": "x"}, idempotency_key="k-1")
        deliverer.deliver("ep-1", {"event": "y"}, idempotency_key="k-2")
        self.assertEqual(len(transport.calls), 2)


# ---------------------------------------------------------------------------
# Missing endpoint fails closed
# ---------------------------------------------------------------------------

class TestFailClosed(unittest.TestCase):
    def test_unknown_endpoint_skipped_no_request(self):
        registry = WebhookRegistry()
        transport = RecordingTransport([(200, "ok")])
        deliverer = WebhookDeliverer(registry, transport)
        rec = deliverer.deliver("nope", {"event": "x"})
        self.assertEqual(rec["status"], DeliveryStatus.SKIPPED.value)
        self.assertEqual(len(transport.calls), 0)


if __name__ == "__main__":
    unittest.main()
