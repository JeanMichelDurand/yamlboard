---
title: "The time zone of a board"
description: "Count days, weeks, months and today in your own time zone: first find out what time your columns hold, then set time_zone in board.yml. What changes, on which databases, and what stays in UTC."
---

# The time zone of a board

By default a day is a UTC day: in New York, a sale at 8 pm in winter counts for the next day. With a time zone, the board counts its days
where you are. **Your totals by day, week and month then change**, so read this page in order.

## 1. What time do your columns hold?

Do this first: a wrong answer gives wrong totals, and no error.

**If the column has a zone**, there is nothing to do: it holds instants.

| Database | Has a zone | Has none: find out |
|---|---|---|
| PostgreSQL, TimescaleDB | `timestamptz` | `timestamp` |
| DuckDB | `TIMESTAMPTZ` | `TIMESTAMP` |
| MySQL, MariaDB | `TIMESTAMP` | `DATETIME` |
| Oracle | `TIMESTAMP WITH TIME ZONE`, `TIMESTAMP WITH LOCAL TIME ZONE` | `DATE`, `TIMESTAMP` |
| SQLite | | every date |

**If it has none**, it holds what the application wrote: UTC, or the time of a server's clock. Compare its latest value with the time in UTC, on a
table that gets rows all the time:

| Database | Query |
|---|---|
| PostgreSQL, TimescaleDB | `select max(created), now() at time zone 'UTC' from orders` |
| DuckDB | `select max(created), now() at time zone 'UTC' from orders` |
| MySQL, MariaDB | `select max(created), utc_timestamp() from orders` |
| Oracle | `select max(created), sys_extract_utc(systimestamp) from orders` |
| SQLite | `select max(created), datetime('now') from orders` |

- The two are close: the column is in **UTC**.
- They are some whole hours apart, and the first is the time on your wall: the column is in **local time**. In London in winter, or anywhere on UTC, they
  are close in both cases: look at a row of the summer.

## 2. Say it in the reports

A column in local time says so on its field:

```yaml
result_columns:
  - {name: created, type: timestamp, local_time: true, filterable: true, groupable: true, grains: all}
```

It is then read as it is. "Local" is the zone of the board: a column that holds the time of *another* place must be converted in the report's SQL.
A column in UTC needs nothing; `local_time: false` says that you looked.

**Parameters that your SQL compares** with a column must be written as the column is:

| The column | The parameter |
|---|---|
| UTC, or with a zone | `type: timestamp`: a day picked starts at midnight in your zone. A `date` would start at midnight UTC |
| Local time | `type: date`, or `type: timestamp` with `local_time: true` |
| A date without a time | `type: date` |

A range with a [`field`](../reference/report-yaml.md) needs nothing: yamlboard writes that comparison itself.

## 3. Set the zone

In `board.yml`, in the reports folder:

```yaml
time_zone: America/New_York
```

It is a name of the [IANA list](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones), not an offset such as `-05:00`, which is wrong half of the
year. `region` never sets it, as a country may have several.

Then run:

- `yamlboard validate`: it names the `date` parameters used in the SQL of a report that has timestamps, for you to check. It cannot tell what they
  are compared with.
- `yamlboard check`: it asks the database, and names each column without a zone whose field has no `local_time`, true or false.

## What changes

- Charts, pivots, tables and downloads by day, week, month, quarter and year; a click on a bar, and the days picked in a filter.
- The [days counted from today](rest-api.md#days-counted-from-today) of a request to an API, [Neo4j](neo4j.md) and [ArangoDB](arangodb.md) included: `today-7d` is the zone's day, `today-7d 00:00` its first instant there.
- *Today*, *Yesterday*, *This month*, *Last 7 days* and the other periods, a date box that opens on today, `--today`.
- The periods of [alerts](alerts.md#periods) and of [readers' alerts](reader-alerts.md): *yesterday* is yours.
- Every time shown: the detail, with its offset, tooltips, an axis by hour, filters, Gantt charts, *as of 09:32 New York*, and the emails and [HTML files](export.md#an-html-file) that hold them.
  The date boxes say *(New York)* in place of *(UTC)*.
- `yamlboard sql`, `export`, [`compare`](compare-reports.md), `check` and the dev app, when the report's file is in the folder. `sql` shows a long `CASE`, the clock
  changes; a filter or a range on the date field leaves only those it may meet.

A date without a time never moves. The day the clocks change has 23 or 25 hours, and is one day.

**The hour that comes twice**, in autumn, is two bars by hour: *02:00*, then *02:00 +01:00* in Paris. In a `local_time` column nothing tells the two apart: one bar holds both,
and *Last hour* is an hour of that clock, not the last 60 minutes.

## What does not

- **SQL you wrote**: `current_date`, `now()` and `date_trunc('day', …)` are in UTC, as every session is. Oracle's `sysdate` is the
  server's own clock.
- **Addresses and logs**: instants stay in UTC.
- **[Dashboards sent by email](send-dashboards.md) that were asked for before**: they keep their hour in UTC, and say so. New ones are at an hour of
  the zone. Upgrade `yamlboard send` together with the board: an older one would take the new hours for UTC's.
- One zone per board: no zone per reader or per report, as two people would read two totals. `yamlboard validate` warns of a `time_zone` written in a report.
- Rows before 1970 or after 2037 can be an hour or so off.
- **The days that stand for "no start" and "no end"**, 0001-01-01, 0001-01-02, 9999-12-30 and 9999-12-31, are the same on every clock: `9999-12-31
  23:59:59` stays that, without an offset. This was tried on DuckDB, SQLite, PostgreSQL, MariaDB, MySQL and Oracle; not yet on TimescaleDB with these dates.
  With pandas 2, the one Python 3.10 installs, a chart stops on such a date, with a time zone or without.
- [yamlboard lite](../concepts/lite.md) counts in UTC.

## Files

| | CSV and JSON | Excel |
|---|---|---|
| An instant, or an hour | UTC: `2026-03-02T02:30:00Z` | The time the page shows, and the header says whose: `created (New York)` |
| A day, a week, a month… | Its first day: `2026-03-01` | The same, as a date |
| A `local_time` column | As it is, without `Z`: `2026-03-01T21:30:00` | As it is, `created (New York)` |

An HTML file is for people: it has the times the page shows. A board without a time zone writes the files it wrote before, headers included.

## On which databases

DuckDB (files and [joined datasources](join-datasources.md) too), PostgreSQL, TimescaleDB, MariaDB, MySQL, Oracle and SQLite. They need no zone tables:
yamlboard writes the clock changes into the SQL. On Snowflake, Databricks, BigQuery, SQL Server, Redshift, ClickHouse and Trino it has not been tried on a real server yet, so a chart
by day is refused with the reason, and `yamlboard validate` says so.

A chart by day takes longer: on 10 million rows in DuckDB, 154 ms in place of 56; on a million in PostgreSQL, 356 in place of 118. SQLite is slow at it:
2.3 seconds a million rows, in place of 0.26. A filter on the date field makes it shorter.
