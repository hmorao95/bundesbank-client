# bundesbank-client
*This project is independent and not affiliated with or endorsed by the Deutsche Bundesbank.*
*It was built to make research data extraction from the Deutsche Bundesbank less burdensome and more reproducible: every request is rate-limited, logged and recorded with its provenance.*

[![PyPI](https://img.shields.io/pypi/v/bundesbank-client.svg)](https://pypi.org/project/bundesbank-client/)
[![Downloads](https://static.pepy.tech/badge/bundesbank-client/month)](https://pepy.tech/projects/bundesbank-client)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/bundesbank-client)](https://github.com/hmorao95/bundesbank-client/releases)
[![CI](https://github.com/hmorao95/bundesbank-client/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/bundesbank-client/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/bundesbank-client/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/bundesbank-client/actions/workflows/docs.yml)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
[![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)](https://keepachangelog.com)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://opensource.org/license/mit)

A small, typed Python wrapper for the time-series database of the
[Deutsche Bundesbank](https://www.bundesbank.de/).

The Bundesbank publishes its statistics through a keyless SDMX REST API
(`https://api.statistiken.bundesbank.de/rest`): exchange rates, interest
rates, money and banking, securities, the balance of payments, the financial
accounts, public finances and more, in some ninety dataflows. Each series has
a key, one code per dimension joined by dots: in the exchange-rate dataflow
`BBEX3`, `D.USD.EUR.BB.AC.000` is the daily euro reference rate against the
US dollar. The Bundesbank quotes a series by its full id, the dataflow and the
key: `BBEX3.D.USD.EUR.BB.AC.000`. This wrapper handles the service's habits
for you:

- Lists and searches the dataflows, a dataflow's dimensions in key order and
  the codes of any dimension or coded attribute.
- **Fetches series by their Bundesbank ids** (`series("BBEX3.D.USD.EUR.BB.AC.000")`),
  or by dataflow and key, a key string or a mapping of dimension values
  (`{"bbk_std_freq": "M", "bbk_std_currency": ["USD", "JPY"]}`), checked
  against the code lists.
- Returns data as a **typed long frame**, one row per series and observation,
  with every attribute the Bundesbank sends (unit, multiplier, title, source
  notes). Period labels (`2024`, `2024-Q3`, `2024-07`, `2024-07-01`) become
  dates at the period start.
- Also offers a **wide frame** (one column per series) and the **tidy long
  shape** shared by these wrappers (`date`, the key's dimensions, `value`,
  `unit`), plus polars output.
- Tells **what a key holds** (`availability`): each matching series' title,
  unit, first and last period and latest value, in one small request.
- Exports to CSV/Excel/Parquet/JSON and keeps a CSV current by re-fetching a
  two-year look-back window.
- Smooths over the service's quirks: `;`-separated CSV in German, bounds that
  must match a series' frequency, 404 for "no data".
- Keeps to a conservative **30 requests a minute** (the Bundesbank publishes
  no limit). Nothing is cached: every call goes to the service, and nothing is
  written to disk unless you export it.

No API key is needed.

## Quickstart

Install it from PyPI (Python 3.12 or newer).

```bash
uv add bundesbank-client        # or: pip install bundesbank-client
uv add "bundesbank-client[polars]"        # polars output; or: pip install "bundesbank-client[polars]"
```

The import name is `bundesbank` and the command is `bundesbank`.
In a uv project, run it with `uv run` (with pip, drop that prefix):

```bash
# Find a dataflow
uv run bundesbank dataflows --search exchange

# The daily euro reference rate against the dollar since 2024, saved to outputs/
uv run bundesbank series BBEX3.D.USD.EUR.BB.AC.000 --start 2024 --out usd.csv

# Later: add the new and revised days to that file
uv run bundesbank update-csv usd.csv BBEX3 D.USD.EUR.BB.AC.000
```

A bare output filename is written into an `outputs/` folder in the current
directory. Pass a path with a directory to write elsewhere.

## Usage from Python

```python
from bundesbank import Bundesbank

bbk = Bundesbank()

# What is there
bbk.dataflows(search="exchange")  # flow, name, structure, version
bbk.dimensions("BBEX3")  # BBK_STD_FREQ, BBK_STD_CURRENCY, ...
bbk.codes("BBEX3", "bbk_std_currency", search="dollar")

# Keys: a string, or dimension values (missing dimensions are wildcards)
bbk.build_key("BBEX3", {"bbk_std_freq": "M", "bbk_std_currency": ["USD", "JPY"]})
# 'M.USD+JPY....'

# What a key holds: titles, units, first and last periods
bbk.availability("BBEX3", "M..EUR.BB.AC.A01")

# A series by its Bundesbank id, or several
usd = bbk.series("BBEX3.D.USD.EUR.BB.AC.000", start="2024-06")
both = bbk.series(
    ["BBEX3.D.USD.EUR.BB.AC.000", "BBEX3.D.JPY.EUR.BB.AC.000"], last_n=10, wide=True
)

# A dataflow and a key: the long frame, wide, or tidy
fx = bbk.data("BBEX3", "M.USD+JPY.EUR.BB.AC.A01", start="2020")
wide = bbk.data("BBEX3", "M.USD+JPY.EUR.BB.AC.A01", start="2020", wide=True)
tidy = bbk.data("BBEX3", "M.USD+JPY.EUR.BB.AC.A01", last_n=12, tidy=True)

# Export and incremental update
bbk.to_parquet("fx.parquet", "BBEX3", "M.USD+JPY.EUR.BB.AC.A01")
bbk.update_csv("fx.csv", "BBEX3", "M.USD+JPY.EUR.BB.AC.A01", tidy=True)
```

A dataflow is named by its id (`BBEX3`); `BBK,BBEX3` works too. A key
string goes out as a single request. A key given as a mapping needs the
dataflow's structure: two requests (the dataflow list and the structure) the
first time a client sees the dataflow.

In a key string an empty part is a wildcard and `+` joins alternatives:
`D.USD+JPY.EUR.BB.AC.000`; `all` (or no key) asks for every series of the
dataflow. The service returns at most 200 series in one CSV answer (it sends
a ZIP archive beyond that, which the client refuses with a clear error):
narrow the key for large dataflows.

`Bundesbank(lang="de")` asks for German titles and comments
(`bbk_title`, `bbk_comm_gen`, ...) instead of English ones
(`bbk_title_eng`, `bbk_comm_gen_eng`, ...).

## Data

### Period labels and dates

`date` is the first day of the period. `time_period` keeps the Bundesbank's
label.

| Frequency | Label | `date` |
|---|---|---|
| annual | `2025` | 2025-01-01 |
| half-yearly | `2025-S2` | 2025-07-01 |
| quarterly | `2025-Q3` | 2025-07-01 |
| monthly | `2025-12` | 2025-12-01 |
| daily | `2026-11-03` | 2026-11-03 |

`start` and `end` take the same labels (or a `datetime.date`); both are
inclusive, and a coarser label covers its whole period: `end="2025"` includes
2025-12-31. The service itself refuses a bound coarser than a series'
frequency (`startPeriod=2024` on a daily series is an error), so the client
sends days: `start="2024"` goes out as `2024-01-01`, `end="2024"` as
`2024-12-31`. `parse_period(label)` converts a label on its own.

The service does not apply every end given as a day. It fails (HTTP 500) when a
quarterly or weekly query has both bounds, and it sends periods after the end
when the key leaves the frequency open (`.DE...`, or no key). In these cases the
client does not send the end but applies it to the answer: a period is kept when
it begins on or before the end. Name the frequency in the key if you can: the
answer is smaller.

### Units

The Bundesbank's attributes `BBK_UNIT` (`EUR`, `USD`, `%`) and
`BBK_UNIT_MULT` (a power of ten: `6` is millions) say what the numbers are.
The values are as published, not scaled. The tidy `unit` folds the two
together: `EUR millions`, `USD`. The long frame keeps both as `bbk_unit` and
`bbk_unit_mult`. The real-time dataflow `BBKRT` calls them `UNIT` and
`UNIT_MULT` (`unit` and `unit_mult` in the long frame); its unit names the base
year of an index (`2021=100`), which changes from one vintage to another.

## Output shapes

### Long output (the default)

One row per series and observation, sorted by key, then date. `series` keeps the
order of the ids you give it; if two of them cover the same series, rows equal in
every column come once. The columns use the Bundesbank's ids in lower case:

| Column | Holds |
|---|---|
| `key` | the dimension codes joined by dots, `D.USD.EUR.BB.AC.000` (from `series`, the full id `BBEX3.D.USD.EUR.BB.AC.000`) |
| `bbk_std_freq`, `bbk_std_currency`, ... | each dimension's code, as text |
| `time_period` | the period label as published |
| `date` | the period start (`datetime64[ns]`) |
| `obs_value` | float (missing values are NaN) |
| `bbk_unit`, `bbk_unit_mult`, `bbk_decimals`, `bbk_id`, `bbk_title_eng`, ... | each attribute the service sends, as text |

### Wide output

`wide=True` gives `date` plus one float column per series key.

### Tidy output

`tidy=True` returns the long shape shared by these wrappers:

| Column | Holds |
|---|---|
| `date` | the period start (`datetime64[ns]`) |
| the key's dimensions | `bbk_std_freq`, `bbk_std_currency`, ... (string codes) |
| `value` | float |
| `unit` | `BBK_UNIT` with `BBK_UNIT_MULT` folded in (`EUR millions`; in `BBKRT`, `UNIT` with `UNIT_MULT`), or `<NA>` |

Rows are sorted by the dimensions, then date (from `series`, in the order of the
ids).

### Polars

With the extra installed (`bundesbank-client[polars]`), `as_polars=True` on
`data` and `series` returns a `polars.DataFrame` in any shape.

### Incremental updates

`update_csv(path, flow, key, ...)` keeps a CSV of the long or tidy shape.

- The first run writes the full extract (from `start`, if given).
- Later runs re-fetch a look-back window. It starts `lookback_days` (730 by
  default) before the earliest of the series' last stored dates, so a series
  that lags the others is re-read too. Pass `start` to choose the window
  yourself, or a larger `lookback_days` for older revisions.
- A series in the answer that the file does not hold yet is fetched whole and
  stored from the file's first date on: a code added to the key, or a vintage
  published since the last run in the real-time dataflow `BBKRT`, which has one
  series per publication date. If it begins before the file does, a warning in
  the log gives the `start` that adds its earlier rows. A series that a tidy
  file holds without the unit the service sends is fetched in the same way. That
  takes one more request, for these series alone (several only when one key
  cannot name them without naming others that are stored in full). If you chose
  `start` yourself, it is kept, and a warning in the log names the series it
  cuts.
- A new series is noticed by its rows in the look-back window. One that ended
  before the window is not: after widening the key, run once with the file's
  first date as `start`.
- Rows are upserted on the series key and date (in the tidy shape, the
  dimensions and date). A file with nothing to change is left untouched.
- The update is wrapkit's `update_frame`: the file is sorted by that key from
  the first run on and has the same bytes on every run, and a stored file with
  other columns (another language, a column added by hand) raises
  `wrapkit.incremental.SchemaChangeError` instead of mixing rows.
- A long file saved with `series` (`bundesbank series ... --out usd.csv`) can be
  updated too, with the dataflow and the key of its series. Its `key` column
  keeps the full ids. A file that an earlier version updated has some of its rows
  under both spellings; the next update joins them and keeps the row fetched
  later. A file with series of several dataflows is refused.
- The service sends an attribute column only when an observation in the answer
  uses it: `obs_status` is absent when nothing is flagged. In the long shape
  the file keeps every attribute column it ever had, and a row whose answer
  came without the column has an empty field there.

It returns only the new or revised rows, not those that only got their unit. Use
the same key and filters on every run. `new_observations(existing, flow, key, ...)` returns that delta
for a DataFrame or CSV path without writing anything. It makes one request: with
a `start`, a series new to the extract comes without its earlier rows.

## Request limits

The Bundesbank publishes **no request limit** for its SDMX web service: its
[help page](https://statistiken.bundesbank.de/statistiken-en/help-991452?article=bundesbank-sdmx-web-service-api-991448)
(read 26 December 2026) and its
[terms of use](https://www.bundesbank.de/en/homepage/user-information/terms-of-use-642972)
(read 11 December 2026) name none, nor does the description of the interface that
the API host offers (read 25 December 2026). This client keeps a conservative
limit of its own, defined as `bundesbank.RATE_LIMIT`:

- **30 requests a minute**, one every two seconds, counting every request to
  `api.statistiken.bundesbank.de` (metadata queries and retries too). The
  first request never waits.
- All clients in one Python process share this budget (one throttle per
  host). Separate processes do not coordinate.
- To slow down, pass a lower rate: `Bundesbank(requests_per_second=0.2)`
  sends one request every five seconds. `None` (the default) or `0` means the
  limit's rate; the throttle cannot be turned off. Asking for more raises
  `bundesbank.RateLimitError` when the client is built.
- A 500, 502, 503 or 504 answer or a dropped connection is retried with
  exponential back-off (`max_retries`, 2 by default), each retry waiting its
  turn. Other errors raise `bundesbank.BundesbankError` at once.
- No bot challenge has been seen from this service. Should one ever appear,
  the client never tries to pass it: it raises `bundesbank.BotChallengeError`.

**No cache, by design.** The client keeps no copy of answers on disk (the
owner's rule for these wrappers); the dataflow list and structures are
remembered in memory for the life of a client only. Use `update_csv()` to
keep your own copy current.

## Errors

- A key or dataflow that matches nothing comes back as HTTP 404 with a
  generic message (the service does not tell an unknown dataflow from a key
  without data, or a key with the wrong number of parts); `data`, `series`
  and `availability` return an empty frame. `dimensions` and `codes` check the
  dataflow against the dataflow list and raise `bundesbank.BundesbankError`.
- A bad parameter is HTTP 400 with the service's reason (`Period restriction
  2030 does not match frequency D`), raised as `bundesbank.BundesbankError`.
- A 413 means the answer is too large: the service prepares it in the
  background, so ask again later or narrow the key.

## Command line

Every method of the CLI is a subcommand; run `uv run bundesbank --help`.

```bash
uv run bundesbank dataflows --search "interest"
uv run bundesbank dimensions BBEX3
uv run bundesbank codes BBEX3 bbk_std_currency --search dollar
uv run bundesbank build-key BBEX3 --dims "bbk_std_freq=M;bbk_std_currency=USD+JPY"
uv run bundesbank availability BBEX3 M..EUR.BB.AC.A01

uv run bundesbank series BBEX3.D.USD.EUR.BB.AC.000 --last-n 5
uv run bundesbank series BBEX3.D.USD.EUR.BB.AC.000,BBEX3.D.JPY.EUR.BB.AC.000 --start 2024 --wide --out fx.xlsx
uv run bundesbank data BBEX3 M.USD+JPY.EUR.BB.AC.A01 --start 2020 --end 2024 --tidy

uv run bundesbank update-csv fx.csv BBEX3 M.USD+JPY.EUR.BB.AC.A01 --start 2000 --tidy
```

`--dims` takes `DIMENSION=CODE` pairs separated by `;`, with several codes of a
dimension joined by `+` (naming it twice is an error). `series` takes one id
or several separated by commas. Printed long frames show the key, period,
value, status, unit and multiplier; `--out` writes every column and picks the
format from the suffix (`.csv`, `.xlsx`, `.parquet`, `.json`). `--lang de`
asks for German texts. A failed command prints a one-line `Error: ...` and
exits with code 1.

## Logging

The library logs to the `bundesbank` logger and stays silent until you attach
a handler. Requests and throttle sleeps go out at `DEBUG`; retries after a 5xx
answer at `WARNING`; one summary line per fetch, export or incremental update
at `INFO`.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("bundesbank").setLevel(logging.INFO)
```

On the command line, two flags work with any command (before or after it):

```bash
# Colored log lines on stderr; stdout keeps only the command's output
uv run bundesbank series BBEX3.D.USD.EUR.BB.AC.000 --last-n 5 --log-level info

# Also append a full DEBUG log with timestamps (bare names go to outputs/)
uv run bundesbank update-csv fx.csv BBEX3 M.USD.EUR.BB.AC.A01 --log-file bbk.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. When a command fails, the full traceback goes to the log
(visible with `--log-level debug`, always kept in `--log-file`).

## Development

```bash
uv sync
uv run pytest               # network-mocked tests + coverage
uv run pytest -m live       # one smoke test against the real API (2 requests)
```

Full quality gate (mirrors CI):

```bash
uv run ruff check . && uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests   # docstring coverage >= 95%
uv run mypy
uv run ty check
uv run pytest
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
uv lock --check
```

bundesbank-client requires Python 3.12 or newer. In a clone, `uv sync` uses
Python 3.12, set in `.python-version` (uv downloads it if needed).

## Citation

If you use this wrapper, please cite it (see `CITATION.cff` in the source distribution):

> Morão, H. (2026). *bundesbank-client* (v0.4.0) [Software].
> https://github.com/hmorao95/bundesbank-client

Please also credit the data as the Bundesbank asks (below).

## Data and terms

The MIT License (`LICENSE` in the source distribution) covers this code only, not the data.

Data: [Deutsche Bundesbank](https://www.bundesbank.de/), time-series
databases. Under the Bundesbank's
[terms of use](https://www.bundesbank.de/en/homepage/user-information/terms-of-use-642972)
(read 11 December 2026):

- **Statistics.** Under "Terms of use regarding the reuse of ESCB
  statistics", the statistics of the European System of Central Banks,
  which the Bundesbank's are, are provided free of charge and may be reused,
  for commercial or non-commercial purposes, on two conditions: the source is
  quoted, and the statistics (including their metadata) are not modified.
  Third-party data (series whose source notes name another body, such as the
  ECB or the Federal Statistical Office) need their originator's permission
  for reuse beyond that.
- **Credit.** Under the conditions for the general use of the website,
  reproduced Bundesbank information must name the source:
  "Source: Deutsche Bundesbank". For example: Source: Deutsche Bundesbank,
  time series BBEX3.D.USD.EUR.BB.AC.000 (accessed on 11 December 2026).
- The Bundesbank gives no guarantee that every series continues: statistics
  may be revised, changed or discontinued. Information is provided without
  liability for completeness, accuracy or timeliness.

This wrapper passes on the values and attributes as published; the tidy and
wide shapes only rearrange them (the tidy `unit` joins two attributes). The
test fixtures are synthetic: made-up values in the service's layout, so no
Bundesbank data are redistributed with the code (see
`tests/fixtures/NOTICE.md` in the source repository). This project is not
affiliated with or endorsed by the Deutsche Bundesbank.
