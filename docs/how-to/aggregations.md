---
title: "Your database's own aggregates"
description: "Declare an aggregate function of PostgreSQL, Oracle or DuckDB in a yamlboard report, so readers pick it next to sum, avg and count."
---

# Your database's own aggregates

A company often has its own aggregate in the database: a weighted margin, a trimmed mean, a volume at 15 °C. A report
declares it under `aggregations`, and its readers pick it next to sum, avg and count.

```yaml
id: sales
title: Sales
datasource: warehouse
sql: select region, order_date, margin from sales.orders
result_columns:
  - {name: region, groupable: true, filterable: true}
  - {name: order_date, type: date, groupable_rows: true, grains: [month]}
  - {name: margin, type: number, label: Margin}
aggregations:
  trimmed_mean:                      # its name in this file, in saved views and in links
    function: finance.trimmed_mean   # its name in the database
    label: Trimmed mean              # what the board shows: "Trimmed mean of Margin"
    fields: [margin]
view:
  rows: [order_date]
  chart: line
  measures: [{field: margin, aggregation: trimmed_mean}]
```

The function takes **one argument**, the field's values, and returns **one number**. It works on PostgreSQL
(TimescaleDB too), Oracle and DuckDB; on another database the report does not open, and says why.

## Name the function

`function` is `name` or `schema.name`. yamlboard checks that it is an identifier and quotes it: it is never pasted into
the SQL as text. Each part is folded as the database folds a name without quotes (lower case on PostgreSQL, upper case
on Oracle). For a function created with quotes, quote the part too:

```yaml
    function: finance."TrimmedMean"
```

An Oracle function inside a package has three parts with its schema, which is not accepted: create a synonym or a
standalone function.

The result's column is named after both the aggregation and the field (`trimmed_mean_margin`). PostgreSQL cuts a name
at 63 bytes, and Oracle refuses one past 128: a report whose names are longer together does not open, and says which to
shorten.

## Say where it applies

- `fields: [margin, cost]` names the fields.
- `types: [number]` is every shown field of the type.

A field that lists its `measures` offers only what it lists: add the function's name to the list. A field named in
`fields` whose list leaves it out is an error; one reached through `types` is left as it is.

`returns: integer` says that the result is a whole number; the default is `number`. No other type is accepted.

## What readers can do with it

Pick it as any measure: in the board, on both chart engines, in dashboards, saved views, links and exports. An
[alert](alerts.md) measures it with `measure: {field: margin, aggregation: trimmed_mean}`; a name that is not declared, or
a field that does not offer it, is an error when the report loads. A reader only picks from the
report's list: a name that comes from a link or a saved view and is not on it is dropped.

## Say whether its results add up

Some charts add their parts: the slices of a pie make a whole, a stack has a height. That is right for a function whose
results add up as a sum's do (a volume at 15 °C), and wrong for a mean. Only you know which yours is:

```yaml
    additive: true    # the results of the parts add up to the whole's
```

It is then drawn on every chart, on the [map](../concepts/views.md) and under the share line, and reads 0 where there is no
row when the chart's empty values are `zero`. Without it (the default), these are refused, with a message in place of the
chart:

| Not drawn | Use |
|---|---|
| Pie, donut and percent charts | Column, bar, line |
| Stacked columns or bars, and areas, with a split | Column, bar or line with a split |
| Stacked columns or bars of several measures, when it is one of the bars | Column or bar, or give it a line |
| The share line, the map | |

`p90` and `p95` never add up: the same charts are refused for them. The other standard aggregations are treated
otherwise. The board draws `avg`, `min`, `max`, `median` and `count_distinct` on a pie or a stack when a reader asks for
it, and the total and the shares it then shows are sums of averages, which mean nothing. Everyone knows that an average
does not add up; nobody can tell from its name what a function of your own does, so yamlboard asks. Of these, the share
line refuses all (it draws `count` and `sum`), and the map `median` and `count_distinct`.

A report whose `view` opens on one of these charts does not load. Nor does a report with
[`sources`](join-datasources.md) that declares `aggregations`: it is computed in DuckDB, in memory, which has none of your
databases' functions. Call the function in a source's `sql` instead.

[Data tests](data-tests.md) check rows, not measures: they do not use it.

## Check it before you publish

Run `yamlboard check` before readers get the report, and in CI. The database does not always refuse a function that does
not aggregate, such as `sqrt`: when a reader groups by the measure's own field, it runs, and shows the function of
each value as if it were a total. Only `check` finds the mistake every time.

`yamlboard check` runs each declared function once, on every field that offers it, even when the view does not use it. It
fails when the function is missing, when the login may not run it, when it does not aggregate, or when it returns
something else than `returns`:

```
aggregations.trimmed_mean (finance.trimmed_mean): …function finance.trimmed_mean(numeric) does not exist
```

Each function reads the report's whole result once, so on a large table `check` takes as many more reads as there are
functions. With `--probe-only` it runs on no row: a missing function or right still fails, a wrong type of result does
not show.

## Create one

### PostgreSQL

```sql
create aggregate finance.product(numeric) (sfunc = numeric_mul, stype = numeric, initcond = 1);
grant usage on schema finance to reporting;
grant execute on function finance.product(numeric) to reporting;
```

### Oracle

An aggregate is a type that implements `ODCIAggregate`, and a function that uses it:

```sql
create function finance.product(x number) return number aggregate using finance.product_t;
/
grant execute on finance.product to reporting;
```

### DuckDB

A macro whose body aggregates, kept in the database file:

```sql
create macro finance.geo_mean(x) as exp(avg(ln(x)));
```
