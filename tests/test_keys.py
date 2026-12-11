"""Tests for bundesbank.keys."""

from __future__ import annotations

import pytest

import bundesbank
from bundesbank import keys


def test_split_series_id() -> None:
    """Check split series id."""
    assert bundesbank.split_series_id(" BBEX3.D.USD.EUR.BB.AC.000 ") == (
        "BBEX3",
        "D.USD.EUR.BB.AC.000",
    )
    for bad in ("BBEX3", "BBEX3/D.USD", ".D.USD"):
        with pytest.raises(ValueError, match="not a Bundesbank series id"):
            bundesbank.split_series_id(bad)


def test_flow_id() -> None:
    """Check flow id."""
    assert keys._flow_id("BBK,BBEX3,1.0") == "BBEX3"
    with pytest.raises(ValueError, match="agency BBK"):
        keys._flow_id("ECB,EXR")
    with pytest.raises(ValueError, match="not a dataflow"):
        keys._flow_id("a b/c")
