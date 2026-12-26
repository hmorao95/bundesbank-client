"""This module tests bundesbank.cli; the network is faked throughout."""

from __future__ import annotations  # For postponed evaluation of annotations

import sys  # For faking the arguments and streams
from pathlib import Path  # For the temporary output paths

import fire  # For running the CLI class through Fire
import pandas as pd  # For the days published and for reading a CSV
import pytest  # For raises checks and fixtures

from bundesbank import cli  # For the CLI module under test
from bundesbank.client import Bundesbank  # For patching the client's request
from fakes import (
    DAILY,  # For the daily key
    MONTHLY,  # For the monthly key
    FakeService,  # For the fake service
    RowService,  # For a service that applies the key and the bounds
)


def run_cli(args: list[str]) -> str:
    """This function runs the CLI class through Fire and returns the result as text."""
    result = fire.Fire(cli._Cli, command=args)
    return str(result)


def test_cli_browse(service: FakeService) -> None:
    """This function checks that the browsing commands list dataflows, dimensions, codes, keys and availability."""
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
    """This function checks that the data and series commands print or write their results."""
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


def test_cli_prints_the_real_time_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that a printed long frame shows the unit of the real-time dataflow."""
    rows = RowService("BBKRT", ["BBK_STD_FREQ"], ("UNIT", "UNIT_MULT"))
    rows.publish("M", ["2026-10"], unit="2021=100")
    monkeypatch.setattr(
        Bundesbank,
        "_request",
        lambda _self, path, params=(), **_: rows.request(path, params),
    )
    text = run_cli(["data", "BBKRT", "M"])
    assert "unit unit_mult" in text
    assert "2021=100" in text


def test_cli_update_and_lang(service: FakeService, tmp_path: Path) -> None:
    """This function checks that update-csv writes new rows and that --lang reaches the query."""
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


def test_cli_series_then_update(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """This function checks that a file saved by the series command is kept current by update-csv."""
    rows = RowService("BBEX3", ["BBK_STD_FREQ", "BBK_STD_AREA"])
    rows.publish("D.US", pd.period_range("2023-01-02", "2026-12-15", freq="D"))
    monkeypatch.setattr(
        Bundesbank,
        "_request",
        lambda _self, path, params=(), **_: rows.request(path, params),
    )
    path = tmp_path / "usd.csv"
    run_cli(["series", "BBEX3.D.US", "--out", str(path)])
    rows.publish("D.US", ["2026-12-16"])
    text = run_cli(["update-csv", str(path), "BBEX3", "D.US"])
    assert text.startswith("Wrote 1 new/revised rows")
    stored = pd.read_csv(path)
    assert stored["key"].unique().tolist() == ["BBEX3.D.US"]
    assert stored["date"].is_unique


def test_cli_bad_dims(service: FakeService) -> None:
    """This function checks that a --dims entry without a code is an error."""
    with pytest.raises(ValueError, match="DIMENSION=CODE"):
        run_cli(["build-key", "BBEX3", "--dims", "BBK_STD_FREQ"])


@pytest.mark.parametrize("second", ["BBK_STD_CURRENCY", " bbk_std_currency "])
def test_cli_dimension_given_twice(service: FakeService, second: str) -> None:
    """This function checks that a dimension named twice in --dims is an error that shows the form for several codes."""
    dims = f"BBK_STD_CURRENCY=USD;{second}=JPY"
    with pytest.raises(ValueError, match=r"twice.*BBK_STD_CURRENCY=USD\+JPY"):
        run_cli(["build-key", "BBEX3", "--dims", dims])
    assert not service.calls


def test_main_error_exit(
    service: FakeService, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that main prints an expected error and exits 1."""
    with pytest.raises(SystemExit) as info:
        cli.main(["data", "BBEX3", "D/USD"])
    assert info.value.code == 1
    assert "Error: " in capsys.readouterr().err


def test_main_returns_none(
    service: FakeService, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that main returns None after printing the result."""
    assert cli.main(["build-key", "BBEX3"]) is None  # type: ignore[func-returns-value]
    assert "....." in capsys.readouterr().out


def test_entry_point(
    service: FakeService,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """This function checks that the console-script entry point reads sys.argv and returns None."""
    monkeypatch.setattr(
        sys, "argv", ["bundesbank", "build-key", "BBEX3", "--dims", "BBK_STD_FREQ=D"]
    )
    assert cli.cli() is None  # type: ignore[func-returns-value]
    assert "D....." in capsys.readouterr().out


def test_utf8_pipes(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that piped standard streams are switched to UTF-8."""

    class Stream:
        def __init__(self) -> None:
            """This method starts with no calls recorded."""
            self.encoding = "cp1252"

        @staticmethod
        def isatty() -> bool:
            """This method pretends to be a pipe."""
            return False

        def reconfigure(self, encoding: str) -> None:
            """This method takes the new encoding."""
            self.encoding = encoding

    piped = Stream()
    monkeypatch.setattr("bundesbank.cli.io.TextIOWrapper", Stream)
    monkeypatch.setattr(sys, "__stdout__", piped)
    monkeypatch.setattr(sys, "__stderr__", None)
    cli._utf8_pipes()
    assert piped.encoding == "utf-8"
