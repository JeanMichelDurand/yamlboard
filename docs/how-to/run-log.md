---
title: "Run log: every statement yamlboard ran"
description: "Every statement yamlboard runs gets a UUID and a log line with its SQL, binds, row count and time: where the log is, how to change its directory and level, and what a failure looks like."
---

# Read the run log

Logging is compulsory. Each statement run on a database gets a UUID. The `yamlboard` logger writes it with the
connection (password hidden), the SQL and its binds, then the rows and the time; a failed run is a `WARNING`.

```text
2026-10-02T11:14:06.780+00:00 INFO yamlboard [report=sales view=Detail] run 1293ca53-… on duckdb:///:memory:
SELECT … LIMIT 50
-- binds: {'start': datetime.date(2025, 10, 1), 'end': datetime.date(2026, 10, 2)}
2026-10-02T11:14:06.783+00:00 INFO yamlboard [report=sales view=Detail] run 1293ca53-…: 50 rows in 0.004 s
```

Times are UTC, in ISO 8601 with their offset, since yamlboard 1.3. Logs written before it carry Python's local `asctime`
(`2026-10-02 11:14:06,780`); `yamlboard log`, `yamlboard fetch` and the dev app's *Python logging* format still read
them, as the local time of the machine reading them.

## Who ran what

Each run's lines carry, in brackets after `yamlboard`, the report and the view it was run for: `view` is `Chart`,
`Pivot`, `Chart+Pivot`, `Map`, `Graph`, `Gantt` or `Detail`, or `Dashboard` with `dashboard=<its name>` (and
`dashboard_id` for one the board's storage keeps). A run with no view (the
columns' probe, a filter's values) has only the report. One for a [list that is searched](search-a-long-list.md) has `searched=<the field>`,
and in place of the text typed its length: `<searched: 6 characters>`. On a board with [sign-in](../concepts/sign-in.md) they also
carry the reader:

- `sub`: the ID token's subject, the reader's stable id with that provider;
- `tid`: the Microsoft Entra ID tenant, on a Microsoft sign-in;
- `email`: only an address the provider vouches for, never one the reader can type in.

Without `access.yml` nobody signs in and no reader is logged. A result the cache serves runs nothing, but is logged
too, with the reader who saw it and the id of the run that produced it. Values are percent-encoded (a space is `%20`).

```text
2026-12-02T10:05:00.000+00:00 INFO yamlboard [sub=Ab3x… tid=0a1b… email=bob@example.com report=sales view=Chart] run 1293ca53-… served from the cache
```

A run marked `prepared=yes` was made by the board before anybody opened the page (see
[`prepare`](cache.md#pages-ready-before-anybody-opens-them)): it has no reader, and `yamlboard log` writes `(prepared)` in that column.

To record sign-ins, refusals and exports for a security team, see the [audit trail](audit-trail.md).

## Read it back: `yamlboard log`

`yamlboard log` reads the log, its rotated files included, and lists one line per run, oldest first: time, reader (the
email, else the subject), tenant, report, view, dashboard, outcome (`ok`, `failed`, `cancelled`, `dropped`, `cached`, `unfinished`),
rows, seconds and run id.

```bash
yamlboard log                                   # every run in logs/yamlboard.log*
yamlboard log --since 7d --reader bob@example.com
yamlboard log --since "2026-12-01 14:00" --report sales --format csv > runs.csv
yamlboard log --log-dir /var/log/yamlboard --file yamlboard-dev.log
```

`--file` defaults to the board's `yamlboard.log` (`yamlboard-dev.log` is the dev app's). With no such file in the
log directory it exits 1 and says so; with a file but no run matching, it prints an empty list and exits 0.

`--since` takes a duration back from now (`2h`, `7d`) or a time, UTC unless it carries an offset; `--reader` an email
or a subject, case ignored; `--report` a report id; `--format` is `table` or `csv`. A run whose start is in a file
already rotated out is not listed, unless it failed: a failure is listed from its `WARNING` line alone, so
`YAMLBOARD_LOG_LEVEL=WARNING` still lists who failed what.

## Where it is

- `logs/` in the directory you start yamlboard from, or another one with `--log-dir DIR` (`YAMLBOARD_LOG_DIR`). The
  board writes `yamlboard.log`, the dev app `yamlboard-dev.log`, rotated at 10 MB, five old files kept. The records go
  to stderr too.
- **No log, no app.** Before starting, yamlboard creates the directory if it is missing, checks its write permission
  and opens the log file. If a step fails, it prints why and exits with code 2. In a container, mount a writable
  volume on `/app/logs` ([Docker](docker.md)).
- `--log-dir -` (or `YAMLBOARD_LOG_DIR=-`) writes no file: see below.
- `YAMLBOARD_LOG_LEVEL=WARNING` keeps only the failures.
- `yamlboard export` writes `yamlboard-export.log` in the same directory.

## In a container: standard output only

With `--log-dir -`, or `YAMLBOARD_LOG_DIR=-`, `run`, `dev` and `export` write the same records to standard output, and
neither a file nor stderr. The log then needs no writable folder, and several replicas do not share a file that one of
them rotates. The platform keeps the log and decides for how long.

```bash
docker run -d --name yamlboard -p 8501:8501 -v "$PWD/reports:/reports:ro" -e YAMLBOARD_LOG_DIR=- ghcr.io/jeanmicheldurand/yamlboard
docker logs yamlboard 2>/dev/null | yamlboard log --log-dir - --since 2h
kubectl logs -l app=yamlboard --tail=-1 | yamlboard log --log-dir - --reader bob@example.com
```

`yamlboard log --log-dir -` reads the log from standard input. Other programs' lines in it are skipped, the logs of
several replicas can follow one another, and `--file` is not used. Give it the lines as the board wrote them: with
`--prefix` or `--timestamps`, or from `docker compose logs` without `--no-log-prefix`, it finds no run and says so.
`kubectl logs` mixes stderr in, where another program's message is not protected against text made to look like a run.

A record spans several lines (the SQL, the binds): a collector that treats each line as an event keeps them in order,
but apart. Streamlit's own start-up lines go to standard output too. If standard output is closed, yamlboard does not
start.

## What Streamlit writes

Streamlit writes lines of its own to standard error, not to yamlboard's log files: a column that mixes types, a page that fails.
The error behind such a line can quote a cell, so yamlboard leaves its text out, for every report, and keeps its class and the
lines of code, and those of the errors that led to it: `ArrowInvalid (its text is left out: it can quote the data)`. The page shows a failure's whole text. Streamlit's
`logger.enableRich` stays off for the same reason. Errors of the sign-in and of the settings are written whole.

## Finding a run

A run that fails (a missing database, a lock, a SQL error) shows the database's message and its **run id** in place of
the result, not a traceback: search the log for that id to read the SQL and the binds. In advanced mode, the *SQL*
expander under a result shows its run id too; a result read from the cache shows the id of the run that produced it.

```bash
grep 1293ca53 logs/yamlboard.log
```

To see every run of a report or a reader instead, use `yamlboard log` above. To see which reports are read, and which can go, see
[Which reports are read](usage.md).

### A query with reader values

A database's error can quote the values of the query, whole or in part. When a report with
[row-level security](../concepts/row-level-security.md) fails, the log and `yamlboard test` keep the database's name and the error's
class and code only:

```text
… failed after 0.012 s: postgresql error InvalidTextRepresentation 22P02. Its text is left out: it can quote the reader's values. …
```

To find the fault, look the code up in the database's documentation, or see the whole text:

- the reader's own page shows the database's message;
- `yamlboard sql reports/sales.yml --dialect postgresql -r regions=North,South` prints the query and its values: run it with your own
  database client.

A connection that is refused is logged whole: no value was sent.

The same goes for an [API](rest-api.md): the log keeps yamlboard's sentence and the status, `answered 400: …`, not the API's
own words. The command above then prints the request to send by hand.
