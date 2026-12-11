"""
Exceptions raised by :mod:`bundesbank`.

:class:`BundesbankError` is raised when the service answers with an error,
:class:`BotChallengeError` when it answers with a bot challenge, and
:class:`RateLimitError` (from :mod:`wrapkit.http`) when a client is asked to
go faster than :data:`bundesbank.client.RATE_LIMIT`.
"""

from __future__ import annotations

from wrapkit.http import RateLimitError

__all__ = ["BotChallengeError", "BundesbankError", "RateLimitError"]


class BundesbankError(RuntimeError):
    """The Bundesbank's web service answered with an error."""


class BotChallengeError(BundesbankError):
    """
    The service answered with a bot challenge (a CAPTCHA page).

    The client never tries to pass one: the request was refused, and
    repeating it from the same address will likely be refused too.
    """
