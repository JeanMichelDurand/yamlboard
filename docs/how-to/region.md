---
title: "Regional settings: numbers, dates and the first day of the week"
description: "board.yml in the reports folder: how the board writes numbers and dates, and the first day of its week. What changes on screen, what changes in the totals, on which databases, and what stays."
---

# Regional settings

*1,234.5* or *1.234,5*, *03/04/2026* in March or in April, a week from Sunday or from Monday: write your board's habits in a
`board.yml`, in the reports folder, beside `datasources.yml`:

```yaml
region: en-US
```

!!! warning "This changes totals, not only their looks"
    `region: en-US` alone moves the first day of the week to **Sunday**. Every total by week then counts other days: the
    same chart shows other numbers than the day before. To keep Monday, write it too: `first_day: monday`.

| Key | What it takes |
|---|---|
| `region` | A language and a country: `fr-FR`, `en-GB`, `en-US`, `pt-BR`… A name yamlboard does not know is refused, with the list |
| `numbers` | How a number is written, by example: `"1 234.56"`, `"1,234.56"`, `"1 234,56"`, `"1234.56"`, `"1.234,56"` or `"1'234.56"` |
| `dates` | How a day is written, by example: `"31/12/2026"`, `"31.12.2026"`, `"31-12-2026"`, `"12/31/2026"`, `"2026/12/31"` or `"2026-12-31"` |
| `first_day` | `monday`, `sunday` or `saturday` |

A key you write wins over the region's. The regions' habits come from Unicode's CLDR, which many systems use. They may not be your
company's: Portugal's week starts on Sunday there, for instance. Then write `first_day`. India's thousands are grouped by three here,
as the charts cannot all group them by two.

A report can have its own `numbers` and `dates`, which win over the board's. It cannot have its own first day.

`yamlboard validate` and `yamlboard run` say the first day when the file is there: `weeks start on Sunday (region: en-US)`. A
mistake in the file stops every command and the board: nothing goes back to Monday without a word.

## Numbers and dates

They change what is shown, never a figure: charts and their tooltips, the table of a chart, the pivot, the detail, KPI cards, maps,
graphs, Gantt charts, filters, the date boxes, and the figures of dashboards sent by email. A month follows the days: `03/2026`.
Without `board.yml`, they follow the [board's language](language.md): in French, `1 234,56` and `31/12/2026`; in English, nothing changes.

- **Downloads, addresses and logs do not change**: plain numbers and ISO dates, for programs. An Excel file holds real numbers and dates.
- **A number typed** in a column's search box is read as the board writes it: with `numbers: "1,234.56"`, `1,234` is one thousand two
  hundred and thirty-four. Without a setting it is 1.234, as before.
- **A date typed** there stays `2026-03-04`, as `03/04` would mean two days.
- A reader who picks *Separators* in the detail or in a graph keeps their choice.
- **What stays as it is**: `2026-W10` and `2026-Q1`; the names of months that a chart by instant or a Gantt chart writes on its axis; the
  counts in the board's own messages, which follow its language; the messages of alerts.

## The first day of the week

What follows it:

- Charts, pivots, tables and downloads grouped by week, on reports and dashboards, and their emails.
- The `last_week` of [alerts](alerts.md#periods) and of [readers' alerts](reader-alerts.md).
- `yamlboard sql`, `export`, `check`, `test`, and the dev app when the report's file is in the folder.

A week that does not start on Monday is named by its first day, `2026-03-01`: `2026-W10` is ISO's name for a week from a Monday.

A report cannot have its own first day: two charts of a dashboard would disagree on the same week.

What does not follow it:

- **SQL you wrote.** A `date_trunc('week', …)` in a report's query still starts on Monday, on most databases. Move the date as
  yamlboard does, for a Sunday: `date_trunc('week', day + interval '1' day) - interval '1' day`.
- **Weeks already saved.** A link, a saved view or a dashboard filtered by a click on a week keeps the seven days it had, and
  shows them.
- **The calendar** of a date box starts its week as the reader's browser does.
- **[yamlboard lite](../concepts/lite.md)**, which opens a report without its folder: its weeks are ISO's, and named so.

### On which databases

DuckDB (files and [joined datasources](join-datasources.md) too), PostgreSQL, TimescaleDB, MariaDB, MySQL, Oracle and SQLite.

On Snowflake, Databricks, BigQuery and SQL Server it has not been tried on a real server yet, so yamlboard refuses it: a chart by
week says why, and `yamlboard validate` names the fields. Take `week` out of their `grains`, or keep Monday.
