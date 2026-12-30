---
title: "Metabase and yamlboard compared"
description: "Metabase is a business intelligence server with a graphical query builder; yamlboard serves SQL reports declared in YAML. How they differ and when to choose which."
---

# yamlboard and Metabase

[Metabase](https://www.metabase.com/docs/latest/) describes itself as an open-source business intelligence platform: you
ask questions about your data, or embed it in your own application. It includes
[a graphical query builder](https://www.metabase.com/docs/latest/questions/query-builder/editor) that lets people
build charts step by step, besides SQL.

| | yamlboard | Metabase |
|---|---|---|
| Where reports live | YAML files, in your repository | Its web interface |
| Who builds a question | The report's author: SQL and a permission per column | People using its graphical query builder or SQL |
| Row-level access | `access.yml`, in the MIT-licensed package ([RLS](../concepts/row-level-security.md)) | [Row and column security](https://www.metabase.com/docs/latest/permissions/row-and-column-security) is only available on its Pro and Enterprise plans, per its docs |
| Licence | MIT | Its [repository](https://github.com/metabase/metabase) says the Open Source edition is AGPL and the commercial editions have their own licence |
| Databases | DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino, SQLite, files ([what was tested on each](../concepts/datasources.md)) | See [its documentation](https://www.metabase.com/docs/latest/) |

## Choose Metabase when

- Many people should build their own questions without writing SQL, with the graphical query builder.

## Choose yamlboard when

- Reports are code: reviewed, versioned, validated in CI.
- A report's author, not each reader, decides which columns can be filtered, grouped or summed.
- You want sign-in and row-level security in the MIT-licensed package (sign-in needs its `auth` extra), as one Python package, a
  [Docker image](../how-to/docker.md) or an executable.
