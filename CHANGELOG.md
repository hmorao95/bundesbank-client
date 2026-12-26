# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com),
and this project adheres to [Semantic Versioning](https://semver.org).

## [Unreleased]

## [0.4.0] - 2026-12-26

### Fixed

All of these faults are in every release so far (0.1.0, 0.2.0 and 0.3.0).

- `update_csv()` stores the whole history of a series that is new to the file.
  The real-time dataflow `BBKRT` has one series per publication date, each with
  all months since 1970 or so. A vintage published since the last run got only
  the months of the look-back window (two years before the oldest vintage
  ends), without a warning, and later runs did not add the rest. So did a code
  added to the key, or a series that the Bundesbank added under a wildcard. A
  new series is now fetched whole, alone, and stored from the file's first date
  on: one more request, seldom two, in the run in which it appears, none in the
  others. If it begins before that date, a warning gives the `start` that adds
  its earlier rows. With a `start` of your own, the start is kept and a warning
  names the series it cuts.

  **Files to complete:** files of `BBKRT` kept with a key that leaves the
  release date open, and any file whose key has a wildcard or has grown, if they
  were updated without `start`. To recognise one, look at the first date of each
  series:

  ```python
  stored = pd.read_csv("prices.csv", dtype=str)
  stored.groupby("key")["date"].min()  # tidy files: group by the dimensions
  stored["date"].min()  # the file's first date
  ```

  A series that was cut begins about two years before the earliest last date in
  the file, where the others begin decades earlier (some series do begin late at
  the Bundesbank). An update does not find these gaps by itself, as the file
  already holds the series (except in tidy files of `BBKRT`, see the unit
  below). Run `update_csv()` once with the file's first date as
  `start` (`start="1970-01-01"`, `--start 1970-01-01`), which adds the missing
  rows, or delete the file and run the same call again.
- A long CSV saved with `series()` (`bundesbank series ... --out usd.csv`, as in
  the quickstart) can be kept current with `update_csv()`. `series()` writes the
  full id in `key` (`BBEX3.D.USD.EUR.BB.AC.000`), `update_csv()` the key without
  the dataflow, so an update stored the last two years a second time under the
  other spelling. It now writes the spelling that the file has, and
  `new_observations()` no longer calls every row of such a file new. A file with
  series of another dataflow is refused with a `ValueError` before anything is
  asked for. Tidy files have no `key` and were not affected.

  **Files that the next update repairs:** long files that were saved with
  `series()` and then updated with an earlier version. Sums and counts over them
  are too high. To recognise one, look for keys of both spellings:

  ```python
  stored = pd.read_csv("usd.csv", dtype=str)
  stored["key"].str.startswith("BBEX3.").value_counts()  # both True and False
  ```

  `update_csv()` then writes the full id in every key and keeps one row per date,
  the one fetched later. A warning in the log says so.
- A query with an `end` returns nothing after it when the key leaves the
  frequency open (`.DE.AAA...`, or no key). The Bundesbank does not apply such an
  end: asked for October 2019 to June 2020, it sent the quarters up to the second
  quarter of 2021 (seen on 26 December 2026; an end without a start was not
  tried). The end, `first_n` and `last_n` are now applied to the answer.

  **Files to fetch again:** those made with such a key and an `end`, also with
  `update_csv()`. They can hold rows after the end you gave, or, with `last_n`,
  the last rows of a later period: compare the last date with your `end`.
- Quarterly and weekly series can be asked for with both `start` and `end`. The
  Bundesbank answers HTTP 500 when both bounds are days, which is what the
  client sends, though it takes either alone (seen on 25 December 2026, twice
  for a quarterly series and once for a weekly one). When the key names a
  frequency other than daily and monthly, only the start goes out now, and the
  end, `first_n` and `last_n` are applied to the answer. The call used to fail,
  so no file is wrong.
- The tidy shape and `availability()` have the unit of the real-time dataflow
  `BBKRT`, and the command line prints it. That dataflow calls it `UNIT` and
  `UNIT_MULT`, not `BBK_UNIT` and `BBK_UNIT_MULT`, so the unit was missing in
  every row. It says which base year a vintage has (`2015=100`, `2021=100`), so
  levels of vintages with different units are not comparable. Values were right
  and are unchanged, and the long shape always had the unit.

  **Files that the next update completes:** tidy files of `BBKRT`; their `unit`
  column is empty. `update_csv()` without `start` reads their series once more
  (one more request) and fills in the unit in the rows that are there. It returns
  only the rows that are new or have another value. This also completes the
  vintages that such a file holds in part. `new_observations()` returns the rows
  that lack the unit. Fetch other saved tables again if you need it.
- A dimension named twice in `--dims` is an error that shows the form for several
  codes, `BBK_STD_CURRENCY=USD+JPY`. With `BBK_STD_CURRENCY` given once as `USD`
  and once as `JPY`, the command asked for `JPY` only, without a message.

  **Files to fetch again:** those made with a dimension named twice; they lack
  the codes named first.
- `series()` returns each row once when two ids cover the same series: an id
  given twice, or a wildcard (`BBEX3.M..EUR.BB.AC.A01`) next to one of its
  series. The long and the tidy shape had such rows twice. Only rows that are
  equal in every column, the full id included, are dropped; if the Bundesbank
  revises a value between two of the requests, both rows stay. The rows follow
  the order of the ids, as before; the README said that they are sorted by key.

  **Files to fetch again:** long and tidy files saved from `series()` with ids
  that overlap. They hold rows that are equal in every column
  (`stored.duplicated().any()`). An update of such a file that finds something
  new drops them as well.
- Links to two pages of the Bundesbank that no longer exist (the time-series
  databases and the help for the SDMX web service) are gone from the README, the
  package metadata, `CITATION.cff`, `RATE_LIMIT.source` and the text of
  `BotChallengeError`. The README and `RATE_LIMIT.source` have the new address of
  the help page. It names no request limit either, and the client's own is
  unchanged.

## [0.3.0] - 2026-12-24

### Fixed

- `update_csv()` in the long shape (the default) raised
  `wrapkit.incremental.SchemaChangeError` for an unchanged query, and the file
  could not be updated any more. The service leaves out an attribute column,
  such as `obs_status`, when no observation in the answer uses it, so the
  look-back window and the stored file could have different columns. Such a
  column is now added to the side that lacks it, with empty fields. Stored
  rows outside the window keep their attributes; a row fetched again without
  an attribute it had loses it, as when the source withdraws a flag. A changed
  dimension, another language and a column added by hand still raise. Run the
  update again; nothing in the file needs repair.
- `new_observations()` compares such a column too, so a flag that is the only
  change to an observation is reported as a revision.

### Changed

- `update_csv()` runs on wrapkit's shared update, `update_frame`, instead of
  chaining `read_existing`, `select_new`, `upsert` and `write_frame` itself.
  What it adds, keeps and returns is unchanged, and so are the look-back
  window, the empty-pull handling and the check that a stored file has the
  shape asked for, but:
  - the file is sorted by the key (series key and date; in the tidy shape the
    dimensions and date) from the first run on; the first run used to keep
    the fetched order;
  - a stored file with other columns (other attribute columns, or columns
    added by hand) raises
    `wrapkit.incremental.SchemaChangeError` and is left as it is, instead of
    being merged into a file with mixed rows.
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). Nothing changes for users of this package: 0.11 adds a
  shared update engine (`wrapkit.incremental.update_frame`) that a later release may use.
- Require wrapkit 0.10 (`wrapkit>=0.10,<0.11`). Every answer the client
  receives is now recorded with its time and hashes, and the client can record
  and replay snapshots of the raw answers. Files written through
  `wrapkit.io.write_frame` are now the same bytes on every run and operating
  system (CSV with `\n` line endings).

## [0.2.0] - 2026-12-18

### Changed

- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method" or
  "This function".
- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `Bundesbank` is built on wrapkit's `BaseClient` (`wrapkit.client`), which
  now provides the session handling, the User-Agent, the timeout, the
  throttle and the retries; this needs wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
  The constructor, methods, return values, exceptions and their messages,
  log lines, `repr`, the rate limit and the CLI are unchanged. Small
  differences:
  - the client gains `close()` and `with` support (closing only a session it
    created), a `base_url` attribute, and `user_agent` and `retries`
    attributes; `session` is now a read-only property;
  - the User-Agent is sent with each request rather than set on the session,
    and names the installed version (`bundesbank-client/0.1.0`; it said
    `0.1`); a session passed in keeps a User-Agent of its own, as before, but
    one with only the `python-requests` default now sends the client's;
  - a connection error is re-raised as the same `requests` exception type,
    without the original chained to it.
- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- The documentation is published to GitHub Pages, at
  <https://hmorao95.github.io/bundesbank-client/>: the Docs workflow deploys
  the site on pushes to `main` instead of keeping it as a run artifact.
- Every pre-commit hook is pinned to a commit SHA, and new hooks check
  `pyproject.toml` (validate-pyproject), keep `uv.lock` in step (uv-lock) and
  check the workflows (zizmor, actionlint, check-github-workflows). An
  `.editorconfig` and a pull request template were added. `CLAUDE.md` now
  only points to `AGENTS.md`, which gained guidance on writing for readers
  and on code review.
- Code moved to the standard wrapper layout: `core.py` was split into
  `cli.py` (the Fire CLI, `main()` and the `cli()` entry point, moved from
  `__main__.py`), `client.py` (the `Bundesbank` client and the HTTP choke
  point), `exceptions.py` (`BundesbankError`, `BotChallengeError`,
  `RateLimitError`), `keys.py` (`AGENCY`, `KeySpec`, `split_series_id`),
  `periods.py` (`parse_period`, the day bounds), `sdmx_data.py` (the CSV and
  frame helpers) and `incremental.py` (the look-back update); the tests were
  split to match. The console script now targets `bundesbank.cli:cli`.
  Public imports from `bundesbank` are unchanged.

### Security

- The workflows check out the repository without keeping the GitHub token in
  the Git configuration (`persist-credentials: false`), and Dependabot waits
  seven days after a release before proposing it.

## [0.1.0] - 2026-12-11

### Added

- `Bundesbank` client for the Deutsche Bundesbank's SDMX web service
  (`api.statistiken.bundesbank.de/rest`, no key): `dataflows` (with search),
  `dimensions`, `codes`, `build_key` (codes checked against the code lists),
  `availability` (each series' title, unit, first and last period and latest
  value, in one request), `data`, `series` (by Bundesbank series id, such as
  `BBEX3.D.USD.EUR.BB.AC.000`), the `to_csv`/`to_excel`/`to_parquet`/`to_json`
  writers, `new_observations` and `update_csv`.
- The typed long frame (key, each dimension's code, `time_period`, `date` at
  the period start, `obs_value`, every attribute), a wide frame and the tidy
  shape (`date`, the key's dimensions, `value`, and `unit` from `BBK_UNIT`
  with `BBK_UNIT_MULT` folded in); polars output (`as_polars=True`, `polars`
  extra). English texts by default, German with `lang="de"`.
- SDMX parsing from `wrapkit.sdmx`; the Bundesbank's `;`-separated CSV is
  re-written with commas first, and period bounds go out as days, since the
  service refuses bounds coarser than a series' frequency.
- `RATE_LIMIT`: no published limit, so a conservative 30 requests a minute,
  shared by every client in the process; a faster `requests_per_second`
  raises `RateLimitError`. 5xx answers are retried.
- `BundesbankError` for error answers (with the service's JSON `detail`),
  `BotChallengeError` should a challenge page ever appear; "no match" answers
  (404) are empty frames; ZIP answers (over 200 series) are refused clearly.
- Incremental CSV updates (long or tidy) that re-fetch a look-back window
  (`lookback_days`, 730 by default) and upsert.
- python-fire CLI (`bundesbank`) with `dataflows`, `dimensions`, `codes`,
  `build-key`, `availability`, `data`, `series` and `update-csv`.
- No response cache: nothing is stored on disk unless exported.
- Network-mocked test suite on synthetic fixtures, one opt-in live test,
  Sphinx docs.

[Unreleased]: https://github.com/hmorao95/bundesbank-client/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/hmorao95/bundesbank-client/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/hmorao95/bundesbank-client/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hmorao95/bundesbank-client/compare/4d72d5c77a25...v0.2.0
[0.1.0]: https://github.com/hmorao95/bundesbank-client/tree/4d72d5c77a25
