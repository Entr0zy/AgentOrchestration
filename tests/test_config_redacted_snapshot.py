"""Tests for Config.to_redacted_dict() (#3015).

Diagnostic serialisation must mask sensitive-looking values while leaving
non-sensitive keys untouched and the original data unchanged.
"""

import pytest
from src.common.config import Config


def cfg(**data) -> Config:
    c = Config()
    for k, v in data.items():
        c.set(k, v)
    return c


REDACTED = "***REDACTED***"


class TestConfigRedactedSnapshot:

    # ── sensitive keys are masked ──────────────────────────────────────────

    def test_api_key_redacted(self):
        c = cfg(api_key="super-secret")
        assert c.to_redacted_dict()["api_key"] == REDACTED

    def test_password_redacted(self):
        c = cfg(password="hunter2")
        assert c.to_redacted_dict()["password"] == REDACTED

    def test_token_redacted(self):
        c = cfg(token="bearer-xyz")
        assert c.to_redacted_dict()["token"] == REDACTED

    def test_secret_redacted(self):
        c = cfg(secret="topsecret")
        assert c.to_redacted_dict()["secret"] == REDACTED

    def test_key_suffix_redacted(self):
        c = cfg(private_key="-----BEGIN...")
        assert c.to_redacted_dict()["private_key"] == REDACTED

    def test_credential_redacted(self):
        c = cfg(credential="basic:abc")
        assert c.to_redacted_dict()["credential"] == REDACTED

    # ── non-sensitive keys are preserved ──────────────────────────────────

    def test_non_sensitive_preserved(self):
        c = cfg(host="localhost", port=8080)
        snap = c.to_redacted_dict()
        assert snap["host"] == "localhost"
        assert snap["port"] == 8080

    def test_name_field_not_redacted(self):
        c = cfg(name="my-agent")
        assert c.to_redacted_dict()["name"] == "my-agent"

    # ── nested dicts recurse correctly ────────────────────────────────────

    def test_nested_sensitive_key_redacted(self):
        c = Config()
        c.set("db.password", "p@ssw0rd")
        c.set("db.host", "localhost")
        snap = c.to_redacted_dict()
        assert snap["db"]["password"] == REDACTED
        assert snap["db"]["host"] == "localhost"

    def test_deeply_nested_token_redacted(self):
        c = Config()
        c.set("auth.provider.token", "tok-abc")
        snap = c.to_redacted_dict()
        assert snap["auth"]["provider"]["token"] == REDACTED

    # ── original data unchanged ────────────────────────────────────────────

    def test_original_not_mutated(self):
        c = cfg(api_key="real-key")
        c.to_redacted_dict()
        # Internal data must be untouched
        assert c.get("api_key") == "real-key"
        assert c.to_dict()["api_key"] == "real-key"

    def test_to_dict_still_returns_plaintext(self):
        c = cfg(token="plain")
        assert c.to_dict()["token"] == "plain"

    # ── empty config ──────────────────────────────────────────────────────

    def test_empty_config_returns_empty_dict(self):
        c = Config()
        assert c.to_redacted_dict() == {}

    # ── case insensitivity ────────────────────────────────────────────────

    def test_uppercase_key_suffix_redacted(self):
        c = Config()
        # The key normalisation lowercases before matching
        c._data["API_KEY"] = "secret"
        snap = c.to_redacted_dict()
        assert snap["API_KEY"] == REDACTED

    # ── mixed snapshot ───��────────────────────────────────────────────────

    def test_mixed_config_partial_redaction(self):
        c = Config()
        c.set("host", "db.internal")
        c.set("port", 5432)
        c.set("password", "letmein")
        c.set("name", "prod-db")
        snap = c.to_redacted_dict()
        assert snap["host"] == "db.internal"
        assert snap["port"] == 5432
        assert snap["password"] == REDACTED
        assert snap["name"] == "prod-db"
