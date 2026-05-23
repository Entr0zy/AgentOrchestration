"""Agent Runtime — Manages agent process lifecycle."""

import os
import signal
import subprocess
import logging
from enum import Enum
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class RuntimeState(Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    CRASHED = "crashed"


# States from which no further lifecycle transitions are permitted.
# A heartbeat or restart attempt on an agent in one of these states must be
# refused rather than silently reviving the run.
_TERMINAL_STATES = frozenset({RuntimeState.STOPPED, RuntimeState.CRASHED})


class AgentRuntime:
    def __init__(self):
        self._processes: Dict[str, subprocess.Popen] = {}
        self._states: Dict[str, RuntimeState] = {}

    def start(self, agent_id: str, command: list, env: Optional[Dict] = None) -> bool:
        # Refuse to start an agent that has already reached a terminal state.
        # Callers must explicitly remove / forget the agent before re-using the ID.
        current = self._states.get(agent_id)
        if current in _TERMINAL_STATES:
            logger.warning(
                "Agent %s is in terminal state %s and cannot be restarted; "
                "remove the agent entry first",
                agent_id,
                current.value,
            )
            return False

        if agent_id in self._processes and self._processes[agent_id].poll() is None:
            logger.warning(f"Agent {agent_id} is already running")
            return False

        self._states[agent_id] = RuntimeState.STARTING
        process_env = os.environ.copy()
        if env:
            process_env.update(env)
        process_env["AO_AGENT_ID"] = agent_id

        try:
            proc = subprocess.Popen(
                command,
                env=process_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self._processes[agent_id] = proc
            self._states[agent_id] = RuntimeState.RUNNING
            logger.info(f"Agent {agent_id} started (PID: {proc.pid})")
            return True
        except Exception as e:
            self._states[agent_id] = RuntimeState.CRASHED
            logger.error(f"Failed to start agent {agent_id}: {e}")
            return False

    def stop(self, agent_id: str, timeout: int = 10) -> bool:
        proc = self._processes.get(agent_id)
        if not proc or proc.poll() is not None:
            return False

        self._states[agent_id] = RuntimeState.STOPPING
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

        self._states[agent_id] = RuntimeState.STOPPED
        logger.info(f"Agent {agent_id} stopped")
        return True

    def get_state(self, agent_id: str) -> RuntimeState:
        proc = self._processes.get(agent_id)
        if proc and proc.poll() is not None:
            self._states[agent_id] = RuntimeState.CRASHED
        return self._states.get(agent_id, RuntimeState.STOPPED)

    def heartbeat(self, agent_id: str) -> RuntimeState:
        """Record a heartbeat for *agent_id* and return the current state.

        Unlike ``get_state``, ``heartbeat`` enforces the terminal-state guard:
        if the agent has already reached ``STOPPED`` or ``CRASHED`` it returns
        that terminal state immediately and does **not** attempt to restart or
        revive the process.  This prevents a periodic heartbeat loop from
        inadvertently reviving a completed run or overwriting the terminal
        outcome with a transient RUNNING observation.

        For agents that are still RUNNING, heartbeat verifies the underlying
        process is alive.  If the process has exited, the state is durably
        transitioned to CRASHED (a terminal state) and that state is returned.
        """
        current = self._states.get(agent_id, RuntimeState.STOPPED)

        # Terminal states are absorbing — never transition away from them.
        if current in _TERMINAL_STATES:
            return current

        proc = self._processes.get(agent_id)
        if proc is not None and proc.poll() is not None:
            # Process has exited; durably record CRASHED and return it.
            self._states[agent_id] = RuntimeState.CRASHED
            logger.warning(
                "Heartbeat: agent %s process exited (return code %s); "
                "marking terminal CRASHED",
                agent_id,
                proc.returncode,
            )
            return RuntimeState.CRASHED

        return current

    def is_terminal(self, agent_id: str) -> bool:
        """Return True if the agent has reached a terminal (non-restartable) state."""
        return self._states.get(agent_id, RuntimeState.STOPPED) in _TERMINAL_STATES

    def is_running(self, agent_id: str) -> bool:
        proc = self._processes.get(agent_id)
        return proc is not None and proc.poll() is None

# 2019-01-11T10:56:26 update

# 2019-01-22T16:22:30 update

# 2019-03-06T18:13:59 update

# 2019-03-15T11:30:16 update

# 2019-03-18T11:22:04 update

# 2019-03-29T09:30:22 update

# 2019-05-06T17:17:42 update

# 2019-07-08T10:46:12 update

# 2019-10-30T15:01:34 update

# 2019-11-21T11:27:06 update

# 2019-12-09T13:23:07 update

# 2020-02-18T14:01:01 update

# 2020-02-19T11:51:07 update

# 2020-02-27T18:21:38 update

# 2020-03-11T12:29:19 update

# 2020-04-13T09:43:50 update

# 2020-06-16T14:21:27 update

# 2020-08-12T12:52:15 update

# 2020-08-13T09:06:13 update

# 2020-09-10T08:08:18 update

# 2020-10-02T12:22:16 update

# 2020-10-14T13:05:00 update

# 2020-10-19T14:32:12 update

# 2021-02-11T08:23:22 update

# 2021-02-19T19:20:37 update

# 2021-03-24T19:22:10 update

# 2021-09-03T16:43:37 update

# 2021-10-11T10:53:14 update

# 2021-12-13T09:33:44 update

# 2022-01-04T11:11:12 update

# 2022-07-31T15:24:42 update

# 2022-08-05T19:33:18 update

# 2022-10-07T20:08:37 update

# 2022-10-20T09:08:52 update

# 2023-01-06T17:26:53 update

# 2023-01-12T18:21:29 update

# 2023-03-30T19:42:18 update

# 2023-06-06T16:43:56 update

# 2023-09-21T18:21:25 update

# 2024-01-02T10:34:11 update

# 2024-01-04T10:43:54 update

# 2024-03-28T11:14:49 update

# 2024-04-22T10:30:24 update

# 2024-05-16T14:19:27 update

# 2024-06-04T10:50:44 update

# 2024-08-08T20:51:15 update

# 2024-10-14T18:24:05 update

# 2024-10-28T09:06:13 update

# 2024-12-27T18:03:47 update

# 2025-01-03T09:46:58 update

# 2025-01-20T08:28:48 update

# 2025-02-21T20:23:27 update

# 2025-04-25T13:08:47 update

# 2025-06-11T20:51:12 update

# 2025-06-16T17:35:40 update

# 2025-08-01T19:35:37 update

# 2025-08-27T20:53:40 update

# 2026-01-15T13:31:14 update

# 2026-02-06T16:29:56 update

# 2026-04-02T10:38:48 update
