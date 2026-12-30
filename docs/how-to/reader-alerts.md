---
title: "Alerts that readers set for themselves"
description: "Let each reader of the board ask for an email when a number of a report crosses a limit, on their own rows: how to turn it on, what they can watch, and how yamlboard alert checks it with their rights."
---

# Alerts that readers set for themselves

Someone who reads a report can ask to be told when one of its numbers crosses a limit. The email goes to them alone, and is
computed with **their own** [rights](../concepts/sign-in.md) and [row-level security](../concepts/row-level-security.md). For
alerts that a team shares, write them [in the report](alerts.md).

## Turn it on

It takes what [dashboards by email](send-dashboards.md#turn-it-on) take: sign-in, the [storage](storage.md), and an email
channel named under `people` in `channels.yml`. Then give the storage to the command that checks the alerts:

```text
*/15 * * * * yamlboard alert /srv/reports --state /var/lib/yamlboard/alerts-state.json --store "$YAMLBOARD_STORE"
```

With `YAMLBOARD_STORE` set and `people` in `channels.yml`, `--store` can be left out. The alerts of the reports' files are
checked as before.

## On the board

*Alert me* (the bell), beside a report's name:

- **What to watch**: the row count, or a number the report lets readers measure; above or below a limit, or up or down by
  more than a percentage since the period before.
- **Period**: the last complete hour, day, week, month, quarter or year, in UTC, or the whole report on the dates it opens on.
- **For each**: one alert per value of a field, such as a region. A value with no row left, in the period and in the one before, is not
  told of any more: it may be one that the person may no longer see.
- **On which rows**: the filters on the page when the alert is created. The report's other parameters keep their defaults.
- **A reminder** every day or every week while it lasts, 3 at most in a period.

One email when it starts, none when it ends. A new period starts again. The same place lists the person's alerts, 20 at most,
and deletes them.

## What is not checked

An alert is left out of a check, and nothing is sent, when its person's rights cannot be known or no longer allow it:
they have not signed in for 30 days (or [`sign_in_days`](send-dashboards.md#rights-can-be-out-of-date)), `access.yml` refuses
them, another account has signed in with their address since, or the report is not one they may see. The command says `skip`,
and that is not a failure.

An address belongs to the last account that signed in to the board with it. When it passes to someone else, the alerts of the
first account stop, until that account signs in again. The board only learns it from a sign-in: until the new person signs in, the
first account's alerts go on for as long as its last sign-in counts (30 days, or `sign_in_days`).

When the report changes and no longer allows what the alert asks (a filter, a field), the check fails: exit code 1. It is never
judged on fewer filters than were saved.

The person sees it beside the alert in *Alert me*: *Not checked since 30 Dec 2026: the report does not allow its filter on
Region*. And:

| Why | Its person gets an email | Exit code | `operations` is told |
|---|---|---|---|
| The report no longer allows a filter or a field of it | Once | 1 | Yes |
| The report is gone, or they may no longer see it | Once. It names the alert, not the report | 0 | No |
| Its query fails or takes too long: a database that is down | No | 1 | Yes |
| Their rights are not known, another account has their address now, or it is outside `domains` | No | 0 | No |

Once it is checked again, the note goes; if it stops later, there is a new email. `operations` hears once per report that alerts
people set cannot be checked, and how many, then that it works again: not whose they are, nor what they watch.

The [exit codes](alerts.md#run-it) are those of `yamlboard alert`, for both kinds of alerts. `--dry-run`, `--select` and
`--send-people-to` apply to both too; the second sends every alert that is on, told already or not, and notes nothing. More people than the channel's `max_people` in
one run: those written to the longest ago go first, the others wait for the next check, and the exit code is 3.

**What it costs**: the queries of one run are the number of alerts, times 1, or times 2 for those that compare periods or have
*For each* with a period, plus as many short ones that look up the report's columns. 200 alerts checked every 15 minutes are 800
to 1,600 queries an hour: choose the cron's interval with that in mind.

One alert that fails does not stop the others. They are checked one after the other, so a slow one delays them: the datasource's
[`timeout`](query-timeout.md) applies, and without one nothing stops it.

With an [audit trail](audit-trail.md), give `yamlboard alert` its file too (`--audit FILE`, or `YAMLBOARD_AUDIT`): each email with
figures has its lines, or is not sent.

## Personal data

The storage keeps each alert, with the values it filters on, what its person was last told, and why it is not
checked. [Deleting a
person](storage.md#personal-data) deletes them.
