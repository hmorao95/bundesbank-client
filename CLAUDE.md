# CLAUDE.md

This project's agent instructions live in [AGENTS.md](AGENTS.md). Read and follow
them.

@AGENTS.md

Key reminders for this repo:

- Run the full quality gate before committing (see AGENTS.md).
- Branch, open a PR, squash-merge when CI is green.
- Commit as the repository owner.
- The Bundesbank publishes no request limit; the client keeps 30 a minute.
  Keep live exploration to a handful of requests; the test suite never
  touches the network.
- Never try to get past a bot challenge; the client raises
  `BotChallengeError`.
- The service answers 404 for every "nothing matched" (unknown dataflow,
  wrong number of key parts, no data alike); data calls return an empty frame.
- Fixtures are synthetic: the Bundesbank's terms forbid modifying its
  statistics, so trimmed answers are not committed.
- Releases bump the version in `pyproject.toml`, `CITATION.cff`,
  `src/bundesbank/__init__.py`, the README citation and `uv.lock` together;
  publishing a GitHub release uploads to PyPI (`publish.yml`).
- Citation and data terms: keep `CITATION.cff`, the README citation and the
  README "Data and terms" section up to date; credit "Source: Deutsche
  Bundesbank".
