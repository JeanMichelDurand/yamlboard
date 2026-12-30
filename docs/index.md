---
title: "yamlboard documentation"
description: "yamlboard serves SQL reports declared in YAML as a self-service Streamlit dashboard, on DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server/Azure SQL, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino and SQLite. Guides, concepts and reference."
---

# yamlboard

**SQL reports declared in YAML, served as a self-service Streamlit dashboard.** Write a query and say, per column,
what readers may do with it; yamlboard gives them a chart, a pivot and a table they can filter and aggregate, on the
fields the report allows, and nothing else. Open source (MIT), Python.

![A YAML report goes in, a dashboard comes out: the dev app edits a report, the board draws it, a JSON file lays out a dashboard](images/demo.gif)

![A yamlboard report: a weekly line chart of sales split by region, with its filters, grouping and measures](images/report.png)

- **The YAML is the contract.** Each field says whether it can be filtered, grouped on rows or columns, bucketed by
  time (minute, hour, day, …), or aggregated (sum, avg, median, …). The board offers only those, and the query
  builder refuses anything else, even when called directly.
- **Everything runs in the database.** The report's SQL becomes a subquery; filters become a `WHERE` clause, groups
  a `GROUP BY` clause. Values are always bound parameters. Nothing is loaded into memory beyond the aggregated
  result or one page of rows.
- **Your database and your files.** DuckDB (CSV, Parquet, JSON and log files included), PostgreSQL, Snowflake, Databricks SQL,
  BigQuery, SQL Server/Azure SQL, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino and SQLite. Snowflake, Databricks SQL,
  BigQuery, SQL Server and Redshift have not been run on a real service yet:
  [what was tested on each](concepts/datasources.md). A new database means one small class in `dialects.py`.
- **Sign-in with Microsoft Entra ID or Google**, and each reader sees only the reports their account's roles,
  groups or domain allow.

## Where to start

| You want to | Read |
|---|---|
| Go from a database URL to a first report | [Quickstart](quickstart.md) |
| Understand what a report file holds | [Report files](concepts/reports.md), then [Fields and filters](concepts/fields.md) |
| Connect your database | The how-to of [DuckDB](how-to/duckdb.md), [PostgreSQL](how-to/postgresql.md), [Snowflake](how-to/snowflake.md), [Databricks SQL](how-to/databricks.md), [BigQuery](how-to/bigquery.md), [SQL Server](how-to/sql-server.md), [Oracle](how-to/oracle.md), [MariaDB/MySQL](how-to/mariadb.md), [Amazon Redshift](how-to/redshift.md), [ClickHouse](how-to/clickhouse.md), [Trino](how-to/trino.md) or [SQLite](how-to/sqlite.md) |
| Serve the board to others | [Run in Docker](how-to/docker.md), [Sign-in and rights](concepts/sign-in.md), [Security guide](concepts/security.md) |
| Look up a key | [Report YAML reference](reference/report-yaml.md) |
| Compare it with Superset, Metabase, Lightdash, Grafana, Rill, dbt Charts, Evidence, Redash or Streamlit | [Compared with](compare/index.md) |
| Try a ready-made report pack | The [examples gallery](how-to/gallery.md), opened in one click from lite |
| Do one useful thing in ten minutes | The [blog](blog/index.md) |
| See what comes next | The [roadmap](https://github.com/JeanMichelDurand/yamlboard/blob/main/ROADMAP.md) |
| Try it with nothing installed | [yamlboard lite](https://jeanmicheldurand.github.io/yamlboard/), in your browser: your file stays on your machine |

## The three programs

- **`yamlboard run DIR`**, [the board](concepts/board.md): serves the reports of a folder to their readers, with
  [dashboards](concepts/dashboards.md).
- **`yamlboard dev`**, [the dev app](concepts/dev-app.md): the report writer's tool. Browse a database or open a
  file, test a query, draft the report's YAML and see it as its readers will.
- **`yamlboard lite DIR`**, [yamlboard lite](concepts/lite.md): the dev app's file side as a static site, run in
  the browser tab on DuckDB-WASM.

Source, issues and releases are on [GitHub](https://github.com/JeanMichelDurand/yamlboard); the package is on
[PyPI](https://pypi.org/project/yamlboard/).
