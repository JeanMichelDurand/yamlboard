# Row-level security: one report, each reader's rows

Status: built on `feature/rls`, for yamlboard 1.4.0. Builds on sign-in (`access.yml`, 1.3).

## Goal

One report serves every audience. What the signed-in reader's account vouches for becomes bound SQL values, so the
database returns each reader only their rows. Before this, the only lever was `rights`: a whole report, shown or not.

## access.yml: reader values

```yaml
reader:                      # named lists of values; a report binds them as :reader_<name>
  regions:
    - values: [EMEA]
      domains: [eu.example.com]
    - values: [EMEA, APAC]
      roles: [yamlboard.sales-global]
```

A reader's `regions` is the union of the `values` of every rule that matches them. A rule matches as `rights` do
(`emails`, `domains`, `groups`, `roles`), through the same `Reader` and the same trust rules (69a601a): an email
only when the provider vouches for it, app roles and the Entra sign-in name only from a tenant `tenants` lists.
`roles` in a rule needs `tenants`, as in `rights`. One built-in value, `email`, is the reader's trusted email
(none when the provider did not vouch for one). Names are lower-case identifiers; `email` is not definable.

## The report

```sql
SELECT region, amount FROM sales WHERE region IN (:reader_regions)
```

- `:reader_<name>` is a reader value, never a declared parameter: a parameter named `reader_…` is refused.
- It may appear only as `IN (:reader_x)` or `NOT IN (:reader_x)`. The schema refuses any other use, so a list is
  never compared with `=` and never reaches the SQL text.
- The author writes it as a plain condition of the `WHERE`, joined with `AND`. The schema checks the form
  `IN (:reader_x)`, not where it sits: `coalesce(region in (:reader_regions), true)`, `… IS NOT TRUE`, an `OR`
  or a column of the `SELECT` would undo the fail-closed rule below. The report author is trusted, as with any SQL.
- At build time each `:reader_x` becomes one bind per value, `IN (:reader_x_0, :reader_x_1)`, like the multi-value
  filters (`query._in`). Every database we support binds those. An empty list becomes `IN (NULL)`: true for no row,
  on every dialect, so a reader with no matching rule gets **no rows** (fail closed).

## Where the values come from, and the one way in

The board computes the values in `gate` from the ID token (`Access.reader_values`) and keeps them in the session,
next to the rights. They reach the query builder as `ReaderValues`, a tuple type. `coerce_parameters` accepts a
`reader_` key only when its value has that type, which a URL, a form, a saved view or a dashboard file cannot
produce: they hold strings and lists. Every other `reader_` key is an unknown parameter and refused.
A report that names a reader value with none given raises `NotAllowed`: never all rows.

## Refusals

| Case | `validate` | Board |
|---|---|---|
| Report uses `:reader_x`, folder has no `access.yml` | error | report not listed, sidebar warning |
| `:reader_x` not defined in `access.yml` (and not `email`) | error | refused when opened (`NotAllowed`) |
| `:reader_x` used outside `IN (…)` | error (schema) | report does not load |
| Reader signed in, no rule matches | - | the report shows no rows, and says "Your account gives you no rows in this report." |
| The dev app, yamlboard lite, `yamlboard sql` | - | refused: no signed-in reader |

## The run log

The log keeps every statement's binds; a reader value's are written `<reader value>`: they are the reader's email
or entitlements, and `yamlboard fetch` copies the log elsewhere. Their number shows in the SQL.

## Cache isolation

The board caches results on `(url, sql, binds)` and column names on `(url, report, params)`. The reader's values
are in the binds and the params, and their count in the SQL, so two readers never share an entry. A test runs the
same report for two readers through the cached functions and checks each gets their own rows.

## Dashboards and saved views

A dashboard cell and a saved view are a report plus settings: they go through `coerce_parameters` with the same
session values, so the same rules hold. Neither can carry a reader value: a `reader_` key in one is refused.

## Future work

- Reader values typed by hand in the dev app, to try a report as a given reader (it refuses reader reports instead).
- Values from arbitrary claims (e.g. a custom `region` claim): only the trusted identity maps to values, so a
  provider-side claim cannot grant rows unless `access.yml` says so.
- Database-side security (PostgreSQL RLS policies, Snowflake row access policies): complementary, unchanged.
