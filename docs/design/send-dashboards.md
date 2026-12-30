# Dashboards sent by email, or posted to Slack and Teams

Status: built, 2026-12-30, for 1.12: [how to use it](../how-to/send-dashboards.md). It reuses the channels of the
[alerts](alerts-delivery.md) and their way of running; the requests are in the [storage](storage.md).

## Choices

- **The board writes a request, `yamlboard send` sends it.** The operator's cron starts it. The board process holds no
  mail password, and there is no scheduler to run once among several replicas. "Once" leaves with the next run.
- **The rights are the recipient's, or nothing is sent.** Nobody is signed in when the cron runs. So the board keeps, at
  each sign-in, what `access.yml` matches a person by (email, domain, tenant, groups, roles), and `send` applies
  `access.yml`, as it is then, with the board's own functions (`mailings.rights`). An address alone would not do: rules
  on groups could not be read, and a report with `NOT IN (:reader_…)` would show more to someone whose values are missing.
- **30 days after the sign-in, nothing more.** The board trusts a sign-in as long (its cookie). Someone who lost a group
  at the provider keeps it here no longer than there.
- **The sender is checked at each run too**: someone who left, or is an editor no more, sends nothing.
- **Off unless `channels.yml` says `people`**: without it no group or role is kept.
- **Who was left out is not told to the sender**: it would tell who uses the board. The command prints it, and
  `operations` gets a number.
- **At most one message a person each time, but for a crash.** A run claims a request for an hour, renewed at each person, and
  notes each one written to at once. A claim in the table, not a lock of the connection, which a pooler would lose. A
  run killed between a delivery and its note sends that one again.
- **More people than `max_people` take turns.** In an alert of a file, too many addresses mean a mistake in a query, so nobody is
  written to. Here each address was asked for: those tried the longest ago go first, the others in the next run.
- **A Slack or Teams channel gets a link, no figure.** It has many readers and no rights of its own: figures computed for one of
  them would show to the others. The name is posted only when everyone on the board may see the dashboard in their list.
- **Tables, not pictures.** Drawing a chart without a browser needs a library that yamlboard does not have. Nothing in the
  message loads from elsewhere.

## Not in scope

Attachments, chart images, the filters changed on the page, an hour in a local time zone, people who never open the
board, bounces.
