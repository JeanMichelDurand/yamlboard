---
title: "yamlboard compared with Superset, Metabase, Grafana and other BI tools"
description: "How yamlboard differs from Apache Superset, Metabase, Lightdash, Grafana, Rill, dbt Charts, Evidence, Redash and plain Streamlit, and when to pick which. Each claim links its source."
---

# yamlboard compared with other tools

yamlboard is for one job: a team writes SQL reports as YAML files, and readers explore them on a board, on exactly the
fields each report allows, nothing else. These pages say how that differs from nine tools people compare it with.
We make yamlboard, so read them with that in mind: each claim about another tool links its documentation or repository, and each page says
when the other tool is the better choice. The tools change; check them before you decide.

| | What you write | Who explores | Form |
|---|---|---|---|
| **yamlboard** | A YAML file per report: SQL, and per column what a reader may filter, group, bucket by time or aggregate | Readers, on the fields the YAML allows | A Streamlit board; queries run in your database |
| [Metabase](metabase.md) | Questions and dashboards in its web interface, graphical or SQL | People using its query builder or SQL, within its permissions | A web application |
| [Apache Superset](superset.md) | Charts and dashboards in its web interface, no-code or SQL | People building charts, within their roles, and readers of the dashboards, with their filters | A web application |
| [Lightdash](lightdash.md) | Metrics and dimensions, in dbt or its own YAML | People picking metrics and dimensions | A web application, hosted or your own |
| [Grafana](grafana.md) | Panels in its web interface, or as code | Readers of the dashboards, with their variables | A web application for monitoring |
| [Rill](rill.md) | SQL models, metrics and dashboards in YAML | Readers slicing those metrics | A local tool, and a hosted service to share |
| [dbt Charts](dbt-charts.md) | A YAML file per dashboard: SQL, charts, layout | Readers of the dashboards, with their variables | A command-line tool, and a hosted service to share |
| [Evidence](evidence.md) | Markdown pages with SQL and components | Readers of the published pages | A server you run, or a hosted service |
| [Redash](redash.md) | SQL queries, visualised and put on dashboards in its web interface | Readers of the dashboards | A web application |
| [Streamlit](streamlit.md) | A Python app | Whatever the app offers | Python; yamlboard is itself a Streamlit app |

Two smaller tools keep dashboards as code too (read on 2026-12-30):

- [sqldash](https://github.com/dylan-murray/sqldash/blob/main/README.md), one YAML file per dashboard, shared metrics, an editor in the browser and an MCP server, runs on each
  person's machine with their own credentials: a good choice for people who all have access to the database.
- [DAC](https://github.com/bruin-data/dac/blob/main/README.md), by Bruin, writes dashboards in YAML or TSX with a semantic layer, and can
  [build them](https://github.com/bruin-data/dac/blob/main/docs/commands/build.md) into static HTML: a good choice when you want dashboards made by code, or already use Bruin.

## What yamlboard decides for you

- **The YAML is the contract.** A field either allows a filter, a group or an aggregate, or the board does not offer it
  and the query builder refuses it, even when called directly. Reports are reviewed in a pull request, checked by
  [`yamlboard validate` and `check`](../how-to/ci.md), and kept with the code.
- **Everything runs in the database.** The report's SQL becomes a subquery; filters are bound parameters. Only an
  aggregated result or one page of rows comes back.
- **Rights are part of the files.** [Sign-in](../concepts/sign-in.md) and [row-level security](../concepts/row-level-security.md)
  are in the MIT-licensed package (sign-in needs its `auth` extra), not in a paid edition.

## What yamlboard does not try to be

- A visual query builder: a report author writes the SQL.
- A semantic layer: a measure belongs to one report. If every report must share one definition of revenue, look at Lightdash or Rill.
- A tool for sources beyond DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino, SQLite, InfluxDB, Neo4j, ArangoDB, REST APIs and files
  ([what was tested on each](../concepts/datasources.md)).
- A publishing system: it serves reports to readers who can reach the board. [`yamlboard export`](../how-to/export.md)
  writes CSV, Excel and HTML for a scheduler, and people can ask for [a dashboard by email](../how-to/send-dashboards.md), as tables: no PDF, no image.

If those are what you need, the tools above may suit you better.
