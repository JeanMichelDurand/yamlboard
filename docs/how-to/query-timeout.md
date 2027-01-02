---
title: "Limit the time of a query"
description: "Stop a slow report: the timeout of a datasource in datasources.yml, what the reader sees, and how each database applies it (DuckDB, PostgreSQL, Snowflake, Databricks, BigQuery, Redshift, SQL Server, Oracle, MariaDB, MySQL, ClickHouse, Trino, SQLite)."
---

# Limit the time of a query

By default yamlboard waits for a query as long as the database works on it. A `timeout` on the datasource stops it:

```yaml
# datasources.yml
default: "duckdb:///data/warehouse.duckdb"      # no limit
ops:
  url: "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/ops"
  timeout: 30s
  cache: 10m
```

Write a duration, as for [`cache`](cache.md): `30s`, `2m`, or a bare number of seconds. A day is the longest. `off`, `0` or
no `timeout`: no limit.

The limit is for each query, not for a page: a report runs several. It applies on the board, dashboards included, and to
`yamlboard export`, `alert`, `check` and `test`. `yamlboard dev` on a connection you typed has none.

In place of the result, the reader sees:

> The database could not run this report: stopped after 30 s, the longest a query may take here: a
> shorter period or more filters may make it faster

The failure is not cached: the next visit runs the query again. A command fails as it does for any query the database
refuses, with the same exit code, and its message says where the limit is set. An alert's check counts as failed: what
its channels were last told stays as it is. The [run log](run-log.md) has the
query, under its run id, and what the database said.

Without a limit too, a query that nobody waits for any more is stopped on PostgreSQL, DuckDB and SQLite: about 2 seconds after its reader asked
for something else or closed the tab. On the other databases it goes on to its end, or to the limit.
The board reads this from Streamlit, tried with 1.61, 1.64 and 1.69. On a version that does not say it, the run log has one line about it, and queries go on to their end. So do they
with Streamlit's option `runner.fastReruns` off, when the page is asked for something else.
If a database does not answer when it is told to stop a query, the other stops for the same database and account wait, and their queries go on to their
limit: one more reason to set a `timeout`.

## What each database does

| Database | How the query is stopped | Tried on a server |
|---|---|---|
| DuckDB, Excel, SQLite | yamlboard interrupts it | yes |
| PostgreSQL, TimescaleDB | `statement_timeout`, set for the transaction only: nothing is left on a connection that PgBouncer lends to others | yes (PostgreSQL 17) |
| MariaDB | `max_statement_time` of the session | yes (11.4) |
| MySQL | `max_execution_time` of the session: for a `SELECT` | yes (8.4) |
| Oracle | the driver's `call_timeout`: it counts each exchange with the server, so rows that keep coming can take longer in all | yes (18c, 23ai) |
| ClickHouse | `max_execution_time`, sent with each query | yes (26.8, 25.8) |
| Trino | `query_max_run_time` of the session, waiting in the queue included | yes (484, 443) |
| Snowflake | `STATEMENT_TIMEOUT_IN_SECONDS` of the session, waiting in the warehouse's queue included; a lower limit of the warehouse wins | no |
| Databricks SQL | `STATEMENT_TIMEOUT` of the session, which wins over the warehouse's | no |
| BigQuery | the job's `job_timeout_ms`: past it BigQuery "might attempt to stop the job", in its documentation's words | no |
| Amazon Redshift | `statement_timeout` of the session, waiting in the queue included; a lower limit of the workload management wins | no |
| SQL Server, Azure SQL | the query timeout of `pyodbc` | no |

- The time to open the connection does not count, nor the wait for a DuckDB file's other queries, which run one at a time.
- On PostgreSQL, MariaDB, MySQL, ClickHouse and Trino, a lower limit already set on the account, on the server or in the URL stays, and the
  reader then sees the database's own message. On Snowflake, one set on the warehouse stays when it is lower, but one set
  on the account or the user is replaced; on Databricks, `timeout` replaces the warehouse's and the workspace's, lower
  ones too: write it no higher than theirs.
- On Oracle, the driver asks the server to stop. Our 18c test server did not answer: the driver waited for the limit a
  second time, then dropped the connection. The reader gets the same message, after twice the limit, and the server may go on
  with the query for a while. For a limit that the server enforces, use Oracle's Resource Manager. Not tried on 19c.
- On ClickHouse, an account with `readonly = 1` accepts no limit but its own: see [a read-only account](clickhouse.md#a-read-only-account).
- On Oracle and SQL Server, the limit is the driver's: one the server applies itself still stops the query when it comes
  first. How BigQuery combines the job's limit with a project's default is not known here: write it no higher.
- A report that [joins several datasources](join-datasources.md) applies each one's limit to its source. The SQL that joins
  the rows gets the longest of them.
- An API has [its own `timeout` and `total_timeout`](rest-api.md).
