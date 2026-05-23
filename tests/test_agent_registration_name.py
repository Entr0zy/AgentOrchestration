"""Tests for blank/whitespace agent name rejection before POST (#2618)."""

import pytest
from src.agent.registry import AgentRegistry
from src.sdk.client import OrchestratorClient


class TestAgentRegistryNameValidation:
    """AgentRegistry.register() must reject blank or whitespace-only names."""

    def setup_method(self):
        self.registry = AgentRegistry()

    # ── Rejection cases ────────────────────────────────────────────────────────

    def test_empty_string_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.registry.register("", "worker")

    def test_whitespace_only_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.registry.register("   ", "worker")

    def test_tab_only_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.registry.register("\t", "worker")

    def test_newline_only_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.registry.register("\n", "worker")

    def test_mixed_whitespace_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.registry.register("  \t  \n  ", "worker")

    def test_none_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.registry.register(None, "worker")  # type: ignore[arg-type]

    def test_integer_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.registry.register(42, "worker")  # type: ignore[arg-type]

    # ── Valid cases ────────────────────────────────────────────────────────────

    def test_simple_name_accepted(self):
        agent_id = self.registry.register("my-agent", "worker")
        assert agent_id is not None
        agent = self.registry.get(agent_id)
        assert agent["name"] == "my-agent"

    def test_name_with_leading_trailing_spaces_is_accepted(self):
        """Names with leading/trailing spaces are valid (strip is only for blank-check)."""
        agent_id = self.registry.register("  agent-with-spaces  ", "worker")
        assert agent_id is not None

    def test_single_character_name_accepted(self):
        agent_id = self.registry.register("a", "worker")
        assert agent_id is not None

    def test_name_with_internal_spaces_accepted(self):
        agent_id = self.registry.register("my agent name", "worker")
        assert agent_id is not None

    def test_unicode_name_accepted(self):
        agent_id = self.registry.register("代理-001", "worker")
        assert agent_id is not None

    def test_multiple_agents_different_names(self):
        id1 = self.registry.register("agent-alpha", "typeA")
        id2 = self.registry.register("agent-beta", "typeB")
        assert id1 != id2


class TestSDKClientNameValidation:
    """OrchestratorClient.register_agent() must reject blank names before the HTTP POST."""

    def setup_method(self):
        self.client = OrchestratorClient(base_url="http://localhost:9999", api_key="test")

    # ── Rejection cases (ValueError raised before any network call) ───────────

    def test_empty_name_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.client.register_agent("", "worker")

    def test_whitespace_name_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.client.register_agent("   ", "worker")

    def test_tab_name_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.client.register_agent("\t\n", "worker")

    def test_none_name_raises(self):
        with pytest.raises(ValueError, match="non-empty"):
            self.client.register_agent(None, "worker")  # type: ignore[arg-type]

    def test_blank_check_happens_before_http(self):
        """ValueError must be raised without making any HTTP requests."""
        import unittest.mock as mock
        with mock.patch.object(self.client, '_request') as mock_req:
            with pytest.raises(ValueError):
                self.client.register_agent("", "worker")
            mock_req.assert_not_called()
