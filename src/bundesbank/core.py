"""
Client and helpers for the Deutsche Bundesbank time-series database (SDMX REST).

The Deutsche Bundesbank publishes its statistics (exchange rates, interest
rates, money and banking, securities, the balance of payments, the financial
accounts, public finances and the German economy) through an SDMX web
service, ``https://api.statistiken.bundesbank.de/rest``. Series are grouped in
some ninety dataflows of the agency ``BBK`` (``BBEX3`` holds the exchange
rates); each series is addressed by a dot-separated key with one code per
dimension of the dataflow's data structure (``D.USD.EUR.BB.AC.000``), and the
Bundesbank quotes a series by its full id, the dataflow and the key
(``BBEX3.D.USD.EUR.BB.AC.000``). No key is needed.

This module hides that behind a small, typed client. :class:`Bundesbank`:

  * lists the dataflows (:meth:`~Bundesbank.dataflows`), a dataflow's
    dimensions (:meth:`~Bundesbank.dimensions`) and the codes of a dimension
    or attribute (:meth:`~Bundesbank.codes`),
  * builds series keys from a mapping of dimension values
    (:meth:`~Bundesbank.build_key`), checking every code,
  * lists the series a key matches with their titles, units and first and
    last periods (:meth:`~Bundesbank.availability`), in one request,
  * fetches data into a typed long DataFrame, one row per series and
    observation with every attribute (:meth:`~Bundesbank.data`), or a wide
    one (``wide=True``), or the tidy long shape shared with the other wrappers
    (``tidy=True``), and fetches series by their Bundesbank ids
    (:meth:`~Bundesbank.series`),
  * writes CSV/Excel/Parquet/JSON and keeps a CSV current by re-fetching a
    look-back window and upserting (:meth:`~Bundesbank.update_csv`),
  * keeps to a conservative request rate and stores nothing on disk unless
    you export it.

SDMX parsing (dataflow lists, structure messages, SDMX-CSV, the wide and tidy
reshapes) comes from :mod:`wrapkit.sdmx`. What is the Bundesbank's own stays
here: its SDMX-CSV uses ``;`` between fields when the answer is in German
(:func:`_comma_csv`), its period bounds must match a series' frequency
(:func:`_bounds` sends days), its unit attributes are ``BBK_UNIT`` and
``BBK_UNIT_MULT``, and its errors are small JSON documents.

The module also defines a small :class:`_Cli` facade that `python-fire
<https://github.com/google/python-fire>`_ turns into a command-line interface.

Data source (no API key needed):
    https://www.bundesbank.de/en/statistics/time-series-databases

Example:
    >>> from bundesbank import Bundesbank
    >>> bbk = Bundesbank()
    >>> bbk.series("BBEX3.D.USD.EUR.BB.AC.000", start="2024")
    >>> bbk.data("BBEX3", "M.USD+JPY.EUR.BB.AC.A01", start="2020", wide=True)
    >>> bbk.availability("BBEX3", "M..EUR.BB.AC.A01")

Command line:
    bundesbank dataflows --search exchange
    bundesbank series BBEX3.D.USD.EUR.BB.AC.000 --start 2024-06 --out usd.csv
    bundesbank update-csv fx.csv BBEX3 M.USD+JPY.EUR.BB.AC.A01 --tidy
"""

from __future__ import annotations

import csv  # Re-writes ";"-separated SDMX-CSV with commas.
import io  # Reads and writes CSV text.
import json  # Reads the service's error documents.
import numbers  # Accepts numpy integers where ints are.
import re  # Validates series ids.
from collections.abc import Mapping, Sequence  # Keys and code lists.
from pathlib import Path  # Cross-platform paths for the outputs.
from typing import TYPE_CHECKING, Any, Literal, overload

import pandas as pd  # The tabular data type returned throughout.
import requests  # HTTP client for the Bundesbank web service.

# Shared plumbing of the wrappers (logging, retries, frames, SDMX, CLI).
from wrapkit import sdmx
from wrapkit.cli import as_text, resolve_out, run, set_parse_fns
from wrapkit.frames import as_polars as _to_polars
from wrapkit.http import (
    RateLimit,
    RateLimitError,
    RetryPolicy,
    Throttle,
    get_with_retries,
    user_agent,
)
from wrapkit.incremental import read_existing, select_new, upsert
from wrapkit.io import write_frame
from wrapkit.log import configure_logging, loggable, package_logger

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt

    import polars as pl
    from wrapkit.io import FrameFormat

# Only the public surface is exported; helpers and the CLI facade stay private.
__all__ = [
    "AGENCY",
    "BASE_URL",
    "RATE_LIMIT",
    "BotChallengeError",
    "Bundesbank",
    "BundesbankError",
    "KeySpec",
    "RateLimitError",
    "main",
    "parse_period",
    "split_series_id",
]

# Package name, also the logger name.
_PACKAGE = "bundesbank"

# Distribution name, for the polars install hint.
_DIST = "bundesbank-client"

#: Root of the Bundesbank's SDMX web service.
BASE_URL = "https://api.statistiken.bundesbank.de/rest"

#: The only maintenance agency of the service's dataflows.
AGENCY = "BBK"

# Where the service is documented.
_HELP_PAGE = "https://www.bundesbank.de/en/statistics/time-series-databases/help-for-sdmx-web-service"

#: The request limit this client keeps to. The Bundesbank publishes no limit
#: (its SDMX help pages and terms of use, read 2026-12-11, name none), so the
#: client keeps a conservative 30 requests a minute, one every two seconds.
#: Every client in the process shares it.
RATE_LIMIT = RateLimit(
    per_minute=30,
    source=(
        f"no published limit ({_HELP_PAGE} and the terms of use, read "
        "2026-12-11); a conservative 30 a minute"
    ),
)

# Throttle key: every client in the process shares one request budget.
_THROTTLE_KEY = "api.statistiken.bundesbank.de"

# Browser-like User-Agent naming this project.
_USER_AGENT = user_agent(
    "bundesbank-client", "0.1", "https://github.com/hmorao95/bundesbank-client"
)

# The SDMX-CSV 1.0 answer of a data query (with ";" between fields in German,
# "," in English).
_CSV = "application/vnd.sdmx.data+csv;version=1.0.0"

#: What a series key argument accepts: a key string (``D.USD+JPY.EUR.BB.AC.000``;
#: empty parts are wildcards, ``+`` joins alternatives), a mapping of
#: dimension ids to a code, a list of codes or ``None`` (wildcard), or
#: ``None`` for every series of the dataflow.
KeySpec = str | Mapping[str, str | Sequence[str] | None] | None

# The long frame's fixed columns, from wrapkit.sdmx.
_KEY = sdmx.KEY
_PERIOD = sdmx.PERIOD
_DATE = sdmx.DATE
_VALUE = sdmx.VALUE
_LABEL = sdmx.LABEL

# The Bundesbank's unit attributes, in the long frame.
_UNIT = "bbk_unit"
_UNIT_MULT = "bbk_unit_mult"

# The tidy shape's compared columns.
_TIDY_VALUES = ("value", "unit")

# Days re-fetched before the earliest last stored date on an update.
_LOOKBACK_DAYS = 730

# A full series id: the dataflow, a dot, then the key.
_SERIES_ID = re.compile(r"^([A-Za-z0-9_@$\-]+)\.([A-Za-z0-9_@$\-+.]+)$")

# Columns the CLI prints for the long shape, when present.
_MAIN_COLUMNS = (_KEY, _PERIOD, _VALUE, "obs_status", _UNIT, _UNIT_MULT)

# The start of a ZIP archive: the service's answer for too many series.
_ZIP_MAGIC = b"PK\x03\x04"

# Answers of a bot challenge page, should one ever be put in front.
_CHALLENGE_MARKERS = ("captcha", "challenge-platform", "<title>just a moment")

# Languages the service writes texts in.
_LANGUAGES = ("en", "de")

# The package logger. As a library it only emits records; the NullHandler keeps
# them silent until an application (or the CLI) attaches a handler.
_log = package_logger(_PACKAGE)

# Marks the handlers the CLI installs, so reconfiguring replaces them.
_CLI_HANDLER_FLAG = "_bundesbank_cli_handler"

# How errors in an answer name the service.
_SOURCE = "the Bundesbank"


class BundesbankError(RuntimeError):
    """The Bundesbank's web service answered with an error."""


class BotChallengeError(BundesbankError):
    """
    The service answered with a bot challenge (a CAPTCHA page).

    The client never tries to pass one: the request was refused, and
    repeating it from the same address will likely be refused too.
    """


# --------------------------------------------------------------------------- #
# Periods and ids
# --------------------------------------------------------------------------- #
def parse_period(label: str) -> pd.Timestamp:
    """
    Turn an SDMX period label into the first day of the period.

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


def _bounds(
    start: str | dt.date | None, end: str | dt.date | None
) -> tuple[str | None, str | None]:
    """
    Turn ``start``/``end`` into the days the service is sent.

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


def split_series_id(series_id: str) -> tuple[str, str]:
    """
    Split a Bundesbank series id into its dataflow and key.

    Args:
        series_id (str): Such as ``BBEX3.D.USD.EUR.BB.AC.000``, as quoted on
            the Bundesbank's website. Blanks are ignored.

    Returns:
        tuple[str, str]: The dataflow (``BBEX3``) and the key
        (``D.USD.EUR.BB.AC.000``).

    Raises:
        ValueError: If it is not a dataflow followed by a key.
    """
    text = re.sub(r"\s+", "", str(series_id))
    m = _SERIES_ID.match(text)
    if not m:
        msg = (
            f"{series_id!r} is not a Bundesbank series id (the dataflow, a dot, "
            "then the key, such as BBEX3.D.USD.EUR.BB.AC.000)."
        )
        raise ValueError(msg)
    return m[1], m[2]


def _flow_id(flow: str) -> str:
    """
    Check a dataflow reference and return its id.

    Args:
        flow (str): ``BBEX3``, ``BBK,BBEX3`` or ``BBK,BBEX3,1.0``.

    Returns:
        str: The dataflow id (``BBEX3``), as given (the service ignores
        case).

    Raises:
        ValueError: If it is not a dataflow reference, or names another
            agency.
    """
    ref = sdmx.parse_flow(flow, default_agency=AGENCY, example="BBEX3")
    if ref.agency != AGENCY:
        msg = f"The Bundesbank's dataflows belong to the agency {AGENCY}, not {ref.agency}."
        raise ValueError(msg)
    return ref.id


# --------------------------------------------------------------------------- #
# Answers
# --------------------------------------------------------------------------- #
def _comma_csv(text: str) -> str:
    """
    Normalise the service's SDMX-CSV 1.0 for :func:`wrapkit.sdmx.typed_frame`.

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
    Build the typed long frame from a data answer.

    Args:
        text (str): The SDMX-CSV body.

    Returns:
        pd.DataFrame: One row per series and observation (empty, without
        columns, when there are none), sorted by key then date.
    """
    frame, _ = sdmx.typed_frame(_comma_csv(text), source=_SOURCE, error=BundesbankError)
    return frame


def _to_tidy(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Reshape a long frame to the tidy shape.

    The unit is the ``BBK_UNIT`` attribute with ``BBK_UNIT_MULT`` (a power of
    ten) folded in: ``EUR millions``.

    Args:
        frame (pd.DataFrame): The typed long frame.

    Returns:
        pd.DataFrame: ``date``, the key's dimensions, ``value`` and ``unit``.
    """
    # wrapkit.sdmx.to_tidy reads the multiplier from a column named unit_mult.
    renamed = (
        frame.rename(columns={_UNIT_MULT: "unit_mult"})
        if "unit_mult" not in frame.columns
        else frame
    )
    return sdmx.to_tidy(renamed, unit=_UNIT, dims=sdmx.dimension_columns(frame))


def _main_columns(frame: pd.DataFrame) -> list[str]:
    """
    Pick the columns the CLI prints for a long frame.

    Args:
        frame (pd.DataFrame): A long frame.

    Returns:
        list[str]: Key, period, value, status, unit and multiplier, when
        present.
    """
    return [c for c in _MAIN_COLUMNS if c in frame.columns]


def _error_text(resp: requests.Response) -> str:
    """
    Extract a short error message from an error answer.

    The service answers errors with a small JSON document:
    ``{"detail": "...", "status": 400, "title": "..."}``. ``detail`` (when
    present) is the precise reason; ``title`` is the generic meaning of the
    status, in German unless English was asked for.

    Args:
        resp (requests.Response): The failed answer.

    Returns:
        str: The message.
    """
    text = resp.content.decode("utf-8-sig", errors="replace").strip()
    try:
        doc = json.loads(text)
    except ValueError:
        doc = None
    if isinstance(doc, dict):
        detail = doc.get("detail") or doc.get("title")
        if detail:
            return str(detail).strip()[:300]
    return text[:300] or resp.reason or "no details"


def _is_challenge(resp: requests.Response) -> bool:
    """
    Tell whether an answer is a bot challenge.

    None has been seen from this service (it sits behind no CDN challenge),
    but if one is ever put in front, the client stops instead of trying to
    pass it.

    Args:
        resp (requests.Response): An answer.

    Returns:
        bool: True for a challenge header, or a challenge page on 403, 429 or
        503.
    """
    if resp.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    if resp.status_code not in {403, 429, 503}:
        return False
    head = resp.content[:4000].decode("utf-8", errors="replace").lower()
    return any(marker in head for marker in _CHALLENGE_MARKERS)


def _language(lang: str) -> str:
    """
    Check the language of the texts asked for.

    Args:
        lang (str): ``en`` or ``de``.

    Returns:
        str: The language in lower case.

    Raises:
        ValueError: For any other language.
    """
    code = str(lang).strip().lower()
    if code not in _LANGUAGES:
        msg = f"lang must be 'en' or 'de', got {lang!r}."
        raise ValueError(msg)
    return code


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class Bundesbank:
    """
    Client for the Deutsche Bundesbank's SDMX web service.

    One instance lists dataflows, describes their dimensions and codes, builds
    series keys and pulls data into typed DataFrames. Network access and
    retries are handled internally; every call goes to the service and no
    answer is stored on disk. No API key is needed.

    The Bundesbank publishes no request limit; the client keeps to
    :data:`RATE_LIMIT`, one request every two seconds.

    Args:
        timeout (float): Per-request timeout in seconds.
        requests_per_second (float | None): Rate of network requests.
            ``None`` or ``0`` means :data:`RATE_LIMIT`; a slower rate is
            allowed, a faster one raises :class:`RateLimitError`. It cannot be
            turned off. Every client in the process shares one budget.
        max_retries (int): Retries after a 500, 502, 503 or 504 answer or a
            dropped connection, with exponential back-off.
        lang (str): Language of the texts in the answers (series titles,
            comments): ``en`` (default) or ``de``.
        session (requests.Session | None): Optional pre-configured session.
    """

    def __init__(
        self,
        timeout: float = 120.0,
        requests_per_second: float | None = None,
        max_retries: int = 2,
        lang: str = "en",
        session: requests.Session | None = None,
    ) -> None:
        """
        Initialise the client; performs no network access.

        Args:
            timeout (float): Per-request timeout in seconds.
            requests_per_second (float | None): Rate of network requests;
                ``None`` or ``0`` for :data:`RATE_LIMIT`. A faster rate raises
                :class:`RateLimitError` (from the throttle).
            max_retries (int): Retries for 5xx answers and transport errors.
            lang (str): ``en`` or ``de``.
            session (requests.Session | None): Optional pre-built HTTP session.
        """
        self.timeout = timeout
        self.lang = _language(lang)
        self._policy = RetryPolicy(
            max_retries=max_retries, statuses=frozenset({500, 502, 503, 504})
        )
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = _USER_AGENT
        self.session = session
        self._throttle = Throttle(
            requests_per_second, _log, limit=RATE_LIMIT, key=_THROTTLE_KEY
        )
        # Per-client, in-memory memos of the dataflow list and structure
        # messages (reference metadata); nothing is written to disk.
        self._flows: pd.DataFrame | None = None
        self._structures: dict[str, sdmx.Structure] = {}

    def __repr__(self) -> str:
        """
        Describe the client.

        Returns:
            str: ``Bundesbank(timeout=..., lang=...)``.
        """
        return f"Bundesbank(timeout={self.timeout!r}, lang={self.lang!r})"

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #
    def _request(
        self,
        path: str,
        params: Sequence[tuple[str, str]] = (),
        *,
        accept: str | None = None,
        missing_ok: bool = False,
    ) -> str:
        """
        Perform one GET below :data:`BASE_URL` and return the body as text.

        Waits its turn under :data:`RATE_LIMIT`, calls the service (retrying
        5xx answers and dropped connections) and turns an HTTP error into a
        short message. Nothing is stored on disk.

        Args:
            path (str): Path below the base URL, e.g. ``"metadata/dataflow/BBK"``.
            params (Sequence[tuple[str, str]]): Query parameters.
            accept (str | None): The ``Accept`` header, if any.
            missing_ok (bool): Answer ``""`` when the service says nothing
                matched (a 404), instead of raising.

        Returns:
            str: The body.

        Raises:
            BotChallengeError: If the answer is a bot challenge.
            BundesbankError: If the service answers with an HTTP error or a
                ZIP archive.
        """
        url = f"{BASE_URL}/{path}"
        _log.debug("GET %s %s", path, loggable(params, ()))
        resp = get_with_retries(
            self.session,
            url,
            policy=self._policy,
            throttle=self._throttle,
            logger=_log,
            label=path,
            params=list(params),
            headers={"Accept": accept} if accept else None,
            timeout=self.timeout,
        )
        if _is_challenge(resp):
            msg = (
                f"The Bundesbank answered {path} with a bot challenge (HTTP "
                f"{resp.status_code}). This client does not try to pass it; "
                "try later, or download the data from "
                "https://www.bundesbank.de/en/statistics/time-series-databases."
            )
            raise BotChallengeError(msg)
        if resp.status_code >= 400:  # ruff: ignore[magic-value-comparison] - HTTP error statuses
            detail = _error_text(resp)
            if missing_ok and resp.status_code == 404:  # ruff: ignore[magic-value-comparison] - HTTP 404
                _log.debug("No match for %s: %s", path, detail)
                return ""
            msg = f"Bundesbank API error (HTTP {resp.status_code}) for {path}: {detail}"
            if resp.status_code == 413:  # ruff: ignore[magic-value-comparison] - HTTP 413
                msg += (
                    ". The query asks for too much data; the service prepares it "
                    "in the background, so ask again later or narrow the key."
                )
            raise BundesbankError(msg)
        if resp.content[:4] == _ZIP_MAGIC:
            msg = (
                f"The Bundesbank answered {path} with a ZIP archive, which it "
                "sends for more than 200 series; narrow the key or split the query."
            )
            raise BundesbankError(msg)
        return resp.content.decode("utf-8-sig", errors="replace")

    # ------------------------------------------------------------------ #
    # Browsing
    # ------------------------------------------------------------------ #
    def dataflows(self, search: str | None = None) -> pd.DataFrame:
        """
        List the Bundesbank's dataflows.

        The list (about ninety dataflows) is fetched once per client.

        Args:
            search (str | None): Keep the dataflows whose id, name or data
                structure contains this text, ignoring case.

        Returns:
            pd.DataFrame: Columns ``[flow, name, structure, version]``,
            sorted by flow.
        """
        if self._flows is None:
            text = self._request(f"metadata/dataflow/{AGENCY}")
            parsed = sdmx.parse_dataflows_xml(
                text, source=_SOURCE, error=BundesbankError
            )
            self._flows = parsed[["flow", "name", "structure", "version"]]
        flows = self._flows
        if search:
            needle = search.strip().lower()
            text_cols = flows["flow"] + " " + flows["name"] + " " + flows["structure"]
            flows = flows[
                text_cols.str.lower().str.contains(needle, regex=False).to_numpy()
            ]
        return flows.reset_index(drop=True)

    def _structure(self, flow: str) -> sdmx.Structure:
        """
        Fetch (once per client) a dataflow's structure with its references.

        The dataflow list names the data structure (one request, remembered);
        ``metadata/datastructure/BBK/{id}?references=all`` brings the
        structure, its dataflows, concept names and code lists.

        Args:
            flow (str): The dataflow.

        Returns:
            sdmx.Structure: The parsed structure.

        Raises:
            BundesbankError: If there is no such dataflow.
        """
        fid = _flow_id(flow).upper()
        if fid not in self._structures:
            flows = self.dataflows()
            row = flows[flows["flow"].str.upper() == fid]
            if row.empty:
                msg = f"The Bundesbank has no dataflow {flow!r}; see dataflows()."
                raise BundesbankError(msg)
            dsd = str(row["structure"].iloc[0])
            text = self._request(
                f"metadata/datastructure/{AGENCY}/{dsd}", [("references", "all")]
            )
            self._structures[fid] = sdmx.parse_structure_xml(
                text,
                sdmx.FlowRef(AGENCY, str(row["flow"].iloc[0]), None),
                source=_SOURCE,
                error=BundesbankError,
            )
        return self._structures[fid]

    def dimensions(self, flow: str) -> pd.DataFrame:
        """
        Describe a dataflow's key: its dimensions in order.

        Args:
            flow (str): The dataflow, such as ``BBEX3``.

        Returns:
            pd.DataFrame: Columns ``[position, dimension, name, codelist,
            codes]``: the dimension id, its concept name, its code list and
            the number of codes in the list (code lists are shared between
            dataflows, so not every code has data in this one).
        """
        spec = self._structure(flow)
        return pd.DataFrame(
            [
                {
                    "position": d.position,
                    "dimension": d.id,
                    "name": sdmx.concept_name(spec, d),
                    "codelist": d.codelist[1] if d.codelist else None,
                    "codes": len(spec.codelists.get(d.codelist, {})) if d.codelist else 0,
                }
                for d in spec.dimensions
            ],
            columns=["position", "dimension", "name", "codelist", "codes"],
        )  # fmt: skip

    def codes(
        self, flow: str, dimension: str, search: str | None = None
    ) -> pd.DataFrame:
        """
        List the codes of a dimension (or a coded attribute such as ``BBK_UNIT_MULT``).

        Args:
            flow (str): The dataflow.
            dimension (str): A dimension or attribute id, ignoring case.
            search (str | None): Keep the codes whose code or name contains
                this text, ignoring case.

        Returns:
            pd.DataFrame: Columns ``[code, name]``.

        Raises:
            ValueError: If the dataflow has no such dimension or attribute, or
                it is not coded.
        """
        spec = self._structure(flow)
        found = _find_component(spec, dimension)
        if found.codelist is None:
            msg = f"{spec.flow.id}'s {found.id} is free text, without a code list."
            raise ValueError(msg)
        listing = spec.codelists.get(found.codelist, {})
        frame = pd.DataFrame(list(listing.items()), columns=["code", "name"])
        if search:
            needle = search.strip().lower()
            text = frame["code"].str.lower() + " " + frame["name"].str.lower()
            frame = frame[text.str.contains(needle, regex=False).to_numpy()]
        return frame.reset_index(drop=True)

    def build_key(self, flow: str, values: Mapping[str, Any] | None = None) -> str:
        """
        Build a series key for a dataflow from dimension values.

        Reads the dimension order from the dataflow's structure (remembered
        per client) and checks every code against the dimension's code list.

        Args:
            flow (str): The dataflow.
            values (Mapping[str, Any] | None): Dimension id (any case) to a
                code, ``+``-joined codes, a list of codes or ``None``; missing
                dimensions are wildcards.

        Returns:
            str: The key, such as ``D.USD+JPY.EUR.BB.AC.000``.
        """
        spec = self._structure(flow)
        key = sdmx.build_key([d.id for d in spec.dimensions], values or {})
        _check_codes(spec, key)
        return key

    def _key(self, flow: str, key: KeySpec) -> str:
        """
        Resolve a key argument; a mapping needs the dataflow's structure.

        Args:
            flow (str): The dataflow.
            key (KeySpec): A key string, a mapping or ``None``.

        Returns:
            str: The key (``all`` for every series).
        """
        if isinstance(key, Mapping):
            return self.build_key(flow, key)
        return sdmx.key_text(key, example="D.USD.EUR.BB.AC.000") if key else "all"

    # ------------------------------------------------------------------ #
    # Data
    # ------------------------------------------------------------------ #
    def _fetch_long(
        self,
        flow: str,
        key: KeySpec = None,
        start: str | dt.date | None = None,
        end: str | dt.date | None = None,
        *,
        first_n: int | None = None,
        last_n: int | None = None,
    ) -> pd.DataFrame:
        """
        Run one data query and return the typed long frame.

        Args:
            flow (str): The dataflow.
            key (KeySpec): The series key.
            start (str | dt.date | None): Inclusive first period.
            end (str | dt.date | None): Inclusive last period.
            first_n (int | None): At most this many observations per series,
                from the first.
            last_n (int | None): At most this many observations per series,
                from the latest.

        Returns:
            pd.DataFrame: The rows.
        """
        lo, hi = _bounds(start, end)
        firsts, lasts = _count(first_n, "first_n"), _count(last_n, "last_n")
        fid = _flow_id(flow).upper()  # the ids are upper case; the service ignores case
        text_key = self._key(flow, key)
        params = [("lang", self.lang)]
        for name, value in (
            ("startPeriod", lo),
            ("endPeriod", hi),
            ("firstNObservations", firsts),
            ("lastNObservations", lasts),
        ):
            if value is not None:
                params.append((name, value))
        body = self._request(
            f"data/{fid}/{text_key}", params, accept=_CSV, missing_ok=True
        )
        frame = _long(body)
        _log.info("%s/%s: fetched %d rows", fid, text_key, len(frame))
        return frame

    @overload
    def data(
        self,
        flow: str,
        key: KeySpec = ...,
        start: str | dt.date | None = ...,
        end: str | dt.date | None = ...,
        *,
        first_n: int | None = ...,
        last_n: int | None = ...,
        wide: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def data(
        self,
        flow: str,
        key: KeySpec = ...,
        start: str | dt.date | None = ...,
        end: str | dt.date | None = ...,
        *,
        first_n: int | None = ...,
        last_n: int | None = ...,
        wide: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def data(
        self,
        flow: str,
        key: KeySpec = None,
        start: str | dt.date | None = None,
        end: str | dt.date | None = None,
        *,
        first_n: int | None = None,
        last_n: int | None = None,
        wide: bool = False,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Fetch data of a dataflow into a DataFrame.

        The default (long) frame has one row per series and observation:
        ``key`` (the dimension codes joined by dots, ``D.USD.EUR.BB.AC.000``),
        each dimension's code (``bbk_std_freq``, ``bbk_std_currency``, ...),
        the raw ``time_period`` label, ``date`` (the first day of the period),
        ``obs_value`` (float) and each attribute the service sends
        (``bbk_unit``, ``bbk_unit_mult``, ``bbk_title_eng``, ``bbk_id``, ...),
        as text under the Bundesbank's ids in lower case. Rows are sorted by
        key, then date.

        ``wide=True`` pivots to ``date`` plus one column per series key;
        ``tidy=True`` returns the long shape shared with the other wrappers:
        ``date``, the key's dimensions, ``value`` and ``unit`` (``BBK_UNIT``
        with ``BBK_UNIT_MULT`` folded in: ``EUR millions``).

        A query that matches nothing (HTTP 404) returns an empty frame. Both
        period bounds are inclusive; a coarser label covers its whole period
        (``end="2024"`` includes 2024-12-31), whatever the series' frequency.

        Args:
            flow (str): The dataflow, ``BBEX3`` (or ``BBK,BBEX3``).
            key (KeySpec): A key string (``D.USD+JPY.EUR.BB.AC.000``; empty
                parts are wildcards, ``+`` joins alternatives), a mapping of
                dimension values (checked against the code lists, one extra
                structure request the first time) or ``None`` for every
                series of the dataflow.
            start (str | dt.date | None): Inclusive first period.
            end (str | dt.date | None): Inclusive last period.
            first_n (int | None): At most this many observations per series,
                counting from the first.
            last_n (int | None): At most this many observations per series,
                counting back from the latest.
            wide (bool): Return one column per series.
            tidy (bool): Return the tidy long shape.
            as_polars (bool): Return a polars DataFrame (needs the ``polars``
                extra).

        A bad argument raises ``ValueError``; an error answer from the service
        raises :class:`BundesbankError`.

        Returns:
            pd.DataFrame | pl.DataFrame: The observations.

        Raises:
            ValueError: If both ``wide`` and ``tidy`` are asked for.
        """
        if wide and tidy:
            msg = "Pick one of wide=True and tidy=True."
            raise ValueError(msg)
        frame = self._fetch_long(flow, key, start, end, first_n=first_n, last_n=last_n)
        return _shaped(frame, wide=wide, tidy=tidy, polars=as_polars)

    @overload
    def series(
        self,
        series_id: str | Sequence[str],
        start: str | dt.date | None = ...,
        end: str | dt.date | None = ...,
        *,
        first_n: int | None = ...,
        last_n: int | None = ...,
        wide: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def series(
        self,
        series_id: str | Sequence[str],
        start: str | dt.date | None = ...,
        end: str | dt.date | None = ...,
        *,
        first_n: int | None = ...,
        last_n: int | None = ...,
        wide: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def series(
        self,
        series_id: str | Sequence[str],
        start: str | dt.date | None = None,
        end: str | dt.date | None = None,
        *,
        first_n: int | None = None,
        last_n: int | None = None,
        wide: bool = False,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Fetch series by their Bundesbank ids.

        The Bundesbank quotes a series by its full id, the dataflow and the
        key: ``BBEX3.D.USD.EUR.BB.AC.000``. Each id is one request. The
        frames are those of :meth:`data`, except that ``key`` (and so each
        wide column) is the full id.

        Args:
            series_id (str | Sequence[str]): One id or several (a key part
                may hold ``+`` alternatives or be empty).
            start (str | dt.date | None): Inclusive first period.
            end (str | dt.date | None): Inclusive last period.
            first_n (int | None): At most this many observations per series,
                from the first.
            last_n (int | None): At most this many observations per series,
                from the latest.
            wide (bool): Return one column per series.
            tidy (bool): Return the tidy long shape (ids of dataflows with
                different dimensions leave each other's dimensions empty).
            as_polars (bool): Return a polars DataFrame.

        Returns:
            pd.DataFrame | pl.DataFrame: The observations.

        Raises:
            ValueError: If both ``wide`` and ``tidy`` are asked for, or no id
                is given.
        """
        if wide and tidy:
            msg = "Pick one of wide=True and tidy=True."
            raise ValueError(msg)
        ids = [series_id] if isinstance(series_id, str) else list(series_id)
        if not ids:
            msg = "Give at least one series id."
            raise ValueError(msg)
        parts = [split_series_id(i) for i in ids]
        frames = []
        for flow, key in parts:
            long = self._fetch_long(
                flow, key, start, end, first_n=first_n, last_n=last_n
            )
            if not long.empty:
                long[_KEY] = f"{flow.upper()}." + long[_KEY].astype(str)
            frames.append(long)
        found = [f for f in frames if not f.empty]
        if tidy and found:
            # Each dataflow has its own dimensions: reshape them one by one.
            frame = pd.concat([_to_tidy(f) for f in found], ignore_index=True)
            return _to_polars(frame, _DIST) if as_polars else frame
        frame = pd.concat(found, ignore_index=True) if found else pd.DataFrame()
        return _shaped(frame, wide=wide, tidy=tidy, polars=as_polars)

    def availability(self, flow: str, key: KeySpec = None) -> pd.DataFrame:
        """
        List the series a key matches, with their first and last periods.

        One request for the first and the last observation of each series.
        The service sends no time range or update time in its structures,
        so this is how to see what a key holds before downloading it.

        Args:
            flow (str): The dataflow.
            key (KeySpec): The key (``None`` for every series of the dataflow;
                the service refuses more than 200 series in one answer).

        Returns:
            pd.DataFrame: One row per series: ``key``, ``title`` (in the
            client's language), ``unit``, ``unit_mult``, ``first_period``,
            ``last_period``, ``first_date``, ``last_date`` and ``last_value``.
        """
        long = self._fetch_long(flow, key, first_n=1, last_n=1)
        columns = [
            "key", "title", "unit", "unit_mult", "first_period", "last_period",
            "first_date", "last_date", "last_value",
        ]  # fmt: skip
        if long.empty:
            return pd.DataFrame(columns=columns)
        title = "bbk_title_eng" if self.lang == "en" else "bbk_title"
        rows = []
        for key_text, group in long.groupby(_KEY, sort=True):
            first, last = group.iloc[0], group.iloc[-1]
            rows.append(
                {
                    "key": key_text,
                    "title": _attr(last, title, "bbk_title"),
                    "unit": _attr(last, _UNIT),
                    "unit_mult": _attr(last, _UNIT_MULT),
                    "first_period": first[_PERIOD],
                    "last_period": last[_PERIOD],
                    "first_date": first[_DATE],
                    "last_date": last[_DATE],
                    "last_value": last[_VALUE],
                }
            )
        return pd.DataFrame(rows, columns=columns)

    def _fetch(
        self, flow: str, key: KeySpec, kwargs: Mapping[str, Any]
    ) -> pd.DataFrame:
        """
        Run :meth:`data` for a pandas result, ignoring ``as_polars``.

        Args:
            flow (str): The dataflow.
            key (KeySpec): The key.
            kwargs (Mapping[str, Any]): Further :meth:`data` arguments.

        Returns:
            pd.DataFrame: The rows.
        """
        options = {k: v for k, v in kwargs.items() if k != "as_polars"}
        return self.data(flow, key, **options, as_polars=False)

    # ------------------------------------------------------------------ #
    # Export
    # ------------------------------------------------------------------ #
    def _write(
        self,
        path: str | Path,
        fmt: FrameFormat,
        flow: str,
        key: KeySpec,
        kwargs: Mapping[str, Any],
    ) -> Path:
        """
        Fetch with :meth:`data` and write the result.

        Args:
            path (str | Path): Destination.
            fmt (FrameFormat): Output format.
            flow (str): The dataflow.
            key (KeySpec): The key.
            kwargs (Mapping[str, Any]): Further :meth:`data` arguments.

        Returns:
            Path: The path written.
        """
        frame = self._fetch(flow, key, kwargs)
        written = write_frame(frame, path, fmt)
        _log.info("Wrote %d rows to %s", len(frame), written)
        return written

    def to_csv(
        self, path: str | Path, flow: str, key: KeySpec = None, **kwargs: Any
    ) -> Path:
        """
        Fetch with :meth:`data` and write a CSV.

        Args:
            path (str | Path): Destination ``.csv`` path.
            flow (str): The dataflow.
            key (KeySpec): The key.
            **kwargs (Any): Further :meth:`data` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "csv", flow, key, kwargs)

    def to_excel(
        self, path: str | Path, flow: str, key: KeySpec = None, **kwargs: Any
    ) -> Path:
        """
        Fetch with :meth:`data` and write an Excel workbook (sheet ``data``).

        Args:
            path (str | Path): Destination ``.xlsx`` path.
            flow (str): The dataflow.
            key (KeySpec): The key.
            **kwargs (Any): Further :meth:`data` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "excel", flow, key, kwargs)

    def to_parquet(
        self, path: str | Path, flow: str, key: KeySpec = None, **kwargs: Any
    ) -> Path:
        """
        Fetch with :meth:`data` and write a Parquet file.

        Args:
            path (str | Path): Destination ``.parquet`` path.
            flow (str): The dataflow.
            key (KeySpec): The key.
            **kwargs (Any): Further :meth:`data` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "parquet", flow, key, kwargs)

    def to_json(
        self, path: str | Path, flow: str, key: KeySpec = None, **kwargs: Any
    ) -> Path:
        """
        Fetch with :meth:`data` and write JSON records (ISO dates).

        Args:
            path (str | Path): Destination ``.json`` path.
            flow (str): The dataflow.
            key (KeySpec): The key.
            **kwargs (Any): Further :meth:`data` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "json", flow, key, kwargs)

    # ------------------------------------------------------------------ #
    # Incremental update
    # ------------------------------------------------------------------ #
    def new_observations(
        self,
        existing: pd.DataFrame | str | Path,
        flow: str,
        key: KeySpec = None,
        *,
        include_revisions: bool = True,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        Fetch only the observations missing from an already-extracted set.

        The file-free building block behind :meth:`update_csv`: it fetches with
        :meth:`data` and returns the rows whose key (series key and date; in
        the tidy shape the dimensions and date) is not in ``existing``, plus,
        with ``include_revisions``, rows whose values have since changed. Pass
        ``start`` to limit the fetch.

        Args:
            existing (pd.DataFrame | str | Path): The prior extract (long or
                tidy), or a path to its CSV (a missing file counts as empty).
            flow (str): The dataflow.
            key (KeySpec): The key.
            include_revisions (bool): Also return revised rows.
            **kwargs (Any): Further :meth:`data` arguments (``start``,
                ``tidy``, ...); not ``wide``.

        Returns:
            pd.DataFrame: The new (and revised) rows.
        """
        tidy = bool(kwargs.get("tidy"))
        _no_wide(kwargs)
        fresh = self._fetch(flow, key, kwargs)
        if fresh.empty:
            return fresh
        keys, values = _key_value(fresh, tidy=tidy)
        prior = read_existing(existing, fresh, _numeric(values))
        if len(prior.columns):  # an empty DataFrame() means nothing stored yet
            source = (
                "The existing extract"
                if isinstance(existing, pd.DataFrame)
                else existing
            )
            _checked(prior, source, tidy=tidy)
        new = select_new(
            fresh, prior, keys, values, include_revisions=include_revisions
        )
        _log.info("%s: %d new/revised rows versus the existing extract", flow, len(new))
        return new

    def update_csv(
        self,
        path: str | Path,
        flow: str,
        key: KeySpec = None,
        *,
        lookback_days: int = _LOOKBACK_DAYS,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        Incrementally update a CSV with new and revised observations.

        On the first run the full extract is written. Later runs re-fetch a
        look-back window: from ``lookback_days`` (730 by default) before the
        earliest of the series' last stored dates. The rows are upserted on
        the key (series key and date; in the tidy shape the dimensions and
        date): new rows are appended, changed values overwrite stale ones,
        and stored history is kept. An unchanged file is left untouched. An
        explicit ``start`` replaces the look-back. Use the same key and
        filters on every run.

        Args:
            path (str | Path): CSV to create or update in place.
            flow (str): The dataflow.
            key (KeySpec): The key.
            lookback_days (int): Days re-fetched before the earliest of the
                series' last stored dates.
            **kwargs (Any): Further :meth:`data` arguments (``start``,
                ``end``, ``tidy``, ...); not ``wide``.

        Returns:
            pd.DataFrame: The rows newly added or revised; empty when the file
            was already up to date.
        """
        path = Path(path)
        tidy = bool(kwargs.get("tidy"))
        _no_wide(kwargs)
        options = {k: v for k, v in kwargs.items() if k not in {"tidy", "as_polars"}}
        stored = path.exists() and path.stat().st_size > 0
        if stored and options.get("start") is None:
            options["start"] = _lookback_start(path, lookback_days, tidy=tidy)
        long = self.data(flow, key, **options)
        fresh = _to_tidy(long) if tidy else long
        if not stored:
            if fresh.empty:
                _log.info("Nothing to write to %s", path)
                return fresh
            write_frame(fresh, path, "csv")
            _log.info("Created %s with %d rows", path, len(fresh))
            return fresh
        return _apply_update(path, fresh, tidy=tidy)


def _shaped(
    frame: pd.DataFrame, *, wide: bool, tidy: bool, polars: bool
) -> pd.DataFrame | pl.DataFrame:
    """
    Reshape a long frame as asked.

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
    Return the first present attribute of a long frame's row.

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


def _find_component(spec: sdmx.Structure, name: str) -> sdmx.Component:
    """
    Find a dimension or attribute by id, ignoring case.

    Args:
        spec (sdmx.Structure): The structure.
        name (str): The id.

    Returns:
        sdmx.Component: The component.

    Raises:
        ValueError: If there is none.
    """
    wanted = name.strip().upper()
    found = {c.id.upper(): c for c in (*spec.attributes, *spec.dimensions)}.get(wanted)
    if found is None:
        dims = ", ".join(d.id for d in spec.dimensions)
        msg = f"{spec.flow.id} has no dimension {name!r}; its dimensions are {dims}."
        raise ValueError(msg)
    return found


def _check_codes(spec: sdmx.Structure, key: str) -> None:
    """
    Check every code of a key against its dimension's code list.

    Args:
        spec (sdmx.Structure): The structure.
        key (str): The key, one part per dimension.

    Raises:
        ValueError: If a code is not in its dimension's code list (with a
            hint when only its case differs).
    """
    for dim, part in zip(spec.dimensions, key.split("."), strict=True):
        listing = spec.codelists.get(dim.codelist) if dim.codelist else None
        if not listing:
            continue
        for code in filter(None, part.split("+")):
            if code in listing:
                continue
            close = [c for c in listing if c.lower() == code.lower()]
            hint = f" Did you mean {close[0]!r}?" if close else ""
            msg = (
                f"{code!r} is not a code of {spec.flow.id}'s {dim.id}.{hint} "
                f"See codes({spec.flow.id!r}, {dim.id!r})."
            )
            raise ValueError(msg)


def _lookback_start(path: Path, days: int, *, tidy: bool) -> dt.date | None:
    """
    Return where a look-back re-fetch of a stored extract starts.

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
    Merge fetched rows into a stored CSV extract.

    Args:
        path (Path): The stored CSV (it exists and is not empty).
        fresh (pd.DataFrame): The re-fetched observations.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        pd.DataFrame: The rows added or revised.
    """
    if fresh.empty:
        _log.info("%s is already up to date", path)
        return fresh
    keys, values = _key_value(fresh, tidy=tidy)
    prior = _checked(read_existing(path, fresh, _numeric(values)), path, tidy=tidy)
    delta = select_new(fresh, prior, keys, values)
    if delta.empty:
        _log.info("%s is already up to date", path)
        return delta
    combined = upsert(prior, fresh, keys)
    write_frame(combined, path, "csv")
    _log.info(
        "Upserted %d new/revised rows into %s (%d rows total)",
        len(delta), path, len(combined),
    )  # fmt: skip
    return delta


def _count(value: int | None, name: str) -> str | None:
    """
    Check an observation count.

    Args:
        value (int | None): The count.
        name (str): The argument name.

    Returns:
        str | None: The count as text, or ``None``.

    Raises:
        ValueError: If the count is not a positive whole number.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, numbers.Integral) or value < 1:
        msg = f"{name} must be a positive whole number, got {value!r}."
        raise ValueError(msg)
    return str(int(value))


def _no_wide(kwargs: Mapping[str, Any]) -> None:
    """
    Refuse the wide shape for incremental updates.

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
    Return the key and compared columns of an extract.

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
    Return the value columns to parse as numbers when reading a stored CSV.

    Args:
        values (Sequence[str]): The compared value columns.

    Returns:
        list[str]: ``obs_value`` or ``value``; attributes stay text.
    """
    return [c for c in values if c in {_VALUE, "value"}]


def _checked(prior: pd.DataFrame, path: str | Path, *, tidy: bool) -> pd.DataFrame:
    """
    Check that a stored extract has the shape being updated.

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


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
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
    Parse the CLI's ``--dims`` argument.

    Args:
        value (str | None): ``BBK_STD_FREQ=D;BBK_STD_CURRENCY=USD+JPY``.

    Returns:
        dict[str, str] | None: Dimension id to its key part, or ``None``.

    Raises:
        ValueError: If a pair has no ``=``.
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
        pairs[name.strip()] = codes.strip()
    return pairs


class _Cli:
    """
    Command-line facade over :class:`Bundesbank`, exposed through python-fire.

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
        Set up CLI logging and a default :class:`Bundesbank` client.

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
        Render a frame as text, or write it to ``out``.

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
        List the Bundesbank's dataflows.

        Args:
            search (str | None): Text to look for in the id, name or structure.
            out (str | None): Write here instead of printing.

        Returns:
            str: The listing, or a status line when ``out`` is used.
        """
        return self._show(self._bbk.dataflows(search), out)

    def dimensions(self, flow: str) -> str:
        """
        Describe a dataflow's key dimensions.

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
        List the codes of a dimension or coded attribute.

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
        Build a series key from dimension values.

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
        List the series a key matches, with their first and last periods.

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
        Fetch data of a dataflow and print them or write them to ``out``.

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
        Fetch series by their Bundesbank ids and print or write them.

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
        Incrementally update a CSV and report the row count.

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
    Run the Fire-generated command-line interface.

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
