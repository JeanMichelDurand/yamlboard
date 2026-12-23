---
title: "Data tests"
description: "Declare assertions on a report's result (not null, unique, accepted values, row count, a SQL condition) and run them with yamlboard test or the GitHub Action."
---

# Data tests

A report can state what its result must satisfy. `yamlboard test` runs each assertion on the report's datasource and
fails when one breaks, so a CI job catches a duplicated key or an unexpected value before a reader does.

```yaml
id: sales
sql: select order_id, region, amount from orders
tests:
  - not_null: [order_id, region, amount]
  - unique: [order_id]
  - accepted_values: {region: [North, South, East, West]}
  - row_count: {min: 1}
  - name: no negative amount
    expression: amount >= 0
```

Each item has one kind and an optional `name`. An expression may end in a `-- comment`.

| Kind | Fails when | Counted |
|---|---|---|
| `not_null: [cols]` | a column holds a NULL (one test per column) | rows with a NULL |
| `unique: [cols]` | the columns together appear more than once; rows with a NULL in them are not compared | key values repeated |
| `accepted_values: {col: [values]}` | a column holds another value; a NULL is for `not_null` (one test per column) | rows with another value |
| `row_count: {min: n, max: n}` | the result has fewer or more rows | the rows are shown, not failures |
| `expression: "<SQL>"` | the condition is false or NULL on a row; it is written on the report's columns and may use `:parameters` | rows that break it |

Columns are written as the report's SQL names them. Each test is one query on the report's SQL as a subquery, so
nothing is read into Python and the datasource does the counting. yamlboard never writes: every run is rolled back.

## Run them

```bash
yamlboard test reports/                      # every report that declares tests
yamlboard test reports/ --select sales       # one report (repeat --select)
yamlboard test reports/ -p start=2026-01-01 -p sales:end=2026-06-30
```

```
PASS   sales  not_null(order_id)  (0 failing rows)
FAIL   sales  unique(order_id)  (3 failing rows)
FAIL   sales  row_count  (0 rows, wanted min 1)
```

The exit code is 1 when a test fails, or errors (a missing column is a failed test with its reason). Parameters
follow `check`: `-p NAME=VALUE`, `-p REPORT_ID:NAME=VALUE`, else the default. A report that binds
[row-level security](../design/row-level-security.md) reader values is skipped, with a `SKIP` line and a warning:
tested as a reader with no values it returns no rows, and every test but `row_count` would pass on nothing.

## In CI

The [GitHub Action](github-action.md) runs `yamlboard test` after `check` and annotates each failing test on its
report file. Input `tests: "false"` turns it off. With no `tests:` in any report it does nothing.

## Editor

The [JSON Schema](editor.md) offers `tests` and flags an item with no kind or two.

## Not covered

Custom test macros, a warning level that does not fail the run, and a history of results are not part of data tests.
