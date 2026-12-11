"""Tests for bundesbank.exceptions."""

from __future__ import annotations

from wrapkit import http

import bundesbank
from bundesbank import exceptions


def test_hierarchy() -> None:
    """Check the exception classes and their re-exports."""
    assert issubclass(exceptions.BundesbankError, RuntimeError)
    assert issubclass(exceptions.BotChallengeError, exceptions.BundesbankError)
    assert exceptions.RateLimitError is http.RateLimitError
    assert bundesbank.BundesbankError is exceptions.BundesbankError
    assert bundesbank.BotChallengeError is exceptions.BotChallengeError
    assert bundesbank.RateLimitError is exceptions.RateLimitError
