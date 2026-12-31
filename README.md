# yamlboard

[![tests](https://github.com/JeanMichelDurand/yamlboard/actions/workflows/ci.yml/badge.svg)](https://github.com/JeanMichelDurand/yamlboard/actions/workflows/ci.yml)
[![release](https://img.shields.io/github/v/release/JeanMichelDurand/yamlboard)](https://github.com/JeanMichelDurand/yamlboard/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/yamlboard)](https://pypi.org/project/yamlboard/)
[![Python](https://img.shields.io/pypi/pyversions/yamlboard)](https://pypi.org/project/yamlboard/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/JeanMichelDurand/yamlboard/blob/main/LICENSE)

**SQL reports declared in YAML, served as a self-service Streamlit dashboard.** Write a query and say, per column,
what readers may do with it; yamlboard gives them a chart, a pivot and a table they can filter and aggregate, on the
fields the report allows, and nothing else. Open-source (MIT), Python.

**Databases:** DuckDB (CSV, Parquet, JSON and log files included), PostgreSQL, Snowflake, Databricks SQL, BigQuery,
SQL Server/Azure SQL, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino and SQLite. Snowflake, Databricks SQL, BigQuery,
SQL Server and Redshift have not been run on a real service yet:
[what was tested on each](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/datasources/).

**For AI agents:** `yamlboard assistant --for claude` (or `codex`, `copilot`, `kiro`, `coco`, `genie`) writes the instructions into your project.
The documentation's index for them is [llms.txt](https://jeanmicheldurand.github.io/yamlboard/llms.txt).

![A YAML report goes in, a dashboard comes out: the dev app edits a report, the board draws it, a JSON file lays out a dashboard](https://raw.githubusercontent.com/JeanMichelDurand/yamlboard/main/docs/images/demo.gif)

![A yamlboard report: a weekly line chart of sales split by region, with its filters, grouping and measures](https://raw.githubusercontent.com/JeanMichelDurand/yamlboard/main/docs/images/report.png)

**[Try yamlboard lite in your browser](https://jeanmicheldurand.github.io/yamlboard/)** (nothing to install, your
file stays on your machine) · **[Releases](https://github.com/JeanMichelDurand/yamlboard/releases)** (wheel,
source and standalone executables, notes per version)

## Install

Python 3.10 or later, from [PyPI](https://pypi.org/project/yamlboard/):

```bash
pip install yamlboard                    # or: uv tool install yamlboard
pip install "yamlboard[postgres,auth]"   # with extras: postgres, snowflake, oracle, mariadb, auth (sign-in), ssh, plotly, mcp
pip install "yamlboard @ git+https://github.com/JeanMichelDurand/yamlboard@main"   # the code not yet released
```

Extras: `postgres` (psycopg), `snowflake` (snowflake-sqlalchemy), `databricks` (databricks-sqlalchemy),
`bigquery` (sqlalchemy-bigquery), `mssql` (pyodbc, for SQL Server and Azure SQL), `oracle` (oracledb, no Oracle client needed),
`mariadb` (PyMySQL, for MariaDB and MySQL), `clickhouse` (clickhouse-connect), `trino` (trino), `redshift` (redshift-connector, not yet run on a real service), one per database driver; `auth` (Authlib, for sign-in);
`ssh` (paramiko, for `yamlboard fetch`);
`s3`, `azure`, `gcs` (for a [deployed copy](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/deploy/) of the reports). DuckDB,
SQLite and Streamlit (1.61 or later) come with the base package.

**No Python?** From 1.2.0, each release also carries one standalone executable per system, with
the extras built in but `snowflake`, `clickhouse`, `trino`, `s3`, `azure` and `gcs` (about 186 MB on Linux: Python, Streamlit, DuckDB and pandas are inside):

| System | File |
|---|---|
| Linux x86-64 (glibc 2.35 or later) | `yamlboard-linux-x86_64` |
| Windows x86-64 | `yamlboard-windows-x86_64.exe` |

It takes the same commands (`yamlboard-linux-x86_64 run examples/reports`). On Linux, `chmod +x` it first. There is no macOS
executable: install the wheel there.
The files are not signed: Windows SmartScreen asks to confirm (More info → Run anyway), Smart App Control (Windows
11) or an IT policy blocks the executable outright (install the wheel instead). The first start unpacks it into a
temporary folder and takes a few seconds.

### Docker

An image of the board, for amd64 and arm64, runs as a user that is not root. The drivers of Databricks, BigQuery, Redshift and SQL Server
are left out ([how to add them](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/docker/)):

```bash
docker run -d -p 8501:8501 -v "$PWD/reports:/reports:ro" -v yamlboard-logs:/app/logs \
  ghcr.io/jeanmicheldurand/yamlboard:1.16.0
```

Mounts, Compose, sign-in secrets and the health check: [Run in Docker](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/docker/).

## Quickstart

```bash
pip install yamlboard
yamlboard dev --file orders.csv

# or on a database, with its driver: one extra per database, listed above
pip install "yamlboard[postgres]"
yamlboard dev --url 'postgresql+psycopg://user:${PGPASSWORD}@host/db'
```

The dev app opens in your browser: type a query, press *Draft the YAML*, check the report as its readers will see it,
and *Save* it as `reports/orders.yml`: the folder is made if it is not there. Then serve the folder:

```bash
yamlboard validate reports               # checks every file
yamlboard run reports                    # the board, on http://localhost:8501
yamlboard run reports --edit             # the same, to change reports and lay out dashboards in the browser
```

Anyone who can reach this machine can open that board. Add `--server.address localhost` to keep it to this machine, or ask
for a [sign-in](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/sign-in/).

**With an AI assistant** (Claude Code, Codex, GitHub Copilot, Kiro, Snowflake CoCo, Databricks Genie Code): `yamlboard assistant --for
claude` writes into your project the instructions to install yamlboard, write reports and dashboards, and move them from another BI tool.
See [Write reports with an AI assistant](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/ai-assistants/).

From a clone, `uv sync` then `uv run yamlboard run examples/reports` shows the examples. The
[quickstart](https://jeanmicheldurand.github.io/yamlboard/docs/quickstart/) walks through it.

### GitHub Action

Check the reports on every pull request: the action validates each file, runs each report on its database, and
annotates each error on its file.

```yaml
- uses: actions/checkout@v7
- uses: JeanMichelDurand/yamlboard@v1.16.0
  with:
    reports: reports
    extras: postgres,auth            # your database's driver; auth reads access.yml
    params: |
      start=2026-12-01
      end=2026-12-07
```

Inputs, secrets and a complete workflow:
[the GitHub Action](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/github-action/).

## Documentation

**<https://jeanmicheldurand.github.io/yamlboard/docs/>**

- [Quickstart](https://jeanmicheldurand.github.io/yamlboard/docs/quickstart/): a database URL to a first report in five minutes.
- Concepts: [report files](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/reports/),
  [fields and filters](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/fields/),
  [views and charts](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/views/),
  [the board](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/board/),
  [dashboards](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/dashboards/),
  [datasources](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/datasources/),
  [sign-in and rights](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/sign-in/),
  [row-level security](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/row-level-security/),
  [the security guide](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/security/),
  [the dev app](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/dev-app/).
- How-to guides: DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server/Azure SQL, Oracle,
  MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino and SQLite,
  [Docker](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/docker/),
  [reports in CI](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/ci/),
  [the GitHub Action](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/github-action/),
  [scheduled exports](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/export/),
  [the run log and `yamlboard log`](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/run-log/).
- [What comes next](https://github.com/JeanMichelDurand/yamlboard/blob/main/ROADMAP.md): the roadmap.
- [yamlboard compared with Superset, Metabase, Lightdash, Grafana, Rill, dbt Charts, Evidence, Redash and Streamlit](https://jeanmicheldurand.github.io/yamlboard/docs/compare/).
- Reference: [every key of a report file](https://jeanmicheldurand.github.io/yamlboard/docs/reference/report-yaml/),
  [the command line](https://jeanmicheldurand.github.io/yamlboard/docs/reference/cli/).

The pages are the Markdown files of [docs/](docs/); `uv run --group docs mkdocs serve` previews them.

## A report

```yaml
id: sales
title: Sales
datasource: default              # a name from datasources.yml
parameters:                      # bound into the SQL as :name
  - {name: start, type: date, required: true, label: From}
  - {name: end,   type: date, required: true, label: To}
ranges:                          # shown as one period: This month, Last 12 months, … or two dates
  - {start: start, end: end}
sql: |
  select order_id, order_date, region, amount
  from orders
  where order_date between :start and :end
result_columns:                  # the columns of the SQL result, and what users may do with each
  - name: order_date
    type: date
    filterable: true
    groupable_rows: true
    grains: [month, week, day]   # the time buckets users can pick
  - name: region
    filterable: true
    groupable: true              # rows and columns
  - name: amount
    type: number
    measures: [sum, avg, median]
view:                            # what the report opens on
  rows: [order_date]
  columns: [region]
  measures: [{field: amount, aggregation: sum}]
  chart: line
```

Full examples are in [examples/reports/](examples/reports/); each fakes its data in DuckDB so it runs anywhere.

## Development

```bash
uv sync
uv run pytest -n 4                                         # DuckDB and SQLite, no server
uvx ruff@0.16.10 check src tests packaging examples        # the lint CI runs
```

The other databases' tests, the containers they use and the release steps are in the
[development page](https://jeanmicheldurand.github.io/yamlboard/docs/development/). Agents: read
[AGENTS.md](AGENTS.md).

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) (setup, tests, commits), [ROADMAP.md](ROADMAP.md) (what comes next),
[SECURITY.md](SECURITY.md) (report a vulnerability privately), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
You use yamlboard? Add yourself to [ADOPTERS.md](ADOPTERS.md).
The repository's social preview card is built by `docs/images/social_preview.py`.

## License

MIT: see [LICENSE](LICENSE).
