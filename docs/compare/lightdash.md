---
title: "Lightdash and yamlboard compared"
description: "Lightdash is a BI platform on a semantic layer defined in dbt or YAML; yamlboard serves one SQL report per YAML file. How they differ and when to choose which."
---

# yamlboard and Lightdash

[Lightdash](https://github.com/lightdash/lightdash/blob/main/README.md) is a BI platform on a semantic layer: you define metrics, dimensions, joins and access rules once, in your dbt
project or in Lightdash's own YAML, and people explore them, build charts and dashboards, or ask an AI agent. Both tools let a reader pick
only what an author defined. Lightdash defines it for **a whole model of your data**; yamlboard for **one report at a time**.

Read on 2026-12-30, in its public repository: each statement links the file it comes from. Tools change: check before you decide.

| | yamlboard | Lightdash |
|---|---|---|
| What you write | A SQL query per report, and a permission per column | Metrics and dimensions on [tables built from dbt models](https://github.com/lightdash/mintlify-docs/blob/main/semantic-layer/tables.mdx), or in [Lightdash YAML without dbt](https://github.com/lightdash/mintlify-docs/blob/main/start.mdx) |
| What a reader does | Filters, groups, grain and measures of the report | Picks metrics and dimensions of a table in the [Explore view](https://github.com/lightdash/mintlify-docs/blob/main/explore/explore-view.mdx). That takes the Interactive Viewer role; a Viewer sees charts and dashboards ([roles](https://github.com/lightdash/mintlify-docs/blob/main/workspace-admin/roles.mdx)) |
| Charts and dashboards as files | Yes: the files are the only source | Yes, by choice: [content as code](https://github.com/lightdash/mintlify-docs/blob/main/workflow/content-as-code.mdx), edited in the interface or in Git |
| Row-level access | [`access.yml`](../concepts/row-level-security.md) and a bound parameter in the SQL | [`sql_filter` with user attributes](https://github.com/lightdash/mintlify-docs/blob/main/workspace-admin/user-attributes.mdx#row-filtering-with-sql_filter) on the model |
| Hosting | Your own server, [Docker](../how-to/docker.md) or [Kubernetes](../how-to/kubernetes.md) | Its cloud, which it [recommends for most teams](https://github.com/lightdash/mintlify-docs/blob/main/self-host/lightdash-cloud-vs-self-hosted.mdx), or your own server |
| Databases | DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino, SQLite, files ([what was tested on each](../concepts/datasources.md)) | BigQuery, Snowflake, Redshift, Databricks, Postgres, Trino, ClickHouse, Athena, Microsoft Fabric, DuckDB and others ([list](https://github.com/lightdash/mintlify-docs/blob/main/integrations/connect-project.mdx)) |
| Licence | MIT, all of it | MIT, but for the [enterprise folder](https://github.com/lightdash/lightdash/blob/main/LICENSE); [enterprise features](https://github.com/lightdash/mintlify-docs/blob/main/self-host/enterprise-features.mdx) such as AI agents need a licence key |

## Choose Lightdash when

- You use dbt, and "revenue" must have one definition that every chart shares. yamlboard has no semantic layer: two reports that each
  write the sum can disagree. [Snippets](../how-to/snippets.md) share SQL, not metrics.
- People should build and save new charts on any table, not only explore the reports they are given.
- You want a hosted service, or an AI agent that answers from your metrics.

## Choose yamlboard when

- You have SQL queries, not a semantic layer, and want them explorable this week.
- Your database is Oracle, SQL Server or MariaDB/MySQL, which its list does not have.
- You want something small to run: a board can start with a folder and no database of its own.
