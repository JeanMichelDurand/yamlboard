---
title: "Development"
description: "Work on yamlboard: run the tests on DuckDB and SQLite, test the other databases in containers, lint, build the docs, and cut a release."
---

# Development

```bash
uv sync                                                    # the project's .venv (Python 3.10+)
uv run pytest -n 4                                         # DuckDB and SQLite (temporary files), no server, in 4 processes
uvx ruff@0.16.10 check src tests packaging examples        # the lint CI runs, pinned
uv run yamlboard validate examples/reports
```

A test that needs a database server is marked `@pytest.mark.db("postgres")` (or `timescale`, `mariadb`, `oracle`, `clickhouse`, `trino`, `snowflake`) and
skips unless that server's URL is set: `YAMLBOARD_TEST_PG_URL`, `YAMLBOARD_TEST_TIMESCALE_URL`, `YAMLBOARD_TEST_MARIADB_URL`,
`YAMLBOARD_TEST_ORACLE_URL`, `YAMLBOARD_TEST_CLICKHOUSE_URL`, `YAMLBOARD_TEST_TRINO_URL`, `YAMLBOARD_TEST_SNOWFLAKE_URL`,
`YAMLBOARD_TEST_NEO4J_URL`, `YAMLBOARD_TEST_ARANGODB_URL`. For `tests/test_places.py`, the address of an emulator: `YAMLBOARD_TEST_S3_URL` (moto),
`YAMLBOARD_TEST_AZURE_URL` (Azurite), `YAMLBOARD_TEST_GCS_URL` (fake-gcs-server; the Python `gcp-storage-emulator` ignores the
conditions of a write, so it would prove nothing); the `storages` job of `ci.yml` starts them. `tests/test_sql_databases.py` runs the same report on
SQLite and on each of them; `-m db` selects the marked tests only. `YAMLBOARD_TEST_REQUIRE=postgres,mariadb` makes a
missing URL a failure instead of a skip, as CI does. With `-n 4` and a URL set, the tests of a file stay in one process
(`--dist loadfile`, which `tests/conftest.py` sets): they share their tables of the server. PostgreSQL, MariaDB, Oracle, ClickHouse and Trino run in
containers (images measured 2026-12-23: MariaDB 0.5 GB, Oracle Free 6.5 GB; 2026-12-30: ClickHouse 1.2 GB):

```bash
uv sync --all-extras
docker run -d --name yb-postgres -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=yb postgres:17-alpine
docker run -d --name yb-timescale -p 127.0.0.1:55433:5432 -e POSTGRES_PASSWORD=yb timescale/timescaledb:2.32.3-pg17
docker run -d --name yb-mariadb -p 127.0.0.1:53306:3306 -e MARIADB_ROOT_PASSWORD=yb -e MARIADB_DATABASE=yb \
  -e MARIADB_USER=yb -e MARIADB_PASSWORD=yb mariadb:11.4
docker run -d --name yb-oracle -p 127.0.0.1:51521:1521 -e ORACLE_PASSWORD=yb -e APP_USER=yb \
  -e APP_USER_PASSWORD=yb gvenzl/oracle-free:23-slim-faststart
docker run -d --name yb-clickhouse -p 127.0.0.1:58123:8123 -e CLICKHOUSE_DB=yb -e CLICKHOUSE_USER=yb \
  -e CLICKHOUSE_PASSWORD=yb -e CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1 clickhouse/clickhouse-server:26.8
docker run -d --name yb-trino -p 127.0.0.1:58080:8080 trinodb/trino:484
docker run -d --name yb-neo4j -p 127.0.0.1:57474:7474 -e NEO4J_AUTH=neo4j/yamlboard neo4j:2026-community
docker run -d --name yb-arangodb -p 127.0.0.1:58529:8529 -e ARANGO_ROOT_PASSWORD=yamlboard arangodb:3.12
YAMLBOARD_TEST_PG_URL=postgresql+psycopg://postgres:yb@127.0.0.1:55432/postgres \
YAMLBOARD_TEST_TIMESCALE_URL=postgresql+psycopg://postgres:yb@127.0.0.1:55433/postgres \
YAMLBOARD_TEST_MARIADB_URL=mariadb+pymysql://yb:yb@127.0.0.1:53306/yb \
YAMLBOARD_TEST_ORACLE_URL='oracle+oracledb://yb:yb@127.0.0.1:51521/?service_name=FREEPDB1' \
YAMLBOARD_TEST_CLICKHOUSE_URL=clickhousedb://yb:yb@127.0.0.1:58123/yb \
YAMLBOARD_TEST_TRINO_URL=trino://yb@127.0.0.1:58080/memory/default \
YAMLBOARD_TEST_NEO4J_URL=http://neo4j:yamlboard@127.0.0.1:57474 \
YAMLBOARD_TEST_ARANGODB_URL=http://root:yamlboard@127.0.0.1:58529 \
YAMLBOARD_TEST_REQUIRE=postgres,timescale,mariadb,oracle,clickhouse,trino,neo4j,arangodb \
  uv run pytest -m db
```

`tests/test_influxdb.py` has a test on each InfluxDB, which writes a few points and reads them back:
`YAMLBOARD_TEST_INFLUXDB3_URL` and `YAMLBOARD_TEST_INFLUXDB3_TOKEN` (an admin token; it creates the database
`yamlboard_test`), `YAMLBOARD_TEST_INFLUXDB2_URL` and `YAMLBOARD_TEST_INFLUXDB2_TOKEN` (organization `acme`, with a bucket
`yamlboard_test`). CI does not run them.

CI (`tests`) runs on every push and pull request: the lint; the tests on Python 3.10, 3.13 and 3.14 with DuckDB 1.x, and on
Python 3.13 with DuckDB 2.x; the tests on Python 3.10 with every dependency at the lowest version `pyproject.toml`
allows (`uv pip install --resolution lowest-direct`); the `db` tests on PostgreSQL 17, TimescaleDB 2.32, MariaDB 11.4 and ClickHouse 26.8 as service
containers, MariaDB's again on MySQL 8.4, on Oracle Free 23 and Trino 484 in a job each, on Neo4j 5.26 and 2026.11 in another (its tests delete
the whole graph first), and on ArangoDB 3.11 and 3.12 (they replace the collections `service` and `calls`, and the user
`yb_reporting`); and `mkdocs build --strict` on these docs. Snowflake has no
container: the `nightly` workflow runs its tests once a day on the account in the repository secret
`YAMLBOARD_TEST_SNOWFLAKE_URL`; while that secret is not set, its job is skipped and the run says "Snowflake: NOT TESTED". The tests drop and
create a table `yb_orders` in the URL's schema: give them a scratch schema. Those of the DBA pack (`tests/test_dba_pack.py`) go
further, on a throwaway server only: they create a database or a schema and the user `yamlboard_dba`, and on Oracle sign in as
SYS with the URL's password.

The test that runs the load tool ([Load](reference/load.md)) takes 16 s: it runs with `YAMLBOARD_TEST_LOAD=1`, which one CI job
sets.

The `replicas` tests need two containers of the image behind a proxy, and `YAMLBOARD_TEST_REPLICAS_URL`; CI runs them in a job of
their own, which also checks `examples/kubernetes` against Kubernetes' schemas:

```bash
docker build -t yamlboard:test .
docker compose -f tests/replicas/compose.yml up -d --wait
YAMLBOARD_TEST_REPLICAS_URL=http://127.0.0.1:8600 uv run pytest tests/test_replicas.py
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

## The compatibility promise

[Compatibility](reference/compatibility.md) says what an upgrade within 1.x never breaks. `tests/test_compatibility.py`
holds the code to it, from `tests/compat/`: the example files of each released version, what that version offered on
them, and in `contract.json` every key and option of the last one. A test that fails there is a break, to undo in the
code: do not edit the frozen files. On the commit of a release, once its version is set, freeze it:

```bash
uv run python -m tests.compat.freeze     # tests/compat/<version>/ (only the examples that changed) and contract.json
```

## A release

Set `version` in `pyproject.toml` and `__version__` in `src/yamlboard/__init__.py`, `uv lock`, date the version's
section in `CHANGELOG.md` and, in the same pull request, write the version in the pins of the README, `action.yml`, `docs/` and `examples/` (the image, the
GitHub Action, `pip install`): `tests/test_docs.py` fails and names those left behind. Merge to `main`, push a
tag `v<version>`. The `release` workflow checks the tag against the version, builds the wheel, the sdist and the
executables (and starts each on the examples), makes the
[GitHub release](https://github.com/JeanMichelDurand/yamlboard/releases) and uploads to PyPI. What goes into an
executable is in `packaging/yamlboard.spec`; to build one here:

```bash
uv run --with pyinstaller==6.22.3 --extra postgres --extra ssh pyinstaller packaging/yamlboard.spec   # dist/yamlboard
```

For the layout of the code and the rules for changing it, read
[AGENTS.md](https://github.com/JeanMichelDurand/yamlboard/blob/main/AGENTS.md).
