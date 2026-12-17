API reference
=============

Every name below is also importable from :mod:`bundesbank` itself
(``from bundesbank import Bundesbank``).

Client (``bundesbank.client``)
------------------------------

.. autoclass:: bundesbank.client.Bundesbank
   :members:
   :undoc-members:
   :show-inheritance:
   :exclude-members: distribution, project_url, default_base_url,
      default_timeout, rate_limit, default_rate, throttle_key, retry_policy,
      logger, error_class, key_env, key_params, key_header, key_required,
      missing_key_message, response_encoding, default_cache_ttl,
      force_user_agent

Keys and ids (``bundesbank.keys``)
----------------------------------

.. autofunction:: bundesbank.keys.split_series_id

.. data:: bundesbank.keys.KeySpec

   What a ``key`` argument accepts: a key string such as
   ``D.USD+JPY.EUR.BB.AC.000`` (an empty part is a wildcard, ``+`` joins
   alternatives), a mapping of dimension ids to a code, a ``+``-joined string,
   a list of codes or ``None`` (wildcard), or ``None`` for every series of the
   dataflow.

Periods (``bundesbank.periods``)
--------------------------------

.. autofunction:: bundesbank.periods.parse_period

Errors (``bundesbank.exceptions``)
----------------------------------

.. autoclass:: bundesbank.exceptions.BundesbankError

.. autoclass:: bundesbank.exceptions.BotChallengeError

Constants
---------

.. data:: bundesbank.client.BASE_URL

   Root of the Bundesbank's SDMX web service,
   ``https://api.statistiken.bundesbank.de/rest``.

.. data:: bundesbank.keys.AGENCY

   The maintenance agency of every dataflow, ``BBK``.

.. data:: bundesbank.client.RATE_LIMIT

   The request limit every client keeps to. The Bundesbank publishes none, so
   the client keeps a conservative 30 requests a minute (one every two
   seconds). A client built with a faster ``requests_per_second`` raises
   ``bundesbank.RateLimitError``.

Command line (``bundesbank.cli``)
---------------------------------

.. autofunction:: bundesbank.cli.main

.. autofunction:: bundesbank.cli.cli
