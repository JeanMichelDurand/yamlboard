---
title: "Apache Superset and yamlboard compared"
description: "Apache Superset is a full BI platform with a no-code chart builder and a SQL editor; yamlboard serves SQL reports declared in YAML. How they differ and when to choose which."
---

# yamlboard and Apache Superset

[Apache Superset](https://github.com/apache/superset/blob/master/README.md) calls itself "a modern data exploration and data visualization platform". It has a no-code interface to
build charts, a web SQL editor, a light semantic layer, roles, caching and an API. It does far more than yamlboard. yamlboard does one
part of that work, from files.

Read on 2026-12-30, in its public repository: each statement links the file it comes from. Tools change: check before you decide.

| | yamlboard | Superset |
|---|---|---|
| Where reports live | YAML files, in your repository | In Superset, made in its web interface; dashboards, charts and datasets can be [exported and imported](https://github.com/apache/superset/blob/master/docs/admin_docs/configuration/importing-exporting-datasources.mdx) |
| Who builds a chart | The report's author, in SQL and YAML | Anyone with the rights, with the no-code interface or the SQL editor ([README](https://github.com/apache/superset/blob/master/README.md#why-superset)) |
| What a reader changes | Filters, groups, grain and measures, within what the YAML allows | Dashboard [filters and cross-filters](https://github.com/apache/superset/blob/master/docs/docs/using-superset/creating-your-first-dashboard.mdx), and [Drill by](https://github.com/apache/superset/blob/master/docs/admin_docs/security/security.mdx) for those with the right |
| Row-level access | [`access.yml`](../concepts/row-level-security.md), a file reviewed with the reports | [Row Level Security filters](https://github.com/apache/superset/blob/master/docs/admin_docs/security/security.mdx#row-level-security), set in its Security menu |
| Alerts and emails | [Alerts](../how-to/alerts.md) in the report's YAML, [dashboards by email](../how-to/send-dashboards.md) as tables | [Alerts and reports](https://github.com/apache/superset/blob/master/docs/admin_docs/configuration/alerts-reports.mdx) by email, Slack or webhook, as PDF, image, CSV or Excel; off by default, and they need a headless browser |
| Databases | DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino, SQLite, files ([what was tested on each](../concepts/datasources.md)) | "Nearly any SQL database": those with a Python driver and a SQLAlchemy dialect ([README](https://github.com/apache/superset/blob/master/README.md#supported-databases)) |
| Licence | MIT | [Apache 2.0](https://github.com/apache/superset/blob/master/LICENSE.txt) |

## Choose Superset when

- People should build their own charts without writing SQL or YAML.
- You need many chart types, a SQL editor in the browser, or a database that yamlboard does not read.
- Someone will run it as a platform for many teams.

## Choose yamlboard when

- Reports are code: written in files, reviewed in a pull request, checked by [`yamlboard validate`](../how-to/ci.md).
- What a reader may filter, group or sum should stand in the same file as the SQL, and be reviewed with it.
- You want to leave Superset: [how to move](../how-to/migrate-superset.md).
- You want one Python package or one [Docker image](../how-to/docker.md). A board can run with no database of its own.
