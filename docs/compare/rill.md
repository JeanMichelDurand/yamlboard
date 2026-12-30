---
title: "Rill and yamlboard compared"
description: "Rill is BI as code on fast engines such as DuckDB and ClickHouse, shared through Rill Cloud; yamlboard serves SQL reports in YAML from your own server. How they differ and when to choose which."
---

# yamlboard and Rill

[Rill](https://github.com/rilldata/rill/blob/main/README.md) is BI as code: SQL models, metrics and dashboards in SQL and YAML files, on
engines made for analysis such as DuckDB and ClickHouse. Its [explore dashboards](https://github.com/rilldata/rill/blob/main/docs/docs/developers/build/dashboards/explore.md) let people
slice, filter and compare the measures and dimensions that you defined, and [pivot them](https://github.com/rilldata/rill/blob/main/docs/docs/guide/dashboards/explore/pivot.md): the same idea as yamlboard's reports.

Read on 2026-12-30, in its public repository: each statement links the file it comes from. Tools change: check before you decide.

| | yamlboard | Rill |
|---|---|---|
| What you write | A SQL query and a permission per column | Models in SQL, then a [metrics view](https://github.com/rilldata/rill/blob/main/docs/docs/developers/build/metrics-view/metrics-view.md) (dimensions, measures) and dashboards in YAML |
| Where queries run | In your database | In an [analysis engine](https://github.com/rilldata/rill/blob/main/docs/docs/developers/build/connectors/olap/olap.md): your own (ClickHouse, Databricks, Druid, BigQuery, Snowflake and others), or a built-in one that [your data is loaded into](https://github.com/rilldata/rill/blob/main/docs/docs/developers/build/connectors/data-source/data-source.md) |
| Large data | As fast as your database answers | Built for it: it aims at answers in [under a second](https://github.com/rilldata/rill/blob/main/docs/docs/developers/get-started/why-rill.md) |
| Sharing with readers | Your own server, with sign-in in the package | [Rill Cloud](https://github.com/rilldata/rill/blob/main/docs/docs/developers/deploy/cloud-vs-developer.md), its hosted service. Rill Developer runs on your machine and is "not meant to be used as a standalone tool" |
| Row-level access | [`access.yml`](../concepts/row-level-security.md) | [Access policies](https://github.com/rilldata/rill/blob/main/docs/docs/developers/build/metrics-view/security.md) in YAML, for rows and also for columns |
| Licence and price | MIT, nothing to pay | [Apache 2.0](https://github.com/rilldata/rill/blob/main/LICENSE.md) for the code; Rill Cloud has [paid plans](https://github.com/rilldata/rill/blob/main/docs/docs/developers/other/plans.md) after a trial |

## Choose Rill when

- You have hundreds of millions of rows and want each click to answer at once.
- You want to load and model the data in the same tool, from files, a bucket or a warehouse.
- A hosted service suits you. Some readers may see a measure and others not: a yamlboard field is the same for every reader of a report.

## Choose yamlboard when

- The data must stay on your servers, and so must the board.
- Your reports read the database you already have, Oracle, SQL Server or PostgreSQL say, with nothing to copy.
- You need a [Gantt chart, a map or a graph](../concepts/views.md) from the same short file.
