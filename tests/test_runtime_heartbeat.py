"""Tests for heartbeat terminal-state guard in AgentRuntime (#2608)."""

import subprocess
import pytest
from unittest.mock import MagicMock, patch
from src.agent.runtime import AgentRuntime, RuntimeState, _TERMINAL_STATES


def _make_running_runtime(agent_id: str = "agent-1") -> tuple:
    """Return (runtime, mock_proc) with the agent in RUNNING state."""
    runtime = AgentRuntime()
    mock_proc = MagicMock(spec=subprocess.Popen)
    mock_proc.poll.return_value = None  # still alive
    mock_proc.pid = 12345
    mock_proc.returncode = None  # not yet exited
    runtime._processes[agent_id] = mock_proc
    runtime._states[agent_id] = RuntimeState.RUNNING
    return runtime, mock_proc


class TestTerminalStateConstants:
    def test_stopped_is_terminal(self):
        assert RuntimeState.STOPPED in _TERMINAL_STATES

    def test_crashed_is_terminal(self):
        assert RuntimeState.CRASHED in _TERMINAL_STATES

    def test_running_is_not_terminal(self):
        assert RuntimeState.RUNNING not in _TERMINAL_STATES

    def test_starting_is_not_terminal(self):
        assert RuntimeState.STARTING not in _TERMINAL_STATES


class TestHeartbeatOnTerminalAgents:
    """heartbeat() must never revive a STOPPED or CRASHED agent."""

    def test_heartbeat_on_stopped_agent_returns_stopped(self):
        runtime = AgentRuntime()
        runtime._states["agent-1"] = RuntimeState.STOPPED
        state = runtime.heartbeat("agent-1")
        assert state == RuntimeState.STOPPED

    def test_heartbeat_on_crashed_agent_returns_crashed(self):
        runtime = AgentRuntime()
        runtime._states["agent-1"] = RuntimeState.CRASHED
        state = runtime.heartbeat("agent-1")
        assert state == RuntimeState.CRASHED

    def test_heartbeat_does_not_change_stopped_state(self):
        runtime = AgentRuntime()
        runtime._states["agent-1"] = RuntimeState.STOPPED
        # Multiple heartbeats must all return STOPPED — state is absorbing
        for _ in range(5):
            assert runtime.heartbeat("agent-1") == RuntimeState.STOPPED

    def test_heartbeat_does_not_change_crashed_state(self):
        runtime = AgentRuntime()
        runtime._states["agent-1"] = RuntimeState.CRASHED
        for _ in range(5):
            assert runtime.heartbeat("agent-1") == RuntimeState.CRASHED

    def test_heartbeat_on_terminal_does_not_touch_process(self):
        """A heartbeat on a terminal agent must not inspect or restart the process."""
        runtime = AgentRuntime()
        mock_proc = MagicMock(spec=subprocess.Popen)
        runtime._processes["agent-1"] = mock_proc
        runtime._states["agent-1"] = RuntimeState.STOPPED

        runtime.heartbeat("agent-1")
        mock_proc.poll.assert_not_called()

    def test_heartbeat_unknown_agent_returns_stopped(self):
        """Unknown agents have no process — heartbeat returns the default STOPPED."""
        runtime = AgentRuntime()
        state = runtime.heartbeat("unknown-agent")
        assert state == RuntimeState.STOPPED


class TestHeartbeatTransitionsRunningToTerminal:
    """heartbeat() must detect a died process and lock the state to CRASHED."""

    def test_heartbeat_detects_exited_process(self):
        runtime, mock_proc = _make_running_runtime()
        mock_proc.poll.return_value = 1  # process exited with code 1
        mock_proc.returncode = 1

        state = runtime.heartbeat("agent-1")
        assert state == RuntimeState.CRASHED

    def test_heartbeat_durably_stores_crashed(self):
        runtime, mock_proc = _make_running_runtime()
        mock_proc.poll.return_value = 1
        mock_proc.returncode = 1

        runtime.heartbeat("agent-1")
        # Subsequent calls must also return CRASHED without re-examining the process
        mock_proc.poll.return_value = None  # process "comes back" — must be ignored
        assert runtime.heartbeat("agent-1") == RuntimeState.CRASHED

    def test_heartbeat_on_live_process_returns_running(self):
        runtime, mock_proc = _make_running_runtime()
        state = runtime.heartbeat("agent-1")
        assert state == RuntimeState.RUNNING

    def test_heartbeat_on_starting_agent_returns_starting(self):
        runtime = AgentRuntime()
        runtime._states["agent-1"] = RuntimeState.STARTING
        state = runtime.heartbeat("agent-1")
        assert state == RuntimeState.STARTING


class TestStartGuardTerminalState:
    """start() must refuse to restart agents already in a terminal state."""

    def test_start_refused_when_stopped(self):
        runtime = AgentRuntime()
        runtime._states["agent-1"] = RuntimeState.STOPPED
        result = runtime.start("agent-1", ["echo", "hello"])
        assert result is False

    def test_start_refused_when_crashed(self):
        runtime = AgentRuntime()
        runtime._states["agent-1"] = RuntimeState.CRASHED
        result = runtime.start("agent-1", ["echo", "hello"])
        assert result is False

    def test_start_refused_does_not_launch_subprocess(self):
        runtime = AgentRuntime()
        runtime._states["agent-1"] = RuntimeState.CRASHED
        with patch("subprocess.Popen") as mock_popen:
            runtime.start("agent-1", ["echo", "hello"])
            mock_popen.assert_not_called()


class TestIsTerminal:
    def test_stopped_is_terminal(self):
        runtime = AgentRuntime()
        runtime._states["a"] = RuntimeState.STOPPED
        assert runtime.is_terminal("a") is True

    def test_crashed_is_terminal(self):
        runtime = AgentRuntime()
        runtime._states["a"] = RuntimeState.CRASHED
        assert runtime.is_terminal("a") is True

    def test_running_not_terminal(self):
        runtime = AgentRuntime()
        runtime._states["a"] = RuntimeState.RUNNING
        assert runtime.is_terminal("a") is False

    def test_unknown_agent_default_stopped_is_terminal(self):
        runtime = AgentRuntime()
        assert runtime.is_terminal("never-seen") is True
