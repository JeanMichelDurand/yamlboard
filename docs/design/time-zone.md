# The time zone of a board

Status: proposed, 2026-12-30, for yamlboard 1.14. Nothing is built. "Tried" means a script run that day in one Linux container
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
3. **yamlboard writes the clock changes into the SQL**: `CASE WHEN ts >= <change> THEN ts + <offset> …`, from Python's time zone list, 1970 to
   2037. It does not use the database's own zones (`AT TIME ZONE`, `CONVERT_TZ`):
    - MariaDB without its zone tables, a fresh install's state, answers NULL with no error: every row under *(empty)*. SQLite has no zones.
    - One list for SQL and Python, so a chart and its filter cannot disagree after a country changes its law.
    - Tried on 5,184 instants around the clock changes of seven zones, among them Lord Howe (30 minutes), Beirut and São Paulo (midnight
      does not exist) and Kathmandu (+5:45): every day and hour right on the four databases.
    - Nothing a reader types enters that text: it is made of numbers and instants of the list.
4. **A day is filtered by its two instants**, computed in Python and bound: `ts >= :start AND ts < :end`, on the bare column. An index still
   serves. On 10 million rows in DuckDB: 1 ms, against 822 ms with the column converted.
5. **The hour that happens twice stays two hours.** A period of an hour or a minute is kept as an instant, so autumn's two *02:00* are two
   points, named with their offset (`02:00 +02:00`, `02:00 +01:00`) on that day only. A day of 23 or 25 hours is one day.
6. **What cannot be counted is refused**: a database whose class has not run the test below refuses the setting, as for the first day
   of the week.

| Grouping by day, median of 5 | UTC, today | With the zone | The database's own |
|---|---|---|---|
| DuckDB, 10 million rows | 56 ms | 153 ms | 1,033 ms |
| PostgreSQL, 1 million | 118 ms | 356 ms | 265 ms |
| MariaDB, 1 million | 287 ms | 749 ms | NULL |
| SQLite, 1 million | 263 ms | 916 ms | none |

## What follows the zone

| Where | What changes |
|---|---|
| Charts, pivots, tables, downloads by period | The periods. In a file, a period of a day or longer is written as its day, `2026-03-03` |
| Filters, date boxes, a click on a bar | The day's two instants. The boxes say *(New York)* in place of *(UTC)* |
| *Last 7 days*, a parameter's default, `--today` | "Today" is the zone's. A `timestamp` parameter given a day gets its midnight there |
| Detail, tooltips, *as of 14:32* | The zone's time, with its offset in the detail |
| `alert`, readers' alerts, `check`, `test`, `sql`, `export` | The same periods as the page |
| Emails on a schedule | *Every day at 07:00* is 07:00 there, summer and winter. A missing hour leaves at the next one; a double one, once |

## What does not, and the guide must say

- **SQL written in a report.** `current_date` and `date_trunc('day', ts)` stay in UTC.
- **A `date` parameter compared with a timestamp in that SQL** (`where ts >= :from`): the database takes midnight UTC, so the report loses or
  gains a few hours. This is the likeliest wrong total. Declared as `timestamp`, the parameter is right. yamlboard cannot read the SQL to tell, so
  `validate` warns for each `date` parameter used in the SQL of a report that has a `timestamp` field.
- **Rows before 1970 or after 2037** take the nearest offset known: up to an hour or so off.
- **One zone per board.** No zone per reader or per report: two people would read two totals.
- **yamlboard lite** stays in UTC.

## Tests

One test gives each database, for each zone above, the instants around the clock changes, and compares its days, weeks (each first
day), months and hours with Python's. It runs on every database of CI: DuckDB 1 and 2, PostgreSQL, TimescaleDB, MariaDB, Oracle, SQLite. Then,
on a day of 23 hours and one of 25: the sum of the days equals the total, and a click on a bar returns the rows it counted.

Not tried yet: Oracle, TimescaleDB, MySQL and the cloud databases; how each chart engine draws an axis by hour in a zone (both know
only UTC and the browser's zone, so yamlboard would write the labels itself).

## For the owner to decide

1. **Emails already scheduled**, in UTC, when a board gets a zone. *Recommended*: each keeps its UTC hour until its person saves it again,
   and its form says so. The other way moves everyone's email by a few hours without a word.
2. **Excel files.** *Recommended*: UTC, like CSV, with *(UTC)* in the header of those columns. A cell has no zone, and the page shows another time.
3. **PostgreSQL pays 356 ms where its own zones take 265.** *Recommended*: the same method everywhere, for one behaviour to test.

## Order of work

1. The setting, periods, filters and "today", with the test above: all that changes totals, in one patch.
2. What is shown: detail, tooltips, the hour axis, labels.
3. Alerts and scheduled emails, which need the first two.

It adds one dependency, `tzdata`: Windows and small container images have no list of their own.
