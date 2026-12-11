"""
Command-line entry points: the ``bundesbank`` console script and ``python -m bundesbank``.

Both run :func:`cli`, which sets UTF-8 on redirected output and runs the
Fire-generated interface of :func:`bundesbank.core.main`.

Examples:
    List the dataflows, then fetch a series by its Bundesbank id::

        bundesbank dataflows --search exchange
        bundesbank series BBEX3.D.USD.EUR.BB.AC.000 --start 2024-06 --out usd.csv
"""

from __future__ import annotations

import io
import sys

from bundesbank.core import main


def _utf8_pipes() -> None:
    """
    Write UTF-8 to stdout and stderr when they are pipes or files.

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
    Run the ``bundesbank`` console script (and ``python -m bundesbank``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``; this returns ``None``, so a successful command exits 0
    after Fire has printed its output. Piped output is UTF-8.
    """
    _utf8_pipes()
    main()


if __name__ == "__main__":
    cli()
