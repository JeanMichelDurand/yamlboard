# Alerts: delivery

The interface between the alert checks (`yamlboard alert`) and the senders (email, Slack, Teams). The design of the
alerts themselves is [alerts](alerts.md), how to use them [the how-to](../how-to/alerts.md). Code: `src/yamlboard/channels.py`.

## channels.yml

In the reports folder, or the file `--channels` names. It is not read as a report.

```yaml
url: https://board.example.com   # optional: the board's address, for the links in messages
operations: ops                  # optional: the channel told when a check fails
channels:
  sales-team:                    # the name an alert's `notify` gives
    type: email                  # which sender
    to: [sales@example.com]      # every other key belongs to the sender
    password: ${SMTP_PASSWORD}
  ops:
    type: slack
    webhook: ${SLACK_WEBHOOK}
```

`${VAR}` in any text is replaced from the environment when a message is sent, never before: `validate` and a dry run
need no secret. An unset variable fails that channel's delivery. The replaced values are taken out of every error.

## A sender

One module in `src/yamlboard/senders/`, imported by its `__init__.py`:

```python
from yamlboard.channels import Channel, Message, register


@register("slack")
class Slack(Channel):
    webhook: str                 # a pydantic field per key; extra keys are refused

    def send(self, message: Message) -> None:
        ...                      # post message.subject() and message.text(), or format its parts
```

- Raise on any failure. Any exception is a failed delivery; no need to wrap it.
- Set a timeout on every network call. No retry inside `send`: the next check sends the message again.
- Log nothing that holds a setting.
- `validate` checks the key names; it checks the values only of an entry with no `${VAR}`.
- The type of a key that may come from the environment must accept the text the variable holds (`port: int` does).
- Every text in a message comes from the database or the report's author: escape it for the format you send (HTML in
  an email, Slack's `<`, `>` and `&`).
- Tests use no network: replace the transport.

## A message

One message is one alert, for one channel, with every group that changed: see `Message` and `Line` in
`channels.py`. `kind` is `alert` or `failure`. `subject()` and `text()` give a plain rendering.
