"""This module tests bundesbank.periods."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For the date bounds
from typing import Any  # For loose parametrised bounds

import pandas as pd  # For the expected timestamp
import pytest  # For raises checks and parametrisation

import bundesbank  # For the public period parser
from bundesbank import periods  # For the bounds helper


def test_parse_period() -> None:
    """This function checks that period labels parse to their first day and bad labels fail."""
    assert bundesbank.parse_period("2024-Q2") == pd.Timestamp("2024-04-01")
    with pytest.raises(ValueError, match="Cannot parse"):
        bundesbank.parse_period("June")


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2024", "2024", ("2024-01-01", "2024-12-31")),
        ("2024-Q2", "2024-06", ("2024-04-01", "2024-06-30")),
        ("2024-02-03", None, ("2024-02-03", None)),
        (None, "2024-W01", (None, "2024-01-07")),
        (dt.date(2024, 5, 1), dt.datetime(2024, 5, 2, 9), ("2024-05-01", "2024-05-02")),  # ruff: ignore[call-datetime-without-tzinfo] - a naive datetime is the input under test
        (None, None, (None, None)),
    ],
)
def test_bounds_are_days(start: Any, end: Any, expected: tuple[Any, Any]) -> None:
    """This function checks that start and end become the days sent to the service."""
    assert periods._bounds(start, end) == expected


@pytest.mark.parametrize(
    ("key", "alone", "with_start"),
    [
        ("d.USD", True, True),
        ("M+D.USD", True, True),
        ("Q.DE", True, False),
        ("M+Q.DE", True, False),
        (".DE", False, False),
        ("all", False, False),
    ],
)
def test_sends_end(key: str, *, alone: bool, with_start: bool) -> None:
    """This function checks for which keys the service is left to apply the end."""
    assert periods._sends_end(key, alone=True) is alone
    assert periods._sends_end(key, alone=False) is with_start


def test_bounds_errors() -> None:
    """This function checks that reversed or unparsable bounds are errors."""
    with pytest.raises(ValueError, match="after"):
        periods._bounds("2025", "2024")
    with pytest.raises(ValueError, match="not a period"):
        periods._bounds("soon", None)
