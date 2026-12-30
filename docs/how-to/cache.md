---
title: "Cache query results"
description: "How long yamlboard reuses a query result: the board's --cache-ttl, a datasource's cache and a report's own cache setting, and why one reader never sees another reader's rows."
---

# Cache query results

The board reuses a query result instead of running the SQL again. By default a result is kept for 10 minutes.
Three settings change that. The most specific one wins:

1. A report's own `cache:`.
2. Its datasource's `cache:` in `datasources.yml`.
3. The board's `--cache-ttl SECONDS` (or `YAMLBOARD_CACHE_TTL`), 600 s when unset.

Write a duration: `90s`, `10m`, `2h`, `1d`, or a bare number of seconds. A day is the longest. `off` (or `0`) runs
the query every time. `--cache-ttl 0` turns every cache off, the reports' own included: use it to debug
stale results.

```yaml
# sales.yml: a slow query on a table loaded once a night
id: sales
title: Sales
cache: 2h
sql: select ...
```

```yaml
# datasources.yml: every report on `live` runs each time, unless it sets its own cache
default: "duckdb:///data/warehouse.duckdb"
live:
  url: "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/ops"
  cache: off
```

An API's entry takes `cache` too, beside `api`: `crm: {api: https://crm.example.com, cache: 1h}`.

A report that [joins several datasources](join-datasources.md) takes the shortest `cache` among them, the board's own
counting for a datasource that sets none. The rows it loaded are kept as long as its results, and for 10 seconds at
least, because one page runs several queries on them. So with `cache: off` or `--cache-ttl 0`, the report's own SQL runs
every time, on rows loaded up to 10 seconds before. The refresh button always loads them again.

## When the result was read

Each result says when the database was asked for it: *as of 14:32 UTC* beside its title, on a report's page and on each
chart of a dashboard, with the day when that is not today. A result the cache serves keeps the time it was first read.
For a report that joins several datasources, it is when the loading of its sources began. It is the time of the query,
not of the data: a table loaded last night and read a minute ago says a minute ago.

A download does not hold the time, and yamlboard lite does not show it.

## What keys a cached result

A result is reused only for the same datasource, the same SQL and the same bound values: the report's parameters,
its filters and, with [row-level security](../concepts/row-level-security.md), the reader's values
(`:reader_<name>`). Two readers with different values never share a result. Two readers with the same values may:
they would see the same rows anyway.

The refresh button runs the queries again for that reader's session, until the current cache period ends: then the
reader shares everybody's results again. The auto-refresh timer runs them again once per interval, for all the viewers
of a report on that interval. A report edited on disk is read again within a minute, and its new SQL is a new key.

## In the run log

Each run that reaches the database is logged with its rows and time. A result the cache serves is logged too, as
`run <id> served from the cache`, with the reader who got it. See [Read the run log](run-log.md).

yamlboard lite has no cache: it runs every query in the browser.
