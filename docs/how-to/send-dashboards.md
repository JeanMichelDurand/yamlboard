---
title: "Send dashboards by email, or to Slack and Teams"
description: "Let people email a dashboard from the board, once, daily, weekly or monthly. Each recipient gets the figures that their own rights and row-level security let them see; a cron job runs yamlboard send. Or post its link to Slack or Teams."
---

# Send dashboards by email, or to Slack and Teams

People ask for it on the board; a command that you schedule sends it. Each recipient gets the figures that **their own**
[rights](../concepts/sign-in.md) and [row-level security](../concepts/row-level-security.md) let them see, as tables, with
a link to the dashboard.

## Turn it on

It needs [sign-in](../concepts/sign-in.md) and the [storage](storage.md).

1. In `channels.yml`, in the reports folder, name under `people` an [email channel](alert-channels.md#email) with
   `domains`: the only mail domains that are written to.

    ```yaml
    url: https://board.example.com
    people: mail
    operations: ops                  # optional: told how many people were left out
    channels:
      mail:
        type: email
        host: smtp.example.com
        sender: board@example.com
        user: board@example.com
        password: ${SMTP_PASSWORD}
        domains: [example.com]
        max_people: 100              # in one run: the others wait for the next one
      ops:
        type: slack
        webhook: ${SLACK_WEBHOOK}
    ```

2. Schedule the command, with the board's storage and `SMTP_PASSWORD` in its environment. Its frequency is the longest that a
   message waits:

    ```text
    */10 * * * * yamlboard send /srv/reports --store "$YAMLBOARD_STORE"
    ```

The board never needs `SMTP_PASSWORD`: it sends nothing itself.

## On the board

*Send this dashboard* (the envelope), beside a dashboard's name: once, every day, Monday to Friday, every week or every
month, at an hour of the board's [time zone](time-zone.md), UTC without one. The same place lists what you send and what others send you, each with a *Stop* button.

A message keeps the zone it was asked in, and the list says which: *every day at 07:00 New York*. When a board gets a time zone, those asked for before
stay at their hour in UTC. To move one, stop it and ask for it again. On the day the clocks change, a message whose hour is skipped leaves as
the clock jumps, and one whose hour comes twice leaves once, at the first.

| Who | To themselves | To others |
|---|---|---|
| Anyone signed in with an email | Any dashboard they can open | No |
| An [editor or an admin](storage.md#personal-and-shared-dashboards) | Any dashboard they can open | A shared dashboard, or one of the folder's files |

- The dashboard is sent as it is saved, not with the filters changed on the page.
- A table has 20 lines at most: the last ones for dates, the highest for the rest. A map, a schedule or a graph is only named.
- With `split_first`, the first measure has a column for each value of the split, and the others one each, for all of them together, as on
  the chart.
- Where the board draws another chart than the one asked, as [its parts do not add up](aggregations.md#say-whether-its-results-add-up),
  the same sentence is under the table.
- A person sends 20 dashboards at most, each to 50 people.

## To Slack or Teams

A channel gets a shared dashboard's **name, its description, who shares it and its link, and no figure**: many people read a
channel, and nobody's rights could be used to compute what all of them see. Whoever opens the link signs in and sees their own.

List the channels that people may post to, of type [`slack` or `teams`](alert-channels.md), with the board's address:

```yaml
url: https://board.example.com
dashboards: [team]
channels:
  team: {type: slack, webhook: "${SLACK_WEBHOOK}"}
```

An editor or an admin then picks them in the same form, once or on a schedule, for a shared dashboard or one of the
folder's files. It works with or without `people`. A dashboard whose reports all need a [right](../concepts/sign-in.md) is not
posted, as its name is for some readers only. `--send-people-to` posts nothing.

## Who receives nothing

Rights are computed at each sending, from `access.yml` as it is then. When that cannot be done, nothing is sent:

- to someone who has **not signed in to the board for 30 days**, or never since you turned this on. The groups and roles
  of a person come from their sign-in, and a sign-in lasts 30 days on the board. `sign_in_days` makes it shorter;
- to someone whom `access.yml` refuses, or an address outside `domains`;
- to someone who would see no chart of the dashboard, or for whom it is no longer shared;
- to anyone, when the person who sends it could not send it today: they left, are no longer an editor, or have not signed
  in for as long.

The command prints who and why. The sender is not told, as that would say who uses the board.

### Rights can be out of date

The board learns a person's groups and roles when they sign in, and only then. **Someone taken out of a group at your identity
provider still receives that group's figures until they sign in again, or for 30 days at most.** The same holds for an account
that the provider disabled.

- **To stop someone at once, change `access.yml`**: take them out of `allow`, or out of the right or the reader rule. It is read
  at each sending.
- The most recent sign-in counts. A browser still open on an older one does not bring back what it gave.
- An address belongs to the last account that signed in with it. The dashboards that an earlier account asked for stop, until
  that account signs in again. This also holds for one person with two accounts on the same address.
- To shorten the delay, set `sign_in_days` on the channel, 1 to 30. People who open the board less often then receive nothing:

    ```yaml
    channels:
      mail:
        type: email
        domains: [example.com]
        sign_in_days: 7
    ```

The same rule and the same setting apply to the [alerts that readers set](reader-alerts.md).

## Its look

The emails have the [theme](theme.md) of the board: `theme.yml` in the reports folder, or the file that the `YAMLBOARD_THEME` variable names,
the light side when there is one. A theme that does not load stops no email: the command says so, and yamlboard's colours are used.

## The command

```bash
yamlboard send reports --dry-run                          # what is due, printed; nothing is sent
yamlboard send reports --send-people-to me@example.com    # every message, due or not, to one address
```

- **Exit codes**: 0; 1 when a query failed or nothing could be checked; 3 when someone was not written to; 4 for both.
- **After a failure**, the next run writes to those who were not written to, for 24 hours from
  its first attempt. A message goes without a chart
  that could not be read, and says so. The log says why: a variable that cron does not have, a driver that is missing. One
  message that fails does not stop the others.
- **More people than `max_people`**: those of the dashboards tried the longest ago are written to, the others wait for the next run. The exit
  code is 3 until nobody waits, and `operations` is told how many do. With a cron that runs once a day, the last ones wait a day.
- **After 3 failures in a row**, the mail server is taken as down and the rest waits for the next run, which starts with those tried
  the longest ago. A message or an address that the server refuses is not counted.
- **Several runs at once** do not send twice. A run killed at the wrong moment may send one message again, and what it was
  sending waits for an hour.
- After a stop of the cron, a schedule sends once, not once for each time missed.
- **Row-level security values** are in neither its output nor its log, also when a query fails: the output names the chart, the log
  has the database's message without them.
- Its [run log](run-log.md) is `yamlboard-send.log`, with whom each query was run for.

## Audit trail

With an [audit trail](audit-trail.md), give `yamlboard send` its file too (`--audit FILE`, or `YAMLBOARD_AUDIT`): each message has its
lines, with who it is for and which reports it shows. What cannot be recorded is not sent.

## Personal data

The storage then keeps, for each person, what their last sign-in said: email, domain, tenant, groups and roles, and its
date; and the addresses each dashboard is sent to. [Deleting a person](storage.md#personal-data) deletes them, and takes
their address out of what others send. A message, once sent, is out of the board's reach.

## Not tried

A real Slack or Teams channel: the messages were checked with the services replaced. A company's mail server: it was sent through a test server on the same machine, and read in Chromium, not in Outlook or
Gmail.
