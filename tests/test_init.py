"""This module tests the package interface: exports and versions."""

from __future__ import annotations  # For postponed evaluation of annotations

import tomllib  # For reading pyproject.toml

import bundesbank  # For the package's version and exports
from bundesbank.client import RATE_LIMIT  # For checking the published limit
from fakes import ROOT  # For the repository root


def test_versions_agree() -> None:
    """This function checks that the versions in pyproject.toml, CITATION.cff and the README agree."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert bundesbank.__version__ == version
    assert f'version: "{version}"' in citation
    assert f"(v{version})" in readme


def test_no_link_to_a_page_that_is_gone() -> None:
    """This function checks that nothing points to the two pages on www.bundesbank.de that answer HTTP 404."""
    gone = "www.bundesbank.de/en/statistics/time-series-databases"
    files = ("README.md", "CITATION.cff", "pyproject.toml", "src/bundesbank/client.py")
    assert [f for f in files if gone in (ROOT / f).read_text(encoding="utf-8")] == []
    assert gone not in RATE_LIMIT.source


def test_exports() -> None:
    """This function checks that the package exports its main names and the rate limit."""
    assert set(bundesbank.__all__) >= {"Bundesbank", "BundesbankError", "main"}
    assert RATE_LIMIT.per_minute == 30
    assert "no published limit" in RATE_LIMIT.source
