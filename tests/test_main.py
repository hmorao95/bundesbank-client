"""Tests for python -m bundesbank."""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs python -m bundesbank --help
import sys

from bundesbank import __main__ as entry
from bundesbank import cli
from fakes import ROOT


def test_main_module_runs_cli() -> None:
    """Check python -m bundesbank runs the console-script entry point."""
    assert vars(entry)["cli"] is cli.cli


def test_python_dash_m_help() -> None:
    """Check python dash m help."""
    result = subprocess.run(
        [sys.executable, "-m", "bundesbank", "--help"],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PAGER": "cat",
            "PYTHONPATH": str(ROOT / "src"),
            "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", ""),
        },
        timeout=120,
    )
    assert result.returncode == 0
    assert "--lang" in result.stdout + result.stderr
