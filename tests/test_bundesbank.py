"""Tests for the bundesbank package; the network is faked throughout."""

from __future__ import annotations

import datetime as dt
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs python -m bundesbank --help
import sys
import tomllib
from pathlib import Path
from typing import Any, cast

import fire
import pandas as pd
import polars as pl
import pytest
import requests

import bundesbank
from bundesbank import __main__ as entry
from bundesbank import core
from bundesbank.core import (
    RATE_LIMIT,
    BotChallengeError,
    Bundesbank,
    BundesbankError,
    RateLimitError,
)

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).parent.parent

DAILY = "D.USD+JPY.EUR.BB.AC.000"
MONTHLY = "M.USD+JPY.EUR.BB.AC.A01"


def fixture_text(name: str) -> str:
    """Read a fixture as the client does (UTF-8, BOM dropped)."""
    return (FIXTURES / name).read_bytes().decode("utf-8-sig")


class FakeService:
    """Routes the client's requests to fixtures and records them."""

    def __init__(self) -> None:
        """Start with no calls recorded."""
        self.calls: list[tuple[str, list[tuple[str, str]], str | None]] = []
        self.data: dict[str, str] = {
            f"data/BBEX3/{DAILY}": "data_daily_de.csv",
            f"data/BBEX3/{MONTHLY}": "data_monthly_en.csv",
            "data/BBEX3/M..EUR.BB.AC.A01": "firstlast_en.csv",
        }

    def request(
        self,
        path: str,
        params: Any = (),
        *,
        accept: str | None = None,
        missing_ok: bool = False,
    ) -> str:
        """Answer one request from the fixtures."""
        self.calls.append((path, list(params), accept))
        if path == "metadata/dataflow/BBK":
            return fixture_text("dataflows.xml")
        if path == "metadata/datastructure/BBK/BBK_ERX":
            return fixture_text("structure_erx.xml")
        if path in self.data:
            return fixture_text(self.data[path])
        if missing_ok:
            return ""
        msg = f"Bundesbank API error (HTTP 404) for {path}"
        raise BundesbankError(msg)

    def paths(self) -> list[str]:
        """Return the paths requested so far."""
        return [c[0] for c in self.calls]


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    """Service."""
    fake = FakeService()
    monkeypatch.setattr(
        Bundesbank,
        "_request",
        lambda self, path, params=(), **kw: fake.request(path, params, **kw),
    )
    return fake


@pytest.fixture
def client(service: FakeService) -> Bundesbank:
    """Client."""
    return Bundesbank()


class FakeResponse:
    """A requests.Response stand-in."""

    def __init__(
        self,
        status: int = 200,
        body: bytes | str = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        """Start with no calls recorded."""
        self.status_code = status
        self.content = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = headers or {}
        self.reason = "Reason"


class FakeSession:
    """A requests.Session stand-in that answers from a queue."""

    def __init__(self, *responses: FakeResponse) -> None:
        """Start with no calls recorded."""
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        """Answer the next queued response."""
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def session_client(*responses: FakeResponse) -> tuple[Bundesbank, FakeSession]:
    """Session client."""
    session = FakeSession(*responses)
    return Bundesbank(session=cast("requests.Session", session), max_retries=1), session


# --------------------------------------------------------------------------- #
# Package metadata
# --------------------------------------------------------------------------- #
def test_versions_agree() -> None:
    """Check versions agree."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert bundesbank.__version__ == version
    assert f'version: "{version}"' in citation
    assert f"(v{version})" in readme


def test_exports() -> None:
    """Check exports."""
    assert set(bundesbank.__all__) >= {"Bundesbank", "BundesbankError", "main"}
    assert RATE_LIMIT.per_minute == 30
    assert "no published limit" in RATE_LIMIT.source


def test_repr_and_language() -> None:
    """Check repr and language."""
    assert repr(Bundesbank(lang="DE")) == "Bundesbank(timeout=120.0, lang='de')"
    with pytest.raises(ValueError, match="lang must be"):
        Bundesbank(lang="fr")


def test_faster_than_limit_refused() -> None:
    """Check faster than limit refused."""
    with pytest.raises(RateLimitError):
        Bundesbank(requests_per_second=5)


# --------------------------------------------------------------------------- #
# Periods, ids and CSV
# --------------------------------------------------------------------------- #
def test_parse_period() -> None:
    """Check parse period."""
    assert bundesbank.parse_period("2024-Q2") == pd.Timestamp("2024-04-01")
    with pytest.raises(ValueError, match="Cannot parse"):
        bundesbank.parse_period("June")


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2024", "2024", ("2024-01-01", "2024-12-31")),
        ("2024-Q2", "2024-06", ("2024-04-01", "2024-06-30")),
        ("2024-02-03", None, ("2024-02-03", None)),
        (None, "2024-W01", (None, "2024-01-07")),
        (dt.date(2024, 5, 1), dt.datetime(2024, 5, 2, 9), ("2024-05-01", "2024-05-02")),  # ruff: ignore[call-datetime-without-tzinfo] - a naive datetime is the input under test
        (None, None, (None, None)),
    ],
)
def test_bounds_are_days(start: Any, end: Any, expected: tuple[Any, Any]) -> None:
    """Check bounds are days."""
    assert core._bounds(start, end) == expected


def test_bounds_errors() -> None:
    """Check bounds errors."""
    with pytest.raises(ValueError, match="after"):
        core._bounds("2025", "2024")
    with pytest.raises(ValueError, match="not a period"):
        core._bounds("soon", None)


def test_split_series_id() -> None:
    """Check split series id."""
    assert bundesbank.split_series_id(" BBEX3.D.USD.EUR.BB.AC.000 ") == (
        "BBEX3",
        "D.USD.EUR.BB.AC.000",
    )
    for bad in ("BBEX3", "BBEX3/D.USD", ".D.USD"):
        with pytest.raises(ValueError, match="not a Bundesbank series id"):
            bundesbank.split_series_id(bad)


def test_flow_id() -> None:
    """Check flow id."""
    assert core._flow_id("BBK,BBEX3,1.0") == "BBEX3"
    with pytest.raises(ValueError, match="agency BBK"):
        core._flow_id("ECB,EXR")
    with pytest.raises(ValueError, match="not a dataflow"):
        core._flow_id("a b/c")


def test_comma_csv_semicolons_bom_and_blank_lines() -> None:
    """Check comma csv semicolons bom and blank lines."""
    raw = (FIXTURES / "data_daily_de.csv").read_bytes().decode("utf-8")
    assert raw.startswith("﻿DATAFLOW;")
    text = core._comma_csv(raw)
    lines = text.splitlines()
    assert lines[0].startswith("DATAFLOW,BBK_STD_FREQ,")
    assert len(lines) == 7  # header and six rows, no blank lines
    assert lines[1].endswith(
        ",Testquelle; Bundesbank."
    )  # the quoted ";" stays in its field
    assert not core._comma_csv("\ufeff\r\n")


def test_long_frame_from_german_answer() -> None:
    """Check long frame from german answer."""
    frame = core._long(fixture_text("data_daily_de.csv"))
    assert frame["key"].unique().tolist() == [
        "D.JPY.EUR.BB.AC.000",
        "D.USD.EUR.BB.AC.000",
    ]
    assert frame["obs_value"].dtype == "float64"
    assert frame.loc[0, "bbk_comm_src"] == "Testquelle; Bundesbank."
    assert frame["date"].iloc[-1] == pd.Timestamp("2026-12-11")


def test_long_frame_rejects_other_text() -> None:
    """Check long frame rejects other text."""
    with pytest.raises(BundesbankError, match="not SDMX-CSV"):
        core._long("a,b\n1,2\n")
    assert core._long("").empty


# --------------------------------------------------------------------------- #
# HTTP choke point
# --------------------------------------------------------------------------- #
def test_request_sends_accept_and_decodes() -> None:
    """Check request sends accept and decodes."""
    bbk, session = session_client(FakeResponse(200, "﻿ok"))
    assert bbk._request("data/X/all", [("lang", "en")], accept="text/csv") == "ok"
    url, kwargs = session.calls[0]
    assert url == f"{core.BASE_URL}/data/X/all"
    assert kwargs["headers"] == {"Accept": "text/csv"}
    assert kwargs["params"] == [("lang", "en")]


def test_request_without_accept_header() -> None:
    """Check request without accept header."""
    bbk, session = session_client(FakeResponse(200, "<x/>"))
    bbk._request("metadata/dataflow/BBK")
    assert session.calls[0][1]["headers"] is None


def test_request_json_error_detail() -> None:
    """Check request json error detail."""
    bbk, _ = session_client(FakeResponse(400, fixture_text("error_400.json")))
    with pytest.raises(BundesbankError, match=r"HTTP 400.*does not match frequency D"):
        bbk._request("data/BBEX3/D.USD.EUR.BB.AC.000")


def test_request_404_missing_ok_and_not() -> None:
    """Check request 404 missing ok and not."""
    body = fixture_text("error_404.json")
    bbk, _ = session_client(FakeResponse(404, body), FakeResponse(404, body))
    assert not bbk._request("data/X/all", missing_ok=True)
    with pytest.raises(BundesbankError, match="no results matching"):
        bbk._request("metadata/dataflow/BBK/NOPE")


def test_request_plain_text_and_empty_errors() -> None:
    """Check request plain text and empty errors."""
    bbk, _ = session_client(FakeResponse(500, "boom"), FakeResponse(500, "boom"))
    with pytest.raises(BundesbankError, match=r"HTTP 500.*boom"):
        bbk._request("data/X/all")
    bbk, _ = session_client(FakeResponse(502, b""), FakeResponse(502, b""))
    with pytest.raises(BundesbankError, match="Reason"):
        bbk._request("data/X/all")


def test_request_retries_server_errors() -> None:
    """Check request retries server errors."""
    bbk, session = session_client(FakeResponse(503, "busy"), FakeResponse(200, "ok"))
    assert bbk._request("data/X/all") == "ok"
    assert len(session.calls) == 2


def test_request_413_hint() -> None:
    """Check request 413 hint."""
    bbk, _ = session_client(FakeResponse(413, '{"title": "Too much"}'))
    with pytest.raises(BundesbankError, match="in the background"):
        bbk._request("data/X/all")


def test_request_zip_refused() -> None:
    """Check request zip refused."""
    bbk, _ = session_client(FakeResponse(200, b"PK\x03\x04rest"))
    with pytest.raises(BundesbankError, match="ZIP archive"):
        bbk._request("data/X/all")


@pytest.mark.parametrize(
    "resp",
    [
        FakeResponse(200, "ok", {"cf-mitigated": "challenge"}),
        FakeResponse(403, "<html><div class='captcha'></div></html>"),
        FakeResponse(503, "<title>Just a moment...</title>"),
    ],
)
def test_bot_challenge(resp: FakeResponse) -> None:
    """Check bot challenge."""
    bbk, _ = session_client(resp, resp)
    with pytest.raises(BotChallengeError, match="does not try to pass it"):
        bbk._request("data/X/all")


def test_plain_403_is_not_a_challenge() -> None:
    """Check plain 403 is not a challenge."""
    bbk, _ = session_client(FakeResponse(403, '{"title": "Forbidden"}'))
    with pytest.raises(BundesbankError, match="Forbidden") as info:
        bbk._request("data/X/all")
    assert not isinstance(info.value, BotChallengeError)


def test_requests_are_spaced(sleeps: list[float]) -> None:
    """Check requests are spaced."""
    bbk, _ = session_client(FakeResponse(200, "a"), FakeResponse(200, "b"))
    bbk._request("x")
    bbk._request("y")
    assert sleeps
    assert sleeps[-1] == pytest.approx(2.0, abs=0.1)


# --------------------------------------------------------------------------- #
# Browsing
# --------------------------------------------------------------------------- #
def test_dataflows_listed_once(client: Bundesbank, service: FakeService) -> None:
    """Check dataflows listed once."""
    flows = client.dataflows()
    assert flows.columns.tolist() == ["flow", "name", "structure", "version"]
    assert flows["flow"].tolist() == ["BBEE1", "BBEX3", "BBK01", "BBSIS"]
    assert client.dataflows(search="EXCHANGE")["flow"].tolist() == ["BBEE1", "BBEX3"]
    assert client.dataflows(search="bbk_sis")["flow"].tolist() == ["BBSIS"]
    assert service.paths() == ["metadata/dataflow/BBK"]


def test_dimensions(client: Bundesbank, service: FakeService) -> None:
    """Check dimensions."""
    dims = client.dimensions("bbex3")
    assert dims["dimension"].tolist()[:2] == ["BBK_STD_FREQ", "BBK_STD_CURRENCY"]
    assert dims["name"].iloc[0] == "Frequency (BBk)"
    assert dims["codes"].tolist() == [4, 3, 3, 1, 1, 2]
    client.dimensions("BBK,BBEX3")
    assert service.paths() == [
        "metadata/dataflow/BBK",
        "metadata/datastructure/BBK/BBK_ERX",
    ]
    assert service.calls[1][1] == [("references", "all")]


def test_unknown_dataflow(client: Bundesbank) -> None:
    """Check unknown dataflow."""
    with pytest.raises(BundesbankError, match="no dataflow 'NOPE'"):
        client.dimensions("NOPE")


def test_codes(client: Bundesbank) -> None:
    """Check codes."""
    assert client.codes("BBEX3", "bbk_std_currency")["code"].tolist() == [
        "EUR",
        "JPY",
        "USD",
    ]
    assert client.codes("BBEX3", "BBK_STD_CURRENCY", search="dollar")[
        "code"
    ].tolist() == ["USD"]
    assert client.codes("BBEX3", "bbk_unit_mult")["code"].tolist() == ["0", "3", "6"]
    with pytest.raises(ValueError, match="free text"):
        client.codes("BBEX3", "BBK_UNIT")
    with pytest.raises(ValueError, match="has no dimension"):
        client.codes("BBEX3", "REF_AREA")


def test_build_key(client: Bundesbank) -> None:
    """Check build key."""
    key = client.build_key(
        "BBEX3", {"bbk_std_freq": "D", "BBK_STD_CURRENCY": ["USD", "JPY"]}
    )
    assert key == "D.USD+JPY...."
    assert client.build_key("BBEX3") == "....."
    with pytest.raises(ValueError, match="Did you mean 'USD'"):
        client.build_key("BBEX3", {"BBK_STD_CURRENCY": "usd"})
    with pytest.raises(ValueError, match="is not a code"):
        client.build_key("BBEX3", {"BBK_STD_CURRENCY": "XXX"})
    with pytest.raises(ValueError, match="Unknown dimension"):
        client.build_key("BBEX3", {"FREQ": "D"})


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #
def test_data_long(client: Bundesbank, service: FakeService) -> None:
    """Check data long."""
    frame = client.data("BBEX3", DAILY, start="2026-12", end="2026")
    path, params, accept = service.calls[-1]
    assert path == f"data/BBEX3/{DAILY}"
    assert params == [
        ("lang", "en"),
        ("startPeriod", "2026-12-01"),
        ("endPeriod", "2026-12-31"),
    ]
    assert accept == core._CSV
    assert len(frame) == 6
    assert frame.columns[:3].tolist() == ["key", "bbk_std_freq", "bbk_std_currency"]
    assert service.paths() == [f"data/BBEX3/{DAILY}"]  # a key string needs no structure


def test_data_counts_and_language(service: FakeService) -> None:
    """Check data counts and language."""
    Bundesbank(lang="de").data("BBEX3", DAILY, first_n=2, last_n=1)
    assert service.calls[-1][1] == [
        ("lang", "de"),
        ("firstNObservations", "2"),
        ("lastNObservations", "1"),
    ]


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "3"])
def test_data_bad_count(client: Bundesbank, bad: Any) -> None:
    """Check data bad count."""
    with pytest.raises(ValueError, match="positive whole number"):
        client.data("BBEX3", DAILY, last_n=bad)


def test_data_mapping_key(client: Bundesbank, service: FakeService) -> None:
    """Check data mapping key."""
    frame = client.data(
        "BBEX3",
        {
            "BBK_STD_FREQ": "M",
            "BBK_STD_CURRENCY": "USD+JPY",
            "BBK_ERX_PARTNER_CURRENCY": "EUR",
            "BBK_ERX_SERIES_TYPE": "BB",
            "BBK_ERX_RATE_TYPE": "AC",
            "BBK_ERX_SUFFIX": "A01",
        },
    )
    assert service.paths()[-1] == f"data/BBEX3/{MONTHLY}"
    assert frame["obs_value"].isna().sum() == 1  # an empty OBS_VALUE


def test_data_all_and_no_match(client: Bundesbank, service: FakeService) -> None:
    """Check data all and no match."""
    assert client.data("BBEX3").empty
    assert service.paths()[-1] == "data/BBEX3/all"
    assert client.data("BBEX3", "Q.USD.EUR.BB.AC.000", tidy=True).empty
    assert client.data("BBEX3", "Q.USD.EUR.BB.AC.000", wide=True).columns.tolist() == [
        "date"
    ]


def test_data_bad_key(client: Bundesbank) -> None:
    """Check data bad key."""
    with pytest.raises(ValueError, match="not a series key"):
        client.data("BBEX3", "D/USD")


def test_data_wide(client: Bundesbank) -> None:
    """Check data wide."""
    wide = client.data("BBEX3", MONTHLY, wide=True)
    assert wide.columns.tolist() == [
        "date",
        "M.JPY.EUR.BB.AC.A01",
        "M.USD.EUR.BB.AC.A01",
    ]
    assert wide.loc[1, "M.USD.EUR.BB.AC.A01"] == pytest.approx(1.12)


def test_data_tidy(client: Bundesbank) -> None:
    """Check data tidy."""
    tidy = client.data("BBEX3", MONTHLY, tidy=True)
    assert tidy.columns.tolist() == [
        "date",
        "bbk_std_freq",
        "bbk_std_currency",
        "bbk_erx_partner_currency",
        "bbk_erx_series_type",
        "bbk_erx_rate_type",
        "bbk_erx_suffix",
        "value",
        "unit",
    ]
    assert tidy["unit"].tolist()[:1] == ["JPY"]
    assert str(tidy["value"].dtype) == "float64"


def test_tidy_unit_multiplier() -> None:
    """Check tidy unit multiplier."""
    long = core._long(fixture_text("firstlast_en.csv"))
    tidy = core._to_tidy(long)
    assert tidy["unit"].tolist() == ["JPY", "JPY", "USD", "USD millions"]


def test_tidy_keeps_existing_unit_mult() -> None:
    """Check tidy keeps existing unit mult."""
    long = core._long(fixture_text("firstlast_en.csv")).assign(unit_mult="3")
    assert core._to_tidy(long)["unit"].tolist()[0] == "JPY thousands"


def test_data_wide_and_tidy_refused(client: Bundesbank) -> None:
    """Check data wide and tidy refused."""
    with pytest.raises(ValueError, match="Pick one"):
        client.data("BBEX3", DAILY, wide=True, tidy=True)
    with pytest.raises(ValueError, match="Pick one"):
        client.series("BBEX3.D.USD.EUR.BB.AC.000", wide=True, tidy=True)


def test_data_polars(client: Bundesbank) -> None:
    """Check data polars."""
    frame = client.data("BBEX3", MONTHLY, tidy=True, as_polars=True)
    assert isinstance(frame, pl.DataFrame)
    assert frame.height == 6


def test_series_by_id(client: Bundesbank, service: FakeService) -> None:
    """Check series by id."""
    frame = client.series(f"BBEX3.{DAILY}", start="2026-12-10")
    assert frame["key"].unique().tolist() == [
        "BBEX3.D.JPY.EUR.BB.AC.000",
        "BBEX3.D.USD.EUR.BB.AC.000",
    ]
    assert service.calls[-1][1][1] == ("startPeriod", "2026-12-10")


def test_series_several_ids(client: Bundesbank, service: FakeService) -> None:
    """Check series several ids."""
    wide = client.series(
        [f"bbex3.{DAILY}", f"BBEX3.{MONTHLY}", "BBEX3.Q.X.EUR.BB.AC.000"], wide=True
    )
    assert len(service.calls) == 3
    assert "BBEX3.M.USD.EUR.BB.AC.A01" in wide.columns
    assert "BBEX3.D.USD.EUR.BB.AC.000" in wide.columns
    tidy = client.series([f"BBEX3.{DAILY}", f"BBEX3.{MONTHLY}"], tidy=True)
    assert len(tidy) == 12
    assert tidy.columns.tolist()[-2:] == ["value", "unit"]
    polars = client.series([f"BBEX3.{DAILY}"], tidy=True, as_polars=True)
    assert isinstance(polars, pl.DataFrame)


def test_series_nothing(client: Bundesbank) -> None:
    """Check series nothing."""
    assert client.series("BBEX3.Q.X.EUR.BB.AC.000").empty
    with pytest.raises(ValueError, match="at least one"):
        client.series([])


def test_availability(client: Bundesbank, service: FakeService) -> None:
    """Check availability."""
    avail = client.availability("BBEX3", "M..EUR.BB.AC.A01")
    assert service.calls[-1][1] == [
        ("lang", "en"),
        ("firstNObservations", "1"),
        ("lastNObservations", "1"),
    ]
    assert avail["key"].tolist() == ["M.JPY.EUR.BB.AC.A01", "M.USD.EUR.BB.AC.A01"]
    row = avail.iloc[1]
    assert row["title"] == "Test rate / EUR 1 = USD ... / end of month"
    assert row["unit"] == "USD"
    assert row["unit_mult"] == "6"
    assert (row["first_period"], row["last_period"]) == ("1999-01", "2026-11")
    assert row["last_date"] == pd.Timestamp("2026-11-01")
    assert row["last_value"] == pytest.approx(1.17)


def test_availability_german_titles(service: FakeService) -> None:
    """Check availability german titles."""
    service.data["data/BBEX3/D.USD+JPY.EUR.BB.AC.000"] = "data_daily_de.csv"
    avail = Bundesbank(lang="de").availability("BBEX3", DAILY)
    assert avail["title"].iloc[0] == "Testkurs / 1 EUR = ... JPY"


def test_availability_empty(client: Bundesbank) -> None:
    """Check availability empty."""
    avail = client.availability("BBEX3", "Q.X.EUR.BB.AC.000")
    assert avail.empty
    assert "last_value" in avail.columns


def test_attr_missing() -> None:
    """Check attr missing."""
    assert core._attr(pd.Series({"a": float("nan")}), "a", "b") is None


# --------------------------------------------------------------------------- #
# Export and incremental update
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("to_csv", ".csv"),
        ("to_excel", ".xlsx"),
        ("to_parquet", ".parquet"),
        ("to_json", ".json"),
    ],
)
def test_writers(client: Bundesbank, tmp_path: Path, method: str, suffix: str) -> None:
    """Check writers."""
    path = getattr(client, method)(
        tmp_path / f"fx{suffix}", "BBEX3", MONTHLY, tidy=True, as_polars=True
    )
    assert path.exists()
    assert path.stat().st_size > 0


def test_update_csv_long(
    client: Bundesbank, service: FakeService, tmp_path: Path
) -> None:
    """Check update csv long."""
    path = tmp_path / "fx.csv"
    first = client.update_csv(path, "BBEX3", MONTHLY)
    assert len(first) == 6
    assert client.update_csv(path, "BBEX3", MONTHLY).empty  # unchanged
    assert ("startPeriod", "2024-08-01") in service.calls[-1][1]
    service.data[f"data/BBEX3/{MONTHLY}"] = "data_monthly_revised_en.csv"
    delta = client.update_csv(path, "BBEX3", MONTHLY)
    assert sorted(delta["time_period"].tolist()) == ["2026-07", "2026-09", "2026-09"]
    stored = pd.read_csv(path)
    assert len(stored) == 8


def test_update_csv_tidy_and_start(
    client: Bundesbank, service: FakeService, tmp_path: Path
) -> None:
    """Check update csv tidy and start."""
    path = tmp_path / "fx.csv"
    client.update_csv(path, "BBEX3", MONTHLY, tidy=True)
    service.data[f"data/BBEX3/{MONTHLY}"] = "data_monthly_revised_en.csv"
    delta = client.update_csv(
        path, "BBEX3", MONTHLY, tidy=True, start="2026-07", lookback_days=0
    )
    assert ("startPeriod", "2026-07-01") in service.calls[-1][1]
    assert len(delta) == 3
    assert pd.read_csv(path).columns.tolist()[-2:] == ["value", "unit"]


def test_update_csv_nothing(client: Bundesbank, tmp_path: Path) -> None:
    """Check update csv nothing."""
    path = tmp_path / "none.csv"
    assert client.update_csv(path, "BBEX3", "Q.X.EUR.BB.AC.000").empty
    assert not path.exists()


def test_update_csv_refetch_empty(
    client: Bundesbank, service: FakeService, tmp_path: Path
) -> None:
    """Check update csv refetch empty."""
    path = tmp_path / "fx.csv"
    client.update_csv(path, "BBEX3", MONTHLY)
    del service.data[f"data/BBEX3/{MONTHLY}"]
    assert client.update_csv(path, "BBEX3", MONTHLY).empty


def test_update_csv_wrong_shape(client: Bundesbank, tmp_path: Path) -> None:
    """Check update csv wrong shape."""
    path = tmp_path / "fx.csv"
    client.update_csv(path, "BBEX3", MONTHLY, tidy=True)
    with pytest.raises(ValueError, match="long extract"):
        client.update_csv(path, "BBEX3", MONTHLY)
    with pytest.raises(ValueError, match="not wide"):
        client.update_csv(path, "BBEX3", MONTHLY, wide=True)


def test_lookback_validation(tmp_path: Path) -> None:
    """Check lookback validation."""
    path = tmp_path / "x.csv"
    path.write_text("key,date,obs_value\nA,,1\n", encoding="utf-8")
    assert core._lookback_start(path, 10, tidy=False) is None
    with pytest.raises(TypeError, match="whole number"):
        core._lookback_start(path, cast("int", 1.5), tidy=False)
    with pytest.raises(ValueError, match="zero or more"):
        core._lookback_start(path, -1, tidy=False)


def test_new_observations(client: Bundesbank, service: FakeService) -> None:
    """Check new observations."""
    prior = client.data("BBEX3", MONTHLY)
    service.data[f"data/BBEX3/{MONTHLY}"] = "data_monthly_revised_en.csv"
    new = client.new_observations(prior, "BBEX3", MONTHLY)
    assert len(new) == 3
    only_new = client.new_observations(prior, "BBEX3", MONTHLY, include_revisions=False)
    assert sorted(only_new["time_period"]) == ["2026-09", "2026-09"]
    tidy_prior = client.data("BBEX3", MONTHLY, tidy=True)
    with pytest.raises(ValueError, match="long extract"):
        client.new_observations(tidy_prior, "BBEX3", MONTHLY)
    assert client.new_observations(prior, "BBEX3", "Q.X.EUR.BB.AC.000").empty


def test_new_observations_from_missing_file(client: Bundesbank, tmp_path: Path) -> None:
    """Check new observations from missing file."""
    new = client.new_observations(tmp_path / "none.csv", "BBEX3", MONTHLY, tidy=True)
    assert len(new) == 6


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def run_cli(args: list[str]) -> str:
    """Run cli."""
    result = fire.Fire(core._Cli, command=args)
    return str(result)


def test_cli_browse(service: FakeService) -> None:
    """Check cli browse."""
    assert "BBEX3" in run_cli(["dataflows", "--search", "exchange"])
    assert "BBK_STD_FREQ" in run_cli(["dimensions", "BBEX3"])
    assert "US dollar" in run_cli(["codes", "BBEX3", "BBK_STD_CURRENCY"])
    assert (
        run_cli(
            ["build-key", "BBEX3", "--dims", "BBK_STD_FREQ=D;;BBK_STD_CURRENCY=USD+JPY"]
        )
        == "D.USD+JPY...."
    )
    assert "1999-01" in run_cli(["availability", "BBEX3", "M..EUR.BB.AC.A01"])
    assert "No observations." in run_cli(
        ["availability", "BBEX3", "--dims", "BBK_STD_FREQ=Q"]
    )


def test_cli_data_and_series(service: FakeService, tmp_path: Path) -> None:
    """Check cli data and series."""
    text = run_cli(["data", "BBEX3", MONTHLY, "--start", "2026-06"])
    assert "obs_value" in text
    assert "bbk_title_eng" not in text  # only the main columns are printed
    assert "date" in run_cli(["data", "BBEX3", MONTHLY, "--wide"])
    assert "bbk_std_currency" in run_cli(
        ["series", f"BBEX3.{DAILY},BBEX3.{MONTHLY}", "--tidy"]
    )
    out = tmp_path / "fx.parquet"
    assert "Wrote 6 rows" in run_cli(["series", f"BBEX3.{DAILY}", "--out", str(out)])
    assert out.exists()
    assert "No observations." in run_cli(["data", "BBEX3", "Q.X.EUR.BB.AC.000"])


def test_cli_update_and_lang(service: FakeService, tmp_path: Path) -> None:
    """Check cli update and lang."""
    path = tmp_path / "fx.csv"
    text = run_cli(
        [
            "update-csv",
            str(path),
            "BBEX3",
            "--dims",
            "BBK_STD_FREQ=M;BBK_STD_CURRENCY=USD+JPY;BBK_ERX_PARTNER_CURRENCY=EUR;BBK_ERX_SERIES_TYPE=BB;BBK_ERX_RATE_TYPE=AC;BBK_ERX_SUFFIX=A01",
            "--tidy",
        ]
    )
    assert text.startswith("Wrote 6 new/revised rows")
    run_cli(["data", "BBEX3", DAILY, "--lang", "de"])
    assert service.calls[-1][1][0] == ("lang", "de")


def test_cli_bad_dims(service: FakeService) -> None:
    """Check cli bad dims."""
    with pytest.raises(ValueError, match="DIMENSION=CODE"):
        run_cli(["build-key", "BBEX3", "--dims", "BBK_STD_FREQ"])


def test_main_error_exit(
    service: FakeService, capsys: pytest.CaptureFixture[str]
) -> None:
    """Check main error exit."""
    with pytest.raises(SystemExit) as info:
        core.main(["data", "BBEX3", "D/USD"])
    assert info.value.code == 1
    assert "Error: " in capsys.readouterr().err


def test_main_returns_none(
    service: FakeService, capsys: pytest.CaptureFixture[str]
) -> None:
    """Check main returns none."""
    assert core.main(["build-key", "BBEX3"]) is None  # type: ignore[func-returns-value]
    assert "....." in capsys.readouterr().out


def test_entry_point(
    service: FakeService,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Check entry point."""
    monkeypatch.setattr(
        sys, "argv", ["bundesbank", "build-key", "BBEX3", "--dims", "BBK_STD_FREQ=D"]
    )
    assert entry.cli() is None  # type: ignore[func-returns-value]
    assert "D....." in capsys.readouterr().out


def test_utf8_pipes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check utf8 pipes."""

    class Stream:
        def __init__(self) -> None:
            """Start with no calls recorded."""
            self.encoding = "cp1252"

        @staticmethod
        def isatty() -> bool:
            """Pretend to be a pipe."""
            return False

        def reconfigure(self, encoding: str) -> None:
            """Take the new encoding."""
            self.encoding = encoding

    piped = Stream()
    monkeypatch.setattr("bundesbank.__main__.io.TextIOWrapper", Stream)
    monkeypatch.setattr(sys, "__stdout__", piped)
    monkeypatch.setattr(sys, "__stderr__", None)
    entry._utf8_pipes()
    assert piped.encoding == "utf-8"


def test_python_dash_m_help() -> None:
    """Check python dash m help."""
    result = subprocess.run(
        [sys.executable, "-m", "bundesbank", "--help"],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PAGER": "cat",
            "PYTHONPATH": str(ROOT / "src"),
            "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", ""),
        },
        timeout=120,
    )
    assert result.returncode == 0
    assert "--lang" in result.stdout + result.stderr


# --------------------------------------------------------------------------- #
# Live
# --------------------------------------------------------------------------- #
@pytest.mark.live
def test_live_smoke() -> None:
    """Two requests to the real service, two seconds apart."""
    bbk = Bundesbank()
    daily = bbk.series("BBEX3.D.USD.EUR.BB.AC.000", last_n=3)
    assert len(daily) == 3
    assert daily["bbk_unit"].iloc[0] == "USD"
    monthly = bbk.data("BBEX3", MONTHLY, start="2024", end="2024", tidy=True)
    assert len(monthly) == 24
    assert set(monthly["unit"]) == {"USD", "JPY"}
