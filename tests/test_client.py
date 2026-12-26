"""This module tests bundesbank.client; the network is faked throughout."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the temporary output paths
from typing import Any, cast  # For loose bad counts and the session cast

import pandas as pd  # For the expected timestamp
import polars as pl  # For checking the polars results
import pytest  # For raises checks, fixtures and approx

from bundesbank import client as client_module  # For the base URL and CSV type
from bundesbank.client import Bundesbank  # For the client under test
from bundesbank.exceptions import (
    BotChallengeError,  # For the bot-challenge error
    BundesbankError,  # For the base error
    RateLimitError,  # For the rate-limit error
)
from fakes import (
    DAILY,  # For the daily key
    MONTHLY,  # For the monthly key
    FakeResponse,  # For queued fake answers
    FakeService,  # For the fake service
    RowService,  # For a service that applies the key
    fixture_text,  # For the error answer fixtures
    session_client,  # For a client on a fake session
)


def test_repr_and_language() -> None:
    """This function checks that repr shows the settings and only English or German is accepted."""
    assert repr(Bundesbank(lang="DE")) == "Bundesbank(timeout=120.0, lang='de')"
    with pytest.raises(ValueError, match="lang must be"):
        Bundesbank(lang="fr")


def test_faster_than_limit_refused() -> None:
    """This function checks that a rate faster than the limit is refused."""
    with pytest.raises(RateLimitError):
        Bundesbank(requests_per_second=5)


# --------------------------------------------------------------------------- #
# HTTP choke point
# --------------------------------------------------------------------------- #
def test_request_sends_accept_and_decodes() -> None:
    """This function checks that a request sends the Accept header and decodes the body."""
    bbk, session = session_client(FakeResponse(200, "﻿ok"))
    assert bbk._request("data/X/all", [("lang", "en")], accept="text/csv") == "ok"
    url, kwargs = session.calls[0]
    assert url == f"{client_module.BASE_URL}/data/X/all"
    assert kwargs["headers"] == {"User-Agent": bbk.user_agent, "Accept": "text/csv"}
    assert kwargs["params"] == [("lang", "en")]
    assert kwargs["timeout"] == pytest.approx(120.0)


def test_request_without_accept_header() -> None:
    """This function checks that a request without accept sends only the User-Agent."""
    bbk, session = session_client(FakeResponse(200, "<x/>"))
    bbk._request("metadata/dataflow/BBK")
    assert session.calls[0][1]["headers"] == {"User-Agent": bbk.user_agent}


def test_caller_session_keeps_its_user_agent() -> None:
    """This function checks that a caller's session with a User-Agent of its own keeps it."""
    assert not Bundesbank.force_user_agent
    bbk, session = session_client(FakeResponse(200, "ok"))
    session.headers["User-Agent"] = "someone-else/1.0"
    bbk._request("x", accept="text/csv")
    assert session.calls[0][1]["headers"] == {"Accept": "text/csv"}


def test_user_agent_names_the_package() -> None:
    """This function checks that the client's User-Agent names the distribution and the project."""
    assert Bundesbank().user_agent.startswith(
        "Mozilla/5.0 (compatible; bundesbank-client/"
    )
    assert "+https://github.com/hmorao95/bundesbank-client)" in Bundesbank().user_agent


def test_session_ownership(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that the client closes a session it created, never one passed in."""
    closed: list[str] = []
    bbk, session = session_client()
    monkeypatch.setattr(
        session, "close", lambda: closed.append("caller's"), raising=False
    )
    assert cast("object", bbk.session) is session
    with bbk:
        pass
    with Bundesbank() as own:
        monkeypatch.setattr(own.session, "close", lambda: closed.append("own"))
    assert closed == ["own"]


def test_request_logged_without_key(caplog: pytest.LogCaptureFixture) -> None:
    """This function checks that the request line names the method, the path and the parameters."""
    bbk, _ = session_client(FakeResponse(200, "ok"))
    with caplog.at_level("DEBUG", logger="bundesbank"):
        bbk._request("data/X/all", [("lang", "en")])
    assert "GET data/X/all lang=en" in caplog.text


def test_request_json_error_detail() -> None:
    """This function checks that a JSON error answer's detail reaches the message."""
    bbk, _ = session_client(FakeResponse(400, fixture_text("error_400.json")))
    with pytest.raises(BundesbankError, match=r"HTTP 400.*does not match frequency D"):
        bbk._request("data/BBEX3/D.USD.EUR.BB.AC.000")


def test_request_404_missing_ok_and_not() -> None:
    """This function checks that a 404 is empty with missing_ok and an error without it."""
    body = fixture_text("error_404.json")
    bbk, _ = session_client(FakeResponse(404, body), FakeResponse(404, body))
    assert not bbk._request("data/X/all", missing_ok=True)
    with pytest.raises(BundesbankError, match="no results matching"):
        bbk._request("metadata/dataflow/BBK/NOPE")


def test_request_plain_text_and_empty_errors() -> None:
    """This function checks that plain-text and empty error answers give readable messages."""
    bbk, _ = session_client(FakeResponse(500, "boom"), FakeResponse(500, "boom"))
    with pytest.raises(BundesbankError, match=r"HTTP 500.*boom"):
        bbk._request("data/X/all")
    bbk, _ = session_client(FakeResponse(502, b""), FakeResponse(502, b""))
    with pytest.raises(BundesbankError, match="Reason"):
        bbk._request("data/X/all")


def test_request_retries_server_errors() -> None:
    """This function checks that server errors are retried."""
    bbk, session = session_client(FakeResponse(503, "busy"), FakeResponse(200, "ok"))
    assert bbk._request("data/X/all") == "ok"
    assert len(session.calls) == 2


def test_request_413_hint() -> None:
    """This function checks that a 413 answer hints at a background query."""
    bbk, _ = session_client(FakeResponse(413, '{"title": "Too much"}'))
    with pytest.raises(BundesbankError, match="in the background"):
        bbk._request("data/X/all")


def test_request_zip_refused() -> None:
    """This function checks that a ZIP archive answer is refused."""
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
    """This function checks that a bot challenge raises BotChallengeError."""
    bbk, _ = session_client(resp, resp)
    with pytest.raises(BotChallengeError, match="does not try to pass it"):
        bbk._request("data/X/all")


def test_plain_403_is_not_a_challenge() -> None:
    """This function checks that a plain 403 is not taken for a bot challenge."""
    bbk, _ = session_client(FakeResponse(403, '{"title": "Forbidden"}'))
    with pytest.raises(BundesbankError, match="Forbidden") as info:
        bbk._request("data/X/all")
    assert not isinstance(info.value, BotChallengeError)


def test_requests_are_spaced(sleeps: list[float]) -> None:
    """This function checks that requests are spaced by the rate limit."""
    bbk, _ = session_client(FakeResponse(200, "a"), FakeResponse(200, "b"))
    bbk._request("x")
    bbk._request("y")
    assert sleeps
    assert sleeps[-1] == pytest.approx(2.0, abs=0.1)


# --------------------------------------------------------------------------- #
# Browsing
# --------------------------------------------------------------------------- #
def test_dataflows_listed_once(client: Bundesbank, service: FakeService) -> None:
    """This function checks that dataflows are fetched once and searched locally."""
    flows = client.dataflows()
    assert flows.columns.tolist() == ["flow", "name", "structure", "version"]
    assert flows["flow"].tolist() == ["BBEE1", "BBEX3", "BBK01", "BBSIS"]
    assert client.dataflows(search="EXCHANGE")["flow"].tolist() == ["BBEE1", "BBEX3"]
    assert client.dataflows(search="bbk_sis")["flow"].tolist() == ["BBSIS"]
    assert service.paths() == ["metadata/dataflow/BBK"]


def test_dimensions(client: Bundesbank, service: FakeService) -> None:
    """This function checks that dimensions list the key in order from one structure request."""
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
    """This function checks that an unknown dataflow is an error."""
    with pytest.raises(BundesbankError, match="no dataflow 'NOPE'"):
        client.dimensions("NOPE")


def test_codes(client: Bundesbank) -> None:
    """This function checks that codes are listed, searched and checked."""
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
    """This function checks that keys are built from dimension values and bad values are errors."""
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
    """This function checks that a long data query sends its periods and returns typed rows."""
    frame = client.data("BBEX3", DAILY, start="2026-12", end="2026")
    path, params, accept = service.calls[-1]
    assert path == f"data/BBEX3/{DAILY}"
    assert params == [
        ("lang", "en"),
        ("startPeriod", "2026-12-01"),
        ("endPeriod", "2026-12-31"),
    ]
    assert accept == client_module._CSV
    assert len(frame) == 6
    assert frame.columns[:3].tolist() == ["key", "bbk_std_freq", "bbk_std_currency"]
    assert service.paths() == [f"data/BBEX3/{DAILY}"]  # a key string needs no structure


def test_data_counts_and_language(service: FakeService) -> None:
    """This function checks that observation counts and the language reach the query."""
    Bundesbank(lang="de").data("BBEX3", DAILY, first_n=2, last_n=1)
    assert service.calls[-1][1] == [
        ("lang", "de"),
        ("firstNObservations", "2"),
        ("lastNObservations", "1"),
    ]


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "3"])
def test_data_bad_count(client: Bundesbank, bad: Any) -> None:
    """This function checks that a bad observation count is an error."""
    with pytest.raises(ValueError, match="positive whole number"):
        client.data("BBEX3", DAILY, last_n=bad)


def test_data_mapping_key(client: Bundesbank, service: FakeService) -> None:
    """This function checks that a mapping key fetches the same data as a key string."""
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
    """This function checks that the all key works and no match gives empty frames."""
    assert client.data("BBEX3").empty
    assert service.paths()[-1] == "data/BBEX3/all"
    assert client.data("BBEX3", "Q.USD.EUR.BB.AC.000", tidy=True).empty
    assert client.data("BBEX3", "Q.USD.EUR.BB.AC.000", wide=True).columns.tolist() == [
        "date"
    ]


@pytest.fixture
def quarters(monkeypatch: pytest.MonkeyPatch) -> RowService:
    """This function returns a service with quarterly, weekly and monthly series of 2019 and 2020."""
    rows = RowService("BBEE1", ["BBK_STD_FREQ", "BBK_STD_AREA"])
    labels = [f"{year}-Q{n}" for year in (2019, 2020) for n in range(1, 5)]
    rows.publish("Q.DE", labels)
    rows.publish("Q.FR", labels[2:])
    rows.publish("W.DE", [f"2020-W{n:02}" for n in range(1, 11)])
    rows.publish("M.DE", [f"2020-{n:02}" for n in range(1, 13)])
    monkeypatch.setattr(
        Bundesbank,
        "_request",
        lambda _self, path, params=(), **_: rows.request(path, params),
    )
    return rows


@pytest.mark.parametrize(
    ("key", "start", "end", "labels"),
    [
        ("Q.DE", "2019-Q4", "2020-Q2", ["2019-Q4", "2020-Q1", "2020-Q2"]),
        ("Q.DE", "2020", "2020-05", ["2020-Q1", "2020-Q2"]),
        ("W.DE", "2020-W02", "2020-W03", ["2020-W02", "2020-W03"]),
        ("Q+M.DE", "2020-10", "2020-11", ["2020-10", "2020-11", "2020-Q4"]),
        (".DE", "2020-11", "2020-11", ["2020-11"]),
        (".DE", None, "2019-Q2", ["2019-Q1", "2019-Q2"]),
    ],
)
def test_data_both_bounds_of_a_quarterly_series(
    quarters: RowService,
    key: str,
    start: str | None,
    end: str,
    labels: list[str],
) -> None:
    """This function checks that the end is applied to the answer when the service would not apply it."""
    frame = Bundesbank().data("BBEE1", key, start=start, end=end)
    assert frame["time_period"].tolist() == labels
    assert ("startPeriod" in quarters.calls[-1][1]) == (start is not None)
    assert "endPeriod" not in quarters.calls[-1][1]
    assert (
        Bundesbank()
        .data("BBEE1", "Q.DE", start="2017", end="2018")
        .equals(Bundesbank().data("BBEE1", "Q.XX"))
    )


@pytest.mark.parametrize(
    ("counts", "german", "french"),
    [
        ({"last_n": 2}, ["2020-Q1", "2020-Q2"], ["2020-Q1", "2020-Q2"]),
        ({"first_n": 1}, ["2019-Q2"], ["2019-Q3"]),
        ({"first_n": 1, "last_n": 1}, ["2019-Q2", "2020-Q2"], ["2019-Q3", "2020-Q2"]),
    ],
)
def test_data_both_bounds_with_counts(
    quarters: RowService, counts: dict[str, int], german: list[str], french: list[str]
) -> None:
    """This function checks that first_n and last_n count the observations between both bounds of each series."""
    frame = Bundesbank().data(
        "BBEE1", "Q.DE+FR", start="2019-Q2", end="2020-Q2",
        first_n=counts.get("first_n"), last_n=counts.get("last_n"),
    )  # fmt: skip
    found = frame.groupby("key")["time_period"].agg(list).to_dict()
    assert found == {"Q.DE": german, "Q.FR": french}
    assert set(quarters.calls[-1][1]) == {"lang", "startPeriod"}


def test_data_end_alone_is_sent(quarters: RowService) -> None:
    """This function checks that a quarterly query without a start leaves the end to the service."""
    Bundesbank().data("BBEE1", "Q.DE", end="2019", last_n=1)
    assert quarters.calls[-1][1] == {
        "lang": "en",
        "endPeriod": "2019-12-31",
        "lastNObservations": "1",
    }


@pytest.mark.parametrize("key", ["M.DE", "D+M.DE"])
def test_data_both_bounds_are_sent(quarters: RowService, key: str) -> None:
    """This function checks that a query for daily or monthly series sends both bounds."""
    Bundesbank().data("BBEE1", key, start="2020-02", end="2020-03", last_n=1)
    assert quarters.calls[-1][1] == {
        "lang": "en",
        "startPeriod": "2020-02-01",
        "endPeriod": "2020-03-31",
        "lastNObservations": "1",
    }


def test_data_bad_key(client: Bundesbank) -> None:
    """This function checks that a malformed key is an error."""
    with pytest.raises(ValueError, match="not a series key"):
        client.data("BBEX3", "D/USD")


def test_data_wide(client: Bundesbank) -> None:
    """This function checks that the wide shape has one column per series."""
    wide = client.data("BBEX3", MONTHLY, wide=True)
    assert wide.columns.tolist() == [
        "date",
        "M.JPY.EUR.BB.AC.A01",
        "M.USD.EUR.BB.AC.A01",
    ]
    assert wide.loc[1, "M.USD.EUR.BB.AC.A01"] == pytest.approx(1.12)


def test_data_tidy(client: Bundesbank) -> None:
    """This function checks that the tidy shape has the dimension, value and unit columns."""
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


def test_data_wide_and_tidy_refused(client: Bundesbank) -> None:
    """This function checks that asking for both wide and tidy is an error."""
    with pytest.raises(ValueError, match="Pick one"):
        client.data("BBEX3", DAILY, wide=True, tidy=True)
    with pytest.raises(ValueError, match="Pick one"):
        client.series("BBEX3.D.USD.EUR.BB.AC.000", wide=True, tidy=True)


def test_data_polars(client: Bundesbank) -> None:
    """This function checks that as_polars returns a polars frame."""
    frame = client.data("BBEX3", MONTHLY, tidy=True, as_polars=True)
    assert isinstance(frame, pl.DataFrame)
    assert frame.height == 6


def test_series_by_id(client: Bundesbank, service: FakeService) -> None:
    """This function checks that a series is fetched by its Bundesbank id."""
    frame = client.series(f"BBEX3.{DAILY}", start="2026-12-10")
    assert frame["key"].unique().tolist() == [
        "BBEX3.D.JPY.EUR.BB.AC.000",
        "BBEX3.D.USD.EUR.BB.AC.000",
    ]
    assert service.calls[-1][1][1] == ("startPeriod", "2026-12-10")


def test_series_several_ids(client: Bundesbank, service: FakeService) -> None:
    """This function checks that several series ids are fetched and combined in each shape."""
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


def test_series_ids_that_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that a series covered by two ids comes once, and that the ids keep their order."""
    rows = RowService("BBEX3", ["BBK_STD_FREQ", "BBK_STD_AREA"])
    for key in ("M.US", "M.JP"):
        rows.publish(key, ["2026-10", "2026-11"])
    monkeypatch.setattr(
        Bundesbank, "_request", lambda _self, path, params=(), **_: rows.request(path)
    )
    ids = ["BBEX3.M.US", "BBEX3.M.", "BBEX3.M.US"]
    long = Bundesbank().series(ids)
    assert list(zip(long["key"], long["time_period"], strict=True)) == [
        ("BBEX3.M.US", "2026-10"),
        ("BBEX3.M.US", "2026-11"),
        ("BBEX3.M.JP", "2026-10"),
        ("BBEX3.M.JP", "2026-11"),
    ]
    tidy = Bundesbank().series(ids, tidy=True)
    assert tidy["bbk_std_area"].tolist() == ["US", "US", "JP", "JP"]
    wide = Bundesbank().series(ids, wide=True)
    assert wide.columns.tolist() == ["date", "BBEX3.M.JP", "BBEX3.M.US"]


def test_series_drops_only_equal_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that series with equal values, and one observation with two values, keep all their rows."""
    answers = {
        "BBAA1": "BBK_STD_FREQ,TIME_PERIOD,OBS_VALUE\nX,M,2026-11,1.5\n",
        "BBAA2": "BBK_STD_FREQ,TIME_PERIOD,OBS_VALUE\nX,M,2026-11,1.5\n",
    }
    monkeypatch.setattr(
        Bundesbank,
        "_request",
        lambda _self, path, *_, **__: "DATAFLOW," + answers[path.split("/")[1]],
    )
    client = Bundesbank()
    # The tidy rows are equal, but they belong to series of two dataflows.
    assert len(client.series(["BBAA1.M", "BBAA2.M"], tidy=True)) == 2
    values = iter(["1.5", "1.6"])
    monkeypatch.setattr(
        Bundesbank,
        "_request",
        lambda *_, **__: "DATAFLOW," + answers["BBAA1"].replace("1.5", next(values)),
    )
    # The value was revised between the two requests: both rows are shown.
    assert client.series(["BBAA1.M", "BBAA1.M"])["obs_value"].tolist() == [1.5, 1.6]


def test_series_nothing(client: Bundesbank) -> None:
    """This function checks that no observations give an empty frame and no ids are an error."""
    assert client.series("BBEX3.Q.X.EUR.BB.AC.000").empty
    with pytest.raises(ValueError, match="at least one"):
        client.series([])


def test_availability(client: Bundesbank, service: FakeService) -> None:
    """This function checks that availability lists each series' first and last periods."""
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


def test_availability_of_the_real_time_dataflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that availability reads the unit from UNIT and UNIT_MULT as well."""
    text = fixture_text("firstlast_en.csv").replace("BBK_UNIT", "UNIT")
    monkeypatch.setattr(Bundesbank, "_request", lambda *_args, **_kwargs: text)
    avail = Bundesbank().availability("BBKRT", "M")
    assert avail["unit"].tolist() == ["JPY", "USD"]
    assert avail["unit_mult"].tolist() == ["0", "6"]


def test_availability_german_titles(service: FakeService) -> None:
    """This function checks that availability takes German titles when the language is German."""
    service.data["data/BBEX3/D.USD+JPY.EUR.BB.AC.000"] = "data_daily_de.csv"
    avail = Bundesbank(lang="de").availability("BBEX3", DAILY)
    assert avail["title"].iloc[0] == "Testkurs / 1 EUR = ... JPY"


def test_availability_empty(client: Bundesbank) -> None:
    """This function checks that an empty availability still has its columns."""
    avail = client.availability("BBEX3", "Q.X.EUR.BB.AC.000")
    assert avail.empty
    assert "last_value" in avail.columns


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
    """This function checks that each writer writes a non-empty file."""
    path = getattr(client, method)(
        tmp_path / f"fx{suffix}", "BBEX3", MONTHLY, tidy=True, as_polars=True
    )
    assert path.exists()
    assert path.stat().st_size > 0
