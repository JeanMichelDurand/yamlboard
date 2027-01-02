---
title: "PostgreSQL with yamlboard"
description: "Connect yamlboard to PostgreSQL: the postgres extra, the datasource URL, a read-only account and a report on pg_activity."
---

# PostgreSQL

```bash
pip install "yamlboard[postgres]"                 # psycopg 3
```

```yaml
# reports/datasources.yml
warehouse: "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/warehouse"
```

`${PGPASSWORD}` is read from the environment of the process running yamlboard, so no password is written in the file.
In the dev app, a JDBC URL works too: `jdbc:postgresql://host:5432/db?user=rep&password=${PGPASSWORD}`.

Create a read-only role for the board:

```sql
create role reporting login password '…';
grant connect on database warehouse to reporting;
grant usage on schema public to reporting;
grant select on all tables in schema public to reporting;
```

yamlboard rolls back every transaction and runs each session in UTC, but the report SQL runs as written: the
account's rights are what limits it.

With the `psycopg` driver, no statement is prepared on the server: PostgreSQL may plan a prepared one without looking at its values, and a
pooler may hand the next one to another server. `?prepare_threshold=5` at the end of the address asks for it. What is not a whole number counts as none.

In a report, bind parameters as `:name`, and write `cast(:name as date)`, not `:name::date`. A report that shows
`pg_active_session_history` (the pgsentinel extension) by wait event type is in
[`examples/reports/postgresql/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/reports/postgresql).

## TimescaleDB

TimescaleDB is a PostgreSQL extension: connect to it with the same extra and URL. Hypertables and continuous
aggregates are queried as tables and views, and the dev app's table list leaves out TimescaleDB's own schemas, its
chunks among them.

When the database has the extension, a `timestamp` field grouped by any period uses `time_bucket` instead of
`date_trunc`, with the same results (UTC, weeks starting on Monday or on the board's [first day](region.md)). On 10 million rows over a year, grouping by hour,
day or week took 40 to 50 % less time, by month, quarter or year 23 % less; on compressed chunks, 14 to 31 % less
(TimescaleDB 2.32.3 on PostgreSQL 17, 2026-12-24). `date` fields keep `date_trunc`, and so do months, quarters and years before TimescaleDB 2.8, whose `time_bucket`
refuses them. Tested on 2.7.2, 2.8.0 and 2.32.3; older versions have not been.

The read-only role above also needs `select` on the continuous aggregates of its schema, which
`grant select on all tables` includes for those that exist.

```bash
yamlboard dev --url "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/warehouse"   # browse and draft
yamlboard run reports
```
