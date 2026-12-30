---
title: "Regional settings: numbers, dates, currencies and the first day of the week"
description: "board.yml in the reports folder: how the board writes numbers, dates and amounts of money, and the first day of its week. What changes on screen, what changes in the totals, on which databases, and what stays."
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
| `money` | Where the sign of a currency goes, by example: `€1`, `€ 1` or `1 €`. It says where, for every currency, and never which one: see [Currencies](#currencies) |
| `first_day` | `monday`, `sunday` or `saturday` |
| `time_zone` | Where days are counted: `America/New_York`. It changes totals, and `region` never sets it: see [Time zone](time-zone.md) |

A key you write wins over the region's. The regions' habits come from Unicode's CLDR, which many systems use. They may not be your
company's: Portugal's week starts on Sunday there, for instance. Then write `first_day`. India's thousands are grouped by three here,
as the charts cannot all group them by two.

A report can have its own `numbers`, `dates` and `money`, which win over the board's. It cannot have its own first day.

`yamlboard validate` and `yamlboard run` say the first day when the file is there: `weeks start on Sunday (region: en-US)`. A
mistake in the file stops every command and the board: nothing goes back to Monday without a word.

## Numbers and dates

They change what is shown, never a figure: charts and their tooltips, the table of a chart, the pivot, the detail, KPI cards, maps,
graphs, Gantt charts, filters, the date boxes, the figures of dashboards sent by email, and [HTML files](export.md#an-html-file). A month follows the days: `03/2026`.
Without `board.yml`, they follow the [board's language](language.md): in French, `1 234,56` and `31/12/2026`; in English, nothing changes.

- **CSV, JSON and Excel files, addresses and logs do not change**: plain numbers and ISO dates, for programs. An Excel file holds real numbers and dates.
- **A number typed** in a column's search box is read as the board writes it: with `numbers: "1,234.56"`, `1,234` is one thousand two
  hundred and thirty-four. Without a setting it is 1.234, as before.
- **A date typed** there stays `2026-03-04`, as `03/04` would mean two days.
- **A pivot of more than 100,000 cells** shows its numbers and dates plain, without the sign of a currency, and says so: writing each cell
  would hold the page.
- A reader who picks *Separators* in the detail or in a graph keeps their choice.
- **What stays as it is**: `2026-W10` and `2026-Q1`; the names of months that a chart by instant or a Gantt chart writes on its axis; the
  counts in the board's own messages, which follow its language; the messages of alerts.

## Currencies

The currency belongs to the column, so it is written in the report, on the field:

```yaml
result_columns:
  - {name: amount, type: number, currency: EUR, measures: [sum, avg]}
```

The board then writes *€1,234.50*, or *1 234,50 €* where its region or its language does: in the detail, and on the sum, average,
minimum, maximum, median, p90 and p95 of the column, in charts, tooltips, pivots, KPI cards, emailed dashboards and HTML files. A count has no
currency, nor does an [aggregation of your database](aggregations.md): it may return anything.

- **Nothing is converted.** `currency` says what the numbers are. A column that mixes currencies must not have one: convert it in the
  SQL, or give each currency its column.
- **The code** has three letters: `EUR`, `USD`, `CAD`. Euro, dollar, pound, yen, rupee, won, shekel, hryvnia, Turkish lira, dong and real have
  their sign. The others are written by their code, `CAD 12`, so that no two dollars look the same.
- **An axis** has the sign when all its measures share it. With two currencies, or an amount and a count, it has none, and each tooltip has
  its own. The `prefix` or `suffix` you write on an axis wins, and an axis in percent has no sign.
- **What has no sign**: maps, graphs, alerts, the filters' texts, and CSV, JSON and Excel files, which keep plain numbers.

## The first day of the week

What follows it:

- Charts, pivots, tables and downloads grouped by week, on reports and dashboards, and their emails.
- The `last_week` of [alerts](alerts.md#periods) and of [readers' alerts](reader-alerts.md).
- `yamlboard sql`, `export`, `check`, `test`, and the dev app when the report's file is in the folder.

A week that does not start on Monday is named by its first day, `2026-03-01`: `2026-W10` is ISO's name for a week from a Monday.

A report cannot have its own first day: two charts of a dashboard would disagree on the same week. `yamlboard validate` warns of a `first_day`
written in a report, which is ignored.

What does not follow it:

- **SQL you wrote.** A `date_trunc('week', …)` in a report's query still starts on Monday, on most databases. Move the date as
  yamlboard does, for a Sunday: `date_trunc('week', day + interval '1' day) - interval '1' day`.
- **Weeks already saved.** A link, a saved view or a dashboard filtered by a click on a week keeps the seven days it had, and
  shows them.
- **The calendar** of a date box starts its week as the reader's browser does.
- **[yamlboard lite](../concepts/lite.md)**, which opens a report without its folder: its weeks are ISO's, and named so.

### On which databases

DuckDB (files and [joined datasources](join-datasources.md) too), PostgreSQL, TimescaleDB, MariaDB, MySQL, Oracle and SQLite.

On Snowflake, Databricks, BigQuery, SQL Server, Redshift, ClickHouse and Trino it has not been tried on a real server yet, so yamlboard refuses it: a chart by
week says why, and `yamlboard validate` names the fields. Take `week` out of their `grains`, or keep Monday.
