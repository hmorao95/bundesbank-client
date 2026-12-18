"""This module provides shared pytest fixtures."""

from __future__ import annotations  # For postponed evaluation of annotations

import pytest  # For fixtures and monkeypatching

from bundesbank.client import Bundesbank  # For patching the client's request
from fakes import FakeService  # For the fake service

# wrapkit's fixtures: a fresh throttle history and recorded sleeps.
pytest_plugins = ["wrapkit.testing"]


@pytest.fixture(autouse=True)
def sleeps(wrapkit_fresh_throttles: None, wrapkit_sleeps: list[float]) -> list[float]:
    """
    This function records wrapkit's sleeps instead of sleeping, on a fresh request budget.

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
    """This function returns a fake service that answers the client's requests from fixtures."""
    fake = FakeService()
    monkeypatch.setattr(
        Bundesbank,
        "_request",
        lambda self, path, params=(), **kw: fake.request(path, params, **kw),
    )
    return fake


@pytest.fixture
def client(service: FakeService) -> Bundesbank:
    """This function returns a client whose requests the fake service answers."""
    return Bundesbank()
