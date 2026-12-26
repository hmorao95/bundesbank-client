"""This module tests bundesbank.incremental, through the client and directly."""

from __future__ import annotations  # For postponed evaluation of annotations

import logging  # For the levels of the captured log
import os  # For the operating system and its folder
import subprocess  # ruff: ignore[suspicious-subprocess-import] - for reading a file's access rights
from pathlib import Path  # For the temporary CSV paths
from typing import Any, cast  # For loose options and a deliberately bad look-back

import pandas as pd  # For reading back the CSV
import pytest  # For raises checks
from wrapkit.incremental import SchemaChangeError  # For the column-change error

from bundesbank import incremental  # For the look-back helper
from bundesbank.client import Bundesbank  # For the client fixture's type
from fakes import (
    MONTHLY,  # For the monthly key
    FakeService,  # For the fake service
    RowService,  # For a service that applies the key and the bounds
)


def test_update_csv_long(
    client: Bundesbank, service: FakeService, tmp_path: Path
) -> None:
    """This function checks that update_csv creates a long CSV, then adds revisions with the look-back."""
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
    """This function checks that a tidy update_csv honours an explicit start."""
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
    """This function checks that an update with no observations writes no file."""
    path = tmp_path / "none.csv"
    assert client.update_csv(path, "BBEX3", "Q.X.EUR.BB.AC.000").empty
    assert not path.exists()


def test_update_csv_refetch_empty(
    client: Bundesbank, service: FakeService, tmp_path: Path
) -> None:
    """This function checks that an empty re-fetch returns no new rows."""
    path = tmp_path / "fx.csv"
    client.update_csv(path, "BBEX3", MONTHLY)
    del service.data[f"data/BBEX3/{MONTHLY}"]
    assert client.update_csv(path, "BBEX3", MONTHLY).empty


def test_update_csv_wrong_shape(client: Bundesbank, tmp_path: Path) -> None:
    """This function checks that update_csv refuses a stored CSV of another shape."""
    path = tmp_path / "fx.csv"
    client.update_csv(path, "BBEX3", MONTHLY, tidy=True)
    with pytest.raises(ValueError, match="long extract"):
        client.update_csv(path, "BBEX3", MONTHLY)
    with pytest.raises(ValueError, match="not wide"):
        client.update_csv(path, "BBEX3", MONTHLY, wide=True)


def test_update_csv_other_columns(client: Bundesbank, tmp_path: Path) -> None:
    """This function checks that a stored CSV with other columns raises and is left as it is."""
    path = tmp_path / "fx.csv"
    client.update_csv(path, "BBEX3", MONTHLY)
    stored = pd.read_csv(path)
    stored["note"] = "x"
    stored.to_csv(path, index=False)
    written = path.read_bytes()
    with pytest.raises(SchemaChangeError, match="note"):
        client.update_csv(path, "BBEX3", MONTHLY)
    assert path.read_bytes() == written


# A long monthly answer without the attribute columns, and one row of it.
_HEAD = (
    "DATAFLOW,BBK_STD_FREQ,BBK_STD_CURRENCY,TIME_PERIOD,OBS_VALUE,TIME_FORMAT,"
    "BBK_UNIT,BBK_TITLE_ENG"
)
_ROW = "BBK:BBEX3(1.0),M,USD,{period},{value},P1M,USD,Test rate"


def _answer(
    monkeypatch: pytest.MonkeyPatch, *rows: tuple[str, str, str], head: str = _HEAD
) -> None:
    """
    This function sets the service's next answer, with OBS_STATUS only when a row has one.

    Args:
        monkeypatch (pytest.MonkeyPatch): Replaces the client's request.
        *rows (tuple[str, str, str]): Period, value and status of each row.
        head (str): The header without ``OBS_STATUS``.
    """
    flagged = any(status for _, _, status in rows)
    lines = [head + ",OBS_STATUS" * flagged]
    lines += [
        _ROW.format(period=period, value=value) + f",{status}" * flagged
        for period, value, status in rows
    ]
    text = "\n".join(lines) + "\n"
    monkeypatch.setattr(Bundesbank, "_request", lambda *_args, **_kwargs: text)


def _stored(path: Path) -> list[tuple[str, ...]]:
    """This function reads period, value and status of a stored extract as text."""
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    columns = ["time_period", "obs_value", "obs_status"]
    return list(frame[columns].itertuples(index=False, name=None))


def test_update_csv_window_without_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """This function checks that a window without flags updates a file that has some, and keeps them."""
    path = tmp_path / "fx.csv"
    client = Bundesbank()
    _answer(monkeypatch, ("2020-01", ".", "K"), ("2026-10", "1.1", ""))
    client.update_csv(path, "BBEX3", "M.USD")
    _answer(monkeypatch, ("2026-10", "1.1", ""), ("2026-11", "1.2", ""))
    delta = client.update_csv(path, "BBEX3", "M.USD")
    assert delta["time_period"].tolist() == ["2026-11"]
    assert _stored(path) == [
        ("2020-01", "", "K"),
        ("2026-10", "1.1", ""),
        ("2026-11", "1.2", ""),
    ]
    written = path.read_bytes()
    assert client.update_csv(path, "BBEX3", "M.USD").empty
    assert path.read_bytes() == written


def test_update_csv_window_with_first_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """This function checks that the first flag adds a column to a file without one."""
    path = tmp_path / "fx.csv"
    client = Bundesbank()
    _answer(monkeypatch, ("2020-01", "1.0", ""), ("2026-10", "1.1", ""))
    client.update_csv(path, "BBEX3", "M.USD")
    prior = pd.read_csv(path)
    _answer(monkeypatch, ("2026-10", "1.1", "P"), ("2026-11", ".", "K"))
    new = client.new_observations(prior, "BBEX3", "M.USD")
    delta = client.update_csv(path, "BBEX3", "M.USD")
    assert new["time_period"].tolist() == ["2026-10", "2026-11"]
    assert delta["time_period"].tolist() == ["2026-10", "2026-11"]
    assert _stored(path) == [
        ("2020-01", "1.0", ""),
        ("2026-10", "1.1", "P"),
        ("2026-11", "", "K"),
    ]


def test_update_csv_withdrawn_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """This function checks that a flag the source withdrew is a revision, though its column is gone."""
    path = tmp_path / "fx.csv"
    client = Bundesbank()
    _answer(monkeypatch, ("2020-01", ".", "K"), ("2026-10", "1.1", "P"))
    client.update_csv(path, "BBEX3", "M.USD")
    _answer(monkeypatch, ("2026-10", "1.1", ""))
    new = client.new_observations(path, "BBEX3", "M.USD")
    assert new["time_period"].tolist() == ["2026-10"]
    assert len(client.update_csv(path, "BBEX3", "M.USD")) == 1
    assert _stored(path) == [("2020-01", "", "K"), ("2026-10", "1.1", "")]


@pytest.mark.parametrize(
    ("old", "new"),
    [("BBK_TITLE_ENG", "BBK_TITLE"), ("BBK_STD_CURRENCY", "BBK_STD_AREA")],
)
def test_update_csv_changed_query(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, old: str, new: str
) -> None:
    """This function checks that another language or dimension still raises and keeps the file."""
    path = tmp_path / "fx.csv"
    client = Bundesbank()
    _answer(monkeypatch, ("2026-10", "1.1", "P"))
    client.update_csv(path, "BBEX3", "M.USD")
    written = path.read_bytes()
    _answer(monkeypatch, ("2026-10", "1.1", ""), head=_HEAD.replace(old, new))
    with pytest.raises(SchemaChangeError, match=new.lower()):
        client.update_csv(path, "BBEX3", "M.USD")
    assert path.read_bytes() == written


# The real-time dataflow has one series per publication date (year, month, day).
_VINTAGES = [
    "BBK_STD_FREQ", "BBK_RTD_REL_YEAR", "BBK_RTD_REL_MONTH", "BBK_RTD_REL_DAY",
]  # fmt: skip


def _use(monkeypatch: pytest.MonkeyPatch, service: RowService) -> RowService:
    """This function puts a row service under every client."""
    monkeypatch.setattr(
        Bundesbank,
        "_request",
        lambda _self, path, params=(), **_: service.request(path, params),
    )
    return service


def _months(first: str, last: str) -> pd.PeriodIndex:
    """This function lists the monthly labels from one month to another."""
    return pd.period_range(first, last, freq="M")


@pytest.fixture
def vintages(monkeypatch: pytest.MonkeyPatch) -> RowService:
    """This function returns a real-time service with two vintages of an indicator from 1970 on."""
    service = _use(monkeypatch, RowService("BBKRT", _VINTAGES))
    service.publish("M.2005.11.24", _months("1970-01", "2005-10"))
    service.publish("M.2026.11.30", _months("1970-01", "2026-10"))
    return service


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_stores_a_new_vintage_whole(
    vintages: RowService,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    *,
    tidy: bool,
) -> None:
    """This function checks that a vintage new to the file is fetched whole, and alone."""
    path, client = tmp_path / "prices.csv", Bundesbank()
    client.update_csv(path, "BBKRT", "M", tidy=tidy)
    vintages.publish("M.2026.12.23", _months("1970-01", "2026-11"))
    with caplog.at_level(logging.INFO, logger="bundesbank"):
        delta = client.update_csv(path, "BBKRT", "M", tidy=tidy)
    assert len(delta) == 683
    assert vintages.calls[1:] == [
        ("M", {"lang": "en", "startPeriod": "2003-10-02"}),
        ("M.2026.12.23", {"lang": "en"}),
    ]
    assert "M.2026.12.23" in caplog.text
    whole = tmp_path / "whole.csv"
    client.update_csv(whole, "BBKRT", "M", tidy=tidy)
    assert path.read_bytes() == whole.read_bytes()
    vintages.calls.clear()
    assert client.update_csv(path, "BBKRT", "M", tidy=tidy).empty
    assert len(vintages.calls) == 1  # nothing new, one request as before


def test_update_csv_leaves_complete_vintages_alone(
    vintages: RowService, tmp_path: Path
) -> None:
    """This function checks that the second request names several new vintages and none that is stored."""
    path, client = tmp_path / "prices.csv", Bundesbank()
    vintages.publish("M.2025.12.22", _months("1970-01", "2025-11"))
    client.update_csv(path, "BBKRT", "M")
    for day in ("2025.10.20", "2026.10.20", "2026.12.22", "2026.12.23"):
        vintages.publish(f"M.{day}", _months("1970-01", "2025-09"))
    client.update_csv(path, "BBKRT", "M")
    # 2025+2026.10+12.20+22 would name 2025-12-22, which the file holds.
    assert [asked for asked, _ in vintages.calls[2:]] == [
        "M.2025+2026.10.20",
        "M.2026.12.22+23",
    ]
    counts = pd.read_csv(path, dtype=str).groupby("key")["date"].agg(["min", "count"])
    assert counts["min"].unique().tolist() == ["1970-01-01"]
    assert counts.loc["M.2026.12.23", "count"] == 669


@pytest.mark.parametrize(
    ("first", "begins"), [("2010", "2010-01-01"), ("2026", "2024-10-01")]
)
def test_update_csv_new_series_from_the_file_start(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    first: str,
    begins: str,
) -> None:
    """This function checks that a currency added to the key gets the file's period, not only two years."""
    service = _use(monkeypatch, RowService("BBEX3", ["BBK_STD_FREQ", "BBK_STD_AREA"]))
    service.publish("M.US", _months("1999-01", "2026-10"))
    service.publish("M.IS", _months("1998-02", "2026-10"))
    path, client = tmp_path / "fx.csv", Bundesbank()
    client.update_csv(path, "BBEX3", "M.US", start=first)
    client.update_csv(path, "BBEX3", "M.US+IS")
    stored = pd.read_csv(path, dtype=str)
    # The window begins before a file of 2026: it is the first date then.
    assert stored.groupby("key")["date"].min().to_dict() == {
        "M.IS": begins,
        "M.US": begins,
    }
    # The rows that the file's first date cuts are named, with the way out.
    assert f"New to {path}: M.IS." in caplog.text
    assert "start='1998-02-01'" in caplog.text
    client.update_csv(path, "BBEX3", "M.US+IS", start="1998-02-01")
    whole = tmp_path / "whole.csv"
    client.update_csv(whole, "BBEX3", "M.US+IS")
    assert path.read_bytes() == whole.read_bytes()


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_start_that_cuts_a_new_series(
    vintages: RowService,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    *,
    tidy: bool,
) -> None:
    """This function checks that a start of the caller's own is kept, and that a warning tells how to complete the file."""
    path, client = tmp_path / "prices.csv", Bundesbank()
    client.update_csv(path, "BBKRT", "M", tidy=tidy)
    vintages.publish("M.2026.12.23", _months("1970-01", "2026-11"))
    delta = client.update_csv(path, "BBKRT", "M", tidy=tidy, start="2020")
    assert len(delta) == 83
    assert len(vintages.calls) == 2
    assert "M.2026.12.23" in caplog.text
    assert "start='1970-01-01'" in caplog.text
    # The way out that the warning names, also for files that 0.3.0 cut short.
    caplog.clear()
    assert len(client.update_csv(path, "BBKRT", "M", tidy=tidy, start="1970")) == 600
    assert not caplog.text


def test_update_csv_without_an_answer_for_a_new_series(
    vintages: RowService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that a new series is left for the next run when its history does not arrive."""
    path, client = tmp_path / "prices.csv", Bundesbank()
    client.update_csv(path, "BBKRT", "M")
    vintages.publish("M.2026.12.23", _months("1970-01", "2026-11"))
    fetch = Bundesbank._fetch_long

    def lose_one(self: Bundesbank, flow: str, key: Any, *args: Any, **kw: Any) -> Any:
        """This function answers nothing for the new vintage alone."""
        frame = fetch(self, flow, key, *args, **kw)
        return frame.iloc[:0] if key == "M.2026.12.23" else frame

    with monkeypatch.context() as patch:
        patch.setattr(Bundesbank, "_fetch_long", lose_one)
        assert client.update_csv(path, "BBKRT", "M").empty
    assert "M.2026.12.23" in caplog.text
    assert len(client.update_csv(path, "BBKRT", "M")) == 683


# pandas 2.2 warns when wrapkit joins the stored unit column, which is empty.
@pytest.mark.filterwarnings(
    "ignore:The behavior of DataFrame concatenation:FutureWarning"
)
def test_update_csv_adds_the_unit_to_a_stored_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that a tidy real-time file without units gets them in its own rows, whole series at a time."""
    names = ("UNIT", "UNIT_MULT")
    service = _use(monkeypatch, RowService("BBKRT", _VINTAGES, names))
    service.publish("M.2005.11.24", _months("1970-01", "2005-10"), unit="2000=100")
    service.publish("M.2026.11.30", _months("1970-01", "2026-10"), unit="2021=100")
    path, client = tmp_path / "prices.csv", Bundesbank()
    client.update_csv(path, "BBKRT", "M", tidy=True)
    # A file as 0.3.0 wrote it: the same rows, no unit.
    old = pd.read_csv(path, dtype=str).assign(unit=None)
    old.to_csv(path, index=False)
    assert client.update_csv(path, "BBKRT", "M", tidy=True, start="2020").empty
    assert "start='1970-01-01'" in caplog.text  # its other rows still lack it
    service.publish("M.2026.11.30", ["2010-06"], "1.6", "2021=100")
    # Only the row with another value is a revision.
    delta = client.update_csv(path, "BBKRT", "M", tidy=True)
    assert delta[["value", "unit"]].to_numpy().tolist() == [[1.6, "2021=100"]]
    whole = tmp_path / "whole.csv"
    client.update_csv(whole, "BBKRT", "M", tidy=True)
    assert path.read_bytes() == whole.read_bytes()
    assert [asked for asked, _ in service.calls[2:4]] == [
        "M",
        "M.2005+2026.11.24+30",
    ]
    assert client.update_csv(path, "BBKRT", "M", tidy=True).empty
    assert len(service.calls) == 6


@pytest.fixture
def rates(monkeypatch: pytest.MonkeyPatch) -> RowService:
    """This function returns an exchange-rate service with two monthly currencies."""
    service = _use(monkeypatch, RowService("BBEX3", ["BBK_STD_FREQ", "BBK_STD_AREA"]))
    service.publish("M.US", _months("2020-01", "2026-10"))
    service.publish("M.JP", _months("2020-01", "2026-10"))
    return service


def _saved(path: Path, *ids: str) -> pd.DataFrame:
    """This function saves series fetched by their Bundesbank ids and returns the rows."""
    frame = Bundesbank().series(ids)
    frame.to_csv(path, index=False)
    return frame


def test_update_csv_of_a_file_saved_with_series(
    rates: RowService, tmp_path: Path
) -> None:
    """This function checks that a file with full series ids is updated in that spelling, without a second set of rows."""
    path, client = tmp_path / "fx.csv", Bundesbank()
    saved = _saved(path, "BBEX3.M.US")
    assert client.new_observations(path, "bbex3", "M.US").empty
    assert client.update_csv(path, "bbex3", "M.US").empty
    rates.publish("M.US", ["2026-11"])
    new = client.new_observations(saved, "BBEX3", "M.US")
    delta = client.update_csv(path, "BBEX3", "M.US+JP")
    assert new["key"].tolist() == ["BBEX3.M.US"]
    assert delta["key"].value_counts().to_dict() == {"BBEX3.M.JP": 82, "BBEX3.M.US": 1}
    assert rates.calls[-1] == ("M.JP", {"lang": "en"})
    whole = tmp_path / "whole.csv"
    _saved(whole, "BBEX3.M.JP", "BBEX3.M.US")
    assert path.read_bytes() == whole.read_bytes().replace(b"\r\n", b"\n")


def test_update_csv_of_a_file_that_holds_rows_twice(
    rates: RowService, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that a file with both spellings is repaired, and that the row fetched later is kept."""
    path, client = tmp_path / "fx.csv", Bundesbank()
    full = _saved(path, "BBEX3.M.US")
    # What an update by 0.3.0 left: the last two years again under the short
    # key, with a new month and a revised one.
    rates.publish("M.US", ["2026-11"])
    rates.publish("M.US", ["2026-09"], "1.6")
    both = pd.concat([full, client.data("BBEX3", "M.US", start="2024-10")])
    both.to_csv(path, index=False)
    assert client.new_observations(both, "BBEX3", "M.US").empty
    rates.publish("M.US", ["2026-12"])
    delta = client.update_csv(path, "BBEX3", "M.US")
    assert delta["time_period"].tolist() == ["2026-12"]
    assert f"{path} had keys with and without 'BBEX3.'" in caplog.text
    assert "of 25 rows stored twice" in caplog.text
    whole = tmp_path / "whole.csv"
    _saved(whole, "BBEX3.M.US")
    assert path.read_bytes() == whole.read_bytes().replace(b"\r\n", b"\n")
    caplog.clear()
    assert client.update_csv(path, "BBEX3", "M.US").empty
    assert not caplog.text


def test_update_csv_of_a_file_with_a_series_under_the_short_key(
    rates: RowService, tmp_path: Path
) -> None:
    """This function checks that a series stored under the short key only gets its full id, and no second set of rows."""
    path, client = tmp_path / "fx.csv", Bundesbank()
    pd.concat([client.series("BBEX3.M.US"), client.data("BBEX3", "M.JP")]).to_csv(
        path, index=False
    )
    assert client.update_csv(path, "BBEX3", "M.US+JP").empty
    whole = tmp_path / "whole.csv"
    _saved(whole, "BBEX3.M.JP", "BBEX3.M.US")
    assert path.read_bytes() == whole.read_bytes().replace(b"\r\n", b"\n")


def _rights(path: Path) -> list[bytes]:
    """This function lists who may do what with a file on Windows, as ``icacls`` shows it."""
    icacls = Path(os.environ["SYSTEMROOT"], "System32", "icacls.exe")
    # Run in the file's folder, so that the output starts with the bare name.
    shown = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - a fixed system program
        [icacls, path.name], cwd=path.parent, capture_output=True, check=True
    )
    lines = shown.stdout.removeprefix(path.name.encode()).splitlines()
    return [line.strip() for line in lines if b":(" in line]


@pytest.mark.skipif(os.name != "nt", reason="Windows access rights")
def test_repaired_file_has_the_rights_of_its_folder(tmp_path: Path) -> None:
    """This function checks that whoever may read the folder may read a file written over another."""
    icacls = Path(os.environ["SYSTEMROOT"], "System32", "icacls.exe")
    # pytest's folders are private: let the group Users (S-1-5-32-545) read this one.
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - a fixed system program
        [icacls, tmp_path, "/grant", "*S-1-5-32-545:(OI)(CI)R"],
        capture_output=True,
        check=True,
    )
    path, direct = tmp_path / "fx.csv", tmp_path / "direct.csv"
    for file in (path, direct):
        file.write_bytes(b"x")
    incremental._replace(path, pd.DataFrame({"key": ["M"]}))
    assert path.read_bytes() == b"key\nM\n"
    assert _rights(path) == _rights(direct)
    assert len(_rights(direct)) > 1


def test_repair_where_no_folder_may_be_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that a folder that refuses new entries is an error at once, and the file stays."""
    path, tried = tmp_path / "fx.csv", []
    path.write_bytes(b"earlier")

    def refuse(folder: object, *_: object, **__: object) -> None:
        """This function refuses a new folder, as a system does without the right to add one."""
        tried.append(folder)
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr("os.mkdir", refuse)
    with pytest.raises(PermissionError, match="Access is denied"):
        incremental._replace(path, pd.DataFrame({"key": ["M"]}))
    assert len(tried) == 1
    assert path.read_bytes() == b"earlier"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(os.name == "nt", reason="Windows files have no such mode")
def test_repaired_file_keeps_its_mode(tmp_path: Path) -> None:
    """This function checks that a file written over another has its mode."""
    path = tmp_path / "fx.csv"
    path.write_bytes(b"earlier")
    path.chmod(0o640)
    incremental._replace(path, pd.DataFrame({"key": ["M"]}))
    assert path.read_bytes() == b"key\nM\n"
    assert path.stat().st_mode & 0o777 == 0o640


def test_repair_through_a_link(tmp_path: Path) -> None:
    """This function checks that a link stays a link, and that its file gets the new rows."""
    held, link = tmp_path / "held" / "stored.csv", tmp_path / "fx.csv"
    held.parent.mkdir()
    held.write_bytes(b"earlier")
    try:
        link.symlink_to(held)
    except OSError:  # Windows allows links only with a special right.
        pytest.skip("symbolic links are not allowed here")
    incremental._replace(link, pd.DataFrame({"key": ["M"]}))
    assert link.is_symlink()
    assert held.read_bytes() == b"key\nM\n"
    assert sorted(tmp_path.iterdir()) == [link, held.parent]
    assert list(held.parent.iterdir()) == [held]


def test_repair_of_a_read_only_file(
    rates: RowService, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that a read-only file is refused under its own name before any request, and stays."""
    path, client = tmp_path / "fx.csv", Bundesbank()
    both = [client.series("BBEX3.M.US"), client.data("BBEX3", "M.US")]
    pd.concat(both).to_csv(path, index=False)
    before, asked = path.read_bytes(), len(rates.calls)
    path.chmod(0o444)
    try:
        with pytest.raises(PermissionError) as error:
            client.update_csv(path, "BBEX3", "M.US")
    finally:
        path.chmod(0o644)
    assert error.value.filename == str(path)
    assert len(rates.calls) == asked
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]
    assert not caplog.text


def test_update_csv_of_a_file_with_another_dataflow(
    rates: RowService, tmp_path: Path
) -> None:
    """This function checks that a file with the full ids of another dataflow is refused before any request."""
    path, client = tmp_path / "fx.csv", Bundesbank()
    _saved(path, "BBEX3.M.US")
    written, asked = path.read_bytes(), len(rates.calls)
    with pytest.raises(ValueError, match="holds series of BBEX3, saved with series"):
        client.update_csv(path, "BBXX9", "M.US")
    assert path.read_bytes() == written
    assert len(rates.calls) == asked


def test_names_of_many_series() -> None:
    """This function checks that a log line names five series and counts the others."""
    assert incremental._names(list("abcdefg")) == "a, b, c, d, e and 2 more"


def test_lookback_validation(tmp_path: Path) -> None:
    """This function checks that the look-back is validated and missing dates give no start."""
    path = tmp_path / "x.csv"
    path.write_text("key,date,obs_value\nA,,1\n", encoding="utf-8")
    assert incremental._lookback_start(path, 10, tidy=False) is None
    with pytest.raises(TypeError, match="whole number"):
        incremental._lookback_start(path, cast("int", 1.5), tidy=False)
    with pytest.raises(ValueError, match="zero or more"):
        incremental._lookback_start(path, -1, tidy=False)


def test_new_observations(client: Bundesbank, service: FakeService) -> None:
    """This function checks that new_observations returns the new and revised rows of an extract."""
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
    """This function checks that a missing file makes every observation new."""
    new = client.new_observations(tmp_path / "none.csv", "BBEX3", MONTHLY, tidy=True)
    assert len(new) == 6
