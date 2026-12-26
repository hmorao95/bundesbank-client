"""This module provides fakes of the Bundesbank service and of requests, shared by the tests."""

from __future__ import annotations  # For postponed evaluation of annotations

from collections.abc import Iterable, Sequence  # For the row service's arguments
from pathlib import Path  # For the fixture and repository paths
from typing import Any, cast  # For loose types and the session cast

import pandas as pd  # For the bounds the row service applies
import requests  # For the session type the client is given
from wrapkit import sdmx  # For the start of a period label

from bundesbank.client import Bundesbank  # For the client on a fake session
from bundesbank.exceptions import BundesbankError  # For the fake 404 error

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).parent.parent

DAILY = "D.USD+JPY.EUR.BB.AC.000"
MONTHLY = "M.USD+JPY.EUR.BB.AC.A01"


def fixture_text(name: str) -> str:
    """This function reads a fixture as the client does (UTF-8, BOM dropped)."""
    return (FIXTURES / name).read_bytes().decode("utf-8-sig")


class FakeService:
    """This class routes the client's requests to fixtures and records them."""

    def __init__(self) -> None:
        """This method starts with no calls recorded."""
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
        """This method answers one request from the fixtures."""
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
        """This method returns the paths requested so far."""
        return [c[0] for c in self.calls]


class RowService:
    """
    This class answers data queries from made-up rows, with the key and the bounds applied.

    The fixtures of :class:`FakeService` are the same for every query; tests
    of what an update asks for need a service that cuts its answer. Like the
    real one, it fails when a quarterly or weekly query has both bounds, and
    it goes past the end when the key leaves the frequency open. It ignores
    the counts.
    """

    def __init__(
        self,
        flow: str,
        dims: Sequence[str],
        units: tuple[str, str] = ("BBK_UNIT", "BBK_UNIT_MULT"),
    ) -> None:
        """This method starts without rows and with no calls recorded."""
        self.flow = flow
        self.header = ["DATAFLOW", *dims, "TIME_PERIOD", "OBS_VALUE", *units]
        self.rows: dict[tuple[str, str], str] = {}  # (key, period) to the other cells
        self.calls: list[tuple[str, dict[str, str]]] = []

    def publish(
        self, key: str, periods: Iterable[object], value: str = "1.5", unit: str = "EUR"
    ) -> None:
        """This method adds one series, or new periods or values of it."""
        self.rows |= {(key, str(p)): f"{value},{unit},0" for p in periods}

    def request(self, path: str, params: Any = (), **_: Any) -> str:
        """This method answers one data query; a key without rows gives no text (a 404)."""
        flow, asked = path.removeprefix("data/").split("/")
        bounds = dict(params)
        self.calls.append((asked, bounds))
        first = pd.Timestamp(bounds.get("startPeriod", "1700-01-01"))
        parts = [p.split("+") if p else None for p in asked.split(".")]
        end = bounds.get("endPeriod") if parts[0] else None
        last = pd.Timestamp(end or "2200-01-01")
        if {"startPeriod", "endPeriod"} <= set(bounds) and not {"Q", "W"}.isdisjoint(
            parts[0] or []
        ):
            msg = f"Bundesbank API error (HTTP 500) for {path}"
            raise BundesbankError(msg)
        lines = [
            f"BBK:{flow}(1.0),{key.replace('.', ',')},{period},{cells}"
            for (key, period), cells in sorted(self.rows.items())
            if flow == self.flow
            and first <= sdmx.parse_period(period) <= last
            and all(
                p is None or c in p for c, p in zip(key.split("."), parts, strict=False)
            )
        ]
        return "\n".join([",".join(self.header), *lines, ""]) if lines else ""


class FakeResponse:
    """This class is a requests.Response stand-in."""

    def __init__(
        self,
        status: int = 200,
        body: bytes | str = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        """This method starts with no calls recorded."""
        self.status_code = status
        self.content = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = headers or {}
        self.reason = "Reason"


class FakeSession:
    """This class is a requests.Session stand-in that answers from a queue."""

    def __init__(self, *responses: FakeResponse) -> None:
        """This method starts with no calls recorded."""
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        """This method answers the next queued response."""
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def session_client(*responses: FakeResponse) -> tuple[Bundesbank, FakeSession]:
    """This function builds a client on a fake session that answers from a queue."""
    session = FakeSession(*responses)
    return Bundesbank(session=cast("requests.Session", session), max_retries=1), session
