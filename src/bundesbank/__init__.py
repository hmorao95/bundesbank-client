"""
Public package interface for :mod:`bundesbank`.

This package wraps the Deutsche Bundesbank's time-series database, served by
its SDMX REST web service: exchange rates, interest rates, money and banking,
securities, the balance of payments, the financial accounts and the
Bundesbank's other statistics, each dataflow's series addressed by a
dot-separated key and quoted by the Bundesbank as a full series id
(``BBEX3.D.USD.EUR.BB.AC.000``). The implementation lives in
the modules :mod:`bundesbank.client` (the client), :mod:`bundesbank.cli` (the
command line), :mod:`bundesbank.exceptions`, :mod:`bundesbank.keys`,
:mod:`bundesbank.periods`, :mod:`bundesbank.sdmx_data` and
:mod:`bundesbank.incremental`; the names most callers need are re-exported
here, so ``from bundesbank import Bundesbank`` is enough.

Exports:
    Bundesbank: The client for dataflows, dimensions, codes, availability
        and data.
    KeySpec: What a series key argument accepts (a key string or a mapping
        of dimension values).
    split_series_id: Split a Bundesbank series id into dataflow and key.
    parse_period: Turn a period label into the first day of the period.
    AGENCY: The service's only maintenance agency, ``BBK``.
    BASE_URL: Root of the Bundesbank's SDMX web service.
    RATE_LIMIT: The request limit every client keeps to (30 a minute).
    BundesbankError: Raised when the service answers with an error.
    BotChallengeError: Raised when the service answers with a bot challenge.
    RateLimitError: Raised when a client is asked to go faster than
        ``RATE_LIMIT``.
    main: Entry point for the ``python-fire`` command-line interface.
"""

from __future__ import annotations

from bundesbank.cli import main
from bundesbank.client import BASE_URL, RATE_LIMIT, Bundesbank
from bundesbank.exceptions import BotChallengeError, BundesbankError, RateLimitError
from bundesbank.keys import AGENCY, KeySpec, split_series_id
from bundesbank.periods import parse_period

#: The package version (kept equal to pyproject.toml and CITATION.cff).
__version__ = "0.1.0"

__all__ = [
    "AGENCY",
    "BASE_URL",
    "RATE_LIMIT",
    "BotChallengeError",
    "Bundesbank",
    "BundesbankError",
    "KeySpec",
    "RateLimitError",
    "__version__",
    "main",
    "parse_period",
    "split_series_id",
]
