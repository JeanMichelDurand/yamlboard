---
title: "Row-level security"
description: "Serve one yamlboard report to every audience: access.yml maps a signed-in reader's account to lists of values, the report binds them as :reader_name, and the database returns each reader only their rows."
---

# Row-level security

One report for every audience: each signed-in reader sees only their rows. Without it, the only lever is `rights`,
which shows a whole report or none of it. `access.yml` maps what the reader's account vouches for to named lists of
values, and the report's SQL binds them as `:reader_<name>`. It needs [sign-in](sign-in.md).

```yaml
# reports/access.yml
reader:
  regions:                       # the report binds :reader_regions
    - values: [North]
      emails: [ana@example.com]
    - values: [South, East]
      groups: [9a1c2f4e-0000-0000-0000-000000000000]
    - values: [North, South, East, West]
      roles: [yamlboard.sales-global]  # Entra ID app roles: needs `tenants`, as in `rights`
```

```sql
select order_date, region, amount from sales
where region in (:reader_regions)
```

A reader's list is the union of the `values` of every rule that matches them. A rule matches as `rights` do (`emails`,
`domains`, `groups`, `roles`), trusting only what the provider vouches for (see
[What the board trusts](sign-in.md#what-the-board-trusts)). One value is built in: `:reader_email`, the reader's
trusted email, alone (none when the provider did not vouch for one). Names are lower-case identifiers, and `email`
cannot be defined.

## What the report may do with a reader value

- A reader value is only ever a list inside `IN (:reader_x)` or `NOT IN (:reader_x)`; the report does not load
  otherwise. Each value becomes its own bind (`IN (:reader_x_0, :reader_x_1)`), never SQL text, on every database.
- It is not a parameter: a parameter named `reader_…` is refused, and nothing a reader controls (the page address, a
  form, a saved view, a dashboard file) can set one.
- Keep it a plain `AND` condition of the `WHERE`. Wrapped (`coalesce(… in (:reader_regions), true)`, `… is not true`,
  an `or`), it can give a reader with no values every row. The report's author is trusted, as with any SQL.

## No match, no rows

A reader no rule matches gets **no rows**, never all of them: the list is empty and `IN (NULL)` matches nothing. The
report says so: "Your account gives you no rows in this report."

## A share line

[`view.share`](views.md#a-share-line) lists values in the YAML, and a reader's rows may not hold them all. The page
does not name the missing ones: it says how many ("2 of its values are not in these rows"), leaves them out of the
picker and of the line's default name, and a saved view does not write them. As long as the reader does not change the
values, the line, the saved view included, follows the report's list; once changed, it is the reader's own.

Two things still show what you write: the `label`, which every reader sees, and a dashboard's JSON file, which holds
the values its author picked, for whoever downloads or edits it.

If none of the listed values is in a reader's rows, the picker is empty and the line stays at 0%: the reader cannot
take it away, except by picking a value and removing it.

## Checks and limits

| Case | `yamlboard validate` | Board |
|---|---|---|
| The report uses `:reader_x`, the folder has no `access.yml` | error | not listed, sidebar warning |
| `:reader_x` is not defined in `access.yml` (and is not `email`) | error | refused when opened |
| `:reader_x` used outside `IN (…)` | error | the report does not load |
| One `:reader_x` holds more than 1,000 values | | refused when opened |
| The dev app, yamlboard lite | | refused: no signed-in reader |
| [`yamlboard export`](../how-to/export.md) | | refused (exit 4): no signed-in reader |

- Results are cached per query and binds, so one reader's rows are never served to another.
- A report that [joins several datasources](../how-to/join-datasources.md) binds `:reader_x` in each source that needs
  it. The rows loaded for one reader serve only readers with the same values.
- A request to an [API](../how-to/rest-api.md#a-readers-own-rows) sends `:reader_x` as a value: the API filters, not
  yamlboard. A reader without a value gets no row, and nothing is sent.
- Dashboards and saved views run the report with the same reader's values; neither can set one.
- The [run log](../how-to/run-log.md) writes the values as `<reader value>`, since they are the reader's email or
  entitlements. When such a query fails, it keeps [the error's code, not its text](../how-to/run-log.md#a-query-with-reader-values).

## Test it

A report's `tests` can say what a given reader must see, and `yamlboard test` or the GitHub Action fails when a change
to the SQL or to `access.yml` breaks it: [Test what a reader sees](../how-to/data-tests.md#test-what-a-reader-sees).

This filters in the SQL yamlboard sends. Database-side security (PostgreSQL row-level security policies, Snowflake row
access policies) is complementary and unchanged.

[`examples/rls/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/rls) is a complete folder:
`access.yml`, a report and its tests, its datasources.
