"""This module holds a live smoke test against the real Bundesbank API (run with -m live)."""

from __future__ import annotations  # For postponed evaluation of annotations

import pytest  # For the live marker

from bundesbank.client import Bundesbank  # For the client under test
from fakes import MONTHLY  # For the monthly key


# --------------------------------------------------------------------------- #
# Live
# --------------------------------------------------------------------------- #
@pytest.mark.live
def test_live_smoke() -> None:
    """This function checks that two requests to the real service succeed two seconds apart."""
    bbk = Bundesbank()
    daily = bbk.series("BBEX3.D.USD.EUR.BB.AC.000", last_n=3)
    assert len(daily) == 3
    assert daily["bbk_unit"].iloc[0] == "USD"
    monthly = bbk.data("BBEX3", MONTHLY, start="2024", end="2024", tidy=True)
    assert len(monthly) == 24
    assert set(monthly["unit"]) == {"USD", "JPY"}
