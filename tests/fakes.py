"""Fakes of the Bundesbank service and of requests, shared by the tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import requests

from bundesbank.client import Bundesbank
from bundesbank.exceptions import BundesbankError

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
