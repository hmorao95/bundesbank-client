"""
This module provides the client for the Deutsche Bundesbank time-series database (SDMX REST).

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
(:func:`_bounds` gives days), its unit attributes are ``BBK_UNIT`` and
``BBK_UNIT_MULT`` (``UNIT`` and ``UNIT_MULT`` in the real-time dataflow), and
its errors are small JSON documents.

The command-line interface over the client is in :mod:`bundesbank.cli`.

Data source (no API key needed):
    https://api.statistiken.bundesbank.de/rest

Example:
    >>> from bundesbank import Bundesbank
    >>> bbk = Bundesbank()
    >>> bbk.series("BBEX3.D.USD.EUR.BB.AC.000", start="2024")
    >>> bbk.data("BBEX3", "M.USD+JPY.EUR.BB.AC.A01", start="2020", wide=True)
    >>> bbk.availability("BBEX3", "M..EUR.BB.AC.A01")

"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For reading the service's error documents
import numbers  # For accepting numpy integers where ints are
from collections.abc import Mapping  # For key mappings
from pathlib import Path  # For the output paths
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For loose argument types
    Literal,  # For the as_polars overload flags
    overload,  # For the signatures per output type
    override,  # For marking the BaseClient hooks
)

import pandas as pd  # For the data frames returned

# Shared plumbing of the wrappers (the client base, logging, retries, frames,
# SDMX).
from wrapkit import sdmx  # For the SDMX structures and readers
from wrapkit.client import BaseClient  # For the shared HTTP client base
from wrapkit.frames import as_polars as _to_polars  # For the polars conversion
from wrapkit.http import RateLimit, RetryPolicy  # For the rate limit and retry rules
from wrapkit.incremental import read_existing, select_new  # For diffing an extract
from wrapkit.io import write_frame  # For writing datasets to files
from wrapkit.log import package_logger  # For the package's logger

from bundesbank.exceptions import (
    BotChallengeError,  # For the bot-challenge error
    BundesbankError,  # For the HTTP error answers
)
from bundesbank.incremental import (
    _LOOKBACK_DAYS,  # For the default look-back window
    _apply_update,  # For merging fresh rows into the CSV
    _checked,  # For checking a stored extract's shape
    _cut_short,  # For the series a window would cut
    _full_ids,  # For writing every key of an extract as a full id
    _key_prefix,  # For how a stored extract spells its keys
    _key_value,  # For an extract's key and value columns
    _left_out,  # For attribute columns only one side has
    _lookback_start,  # For where the look-back re-fetch starts
    _names,  # For naming series in the log
    _no_wide,  # For refusing the wide shape in updates
    _numeric,  # For the value columns read as numbers
    _replace,  # For writing a repaired extract
    _revised,  # For leaving out rows that only got a unit
    _series,  # For the series of each row
    _series_keys,  # For the keys that ask for some series alone
    _stored_rows,  # For reading a stored extract
    _with_blank,  # For adding an attribute column without values
)
from bundesbank.keys import (
    AGENCY,  # For the agency in metadata paths
    _check_codes,  # For checking a key's codes
    _find_component,  # For finding a dimension by id
    _flow_id,  # For checking dataflow references
    split_series_id,  # For splitting series ids
)
from bundesbank.periods import (
    _bounds,  # For the period bounds sent
    _sends_end,  # For whether the service applies the end
)
from bundesbank.sdmx_data import (
    _DATE,  # For the date column
    _DIST,  # For the polars install hint
    _KEY,  # For the key column
    _PERIOD,  # For the period column
    _PLAIN_UNIT,  # For the unit column of the real-time dataflow
    _PLAIN_UNIT_MULT,  # For its unit multiplier column
    _SOURCE,  # For the source named in errors
    _UNIT,  # For the unit column
    _UNIT_MULT,  # For the unit multiplier column
    _VALUE,  # For the value column
    _attr,  # For reading a row's attributes
    _long,  # For the typed long frame
    _shaped,  # For reshaping as asked
    _to_tidy,  # For the tidy shape
    _until,  # For applying an end that cannot be sent
)

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt  # For date bounds in annotations
    from collections.abc import Sequence  # For query parameters

    import polars as pl  # For the polars return types
    import requests  # For the session and response types
    from wrapkit.io import FrameFormat  # For the output format type

    from bundesbank.keys import KeySpec  # For the key argument type

__all__ = ["BASE_URL", "RATE_LIMIT", "Bundesbank"]

# Package name, also the logger name.
_PACKAGE = "bundesbank"

#: Root of the Bundesbank's SDMX web service.
BASE_URL = "https://api.statistiken.bundesbank.de/rest"

# Where the service is documented.
_HELP_PAGE = "https://statistiken.bundesbank.de/statistiken-en/help-991452?article=bundesbank-sdmx-web-service-api-991448"

# The terms of use of the website and the statistics.
_TERMS_PAGE = (
    "https://www.bundesbank.de/en/homepage/user-information/terms-of-use-642972"
)

#: The request limit this client keeps to. The Bundesbank publishes no limit
#: (its SDMX help page and terms of use name none), so the
#: client keeps a conservative 30 requests a minute, one every two seconds.
#: Every client in the process shares it.
RATE_LIMIT = RateLimit(
    per_minute=30,
    source=(
        f"no published limit ({_HELP_PAGE}, read 2026-12-26, and the terms of "
        f"use, {_TERMS_PAGE}, read 2026-12-11, name none); a conservative 30 a "
        "minute"
    ),
)

# Throttle key: every client in the process shares one request budget.
_THROTTLE_KEY = "api.statistiken.bundesbank.de"

# Retries: 5xx answers and dropped connections, with exponential back-off. A
# 429 is not retried. The constructor's ``max_retries`` sets the count.
_RETRY_POLICY = RetryPolicy(statuses=frozenset({500, 502, 503, 504}))

# The SDMX-CSV 1.0 answer of a data query (with ";" between fields in German,
# "," in English).
_CSV = "application/vnd.sdmx.data+csv;version=1.0.0"

# The start of a ZIP archive: the service's answer for too many series.
_ZIP_MAGIC = b"PK\x03\x04"

# Answers of a bot challenge page, should one ever be put in front.
_CHALLENGE_MARKERS = ("captcha", "challenge-platform", "<title>just a moment")

# Languages the service writes texts in.
_LANGUAGES = ("en", "de")

# The package logger. As a library it only emits records; the NullHandler keeps
# them silent until an application (or the CLI) attaches a handler.
_log = package_logger(_PACKAGE)


def _error_text(resp: requests.Response) -> str:
    """
    This function extracts a short error message from an error answer.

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


def _error_message(resp: requests.Response, path: str) -> str:
    """
    This function builds the message of an HTTP error answer.

    Args:
        resp (requests.Response): The failed answer.
        path (str): The path requested.

    Returns:
        str: ``Bundesbank API error (HTTP <status>) for <path>: <detail>``, with
        a hint for a 413 (too much data).
    """
    msg = f"Bundesbank API error (HTTP {resp.status_code}) for {path}: {_error_text(resp)}"
    if resp.status_code == 413:  # ruff: ignore[magic-value-comparison] - HTTP 413
        msg += (
            ". The query asks for too much data; the service prepares it "
            "in the background, so ask again later or narrow the key."
        )
    return msg


def _is_challenge(resp: requests.Response) -> bool:
    """
    This function tells whether an answer is a bot challenge.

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
    This function checks the language of the texts asked for.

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


def _count(value: int | None, name: str) -> str | None:
    """
    This function checks an observation count.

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


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class Bundesbank(BaseClient):
    """
    This class is the client for the Deutsche Bundesbank's SDMX web service.

    One instance lists dataflows, describes their dimensions and codes, builds
    series keys and pulls data into typed DataFrames. Network access and
    retries are handled internally; every call goes to the service and no
    answer is stored on disk. No API key is needed.

    The Bundesbank publishes no request limit; the client keeps to
    :data:`RATE_LIMIT`, one request every two seconds.

    The session (closed by :meth:`close` or a ``with`` block when the client
    created it), the User-Agent, the timeout, the throttle and the retries
    come from :class:`wrapkit.client.BaseClient`.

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

    distribution = "bundesbank-client"
    project_url = "https://github.com/hmorao95/bundesbank-client"
    default_base_url = BASE_URL
    default_timeout = 120.0
    rate_limit = RATE_LIMIT
    throttle_key = _THROTTLE_KEY
    retry_policy = _RETRY_POLICY
    logger = _log
    error_class = BundesbankError
    # A caller's session keeps a User-Agent of its own (force_user_agent
    # stays False); the client's is sent otherwise.

    def __init__(
        self,
        timeout: float = 120.0,
        requests_per_second: float | None = None,
        max_retries: int = 2,
        lang: str = "en",
        session: requests.Session | None = None,
    ) -> None:
        """
        This method initialises the client; it performs no network access.

        Args:
            timeout (float): Per-request timeout in seconds.
            requests_per_second (float | None): Rate of network requests;
                ``None`` or ``0`` for :data:`RATE_LIMIT`. A faster rate raises
                :class:`RateLimitError` (from the throttle).
            max_retries (int): Retries for 5xx answers and transport errors.
            lang (str): ``en`` or ``de``.
            session (requests.Session | None): Optional pre-built HTTP session.
        """
        self.lang = _language(lang)
        super().__init__(
            timeout=timeout,
            requests_per_second=requests_per_second,
            max_retries=max_retries,
            session=session,
        )
        # Per-client, in-memory memos of the dataflow list and structure
        # messages (reference metadata); nothing is written to disk.
        self._flows: pd.DataFrame | None = None
        self._structures: dict[str, sdmx.Structure] = {}

    @override
    def _repr_fields(self) -> dict[str, object]:
        """
        This method shows the timeout and the language in ``repr``.

        Returns:
            dict[str, object]: ``timeout`` and ``lang``, so ``repr`` reads
            ``Bundesbank(timeout=..., lang=...)``.
        """
        return {**super()._repr_fields(), "lang": self.lang}

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #
    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method raises for a bot challenge or an HTTP error, except a 404.

        A 404 means that nothing matched; :meth:`_request` decides whether
        that is an error.

        Args:
            resp (requests.Response): The answer.
            label (str): The path requested.

        Raises:
            BotChallengeError: If the answer is a bot challenge.
            BundesbankError: If the service answers with an HTTP error other
                than 404.
        """
        if _is_challenge(resp):
            msg = (
                f"The Bundesbank answered {label} with a bot challenge (HTTP "
                f"{resp.status_code}). This client does not try to pass it; "
                "try later, or download the data from the time-series databases "
                "on the Bundesbank's website, https://www.bundesbank.de/."
            )
            raise BotChallengeError(msg)
        if resp.status_code >= 400 and resp.status_code != 404:  # ruff: ignore[magic-value-comparison] - HTTP error statuses
            raise BundesbankError(_error_message(resp, label))

    def _request(
        self,
        path: str,
        params: Sequence[tuple[str, str]] = (),
        *,
        accept: str | None = None,
        missing_ok: bool = False,
    ) -> str:
        """
        This method performs one GET below :data:`BASE_URL` and returns the body as text.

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
            BundesbankError: If the service answers with an HTTP error or a
                ZIP archive (a bot challenge raises
                :class:`BotChallengeError`, from :meth:`_check`).
        """
        resp = self._send(
            "GET",
            path,
            params=list(params),
            headers={"Accept": accept} if accept else None,
            label=path,
        )
        if resp.status_code == 404:  # ruff: ignore[magic-value-comparison] - HTTP 404
            if missing_ok:
                _log.debug("No match for %s: %s", path, _error_text(resp))
                return ""
            raise BundesbankError(_error_message(resp, path))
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
        This method lists the Bundesbank's dataflows.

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
        This method fetches (once per client) a dataflow's structure with its references.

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
        This method describes a dataflow's key: its dimensions in order.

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
        This method lists the codes of a dimension (or a coded attribute such as ``BBK_UNIT_MULT``).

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
        This method builds a series key for a dataflow from dimension values.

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
        This method resolves a key argument; a mapping needs the dataflow's structure.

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
        This method runs one data query and returns the typed long frame.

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
        # An end that cannot be sent is applied to the answer, and with it the
        # counts, which are of the observations between the bounds.
        cut = hi if hi and not _sends_end(text_key, alone=lo is None) else None
        params = [("lang", self.lang)]
        for name, value in (
            ("startPeriod", lo),
            ("endPeriod", None if cut else hi),
            ("firstNObservations", None if cut else firsts),
            ("lastNObservations", None if cut else lasts),
        ):
            if value is not None:
                params.append((name, value))
        body = self._request(
            f"data/{fid}/{text_key}", params, accept=_CSV, missing_ok=True
        )
        frame = _long(body)
        _log.info("%s/%s: fetched %d rows", fid, text_key, len(frame))
        return _until(frame, cut, first_n, last_n) if cut and len(frame) else frame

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
        This method fetches data of a dataflow into a DataFrame.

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
        with ``BBK_UNIT_MULT`` folded in: ``EUR millions``; the real-time
        dataflow calls them ``UNIT`` and ``UNIT_MULT``).

        A query that matches nothing (HTTP 404) returns an empty frame. Both
        period bounds are inclusive; a coarser label covers its whole period
        (``end="2024"`` includes 2024-12-31), whatever the series' frequency.
        The service fails when a quarterly or weekly query has both bounds,
        and goes past the end when the key leaves the frequency open. In
        these cases the end is not sent but applied to the answer, which
        keeps the periods that begin on or before it.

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
        This method fetches series by their Bundesbank ids.

        The Bundesbank quotes a series by its full id, the dataflow and the
        key: ``BBEX3.D.USD.EUR.BB.AC.000``. Each id is one request. The
        frames are those of :meth:`data`, except that ``key`` (and so each
        wide column) is the full id, and that the rows follow the order of
        the ids. Of the rows that several ids bring, those equal in every
        column are kept once, where they come first.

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
        if len(found) > 1:
            # Two ids can cover one series. Only rows that are equal in every
            # column, the full id among them, are repeats.
            repeated = pd.concat(found, keys=range(len(found))).duplicated()
            found = [f[~repeated.loc[n].to_numpy()] for n, f in enumerate(found)]
            found = [f for f in found if not f.empty]
        if tidy and found:
            # Each dataflow has its own dimensions: reshape them one by one.
            frame = pd.concat([_to_tidy(f) for f in found], ignore_index=True)
            return _to_polars(frame, _DIST) if as_polars else frame
        frame = pd.concat(found, ignore_index=True) if found else pd.DataFrame()
        return _shaped(frame, wide=wide, tidy=tidy, polars=as_polars)

    def availability(self, flow: str, key: KeySpec = None) -> pd.DataFrame:
        """
        This method lists the series a key matches, with their first and last periods.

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
                    "unit": _attr(last, _UNIT, _PLAIN_UNIT),
                    "unit_mult": _attr(last, _UNIT_MULT, _PLAIN_UNIT_MULT),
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
        This method runs :meth:`data` for a pandas result, ignoring ``as_polars``.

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
        This method fetches with :meth:`data` and writes the result.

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
        This method fetches with :meth:`data` and writes a CSV.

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
        This method fetches with :meth:`data` and writes an Excel workbook (sheet ``data``).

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
        This method fetches with :meth:`data` and writes a Parquet file.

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
        This method fetches with :meth:`data` and writes JSON records (ISO dates).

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
        This method fetches only the observations missing from an already-extracted set.

        The file-free building block behind :meth:`update_csv`: it fetches with
        :meth:`data` and returns the rows whose key (series key and date; in
        the tidy shape the dimensions and date) is not in ``existing``, plus,
        with ``include_revisions``, rows whose values have since changed. Pass
        ``start`` to limit the fetch; a series new to the extract then comes
        without its earlier rows.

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
            if not tidy:
                prefix = _key_prefix(prior, source, _flow_id(flow).upper())
                prior = _full_ids(prior, prefix)
                fresh[_KEY] = prefix + fresh[_KEY].astype(str)
        if not tidy and (left_out := _left_out(prior, fresh)):
            # An attribute that only one side has is missing on the other.
            fresh = _with_blank(fresh, left_out[0])
            prior = _with_blank(prior, left_out[1])
            keys, values = _key_value(fresh, tidy=tidy)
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
        This method updates a CSV incrementally with new and revised observations.

        On the first run the full extract is written. Later runs re-fetch a
        look-back window: from ``lookback_days`` (730 by default) before the
        earliest of the series' last stored dates. A series in the answer that
        the file does not hold, such as a newly published vintage of a
        real-time indicator or a code added to the key, is fetched whole,
        alone, in a further request (seldom more than one), and stored from
        the file's first date on; a warning in the log tells when it begins
        earlier. A series stored in the tidy shape without the unit that the
        service sends is fetched in the same way. The rows are upserted on
        the key (series key and date; in the tidy shape the dimensions and
        date): new rows are appended, changed values overwrite stale ones,
        and stored history is kept. An unchanged file is left untouched. An
        explicit ``start`` replaces the look-back and is kept for new series
        too; a warning in the log then names those it cuts. A new series
        without rows in the window is not noticed: after widening the key, run
        once with the file's first date as ``start``. The update is wrapkit's
        ``update_frame``: the file is sorted by the key from the first run on
        and has the same bytes on every run. Use the same key, filters,
        language and shape on every run: a stored file with other columns
        raises ``wrapkit.incremental.SchemaChangeError``. A long file saved
        with :meth:`series` can be updated too, and keeps the full ids in
        ``key``; rows that an earlier version stored a second time without the
        dataflow are joined with them. A file with several dataflows cannot be
        updated. The attribute
        columns the service leaves out when no fetched observation uses them
        (``obs_status``) do not count: those rows get a missing value.

        Args:
            path (str | Path): CSV to create or update in place.
            flow (str): The dataflow.
            key (KeySpec): The key.
            lookback_days (int): Days re-fetched before the earliest of the
                series' last stored dates.
            **kwargs (Any): Further :meth:`data` arguments (``start``,
                ``end``, ``tidy``, ...); not ``wide``.

        Returns:
            pd.DataFrame: The rows newly added or revised, without those that
            only got their unit; empty when the file was already up to date.
        """
        path = Path(path)
        tidy = bool(kwargs.get("tidy"))
        _no_wide(kwargs)
        options = dict(kwargs)
        chosen = options.get("start") is not None
        if not (path.exists() and path.stat().st_size > 0):
            fresh = self._fetch(flow, key, options)
            if fresh.empty:
                _log.info("Nothing to write to %s", path)
                return fresh
            return _apply_update(path, fresh, tidy=tidy)
        prior = _checked(_stored_rows(path), path, tidy=tidy)
        prefix = "" if tidy else _key_prefix(prior, path, _flow_id(flow).upper())
        if prefix:
            stored, prior = prior, _full_ids(prior, prefix)
            if prior is not stored:
                _log.warning(
                    "%s had keys with and without '%s'; all have it now, and of %d "
                    "rows stored twice the one fetched later is kept.",
                    path, prefix, len(stored) - len(prior),
                )  # fmt: skip
                _replace(path, prior)
            prior[_KEY] = prior[_KEY].str.removeprefix(prefix)
        if not chosen:
            options["start"] = _lookback_start(path, lookback_days, tidy=tidy)
        fresh = self._fetch(flow, key, options)
        fresh = self._completed(path, prior, flow, fresh, options, chosen=chosen)
        if prefix and not fresh.empty:
            fresh[_KEY] = prefix + fresh[_KEY].astype(str)
        changes = _apply_update(path, fresh, tidy=tidy)
        return _revised(changes, prior) if tidy else changes

    def _completed(
        self,
        path: Path,
        prior: pd.DataFrame,
        flow: str,
        fresh: pd.DataFrame,
        options: Mapping[str, Any],
        *,
        chosen: bool,
    ) -> pd.DataFrame:
        """
        This method replaces the rows of series that a window cuts by their rows from the file's first date on.

        They are asked for without a start, so that the log can tell when a
        new series begins before the file does.

        Args:
            path (Path): The stored CSV, for the log.
            prior (pd.DataFrame): Its rows, with keys as :meth:`data` writes
                them.
            flow (str): The dataflow.
            fresh (pd.DataFrame): The rows fetched for the window.
            options (Mapping[str, Any]): The :meth:`data` arguments they were
                fetched with.
            chosen (bool): Whether the caller chose the start. It is then
                kept, and a warning names the series it cuts.

        Returns:
            pd.DataFrame: The rows to store.
        """
        tidy = bool(options.get("tidy"))
        day, _ = _bounds(options.get("start"), None)
        series = _cut_short(prior, fresh, day, tidy=tidy)
        if not series:
            return fresh
        first = pd.to_datetime(prior[_DATE], format="ISO8601").min()
        if chosen:
            if not pd.Timestamp(day) > first:
                return fresh
            _log.warning(
                "Series new to %s, or without a unit there: %s. The start you "
                "gave leaves out their earlier rows; update once with start='%s' "
                "to store them.",
                path, _names(series), first.date(),
            )  # fmt: skip
            return fresh
        _log.info(
            "Series new to %s, or without a unit there: %s. Reading them whole",
            path, _names(series),
        )  # fmt: skip
        stored = set(_series(prior, tidy=tidy))
        answers = [
            self._fetch(flow, key, {**options, "start": None})
            for key in _series_keys(series, stored - set(series))
        ]
        answers = [f for f in answers if not f.empty]
        whole = pd.concat(answers, ignore_index=True) if answers else fresh.iloc[:0]
        names = _series(whole, tidy=tidy)
        if lost := sorted(set(series) - set(names)):
            _log.warning(
                "The Bundesbank sent no rows for %s; the next update of %s asks for "
                "them again.",
                _names(lost), path,
            )  # fmt: skip
        begin = min(first, pd.Timestamp(day))
        kept = names.isin(series) & ~(whole[_DATE] < begin)
        early = names.isin(set(series) - stored) & ~kept
        if early.any():
            _log.warning(
                "New to %s: %s. Their rows before %s are left out, because the file "
                "begins there; update once with start='%s' to store them.",
                path, _names(sorted(set(names[early]))), begin.date(),
                whole.loc[early, _DATE].min().date(),
            )  # fmt: skip
        rest = fresh[~_series(fresh, tidy=tidy).isin(series)]
        frames = [f for f in (rest, whole[kept]) if not f.empty]
        return pd.concat(frames, ignore_index=True) if frames else rest
