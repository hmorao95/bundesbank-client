"""Tests for bundesbank.sdmx_data."""

from __future__ import annotations

import pandas as pd
import pytest

from bundesbank import sdmx_data
from bundesbank.exceptions import BundesbankError
from fakes import FIXTURES, fixture_text


def test_comma_csv_semicolons_bom_and_blank_lines() -> None:
    """Check comma csv semicolons bom and blank lines."""
    raw = (FIXTURES / "data_daily_de.csv").read_bytes().decode("utf-8")
    assert raw.startswith("﻿DATAFLOW;")
    text = sdmx_data._comma_csv(raw)
    lines = text.splitlines()
    assert lines[0].startswith("DATAFLOW,BBK_STD_FREQ,")
    assert len(lines) == 7  # header and six rows, no blank lines
    assert lines[1].endswith(
        ",Testquelle; Bundesbank."
    )  # the quoted ";" stays in its field
    assert not sdmx_data._comma_csv("\ufeff\r\n")


def test_long_frame_from_german_answer() -> None:
    """Check long frame from german answer."""
    frame = sdmx_data._long(fixture_text("data_daily_de.csv"))
    assert frame["key"].unique().tolist() == [
        "D.JPY.EUR.BB.AC.000",
        "D.USD.EUR.BB.AC.000",
    ]
    assert frame["obs_value"].dtype == "float64"
    assert frame.loc[0, "bbk_comm_src"] == "Testquelle; Bundesbank."
    assert frame["date"].iloc[-1] == pd.Timestamp("2026-12-11")


def test_long_frame_rejects_other_text() -> None:
    """Check long frame rejects other text."""
    with pytest.raises(BundesbankError, match="not SDMX-CSV"):
        sdmx_data._long("a,b\n1,2\n")
    assert sdmx_data._long("").empty


def test_tidy_unit_multiplier() -> None:
    """Check tidy unit multiplier."""
    long = sdmx_data._long(fixture_text("firstlast_en.csv"))
    tidy = sdmx_data._to_tidy(long)
    assert tidy["unit"].tolist() == ["JPY", "JPY", "USD", "USD millions"]


def test_tidy_keeps_existing_unit_mult() -> None:
    """Check tidy keeps existing unit mult."""
    long = sdmx_data._long(fixture_text("firstlast_en.csv")).assign(unit_mult="3")
    assert sdmx_data._to_tidy(long)["unit"].tolist()[0] == "JPY thousands"


def test_attr_missing() -> None:
    """Check attr missing."""
    assert sdmx_data._attr(pd.Series({"a": float("nan")}), "a", "b") is None
