"""Tests for Config path expansion — tilde and relative path resolution (issue #2750)."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_config(directory: str, filename: str, data: dict) -> str:
    """Write a JSON config file and return the path string."""
    path = os.path.join(directory, filename)
    with open(path, "w") as f:
        json.dump(data, f)
    return path


# ---------------------------------------------------------------------------
# Config.load() path expansion
# ---------------------------------------------------------------------------

class TestConfigLoadExpandsPath(unittest.TestCase):
    """Config.load() must expand ~ and resolve relative paths."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.config_data = {"debug": True, "port": 9000}
        self.config_file = _write_config(self.tmpdir, "app.json", self.config_data)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_absolute_path_loads_correctly(self):
        from src.common.config import Config
        cfg = Config(self.config_file)
        self.assertEqual(cfg.get("debug"), True)
        self.assertEqual(cfg.get("port"), 9000)

    def test_tilde_path_is_expanded(self):
        """~ prefix must be expanded to home directory before open()."""
        from src.common.config import Config
        # Patch Path.expanduser to redirect ~ to our tmpdir
        home_cfg = _write_config(self.tmpdir, "home.json", {"home": True})
        home_dir = Path(self.tmpdir)

        with patch.object(Path, "expanduser", return_value=Path(home_cfg)):
            with patch.object(Path, "resolve", lambda self: self):
                cfg = Config("~/home.json")
                self.assertEqual(cfg.get("home"), True)

    def test_relative_path_is_resolved(self):
        """A relative path must be resolved against CWD before open()."""
        from src.common.config import Config
        original_cwd = os.getcwd()
        try:
            os.chdir(self.tmpdir)
            cfg = Config("app.json")  # relative path
            self.assertEqual(cfg.get("debug"), True)
        finally:
            os.chdir(original_cwd)

    def test_resolve_called_on_path(self):
        """Verify Path.resolve() is invoked during Config.load()."""
        from src.common.config import Config
        resolved_calls = []
        original_resolve = Path.resolve

        def tracking_resolve(self):
            resolved_calls.append(str(self))
            return original_resolve(self)

        with patch.object(Path, "resolve", tracking_resolve):
            Config(self.config_file)

        self.assertTrue(len(resolved_calls) > 0,
                        "Path.resolve() should be called when loading a config file")

    def test_expanduser_called_on_path(self):
        """Verify Path.expanduser() is invoked during Config.load()."""
        from src.common.config import Config
        expand_calls = []
        original_expand = Path.expanduser

        def tracking_expand(self):
            expand_calls.append(str(self))
            return original_expand(self)

        with patch.object(Path, "expanduser", tracking_expand):
            Config(self.config_file)

        self.assertTrue(len(expand_calls) > 0,
                        "Path.expanduser() should be called when loading a config file")

    def test_nonexistent_path_raises_file_not_found(self):
        """A path that doesn't exist should still raise FileNotFoundError."""
        from src.common.config import Config
        with self.assertRaises(FileNotFoundError):
            Config("/nonexistent/path/to/config.json")

    def test_nested_values_accessible_after_load(self):
        """Nested config values work correctly after path expansion."""
        from src.common.config import Config
        nested = {"db": {"host": "localhost", "port": 5432}}
        nested_file = _write_config(self.tmpdir, "nested.json", nested)
        cfg = Config(nested_file)
        self.assertEqual(cfg.get("db.host"), "localhost")
        self.assertEqual(cfg.get("db.port"), 5432)

    def test_no_config_path_creates_empty_config(self):
        """Config() with no path must not raise and starts empty."""
        from src.common.config import Config
        cfg = Config()
        self.assertIsNone(cfg.get("anything"))


# ---------------------------------------------------------------------------
# CLI --config flag expansion
# ---------------------------------------------------------------------------

class TestCLIConfigFlag(unittest.TestCase):
    """CLI must pass the --config value to Config, benefiting from path expansion."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.config_data = {"level": "info"}
        self.config_file = _write_config(self.tmpdir, "cli.json", self.config_data)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_cli_accepts_config_flag(self):
        """--config flag must be accepted without error (uses absolute path)."""
        from src.cli.main import cli
        # 'init' is local-only, no network calls
        try:
            cli(argv=["--config", self.config_file, "init", "myproject"])
        except SystemExit as exc:
            self.assertEqual(exc.code, 0, f"cli exited with non-zero code: {exc.code}")

    def test_cli_no_config_flag_does_not_crash(self):
        """CLI without --config must work (empty Config)."""
        from src.cli.main import cli
        try:
            cli(argv=["init", "myproject"])
        except SystemExit as exc:
            self.assertEqual(exc.code, 0)

    def test_cli_config_relative_path(self):
        """--config with a relative path is accepted when CWD is the config dir."""
        from src.cli.main import cli
        original_cwd = os.getcwd()
        try:
            os.chdir(self.tmpdir)
            cli(argv=["--config", "cli.json", "init", "relpathtest"])
        except SystemExit as exc:
            self.assertEqual(exc.code, 0)
        finally:
            os.chdir(original_cwd)


# ---------------------------------------------------------------------------
# Integration: Path object used in Config.load
# ---------------------------------------------------------------------------

class TestConfigLoadUsesPathlib(unittest.TestCase):
    """Config.load must use pathlib.Path, not raw string open()."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_path_object_accepted(self):
        """Config.load() must accept a str path and work correctly."""
        from src.common.config import Config
        data = {"key": "value"}
        fpath = _write_config(self.tmpdir, "p.json", data)
        cfg = Config()
        cfg.load(fpath)
        self.assertEqual(cfg.get("key"), "value")

    def test_double_load_overwrites(self):
        """Calling load() twice replaces config with the new file's content."""
        from src.common.config import Config
        f1 = _write_config(self.tmpdir, "a.json", {"x": 1})
        f2 = _write_config(self.tmpdir, "b.json", {"y": 2})
        cfg = Config(f1)
        self.assertEqual(cfg.get("x"), 1)
        cfg.load(f2)
        self.assertIsNone(cfg.get("x"))
        self.assertEqual(cfg.get("y"), 2)


if __name__ == "__main__":
    unittest.main()
