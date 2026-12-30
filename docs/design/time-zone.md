# The time zone of a board

Status: accepted, 2026-12-30, for yamlboard 1.14. Built, the three steps of the [order of work](#order-of-work) ([guide](../how-to/time-zone.md)). "Tried" means run that day in one Linux container
(4 cores; DuckDB 1.5.6, PostgreSQL 16, MariaDB 10.11, SQLite 3.55).

Today a day is a UTC day: in New York, a sale at 8 pm in winter counts for the next day. A `time_zone` in [`board.yml`](region.md) makes
the board count its days there:

```yaml
time_zone: America/New_York
```

A name of the IANA list, checked when the file is read. No offset (`+02:00`), which would be wrong half of the year. `region` never sets
it: a country may have several. Without the key nothing changes, not one character of the SQL.

## Decisions

1. **Instants stay in UTC inside.** Values bound, database sessions, addresses, CSV and JSON files, logs, all as today. Only three things use
   the zone: where a period starts, what "today" is, and how an instant is shown.
2. **A date without a time never moves.** Neither the column's grouping nor its filter changes.
3. **A column that already holds local time says so**: `local_time: true` on the field. An Oracle `DATE` or a MySQL `DATETIME` is often
   filled by a server on local time, and converting it would move rows that are right, with no error. No `CASE` for it; its filters, "today"
   and periods are bound as times of the board's clock. A parameter has the same key, for the SQL that compares it with such a column.
4. **yamlboard writes the clock changes into the SQL**: `CASE WHEN ts >= <change> THEN ts + <offset> …`, from Python's time zone list, 1970 to
   2037. It does not use the database's own zones (`AT TIME ZONE`, `CONVERT_TZ`):
    - MariaDB without its zone tables, a fresh install's state, answers NULL with no error: every row under *(empty)*. SQLite has no zones.
    - One list for SQL and Python, so a chart and its filter cannot disagree after a country changes its law.
    - Tried around the clock changes of eight zones, among them Lord Howe (30 minutes), Beirut and São Paulo (midnight does not exist),
      Havana (midnight comes twice) and Kathmandu (+5:45): every minute, hour, day, week, month, quarter and year right on the four databases.
    - An hour needs none of it where offsets are whole hours: `date_trunc('hour', ts)`, as before.
    - Nothing a reader types enters that text: it is made of numbers and instants of the list.
5. **A day is filtered by its two instants**, computed in Python and bound: `ts >= :start AND ts < :end`, on the bare column. An index still
   serves. On 10 million rows in DuckDB: 1 ms, against 822 ms with the column converted.
6. **The hour that happens twice stays two hours.** A period of an hour or a minute is kept as an instant, so autumn's two *02:00* are two
   points, and the second is named with its offset: `02:00`, then `02:00 +01:00`. The names stay in time order as texts, which
   two offsets would not. A day of 23 or 25 hours is one day. A `local_time` column cannot tell the two
   apart: one bar holds both, and *Last hour*, just after the change, is an hour of that clock,
   not the last 60 minutes. The hour that is skipped has no row.
7. **What cannot be counted is refused**: a database whose class has not run the test below refuses the setting, as for the first day
   of the week.

| Grouping by day, median of 5 | UTC, today | With the zone | The database's own |
|---|---|---|---|
| DuckDB, 10 million rows | 56 ms | 153 ms | 1,033 ms |
| PostgreSQL, 1 million | 118 ms | 356 ms | 265 ms |
| MariaDB, 1 million | 287 ms | 749 ms | NULL |
| SQLite, 1 million | 259 ms | 2,341 ms | none |

SQLite reads each date again at each change, as its texts may be written with a `T`. The text of a statement is long: 28 kB in DuckDB, 32 in
Oracle, 40 in MariaDB, for one period in `Europe/Paris`. With a filter or a range on the field, the list holds only the changes that
instants between its bounds may meet, a day added on both sides: none for a week in winter, one for a spring. A range written in the report's own
SQL cuts nothing, as it may be on another column.

## What follows the zone

| Where | What changes |
|---|---|
| Charts, pivots, tables, downloads by period | The periods. In a file, a period of a day or longer is written as its day, `2026-03-03` |
| Filters, date boxes, a click on a bar | The day's two instants. The boxes say *(New York)* in place of *(UTC)* |
| *Last 7 days*, a parameter's default, `--today` | "Today" is the zone's. A `timestamp` parameter given a day gets its midnight there |
| Detail, tooltips, *as of 14:32* | The zone's time, with its offset in the detail. An axis by hour is placed by instants, and yamlboard writes its labels |
| Excel files | The zone's time, as on the page, with the zone in the header: *Created (New York)*. CSV and JSON stay in UTC, with their `Z` |
| `alert`, readers' alerts, `check`, `test`, `sql`, `export` | The same periods as the page |
| Emails on a schedule | *Every day at 07:00* is 07:00 there, summer and winter. A skipped hour leaves as the clock jumps; a double one, once, at the first |

## What does not, and the guide must say

- **SQL written in a report.** `current_date` and `date_trunc('day', ts)` stay in UTC.
- **A `date` parameter compared with a timestamp in that SQL** (`where ts >= :from`): the database takes midnight UTC, so the report loses or
  gains a few hours. This is the likeliest wrong total. Declared as `timestamp`, the parameter is right. yamlboard cannot read the SQL to tell, so
  `validate` warns for each `date` parameter used in the SQL of a report that has a `timestamp` field.
- **Rows before 1970 or after 2037** take the nearest offset known: up to an hour or so off.
- **A day cut in two.** Until 2010, clocks in Newfoundland, Labrador and New Brunswick went back at one minute past midnight, and Casey station once at
  2 in the morning: a chart puts that hour on its day, a filter on the next one. No other zone has done it since 1970.
- **An hour cut in two.** Lord Howe Island's clocks change by half an hour: a click on the
  half-hour bar of the change also returns the rows of the half hour next to it.
- **Oracle, a time as a parameter of the report's SQL**: it is sent without its fractions of a second, so that an index on a `DATE` column
  is still used. `ts <= :end` with an end at 23:59:59.999999 leaves out what is in that last second.
  A click on a bar takes that second whole, but for the last one of the year 9999.
- **A Gantt chart** is drawn on the clock: across a change, a bar looks an hour longer or shorter. Its tooltip says how long it really lasts.
- **One zone per board.** No zone per reader or per report: two people would read two totals.
- **yamlboard lite** stays in UTC.

## Columns that have a zone

| Database | An instant, read right whatever the server's zone | A date and a time, whose zone nothing says |
|---|---|---|
| PostgreSQL, TimescaleDB | `timestamptz` | `timestamp` |
| DuckDB | `TIMESTAMPTZ` | `TIMESTAMP` |
| MariaDB, MySQL | `TIMESTAMP` | `DATETIME` |
| Oracle | `TIMESTAMP WITH TIME ZONE`, `WITH LOCAL TIME ZONE` | `DATE`, `TIMESTAMP` |
| SQLite | none | texts |

Each session is in UTC, so the first column comes in UTC. `yamlboard check` asks about a field of the second column that does not have the key, and
warns when a field of the first has it.

## Tests

One test gives each database, for each zone above, the instants around the clock changes, and compares its days, weeks (each first
day), months and hours with Python's. It runs on every database of CI: DuckDB 1 and 2, PostgreSQL, TimescaleDB, MariaDB, Oracle, SQLite. Then,
on a day of 23 hours and one of 25: the sum of the days equals the total, and a click on a bar returns the rows it counted.

Also tried by hand on Oracle 18 and 23 and on MySQL 8.4. Not tried: Oracle 19c and the cloud databases. `tests/test_time_zone_browser.py` reads an axis by hour in
Chromium, with both engines, in a browser of another zone.

## Decided, unless the owner says otherwise

1. **Emails already scheduled**, in UTC, when a board gets a zone: each keeps its UTC hour until its person asks for it again, and the list says so.
   The other way moves everyone's email by a few hours without a word.
2. **Excel files** take the zone the page shows, as someone who opens one compares it with the page. The header changes only on a board with a zone.
3. **The same method on every database**, although PostgreSQL pays 356 ms where its own zones take 265: one behaviour to test.

## Order of work

1. The setting, `local_time`, periods, filters, "today" and the periods of alerts, with the test above: all that changes totals. *Built.*
2. What is shown: detail, tooltips, the hour axis, *(UTC)* in the labels, Excel files, the day in the files of a grouped result, the hours of an
   alert's text. *Built.*
3. The hours of scheduled emails: each request keeps its zone (`yamlboard_mailings.zone`, NULL for UTC, version 4 of the storage's tables). *Built.*

It adds one dependency, `tzdata`, 0.35 MB to download: Windows and small container images have no list of their own. yamlboard lite does not
install it, as it has no `board.yml`; the standalone executables hold it.
