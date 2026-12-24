"""Microsoft Teams, through a webhook of the Workflows app: the Office 365 connectors and their incoming webhooks
were retired in May 2026
(https://learn.microsoft.com/en-us/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook)."""

from __future__ import annotations

from yamlboard.channels import Channel, Message, register
from yamlboard.senders import _common

# Teams refuses a message over 28 KB (the page above, read 2026-12-24).
MAX_BYTES = 28_000


def _paragraph(text: str, url: str | None = None, **style: str) -> dict:
    """A RichTextBlock, which reads no Markdown (a TextBlock does): a value shows as it is, and forges no link."""
    runs = [{"type": "TextRun", "text": text, **style}]
    if url:
        runs.append({"type": "TextRun", "text": " "})
        runs.append({"type": "TextRun", "text": "open", "color": "Accent", "underline": True,
                     "selectAction": {"type": "Action.OpenUrl", "url": url}})
    return {"type": "RichTextBlock", "inlines": runs}


def _body(subject: str, message: Message, left_out: int) -> bytes:
    body = [_paragraph(subject, weight="Bolder")]
    actions = []
    for text, url in _common.rows(message, left_out):
        if text == "Open the report" and url:
            actions.append({"type": "Action.OpenUrl", "title": text, "url": url})
        else:
            body.append(_paragraph(text, url))
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard",
            "version": "1.2", "body": body, "actions": actions}
    attachment = {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
    return _common.encode({"type": "message", "attachments": [attachment]})


@register("teams")
class Teams(Channel):
    webhook: _common.Webhook

    def send(self, message: Message) -> None:
        _common.post(self.webhook, _common.fitted(message, _body, len, MAX_BYTES))
