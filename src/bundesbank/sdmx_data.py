"""
This module reads the service's SDMX-CSV data answers and builds the frame shapes from them.

SDMX parsing (the SDMX-CSV reader, the wide and tidy reshapes) comes from
:mod:`wrapkit.sdmx`. What is the Bundesbank's own stays here: its SDMX-CSV
uses ``;`` between fields when the answer is in German (:func:`_comma_csv`),
and its unit attributes are ``BBK_UNIT`` and ``BBK_UNIT_MULT``, in the
real-time dataflow ``UNIT`` and ``UNIT_MULT`` (:func:`_to_tidy`).
"""

from __future__ import annotations  # For postponed evaluation of annotations

import csv  # For re-writing ";"-separated SDMX-CSV
import io  # For reading and writing CSV text
from typing import TYPE_CHECKING  # For type-only imports

import pandas as pd  # For applying an end to an answer
from wrapkit import sdmx  # For the column names and the typed frame
from wrapkit.frames import as_polars as _to_polars  # For the polars conversion

from bundesbank.exceptions import BundesbankError  # For the error on a bad answer

if TYPE_CHECKING:
    # Imported only for type checking; used purely in annotations.
    import polars as pl  # For the polars return type

# Distribution name, for the polars install hint.
_DIST = "bundesbank-client"

# How errors in an answer name the service.
_SOURCE = "the Bundesbank"

# The long frame's fixed columns, from wrapkit.sdmx.
_KEY = sdmx.KEY
_PERIOD = sdmx.PERIOD
_DATE = sdmx.DATE
_VALUE = sdmx.VALUE
_LABEL = sdmx.LABEL

# The Bundesbank's unit attributes, in the long frame.
_UNIT = "bbk_unit"
_UNIT_MULT = "bbk_unit_mult"

# The same attributes in the real-time dataflow (BBKRT).
_PLAIN_UNIT = "unit"
_PLAIN_UNIT_MULT = "unit_mult"


def _comma_csv(text: str) -> str:
    """
    This function normalises the service's SDMX-CSV 1.0 for :func:`wrapkit.sdmx.typed_frame`.

    The service starts the body with a byte-order mark, separates fields with
    ``;`` when it answers in German (``,`` in English) and puts a blank line
    after each series. The answer is re-written with commas, without the
    mark and the blank lines; quoted fields are kept whole.

    Args:
        text (str): The CSV body.

    Returns:
        str: Comma-separated CSV (empty when there are no rows).
    """
    body = text.lstrip("﻿")
    head = body.split("\n", 1)[0]
    sep = ";" if head.count(";") > head.count(",") else ","
    rows = [
        row
        for row in csv.reader(io.StringIO(body), delimiter=sep)
        if any(cell.strip() for cell in row)
    ]
    if not rows:
        return ""
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()


def _long(text: str) -> pd.DataFrame:
    """
    This function builds the typed long frame from a data answer.

    Args:
        text (str): The SDMX-CSV body.

    Returns:
        pd.DataFrame: One row per series and observation (empty, without
        columns, when there are none), sorted by key then date.
    """
    frame, _ = sdmx.typed_frame(_comma_csv(text), source=_SOURCE, error=BundesbankError)
    return frame


def _until(
    frame: pd.DataFrame, end: str, first_n: int | None, last_n: int | None
) -> pd.DataFrame:
    """
    This function applies an end and the observation counts to an answer that was asked for without them.

    Args:
        frame (pd.DataFrame): The typed long frame, sorted by key then date.
        end (str): The last day; a period that begins later is dropped.
        first_n (int | None): At most this many observations per series, from
            the first.
        last_n (int | None): At most this many, from the latest up to ``end``.

    Returns:
        pd.DataFrame: The rows (empty, without columns, when there are none).
    """
    kept = frame[~(frame[_DATE] > pd.Timestamp(end))]
    if first_n is not None or last_n is not None:
        series = kept.groupby(_KEY, sort=False)
        kept = kept[
            (series.cumcount() < (first_n or 0))
            | (series.cumcount(ascending=False) < (last_n or 0))
        ]
    return pd.DataFrame() if kept.empty else kept.reset_index(drop=True)


def _to_tidy(frame: pd.DataFrame) -> pd.DataFrame:
    """
    This function reshapes a long frame to the tidy shape.

    The unit is the ``BBK_UNIT`` attribute with ``BBK_UNIT_MULT`` (a power of
    ten) folded in: ``EUR millions``. An answer without ``BBK_UNIT`` (the
    real-time dataflow) has it in ``UNIT`` and ``UNIT_MULT``.

    Args:
        frame (pd.DataFrame): The typed long frame.

    Returns:
        pd.DataFrame: ``date``, the key's dimensions, ``value`` and ``unit``.
    """
    # wrapkit.sdmx.to_tidy reads the multiplier from a column named unit_mult.
    renamed = (
        frame.rename(columns={_UNIT_MULT: _PLAIN_UNIT_MULT})
        if _PLAIN_UNIT_MULT not in frame.columns
        else frame
    )
    unit = _UNIT if _UNIT in frame.columns else _PLAIN_UNIT
    return sdmx.to_tidy(renamed, unit=unit, dims=sdmx.dimension_columns(frame))


def _shaped(
    frame: pd.DataFrame, *, wide: bool, tidy: bool, polars: bool
) -> pd.DataFrame | pl.DataFrame:
    """
    This function reshapes a long frame as asked.

    Args:
        frame (pd.DataFrame): The typed long frame.
        wide (bool): One column per series key.
        tidy (bool): The tidy long shape.
        polars (bool): Convert to polars.

    Returns:
        pd.DataFrame | pl.DataFrame: The result.
    """
    if tidy:
        frame = _to_tidy(frame)
    elif wide:
        frame = sdmx.to_wide(frame)
    return _to_polars(frame, _DIST) if polars else frame


def _attr(row: pd.Series, *names: str) -> object:
    """
    This function returns the first present attribute of a long frame's row.

    Args:
        row (pd.Series): A row.
        *names (str): Attribute columns, in order of preference.

    Returns:
        object: The text, or ``None`` when none is present.
    """
    for name in names:
        if name in row.index and (text := sdmx.cell_text(row[name])):
            return text
    return None
