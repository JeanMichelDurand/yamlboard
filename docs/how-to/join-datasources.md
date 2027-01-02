---
title: "Join several datasources in one report"
description: "One yamlboard report on several databases: a query per datasource under sources, joined in DuckDB, with parameters, row-level security, limits and column types."
---

# Join several datasources in one report

The time log is in MySQL, the projects are in Oracle, and the report needs both. Give the report `sources:`: one query
per datasource. Each runs in its own database; yamlboard loads their rows into an in-memory DuckDB, a table each, and
the report's `sql` joins them there.

```yaml
id: project_costs
title: Project costs
parameters:
  - {name: start, type: date, required: true}
  - {name: end,   type: date, required: true}
sources:
  logged:                        # the table's name in `sql` below
    datasource: timelog          # a name of datasources.yml
    sql: |
      select project_id, sum(hours) as hours
      from time_entry
      where day between :start and :end
      group by project_id
  projects:
    datasource: business
    sql: select id, name, budget from project where status = 'open'
sql: |
  select p.name, p.budget, l.hours
  from projects p
  left join logged l on l.project_id = p.id
result_columns:
  - {name: name, label: Project, groupable: true}
  - {name: budget, type: number, measures: [sum]}
  - {name: hours, type: number, measures: [sum]}
```

- A source's `sql` is in the SQL of its own database. The report's `sql` is always DuckDB's, and reads the sources
  only: no file, no other database.
- `sources` replaces the report's `datasource`: a report has one or the other.
- Everything else is as in any report: fields, views, dashboards, `check`, `test`, `alert`, `export`.
- When a source fails, an alert is not checked: it writes to nobody, and
  [`operations`](alerts.md#channels) is told which source failed.

[`examples/sources/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/sources) is a complete folder
that runs without a server.

A source can also be a [REST API](rest-api.md), [ServiceNow](servicenow.md), [GraphQL](graphql.md),
[InfluxDB](influxdb.md), [Neo4j](neo4j.md) or [ArangoDB](arangodb.md): it has a `request` in place of `sql`. The rest of this page holds for it too, except that its columns are typed in the request's `fields`.

## Share them between reports

When several reports read the same sources, write these once, in `snippets/sources.yml`, by table name as under
`sources:`:

```yaml
# reports/snippets/sources.yml
tickets:
  datasource: tracker
  request: {path: /tickets, fields: [id, title, team]}
logged:
  datasource: timelog
  sql: select ticket, sum(hours) as hours from entry group by ticket
```

```yaml
# reports/open_tickets.yml
sources: shared
sql: select team, count(*) as tickets from tickets group by team
```

The report is then the same as one that lists all these sources itself: limits, cache, parameters and reader values work
alike. A parameter that a shared source binds must be declared by each report that shares them.

- **Every shared source is loaded, even by a report that reads one of them.** So the reports of a dashboard share one
  load, and an API is asked once for all of them, as long as they have the same `cache` and parameter values. It also
  means that **one source that is down stops all these reports**. Keep there what most of them need.
- A report takes all the shared sources, or lists its own: not both.
- A source's `sql` may call the [snippets](snippets.md) of the folder, not those of a report.
- A mistake in the file is reported once, under its name, with the reports it stops.
- The dev app and yamlboard lite open a report without its folder: they refuse it, and say so.

## Aggregate in the source, not after

Every row a source returns is loaded into the board's memory. Filter and group in its `sql`, where the database does it
best. A source fails, and the report says which one, when it returns:

- more than 200,000 rows. A source's own `max_rows` changes this limit;
- more than 100 MB. This one is fixed, and so is the next;
- more than 300 MB together with the report's other sources.

Rows are never cut: a total on part of the rows would be wrong without a sign of it.

**Memory of the server.** Rows take more memory than their size: loading three sources of 87 MB each took the process
from 159 MB to 783 MB, about 2.4 times the rows. Loaded rows are kept up to 300 MB for all readers together, and
beyond it while they are in use, 10 seconds after the last query. So count, for each reader who opens such a report
at the same moment with rows of their own, 2.4 times the size of these rows.

## Parameters and reader values

`:start` binds the report's parameter in any source, and in the report's `sql`. `:reader_<name>` binds the signed-in
reader's values ([row-level security](../concepts/row-level-security.md)), in a source too:

```yaml
sources:
  projects:
    datasource: business
    sql: select id, name, budget from project where region in (:reader_regions)
```

Put the condition in every source that holds rows a reader may not see. Loaded rows serve only readers with the same
values.

## Column types

Types come from the values: numbers, dates, timestamps (in UTC), texts. Two cases need help, with `types`:

- **SQLite** has no date type: its dates arrive as text.
- **A column with no value at all**, or a source with no row. The database's own type is used where the driver gives
  it. SQLite's does not: the column is a text, and `sum()` of it fails.

A column holds one kind of value: numbers beside texts, or `true` beside `1`, are an error. So is a whole number that
would be rounded (past 2^53, beside floating-point values): cast the column in the source's `sql`.

**Oracle**: a `TIMESTAMP WITH TIME ZONE` column is refused, because Oracle's driver drops its zone. Select it in UTC:
`sys_extract_utc(opened_at) as opened_at`.

```yaml
sources:
  logged:
    datasource: app            # sqlite:///app.db
    sql: select project_id, day, hours from entry
    types: {day: date, hours: number}
```

`types` takes `string`, `integer`, `number`, `boolean`, `date` and `timestamp`. A value that does not fit is an error,
an empty text is NULL. Two sources often name the same thing with two types: cast one in the join, as in
`on l.project_id = cast(p.id as integer)`.

Oracle and Snowflake give unquoted names in upper case. DuckDB ignores case, so `p.name` finds `NAME`.

## How long the rows are kept

The loaded rows follow the report's [`cache`](cache.md), as a result does. Changing a filter, a grouping or a chart
queries the loaded rows, not the databases. Changing a parameter that a source binds loads the sources again, and so does the
refresh button, for the reader who presses it. Viewers on the same auto-refresh interval share one load.

With a [version of the data](cache.md#read-again-when-the-data-changes) on every source, the rows are loaded again when one of them changes, and a longer `cache` can be
written.

Without a `cache` of its own, the report takes the shortest one of its datasources. Loaded rows always serve for
10 seconds at least, so that a page loads them once: also with `cache: off`, and with `--cache-ttl 0`.

## A time limit

A database's [`timeout`](query-timeout.md) stops its source past it, and the page names the source. The SQL that joins the
rows gets the longest `timeout` among them.

## Try it

```bash
yamlboard check reports -p start=2026-01-01 -p end=2026-06-30     # runs the sources and the join
yamlboard sql reports/project_costs.yml -p start=2026-01-01 -p end=2026-06-30   # each query, and the join's
yamlboard dev --yaml reports/project_costs.yml     # finds the datasources.yml beside it; or --datasources FILE
```

`check` loads the sources even with `--probe-only`: the join cannot be checked without their columns.
In the [run log](run-log.md), each source has its own run, and the report's runs name them.

## Limits

- [yamlboard lite](../concepts/lite.md) refuses these reports: a browser cannot reach the databases.
- Sources load one after the other, and all of them again when a parameter one of them binds changes.
- Tested with MariaDB, PostgreSQL, Oracle, ClickHouse, Trino, SQLite and DuckDB sources on real databases, and with a stand-in API on
  the same machine. **Never tried on a real
  Snowflake, Databricks, BigQuery, Redshift or SQL Server**: there, check the types of a source that returns no row.
