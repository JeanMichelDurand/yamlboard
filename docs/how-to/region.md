---
title: "Regional settings: the first day of the week"
description: "board.yml in the reports folder: the first day of the week, by region or on its own. What it changes in the totals, on which databases, and what it leaves alone."
---

# Regional settings

A week starts on Monday, as in ISO 8601. To start it on Sunday or on Saturday, write a `board.yml` in the reports folder, beside
`datasources.yml`:

```yaml
region: en-US
```

!!! warning "This changes totals, not only their looks"
    `region: en-US` alone moves the first day of the week to **Sunday**. Every total by week then counts other days: the
    same chart shows other numbers than the day before. To keep Monday, write it too: `first_day: monday`.

| Key | What it takes |
|---|---|
| `region` | A language and a country: `fr-FR`, `en-GB`, `en-US`, `pt-BR`… A name yamlboard does not know is refused, with the list |
| `first_day` | `monday`, `sunday` or `saturday`. It wins over the region's |

The first day of each region is the one of Unicode's CLDR, which many systems use. It may not be your company's: Portugal's is Sunday
there, for instance. Then write `first_day`.

`yamlboard validate` and `yamlboard run` say the first day when the file is there: `weeks start on Sunday (region: en-US)`. A
mistake in the file stops every command and the board: nothing goes back to Monday without a word.

## What follows it

- Charts, pivots, tables and downloads grouped by week, on reports and dashboards, and their emails.
- The `last_week` of [alerts](alerts.md#periods) and of [readers' alerts](reader-alerts.md).
- `yamlboard sql`, `export`, `check`, `test`, and the dev app when the report's file is in the folder.

A week that does not start on Monday is named by its first day, `2026-03-01`: `2026-W10` is ISO's name for a week from a Monday.

The setting is the board's. A report cannot have its own: two charts of a dashboard would disagree on the same week.

## What does not

- **SQL you wrote.** A `date_trunc('week', …)` in a report's query still starts on Monday, on most databases. Move the date as
  yamlboard does, for a Sunday: `date_trunc('week', day + interval '1' day) - interval '1' day`.
- **Weeks already saved.** A link, a saved view or a dashboard filtered by a click on a week keeps the seven days it had, and
  shows them.
- **The calendar** of a date box starts its week as the reader's browser does.
- **[yamlboard lite](../concepts/lite.md)**, which opens a report without its folder: its weeks are ISO's, and named so.

## On which databases

DuckDB (files and [joined datasources](join-datasources.md) too), PostgreSQL, TimescaleDB, MariaDB, MySQL, Oracle and SQLite.

On Snowflake, Databricks, BigQuery and SQL Server it has not been tried on a real server yet, so yamlboard refuses it: a chart by
week says why, and `yamlboard validate` names the fields. Take `week` out of their `grains`, or keep Monday.
