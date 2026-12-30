---
title: "dbt Charts and yamlboard compared"
description: "dbt Charts lays out dashboards in YAML around SQL, inside or beside a dbt project; yamlboard serves YAML reports that readers regroup themselves. How they differ and when to choose which."
---

# yamlboard and dbt Charts

[dbt Charts](https://github.com/dbt-labs/dbt-charts/blob/main/README.md), from dbt Labs, is "a declarative YAML syntax around SQL for making dashboards". It is the closest tool to
yamlboard: both keep SQL and YAML in Git, and both check the files in CI. They differ in what the YAML says. A dbt Charts board says
**how the page looks**; a yamlboard report says **what a reader may do** with each column.

Read on 2026-12-30, in its public repository: each statement links the file it comes from. Tools change: check before you decide.

| | yamlboard | dbt Charts |
|---|---|---|
| What you write | A YAML file per report: SQL, and a permission per column | A YAML file per board: queries, charts, variables and the layout ([README](https://github.com/dbt-labs/dbt-charts/blob/main/README.md)) |
| What a reader changes | Filters, groups on rows and columns, time grain, measures, chart or pivot, within what the YAML allows | The [variables](https://github.com/dbt-labs/dbt-charts/blob/main/src/dbt_charts/ai/skills/chart/SKILL.md) the author declares: dropdowns, sliders, date ranges that the queries read. Tables also sort and filter in the page ([changelog](https://github.com/dbt-labs/dbt-charts/blob/main/CHANGELOG.md)) |
| dbt | [Drafts a report per model](../how-to/dbt.md) from `manifest.json`; the report then names the table | Boards call `ref()`, use your dbt profile, and `dct impact` lists the boards that read a column ([README](https://github.com/dbt-labs/dbt-charts/blob/main/README.md#using-with-dbt)) |
| Output | A running board; CSV, Excel and offline HTML files | A live board; HTML, PDF, PNG, SVG and JSON files ([README](https://github.com/dbt-labs/dbt-charts/blob/main/README.md#what-this-version-supports)) |
| Sharing with readers | [Your own server](../how-to/docker.md), with [sign-in and rights](../concepts/sign-in.md) in the package | `dct serve` is a "live preview server"; dbt Labs has a platform for hosted boards ([README](https://github.com/dbt-labs/dbt-charts/blob/main/README.md#getting-started)) |
| Databases | DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino, SQLite, files ([what was tested on each](../concepts/datasources.md)) | Athena, BigQuery, ClickHouse, Databricks, PostgreSQL, Redshift, Snowflake, Spark, Trino, DuckDB and files; SQL Server and Fabric are among its extras ([README](https://github.com/dbt-labs/dbt-charts/blob/main/README.md#what-this-version-supports)) |
| Status and licence | 1.x, with a [compatibility promise](../reference/compatibility.md); MIT | 1.0.0 came out on [2026-12-22](https://github.com/dbt-labs/dbt-charts/blob/main/CHANGELOG.md), and its README says beta; [Apache 2.0](https://github.com/dbt-labs/dbt-charts/blob/main/LICENSE) |
| Contributions | Pull requests welcome | Issues welcome, pull requests not accepted: the repository is a mirror ([README](https://github.com/dbt-labs/dbt-charts/blob/main/README.md#contributing)) |

## Choose dbt Charts when

- Your work lives in a dbt project, and a renamed column must show which dashboards it breaks, in the same pull request.
- You design the page: the layout, the text, the theme, and a PDF or an image to send.
- You want a hosted service from the makers of dbt.

## Choose yamlboard when

- Readers ask for the same figures cut another way each week: they regroup, change the grain and pivot without asking you.
- Readers sign in, and each sees only their reports and [their rows](../concepts/row-level-security.md), on your own server.
- Your data is on Oracle, MariaDB or MySQL, which its list does not have.
