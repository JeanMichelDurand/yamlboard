---
title: "Use PostgreSQL with yamlboard"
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

In a report, bind parameters as `:name`, and write `cast(:name as date)`, not `:name::date`. A report that shows
`pg_active_session_history` (the pgsentinel extension) by wait event type is in
[`examples/reports/postgresql/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/reports/postgresql).

```bash
yamlboard dev --url "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/warehouse"   # browse and draft
yamlboard run reports
```
