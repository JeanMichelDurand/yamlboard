---
title: "Fields and filters"
description: "What each result column of a yamlboard report allows: filtering, grouping, time grains and measures, and how filters combine."
---

# Fields and filters

Each entry of `result_columns` names a column of the SQL result and what a reader may do with it.

| Key | Allows |
|---|---|
| `filterable: true` | Filtering on the field |
| `groupable_rows`, `groupable_columns` | Grouping rows by it, splitting columns by it. `groupable: true` sets both |
| `grains` | The time buckets of a date or timestamp field (see [Dates, times and grains](time.md)) |
| `measures` | The aggregations a reader may pick: `count` and `count_distinct` on any field; `sum`, `avg`, `min`, `max`, `median`, `p90`, `p95` on `integer` and `number` fields only. Not listed: all of these the type allows, but `p90` and `p95` (see [Measures](#measures)). A row count (`*`) is always available |
| `currency` | The currency of its amounts, by its code (`EUR`): its sign goes with them. An `integer` or `number` field only (see [Currencies](../how-to/region.md#currencies)) |
| `local_time` | On a `timestamp` whose column holds the time of the board's [time zone](../how-to/time-zone.md), not UTC |
| `visible`, `label`, `exclude` | Shown in the detail table, its name, left out altogether |
| `colors` | A value's colour in a chart, keyed by the value as text (`CPU: "#00cc00"`, `"(empty)"` for NULL) |

Types: `string`, `integer`, `number`, `boolean`, `date`, `timestamp`. A number named as an identifier (`id`,
`customer_id`, `uuid`, …) is best left to `count_distinct`: summing it means nothing.

The type is what the report says of the column; the database may hold something else, as a text in a column declared
`number`. A chart, a pivot or a card that needs those numbers then names the field in its place, never the value, and
the rest of the page and the other charts of a dashboard are drawn; an export stops, an alert fails, and
[`yamlboard check`](../how-to/ci.md) reports it. Turn the column into a number in the report's SQL (a cast, or NULL where
it is not one), or declare the field `type: string`. In an emailed dashboard, that chart says that it cannot be shown, and
the log names the field. Grouping by such a field needs no number, so `yamlboard check` only warns: Vega-Lite draws the
texts among the numbers on an axis and refuses them as a split or in a pie; Plotly refuses the chart in each case.

## Measures

A field that lists no `measures` offers every aggregation its type allows, but `p90` and `p95`. To offer fewer, or these
two, list them; `measures: []` offers none.

- A `visible: false` field offers only what it lists. This is not access control: a reader can still add the column to
  the detail table. `exclude: true` leaves a field out altogether.
- A database without a median (MariaDB and MySQL, BigQuery, SQL Server, a SQLite without its percentile functions)
  offers none on such a field.
- `p90` and `p95` are the 90th and 95th percentiles: 90% of the rows are at that value or below. They are exact, and
  computed in proportion between two rows, as the median is; a database without a median has neither, and a report that
  lists one there is refused. As a median, they cannot be added up from their parts: a total is computed from the rows
  again, the map does not draw them, and [a pie, a percent chart or a stack](../how-to/aggregations.md#say-whether-its-results-add-up)
  says so in place of the chart.
- A report can add an aggregate function of its own database to these, under `aggregations`: see
  [Your database's own aggregates](../how-to/aggregations.md).

## Filters

Five kinds, each with its negation but `period`:

| Filter | Fields | SQL |
|---|---|---|
| `in` / `not_in` | any; the board offers it on text, integer and boolean fields | `col IN (…)` / `col NOT IN (…)` |
| `between` / `not_between` | date, timestamp and number fields; either bound may be left open | `col BETWEEN … AND …` |
| `period` | date and timestamp fields: one of `last_hour` (timestamps only), `last_day`, `last_7_days`, `last_month`, `last_3_months`, `last_year`, which end now, or `yesterday`, `this_month`, `this_year`, which are whole | `col BETWEEN … AND …` |
| `is_null` / `not_null` | any (*Empty* in the board) | `col IS NULL` / `col IS NOT NULL` |
| `contains` / `not_contains` | text fields: one text, any case; `%` and `_` are plain characters | `CAST(col AS VARCHAR) ILIKE '%…%'`, or `lower(…) LIKE lower(…)` |

How they combine:

- Filters on **different fields** must all match (`AND`).
- On **one field**, inclusions are alternatives: `region in (North)` plus `region in (South)` is
  `region IN (North, South)`. Exclusions all apply: `in (a, b, c)` plus `not_in (b)` keeps `a` and `c`.
- `is_null` is an inclusion like any other, `not_null` an exclusion. Without them, an exclusion keeps NULL rows
  (`NULL NOT IN (…)` alone would drop them silently).
- A date as the upper bound on a `timestamp` field keeps the whole of that day; so does a `date` field on Oracle, whose
  `DATE` has a time of day.
- A `period` is kept by its name, in the file, a saved view, a link: its two bounds are computed on every run, so it
  never goes stale. Days are UTC days, and on a `date` field both ends are whole days: `last_7_days` is today and the
  7 days before. `last_year` is the last 12 months. `this_month` runs from its first day to its last, so it holds rows dated
  later than today, if there are any. In the board a period and other dates of the same field replace each other.
- A number typed in a column's search box of the detail takes a comma as the decimal mark: `1,234` is read as 1.234. Type
  `1234`, or set the board's [`numbers`](../how-to/region.md#numbers-and-dates): it is then read as the board writes it.

```yaml
view:
  rows: [order_date]
  filters:
    - {field: order_date, op: period, values: [last_7_days]}
```

## Ranges: let yamlboard apply the period

`where ts between :start and :end` with two date parameters loses the end day after midnight. Name the field in the
range instead and leave the parameters out of the SQL:

```yaml
parameters:
  - {name: start, type: date, required: true}
  - {name: end,   type: date, required: true}
ranges:
  - {start: start, end: end, field: sample_time}   # the SQL does not mention :start or :end
```

The range becomes a `WHERE` around the report's SQL, which the database pushes into it. Keep the parameters in the
SQL when it aggregates or limits rows before the range should apply.
