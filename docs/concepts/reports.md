---
title: "Report files"
description: "What a yamlboard report YAML file holds: the SQL, its parameters and ranges, the result columns and their rights, and the view a report opens on."
---

# Report files

A report is a YAML file: a SQL query, and for each column of its result what a reader may do with it. The board
offers only that, and the query builder refuses anything else, even when called directly.

```yaml
id: sales
title: Sales
datasource: default              # a name from datasources.yml
parameters:                      # bound into the SQL as :name
  - {name: start, type: date, required: true, label: From}
  - {name: end,   type: date, required: true, label: To}
ranges:                          # shown as one period: This month, Last 12 months, … or two dates
  - {start: start, end: end}
rules:
  - {param: start, other: end, rule: max_days, value: 366}
sql: |
  select order_id, order_date, region, amount
  from orders
  where order_date between :start and :end
result_columns:                  # the columns of the SQL result, and what users may do with each
  - name: order_date
    type: date
    filterable: true
    groupable_rows: true
    grains: [month, week, day]   # the time buckets users can pick
  - name: region
    filterable: true
    groupable: true              # rows and columns
    colors: {North: "#2a78d6", South: "#eb6834"}
  - name: amount
    type: number
    filterable: true
    measures: [sum, avg, median]
  - name: order_id
    measures: [count_distinct]
view:                            # what the report opens on
  rows: [order_date]
  grains: {order_date: month}
  columns: [region]
  measures: [{field: amount, aggregation: sum}]
  chart: line
```

## The parts

| Key | What it does |
|---|---|
| `id`, `title`, `description` | Identity. The sidebar lists reports by folder, then title: a report in a sub-directory shows as `audit - Cost`. Hidden directories are skipped |
| `owner`, `tags`, `deprecated` | Who answers for the report, words to find it by, and whether to stop using it: see [below](#owner-tags-and-deprecated-reports) |
| `datasource` | A connection of `datasources.yml` (see [Datasources](datasources.md)) |
| `sources` | Instead of `datasource`: a query on each of several datasources, or a request to an [API](../how-to/rest-api.md), joined by `sql`. See [Join several datasources](../how-to/join-datasources.md) |
| `sql` | The query. Its columns are the result columns. `:name` binds a parameter; write `cast(:name as date)`, not `:name::date` |
| `snippets` | SQL to reuse in `sql`, inserted by `{{ snippet('name') }}`: see [Reuse SQL with snippets](../how-to/snippets.md) |
| `parameters`, `ranges`, `rules` | Values bound into the SQL; two dates entered as one period; limits such as `max_days`, a guard that keeps a query from scanning too much data (checked in the board and again before any SQL runs) |
| `result_columns` | What readers may do with each column: see [Fields and filters](fields.md) |
| `view` | What the board opens on: see [Views and charts](views.md) |
| `map`, `graph`, `gantt` | The fields that offer the Map, Graph and Gantt views |
| `rights` | Who may see the report: see [Sign-in and rights](sign-in.md) |
| `translations` | Its title, description and labels in another language, for who reads the board in it: see [Language](../how-to/language.md#a-reports-own-texts) |

Every key, its type and default: the [report YAML reference](../reference/report-yaml.md).

## Owner, tags and deprecated reports

```yaml
owner: Finance data team, finance-data@example.com
tags: [finance, monthly]
deprecated: Use Sales by region instead.    # or true
```

- `owner` is free text under the title. Every reader who may see the report sees it: name a team rather than a person.
- `tags` are shown beside it. As soon as a report has one, the sidebar offers a *Tags* filter above the list: with
  several tags picked, it lists the reports that have any of them. The report you have open stays in the list. Case does
  not count.
- `deprecated` shows a warning on the report and a mark on its dashboard charts, and puts the report last in the list. It
  still opens and runs, links included. To hide a report, use `active: false`.

None of them changes who may see a report: that is [`rights`](sign-in.md).

## Names and case

A field's `name` matches its SQL column ignoring case: `orderDate` finds `ORDERDATE`, `orderdate` or a quoted
`"OrderDate"`, whatever the database does with unquoted names. Before querying, yamlboard reads the real column names
and reports a field with no column, or two columns that differ only by case. Output keys (the table, the CSV and
JSON downloads) are case-sensitive: always the `name` as written in the YAML. A measure is named
`<aggregation>_<name>`, such as `sum_amount`.

## Checking a report

```bash
yamlboard validate reports/                       # every file: unknown or unused :parameters, duplicate names,
                                                  # a view that uses a field in a way the field does not allow
yamlboard sql reports/sales.yml -p start=2026-01-01 -p end=2026-06-30 --dialect postgresql   # the SQL of the default view
```

Older files written with the French key names (`mapping`, `filtrage`, `agregationLigne`, `customParameters`, …) load
unchanged; the reference lists each older name beside its key.
