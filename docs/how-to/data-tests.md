---
title: "Data tests"
description: "Declare assertions on a report's result (not null, unique, accepted values, row count, a SQL condition, what a reader sees) and run them with yamlboard test or the GitHub Action."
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
| `sees: {col: [values]}` | a column holds another value, or a listed value has no row (two tests per column); a NULL is another value, unless the list has `null` | rows with another value; then the listed values without a row |
| `row_count: {min: n, max: n}` | the result has fewer or more rows | the rows are shown, not failures |
| `expression: "<SQL>"` | the condition is false or NULL on a row; it is written on the report's columns and may use `:parameters` | rows that break it |

Columns are written as the report's SQL names them. Each test is one query on the report's SQL as a subquery, so
nothing is read into Python and the datasource does the counting. yamlboard opens a transaction and
rolls it back, except on ClickHouse and Trino, but the SQL runs as written: use a read-only account.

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
follow `check`: `-p NAME=VALUE`, `-p REPORT_ID:NAME=VALUE`, else the default.

## Test what a reader sees

On a report with [row-level security](../concepts/row-level-security.md), or with [`rights`](../concepts/sign-in.md), a
test names the `reader` it runs as:

```yaml
tests:
  - reader: {email: ana@example.com}             # access.yml says what this account gets
    sees: {region: [North]}                      # these regions, all of them and no other
  - reader: {groups: [9a1c2f4e-0000-0000-0000-000000000000], email: sales@example.com}
    sees: {region: [South, East]}
  - reader: {email: nobody@example.com}
    row_count: {max: 0}                          # no rule matches: no rows
  - reader: {values: {regions: [North]}}         # the SQL alone, as `yamlboard sql -r regions=North`
    sees: {region: [North]}
```

```
PASS   sales  as ana@example.com: sees(region)  (0 failing rows)
PASS   sales  as ana@example.com: sees(region), every value  (values listed without a row: 0 of 1)
FAIL   sales  as nobody@example.com: row_count  (1200 rows, wanted max 0)
```

- **An account** (`email`, `domain`, `groups`, `roles`) goes through the `access.yml` of the reports folder, as on the board, so a
  rule granting a region too many fails the test, as does a condition deleted from the SQL. The domain is the
  email's unless you give one. What you write is taken as vouched for by the provider: sign-in itself is not tested.
- **`values`** gives the reader values themselves, by name without `reader_`, and does not read `access.yml`. Give every value the
  report binds, `[]` for none.
- **Any kind of test can name a reader.** All but `row_count` fail when the reader gets no row, where they would prove nothing.
- **A reader the board refuses**, because of `allow` or because they lack the report's `rights`, passes `row_count: {max: 0}` and
  fails any other test.
- `row_count: {max: 0}` also passes on an empty table: write a `sees` for another reader beside it.
- On a report that binds reader values, a test with no `reader` is skipped, with a `SKIP` line and a warning: nobody
  is signed in, so it would run on no rows.

The output names the reader as you wrote them, and only the names of `values`, never what `access.yml` grants. CI logs can
be public: test with a made-up address, a group or a role rather than a real person's email. An address `access.yml` does
not list is enough for a rule on a domain.

## In CI

The [GitHub Action](github-action.md) runs `yamlboard test` after `check` and annotates each failing test on its
report file. Input `tests: "false"` turns it off. With no `tests:` in any report it does nothing.

## Editor

The [JSON Schema](editor.md) offers `tests` and flags an item with no kind or two.

## Not covered

Custom test macros, a warning level that does not fail the run, and a history of results are not part of data tests.
