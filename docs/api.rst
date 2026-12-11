API reference
=============

Client
------

.. autoclass:: bundesbank.Bundesbank
   :members:
   :undoc-members:
   :show-inheritance:

Keys, ids and periods
---------------------

.. autofunction:: bundesbank.split_series_id

.. autofunction:: bundesbank.parse_period

.. data:: bundesbank.KeySpec

   What a ``key`` argument accepts: a key string such as
   ``D.USD+JPY.EUR.BB.AC.000`` (an empty part is a wildcard, ``+`` joins
   alternatives), a mapping of dimension ids to a code, a ``+``-joined string,
   a list of codes or ``None`` (wildcard), or ``None`` for every series of the
   dataflow.

Errors
------

.. autoclass:: bundesbank.BundesbankError

.. autoclass:: bundesbank.BotChallengeError

Constants
---------

.. data:: bundesbank.BASE_URL

   Root of the Bundesbank's SDMX web service,
   ``https://api.statistiken.bundesbank.de/rest``.

.. data:: bundesbank.AGENCY

   The maintenance agency of every dataflow, ``BBK``.

.. data:: bundesbank.RATE_LIMIT

   The request limit every client keeps to. The Bundesbank publishes none, so
   the client keeps a conservative 30 requests a minute (one every two
   seconds). A client built with a faster ``requests_per_second`` raises
   ``bundesbank.RateLimitError``.

Command line
------------

.. autofunction:: bundesbank.main
