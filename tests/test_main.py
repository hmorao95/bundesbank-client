"""This module tests python -m bundesbank."""

from __future__ import annotations  # For postponed evaluation of annotations

import subprocess  # For running python -m bundesbank  # ruff: ignore[suspicious-subprocess-import] - runs python -m bundesbank --help
import sys  # For the interpreter path

from bundesbank import __main__ as entry  # For the __main__ module
from bundesbank import cli  # For the CLI module
from fakes import ROOT  # For the repository root


def test_main_module_runs_cli() -> None:
    """This function checks that python -m bundesbank runs the console-script entry point."""
    assert vars(entry)["cli"] is cli.cli


def test_python_dash_m_help() -> None:
    """This function checks that ``python -m bundesbank --help`` shows the help and exits 0."""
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
