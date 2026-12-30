---
title: "Schedule report exports to CSV or Excel"
description: "yamlboard export runs a report headless and writes a CSV or Excel file, with exit codes for a scheduler, access rules without a signed-in reader, and cron and Windows Task Scheduler examples."
---

# Scheduled exports

```bash
yamlboard export REPORT --reports DIR --format csv|xlsx -o PATH
                 [--view aggregate|detail] [-p NAME=VALUE]... [--rights NAME[,NAME]]
                 [--datasources FILE] [--log-dir DIR] [--audit FILE]
```

Runs a report with no browser and writes the file. It is the board's own code: the report's SQL, the query builder
with every value bound, the parameters coerced and checked by the report's `rules`, the `datasources.yml` of
`--reports`. `REPORT` is a report id of that folder, or a report file in it.

- `--view aggregate` (default) is the view the report opens on (its `view:` block, with its filters and
  `hide_partial`), one row per group. `--view detail` is the visible fields' rows, 10,000 at most, sorted by every
  field so a cut file holds the same rows each run. Map, Graph and Gantt are not exported.
- A range parameter you leave out takes the period the board opens on (for example the last 7 days, ending now).
- Excel files have one sheet named after the view, and timestamps as UTC without a zone. CSV timestamps are ISO 8601
  in UTC. The extension must match `--format` (`.csv`, `.xlsx`).
- No text runs as a formula in an Excel file: it is written as text, unchanged. A CSV file cannot say so: there, a
  text that starts with `=`, `+`, `-`, `@`, a tab or a line break gets an apostrophe in front (`'=1+1`), unless it is
  a signed number or a phone number. So does a formula after a `;`, a tab or a line break inside a text, where some
  spreadsheets start another cell. A program that reads the file sees that apostrophe. For data you do
  not trust, prefer Excel files: how a CSV file is cut into cells depends on the program that opens it.
- The tables of `yamlboard dev` and of yamlboard lite's *Query* and *File* pages have a CSV button of their own, which
  writes the values as they are: these pages are for whoever writes the reports.
- The file is written whole under a temporary name, then renamed: a reader never sees half of one. A failed run
  leaves the file of the last good run where it was, so let the scheduler's exit code, not the file, say whether
  today's run worked.
- `--view` also takes `chart` and `pivot`, as aliases of `aggregate`.
- Nothing is printed on success. A failure prints one line on stderr (never the SQL), and the run is logged in
  `yamlboard-export.log` of the [log directory](run-log.md); its lines name the report, the view and `reader=export`
  in their text. `yamlboard log` reads the board's log, so search the export log with `grep`.
  With `--log-dir -` the log goes to [standard output](run-log.md#in-a-container-standard-output-only), success included.

## Access

Nobody is signed in, so `access.yml` is read as follows:

- No `access.yml`: every report exports. A report that names no `rights`: exports.
- A report that names `rights` is refused (exit 4) unless the command says which right it acts under,
  `--rights dba`, a right defined in `access.yml` that the report lists.
- A report that binds the reader's values (`:reader_<name>`, [row-level security](../concepts/row-level-security.md))
  is always refused: with no reader it would return every row or none, and a schedule must not do either silently.
- `--rights` with no `access.yml` in the folder, or naming a right it does not define, is a usage error (exit 2), as
  is a broken `access.yml`. The reader-values check runs first.

Whoever runs the command can read the report files and the credentials of the datasources already: the right you
name in the schedule is a record of intent, not a barrier.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | written |
| 1 | the database failed (connection, SQL), or an unexpected error (the log has the trace) |
| 2 | usage or configuration: unknown report or view, invalid parameter, broken report, datasources or `access.yml` |
| 3 | written, but cut: more than 10,000 groups or rows |
| 4 | refused by the access rules |
| 5 | the file could not be written, or not recorded in the [audit trail](audit-trail.md) |

A scheduler can retry on 1, alert on 2, 4 and 5, and decide for itself whether a cut file (3) is a failure.

## Schedules

Linux, every weekday at 06:30 (cron; `%` must be escaped in a crontab):

```cron
30 6 * * 1-5  cd /srv/reports && yamlboard export sales --reports /srv/reports --format xlsx -o /srv/out/sales-$(date +\%F).xlsx --log-dir /var/log/yamlboard || echo "sales export failed: exit $?" | mail -s "yamlboard export" ops@example.com
```

Windows, every weekday at 06:30 (Task Scheduler; run it once by hand first, from the same account, to see the exit code):

```bat
schtasks /Create /TN "yamlboard sales export" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 06:30 ^
  /TR "cmd /c yamlboard export sales --reports C:\reports --format csv -o C:\out\sales.csv --log-dir C:\logs"
```

The task's *Last Run Result* shows the exit code (`0x0` on success, `0x4` refused).
