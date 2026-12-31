---
title: "SQL snippets shared by several reports"
description: "Write a piece of SQL once and insert it in several yamlboard reports: snippets in the report file or in snippets/*.sql, with arguments."
---

# Reuse SQL with snippets

A snippet is a named piece of SQL. `{{ snippet('name') }}` in a report's `sql` is replaced by its text when the
report loads, before anything runs.

## Shared by every report

Put one file per snippet in `snippets/`, at the top of the reports folder. The file's name is the snippet's:

```sql
-- reports/snippets/paid_orders.sql
select order_id, order_date, region, amount
from orders
where status = 'paid' and order_date between :start and :end
```

```yaml
# reports/sales.yml
parameters:
  - {name: start, type: date, required: true}
  - {name: end,   type: date, required: true}
sql: |
  with paid as (
    {{ snippet('paid_orders') }}
  )
  select order_date, region, amount from paid
```

A report in a sub-directory calls the same files. A snippet's `:name` binds a parameter of the report that calls it,
which must declare it. So does a `:reader_name` ([row-level security](../concepts/row-level-security.md)).

A snippet holds SQL. To share a source of a [joined report](join-datasources.md#share-them-between-reports), such as a
request to an API, use `snippets/sources.yml`.

## In one report

```yaml
snippets:
  euros: "round({{ amount }} / 100.0, {{ digits }})"
sql: |
  select region,
         {{ snippet('euros', amount='o.price_cents', digits=2) }} as price,
         {{ snippet('euros', amount='o.tax_cents', digits=2) }} as tax
  from orders o
```

A report's own snippet is used instead of a shared one of the same name.

## Arguments

- In the snippet, `{{ amount }}` is the argument `amount`. Every argument must be given, and none that the snippet
  does not use.
- A value is quoted text or a number. Text is inserted as written, as SQL: `amount='o.price_cents'` is a column,
  `region="'North'"` a string. Double a quote to write it inside the same quotes.
- Inside quotes in the snippet (`interval '{{ days }} days'`), a quote in the value is doubled for you.
- A snippet may call another one, and pass an argument on by its name:
  `{{ snippet('euros', amount=amount, digits=0) }}`.

Arguments are fixed in the file. A value the reader picks is a [parameter](../concepts/reports.md), always bound.

One query takes at most 10,000 calls, 50 calls one inside another, and 10,000,000 characters of snippets, counted again each time a snippet goes
into another one.

Calls in SQL comments are left alone, and so is any other `{{ … }}`. A call inside quotes is an error.

## Errors

`yamlboard validate` reports a call it cannot expand with the line of the report file, then the line of the snippet
when the problem is inside one. Write `sql: |`: in the other YAML styles, only the line where `sql` starts is known.

```text
error  reports/sales.yml: line 9: no snippet 'paid_order' (known: paid_orders)
error  reports/tax.yml: line 4: snippets/a.sql line 2: snippets/b.sql line 1: snippets call each other in a cycle: a -> b -> a
```

`yamlboard sql reports/sales.yml …` prints the SQL with its snippets expanded. For one file, `snippets/` is looked for
beside the nearest `datasources.yml` above it, else beside the file.

The dev app and yamlboard lite open a report on its own, without its folder: they expand the report's `snippets:`,
not the files of `snippets/`.
