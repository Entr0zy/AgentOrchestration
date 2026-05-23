"""Tests for AgentSandbox.apply_limits — disk quota via RLIMIT_FSIZE (issue #2992)."""

import logging
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from src.agent.sandbox import AgentSandbox, ResourceLimits


class TestResourceLimitsDefaults(unittest.TestCase):
    def test_default_cpu_time(self):
        rl = ResourceLimits()
        self.assertEqual(rl.cpu_time, 60)

    def test_default_memory_mb(self):
        rl = ResourceLimits()
        self.assertEqual(rl.memory_mb, 512)

    def test_default_disk_mb(self):
        rl = ResourceLimits()
        self.assertEqual(rl.disk_mb, 100)

    def test_custom_values(self):
        rl = ResourceLimits(cpu_time=30, memory_mb=256, disk_mb=50)
        self.assertEqual(rl.cpu_time, 30)
        self.assertEqual(rl.memory_mb, 256)
        self.assertEqual(rl.disk_mb, 50)


class TestApplyLimitsNoResource(unittest.TestCase):
    """apply_limits should silently skip when the resource module is unavailable."""

    def test_no_op_when_resource_none(self, caplog=None):
        """No exception raised when _resource is None (Windows/non-Linux)."""
        import src.agent.sandbox as sandbox_mod
        original = sandbox_mod._resource
        try:
            sandbox_mod._resource = None
            sb = AgentSandbox()
            # Should not raise
            sb.apply_limits("agent-1", ResourceLimits())
        finally:
            sandbox_mod._resource = original

    def test_no_op_logs_debug(self):
        import src.agent.sandbox as sandbox_mod
        original = sandbox_mod._resource
        try:
            sandbox_mod._resource = None
            sb = AgentSandbox()
            with self.assertLogs("src.agent.sandbox", level="DEBUG") as cm:
                sb.apply_limits("agent-x", ResourceLimits())
            self.assertTrue(any("unavailable" in line or "skipping" in line for line in cm.output))
        finally:
            sandbox_mod._resource = original


class TestApplyLimitsCPUAndMemory(unittest.TestCase):
    """apply_limits sets CPU and memory rlimits correctly."""

    def _mock_resource(self):
        mock_res = MagicMock()
        mock_res.RLIMIT_CPU = 0
        mock_res.RLIMIT_AS = 9
        mock_res.RLIMIT_FSIZE = 1
        mock_res.error = OSError
        return mock_res

    def test_sets_cpu_limit(self):
        import src.agent.sandbox as sandbox_mod
        mock_res = self._mock_resource()
        original = sandbox_mod._resource
        try:
            sandbox_mod._resource = mock_res
            sb = AgentSandbox()
            sb.apply_limits("ag1", ResourceLimits(cpu_time=45, memory_mb=128, disk_mb=10))
            mock_res.setrlimit.assert_any_call(mock_res.RLIMIT_CPU, (45, 45))
        finally:
            sandbox_mod._resource = original

    def test_sets_memory_limit(self):
        import src.agent.sandbox as sandbox_mod
        mock_res = self._mock_resource()
        original = sandbox_mod._resource
        try:
            sandbox_mod._resource = mock_res
            sb = AgentSandbox()
            sb.apply_limits("ag2", ResourceLimits(memory_mb=256))
            expected = 256 * 1024 * 1024
            mock_res.setrlimit.assert_any_call(mock_res.RLIMIT_AS, (expected, expected))
        finally:
            sandbox_mod._resource = original

    def test_sets_disk_fsize_limit(self):
        import src.agent.sandbox as sandbox_mod
        mock_res = self._mock_resource()
        original = sandbox_mod._resource
        try:
            sandbox_mod._resource = mock_res
            sb = AgentSandbox()
            sb.apply_limits("ag3", ResourceLimits(disk_mb=50))
            expected = 50 * 1024 * 1024
            mock_res.setrlimit.assert_any_call(mock_res.RLIMIT_FSIZE, (expected, expected))
        finally:
            sandbox_mod._resource = original

    def test_skips_fsize_when_not_available(self):
        """If the platform has no RLIMIT_FSIZE attr, it must not raise."""
        import src.agent.sandbox as sandbox_mod
        mock_res = self._mock_resource()
        del mock_res.RLIMIT_FSIZE  # simulate missing attribute
        original = sandbox_mod._resource
        try:
            sandbox_mod._resource = mock_res
            sb = AgentSandbox()
            # Should complete without raising AttributeError
            sb.apply_limits("ag4", ResourceLimits(disk_mb=50))
            # RLIMIT_FSIZE should not have been set
            calls = [str(c) for c in mock_res.setrlimit.call_args_list]
            self.assertFalse(any("FSIZE" in c for c in calls))
        finally:
            sandbox_mod._resource = original


class TestApplyLimitsErrorHandling(unittest.TestCase):
    """apply_limits should warn but not propagate rlimit errors."""

    def _mock_resource_raising(self, exc_type):
        mock_res = MagicMock()
        mock_res.RLIMIT_CPU = 0
        mock_res.RLIMIT_AS = 9
        mock_res.RLIMIT_FSIZE = 1
        mock_res.error = exc_type
        mock_res.setrlimit.side_effect = exc_type("mocked error")
        return mock_res

    def test_cpu_error_does_not_propagate(self):
        import src.agent.sandbox as sandbox_mod
        mock_res = self._mock_resource_raising(OSError)
        original = sandbox_mod._resource
        try:
            sandbox_mod._resource = mock_res
            sb = AgentSandbox()
            # No exception
            sb.apply_limits("err1", ResourceLimits())
        finally:
            sandbox_mod._resource = original

    def test_value_error_does_not_propagate(self):
        import src.agent.sandbox as sandbox_mod
        mock_res = self._mock_resource_raising(ValueError)
        original = sandbox_mod._resource
        try:
            sandbox_mod._resource = mock_res
            sb = AgentSandbox()
            sb.apply_limits("err2", ResourceLimits())
        finally:
            sandbox_mod._resource = original


class TestSandboxLifecycle(unittest.TestCase):
    """Sanity-check create/destroy/get_path still work after refactor."""

    def test_create_and_get_path(self):
        import tempfile, shutil
        tmp = tempfile.mkdtemp()
        try:
            sb = AgentSandbox(base_path=tmp)
            p = sb.create("agent-lifecycle")
            self.assertTrue(p.exists())
            self.assertEqual(sb.get_path("agent-lifecycle"), p)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_destroy_removes_path(self):
        import tempfile, shutil
        tmp = tempfile.mkdtemp()
        try:
            sb = AgentSandbox(base_path=tmp)
            p = sb.create("agent-del")
            self.assertTrue(p.exists())
            result = sb.destroy("agent-del")
            self.assertTrue(result)
            self.assertFalse(p.exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_destroy_unknown_returns_false(self):
        sb = AgentSandbox()
        self.assertFalse(sb.destroy("nonexistent"))

    def test_cleanup_all(self):
        import tempfile, shutil
        tmp = tempfile.mkdtemp()
        try:
            sb = AgentSandbox(base_path=tmp)
            p1 = sb.create("a1")
            p2 = sb.create("a2")
            sb.cleanup_all()
            self.assertFalse(p1.exists())
            self.assertFalse(p2.exists())
            self.assertEqual(len(sb._sandboxes), 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
