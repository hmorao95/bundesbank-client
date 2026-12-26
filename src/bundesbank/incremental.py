"""
This module handles incremental CSV updates: the look-back window and the upsert.

The update itself (reading the stored extract, picking new and revised rows,
the upsert and the write) is :func:`wrapkit.incremental.update_frame`; the
look-back start, the series whose history a window cuts, the checks on a
stored extract's shape and the attribute columns an answer leaves out stay
here. No HTTP: the client fetches, these helpers merge.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import numbers  # For accepting numpy integers where ints are
import os  # For the rights of a folder on Windows
import secrets  # For the name of a folder no one else uses
import shutil  # For removing that folder
from typing import TYPE_CHECKING, Any  # For type-only imports and loose arguments

import pandas as pd  # For reading the stored dates and CSV
from wrapkit import sdmx  # For the dimension columns
from wrapkit.incremental import (
    select_new,  # For telling revised values from added units
    update_frame,  # For the upsert and the write
    upsert,  # For joining the rows of two spellings of a key
)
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
    from collections.abc import (
        Iterable,  # For the stored series
        Mapping,  # For the data arguments
        Sequence,  # For the series and column lists
    )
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

# The most series a log line names.
_MAX_NAMES = 5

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


def _stored_rows(path: Path) -> pd.DataFrame:
    """
    This function reads a stored extract as text.

    Args:
        path (Path): The stored CSV (it exists and is not empty).

    Returns:
        pd.DataFrame: The rows; only an empty field is missing (``NA`` is a
        code).
    """
    return pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])


def _key_prefix(prior: pd.DataFrame, source: str | Path, flow: str) -> str:
    """
    This function returns what the keys of a stored long extract carry before the series key.

    ``series`` writes the full Bundesbank id in ``key``
    (``BBEX3.D.USD.EUR.BB.AC.000``), ``data`` the key without the dataflow
    (``D.USD.EUR.BB.AC.000``). Fetched rows take the spelling of the file, or
    every one of them would count as new.

    Args:
        prior (pd.DataFrame): The stored rows.
        source (str | Path): Their file (or a description of them).
        flow (str): The dataflow being updated, in upper case.

    Returns:
        str: ``BBEX3.`` for full ids, also when only some of the keys are, an
        empty text otherwise.

    Raises:
        ValueError: If the extract has full ids of another dataflow.
    """
    dims = sdmx.dimension_columns(prior)
    if not dims:
        return ""
    # A key begins with the code of the first dimension, a full id with the
    # dataflow.
    rows = prior[[_KEY, dims[0]]].dropna().astype(str).drop_duplicates()
    heads = rows[_KEY].str.partition(".")[0]
    flows = set(heads.where(heads != rows[dims[0]], ""))
    if flows <= {""}:
        return ""
    if flows <= {flow, ""}:
        return f"{flow}."
    msg = (
        f"{source} holds series of {', '.join(sorted(flows - {''}))}, saved with "
        f"series(); an update keeps the series of one dataflow, here {flow}. Give "
        "update_csv() the name of a new file for them: it fetches them whole."
    )
    raise ValueError(msg)


def _full_ids(prior: pd.DataFrame, prefix: str) -> pd.DataFrame:
    """
    This function writes every key of a long extract with the dataflow, each observation once.

    Versions up to 0.3.0 updated a file saved with ``series`` under the key
    without the dataflow, so its last two years were stored a second time.
    Those rows were fetched after the others and are the ones kept.

    Args:
        prior (pd.DataFrame): The stored rows.
        prefix (str): What :func:`_key_prefix` returned for them.

    Returns:
        pd.DataFrame: ``prior`` itself when every key has the prefix already.
    """
    full = prior[_KEY].str.startswith(prefix)
    if full.all():
        return prior
    later = prior[~full]
    later = later.assign(**{_KEY: prefix + later[_KEY]})
    return upsert(prior[full], later, [_KEY, _DATE])


def _replace(path: Path, frame: pd.DataFrame) -> None:
    """
    This function writes a CSV over a stored one, in one step.

    The new file is written in a folder beside the old one and moved over it
    when complete, so a failed write leaves the old one as it was. The folder is
    not made with ``tempfile``: on Windows a file moved out of such a folder
    stays closed to other accounts. As when a file is written in place, it keeps
    its mode, a symbolic link goes on pointing to it, and a read-only or locked
    file is refused.

    Args:
        path (Path): The stored CSV.
        frame (pd.DataFrame): The rows to store.
    """
    target = path.resolve() if path.is_symlink() else path
    # A read-only or locked file is refused here, under its own name.
    with target.open("ab"):
        pass
    folder = target.with_name(f".bundesbank-{secrets.token_hex(8)}")
    folder.mkdir(mode=0o777 if os.name == "nt" else 0o700)
    try:
        whole = folder / target.name
        frame.to_csv(whole, index=False, lineterminator="\n", encoding="utf-8")
        shutil.copymode(target, whole)
        whole.replace(target)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _dimensions(frame: pd.DataFrame, *, tidy: bool) -> list[str]:
    """
    This function returns the dimension columns of an extract.

    Args:
        frame (pd.DataFrame): Stored or fetched rows.
        tidy (bool): Whether they are in the tidy shape.

    Returns:
        list[str]: The columns, in key order.
    """
    if tidy:
        return [c for c in frame.columns if c not in {_DATE, *_TIDY_VALUES}]
    return sdmx.dimension_columns(frame)


def _series(frame: pd.DataFrame, *, tidy: bool) -> pd.Series:
    """
    This function names the series of each row by its key.

    Args:
        frame (pd.DataFrame): Stored or fetched rows.
        tidy (bool): Whether they are in the tidy shape, where the dimensions
            joined by dots give the key.

    Returns:
        pd.Series: The keys, same index.
    """
    if not tidy:
        return frame[_KEY]
    first, *others = _dimensions(frame, tidy=True)
    codes = frame[[first, *others]].fillna("").astype(str)
    return codes[first].str.cat(codes[others], sep=".")


def _cut_short(
    prior: pd.DataFrame, fresh: pd.DataFrame, start: str | None, *, tidy: bool
) -> list[str]:
    """
    This function lists the series of an answer whose earlier rows the stored extract lacks.

    The rows before ``start`` are in the file for a series it holds. A series
    that is new to it (a newly published vintage of a real-time indicator, a
    code added to the key) would be stored from ``start`` on only. In the tidy
    shape, a series stored without the unit that the answer has would get it
    from ``start`` on only: versions up to 0.3.0 left out the unit of the
    real-time dataflow.

    Args:
        prior (pd.DataFrame): The stored rows, as text.
        fresh (pd.DataFrame): The rows fetched from ``start`` on.
        start (str | None): The start asked for.
        tidy (bool): Whether both are in the tidy shape.

    Returns:
        list[str]: The series keys, sorted; none when ``start`` is ``None``, or
        when the two have other dimensions (the update refuses that).
    """
    if start is None or fresh.empty:
        return []
    if _dimensions(prior, tidy=tidy) != _dimensions(fresh, tidy=tidy):
        return []
    then, now = _series(prior, tidy=tidy), _series(fresh, tidy=tidy)
    cut = set(now) - set(then)
    if tidy:
        cut |= set(then[prior["unit"].isna()]) & set(now[fresh["unit"].notna()])
    return sorted(cut)


def _series_keys(series: Iterable[str], others: Iterable[str]) -> list[str]:
    """
    This function builds the fewest keys it can that ask for some series and for none of the others.

    ``+`` in two parts of a key asks for every combination, so a series
    joins the key before it only when no combination is one of the others.

    Args:
        series (Iterable[str]): The series asked for, as single keys.
        others (Iterable[str]): Series to leave out, such as those stored in
            full.

    Returns:
        list[str]: The keys (``M.2026.11+12.23+30``).
    """
    left_out = [o.split(".") for o in others]
    keys: list[list[set[str]]] = []
    for codes in (s.split(".") for s in series):
        if keys:
            joined = [k | {c} for k, c in zip(keys[-1], codes, strict=True)]
            if not any(
                all(c in j for c, j in zip(o, joined, strict=True)) for o in left_out
            ):
                keys[-1] = joined
                continue
        keys.append([{c} for c in codes])
    return [".".join("+".join(sorted(part)) for part in key) for key in keys]


def _names(series: Sequence[str]) -> str:
    """
    This function lists series for a log line.

    Args:
        series (Sequence[str]): Their keys.

    Returns:
        str: The first few, and the number of the others.
    """
    named = ", ".join(series[:_MAX_NAMES])
    others = len(series) - _MAX_NAMES
    return f"{named} and {others} more" if others > 0 else named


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


def _revised(changes: pd.DataFrame, prior: pd.DataFrame) -> pd.DataFrame:
    """
    This function leaves out of the changes to a tidy extract the rows that only got their unit.

    Versions up to 0.3.0 stored the real-time dataflow without units. Filling
    them in changes every row of such a file, but no value.

    Args:
        changes (pd.DataFrame): The rows added or changed by an update.
        prior (pd.DataFrame): The rows stored before it, as text.

    Returns:
        pd.DataFrame: The rows that are new or have another value or unit.
    """
    bare = prior[prior["unit"].isna()]
    if changes.empty or bare.empty:
        return changes
    keys, _ = _key_value(changes, tidy=True)
    bare = bare.assign(value=bare["value"].astype("float64"))
    return select_new(changes, bare, keys, ["value"])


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
