"""Tests for CLI handler dependency injection (#2554).

All tests pass a MagicMock OrchestratorClient so no network calls are made
and the tests complete in milliseconds.
"""

import sys
import pytest
from unittest.mock import MagicMock, call, patch

from src.cli.main import cli
from src.sdk.client import OrchestratorClient


def make_client(**overrides):
    """Return a MagicMock with OrchestratorClient spec and sensible defaults."""
    mock = MagicMock(spec=OrchestratorClient)
    mock.list_agents.return_value = {"agents": []}
    mock.get_agent.return_value = {"id": "agent-123", "name": "test-agent", "status": "running"}
    mock.register_agent.return_value = {"id": "agent-456"}
    for attr, val in overrides.items():
        setattr(mock, attr, val)
    return mock


# ---------------------------------------------------------------------------
# 'status' command — calls list_agents
# ---------------------------------------------------------------------------


class TestStatusCommand:

    def test_status_calls_list_agents(self, capsys):
        mock_client = make_client()
        cli(argv=["status"], client=mock_client)
        mock_client.list_agents.assert_called_once()

    def test_status_passes_filter_to_list_agents(self, capsys):
        mock_client = make_client()
        cli(argv=["status", "--filter-status", "running"], client=mock_client)
        mock_client.list_agents.assert_called_once_with(status="running")

    def test_status_no_filter_passes_none(self, capsys):
        mock_client = make_client()
        cli(argv=["status"], client=mock_client)
        mock_client.list_agents.assert_called_once_with(status=None)

    def test_status_prints_agent_count(self, capsys):
        mock_client = make_client()
        mock_client.list_agents.return_value = {
            "agents": [
                {"id": "a1", "name": "worker-1", "status": "running"},
                {"id": "a2", "name": "worker-2", "status": "stopped"},
            ]
        }
        cli(argv=["status"], client=mock_client)
        out = capsys.readouterr().out
        assert "2" in out  # count of agents shown

    def test_status_does_not_call_other_client_methods(self, capsys):
        mock_client = make_client()
        cli(argv=["status"], client=mock_client)
        mock_client.get_agent.assert_not_called()
        mock_client.register_agent.assert_not_called()


# ---------------------------------------------------------------------------
# 'logs' command — calls get_agent
# ---------------------------------------------------------------------------


class TestLogsCommand:

    def test_logs_calls_get_agent(self, capsys):
        mock_client = make_client()
        cli(argv=["logs", "agent-abc"], client=mock_client)
        mock_client.get_agent.assert_called_once_with("agent-abc")

    def test_logs_uses_agent_id_from_args(self, capsys):
        mock_client = make_client()
        mock_client.get_agent.return_value = {"id": "agent-xyz"}
        cli(argv=["logs", "agent-xyz"], client=mock_client)
        mock_client.get_agent.assert_called_once_with("agent-xyz")

    def test_logs_prints_tail_count(self, capsys):
        mock_client = make_client()
        cli(argv=["logs", "agent-abc", "--tail", "25"], client=mock_client)
        out = capsys.readouterr().out
        assert "25" in out

    def test_logs_default_tail_is_50(self, capsys):
        mock_client = make_client()
        cli(argv=["logs", "agent-abc"], client=mock_client)
        out = capsys.readouterr().out
        assert "50" in out

    def test_logs_does_not_call_list_agents(self, capsys):
        mock_client = make_client()
        cli(argv=["logs", "agent-abc"], client=mock_client)
        mock_client.list_agents.assert_not_called()


# ---------------------------------------------------------------------------
# 'deploy' command — calls register_agent
# ---------------------------------------------------------------------------


class TestDeployCommand:

    def test_deploy_calls_register_agent(self, capsys):
        mock_client = make_client()
        cli(argv=["deploy", "manifest.yaml"], client=mock_client)
        mock_client.register_agent.assert_called_once()

    def test_deploy_passes_manifest_as_name(self, capsys):
        mock_client = make_client()
        cli(argv=["deploy", "agent-manifest.yaml"], client=mock_client)
        call_kwargs = mock_client.register_agent.call_args
        assert call_kwargs[1].get("name") == "agent-manifest.yaml" or \
               (call_kwargs[0] and call_kwargs[0][0] == "agent-manifest.yaml")

    def test_deploy_accepts_custom_agent_type(self, capsys):
        mock_client = make_client()
        cli(argv=["deploy", "manifest.yaml", "--type", "worker"], client=mock_client)
        mock_client.register_agent.assert_called_once()
        _, kwargs = mock_client.register_agent.call_args
        assert "worker" in str(mock_client.register_agent.call_args)


# ---------------------------------------------------------------------------
# 'init' command — local only, no client call
# ---------------------------------------------------------------------------


class TestInitCommand:

    def test_init_does_not_call_client(self, capsys):
        mock_client = make_client()
        cli(argv=["init", "my-project"], client=mock_client)
        mock_client.list_agents.assert_not_called()
        mock_client.get_agent.assert_not_called()
        mock_client.register_agent.assert_not_called()

    def test_init_prints_project_name(self, capsys):
        mock_client = make_client()
        cli(argv=["init", "my-project"], client=mock_client)
        out = capsys.readouterr().out
        assert "my-project" in out


# ---------------------------------------------------------------------------
# Dependency injection mechanics
# ---------------------------------------------------------------------------


class TestClientInjection:

    def test_injected_client_is_used_not_replaced(self, capsys):
        """The exact mock passed in must be the one whose methods are called."""
        mock_client = make_client()
        cli(argv=["status"], client=mock_client)
        # list_agents was called on our object, not a new one
        assert mock_client.list_agents.called

    def test_no_client_created_when_provided(self, capsys):
        """OrchestratorClient() constructor must not be called when client is given."""
        mock_client = make_client()
        with patch("src.cli.main.OrchestratorClient") as MockCls:
            cli(argv=["status"], client=mock_client)
            MockCls.assert_not_called()

    def test_argv_none_uses_sys_argv(self):
        """Passing argv=None means argparse reads sys.argv — assert no crash."""
        mock_client = make_client()
        with patch.object(sys, "argv", ["ao", "status"]):
            cli(argv=None, client=mock_client)
        mock_client.list_agents.assert_called_once()

    def test_explicit_argv_overrides_sys_argv(self, capsys):
        """Explicit argv list is used instead of sys.argv."""
        mock_client = make_client()
        with patch.object(sys, "argv", ["ao", "logs", "should-not-be-used"]):
            cli(argv=["status"], client=mock_client)
        mock_client.list_agents.assert_called_once()
        mock_client.get_agent.assert_not_called()
