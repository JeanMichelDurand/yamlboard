---
title: "Audit trail: who signed in, read, exported and shared"
description: "yamlboard run --audit records sign-ins, refusals, reports read, files exported and dashboards shared as JSON lines for a security team's own tools: the keys, the events, what is not seen, replicas and rotation."
---

# Record who read what

```bash
yamlboard run reports --audit /var/log/yamlboard/audit.jsonl
```

yamlboard then adds one JSON object a line to the file: each sign-in, each refusal, each report read, each file
exported, and each change to a dashboard that the board's [storage](storage.md) keeps. It is off by default. `--audit -` writes to standard output, and `YAMLBOARD_AUDIT` does the same as the option,
which wins. [`yamlboard export`](export.md), [`compare`](compare-reports.md), [`send`](send-dashboards.md) and [`alert`](reader-alerts.md) take both: give them the
option or the variable too, as the board's does not reach them. The dev app, a tool for the reports' authors, has no audit trail.

It does not go with [`--edit`](edit-reports.md): a query's test run and a new report's preview show rows that the trail does
not record, so `yamlboard run` exits with 2 when both are asked for. Edit on one board, and give readers another.

```json
{"v":1,"time":"2026-12-29T19:54:45.617+00:00","event":"export","outcome":"ok","reason":null,"channel":"board","instance":"board-1","session":"7be84b3977194b6198c6585eb4cab9b8","sub":"Ab3x","tid":null,"email":"bob@example.com","report":"sales","view":"Chart","dashboard":null,"dashboard_id":null,"own":null,"format":"csv","rows":212,"cached":null,"run_id":"8ca6d9e5-1f52-4457-958d-0ee6c6fc7ea8","proposal":null}
```

The [run log](run-log.md) is something else: it is always on, holds the SQL, and is there to find out why a report is slow
or fails. `run_id` leads from one to the other.

## The keys

Every line has all of them, in this order; a key that does not apply is `null`.

| Key | Meaning |
|---|---|
| `v` | The version of this list, `1`. It changes when a key or a value changes its meaning or goes; a new key or a new value alone does not change it |
| `time` | UTC, ISO 8601 with its offset |
| `event` | `sign_in`, `sign_out`, `read`, `export`, `data_delete`, `send`, `propose`, `mailing_` or `alert_` and `create` or `delete`, or `dashboard_` and `create`, `change`, `share`, `unshare` or `delete` |
| `outcome` | `ok`, `refused` or `failed`; `started` before a change to what the storage keeps |
| `reason` | Why it was refused or failed, one of the codes below |
| `channel` | `board`, or `command` for `yamlboard export`, `compare`, `send` and `alert` |
| `instance` | The host name: in a container its id, in Kubernetes the pod's name |
| `session` | A random id for one browser tab, the same on all its lines |
| `sub`, `tid`, `email` | The reader, as in the [run log](run-log.md#who-ran-what). `null` without [sign-in](../concepts/sign-in.md), and for `yamlboard export` and `compare`. On a `send`, who it was sent to |
| `report` | The report's id |
| `view` | What was shown: `Chart`, `Pivot`, `Chart+Pivot`, `Map`, `Graph`, `Gantt`, `Detail`, `Dashboard`; for `yamlboard export`, `aggregate`, `detail` or, with `--dashboard`, `Dashboard`; for `yamlboard compare`, `aggregate`, `detail`, or `query` for a `.sql` file run on the report's datasource; for a `send`, `Dashboard` or `Alert`; `null` for a filter's list of values, and for a report that failed or was refused before any view |
| `dashboard` | The dashboard's name |
| `dashboard_id` | The id of a dashboard the storage keeps, the same after it is renamed; `null` for one that is a file |
| `own` | For a change to what the storage keeps: `true` when it is the reader's own, `false` when an admin changes someone else's |
| `format` | The exported file's: `csv`, `json`, `xlsx`, `html`. On a `send`: `email`, `slack`, `teams` |
| `rows` | How many rows the database returned, or the file holds |
| `cached` | For a `read`: whether the result came from the cache |
| `run_id` | The run that produced the rows, as in the run log |
| `proposal` | For a `propose`: the number that the pull or merge request shows |

It never holds SQL, a filter's or a parameter's value, a row, a password or a token. A refusal is a code, not the message
the reader saw, which can quote what they typed.

## The events

| Event | When |
|---|---|
| `sign_in` `ok` | Once for each browser tab a signed-in reader opens, and for each reader of [a frame in your application](embed.md), whose `session` is then another |
| `sign_in` `refused` | `access.yml` keeps out a reader the provider signed in: `tenant` (another organisation), `account` (not in `allow`), `no_identity` (no address the provider vouches for). An application's token that is not valid is a `no_identity` without a name |
| `sign_out` | The reader presses *Sign out* |
| `read` `ok` | A result is about to be shown. Once a tab for the same result: a click that shows it again adds nothing, new rows do. A view that asks the database several things (its rows, their count, the dates they span) adds a line for each. A [list that is searched](search-a-long-list.md) has one line a tab, without `rows`, however many searches. `yamlboard compare` adds one for each query, before it prints anything |
| `read` `refused` | An address names a report that the reader may not see (`rights`, or `reader_values` when nobody is signed in), a dashboard that draws only such reports (the same codes, with its name in `dashboard`), or no report at all (`unknown_report`, with `report` at `null`: the address is the reader's text, and is not copied); or asks for something the report does not allow (`request`) |
| `read` `failed` | The `database` failed: a query, or the look at the report's columns before the first one. `yamlboard compare` has `refused` lines (`rights`, `reader_values`) and `configuration` too. Or the query was `cancelled`: its reader no longer waited for it |
| `export` `ok` | A file is built, just before the browser gets it or `yamlboard export` writes it. A dashboard's HTML page is a line per chart drawn on the board, and a line per query with `yamlboard export`: a chart may take several |
| `export` `refused`, `failed` | No file. On the board, for a download of *Detail*, which reads its rows on the click: `rights` (the report, or what the reader may see, changed since the page), `database`, `conflict` (more rows than the page counted, and than a file takes), `busy` (too many files were being made, or another one of the same tab), `error` (the file could not be made). With `yamlboard export`: `rights`, `reader_values`; `configuration`, `database`, `write`, `error` |
| `dashboard_create`, `dashboard_change` | A dashboard is saved: a new one (or a copy), or over the one it was |
| `dashboard_share`, `dashboard_unshare` | It is shared with everyone, or no longer is |
| `dashboard_delete` | It is deleted, by its owner, by an admin, or with its owner's data |
| `data_delete` | A reader presses *Delete my data and sign out*. A `dashboard_delete` for each dashboard that goes with it comes just before its `ok`. Their mailings and alerts go too, without a line of their own |
| `mailing_create`, `mailing_delete` | Someone asks for a dashboard [to be sent](send-dashboards.md), or stops it. `own` is `false` when they take themselves out of someone else's. To whom is on the `send` lines |
| `alert_create`, `alert_delete` | Someone sets an [alert of theirs](reader-alerts.md), or deletes it. `report` says on what, not the limit nor the filters |
| `propose` | Someone sends a change to a report [for review](propose.md). The request shows the same `proposal` number, and never an email address: this line says who it was |
| `send` `ok` | An email with figures, or a post to Slack or Teams, is about to leave. An emailed dashboard has a line for each query of each report in it, with its rows and its run, and an alert one for each of its queries; a post has one line, with no reader and no report, as it holds a link only |
| `send` `failed` | `delivery`: the mail server or the channel did not take it, after the `ok` that came before |

The events about a proposal, a dashboard, a mailing, an alert or someone's data come in two lines: `started`, before anything is changed, then what came of it: `ok`; `refused`
(`rights`, or `request` when the storage does not take it, such as one dashboard too many); or `failed` (`conflict`,
someone else changed or deleted it meanwhile; `storage`, which did not answer, so the change may have been made or not).
A `started` with nothing after it is a change whose end could not be recorded. A `dashboard_create` has its id and its
name on the `ok` line only.

A dashboard's owner is on no line of an admin's change: find the `dashboard_create` with the same `dashboard_id`. What
changed inside a dashboard is not recorded, nor that a reader downloaded its JSON, which holds no rows; its HTML page is, as an `export`.

A [link from a value to another report](link-reports.md) is an address like any other: following it is a `read` of the
report it opens, `ok` or `refused`. The value it filters on is not recorded, nor the report it was followed from.

A refusal is written once a tab: a click adds nothing, but reloading the page opens a new tab's worth of lines, as does
a sign-in. Watch the file's size, as you would a web server's access log.

An `export` `ok` followed by an `export` `failed` with `write` is a file that could not be put in its place.

## What it does not see

- What the browser does with what it has: a chart saved as an image, a table copied or saved with the table's own
  download icon, a screenshot. The `read` before it is recorded.
- A sign-in that the provider refuses: the board never hears of it. Your provider has its own log.
- A dashboard deleted by its owner takes its mailings with it: only the `dashboard_delete` is written. An email that says that an alert
  stopped has no figure, and no line. `yamlboard send --dry-run` prints figures on the terminal of whoever runs it.
- What the board's administrator does to the storage with `yamlboard store` (`forget`, `purge`), or in PostgreSQL itself.
- [Alerts written in a report](alerts.md), which send figures on a schedule, and the files on disk read without yamlboard.

## When it cannot be written

yamlboard does not start: `run`, `export` and `compare` exit with 2. The file's directory must exist: it is not created, because a
mistyped path would hold a trail that nobody collects.

Once the board runs, it refuses: a result that cannot be recorded is not shown, and a file is not given. The page says
that the record cannot be written; a download just fails. A dashboard is not saved, shared or deleted either. The run log has the reason. `yamlboard export` writes no
file and exits with 5. `yamlboard send` sends nothing more and exits with 1, `yamlboard alert` leaves out the alerts of the
storage and exits with an error: both send the rest at a next run. **A full disk stops the board from showing results**, until there is room again; no restart is
needed. That is the choice: the trail is off unless
someone needs it, and one with silent gaps proves nothing. Signing out always works.

## Files, rotation and replicas

- Lines are only ever added. A new file belongs to the board's account, and is readable by its owner and group (mode
  640, less your `umask`). A file that already exists keeps its mode.
- A line that a full disk cut is ended before the next one, after a restart too, so only that one does not parse. The board's
  account must be able to read the file for that, as it can one it created.
- yamlboard does not rotate it. It opens the file for each line, so `logrotate` can rename it, with no signal and no
  `copytruncate`.
- Each line is plain ASCII: a line break in a name is written `\n` inside its string, and cannot start a line.
- With several replicas, give each its own file, or use standard output and let the platform collect it. `instance` tells
  them apart. A reader's tab stays on one replica, so `session` does not cross them.
- Standard output also has Streamlit's few lines at start, and the [run log](run-log.md#in-a-container-standard-output-only) if you send it there too
  (`--log-dir -`). Each line and each record is written whole, never one inside the other. Keep the lines that start with
  `{"v":`:

    ```bash
    docker logs yamlboard 2>/dev/null | grep '^{"v":' > audit.jsonl
    ```

    The run log holds the reports' SQL, so a report's author could write a line that looks like an event. If the trail
    must stand against them, give it a file of its own.
- On Windows, the mode does not apply: the file has the rights of its folder, so set them there. Nor are lines from
  several processes sure to stay whole: give each process its own file.
- Anyone who can write the file can change it. Send the lines to another machine as they come if that matters.
