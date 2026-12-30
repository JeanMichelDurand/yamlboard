---
title: "Alerts"
description: "Say when a number of a report crosses a limit: alerts in the report YAML, checked by yamlboard alert from cron, Kubernetes or CI."
---

# Alerts

An alert says that a number of a report crossed a limit, without anyone opening the board. It is written in the
report's YAML, reviewed like the rest of it, and checked by `yamlboard alert DIR`, which you run on a schedule.

Readers can also [set their own on the board](reader-alerts.md), for themselves.

## In a report

```yaml
alerts:
  - name: Orders too low
    measure: {field: order_id, aggregation: count}   # default: the row count
    by: region                 # optional: one alert per region
    period: yesterday          # a complete period
    date: ordered_at           # the date field, when the report has several
    when: {below: 100}
    notify: [sales-team]       # channels of channels.yml
    remind: 1d                 # optional: say it again while it lasts
    message: Check the import before calling the shops.
```

An alert checks only what a reader could: the report's own fields, aggregations and periods, through the same query
builder. `yamlboard validate` refuses the others, and a channel that does not exist. A report whose rows depend on
the reader (`:reader_` values) cannot have alerts. Every key: [alerts](../reference/report-yaml.md#alerts).

### Periods

`last_hour`, `yesterday`, `last_7_days`, `last_week` (Monday to Sunday, or from the board's [first day](region.md)), `last_month`, `last_quarter`, `last_year`:
each is complete, so a day still filling up raises nothing. Days are UTC. Without `period`, the whole result is
checked.

The period goes through the report's `ranges` when it has one, else it filters `date`, which must be `filterable`.
`last_hour` needs timestamps.

### Conditions

`when` takes one of:

| `when` | On when |
|---|---|
| `{above: 10}`, `{below: 10}` | the value is over, or under, the limit |
| `{outside: [10, 20]}` | the value is under 10 or over 20 |
| `{change: {above: 30}}`, `{change: {below: 30}}` | it rose, or fell, by more than 30 % against the period before (both keys: either way) |
| `{no_data: true}` | the period has no row |

With no row, a count or a sum is 0. An average, a minimum, a maximum, a median or a percentile has no value: the alert keeps the
state it had. Add a `no_data` alert if the absence matters. A change from 0 to more than 0 counts as a rise.

With `by`, the groups are those of the period, of the period before it, and those still on. So a region with no order
at all is checked too, the first time it goes missing. `no_data` with `by` needs `period`.

## Channels

`channels.yml`, in the reports folder, names the channels once. Secrets come from the environment.

```yaml
url: https://board.example.com   # for the links that open the report with the alert's period
operations: ops                  # told when a check fails
channels:
  sales-team: {type: email, host: smtp.example.com, sender: board@example.com, to: [sales@example.com]}
  ops: {type: slack, webhook: "${SLACK_WEBHOOK}"}
```

The keys of each type (`email`, `slack`, `teams`): [alert channels](alert-channels.md).

## Write to the person a row is about

With `send_to`, each person gets an email about their own rows, instead of someone getting the list:

```yaml
alerts:
  - name: Timesheet to complete        # the email's subject
    send_to: email                     # a groupable text field that holds an address
    measure: {field: hours, aggregation: sum}
    period: last_week
    when: {below: 35}
    notify: [people]                   # an email channel with `domains`
    remind: 1d
    max_reminders: 3                   # per period; the default
    message: "Please complete your timesheet: https://timesheet.example.com"
```

- **The channel** has `domains` in place of `to`: only addresses of those domains are written to
  ([Email](alert-channels.md#email)).
- **The SQL lists the people expected**, not only those who logged something: start from the table of people, join the
  log to it, and leave out whoever is on leave. yamlboard writes only to people the result lists. The example is
  [`examples/timesheets`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/timesheets).
  The people and the log can be in two databases: [join them](join-datasources.md).
- **When.** Once when it starts, then at each `remind`, at most `max_reminders` times (with `by`, for each
  value). A value that goes back and forth over the limit does not start again in the same period. A new period starts
  again: with `period: yesterday`, that is every day. Nothing is sent when it ends. Without `period`, an alert that
  ends and comes back starts again. `last_7_days` is refused, as it changes every day.
- **What they read.** The message, the period, and their own values. No link to the board, which may show everybody's
  rows. `by` splits a person's values, by project for example. A sum of nothing is 0.
- **An address that is missing or not allowed** gets nothing. The `operations` channel is told, without the address, and
  the exit code is 3. The command's output names the address refused.
  This holds whether or not that person's value is over the limit.
- **An address written in two ways** (`Ann@example.com` and `ann@example.com`, or with a space) gets nothing either, and
  `operations` is told: each spelling holds only a part of the person's rows. Write `lower(trim(email)) as email` in the
  report's SQL.

Try it first. Neither command changes the state file:

```bash
yamlboard alert reports/ --dry-run                         # show each message and its address, send nothing
yamlboard alert reports/ --send-people-to me@example.com   # send them all to me, and check no other alert
```

An option given an empty value, as by a script's variable that is not set, is refused: nothing is sent.

The state file then holds the addresses of the people told, until the next period. Before reminding staff this way, check the rules on
monitoring people at work that apply to you.

## When it speaks

- When an alert starts, and when it ends. Not at each check. One message lists every group that changed.
- A reminder while it lasts, if the alert has `remind`. A run a little early still sends it: up to 5
  minutes, or a tenth of `remind` when that is less (3 minutes for `30m`).
- When a check fails (the database is down, the SQL no longer runs, a report does not load), the `operations`
  channel is told, then told again when it works, or when the reason is of another kind (an address
  missing, then too many people). Without that channel only the exit code says so. A report limited
  by `rights` sends no database error text, which can quote its data.

## Run it

```bash
yamlboard alert reports/ --dry-run                       # run the checks, show the messages, send nothing
yamlboard alert reports/ --state /var/lib/yamlboard/alerts-state.json
```

| Exit code | Meaning |
|---|---|
| 0 | every check ran and every message was delivered, whether alerts are on or not |
| 1 | a check failed, or nothing was checked (another run is going on) |
| 3 | a delivery failed |
| 4 | both |

(2 is a wrong command line.)

## The state file

The state file holds what each channel was last told. It is `alerts-state.json` in the current directory unless
`--state` names another. It holds group values (such as region names): protect it as you protect the data.

- **A delivery fails:** the state of that channel does not change, so the next check sends the message again. The
  other channels are not told twice. An alert that starts and ends while a channel is down is never sent to it: the
  exit code is what says the channel was down.
- **The file is lost:** the alerts still on are sent once more, and no `end` is sent for those that stopped.
- **One run at a time** per state file: a second one started meanwhile stops with exit code 1, and checks and sends
  nothing. It is held by a lock on `alerts-state.json.lock`, beside the state file, which the system releases when
  the run ends, even killed: that file stays, and need not be removed. Two machines, each with its own copy of the state,
  do not see each other. On a disk without file locks (some network shares), the command warns and runs all the same,
  except for the alerts with `send_to`: they write to nobody, `operations` is told, and the exit code is 3.

### In CI

A CI job starts from an empty disk: keep the file between runs, or every run sends every alert again. In GitHub
Actions:

```yaml
concurrency: yamlboard-alerts          # one run at a time
jobs:
  alerts:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/cache/restore@v4
        with:
          path: alerts-state.json
          key: yamlboard-alerts-
          restore-keys: yamlboard-alerts-
      - run: pipx run yamlboard alert reports/
        env:
          SLACK_WEBHOOK: ${{ secrets.SLACK_WEBHOOK }}
      - uses: actions/cache/save@v4
        if: always()                   # keep what was sent, even when a check failed
        with:
          path: alerts-state.json
          key: yamlboard-alerts-${{ github.run_id }}
```

A cache can be evicted: the alerts still on are then sent once more.
