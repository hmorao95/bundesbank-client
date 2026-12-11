"""Tests for bundesbank.incremental, through the client and directly."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pandas as pd
import pytest

from bundesbank import incremental
from bundesbank.client import Bundesbank
from fakes import MONTHLY, FakeService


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
    assert incremental._lookback_start(path, 10, tidy=False) is None
    with pytest.raises(TypeError, match="whole number"):
        incremental._lookback_start(path, cast("int", 1.5), tidy=False)
    with pytest.raises(ValueError, match="zero or more"):
        incremental._lookback_start(path, -1, tidy=False)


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
