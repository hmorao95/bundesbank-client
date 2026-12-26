"""
This module handles period labels and the period bounds sent to the service.

The service refuses a bound coarser than a series' frequency, so
:func:`_bounds` always gives days (the period's first day, the period's
last day). It takes both together for daily and monthly series only
(:func:`_takes_both_bounds`). Period labels are parsed by
:mod:`wrapkit.sdmx`.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For type-only imports

import pandas as pd  # For the period start type
from wrapkit import sdmx  # For parsing periods and bounds

if TYPE_CHECKING:
    # Imported only for type checking; used purely in annotations.
    import datetime as dt  # For date bounds in annotations

__all__ = ["parse_period"]

# The first part of keys whose queries go out with a start and an end: daily
# and monthly series, or any frequency (an empty part, or "all").
_BOTH_BOUNDS = frozenset({"D", "M", "", "ALL"})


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


def _takes_both_bounds(key: str) -> bool:
    """
    This function tells whether a query for a key can have a start and an end.

    The service answers HTTP 500 to a quarterly query whose bounds are both
    days (seen for a weekly one too), though it takes either of them alone.
    Daily and monthly queries take both.

    Args:
        key (str): The key; its first part is the frequency.

    Returns:
        bool: False when the key names a frequency other than daily and
        monthly.
    """
    return set(key.partition(".")[0].upper().split("+")) <= _BOTH_BOUNDS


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
