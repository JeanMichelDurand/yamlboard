---
title: "Scheduled report exports to CSV, Excel or HTML"
description: "yamlboard export runs a report headless and writes a CSV, Excel or offline HTML file, with exit codes for a scheduler, access rules without a signed-in reader, and cron and Windows Task Scheduler examples."
---

# Scheduled exports

```bash
yamlboard export REPORT --reports DIR --format csv|xlsx|html -o PATH
                 [--view aggregate|detail] [-p NAME=VALUE]... [--rights NAME[,NAME]]
                 [--max-rows N] [--datasources FILE] [--log-dir DIR] [--audit FILE]
yamlboard export --dashboard NAME --reports DIR --format html -o PATH
                 [--rights NAME[,NAME]] [--datasources FILE] [--log-dir DIR] [--audit FILE]
```

Runs a report with no browser and writes the file. It is the board's own code: the report's SQL, the query builder
with every value bound, the parameters coerced and checked by the report's `rules`, the `datasources.yml` of
`--reports`. `REPORT` is a report id of that folder, or a report file in it.

- `--view aggregate` (default) is the view the report opens on (its `view:` block, with its filters and
  `hide_partial`), one row per group. `--view detail` is the visible fields' rows, 100,000 at most, sorted by every
  field so a cut file holds the same rows each run. [`--max-rows`](#how-many-rows) changes that number. Map, Graph and Gantt are not exported.
- A range parameter you leave out takes the period the board opens on (for example the last 7 days, ending now).
- Excel files have one sheet named after the view, and timestamps as UTC without a zone. CSV timestamps are ISO 8601
  in UTC. The extension must match `--format` (`.csv`, `.xlsx`, `.html`).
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

## How many rows

*Download* in the board's *Detail*, and `--view detail`, write every row that the parameters and the filters keep, up to 100,000. Of more,
the file has the first ones: the board says so before the click (*CSV, first 100,000 rows*) and in the file's name
(`orders-detail-first-100000.csv`), and the command exits with 3. *This page*, below, gives only the rows on screen.

`--max-rows N`, on `run`, `dev` and `export`, or `YAMLBOARD_MAX_ROWS`, sets another number, 1,000,000 at most; any other value is refused at the start. The board builds a file in
the memory all its readers share, and a browser gives up after 3 minutes. Measured on 15 columns, on 4 cores, without the time of the query:

| Rows | CSV | Excel | Temporary disk of the Excel file |
|---|---|---|---|
| 10,000 | 0.7 s | 1.5 s | 7 MB |
| 100,000 | 1.9 s, 72 MB of memory | 13 s, 13 MB | 74 MB |
| 500,000 | 11 s, 233 MB | 57 s, 45 MB | 381 MB |

The rows themselves come on top: 20 MB of memory for 100,000 of them there, more with long texts. An Excel sheet is written to the
temporary folder (`TMPDIR`, else `/tmp`) before it is compressed, and removed at once: count about 0.8 GB for 1,000,000 such rows, twice
that for two files. On [Kubernetes](kubernetes.md), `/tmp` is a volume of the pod: give it that room.

The number in the menu can be as old as the [cache](cache.md). When the file has another one, the menu says so once the page is drawn again; when
the rows have come to pass the limit meanwhile, there is no file, and the page counts them again.

A board makes two of these files at a time, in each of its processes. The others wait, for 30 seconds at most, and are then told to try again. A
browser tab has one at a time: a second click before the first file is there is refused at once.

The reader's rights are checked again on the click. Not for *This page*: its rows are already on the screen, as a chart's numbers are.

A file that is cut is sorted by every field, after the page's sort, so that it has the same rows each time. A column that the database cannot sort,
such as `json` or `point` in PostgreSQL, is left out of that sort: rows that differ by it alone may then change from one file to the next. The menu
says so once the page is drawn again, and the command beside its *cut at*.

## An HTML file

`--format html` writes one page that opens in a browser without the board or a network, and prints: from the browser, *Print*
then *Save as PDF*. The board has it too, in a chart's *Download*, as *HTML page*, with the filters, the colours and the format
set there.

- A report's file has the title, when the figures were read, the period and the filters, the chart with its tooltips, and its numbers as a
  table. A named period such as *Last 7 days* is written with its dates. KPI cards have no table.
- A screen reader, or a program that runs no script, gets the chart in words: its kind, what it shows, the lowest and the
  highest value of each measure.
- It is the view the report opens on, as the board draws it: with `split_first`, the first measure is split, where the
  CSV and Excel files keep one row per group and split. Vega-Lite draws the
  chart, also for a board on [Plotly](plotly.md): its look can differ a little from the page's.
- It has the title, the logo, the colours, the fonts and the footer of the board's [theme](theme.md), on its light side when it has one. The
  command reads the theme of `--reports`, or the one `YAMLBOARD_THEME` names. The logo and the font files are inside the file: whoever gets it gets
  them, so check that a font's licence allows it. A font adds a third more than its own size.
- Numbers, days, the signs of currencies, the first day of the week and the clock are the board's: [Regional settings](region.md) and
  [Time zone](time-zone.md). Each amount has the sign of its own field.
- As on the board, numbers that do not add up are not stacked, and the page says so.
- The board writes the file in the language of its reader, the command in the one `YAMLBOARD_LANGUAGE` names, or else in English:
  [Language](language.md).
- `--view detail`, a map, a graph and a Gantt chart have no HTML file yet.
- **A dashboard** makes one page with its charts one under the other, each with its period, its filters, when it was read and
  its numbers. On the board, the *HTML page* icon of a dashboard writes it as it is shown, from the figures on the page. With the command,
  `--dashboard` takes its name or its file in `dashboards/`. A map, a schedule or a graph is named, not drawn.
- The table is cut at 2,000 rows, or 200 for each chart of a dashboard. It says so, and the command exits with 3. The chart
  has every group. A split field has a
  column per value up to 12 values, then a line per value.
- The charts of a file have 20,000 points at most. Past that, a dashboard's next charts have their numbers only and say so,
  and the command exits with 3.
- Columns or bars side by side are not drawn when a value of the split has the invisible character U+2028: the page has the chart in
  words and its table.
- An infinite number is `inf` in the table. The chart leaves it out, and the page says so.
- Numbers are rounded in the table: to two decimals, or to three significant digits below 1. For the exact ones, take the CSV or
  Excel file.
- A whole number above 9,007,199,254,740,992 (2^53) can be rounded, in an Excel file too. The CSV file has it exactly when the
  database returns an integer, not a decimal.
- With `hide_partial`, the page says how many groups are left out: *2 partial hidden*.
- A file with a chart takes 0.9 MB: the library that draws it is inside, with its licences at the end of the page's source. One without takes a few kilobytes.
- `formats` in a report limits the downloads of the board: with `formats: [CSV]`, there is no HTML page, and a dashboard's page
  leaves that report's charts out and says so. The command writes HTML whatever `formats` says, as it does Excel.

**What the file holds.** The groups and the numbers that the chart and the table show, the names of the report's fields and the
values of its filters and parameters. Not the rows behind them, the SQL, the datasource, or a hidden
field (`visible: false`), unless the view filters or groups on it: the page then names it, as the board does. Whoever has the file
sees what its author saw: send it as you would send the figures.

**What it may do.** Nothing but show itself: its security policy lets the browser ask nothing of any host, and run no script but
those the file came with. It has no link of its own. Where scripts do not run, the chart is
replaced by its words.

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

A dashboard follows the same rules for each of its reports: one that is refused stops the export, with exit code 4. So does a chart
that cannot be read, with 1: the file of the last good run stays.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | written |
| 1 | the database failed (connection, SQL), or an unexpected error (the log has the trace) |
| 2 | usage or configuration: unknown report or view, invalid parameter, broken report, datasources or `access.yml` |
| 3 | written, but cut: more than 10,000 groups, more rows than `--max-rows`, or 2,000 rows in an HTML file's table |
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
