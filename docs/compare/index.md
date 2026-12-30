---
title: "yamlboard compared with Metabase, Evidence, Redash and Streamlit"
description: "How yamlboard differs from Metabase, Evidence, Redash and plain Streamlit, what each is for, and when to pick which. Each claim about another tool links its documentation."
---

# yamlboard compared with other tools

yamlboard is for one job: a team writes SQL reports as YAML files, and readers explore them on a board, on exactly the
fields each report allows, nothing else. These pages say how that differs from four tools people compare it with.
Each claim about another tool links its documentation; the tools change, so check them before you decide.

| | What you write | Who explores | Form |
|---|---|---|---|
| **yamlboard** | A YAML file per report: SQL, and per column what a reader may filter, group, bucket by time or aggregate | Readers, on the fields the YAML allows | A Streamlit board; queries run in your database |
| [Metabase](metabase.md) | Questions and dashboards in its web interface, graphical or SQL | People using its query builder or SQL, within its permissions | A web application |
| [Evidence](evidence.md) | Markdown pages with SQL and components | Readers of the published pages | A static site ([docs](https://docs.evidence.dev/)) |
| [Redash](redash.md) | SQL queries, visualised and put on dashboards in its web interface | Readers of the dashboards | A web application |
| [Streamlit](streamlit.md) | A Python app | Whatever the app offers | Python; yamlboard is itself a Streamlit app |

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
- A tool for sources beyond DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server, Oracle, MariaDB/MySQL, Amazon Redshift (not yet run on a real service), ClickHouse, Trino, SQLite and files.
- A publishing system: it serves reports to readers who can reach the board. [`yamlboard export`](../how-to/export.md)
  writes CSV and Excel for a scheduler; there is no email subscription.

If those are what you need, the tools below may suit you better.
