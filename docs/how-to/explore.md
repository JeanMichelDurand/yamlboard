---
title: "Explore a log or a large table"
description: "Let readers look for rows in a table of millions of lines: a period to the minute, a text, how many rows there are in time, the newest first. No SQL for readers, and no query over 10 seconds by default."
---

# Explore a log or a large table

Some questions have no report: *payments fail since this morning, what do the logs say?* With `explore`, a report gets a page where its readers look for rows: they choose a period to
the minute, type a text, see how many rows there are in time, then read the rows, the newest first.

Nobody writes SQL there. You choose the table, its columns and the longest period, in a file that is reviewed like any other.

!!! warning "Before you open a log"
    A log often holds personal data, and sometimes a secret. On this page, **every column that the report shows can be searched and read side by side**, in any combination. Name only the
    columns that its readers may see together, and say who they are with [`rights`](../concepts/sign-in.md). `yamlboard validate` warns when a board with sign-in has an `explore` without `rights`.

## Write the report

```yaml
id: app-log
title: Application log
rights: [support]
datasource: logs
sql: |
  select created_at, id, level, service, order_id, message
  from app_log
  where created_at >= :since and created_at < :until
parameters:
  - {name: since, type: timestamp}
  - {name: until, type: timestamp}
ranges:
  - {start: since, end: until}
explore:
  time: created_at
  key: id
  search: [message]
  longest: 7d
result_columns:
  - {name: created_at, label: Time, type: timestamp}
  - {name: id, type: integer}
  - {name: level}
  - {name: service}
  - {name: order_id, label: Order, type: integer}
  - {name: message}
```

- **The `sql` limits its rows to the period itself**, with the two parameters of the range, so that an index or a partition serves. It takes no other parameter.
- **`time`** puts the rows in order. **`key`** tells apart two rows of the same instant. It must never be empty, and never come twice in the same millisecond: rows could be missed from one page to the next. An id that
  comes once is best.
- **`search`** names the text columns of the search box. The search ignores case, and `%` and `_` are plain characters.
- **`longest`** is the longest period a reader may ask for. A `max_days` or `max_hours` of `rules` still applies: the shorter wins.
- **`opens_on`** is the period the page opens on, `last_hour` by default. **`timeout`** stops a query, after 10 seconds by default.

A column with `visible: false` is not on the page, and cannot be searched. All the keys are in the [reference](../reference/report-yaml.md#explore). A complete folder is in
[`examples/explore/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/explore).

Then check it, on a period that has rows:

```bash
yamlboard check reports/ -p app-log:since=2026-12-01T08:00:00Z -p app-log:until=2026-12-01T09:00:00Z
```

`check` runs the page's queries. It refuses a report whose `sql` does not limit its rows to the period, and one whose `key` does not tell rows apart ([what it proves](ci.md#check-on-a-staging-database)).
It cannot prove this of a report that uses `:reader_…`, as it runs as a reader without any row. It warns: read the `where` of that `sql` twice.

## What readers see

- **The period stays as it was chosen.** The bars and every page of rows are of the same one, so nothing moves while you read. *Up to now* moves its end to the present minute and shows what was written since.
- **The rows come 100 at a time.** *Older* shows the next ones, *Newer* goes back.
- **A query that was stopped says so.** It is not an empty answer: choose a shorter period.

If the report also has a chart of its own (`view`), it opens on that chart, and *Explore* is beside it. On a report with
[`run: on_request`](../reference/report-yaml.md#report), nothing is read before *Run*. Write it for a warehouse that bills what it reads: each look is a query, and yamlboard does not count bytes.

## Make it fast

Measured on a made-up log of 100 million lines over 30 days, on one machine with a fast disk, PostgreSQL 16 and DuckDB 1.5.6:

| | 1 hour | 24 hours | 7 days |
|---|---|---|---|
| PostgreSQL, no index | 6 to 7 s | 6 to 7 s | 6 to 7 s |
| PostgreSQL, an index on the time and the key: the newest rows | 1 ms | 1 ms | 2 ms |
| The same: the bars | 0.02 s | 0.6 s | 3.6 s |
| The same: the bars, with a text | 0.05 s | 6.7 s | 7 to 8 s |
| The same: the newest rows, with a text that is rare or absent | 0.04 s | 4 s | 28 s without a limit: stopped at 10 |
| DuckDB, no index, lines in the order of time: any of these | 0.03 s or less | 0.2 s or less | 1.2 s or less |

On PostgreSQL, make this index:

```sql
create index on app_log (created_at, id);
```

Two more things can help there. On a fast disk, `random_page_cost = 1.1` brought a text over 24 hours to 0.8 s for the bars and 1.4 s for the rows. An index on the words of the message makes a rare text
immediate (4 ms), but it took 7 GB and 12 minutes to make, and a frequent text got slower: 0.9 s for the bars of one hour, in place of 0.05.

```sql
create extension if not exists pg_trgm;
create index on app_log using gin ((cast(message as varchar)) gin_trgm_ops);
```

How it was measured, and what was not, is in the [design](https://github.com/JeanMichelDurand/yamlboard/blob/main/docs/design/explore.md#what-was-measured).

## Limits

- Not in a report that joins several [`sources`](join-datasources.md), nor on an API: they load their rows before they filter them.
- No bar is shorter than a minute.
- Not there yet: to keep or leave out a value, a row in full, the rows around one, the search in the page address, a download. `longest_for` allows a longer period for one value kept: it has no effect on the page before
  that.
- Tried on DuckDB, SQLite, PostgreSQL and MariaDB. On the other databases, the queries are written but were not run.
