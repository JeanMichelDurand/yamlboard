---
title: "Use ClickHouse with yamlboard"
description: "Connect yamlboard to ClickHouse: the clickhouse extra, the clickhousedb URL, a read-only account and its settings, time zones, exact medians and what differs from other databases."
---

# ClickHouse

```bash
pip install "yamlboard[clickhouse]"               # clickhouse-connect, ClickHouse's own driver
```

```yaml
# reports/datasources.yml
ch: "clickhousedb://reporting:${CLICKHOUSE_PASSWORD}@clickhouse:8123/sales"
cloud: "clickhousedb://reporting:${CLICKHOUSE_PASSWORD}@abc123.eu-west-1.aws.clickhouse.cloud:8443/sales?secure=true"
```

The driver speaks HTTP: port 8123, or 8443 with `secure=true`, not the native 9000. The last part is the database
where the SQL's unqualified table names are looked up.

## A read-only account

ClickHouse has no transaction to roll back: only the account keeps a report's SQL from writing. Give it `SELECT` on what the
reports read, and nothing else:

```sql
CREATE USER reporting IDENTIFIED BY '…' SETTINGS readonly = 2, max_memory_usage = 10000000000;
GRANT SELECT ON sales.* TO reporting;
```

**`readonly = 2`, not `1`.** Both refuse every write. With `1`, ClickHouse also refuses any setting sent with a query, and
yamlboard sends these when it needs them:

| Setting | When | With `readonly = 1` |
|---|---|---|
| `session_timezone = 'UTC'` | The server or the account has another time zone | Queries fail, and say so |
| `transform_null_in = 0` | The account has it at `1` | The same: with `1`, a [reader without values](../concepts/row-level-security.md) would see the rows that belong to nobody |
| `max_execution_time` | The datasource has a [`timeout`](query-timeout.md); `timeout_overflow_mode = 'throw'` with it if the account says `break` | The same, unless the account has a lower one of its own |

So `readonly = 1` works on a server in UTC, with no `timeout` in `datasources.yml` and `max_execution_time` set on the account.

## What differs

- **Names are case-sensitive** in the SQL. A field still finds its column when only the case differs.
- **Periods are UTC's**, also for a `DateTime('Asia/Tokyo')` column. In the report's own SQL, `toDate(at)` on such a column is
  the day in Tokyo: write `toDate(at, 'UTC')`.
- **`median` is exact**, as on PostgreSQL: yamlboard uses `quantileExactInclusive`, which keeps every value of a group in memory.
  ClickHouse's own `median()` is an estimate on large groups. A median of a `Decimal` is computed as a `Float64`.
- **A sum of no row is empty**, as on the other databases, where ClickHouse says 0. That is for the measures yamlboard
  writes: `sum()` in the report's own SQL stays ClickHouse's.
- **A `LEFT JOIN` in the report's SQL** gives 0 or an empty text where there is no match, not NULL: that is ClickHouse's default.
  End the query with `SETTINGS join_use_nulls = 1` for NULL.
- **The result is read whole** into memory before the board shows it. yamlboard's queries are limited in rows; a source of a
  [joined report](join-datasources.md) loads up to its `max_rows`.
- Values are bound by the server (`{name:String}`), never written into the SQL, and travel in the body of the request. The
  server's own `system.query_log` shows them.
- When a query with [row-level security](../concepts/row-level-security.md) values fails, the run log keeps the code of
  ClickHouse's error, with its name for the usual ones, not its message, which can quote the values.

## Tested on

ClickHouse 26.8 and 25.8, single servers, in containers; CI runs 26.8. **Not tried** on ClickHouse Cloud, on a cluster (`Distributed`
tables, several replicas behind a load balancer) or through a proxy such as chproxy.
