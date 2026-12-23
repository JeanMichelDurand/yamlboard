---
title: "Development"
description: "Work on yamlboard: run the tests on DuckDB and SQLite, test the other databases in containers, lint, build the docs, and cut a release."
---

# Development

```bash
uv sync                                                    # the project's .venv (Python 3.10+)
uv run pytest                                              # DuckDB and SQLite (temporary files), no server
uvx ruff@0.16.10 check src tests packaging examples        # the lint CI runs, pinned
uv run yamlboard validate examples/reports
```

`tests/test_sql_databases.py` runs the same report on SQLite, and on MariaDB, Oracle and Snowflake when their URL
(`YAMLBOARD_TEST_MARIADB_URL`, `_ORACLE_URL`, `_SNOWFLAKE_URL`) is set; `YAMLBOARD_TEST_PG_URL` does the same for `tests/test_postgres.py`. MariaDB and Oracle run in containers (images
measured 2026-12-23: MariaDB 0.5 GB, Oracle Free 6.5 GB):

```bash
uv sync --all-extras
docker run -d --name yb-mariadb -p 127.0.0.1:53306:3306 -e MARIADB_ROOT_PASSWORD=yb -e MARIADB_DATABASE=yb \
  -e MARIADB_USER=yb -e MARIADB_PASSWORD=yb mariadb:11.4
docker run -d --name yb-oracle -p 127.0.0.1:51521:1521 -e ORACLE_PASSWORD=yb -e APP_USER=yb \
  -e APP_USER_PASSWORD=yb gvenzl/oracle-free:23-slim-faststart
YAMLBOARD_TEST_MARIADB_URL=mariadb+pymysql://yb:yb@127.0.0.1:53306/yb \
YAMLBOARD_TEST_ORACLE_URL='oracle+oracledb://yb:yb@127.0.0.1:51521/?service_name=FREEPDB1' \
YAMLBOARD_TEST_SNOWFLAKE_URL='snowflake://user:pw@account/db/schema?warehouse=wh' \
  uv run pytest tests/test_sql_databases.py
```

## These docs

```bash
uv run --group docs mkdocs serve                                       # preview on http://127.0.0.1:8000
uv run --group docs mkdocs build --strict                              # into site/docs/, no warning allowed
uv run python -m yamlboard.reference docs/reference/report-yaml.md     # after a change to a key of the schema
```

The reference is written from the `Field(description=...)` of each key in `schema.py` and `access.py`;
`tests/test_reference.py` fails when the page and the schema disagree. The `lite` workflow builds the docs into
`site/docs/` before the lite app, so one GitHub Pages artifact holds both.

## A release

Set `version` in `pyproject.toml` and `__version__` in `src/yamlboard/__init__.py`, `uv lock`, merge to `main`, push a
tag `v<version>`. The `release` workflow checks the tag against the version, builds the wheel, the sdist and the
executables (and starts each on the examples), makes the
[GitHub release](https://github.com/JeanMichelDurand/yamlboard/releases) and uploads to PyPI. What goes into an
executable is in `packaging/yamlboard.spec`; to build one here:

```bash
uv run --with pyinstaller==6.22.3 --extra postgres --extra ssh pyinstaller packaging/yamlboard.spec   # dist/yamlboard
```

For the layout of the code and the rules for changing it, read
[AGENTS.md](https://github.com/JeanMichelDurand/yamlboard/blob/main/AGENTS.md).
