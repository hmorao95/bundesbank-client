"""
This module defines the exceptions raised by :mod:`bundesbank`.

:class:`BundesbankError` is raised when the service answers with an error,
:class:`BotChallengeError` when it answers with a bot challenge, and
:class:`RateLimitError` (from :mod:`wrapkit.http`) when a client is asked to
go faster than :data:`bundesbank.client.RATE_LIMIT`.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from wrapkit.http import RateLimitError  # For re-exporting the rate-limit error

__all__ = ["BotChallengeError", "BundesbankError", "RateLimitError"]


class BundesbankError(RuntimeError):
    """This class is raised when the Bundesbank's web service answers with an error."""


class BotChallengeError(BundesbankError):
    """
    This class is raised when the service answers with a bot challenge (a CAPTCHA page).

    The client never tries to pass one: the request was refused, and
    repeating it from the same address will likely be refused too.
    """
