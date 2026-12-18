"""This module tests bundesbank.keys."""

from __future__ import annotations  # For postponed evaluation of annotations

import pytest  # For raises checks

import bundesbank  # For the public splitter
from bundesbank import keys  # For the dataflow-id helper


def test_split_series_id() -> None:
    """This function checks that series ids split into dataflow and key, and bad ids are errors."""
    assert bundesbank.split_series_id(" BBEX3.D.USD.EUR.BB.AC.000 ") == (
        "BBEX3",
        "D.USD.EUR.BB.AC.000",
    )
    for bad in ("BBEX3", "BBEX3/D.USD", ".D.USD"):
        with pytest.raises(ValueError, match="not a Bundesbank series id"):
            bundesbank.split_series_id(bad)


def test_flow_id() -> None:
    """This function checks that dataflow references give their id and bad ones are errors."""
    assert keys._flow_id("BBK,BBEX3,1.0") == "BBEX3"
    with pytest.raises(ValueError, match="agency BBK"):
        keys._flow_id("ECB,EXR")
    with pytest.raises(ValueError, match="not a dataflow"):
        keys._flow_id("a b/c")
