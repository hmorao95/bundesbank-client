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
