"""This module tests bundesbank.incremental, through the client and directly."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the temporary CSV paths
from typing import cast  # For a deliberately bad look-back

import pandas as pd  # For reading back the CSV
import pytest  # For raises checks
from wrapkit.incremental import SchemaChangeError  # For the column-change error

from bundesbank import incremental  # For the look-back helper
from bundesbank.client import Bundesbank  # For the client fixture's type
from fakes import (
    MONTHLY,  # For the monthly key
    FakeService,  # For the fake service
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
