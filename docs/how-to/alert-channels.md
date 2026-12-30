---
title: "Alert channels: email, Slack and Teams"
description: "Define in channels.yml where yamlboard's alerts go: an SMTP server, a Slack incoming webhook or a Microsoft Teams Workflows webhook, with secrets taken from the environment."
---

# Alert channels: email, Slack and Teams

An alert names the channels it goes to (`notify`). The channels are defined once, in `channels.yml` in the reports
folder (or the file `--channels` names):

```yaml
url: https://board.example.com   # optional: the board's address, for the links in messages
operations: ops                  # optional: the channel told when a check fails
people: mail                     # optional: the email channel that writes to the people of the board, see below
dashboards: [shops]              # optional: the Slack and Teams channels that shared dashboards may be posted to
channels:
  sales-team:                    # the name `notify` gives
    type: email
    host: smtp.example.com
    sender: board@example.com
    to: [sales@example.com]
    user: board@example.com
    password: ${SMTP_PASSWORD}
  shops:
    type: teams
    webhook: ${TEAMS_WEBHOOK}
  ops:
    type: slack
    webhook: ${SLACK_WEBHOOK}
```

`${VAR}` is replaced from the environment when a message is sent, so the file can be committed;
`${file:/run/secrets/slack}` reads a [mounted file](../concepts/datasources.md#secrets-from-files). A webhook address is
a secret, as a password is: whoever has it can post.

`people` lets the people of the board [send dashboards by email](send-dashboards.md) and [set their own alerts](reader-alerts.md), through an email channel with
`domains`. Leave it out, with its channel, if you only want alerts.

`dashboards` lists the Slack and Teams channels where people may post [the link of a shared
dashboard](send-dashboards.md#to-slack-or-teams). It needs `url`.

## What a message holds

The alert's name and its report, the limit, the period, each group that changed with its value and since when, the
author's message, and links that open the report with the same filters (when `url` is set). One message lists every
group of an alert that changed.

`operations` names the channel that is told when a check fails, so that silence means all is well. It can be of any
type, and its message gives the error.

Slack and Teams limit the size of a message (40,000 characters, 28 KB). A longer list is cut: the message says how
many groups it leaves out, and the subject still counts them all. In those two, an error or an author's
message over 2,000 characters is shortened too. An email is never cut.

A delivery that fails is not retried at once: the next check sends the message again.

## Email

| Key | Value |
|---|---|
| `host` | the SMTP server |
| `sender` | the `From` address |
| `to` | a list of addresses, or one text with commas between them (`${ALERT_TO}`) |
| `domains` | in place of `to`: the mail domains of the people an alert's [`send_to`](alerts.md#write-to-the-person-a-row-is-about) may write to, each written whole: `example.com` does not allow `mail.example.com` |
| `max_people` | with `domains`: when one run would write to more people than this (default 100), an alert with `send_to` writes to nobody and tells `operations`. [Dashboards](send-dashboards.md#the-command) and [readers' alerts](reader-alerts.md) are asked for one by one: they write to this many, and the others wait for the next run |
| `sign_in_days` | with `domains`, on the channel that `people` names: how many days a person's last sign-in to the board stands for their rights, 1 to 30 (default 30). See [Rights can be out of date](send-dashboards.md#rights-can-be-out-of-date) |
| `reply_to` | the address that gets the answers |
| `security` | `starttls` (default, port 587), `ssl` (TLS from the start, 465) or `none` (25) |
| `port` | when the server does not use the usual one |
| `user`, `password` | to sign in; both or neither, and never with `security: none` |

Messages are plain text. The server's certificate is verified. When the server refuses one of the addresses, the
delivery fails although the others received the message, and they receive it again at each check until the address
is corrected.

A channel with `domains` sends one message per person. An address the server refuses, or a message it finds too large, does not stop the others: only that
one is tried again at the next check. An address holding `%`, `!` or `=?` is never written to, as a mail server or a
header can read another domain in it. After 3 other failures in a row, the rest waits for the next check. `domains`, `max_people`
and `sign_in_days` are written in the file, not taken from the environment.

## Slack

[Create an incoming webhook](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks) for the
channel (a Slack app with *Incoming Webhooks* on), and give its address as `webhook`.

## Microsoft Teams

Use a webhook of the **Workflows** app. The older connector webhooks (*Incoming Webhook* under *Connectors*) were
[retired by Microsoft in May 2026](https://learn.microsoft.com/en-us/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook)
and no longer work.

1. In Teams, open the channel's **More options (…)**, then **Workflows**.
2. Choose the template **Send webhook alerts to a channel** (or *to a chat*). yamlboard does not sign in, so the
   templates limited to specific people or to your organisation do not fit.
3. Save, copy the webhook address, and give it as `webhook`.

The message is an Adaptive Card, posted under the Workflows bot's name. A workflow belongs to the person who created
it: add a co-owner, so that it outlives their account. yamlboard learns that the workflow accepted the message, not
that the card was posted; the workflow's run history shows that.
