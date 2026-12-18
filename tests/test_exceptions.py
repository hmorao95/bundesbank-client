"""This module tests bundesbank.exceptions."""

from __future__ import annotations  # For postponed evaluation of annotations

from wrapkit import http  # For the wrapkit rate-limit error

import bundesbank  # For the package's re-exports
from bundesbank import exceptions  # For the exceptions under test


def test_hierarchy() -> None:
    """This function checks that the exception classes and their re-exports match."""
    assert issubclass(exceptions.BundesbankError, RuntimeError)
    assert issubclass(exceptions.BotChallengeError, exceptions.BundesbankError)
    assert exceptions.RateLimitError is http.RateLimitError
    assert bundesbank.BundesbankError is exceptions.BundesbankError
    assert bundesbank.BotChallengeError is exceptions.BotChallengeError
    assert bundesbank.RateLimitError is exceptions.RateLimitError
