---
title: "Use Trino with yamlboard"
description: "Connect yamlboard to Trino: the trino extra, the URL of a catalog, a read-only account, the time limit, exact medians, time zones and what was tested."
---

# Trino

```bash
pip install "yamlboard[trino]"                    # trino, the project's own Python client
```

```yaml
# reports/datasources.yml
trino: "trino://reporting:${TRINO_PASSWORD}@trino.example.com:443/hive/sales"
local: "trino://reporting@localhost:8080/hive/sales"
```

The end of the URL is the catalog and the schema where the SQL's unqualified table names are looked up; a report can also
name another catalog's table, `postgresql.public.customers`.

Trino takes a password over HTTPS only. Port 443 means HTTPS; on another port, say so: `…:8443/hive/sales?http_scheme=https`.
A server with a certificate of your own: name its file in the `REQUESTS_CA_BUNDLE` variable. A token goes in
`?access_token=${TRINO_TOKEN}`, in place of the password.

## A read-only account

Trino commits each statement: nothing is rolled back, so only the account keeps a report's SQL from writing. With
[file-based access control](https://trino.io/docs/current/security/file-system-access-control.html), in `rules.json`:

```json
{
  "catalogs": [
    {"user": "reporting", "catalog": "hive", "allow": "read-only"},
    {"user": "reporting", "allow": "none"},
    {"allow": "all"}
  ]
}
```

The last line keeps the other accounts as they were. The catalog's own account, in its properties file, can be read-only too.

## What differs

- **The time limit** of [`timeout`](query-timeout.md) is `query_max_run_time`, which counts the wait in Trino's queue. A lower one, of
  the server or in the URL's `session_properties`, stays.
- **`median` is exact**, as on PostgreSQL. Trino has no function for it, only an estimate: yamlboard sorts the values of each
  group, which takes memory. On 6 million rows it took about twice the time of the estimate.
- **An average of decimals keeps its decimals**: Trino's own `avg()` rounds to those of the column. That is for the averages
  yamlboard writes, not for `avg()` in the report's own SQL.
- **Periods are UTC's**, also for a `timestamp with time zone` in another zone. In the report's own SQL,
  `date_trunc('month', at)` on such a column is the month in the zone of each value: write `at AT TIME ZONE 'UTC'`.
- A statement's `OFFSET` goes before its `LIMIT`.
- **Trino's own query list shows the values.** Its driver sends them quoted, in the text of the statement: whoever reads Trino's web
  page or its event log sees those that readers chose and those of row-level security.
- When a query with [row-level security](../concepts/row-level-security.md) values fails, the run log keeps the name of Trino's error,
  not its message, which can quote the values.

## Tested on

Trino 484 and 443, one node, with its `memory` catalog; CI runs 484. A password over HTTPS on port
8443 was tried by hand. **Not tried**: Hive, Iceberg, Delta Lake or another catalog, a cluster of several nodes, a token, Starburst.
