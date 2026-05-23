"""Tests for orphaned-subprocess cancellation in AgentRuntime (issue #2974).

Verifies that stop() places the agent in its own process group and signals the
whole group, so child/grandchild processes are not left orphaned after a
run timeout.
"""

import os
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

from src.agent.runtime import AgentRuntime, RuntimeState, _new_group_popen_kwargs

_IS_WINDOWS = sys.platform.startswith("win")


# ---------------------------------------------------------------------------
# Popen kwargs selection
# ---------------------------------------------------------------------------

class TestNewGroupPopenKwargs(unittest.TestCase):
    def test_returns_dict(self):
        self.assertIsInstance(_new_group_popen_kwargs(), dict)

    @unittest.skipIf(_IS_WINDOWS, "POSIX-only assertion")
    def test_posix_uses_start_new_session(self):
        kwargs = _new_group_popen_kwargs()
        self.assertTrue(kwargs.get("start_new_session"))

    @unittest.skipUnless(_IS_WINDOWS, "Windows-only assertion")
    def test_windows_uses_new_process_group(self):
        kwargs = _new_group_popen_kwargs()
        self.assertIn("creationflags", kwargs)


# ---------------------------------------------------------------------------
# start() places process in its own group
# ---------------------------------------------------------------------------

class TestStartUsesNewGroup(unittest.TestCase):
    def test_start_passes_group_kwargs_to_popen(self):
        rt = AgentRuntime()
        captured = {}

        real_popen = subprocess.Popen

        def fake_popen(*args, **kwargs):
            captured.update(kwargs)
            # Return a lightweight long-lived process to avoid side effects
            return real_popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                **_new_group_popen_kwargs(),
            )

        with patch("src.agent.runtime.subprocess.Popen", side_effect=fake_popen):
            ok = rt.start("a1", ["dummy"])
        try:
            self.assertTrue(ok)
            if _IS_WINDOWS:
                self.assertIn("creationflags", captured)
            else:
                self.assertTrue(captured.get("start_new_session"))
        finally:
            rt.stop("a1", timeout=5)


# ---------------------------------------------------------------------------
# stop() signals the whole tree
# ---------------------------------------------------------------------------

class TestStopSignalsTree(unittest.TestCase):
    def test_signal_tree_called_on_stop(self):
        rt = AgentRuntime()
        # Launch a real, long-lived process
        ok = rt.start("agent-tree", [sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertTrue(ok)

        with patch.object(rt, "_signal_tree", wraps=rt._signal_tree) as spy:
            result = rt.stop("agent-tree", timeout=5)

        self.assertTrue(result)
        self.assertTrue(spy.called, "_signal_tree should be invoked during stop()")

    def test_stop_terminates_real_process(self):
        rt = AgentRuntime()
        ok = rt.start("agent-real", [sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertTrue(ok)
        proc = rt._processes["agent-real"]
        self.assertIsNone(proc.poll(), "process should be running before stop")

        result = rt.stop("agent-real", timeout=5)
        self.assertTrue(result)
        # Process must be dead now
        self.assertIsNotNone(proc.poll(), "process should be terminated after stop")
        self.assertEqual(rt.get_state("agent-real"), RuntimeState.STOPPED)

    @unittest.skipIf(_IS_WINDOWS, "Process-group reaping verified on POSIX")
    def test_child_process_killed_with_group(self):
        """A child spawned by the agent must die when the group is signalled."""
        rt = AgentRuntime()
        # Parent spawns a child that writes its PID then both sleep.
        # We verify the whole group is gone after stop.
        script = (
            "import os, time, subprocess, sys;"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
            "print(child.pid, flush=True);"
            "time.sleep(60)"
        )
        ok = rt.start("agent-parent", [sys.executable, "-c", script])
        self.assertTrue(ok)
        proc = rt._processes["agent-parent"]

        # Read the child's PID from stdout
        child_pid_line = proc.stdout.readline().decode().strip()
        child_pid = int(child_pid_line)

        # Sanity: child is alive
        os.kill(child_pid, 0)  # no exception means alive

        rt.stop("agent-parent", timeout=5)
        time.sleep(0.5)  # allow group signal to propagate

        # Child must now be gone
        with self.assertRaises((ProcessLookupError, OSError)):
            os.kill(child_pid, 0)


# ---------------------------------------------------------------------------
# stop() edge cases
# ---------------------------------------------------------------------------

class TestStopEdgeCases(unittest.TestCase):
    def test_stop_unknown_agent_returns_false(self):
        rt = AgentRuntime()
        self.assertFalse(rt.stop("does-not-exist"))

    def test_stop_already_dead_returns_false(self):
        rt = AgentRuntime()
        rt.start("short", [sys.executable, "-c", "pass"])
        proc = rt._processes["short"]
        proc.wait(timeout=5)  # let it exit
        self.assertFalse(rt.stop("short"))

    def test_force_kill_on_timeout(self):
        """A process that ignores SIGTERM must be force-killed."""
        rt = AgentRuntime()
        if _IS_WINDOWS:
            # On Windows terminate() is forceful; just verify stop reaps it.
            ok = rt.start("ignore-term", [sys.executable, "-c", "import time; time.sleep(30)"])
        else:
            # POSIX: trap SIGTERM and ignore so the timeout->SIGKILL path is exercised
            script = (
                "import signal, time;"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN);"
                "time.sleep(60)"
            )
            ok = rt.start("ignore-term", [sys.executable, "-c", script])
        self.assertTrue(ok)
        proc = rt._processes["ignore-term"]

        start = time.time()
        result = rt.stop("ignore-term", timeout=1)
        elapsed = time.time() - start

        self.assertTrue(result)
        self.assertIsNotNone(proc.poll(), "process must be dead after force kill")
        # Should not hang far beyond the timeout window
        self.assertLess(elapsed, 10)


# ---------------------------------------------------------------------------
# signal_tree fallback behaviour (mocked)
# ---------------------------------------------------------------------------

class TestSignalTreeFallback(unittest.TestCase):
    @unittest.skipIf(_IS_WINDOWS, "POSIX killpg fallback")
    def test_killpg_failure_falls_back_to_send_signal(self):
        rt = AgentRuntime()
        proc = MagicMock()
        proc.pid = 999999
        with patch("src.agent.runtime.os.getpgid", side_effect=ProcessLookupError):
            rt._signal_tree(proc, signal.SIGTERM)
        proc.send_signal.assert_called_once_with(signal.SIGTERM)

    @unittest.skipUnless(_IS_WINDOWS, "Windows terminate path")
    def test_windows_terminate_called(self):
        rt = AgentRuntime()
        proc = MagicMock()
        rt._signal_tree(proc, signal.SIGTERM)
        proc.terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
