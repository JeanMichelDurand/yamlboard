---
title: "Redash and yamlboard compared"
description: "Redash is a SQL query editor with visualisations and dashboards; yamlboard serves SQL reports declared in YAML, with permissions per column. How they differ and when to choose which."
---

# yamlboard and Redash

[Redash](https://github.com/getredash/redash) is, per its README, for SQL users who explore, query, visualize and share
data from any data source; it says it supports more than 35 SQL and NoSQL data sources, and is released under the
[BSD-2-Clause licence](https://raw.githubusercontent.com/getredash/redash/master/LICENSE). Its documentation is linked
from the README.

| | yamlboard | Redash |
|---|---|---|
| Unit of work | A report file: SQL plus what readers may do with each column | A query, visualised, put on dashboards ([README](https://github.com/getredash/redash)) |
| Where it lives | YAML files in your repository | Its web interface |
| What a reader can change | Filters, groups, grain and measures on the fields the YAML allows | What the query's author exposes |
| Data sources | DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino, SQLite, files ([what was tested on each](../concepts/datasources.md)) | More than 35, per its README |
| Licence | MIT | BSD-2-Clause |

yamlboard's repository has an [example](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/redash) that
migrates one of its reports to Redash: two queries, a chart and a dashboard, created through Redash's API.

## Choose Redash when

- Your sources go beyond the databases and files listed above.
- Analysts write SQL and share the result as a query with a chart, without a file and a pull request in between.

## Choose yamlboard when

- A reader should explore a result, not only see it: group it, split it, change the grain, and the report's author has
  said which fields allow it.
- Reports are reviewed in pull requests and validated in CI, and sign-in and row-level rights come from files (sign-in needs the `auth` extra).
