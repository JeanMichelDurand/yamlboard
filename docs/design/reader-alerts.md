# Alerts that readers set

Status: built, 2026-12-30, for 1.12: [how to use it](../how-to/reader-alerts.md). Extends the [alerts](alerts.md) of the
reports' files. Who can be written to, and with whose rights, is decided as for the [dashboards sent by
email](send-dashboards.md).

## Choices

- **The same command and the same judge.** `yamlboard alert` checks them after those of the files, when it is given the
  storage. `alerts.evaluate` judges both; an `Asker` adds the person's row-level values, their filters and the dates the
  report opens on.
- **To the person who set it only.** So there is always someone to compute it for: a report with row-level security,
  which an alert in a file refuses, is allowed here.
- **A filter that the report no longer allows stops the alert.** Leaving it out would watch more rows than was asked.
- **Someone whose rights are not known is skipped, not a failure.** People leave; the exit code would never be 0 again.
- **An alert that stopped is said, once.** Whoever set it believes they are covered. The storage keeps why, since when, and that
  they were written to. Only for what will not pass by itself: a database that is down is the run's failure. Not to who is
  away either: they may have left. The email names the alert and never the report, which they may not see any more.
- **What was told is in the storage**, not in the state file, and changes once the message is delivered. An alert is
  claimed, at the version that was read, before its message: a second run started meanwhile finds another version, or a claim.
- **The link opens the report**, unlike in the alerts sent to people by a file: the board shows them their own rows.

## Not in scope

Alerts for someone else, Slack or Teams, a time to check at (the cron says it), a condition on several numbers.
