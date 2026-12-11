"""Tests for the package interface: exports and versions."""

from __future__ import annotations

import tomllib

import bundesbank
from bundesbank.client import RATE_LIMIT
from fakes import ROOT


def test_versions_agree() -> None:
    """Check versions agree."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert bundesbank.__version__ == version
    assert f'version: "{version}"' in citation
    assert f"(v{version})" in readme


def test_exports() -> None:
    """Check exports."""
    assert set(bundesbank.__all__) >= {"Bundesbank", "BundesbankError", "main"}
    assert RATE_LIMIT.per_minute == 30
    assert "no published limit" in RATE_LIMIT.source
