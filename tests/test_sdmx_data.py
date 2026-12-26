"""This module tests bundesbank.sdmx_data."""

from __future__ import annotations  # For postponed evaluation of annotations

import pandas as pd  # For the expected values
import pytest  # For raises checks

from bundesbank import sdmx_data  # For the helpers under test
from bundesbank.exceptions import BundesbankError  # For the error on other text
from fakes import (
    FIXTURES,  # For the fixtures folder
    fixture_text,  # For reading a fixture
)


def test_comma_csv_semicolons_bom_and_blank_lines() -> None:
    """This function checks that _comma_csv turns semicolons into commas and drops the BOM and blank lines."""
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
    """This function checks that a German answer becomes a typed long frame."""
    frame = sdmx_data._long(fixture_text("data_daily_de.csv"))
    assert frame["key"].unique().tolist() == [
        "D.JPY.EUR.BB.AC.000",
        "D.USD.EUR.BB.AC.000",
    ]
    assert frame["obs_value"].dtype == "float64"
    assert frame.loc[0, "bbk_comm_src"] == "Testquelle; Bundesbank."
    assert frame["date"].iloc[-1] == pd.Timestamp("2026-12-11")


def test_long_frame_rejects_other_text() -> None:
    """This function checks that text other than SDMX-CSV is refused and empty text gives an empty frame."""
    with pytest.raises(BundesbankError, match="not SDMX-CSV"):
        sdmx_data._long("a,b\n1,2\n")
    assert sdmx_data._long("").empty


def test_tidy_unit_multiplier() -> None:
    """This function checks that the tidy unit includes the unit multiplier."""
    long = sdmx_data._long(fixture_text("firstlast_en.csv"))
    tidy = sdmx_data._to_tidy(long)
    assert tidy["unit"].tolist() == ["JPY", "JPY", "USD", "USD millions"]


def test_tidy_keeps_existing_unit_mult() -> None:
    """This function checks that the tidy unit keeps an existing unit_mult column."""
    long = sdmx_data._long(fixture_text("firstlast_en.csv")).assign(unit_mult="3")
    assert sdmx_data._to_tidy(long)["unit"].tolist()[0] == "JPY thousands"


def test_tidy_unit_of_the_real_time_dataflow() -> None:
    """This function checks that the tidy unit is read from UNIT and UNIT_MULT when the answer has no BBK_UNIT."""
    text = fixture_text("firstlast_en.csv").replace("BBK_UNIT", "UNIT")
    tidy = sdmx_data._to_tidy(sdmx_data._long(text))
    assert tidy["unit"].tolist() == ["JPY", "JPY", "USD", "USD millions"]


def test_attr_missing() -> None:
    """This function checks that a missing attribute gives None."""
    assert sdmx_data._attr(pd.Series({"a": float("nan")}), "a", "b") is None
