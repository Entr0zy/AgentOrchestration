"""Tests for CLI logs --tail non-negative validation (#2580)."""

import sys
import pytest
from unittest.mock import patch
from src.cli.main import cli


def _run_cli(*args):
    """Run the CLI with the given argv and return (exit_code, stdout, stderr)."""
    with patch("sys.argv", ["ao", *args]):
        try:
            cli()
            return 0
        except SystemExit as e:
            return int(e.code) if e.code is not None else 0


class TestLogsTailValidation:
    """--tail must be a non-negative integer."""

    # ── Rejection cases ────────────────────────────────────────────────────────

    def test_negative_tail_exits_nonzero(self, capsys):
        with pytest.raises(SystemExit) as exc:
            with patch("sys.argv", ["ao", "logs", "agent-123", "--tail", "-1"]):
                cli()
        assert exc.value.code != 0

    def test_negative_tail_large_exits_nonzero(self, capsys):
        with pytest.raises(SystemExit) as exc:
            with patch("sys.argv", ["ao", "logs", "agent-abc", "-t", "-100"]):
                cli()
        assert exc.value.code != 0

    def test_negative_tail_prints_error(self, capsys):
        with pytest.raises(SystemExit):
            with patch("sys.argv", ["ao", "logs", "agent-xyz", "--tail", "-5"]):
                cli()
        captured = capsys.readouterr()
        assert "non-negative" in captured.err or "error" in captured.err.lower()

    # ── Valid cases ────────────────────────────────────────────────────────────

    def test_zero_tail_is_accepted(self, capsys):
        """tail=0 means no limit — should be accepted."""
        with patch("sys.argv", ["ao", "logs", "agent-123", "--tail", "0"]):
            cli()  # must not raise
        captured = capsys.readouterr()
        assert "agent-123" in captured.out

    def test_default_tail_50_is_accepted(self, capsys):
        with patch("sys.argv", ["ao", "logs", "agent-123"]):
            cli()
        captured = capsys.readouterr()
        assert "agent-123" in captured.out

    def test_positive_tail_is_accepted(self, capsys):
        with patch("sys.argv", ["ao", "logs", "agent-999", "--tail", "100"]):
            cli()
        captured = capsys.readouterr()
        assert "agent-999" in captured.out

    def test_tail_1_is_accepted(self, capsys):
        with patch("sys.argv", ["ao", "logs", "agent-1", "-t", "1"]):
            cli()
        captured = capsys.readouterr()
        assert "agent-1" in captured.out

    def test_tail_large_value_is_accepted(self, capsys):
        with patch("sys.argv", ["ao", "logs", "agent-big", "--tail", "100000"]):
            cli()
        captured = capsys.readouterr()
        assert "agent-big" in captured.out

    # ── Other commands unaffected ──────────────────────────────────────────────

    def test_init_command_still_works(self, capsys):
        with patch("sys.argv", ["ao", "init", "my_project"]):
            cli()
        captured = capsys.readouterr()
        assert "my_project" in captured.out

    def test_status_command_still_works(self, capsys):
        with patch("sys.argv", ["ao", "status"]):
            cli()
        captured = capsys.readouterr()
        assert "status" in captured.out.lower()
