# Alerts sent to the person a row is about

Status: built, 2026-12-29, for 1.9: [how to use it](../how-to/alerts.md#write-to-the-person-a-row-is-about).
Extends [alerts](alerts.md) and their [delivery](alerts-delivery.md).

## Goal

Each developer who has not filled in their timesheet gets an email about their own. Today an alert can only send the
whole list to addresses written in `channels.yml`, and someone has to forward it.

## In a report

```yaml
alerts:
  - name: Timesheet to complete        # the email's subject
    send_to: email                     # new: the field that holds each person's address
    measure: {field: hours, aggregation: sum}
    period: last_week
    when: {below: 35}
    notify: [people]                   # a channel with `domains`
    remind: 1d
    max_reminders: 3                   # new: then silence until the next period
    message: "Please complete last week: https://timesheet.example.com"
```

```yaml
channels:
  people:
    type: email
    host: smtp.example.com
    sender: board@example.com
    reply_to: project.lead@example.com # new, optional: a person answers, not the board
    domains: [example.com]             # new, in place of `to`: the only mail domains written to
    max_people: 100                    # new: more in one run, and nobody is written to
```

The alert is checked once per address, as `by` does per value. `by` can still split a person's lines, by project for
example. `send_to` is a text field readers may group by.

**The SQL must list the people expected, not only those who logged time**: someone who never logged anything has no
row in the time log. The query starts from the table of people and joins the time log of the period to it. People on
leave are left out there too: yamlboard does not know who is away, and never writes to someone the result no longer
lists. The example is `examples/timesheets`.

## Who can be written to

- Only an address whose domain is in `domains`, compared whole and without case: `example.com` does not allow
  `mail.example.com`. The database chooses the person, never the domain.
- One plain address per value. A list, a display name or a line break is refused. So is a value that names another
  domain in a way some software would read: `=?…?=`, which a mail header decodes, and `%` or `!`, which a mail server
  can take as a route.
- The address checked is the one given to the server (`RCPT TO`), and the message is not sent if its `To` header reads
  as anything else.
- `validate` refuses `send_to` with a channel that has no `domains` (Slack and Teams included), a channel with
  `domains` in an alert without `send_to`, and `to` with `domains`.
- More than `max_people` people in one run (default 100): nobody is written to, and `operations` is told. A wrong
  query must not email the whole company.

## What a person receives

One email per alert, to them alone, with their own rows: the author's message, the period, the value and the limit.
Never another person's name, value or number of people concerned.

No link to the board: its report may show everybody's rows. The author's message gives the address to go to.

## When

- When the alert starts for them, then at each `remind`, at most `max_reminders` times (default 3). A change of case in an address is not a new start.
- **Going back and forth over the limit is not a new start.** Within a period, an alert that ends and comes back counts
  as a reminder: it waits for `remind`, and for nothing more once `max_reminders` is reached. With `by`, this is per
  value. An alert without `period` has no end to count to: it is forgotten when it ends, and starts again if it comes
  back.
- **A new period starts again.** Someone who misses two weeks in a row is told about each. Alerts to a channel do not
  do this: still on, they stay silent without `remind`.
- **Nothing when it ends.** They know they filled it in.
- `last_7_days` is refused: it is a new period every day.
- Hours and days are those of the schedule that runs `yamlboard alert`: weekdays at 9:00 means no email on Sunday.

One fix comes with this, for every alert: a reminder is due a full `remind` after the last one, to the minute. A daily run
that started at 9:01 yesterday and at 9:00 today sent nothing today. A tolerance absorbs it: 5 minutes, or a
tenth of `remind` when that is less.

Two runs at once on a state file would each send what the other sends: the second one stops, and sends nothing.
On a disk without file locks nothing can tell them apart: ordinary alerts go on with a warning, as in 1.8.0, and those
with `send_to` write to nobody.

## When something is wrong

| Case | What happens |
|---|---|
| An address that is not allowed, whatever its value | Not sent. `operations` is told how many, not who. The command's output names them. Exit code 3 |
| Rows with no address | Not sent. `operations` is told that there are some: without an address, they cannot be told apart. Exit code 3 |
| An address written in several ways (`Ann@`, `ann@`, outer spaces) | Not sent: the database added up each one alone, so each value is a part of the person's. `operations` is told how many, and to use `lower(trim(…))` in the report's SQL. Exit code 3 |
| The state file cannot be locked (a disk without file locks) | Nobody is written to, and `operations` is told. Exit code 3 |
| The server is down | After 3 failures in a row, the others wait for the next check. Exit code 3 |
| The connection fails after the server accepted a message | Sent: it is not sent again |
| The server refuses one address | The others are sent. That one is tried again at the next check. Exit code 3 |
| The check fails | `operations` is told, as today. Nobody else |

`operations` is told again when the kinds of reason change, one more or one less: rows without an address, known for
weeks, must not hide that nobody was written to today. Not when only a number changes.

A person's leader sees who is late through a second alert on the same report, with `by` and an ordinary channel.

## Trying it safely

- `--dry-run` prints each message with its address, and sends nothing.
- `--send-people-to me@example.com` sends the personal messages to that one address, marked with the person each was
  for, and does not change the state. `max_people` still applies. No other alert is checked.
- An option of `yamlboard alert` left empty (a variable not set in a script) is refused, and nothing is sent. Taken as
  left out, `--send-people-to ""` would write to everyone.

## Personal data

The state file holds the addresses of the people told, in lower case, until the next period (without `period`, until
their alert ends): protect it as the data. The message is a
reminder about one's own record; it is not a measure of performance. Whoever sets it up checks the local rules on
monitoring staff.

## Not in scope

Slack or Teams direct messages (they need an application with rights over the workspace), HTML, escalation to a
manager, calendars of holidays, and unsubscribing.

## Done when

- Two people late, one on time, one without an address: two emails, each with its own rows, and `operations` told of one.
- A run repeated the same hour sends nothing; the next period sends again.
- No address outside `domains` is ever given to the server.
- It was sent for real once, through a real SMTP server.
