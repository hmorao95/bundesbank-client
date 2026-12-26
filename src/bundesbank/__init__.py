"""
This module is the public package interface for :mod:`bundesbank`.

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

from __future__ import annotations  # For postponed evaluation of annotations

from bundesbank.cli import main  # For re-exporting the CLI entry point
from bundesbank.client import (
    BASE_URL,  # For re-exporting the API root URL
    RATE_LIMIT,  # For re-exporting the request limit
    Bundesbank,  # For re-exporting the client class
)
from bundesbank.exceptions import (
    BotChallengeError,  # For re-exporting the bot-challenge error
    BundesbankError,  # For re-exporting the base error
    RateLimitError,  # For re-exporting the rate-limit error
)
from bundesbank.keys import (
    AGENCY,  # For re-exporting the agency id
    KeySpec,  # For re-exporting the key argument type
    split_series_id,  # For re-exporting the series-id splitter
)
from bundesbank.periods import parse_period  # For re-exporting the period parser

#: The package version (kept equal to pyproject.toml and CITATION.cff).
__version__ = "0.4.0"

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
