# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`bundesbank-client` is a small, typed Python wrapper for the Deutsche
Bundesbank's time-series database, served by its SDMX REST web service
(`https://api.statistiken.bundesbank.de/rest`). The import package is
`bundesbank` and the command is `bundesbank`. It follows the design of
[`pyoecd-client`](https://github.com/hmorao95/pyoecd-client) (another SDMX
wrapper): one client class (`Bundesbank`), typed pandas DataFrames with wide
and tidy shapes and polars output, CSV/Excel/Parquet/JSON export,
incremental CSV updates and a python-fire CLI. There is no response cache.

Layout:

- `src/bundesbank/`: the package.
  - `__init__.py`: re-exports the public API and holds `__version__`.
  - `__main__.py`: only enables `python -m bundesbank` (runs `cli.cli`).
  - `cli.py`: the Fire CLI (`_Cli`, `main()`) and the console-script entry
    point `cli()`.
  - `client.py`: the `Bundesbank` client (a subclass of wrapkit's
    `BaseClient`), the only module that makes HTTP requests (`_request`,
    error handling, `BASE_URL`, `RATE_LIMIT`).
  - `exceptions.py`: `BundesbankError`, `BotChallengeError` and wrapkit's
    `RateLimitError`.
  - `keys.py`: `AGENCY`, `KeySpec`, `split_series_id`, dataflow references
    (`_flow_id`) and the code checks against a structure.
  - `periods.py`: `parse_period`, the day bounds (`_bounds`) and whether the
    service is left to apply the end (`_sends_end`).
  - `sdmx_data.py`: the CSV quirk (`_comma_csv`), the long, wide and tidy
    frames (`_long`, `_to_tidy`, `_shaped`) and the column names.
  - `incremental.py`: the look-back start, the series whose history a window
    cuts, the checks on a stored file (its shape, and whether `key` holds full
    ids, as `series` writes them) around `wrapkit.incremental.update_frame`,
    which `update_csv` runs on.
- `tests/`: network-mocked pytest suite, one `test_<module>.py` per module,
  plus `test_live.py` (one test marked `live`). `fakes.py` holds the fake
  service and session; `conftest.py` the shared fixtures.
  `tests/fixtures/` holds synthetic answers in the service's layout (see its
  `NOTICE.md` for why none are real).
- `docs/`: Sphinx site (the Docs workflow builds and publishes it to Pages).
- `outputs/`: default destination for CLI extracts (contents gitignored).

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
a PyPI dependency (`wrapkit>=0.11,<0.12`): the client base class
(`wrapkit.client.BaseClient`: the session, `close` and `with`, the
User-Agent, the base URL, the timeout, the throttle and the retries); the
package logger and CLI log handlers; the tidy frame and
polars conversion; the incremental helpers; the file writer, the Fire
helpers and the `run()` runner; and **all SDMX parsing** (`wrapkit.sdmx`:
dataflow references and keys, period labels, the SDMX-ML dataflow and
structure parsers, the SDMX-CSV reader and the wide and tidy reshapes). Fix
shared bugs there, release it to PyPI, then bump the requirement here.

`Bundesbank` declares its settings as `BaseClient` class attributes
(`RATE_LIMIT`, the throttle key, the 5xx-only `RetryPolicy`, the logger,
`BundesbankError`; `force_user_agent` stays off, so a caller's session keeps
a User-Agent of its own) and overrides two documented hooks: `_check`
(bot challenges and HTTP errors, leaving a 404 to `_request`) and
`_repr_fields` (`repr` shows the timeout and the language). It exposes no
`cache_dir`, so wrapkit's cache stays off.

What stays here: the request choke point and error handling (`client.py`),
the Bundesbank's CSV quirk (`sdmx_data._comma_csv`), day bounds
(`periods._bounds`, and `sdmx_data._until` for an end that cannot be sent),
series ids (`keys.split_series_id`), the tidy unit from
`BBK_UNIT`/`BBK_UNIT_MULT` or `UNIT`/`UNIT_MULT` (`sdmx_data._to_tidy`),
`availability`, the look-back update (`incremental.py`) and the CLI (`cli.py`).

## Setup

```bash
uv sync
uv run bundesbank --help
```

No API key is needed, and the test suite needs no network.

The Bundesbank publishes no request limit; the client keeps to 30 a minute.
Keep live exploration to a handful of requests. Never try to get past a bot
challenge: the client raises `BotChallengeError`, and it should stay that way.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION == README == __version__
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
uv lock --check
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`). CI runs the checks on Python 3.12 and the tests on
3.12 and 3.13.

`uv run pytest -m live` runs one smoke test against the real API (two
requests, two seconds apart); CI does not.

`uvx pre-commit run --all-files` runs the hooks in `.pre-commit-config.yaml`
(install them once with `uvx pre-commit install`). Besides ruff, codespell,
mypy, ty and the whitespace checks, they validate `pyproject.toml`
(validate-pyproject), keep `uv.lock` in step with it (uv-lock), and check the
workflows with zizmor, actionlint and check-github-workflows. Every hook is
pinned to a commit SHA; the ruff and codespell hooks match the versions in
`uv.lock`.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

On Windows, keep the virtual environment outside the project
(`UV_PROJECT_ENVIRONMENT`) if long paths break mypy or deptry.

## The API, as found

Checked live on 11 December 2026 with about twenty small, sequential
requests, a few seconds apart.

### Limits and terms

- **No published rate limit.** The SDMX help page and the terms of use name
  none, nor does the OpenAPI description on the API host (read 2026-12-25). The
  help pages' first address, under `www.bundesbank.de/en/statistics`, has
  answered 404 since 2026-12-25 at the latest; the page is now
  `https://statistiken.bundesbank.de/statistiken-en/help-991452?article=bundesbank-sdmx-web-service-api-991448`
  (read 2026-12-26; it also lists the period form of each frequency). There is no
  `robots.txt` on the API host (404). `RATE_LIMIT = RateLimit(per_minute=30)`
  with throttle key `api.statistiken.bundesbank.de` is the client's own,
  conservative choice. No 429 and no bot challenge were seen; answers carry
  no CDN headers. `_is_challenge` still stops on a challenge page.
- **Terms** (terms-of-use page, sections "Terms of use regarding the reuse
  of ESCB statistics" and "Conditions for the general use of the website"):
  statistics are free to reuse, commercially too, if the source is quoted
  and the statistics, metadata included, are not modified; credit
  "Source: Deutsche Bundesbank". Third-party series need their originator's
  permission. Hence synthetic fixtures.
- Answers carry `Cache-Control: max-age=180` (metadata) or `no-cache`
  (errors). The client keeps no cache (owner's rule).

### Endpoints

- **Dataflow list:** `metadata/dataflow/BBK` (44 kB, 94 dataflows, SDMX-ML
  2.1 structure, English and German names, each with its DSD reference).
  There is no `dataflow` path at the root (`/rest/dataflow` is 404 "Unknown
  path"); every structure query is under `metadata/`.
- **One dataflow:** `metadata/dataflow/BBK/{id}`; `references=all` is
  ignored there (only the dataflow comes back).
- **Structure:** `metadata/datastructure/BBK/{dsd}?references=all` (183 kB
  for `BBK_ERX`) brings the DSD, its code lists, the concept scheme and the
  dataflow(s) using it. No content constraint (no availability, no update
  time). The client looks the DSD up in the dataflow list (memo), then
  fetches this.
- **Dimensions** have Bundesbank ids: `BBK_STD_FREQ`, `BBK_STD_CURRENCY`,
  `BBK_ERX_PARTNER_CURRENCY`, ... (no `FREQ`/`REF_AREA`). Units are the
  attributes `BBK_UNIT` and `BBK_UNIT_MULT` (code list `CLA_BBK_UNIT_MULT`:
  powers of ten, `0` "One", `3` "Thousands", `6` "Millions").
- **Data:** `data/{flow}/{key}` (the flow id alone; lower case works),
  `data/{flow}` or `all` for every series.
  - `Accept: application/vnd.sdmx.data+csv;version=1.0.0` gives SDMX-CSV 1.0:
    `DATAFLOW` (`BBK:BBEX3(1.0)`), the dimensions, `TIME_PERIOD`,
    `OBS_VALUE`, then the attributes the series carry (`TIME_FORMAT`,
    `BBK_DECIMALS`, `BBK_ID`, `BBK_UNIT`, `BBK_UNIT_MULT`, `BBK_TITLE`, ...,
    `BBK_DIFF`), no label columns. An attribute no row of the answer uses has
    no column: `BBEX3/D.USD.EUR.BB.AC.000` had `OBS_STATUS` for 11-14 December
    2026 (a weekend, value `.`, status `K`) and not for 15-16 December (live,
    2026-12-23). `incremental._left_out` evens this out in updates.
  - **The separator depends on the language.** Without `lang` (German) the
    fields are separated by `;`; with `lang=en` by `,` and the text
    attributes switch to their English ids (`BBK_TITLE_ENG`,
    `BBK_COMM_GEN_ENG`). Decimals use `.` in both. `wrapkit.sdmx.read_csv`
    assumes `,`, so `_comma_csv` re-writes the body first. The client sends
    `lang=en` by default.
  - The body starts with a UTF-8 BOM, and a blank line (`\r\n`) follows each
    series. Rows come sorted by series, then period.
  - Mixed frequencies in one key (`D+M....`) come back in one CSV. The help
    page says more than 200 series, or mixed periodicities, give a ZIP; the
    mixed case did not. The client refuses a ZIP with a clear error.
  - `startPeriod`/`endPeriod` **must not be coarser than the series'
    frequency**: `startPeriod=2030` or `2026-12` on a daily series is 400
    "Period restriction ... does not match frequency D". A day works for a
    monthly series. `_bounds` therefore always gives days (period start,
    period end).
  - **Both bounds as days are HTTP 500 for a quarterly series** (live,
    2026-12-25, twice: `BBEE1/Q.DE.AAA.XY0AAA.R.AADTB.M00` with `2019-10-01` and
    `2020-06-30`; once for a weekly series). Either day alone works, and so do
    both as quarters (`2019-Q4`, `2020-Q2`); the weekly form was not tried.
    Daily and monthly series take both days. **With the frequency left open the
    end is wrong, without an error** (live, 2026-12-26): the same series as
    `.DE.AAA.XY0AAA.R.AADTB.M00` with both days came up to `2021-Q2`. `_sends_end`
    decides, and `_until` applies the end to the answer. Not known: annual and
    half-yearly series with both days, and an open frequency with an end alone
    (not sent either).
  - `firstNObservations` and `lastNObservations` work, also together
    (`=1&=1` gives each series' first and last observation: `availability`).
  - The real-time dataflow `BBKRT` has one series per publication date: release
    year, month and day are the last three dimensions
    (`M.DE.S.P.CM1.PP000.R.I.2026.12.23`), and a key may leave them out. Each
    vintage carries the whole history, and `startPeriod` cuts every one of them.
    `update_csv` therefore asks for a new vintage a second time, without a start
    (`_completed`); one key names several vintages with `+` in the year, the month
    and the day (`2024+2025.01+12.23+30`, live, 2026-12-26: three vintages, each
    whole within the bounds). Its unit attributes are `UNIT` and `UNIT_MULT`
    (live, 2026-12-25); whether other dataflows use these names is not known.
  - `detail=nodata` with CSV gives an empty body; with `Accept:
    application/xml` (SDMX-ML generic data) it gives each series' key and
    attributes. `detail=serieskeyonly` gives keys only (XML). Not used: the
    client gets the same from `availability` in CSV.
  - `preparedAfter`, `startVintage`/`endVintage` and the `tsIdList` POST
    (zipped BBK-CSV) exist per the help pages; not used.
- **Not found:** `availableconstraint`, `contentconstraint` (404 "Unknown
  path").

### Errors (JSON bodies)

Errors are `application/json`: `{"detail": "...", "status": N, "title":
"..."}`. `title` is the status's generic meaning, in German unless the query
has `lang=en`; `detail` is present only when there is a precise reason.

- **404** without `detail`: nothing matched. Seen for an unknown dataflow, a
  key with too few parts, and an unknown code alike. Data calls return an
  empty frame (`missing_ok`); structure calls raise.
- **400** `Value 'serieskeysonly' is not allowed for parameter 'detail'`,
  `Period restriction 2030 does not match frequency D`.
- **404** `Unknown path '/rest/...'` for paths the service lacks.
- **413** (per the help page): too much data, prepared in the background.
- 5xx are retried (`RetryPolicy.statuses` 500, 502, 503, 504); a 429 is not.

## Conventions

- **Docstrings**: Google style with typed `Args:` / `Returns:` / `Raises:`;
  `interrogate` and the ruff `D`/`DOC` rules enforce this.
- **Typing**: `mypy --strict` and `ty` must pass; annotate everything.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff
  `EM`). Service errors are `BundesbankError` (a `RuntimeError`).
- **HTTP**: every request goes through the single `Bundesbank._request`
  choke point, which sends it with `BaseClient._send` (the throttle, the
  retries and `_check`: bot challenges and error messages) and handles
  "no match" (`missing_ok`), ZIP answers and decoding. Tests mock
  that method (or put a fake session underneath); never hit the network in
  the default test run.
- **SDMX**: use `wrapkit.sdmx`; do not copy its parsing in. A gap goes into
  wrapkit (see "wrapkit candidates" below), with a small, commented shim
  here meanwhile.
- **No caching**: never store API answers on disk; do not add a response
  cache. The only memos are in-memory, per client: the dataflow list and the
  structures.
- **CLI**: the console script is `bundesbank.cli:cli`, which returns
  `None` (a returned value would be printed again by `sys.exit` and exit 1)
  and switches redirected stdout/stderr to UTF-8.

### wrapkit candidates

- `sdmx.read_csv`/`typed_frame` take no separator: the Bundesbank's German
  SDMX-CSV uses `;` (`_comma_csv` re-writes it).
- `sdmx.to_tidy` reads the multiplier from a column named `unit_mult` only;
  the Bundesbank's is `bbk_unit_mult` (`_to_tidy` renames it).
- A day-bound helper (period start and period end as ISO days) for services
  that refuse coarse bounds.

## Writing for human readers

Code comments, docstrings, docs, changelog entries, commit messages and PR
descriptions are read later by people who were not in the session that wrote
them. Write for those readers.

- Base public text on the final code and on facts you have checked. Describe
  the behaviour a user sees, or the problem being fixed, before the
  implementation, and use the real names of functions, files and parameters.
- Leave out abandoned approaches, intermediate edits, tool use, the local
  commands you ran, branch or draft status and the history of the session,
  unless the reader needs them to understand the change.
- A PR description says what changed and why. Do not list the checks CI
  already runs; do mention what CI cannot show, such as a run against the live
  service or a decision about the data terms.
- Keep existing comments that are still useful; change them only when the
  change makes them wrong.
- Before finishing, reread every text you changed as someone who has none of
  the session's context.

## Code review

- Be thorough: report bugs, regressions, weak or missing tests, unclear code,
  needless complexity and departures from this guide.
- Number the findings and order them by severity. Give the file and line for
  each, and mark it blocking or non-blocking.
- Review the change, not the codebase: do not report unrelated issues that
  were there before it. Do not hold human authors to rules meant only for
  agent sessions.

## Tests

- Feed the fake service in `tests/fakes.py` (`FakeService.request`,
  which routes paths to fixtures and treats unknown data paths as "no
  match"; it ignores the bounds, so assert on the parameters sent) by
  monkeypatching `Bundesbank._request` (the `service` and `client` fixtures
  in `tests/conftest.py`), or pass a `FakeSession` to test `_request` itself.
- `tests/conftest.py` loads `wrapkit.testing` (`pytest_plugins`); its
  autouse `sleeps` fixture records wrapkit's sleeps (`wrapkit_sleeps`) and
  clears the shared throttle state (`wrapkit_fresh_throttles`), so the
  spacing costs nothing in tests.
- New fixtures: synthetic, in the service's layout, listed in
  `tests/fixtures/NOTICE.md`.
- CLI tests drive fire directly: `fire.Fire(cli._Cli, command=[...])`.
- Patch the module that uses a name: `bundesbank.cli.io.TextIOWrapper`, not
  the old `bundesbank.__main__` or `bundesbank.core` paths.

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only, the Bundesbank's
reuse terms and credit line are stated, and no Bundesbank data are committed
or shipped.

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer):
  1. Move the `[Unreleased]` changelog items under a new version.
  2. Bump the version in `pyproject.toml`, `CITATION.cff`,
     `src/bundesbank/__init__.py`, the README citation and `uv.lock`
     (`uv lock`).
  3. Commit, push and wait for CI.
  4. Run `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- Publishing a GitHub release runs `.github/workflows/publish.yml` (Trusted
  Publishing, `pypi` environment), which checks that the tag,
  `pyproject.toml`, `CITATION.cff` and `__version__` agree and uploads the
  build to PyPI as `bundesbank-client`.
