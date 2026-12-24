"""Slack, through an incoming webhook (https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks)."""

from __future__ import annotations

from yamlboard.channels import Channel, Message, register
from yamlboard.senders import _common

# Slack cuts a longer text (docs.slack.dev, "Truncating content", read 2026-12-24), which would lose the link.
MAX_CHARS = 40_000


def _escape(text: str) -> str:
    """The three characters Slack reads as markup, so that a value cannot mention a channel or forge a link."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _link(url: str, label: str) -> str:
    url = url.replace("<", "%3C").replace(">", "%3E").replace("|", "%7C")
    return f"<{url.replace('&', '&amp;')}|{label}>"


def _text(subject: str, message: Message, left_out: int) -> str:
    out = [f"*{_escape(subject)}*"]
    for text, url in _common.rows(message, left_out):
        if url is None:
            out.append(_escape(text))
        elif text == "Open the report":
            out.append(_link(url, text))
        else:
            out.append(f"{_escape(text)} {_link(url, 'open')}")
    return "\n".join(out)


@register("slack")
class Slack(Channel):
    webhook: _common.Webhook

    def send(self, message: Message) -> None:
        text = _common.fitted(message, _text, len, MAX_CHARS)
        _common.post(self.webhook, _common.encode({"text": text, "unfurl_links": False, "unfurl_media": False}))
