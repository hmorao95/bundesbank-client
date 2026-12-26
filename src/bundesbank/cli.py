"""
This module provides the command-line interface: the ``bundesbank`` console script and ``python -m bundesbank``.

A small :class:`_Cli` facade over :class:`~bundesbank.client.Bundesbank`
that `python-fire <https://github.com/google/python-fire>`_ turns into
subcommands. :func:`cli` is the console-script entry point: it sets UTF-8 on
redirected output and runs :func:`main`.

Command line:
    bundesbank dataflows --search exchange
    bundesbank series BBEX3.D.USD.EUR.BB.AC.000 --start 2024-06 --out usd.csv
    bundesbank update-csv fx.csv BBEX3 M.USD+JPY.EUR.BB.AC.A01 --tidy
"""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For spotting text streams to reconfigure
import sys  # For the arguments and the standard streams
from typing import TYPE_CHECKING  # For type-only imports

import requests  # For the HTTP errors the CLI reports
from wrapkit.cli import (
    as_text,  # For passing Fire values on as text
    resolve_out,  # For sending bare file names to outputs/
    run,  # For running the Fire CLI with one-line errors
    set_parse_fns,  # For keeping raw arguments as text
)
from wrapkit.io import write_frame  # For writing a result to a file
from wrapkit.log import configure_logging, package_logger  # For the CLI's logging setup

from bundesbank.client import Bundesbank  # For the client the CLI drives
from bundesbank.incremental import _LOOKBACK_DAYS  # For the default look-back window
from bundesbank.sdmx_data import (
    _KEY,  # For the key column name
    _PERIOD,  # For the period column name
    _PLAIN_UNIT,  # For the unit column name of the real-time dataflow
    _PLAIN_UNIT_MULT,  # For its unit multiplier column name
    _UNIT,  # For the unit column name
    _UNIT_MULT,  # For the unit multiplier column name
    _VALUE,  # For the value column name
)

if TYPE_CHECKING:
    # Imported only for type checking; used purely in annotations.
    import pandas as pd  # For the frame type in annotations

__all__ = ["cli", "main"]

# The package logger (shared with the client).
_log = package_logger("bundesbank")

# Marks the handlers the CLI installs, so reconfiguring replaces them.
_CLI_HANDLER_FLAG = "_bundesbank_cli_handler"

# Columns the CLI prints for the long shape, when present.
_MAIN_COLUMNS = (
    _KEY, _PERIOD, _VALUE, "obs_status",
    _UNIT, _UNIT_MULT, _PLAIN_UNIT, _PLAIN_UNIT_MULT,
)  # fmt: skip


def _main_columns(frame: pd.DataFrame) -> list[str]:
    """
    This function picks the columns the CLI prints for a long frame.

    Args:
        frame (pd.DataFrame): A long frame.

    Returns:
        list[str]: Key, period, value, status, unit and multiplier, when
        present.
    """
    return [c for c in _MAIN_COLUMNS if c in frame.columns]


# Bare boolean flags pinned to True by main(), so ``--tidy`` works anywhere.
_BOOL_FLAGS = ("tidy", "wide")

# CLI arguments kept as typed: python-fire would read ``2024-06`` as a
# subtraction, ``000`` as 0 and ``USD,JPY`` as a tuple.
_RAW_TEXT_ARGS = (
    "flow",
    "key",
    "series_id",
    "dims",
    "dimension",
    "search",
    "start",
    "end",
    "path",
    "out",
    "lang",
)


def _dims(value: str | None) -> dict[str, str] | None:
    """
    This function parses the CLI's ``--dims`` argument.

    Args:
        value (str | None): ``BBK_STD_FREQ=D;BBK_STD_CURRENCY=USD+JPY``.

    Returns:
        dict[str, str] | None: Dimension id to its key part, or ``None``.

    Raises:
        ValueError: If a pair has no ``=``, or a dimension is named twice.
    """
    if value is None:
        return None
    pairs: dict[str, str] = {}
    for part in str(value).split(";"):
        if not part.strip():
            continue
        name, sep, codes = part.partition("=")
        if not sep:
            msg = f"--dims takes DIMENSION=CODE pairs separated by ';', got {part!r}."
            raise ValueError(msg)
        name, codes = name.strip().upper(), codes.strip()
        if name in pairs:
            joined = "+".join(filter(None, (pairs[name], codes)))
            msg = (
                f"--dims names {name} twice; join several codes of a dimension "
                f"with '+': {name}={joined}."
            )
            raise ValueError(msg)
        pairs[name] = codes
    return pairs


class _Cli:
    """
    This class is the command-line facade over :class:`Bundesbank`, exposed through python-fire.

    Each method becomes a subcommand. Tables are returned as text; with
    ``--out`` the result is written instead (the suffix picks CSV, Excel,
    Parquet or JSON) and a bare filename goes into ``outputs/``. A series is
    chosen by its Bundesbank id (``series``), or by a dataflow and a key
    string or ``--dims "BBK_STD_FREQ=D;BBK_STD_CURRENCY=USD"`` (``data``).

    The constructor's parameters become global flags, accepted with any
    command: ``--log-level``, ``--log-file`` and ``--lang``.
    """

    def __init__(
        self, log_level: str = "WARNING", log_file: str | None = None, lang: str = "en"
    ) -> None:
        """
        This method sets up CLI logging and a default :class:`Bundesbank` client.

        Tests replace ``Bundesbank`` with a client fed by a fake service.

        Args:
            log_level (str): Console log threshold: ``DEBUG``, ``INFO``,
                ``WARNING`` (default, quiet) or ``ERROR``. Log lines go to
                stderr, so command output on stdout stays clean.
            log_file (str | None): Append a full DEBUG log with timestamps to
                this file. A bare filename is written into ``outputs/``.
            lang (str): Language of the series titles and comments: ``en``
                or ``de``.
        """
        configure_logging(
            _log,
            log_level,
            resolve_out(log_file) if log_file else None,
            flag=_CLI_HANDLER_FLAG,
        )
        self._bbk = Bundesbank(lang=lang)

    @staticmethod
    def _show(frame: pd.DataFrame, out: str | None, *, long: bool = False) -> str:
        """
        This method renders a frame as text, or writes it to ``out``.

        Args:
            frame (pd.DataFrame): The result.
            out (str | None): Destination; the suffix picks the format.
            long (bool): A long frame: print only its main columns.

        Returns:
            str: The table, or a status line naming the file written.
        """
        if out:
            written = write_frame(frame, resolve_out(out))
            _log.info("Wrote %d rows to %s", len(frame), written)
            return f"Wrote {len(frame):,} rows -> {written}"
        if frame.empty:
            return "No observations."
        if long:
            frame = frame[_main_columns(frame)]
        return frame.to_string(index=False)

    def dataflows(self, search: str | None = None, out: str | None = None) -> str:
        """
        This method lists the Bundesbank's dataflows.

        Args:
            search (str | None): Text to look for in the id, name or structure.
            out (str | None): Write here instead of printing.

        Returns:
            str: The listing, or a status line when ``out`` is used.
        """
        return self._show(self._bbk.dataflows(search), out)

    def dimensions(self, flow: str) -> str:
        """
        This method describes a dataflow's key dimensions.

        Args:
            flow (str): The dataflow.

        Returns:
            str: The table rendered as text.
        """
        return self._bbk.dimensions(flow).to_string(index=False)

    def codes(
        self,
        flow: str,
        dimension: str,
        search: str | None = None,
        out: str | None = None,
    ) -> str:
        """
        This method lists the codes of a dimension or coded attribute.

        Args:
            flow (str): The dataflow.
            dimension (str): The dimension or attribute id.
            search (str | None): Text to look for in the code or name.
            out (str | None): Write here instead of printing.

        Returns:
            str: The listing, or a status line when ``out`` is used.
        """
        return self._show(self._bbk.codes(flow, dimension, search), out)

    def build_key(self, flow: str, dims: str | None = None) -> str:
        """
        This method builds a series key from dimension values.

        Args:
            flow (str): The dataflow.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.

        Returns:
            str: The key.
        """
        return self._bbk.build_key(flow, _dims(dims))

    def availability(
        self,
        flow: str,
        key: str | None = None,
        dims: str | None = None,
        out: str | None = None,
    ) -> str:
        """
        This method lists the series a key matches, with their first and last periods.

        Args:
            flow (str): The dataflow.
            key (str | None): The key string; or use ``--dims``.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.
            out (str | None): Write here instead of printing.

        Returns:
            str: The listing, or a status line when ``out`` is used.
        """
        frame = self._bbk.availability(flow, _dims(dims) if dims else key)
        return self._show(frame, out)

    def data(
        self,
        flow: str,
        key: str | None = None,
        start: str | None = None,
        end: str | None = None,
        dims: str | None = None,
        first_n: int | None = None,
        last_n: int | None = None,
        out: str | None = None,
        *,
        tidy: bool = False,
        wide: bool = False,
    ) -> str:
        """
        This method fetches data of a dataflow and prints them or writes them to ``out``.

        Args:
            flow (str): The dataflow.
            key (str | None): The key string; or use ``--dims``.
            start (str | None): Inclusive first period.
            end (str | None): Inclusive last period.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.
            first_n (int | None): Observations per series from the first.
            last_n (int | None): Observations per series from the latest.
            out (str | None): Write here instead of printing.
            tidy (bool): Return the tidy long shape.
            wide (bool): Return one column per series.

        Returns:
            str: The rendered table (main columns of the long shape), or a
            status line when ``out`` is used.
        """
        frame = self._bbk.data(
            flow, _dims(dims) if dims else key, as_text(start), as_text(end),
            first_n=first_n, last_n=last_n, wide=wide, tidy=tidy,
        )  # fmt: skip
        return self._show(frame, out, long=not (tidy or wide))

    def series(
        self,
        series_id: str,
        start: str | None = None,
        end: str | None = None,
        first_n: int | None = None,
        last_n: int | None = None,
        out: str | None = None,
        *,
        tidy: bool = False,
        wide: bool = False,
    ) -> str:
        """
        This method fetches series by their Bundesbank ids and prints or writes them.

        Args:
            series_id (str): One id (``BBEX3.D.USD.EUR.BB.AC.000``) or several
                separated by commas.
            start (str | None): Inclusive first period.
            end (str | None): Inclusive last period.
            first_n (int | None): Observations per series from the first.
            last_n (int | None): Observations per series from the latest.
            out (str | None): Write here instead of printing.
            tidy (bool): Return the tidy long shape.
            wide (bool): Return one column per series.

        Returns:
            str: The rendered table, or a status line when ``out`` is used.
        """
        ids = [s for s in str(series_id).split(",") if s.strip()]
        frame = self._bbk.series(
            ids, as_text(start), as_text(end), first_n=first_n, last_n=last_n,
            wide=wide, tidy=tidy,
        )  # fmt: skip
        return self._show(frame, out, long=not (tidy or wide))

    def update_csv(
        self,
        path: str,
        flow: str,
        key: str | None = None,
        start: str | None = None,
        end: str | None = None,
        dims: str | None = None,
        lookback_days: int = _LOOKBACK_DAYS,
        *,
        tidy: bool = False,
    ) -> str:
        """
        This method updates a CSV incrementally and reports the row count.

        Args:
            path (str): CSV to create or update; a bare name goes to ``outputs/``.
            flow (str): The dataflow.
            key (str | None): The key string; or use ``--dims``.
            start (str | None): Inclusive first period.
            end (str | None): Inclusive last period.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.
            lookback_days (int): Days re-fetched before the earliest of the
                series' last stored dates.
            tidy (bool): Keep the CSV in the tidy long shape.

        Returns:
            str: A status line with the number of rows added or revised.
        """
        target = resolve_out(path)
        changed = self._bbk.update_csv(
            target, flow, _dims(dims) if dims else key, start=as_text(start),
            end=as_text(end), lookback_days=lookback_days, tidy=tidy,
        )  # fmt: skip
        return f"Wrote {len(changed):,} new/revised rows -> {target}"


# Fire stores parse functions on the methods themselves; registering them here
# means fire.Fire(_Cli, ...) behaves the same in tests as through main().
set_parse_fns(_Cli, dict.fromkeys(_RAW_TEXT_ARGS, str))


def main(argv: list[str] | None = None) -> None:
    """
    This function runs the Fire-generated command-line interface.

    An expected error (bad key, period or argument type, unknown dimension,
    missing output folder, HTTP failure, bot challenge) prints a concise
    ``Error: ...`` message on stderr and exits with code 1 (a
    :class:`SystemExit`); the traceback goes to the log. The command's
    output is printed by Fire; nothing is returned.

    Args:
        argv (list[str] | None): Arguments; ``sys.argv`` when ``None``.
    """
    run(
        _Cli,
        name="bundesbank",
        logger=_log,
        expected=(
            ValueError,
            TypeError,
            RuntimeError,
            OSError,
            requests.RequestException,
        ),
        argv=argv,
        bool_flags=_BOOL_FLAGS,
    )


def _utf8_pipes() -> None:
    """
    This function writes UTF-8 to stdout and stderr when they are pipes or files.

    On Windows, Python writes to a pipe or a file in the ANSI code page
    (cp1252), so German text (``Außenhandel``) piped to another program or
    redirected to a file arrives garbled. An interactive console is left
    alone: Python already writes Unicode to it. The original streams are
    changed, as colorama (imported with colorlog) wraps ``sys.stdout`` on
    Windows and writes through to them.
    """
    for stream in (sys.__stdout__, sys.__stderr__):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def cli() -> None:
    """
    This function runs the ``bundesbank`` console script (and ``python -m bundesbank``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``; this returns ``None``, so a successful command exits 0
    after Fire has printed its output. Piped output is UTF-8.
    """
    _utf8_pipes()
    main()
