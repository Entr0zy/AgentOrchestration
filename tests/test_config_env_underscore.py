"""Tests for Config._load_env_overrides literal-underscore support (#2588).

Convention
----------
  AO_KEY__SEGMENT   ->  key.segment   (__ = namespace/dot separator)
  AO_API_URL        ->  api_url       (_ = literal underscore, no nesting)
  AO_DB__API_KEY    ->  db.api_key    (mixed: nested namespace + literal _)
"""

import os
import pytest
from unittest.mock import patch
from src.common.config import Config


def env(**kwargs):
    """Helper: build a patched os.environ dict with the given AO_ vars."""
    return patch.dict(os.environ, kwargs, clear=False)


class TestConfigEnvLiteralUnderscore:

    # ── single _ → literal underscore in flat key ─────────────────────────

    def test_single_underscore_becomes_literal_underscore(self):
        with env(AO_API_URL="https://example.com"):
            c = Config()
        assert c.get("api_url") == "https://example.com"

    def test_single_underscore_not_treated_as_dot(self):
        with env(AO_API_URL="x"):
            c = Config()
        # Must NOT create nested key api -> url
        assert c.to_dict().get("api") is None

    def test_multi_word_key_with_underscores(self):
        with env(AO_MAX_RETRY_COUNT="5"):
            c = Config()
        assert c.get("max_retry_count") == "5"

    # ── double __ → dot/namespace separator ───────────────────────────────

    def test_double_underscore_becomes_dot(self):
        with env(AO_DATABASE__HOST="localhost"):
            c = Config()
        assert c.get("database.host") == "localhost"

    def test_multi_level_nesting(self):
        with env(AO_APP__API__TIMEOUT="30"):
            c = Config()
        assert c.get("app.api.timeout") == "30"

    def test_three_level_nesting(self):
        with env(AO_A__B__C="deep"):
            c = Config()
        assert c.get("a.b.c") == "deep"

    # ── mixed: __ and _ in same key ───────────────────────────────────────

    def test_double_underscore_with_literal_underscore_in_segment(self):
        with env(AO_DB__API_KEY="secret"):
            c = Config()
        assert c.get("db.api_key") == "secret"

    def test_mixed_multi_level(self):
        with env(AO_APP__DB__CONN_STRING="postgres://localhost/db"):
            c = Config()
        assert c.get("app.db.conn_string") == "postgres://localhost/db"

    # ── simple key (no underscore at all) ─────────────────────────────────

    def test_simple_key_no_underscore(self):
        with env(AO_VERBOSE="true"):
            c = Config()
        assert c.get("verbose") == "true"

    # ── case normalisation ─────────────────────────────────────────────────

    def test_key_lowercased(self):
        with env(AO_API_URL="v"):
            c = Config()
        assert c.get("api_url") == "v"

    def test_nested_key_lowercased(self):
        with env(AO_DATABASE__HOST="h"):
            c = Config()
        assert c.get("database.host") == "h"

    # ── non-AO_ vars are ignored ───────────────────────────────────────────

    def test_non_prefixed_var_ignored(self):
        with env(MY_DATABASE__HOST="x"):
            c = Config()
        assert c.get("database.host") is None
        assert c.get("my_database__host") is None

    # ── multiple vars coexist ─────────────────────────────────────────────

    def test_multiple_env_vars(self):
        with env(AO_API_URL="https://host", AO_DATABASE__HOST="db-host"):
            c = Config()
        assert c.get("api_url") == "https://host"
        assert c.get("database.host") == "db-host"

    # ── env override merges with file config ──────────────────────────────

    def test_env_override_merges_with_file_config(self, tmp_path):
        cfg = tmp_path / "cfg.json"
        cfg.write_text('{"api_url": "old", "other": "untouched"}')
        with env(AO_API_URL="new"):
            c = Config(str(cfg))
        assert c.get("api_url") == "new"
        assert c.get("other") == "untouched"

    # ── regression: existing dot-separated flat key still works ───────────

    def test_existing_set_and_get_still_work(self):
        c = Config()
        c.set("a.b.c", "val")
        assert c.get("a.b.c") == "val"
