---
title: "Read the yamlboard run log"
description: "Every statement yamlboard runs gets a UUID and a log line with its SQL, binds, row count and time: where the log is, how to change its directory and level, and what a failure looks like."
---

# Read the run log

Logging is compulsory. Each statement run on a database gets a UUID. The `yamlboard` logger writes it with the
connection (password hidden), the SQL and its binds, then the rows and the time; a failed run is a `WARNING`.

```text
2026-10-02 11:14:06,780 INFO yamlboard run 1293ca53-… on duckdb:///:memory:
SELECT … LIMIT 50
-- binds: {'start': datetime.date(2025, 10, 1), 'end': datetime.date(2026, 10, 2)}
2026-10-02 11:14:06,783 INFO yamlboard run 1293ca53-…: 50 rows in 0.004 s
```

## Where it is

- `logs/` in the directory you start yamlboard from, or another one with `--log-dir DIR` (`YAMLBOARD_LOG_DIR`). The
  board writes `yamlboard.log`, the dev app `yamlboard-dev.log`, rotated at 10 MB, five old files kept. The records go
  to stderr too.
- **No log, no app.** Before starting, yamlboard creates the directory if it is missing, checks its write permission
  and opens the log file. If a step fails, it prints why and exits with code 2. In a container, mount a writable
  volume on `/app/logs` ([Docker](docker.md)).
- `YAMLBOARD_LOG_LEVEL=WARNING` keeps only the failures.

## Finding a run

A run that fails (a missing database, a lock, a SQL error) shows the database's message and its **run id** in place of
the result, not a traceback: search the log for that id to read the SQL and the binds. In advanced mode, the *SQL*
expander under a result shows its run id too; a result read from the cache shows the id of the run that produced it.

```bash
grep 1293ca53 logs/yamlboard.log
```
