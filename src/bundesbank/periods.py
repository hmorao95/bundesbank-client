"""
This module handles period labels and the period bounds sent to the service.

The service refuses a bound coarser than a series' frequency, so
:func:`_bounds` always gives days (the period's first day, the period's
last day). It does not apply every end given as a day
(:func:`_sends_end`). Period labels are parsed by :mod:`wrapkit.sdmx`.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For type-only imports

import pandas as pd  # For the period start type
from wrapkit import sdmx  # For parsing periods and bounds

if TYPE_CHECKING:
    # Imported only for type checking; used purely in annotations.
    import datetime as dt  # For date bounds in annotations

__all__ = ["parse_period"]

# The frequencies whose queries take a start and an end together, as days.
_BOTH_BOUNDS = frozenset({"D", "M"})

# The first part of keys that leave the frequency open.
_ANY_FREQUENCY = frozenset({"", "ALL"})


def parse_period(label: str) -> pd.Timestamp:
    """
    This function turns an SDMX period label into the first day of the period.

    The labels follow the frequency: ``2024`` (annual), ``2024-S1``
    (half-year), ``2024-Q2`` (quarter), ``2024-06`` (month), ``2024-W23``
    (ISO week, which starts on Monday) and ``2024-06-03`` (day).

    Args:
        label (str): The label.

    Returns:
        pd.Timestamp: The period start.

    Raises:
        ValueError: If ``label`` is not a period label.
    """  # ruff: ignore[extraneous-docstring-exception] - raised by wrapkit.sdmx.parse_period
    return sdmx.parse_period(label)


def _sends_end(key: str, *, alone: bool) -> bool:
    """
    This function tells whether the end of a query can be left to the service.

    Daily and monthly queries take a start and an end. The service answers
    HTTP 500 to a quarterly query whose bounds are both days (seen for a
    weekly one too), though it takes either of them alone. When the key
    leaves the frequency open, it answers with periods after the end: up to
    2021-Q2 for an end of 2020-06-30.

    Args:
        key (str): The key; its first part is the frequency.
        alone (bool): Whether the query has no start.

    Returns:
        bool: False when the end has to be applied to the answer.
    """
    named = set(key.partition(".")[0].upper().split("+"))
    if not named.isdisjoint(_ANY_FREQUENCY):
        return False
    return alone or named <= _BOTH_BOUNDS


def _bounds(
    start: str | dt.date | None, end: str | dt.date | None
) -> tuple[str | None, str | None]:
    """
    This function turns ``start``/``end`` into the days the service is sent.

    The service refuses a bound coarser than a series' frequency
    (``startPeriod=2024`` for a daily series is HTTP 400 "Period restriction
    2024 does not match frequency D") but takes a day for any frequency. So a
    start is sent as its period's first day and an end as its period's last
    day: ``end="2024"`` covers all of 2024.

    Args:
        start (str | dt.date | None): Inclusive first period.
        end (str | dt.date | None): Inclusive last period.

    Returns:
        tuple[str | None, str | None]: The ISO days (``None`` when not given).

    Raises:
        ValueError: If a bound is not a period, or the start is after the end.
    """
    lo, hi = sdmx.period_bound(start, "start"), sdmx.period_bound(end, "end")
    first = sdmx.parse_period(lo) if lo else None
    after = sdmx.period_after(hi) if hi else None
    if first is not None and after is not None and first >= after:
        msg = f"start={start!r} is after end={end!r}."
        raise ValueError(msg)
    last = after - pd.Timedelta(days=1) if after is not None else None
    return (
        first.date().isoformat() if first is not None else None,
        last.date().isoformat() if last is not None else None,
    )
