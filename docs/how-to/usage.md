---
title: "Report usage: which reports are read, and which can go"
description: "A yamlboard report pack that reads the board's run log: readings and readers per report and per week, reports nobody opened, the slowest ones, failures, and what the log cannot tell."
---

# Which reports are read

[`examples/usage`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/usage) holds reports and a dashboard on the
use of your board. They read its [run log](run-log.md) with DuckDB. Nothing is added to the board, and nothing leaves your machine.

Copy the folder next to your reports and start it as a board of its own, from the directory where `logs/` and `reports/` are:

```bash
yamlboard run usage --log-dir logs-usage --server.port 8502
```

Give it its own `--log-dir`, as above: two boards must not write the same file.

| Report | What it shows |
|---|---|
| Readings of each report | Readings and readers, per report, week and dashboard |
| Reports nobody opens | Each report of your folder, when it was last opened, exported and sent, and whether it has alerts |
| Slowest reports | The seconds of each query, by report and view: 95th percentile, median, longest |
| Failures | The queries that failed: when, which report, the error's class |
| What the log holds | From when to when, and what the log can tell. **Look here first** |
| Readers by name | Who read what. **Switched off**: see [below](#privacy) |

Your paths are elsewhere? Change `snippets/log_files.sql` and `snippets/report_files.sql`: a pattern each, or a list of them.

## What a reading is

**One person on one day, for one report**, in UTC. It is not a number of visits: the log has no session, and each click writes the
page's results again, so its lines count clicks. Someone who opens a report ten times in a day has read it once.

Without [sign-in](../concepts/sign-in.md) the log does not know who reads: readers are 0, and a day counts once, however many
people came.

| In the run log | Counted as a reading |
|---|---|
| A report opened on its page | Yes |
| A report shown in a dashboard | Yes, for each of the dashboard's reports. *Opened* tells the two apart |
| A result served from the cache | Yes: someone saw it |
| A query that failed | Yes: someone tried |
| A page the board [read before anybody opened it](cache.md#pages-ready-before-anybody-opens-them) | No: *Read ahead*. Its queries are in *Slowest reports* and *Failures* |
| A page left open that refreshes by itself | Yes, each day it stays open |
| A download from the page | Not told apart from reading the page |
| An author who opens a report to edit it | Yes. The queries tried in the editor are not: they carry no report's name |
| `yamlboard export` | No: *Last exported* |
| `yamlboard send`, dashboards by email | No: *Last sent by email*. The log does not know whether the message was read |
| The dev app | No |
| `yamlboard alert`, `test`, `check` | They write nothing in the run log, so they cannot be seen |
| These reports | No |

A command is told from the board **by the name of its log file**: `yamlboard-export.log`, `yamlboard-send.log`, `yamlboard-dev.log`.
Keep `export`, `send` and `dev` in the names, and out of the name of the board's.

## Before you delete a report

*Reports nobody opens* lists the YAML files of your folder and says for each:

- **Opened**, or **Not opened**, in the last 90 days. Change the number of days beside the report;
- **Log too short**: the log starts later than that, so it cannot tell. The board keeps 10 MB and five older files. To look
  further back, copy the old files away before they are replaced, and add their folder to `snippets/log_files.sql`. With
  several replicas the start is that of the **oldest** log: check that each replica's log goes back far enough;
- **Not in the folder**: opened once, since then renamed or deleted.

It cannot see everything:

- a report with alerts can matter to people who never open it: *Has alerts* says `Yes`. Alerts that readers set for
  themselves are in the board's storage, and are not shown here;
- exports and mailings show only if their logs are among the files read;
- a report used once a year looks unused after 90 days;
- it reads `id:`, `title:`, `active:` and `alerts:` where they start a line, as in every example here. Reports with
  `active: false` are left out, as on the board.

Setting `active: false` first, and deleting some weeks later, costs nothing.

## Several replicas, or a log on standard output

**Several replicas** each have their log. Give every folder; a line found twice counts once:

```sql
-- snippets/log_files.sql
['/var/log/board-1/yamlboard*.log*', '/var/log/board-2/yamlboard*.log*']
```

With one missing, the figures would be too low, so the reports stop and name the pattern that finds no file. A replica whose log
starts later than the others' is not noticed: a report read only there, before its log starts, shows as *Not opened*.

**On standard output** (`--log-dir -`) there is no file: the platform has the log, for as long as it keeps it. Save it to files,
one per container:

```bash
docker logs yamlboard 2>/dev/null > logs/yamlboard-board.log
kubectl logs yamlboard-7d9f-abcde > logs/yamlboard-pod-1.log
```

- Save the lines as the board wrote them: without `--timestamps` or `--prefix`, and with `--no-log-prefix` for `docker compose logs`.
- Save the output of `yamlboard export` and `yamlboard send` in files of their own, with `export` or `send` in the name. In the
  board's file, a dashboard sent by email would count as read.
- `kubectl logs` gives only what the node still has. If your platform collects logs elsewhere, export them from there, the
  message alone, a line each.

## Privacy

The run log holds readers' addresses, the values they chose and the SQL. The reports show none of these: numbers of readers, the
names of your reports and of the dashboards in your folder, and the class of an error without its text. The dashboards that readers
keep in the board's [storage](storage.md) show as *A dashboard of the storage*, without the name their owner gave (in lines
written by yamlboard 1.11, which lack the dashboard's id, the name shows). The class is
found by its form: in rare cases a column's name from the report's SQL can show in its place. A small number can still point to someone: "one
reader" of the payroll report is a person you can name.

Whoever runs this board needs to read the log itself, so keep both to the few people in charge of it. Every report has
`rights: [usage]`, which restricts nothing until the folder has an `access.yml`: copy `access.yml.example`, and set your
[sign-in](../concepts/sign-in.md).

*Readers by name* is off. To switch it on, set `active: true` in `usage_readers.yml`; it has a right of its own, `usage_names`. In
many places you must tell people first that their reading is looked at.

## When a figure surprises you

*What the log holds* has a row for the board and for each command, with a word on what it can tell:

| Finding | Meaning |
|---|---|
| Readers known | Each line has its reader |
| No sign-in | A day counts once, however many people read |
| Part signed in | Some lines have no reader, for instance from before you added sign-in |
| Failures only | `YAMLBOARD_LOG_LEVEL` is `WARNING`: no reading can be counted |
| No query yet | The board started, and nobody opened a report |
| No log line | The files are empty, or not a board's log as it writes it: a prefix before each line, for instance |
| Not readings | A command's log |

If no file matches, every report says `No files found that match the pattern …`, with the pattern.

Logs from yamlboard 1.3 on are read. Before 1.3, times were local, without their offset: those lines are skipped. In a log from
before 1.10, a value chosen by a reader could contain a line made to look like the board's.

A failure's *Run id* finds its text in the log: see [Finding a run](run-log.md#finding-a-run).

Each report reads the whole log, then keeps its result for ten minutes. With a full log (58 MB, 80,000 queries), the dashboard took
10 seconds to draw the first time, on a machine with 4 cores.
