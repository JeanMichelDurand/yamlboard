---
title: "Alerts"
description: "Say when a number of a report crosses a limit: alerts in the report YAML, checked by yamlboard alert from cron, Kubernetes or CI."
---

# Alerts

An alert says that a number of a report crossed a limit, without anyone opening the board. It is written in the
report's YAML, reviewed like the rest of it, and checked by `yamlboard alert DIR`, which you run on a schedule.

!!! note
    This release checks alerts and keeps their state. The email, Slack and Teams channels are not in it yet:
    `--dry-run` shows what would be sent.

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

`last_hour`, `yesterday`, `last_7_days`, `last_week` (Monday to Sunday), `last_month`, `last_quarter`, `last_year`:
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

With no row, a count or a sum is 0. An average, a minimum, a maximum or a median has no value: the alert keeps the
state it had. Add a `no_data` alert if the absence matters. A change from 0 to more than 0 counts as a rise.

With `by`, the groups are those of the period, of the period before it, and those still on. So a region with no order
at all is checked too, the first time it goes missing. `no_data` with `by` needs `period`.

## Channels

`channels.yml`, in the reports folder, names the channels once. Secrets come from the environment.

```yaml
url: https://board.example.com   # for the links that open the report with the alert's period
operations: ops                  # told when a check fails
channels:
  sales-team: {type: ...}
  ops: {type: ...}
```

The format and the interface of a channel type: [delivery](https://github.com/JeanMichelDurand/yamlboard/blob/main/docs/design/alerts-delivery.md).

## When it speaks

- When an alert starts, and when it ends. Not at each check. One message lists every group that changed.
- A reminder while it lasts, if the alert has `remind`.
- When a check fails (the database is down, the SQL no longer runs, a report does not load), the `operations`
  channel is told, then told again when it works. Without that channel only the exit code says so. A report limited
  by `rights` sends no database error text, which can quote its data.

## Run it

```bash
yamlboard alert reports/ --dry-run                       # run the checks, show the messages, send nothing
yamlboard alert reports/ --state /var/lib/yamlboard/alerts-state.json
```

| Exit code | Meaning |
|---|---|
| 0 | every check ran and every message was delivered, whether alerts are on or not |
| 1 | a check failed |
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
- **One run at a time** per state file: two at once can send a message twice.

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
