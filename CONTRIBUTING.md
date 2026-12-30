# Contributing to yamlboard

Thanks for taking the time. Bug reports, report formats that yamlboard cannot express yet, and pull requests are
all welcome. Questions go to [Discussions](https://github.com/JeanMichelDurand/yamlboard/discussions); bugs and
feature requests to [Issues](https://github.com/JeanMichelDurand/yamlboard/issues). A security problem goes
through [SECURITY.md](SECURITY.md), never a public issue.

By taking part you agree to the [code of conduct](CODE_OF_CONDUCT.md).

## Set up

yamlboard uses [uv](https://docs.astral.sh/uv/). Python 3.10 or later.

```bash
git clone https://github.com/JeanMichelDurand/yamlboard.git
cd yamlboard
uv sync                                   # creates .venv with yamlboard (editable) and pytest
uv run yamlboard run examples/reports     # the board on the examples, http://localhost:8501
uv run yamlboard dev --file some.csv      # the dev app on a file (or --url for a database)
```

## Before you open a pull request

```bash
uv run pytest -n 4                                         # about 90 s in 4 processes, DuckDB and SQLite, no server needed
uvx ruff@0.16.10 check src tests packaging examples        # the lint CI runs
uv run yamlboard validate examples/reports                 # every example still loads
```

The ruff version is pinned: a newer ruff adds rules, and CI must not turn red on its own. Settings are in
`pyproject.toml` (`[tool.ruff]`, 120 columns).

The tests that need a database server skip unless its URL is set. Run them when your change touches SQL generation:
for PostgreSQL,

```bash
uv sync --all-extras
YAMLBOARD_TEST_PG_URL=postgresql+psycopg://user:pw@localhost/db uv run pytest -m db

# the dashboard editor in a real browser (once: uv run --group browser playwright install chromium)
YAMLBOARD_TEST_BROWSER=chromium uv run --group browser pytest -m browser
```

The other databases and their containers are in [docs/development.md](docs/development.md).

## What a change needs

- **A test.** A bug fix comes with the test that failed before it. One `tests/test_<module>.py` per module.
- **The documentation**, when users see the change: the pages of [docs/](docs/) are the manual, and they change in
  the same pull request. `uv run --group docs mkdocs build --strict` must pass.
- **The rules in [AGENTS.md](AGENTS.md)**, written for coding agents and just as true for people: the YAML is the
  contract, values are always bound parameters, everything runs in the database, pure modules import no
  Streamlit. Read them before touching `query.py`, `dialects.py` or `engine.py`.
- **A UI change seen in a browser.** Streamlit's `AppTest` cannot click a chart or run a custom component: say in
  the pull request how you checked it (a screenshot helps).
- **A new dependency** goes in `pyproject.toml`, then `uv lock`, both committed.

A new database is one class in `src/yamlboard/dialects.py` plus its tests; open an issue first so we can agree
on the scope.

## Commits and pull requests

- One topic per pull request, against `main`. CI runs the lint, the tests on Python 3.10, 3.13 and 3.14, the database tests and the docs build.
- Commit subjects say what changed for a user, in plain English, without a type prefix: `Wide CSV files: find the
  dialect once, not on every statement`, `Fix three review bugs: mixed-type span rules, [:2] read as a bind`.
  The body, when there is one, says why.
- The pull request's title matters: GitHub builds the release notes from the titles of the merged pull requests.

## Releases

A maintainer sets the version, merges to `main` and pushes a `v<version>` tag; the `release` workflow builds the
wheel, the sdist and the standalone executables, publishes the GitHub release and uploads to PyPI. Details in
[docs/development.md](docs/development.md#a-release). Releases ship when a set of changes is ready, not on a fixed
calendar; [ROADMAP.md](ROADMAP.md) says what comes next.

## License

yamlboard is MIT licensed. By contributing you agree that your contribution is licensed under the same terms.
