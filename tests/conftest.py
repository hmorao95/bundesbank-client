"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from bundesbank.client import Bundesbank
from fakes import FakeService

# wrapkit's fixtures: a fresh throttle history and recorded sleeps.
pytest_plugins = ["wrapkit.testing"]


@pytest.fixture(autouse=True)
def sleeps(wrapkit_fresh_throttles: None, wrapkit_sleeps: list[float]) -> list[float]:
    """
    Record wrapkit's sleeps instead of sleeping, on a fresh request budget.

    Every client shares one throttle state per key, so the state is cleared
    for each test; the throttle then spaces requests by recorded sleeps, and
    the suite runs no slower. Tests marked ``live`` really sleep, so they keep
    to the Bundesbank's limit.

    Args:
        wrapkit_fresh_throttles (None): Clears the shared throttle state.
        wrapkit_sleeps (list[float]): The sleeps wrapkit asks for.

    Returns:
        list[float]: The sleeps requested, in seconds.
    """
    return wrapkit_sleeps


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
