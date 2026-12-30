# Alerts

Status: accepted, 2026-12-24, for 1.8. The 1.8 part is built: [how to use it](../how-to/alerts.md). The other part, [alerts a reader sets](reader-alerts.md), is built in 1.12.

An alert says that a number of a report crossed a limit, to the people who should act, without anyone opening the
board. It comes in two steps, so that the first needs no storage:

| | 1.8: alerts of the report | 1.12: alerts of a reader |
|---|---|---|
| Who writes it | The report's author, in the YAML, reviewed in Git | Any reader allowed to, on the board |
| Mode | Light and full | Full: the alert is kept in the store |
| Who receives it | The channels named in the alert | That reader |
| Checked by | `yamlboard alert DIR`, run by cron, Kubernetes or CI | The same command, on a schedule |

## In a report

```yaml
alerts:
  - name: Orders too low
    measure: {field: order_id, aggregation: count}
    by: region                 # optional: one alert per region
    period: yesterday          # a complete period, so a day still filling up raises nothing
    when: {below: 100}
    notify: [sales-team]       # channels defined outside the report
    message: Check the import before calling the shops.
```

- **What it can check** is what a reader could: the report's own fields, aggregations and periods, through the same
  query builder. Every value is bound.
- **Conditions in 1.8:** above, below, outside a range, change against the previous period, and no data.
- **Channels** (email, Slack, Teams) are defined once for the folder, with addresses and passwords taken from the
  environment.

## What a message says

The alert's name, the value and its limit, the period, the group concerned, the author's message, and a link that
opens the report with the same filters. One message lists all the groups that changed, not one message per group.

## When it speaks

- When an alert starts, and when it ends. Not at each check.
- A reminder while it lasts, if the alert asks for one (`remind: 1d`).
- When the check itself fails: a silent alert must mean "all is well", never "the database was down". This goes to a
  separate operations channel.

To know what changed, the command keeps its last results in a small file, or in the store in full mode. If the file is
lost, alerts that are still on are sent once more.

## Rights

Nobody is signed in when the command runs. A report limited by `rights` must name its channels explicitly, and a report
whose rows depend on the reader is refused until full mode can compute it for each person who receives it.

## Not in scope

On-call schedules, escalation, silences, and detecting anomalies without a limit someone chose.

## Done when

- An alert written in YAML reaches email, Slack and Teams, once when it starts and once when it ends.
- `yamlboard validate` refuses an alert the report does not allow, or an unknown channel.
- A dry run shows what would be sent, and sends nothing.
- A failed check and a failed delivery are both visible in the exit code.
