"""
This module handles incremental CSV updates: the look-back window and the upsert.

The update itself (reading the stored extract, picking new and revised rows,
the upsert and the write) is :func:`wrapkit.incremental.update_frame`; the
look-back start, the checks on a stored extract's shape and the attribute
columns an answer leaves out stay here. No HTTP: the client fetches, these
helpers merge.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import numbers  # For accepting numpy integers where ints are
from typing import TYPE_CHECKING, Any  # For type-only imports and loose arguments

import pandas as pd  # For reading the stored dates and CSV
from wrapkit import sdmx  # For the dimension columns
from wrapkit.incremental import update_frame  # For the upsert and the write
from wrapkit.log import package_logger  # For the package's logger

from bundesbank.sdmx_data import (
    _DATE,  # For the date column
    _KEY,  # For the key column
    _LABEL,  # For the label suffix
    _PERIOD,  # For the period column
    _VALUE,  # For the value column
)

if TYPE_CHECKING:
    # Imported only for type checking; used purely in annotations.
    import datetime as dt  # For date bounds in annotations
    from collections.abc import Mapping, Sequence  # For argument and column types
    from pathlib import Path  # For the stored CSV's path type

# The tidy shape's compared columns.
_TIDY_VALUES = ("value", "unit")

# Names of the service's attribute columns. A stored column named otherwise was
# added by hand.
_ATTRIBUTE_PREFIXES = ("bbk_", "obs_")
_TIME_FORMAT = "time_format"

# The end of a text attribute's name in an English answer (bbk_title_eng);
# the German one has no ending (bbk_title).
_ENGLISH = "_eng"

# Days re-fetched before the earliest last stored date on an update.
_LOOKBACK_DAYS = 730

# The package logger (shared with the client and the CLI).
_log = package_logger("bundesbank")


def _lookback_start(path: Path, days: int, *, tidy: bool) -> dt.date | None:
    """
    This function returns where a look-back re-fetch of a stored extract starts.

    Each series' last stored date is found (by ``key`` in the long shape, by
    the dimensions in the tidy one); the earliest of them, less ``days``, is
    the start, so a series that lags the others is re-read too.

    Args:
        path (Path): The stored CSV (it exists and is not empty).
        days (int): The look-back in days.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        dt.date | None: The start, or ``None`` when no dates are stored.

    Raises:
        TypeError: If ``days`` is not a whole number.
        ValueError: If ``days`` is negative.
    """
    if isinstance(days, bool) or not isinstance(days, numbers.Integral):
        msg = f"lookback_days must be a whole number of days, got {days!r}."
        raise TypeError(msg)
    if days < 0:
        msg = f"lookback_days must be zero or more, got {days!r}."
        raise ValueError(msg)
    stored = _checked(pd.read_csv(path, dtype=str), path, tidy=tidy)
    series = (
        [c for c in stored.columns if c not in {_DATE, *_TIDY_VALUES}]
        if tidy
        else [_KEY]
    )
    dates = pd.to_datetime(stored[_DATE], format="ISO8601")
    last = dates.groupby([stored[c].fillna("") for c in series]).max().dropna()
    if last.empty:
        return None
    return (last.min() - pd.Timedelta(days=days)).date()


def _apply_update(path: Path, fresh: pd.DataFrame, *, tidy: bool) -> pd.DataFrame:
    """
    This function creates a CSV extract or merges fetched rows into it, with wrapkit's ``update_frame``.

    Rows are keyed and compared as :func:`_key_value` says and sorted by the
    key; the file is written with the same bytes on every run, and only when
    it is new or something changed. In the long shape, attribute columns that
    only the file or only the answer has are filled with missing values (see
    :func:`_left_out`). A stored file of the other shape raises the
    ``ValueError`` of :func:`_checked`; one whose columns differ otherwise
    raises ``wrapkit.incremental.SchemaChangeError``.

    Args:
        path (Path): The CSV; a missing or empty one is created.
        fresh (pd.DataFrame): The fetched observations.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        pd.DataFrame: The rows added or revised (all of them when the file
        was created).
    """
    if fresh.empty:
        _log.info("%s is already up to date", path)
        return fresh
    left_out = None
    if path.exists() and path.stat().st_size > 0:
        # One row, because the dimensions of an empty frame are not known.
        prior = _checked(pd.read_csv(path, nrows=1, dtype=str), path, tidy=tidy)
        left_out = None if tidy else _left_out(prior, fresh)
    if left_out:
        fresh = _with_blank(fresh, left_out[0])
    keys, values = _key_value(fresh, tidy=tidy)
    result = update_frame(
        path,
        fresh,
        keys,
        value_cols=values,
        number_cols=_numeric(values),
        allow_schema_change=left_out is not None,
    )
    if result.created:
        _log.info("Created %s with %d rows", path, result.rows)
    elif not result.written:
        _log.info("%s is already up to date", path)
    else:
        _log.info(
            "Upserted %d new/revised rows into %s (%d rows total)",
            len(result.changes), path, result.rows,
        )  # fmt: skip
    return result.changes


def _left_out(
    prior: pd.DataFrame, fresh: pd.DataFrame
) -> tuple[list[str], list[str]] | None:
    """
    This function lists the attribute columns that only one of two long frames has.

    The service sends a column only for the attributes the answer uses: there
    is no ``obs_status`` when no observation in it is flagged. The same query
    can therefore give other columns for other dates, and a column left out
    means that no row of that answer has the attribute.

    Args:
        prior (pd.DataFrame): The stored rows (at least one).
        fresh (pd.DataFrame): The fetched observations.

    Returns:
        tuple[list[str], list[str]] | None: The columns to add to ``fresh``
        and those to add to ``prior``; ``None`` when the frames differ in
        something else: a dimension, a stored column that is no attribute of
        the service, or the language of the text attributes.
    """
    lost = [c for c in prior.columns if c not in fresh.columns]
    gained = [c for c in fresh.columns if c not in prior.columns]
    fixed = {
        _KEY, _PERIOD, _DATE, _VALUE,
        *sdmx.dimension_columns(prior), *sdmx.dimension_columns(fresh),
    }  # fmt: skip
    if not fixed.isdisjoint([*lost, *gained]):
        return None
    if any(not c.startswith(_ATTRIBUTE_PREFIXES) and c != _TIME_FORMAT for c in lost):
        return None
    # Text attributes in the other language would replace the stored texts.
    if any(c + _ENGLISH in gained or c.removesuffix(_ENGLISH) in gained for c in lost):
        return None
    return lost, gained


def _with_blank(frame: pd.DataFrame, columns: Sequence[str]) -> pd.DataFrame:
    """
    This function adds text columns without values to a frame.

    Args:
        frame (pd.DataFrame): The frame.
        columns (Sequence[str]): The columns to add, at the end.

    Returns:
        pd.DataFrame: A copy with the columns, every value missing.
    """
    blank = pd.Series(pd.NA, index=frame.index, dtype="string")
    return frame.assign(**dict.fromkeys(columns, blank))


def _no_wide(kwargs: Mapping[str, Any]) -> None:
    """
    This function refuses the wide shape for incremental updates.

    Args:
        kwargs (Mapping[str, Any]): The :meth:`Bundesbank.data` arguments.

    Raises:
        ValueError: If ``wide`` is set.
    """
    if kwargs.get("wide"):
        msg = "Incremental updates keep the long or tidy shape, not wide=True."
        raise ValueError(msg)


def _key_value(fresh: pd.DataFrame, *, tidy: bool) -> tuple[list[str], list[str]]:
    """
    This function returns the key and compared columns of an extract.

    Args:
        fresh (pd.DataFrame): A freshly fetched frame.
        tidy (bool): Whether it is in the tidy shape.

    Returns:
        tuple[list[str], list[str]]: Key columns and value columns.
    """
    if tidy:
        dims = [c for c in fresh.columns if c not in {_DATE, *_TIDY_VALUES}]
        return [*dims, _DATE], list(_TIDY_VALUES)
    dims = sdmx.dimension_columns(fresh)
    fixed = {_KEY, _PERIOD, _DATE, *dims, *(f"{d}{_LABEL}" for d in dims)}
    return [_KEY, _DATE], [c for c in fresh.columns if c not in fixed]


def _numeric(values: Sequence[str]) -> list[str]:
    """
    This function returns the value columns to parse as numbers when reading a stored CSV.

    Args:
        values (Sequence[str]): The compared value columns.

    Returns:
        list[str]: ``obs_value`` or ``value``; attributes stay text.
    """
    return [c for c in values if c in {_VALUE, "value"}]


def _checked(prior: pd.DataFrame, path: str | Path, *, tidy: bool) -> pd.DataFrame:
    """
    This function checks that a stored extract has the shape being updated.

    Args:
        prior (pd.DataFrame): The stored rows.
        path (str | Path): Their file (or a description of them).
        tidy (bool): Whether the update is in the tidy shape.

    Returns:
        pd.DataFrame: ``prior`` unchanged.

    Raises:
        ValueError: If the file is in the other shape.
    """
    column = "value" if tidy else _VALUE
    if column not in prior.columns:
        shape = "tidy" if tidy else "long"
        msg = f"{path} has no {column!r} column; is it a {shape} extract?"
        raise ValueError(msg)
    return prior
