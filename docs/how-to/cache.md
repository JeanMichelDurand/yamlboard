---
title: "Cache query results"
description: "How long yamlboard reuses a query result: the board's --cache-ttl, a datasource's cache and a report's own cache setting, a version query that reads again when the data changes, and why one reader never sees another reader's rows."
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

## Read again when the data changes

A duration is a guess: data loaded every hour is read again for nothing, and data loaded a minute ago is shown late. With `version`, you write a
small query whose answer changes when the data does. The board asks it every few seconds while someone reads the reports, and reuses a result only
while the answer is the same.

```yaml
# datasources.yml
warehouse:
  url: "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/dwh"
  cache: 1d             # the longest a result is reused, whatever the version says
  version:
    sql: select max(finished_at) as data_at, count(*) as loads from ops.loads where status = 'done'
    every: 10s          # between two looks: 10s by default, from 1s to 1d
```

- The query gives **one row**, and all of its columns together are the version. Name each column. One named `data_at`, a date or a time, is shown to
  readers as the age of the data. It is the same for all of them, whatever rows they may see.
- It takes no parameter and no reader value, and must be fast: it is stopped after 5 seconds.
- **Write a longer `cache` beside it.** Without one, a result is still read again after 10 minutes, as before. Do it once you know that the version
  sees every change.
- `yamlboard validate` checks how it is written, and `yamlboard check` runs it once.

**A report can have its own `version`**, for what its datasource's does not watch:

```yaml
# stock.yml: it also reads a table whose load writes nothing in ops.loads
version:
  sql: select max(batch_id) as batch from stock_batches
```

**It is added to the datasource's: a change of either one counts.** So `stock` is read again after a new batch, and at every load of the warehouse
too. There is no way to keep only the report's own: `version: off` takes it out of both.

**In a report that [joins several datasources](join-datasources.md), each source has its own**, beside its datasource's:

```yaml
sources:
  sales:
    datasource: warehouse        # its `version` in datasources.yml counts here
    sql: select region, amount from sales
  stock:
    datasource: shop
    sql: select region, units from stock
    version:
      sql: select max(batch) as batch from stock
```

- All the sources are loaded again when the version of one of them changes.
- **Give a version to every source.** What a source without one reads could change unseen, so the whole report is then kept for the board's `--cache-ttl` at
  most, 10 minutes by default. **A longer `cache` then has no effect**, and `yamlboard validate` says so. An API has no version. `version: off` on a source takes it out of its datasource's; on the report, it takes out all of them.
- The page says the age of the oldest data, when each source gives its `data_at`.
- The rows stay in the board's memory for as long as they are used: 300 MB at most for all of these reports, beside the 64 MB of the results.

### Which query to write

| The query | What it sees |
|---|---|
| A table that the load writes in the same transaction as the data, or after it | Everything, a correction of the past too. The one to prefer |
| `max(updated_at), count(*)` | New and changed rows, and most deletions. Not a row whose transaction began earlier and was committed later |
| `max(day)` | New days only. **A correction of the past is missed** |

For Parquet or CSV files that DuckDB reads, take their number, their size and when they were last written. It does not read what is in them:

```yaml
# datasources.yml
files:
  url: "duckdb:///:memory:"
  version:
    sql: select count(*) as files, sum(size) as bytes, max(last_modified) as data_at from read_blob('data/*.parquet')
```

It sees a file that is added, removed or written again. It misses one replaced by a file of the same size that is not newer. Write a file under another
name and rename it once it is whole, or a report can read half of it. On a DuckDB in memory, a version can read files only, not a table: `validate` reminds you of it.

- **The version must be written with the data, or after it.** Written before, the board would read the old rows and keep them as the new ones.
- **It must come from the same server as the data.** If one address leads to several copies of a database, the version can come from one that is ahead,
  and the rows from one that is late.
- SQL that reads the clock (`now()`, `current_date`) gives another result with no new data. Keep a short `cache` there: `validate` says which reports.

In each of these cases, `cache` is what ends the mistake.

### Periods that end now

*Last hour* or *Last 7 days* on a date with a time ends at the current minute, so its query would change every minute and nothing could be reused. With a version,
"now" stands still for 10 minutes on the board's pages: it is the minute when the new data was first seen, then 10 minutes later, and so on. The page shows where its
period ends, and its downloads have the same one. Days and whole periods, such as *This month*, do not change. Exports, alerts and emails
made by a command always use the real time.

### When the version is not known

If the query fails, is too slow, or gives no row, several rows or only empty values, its reports are kept by time, as without a version: for the board's `--cache-ttl`, or for their
`cache` if it is shorter. The log says why, once. So a broken version query never shows old data for longer than a board without one.

### Let the job that loads the data call

With `every: 1h`, new data can wait an hour. The job can tell the board to look now:

```bash
export YAMLBOARD_HINT_TOKEN="$(openssl rand -hex 32)"     # the same one for the board and for the job
yamlboard run reports --hints 9465

# at the end of the job, once the data and its version are written
curl --fail -X POST -H "Authorization: Bearer $YAMLBOARD_HINT_TOKEN" http://127.0.0.1:9465/look
```

- **The call only says "look now".** It carries no version and no data, so it can make the board show nothing wrong. A lost call costs the wait for the next
  look: do not let your job fail on it.
- The board looks at once, then 5 and 30 seconds later, as the database may show the new data a little after the job wrote it. However many calls come, it looks
  at a version once a second at most, and less often if its query is slow.
- It looks only at the versions that somebody used in the last 10 minutes, and at those of the [pages it prepares](#pages-ready-before-anybody-opens-them). The others are looked at when a reader comes back.
- The answer is `204`, or `401` for a wrong token. It does not wait for the look.

**The token** has 32 characters at least. `YAMLBOARD_HINT_TOKEN='${file:/run/secrets/hint}'` reads it from a file, at each call. To change it with no lost
call, write the new one and the old one with a comma between them, give the new one to the job, then take the old one out.

**The port** is not the board's, and listens on this machine only (`127.0.0.1`), as for the [metrics](metrics.md#who-can-read-it). For a job on another machine,
write `--hints 0.0.0.0:9465`:

- It is plain HTTP: keep it on a private network, or put a proxy with HTTPS before it.
- In Docker, `YAMLBOARD_HINTS=0.0.0.0:9465`, and publish the port for the job's network only: `-p 10.0.0.5:9465:9465`, not `-p 9465:9465`.
- On Kubernetes, add the port to the container and to a Service of its own, never to the Ingress or the load balancer that the readers use.
- With several replicas, a call reaches one. The others see the change at their next look: call each of them, or keep `every` short.

Accepted and refused calls are in the log, one line a second at most for each, with the address they came from and never the token that was sent. The
[metrics](metrics.md) count them. One address has 4 calls at once at most, of 16 in all. Behind a proxy, all the
calls come from the proxy's address, so these 4 are for all the jobs together.

### Pages ready before anybody opens them

With a version, the first reader after new data waits for the queries. The board can run them ahead, for the pages that you choose:

```yaml
# board.yml
prepare:
  dashboards: [Sales overview]     # by name, as the board lists them
  reports: [stock, sales]          # by id
```

It reads these pages when it starts, when their version changes, and when a file of the reports folder changes: the dashboards first, each list in its order.
Then a page opens with no query, but for its drawing. The list is best kept short: these are the pages that people open first, not all of them.

- **Write a longer `cache`** on these reports or on their datasource. Without one, a prepared page is ready for 10 minutes only, as any result: `yamlboard validate` warns of it.
- What is ready is the page **as it opens**: its own parameters and filters. Only the names of values filtered on, when their [list](search-a-long-list.md) is on another datasource, are still asked for. A filter that a reader changes, a saved view or a link with filters runs its query, as before.
- A page with a period such as *Last hour* is ready for [10 minutes](#periods-that-end-now) after the new data.
- **A new day reads the pages again**, with no new data, as a report can say "today". On a board whose `time_zone` is not UTC, that is twice a day: at midnight there, and at
  midnight UTC, which is the database's day. Each replica waits up to a minute, by chance, so that they do not all ask at once.
- **A page that fails** is read again a minute later, then after 2, 4, 8 and 16 minutes, then every half hour, and at once when its data changes.
- **The readers go first.** The board runs one query at a time on each datasource, and waits for those of the readers, 10 seconds at most for each. A report that joins several databases takes
  them all at once: if one of them hangs then, the pages of the others wait until its `timeout`, or for as long as it hangs without one.
- **It ends.** When new data comes while it reads, it finishes its list, then reads once more what is out of date. It starts again a minute later at the soonest. Data that changes
  every few seconds would keep your database busy all the time: give it a longer `every`.
- Set a [`timeout`](query-timeout.md): a query that never ends would stop the preparing of its datasource.
- The results kept under a version take 64 MB of memory at most in all. Past that, those that were used the longest ago are dropped, the prepared ones too, and the log says it.
  `YAMLBOARD_RESULTS_MB=256` in the board's environment gives them more. That is for each replica, beside what the board itself uses, and nothing compares it with the
  memory of the machine: a number that is too large can get the board stopped.
- The log says after each round how many pages are ready: those whose results are all still there.
- Each replica prepares for itself. In the [run log](run-log.md) these queries are marked `prepared=yes`, and the [metrics](metrics.md) count the rounds that left a page not ready.

**Not prepared yet**: a report that uses a [reader's values](../concepts/row-level-security.md), one that joins several datasources when a source has no version, one with `cache: off`, one with a
required parameter that has no default, or whose dates its own rules refuse, unless the dashboard gives other dates. `yamlboard validate` names them. It refuses
a name that is not in the folder, and a page with no version at all.

yamlboard 1.17 and older refuse a `board.yml` that has `prepare`: update every board first.

### Several readers at once

When several readers ask for the same result, its query runs once and the others wait for it. They wait for the datasource's
[`timeout`](query-timeout.md) at most, then the page says that the query took too long. **Without a `timeout`, they wait for as long as the query runs**: set one.

A reader who leaves takes nothing from the others. On PostgreSQL, DuckDB and SQLite, the query is stopped when nobody waits for it any more. One that the board reads
ahead of its readers goes on, whoever leaves.

### Lists that are searched

What a reader [searches in a long list](search-a-long-list.md) is kept in the same way:

- A list on the report's datasource follows the report's versions. So the version must change when the table of the list does, or the `cache` must be short.
- A list on another datasource follows the `version` of that one. If it has none, it is kept by time, for the board's `--cache-ttl` at most, 10 minutes by default.
- What is searched shares the 64 MB of the [results kept under a version](#pages-ready-before-anybody-opens-them). It is small: about 2 KB for a search that finds 21 choices. But tens of
  thousands of different searches can push a prepared page out.

### What it costs

- Each replica looks for itself. At `every: 10s`, that is at most 8,640 small queries a day, and none once nobody has read one of the reports
  for 10 minutes, unless it is for a page that the board prepares.
- **A warehouse that bills its running time** can be kept awake by a look every few seconds: write `every: 1h` there, and
  [let the job call](#let-the-job-that-loads-the-data-call). Whoever has the token can have the versions in use looked at once a second, which is the cost that
  `every: 1h` avoids: if the token leaks, change it. What a look costs on Snowflake,
  BigQuery or Databricks was not tried.
- The looks are not in the run log. They are in the [metrics](metrics.md).

Not yet: an API has no version, and is kept by time. An open page does not change by itself: the
next click shows the new data, or the auto-refresh timer, which then runs the queries only if the data changed.

**Update every board before you write `version` in `datasources.yml`**: yamlboard 1.17 and older refuse the file.

## When the result was read

Each result says when the database was asked for it: *as of 14:32 UTC* beside its title, on a report's page and on each
chart of a dashboard, with the day when that is not today. A result the cache serves keeps the time it was first read.
For a report that joins several datasources, it is when the loading of its sources began. It is the time of the query,
not of the data: a table loaded last night and read a minute ago says a minute ago.

With a [version](#read-again-when-the-data-changes), the page also says until when the board knows that nothing newer was there: *as of 14:32 UTC, no newer data
at 16:05*, or *data of 14:30 UTC* when the version has a `data_at`. The second time is when the board last asked.
With two versions, it is the earlier of the two, and the page says that newer data is there if either changed.

A download does not hold the time, and yamlboard lite does not show it.

## What keys a cached result

A result is reused only for the same datasource, the same SQL and the same bound values: the report's parameters,
its filters and, with [row-level security](../concepts/row-level-security.md), the reader's values
(`:reader_<name>`). Two readers with different values never share a result. Two readers with the same values may:
they would see the same rows anyway.

With a [version](#read-again-when-the-data-changes), the version is part of what must be the same.

The refresh button runs the queries again for that reader's session, until the current cache period ends: then the
reader shares everybody's results again. With a version, the other readers get what it found. The auto-refresh timer runs them again once per interval, for all the viewers
of a report on that interval. A report edited on disk is read again within a minute, and its new SQL is a new key.

## In the run log

Each run that reaches the database is logged with its rows and time. A result the cache serves is logged too, as
`run <id> served from the cache`, with the reader who got it. See [Read the run log](run-log.md).

yamlboard lite has no cache: it runs every query in the browser.
