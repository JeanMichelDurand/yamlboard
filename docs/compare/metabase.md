---
title: "yamlboard and Metabase"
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
| Row-level access | `access.yml`, in the open-source package ([RLS](../concepts/row-level-security.md)) | [Row and column security](https://www.metabase.com/docs/latest/permissions/row-and-column-security) is only available on its Pro and Enterprise plans, per its docs |
| Licence | MIT | The Open Source edition is [AGPL](https://www.metabase.com/terms); paid editions are commercial ([editions](https://www.metabase.com/llms.txt)) |
| Databases | DuckDB, PostgreSQL, Snowflake, Oracle, MariaDB/MySQL, SQLite, files | See [its documentation](https://www.metabase.com/docs/latest/) |

## Choose Metabase when

- Many people should build their own questions without writing SQL, with the graphical query builder.
- You want what a BI server gives that yamlboard does not offer, such as its dashboards' subscriptions, which its docs
  list.

## Choose yamlboard when

- Reports are code: reviewed, versioned, validated in CI.
- A report's author, not each reader, decides which columns can be filtered, grouped or summed.
- You want sign-in and row-level security without a paid edition, and the whole thing as one Python package, a
  [Docker image](../how-to/docker.md) or an executable.
