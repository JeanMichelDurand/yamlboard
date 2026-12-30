"""What the senders share: a message as rows of text and links, fitting it under a service's size limit, and the
POST to a webhook."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import replace
from typing import Annotated, TypeVar

from pydantic import AfterValidator

from yamlboard.channels import Message

TIMEOUT = 30  # seconds, on every network call: a budget chosen, not measured
_TEXT_MAX = 2000  # characters of an error or a note, chosen, not measured: a database error can quote a whole query
_ORDER = {"start": 0, "end": 1, "reminder": 2}  # what is left out of a long message is the least new
_EVENTS = {"start": "started", "reminder": "still on", "end": "ended"}

OPEN = ("Open the report", "Open the dashboard")  # the rows that are the whole message's link
Row = tuple[str, str | None]  # a paragraph, and the address it links to
T = TypeVar("T")


def _https(url: str) -> str:
    url = url.strip()  # a secret read from a file often ends with a newline
    if not url.lower().startswith("https://"):
        raise ValueError("must be an https:// address")  # without the value: it is a secret
    return url


Webhook = Annotated[str, AfterValidator(_https)]


def rows(message: Message, left_out: int = 0) -> list[Row]:
    """The message's paragraphs after its subject, for a sender that writes links under a label."""
    if message.kind == "dashboard":  # nobody's figures: whoever opens the link sees their own
        return [*((x, None) for x in message.note.split("\n") if x), (OPEN[1], message.link)]
    head = f"{message.alert} (report {message.title})" if message.alert else f"Report {message.title}"
    out: list[Row] = [(head, None)]
    facts = (("Limit", message.limit), ("Period", message.period), ("Error", message.error))
    out += [(f"{label}: {value}", None) for label, value in facts if value]
    if message.kind == "alert":
        for x in message.lines:
            group = f"{x.group}: " if x.group else ""
            # A line without a group would link where the whole message does.
            out.append((f"• {_EVENTS[x.event]}: {group}{x.value} (since {x.since})", x.link if x.group else None))
    if left_out:
        out.append((f"{left_out} more not listed here", None))
    if message.note:
        out.append((message.note, None))
    if message.link:
        out.append((OPEN[0], message.link))
    return out


def fitted(message: Message, render: Callable[[str, Message, int], T], size: Callable[[T], int], limit: int) -> T:
    """``render(subject, message, left_out)`` with as many of the message's lines as ``limit`` holds, so that a long list
    of groups is cut rather than refused by the service, and sent again at every check. The subject counts them
    all."""
    subject = message.subject()

    def cut(text: str) -> str:
        return text if len(text) <= _TEXT_MAX else text[:_TEXT_MAX] + "…"

    lines = tuple(sorted(message.lines, key=lambda x: _ORDER[x.event]))
    message = replace(message, error=cut(message.error), note=cut(message.note), lines=lines)
    whole = render(subject, message, 0)
    if size(whole) <= limit:
        return whole
    low, high = 0, len(lines) - 1  # the number of lines kept
    while low < high:
        mid = (low + high + 1) // 2
        if size(render(subject, replace(message, lines=lines[:mid]), len(lines) - mid)) <= limit:
            low = mid
        else:
            high = mid - 1
    return render(subject, replace(message, lines=lines[:low]), len(lines) - low)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirected POST is replayed as a GET without its body: the 200 that answers it delivered nothing."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def encode(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def post(url: str, body: bytes) -> None:
    """POST JSON to a webhook; raise unless it answers 2xx. No reason given holds the address, which is a secret:
    urllib and http.client quote parts of it, which ``Channels.deliver`` would not recognise."""
    try:
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with _OPENER.open(request, timeout=TIMEOUT):
            return
    except urllib.error.HTTPError as e:
        answer = e.read(200).decode("utf-8", "replace").strip()
        raise RuntimeError(f"the webhook answered {e.code}" + (f": {answer}" if answer else "")) from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"the webhook could not be reached: {e.reason}") from None
    except TimeoutError:
        raise RuntimeError(f"the webhook did not answer within {TIMEOUT} s") from None
    except Exception as e:  # noqa: BLE001 — any other reason may quote the address
        raise RuntimeError(f"the request failed ({type(e).__name__})") from None
