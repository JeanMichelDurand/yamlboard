"""The email, Slack and Teams senders, with fake transports: no network."""

import io
import json
import smtplib
import urllib.error

import pytest

from yamlboard.channels import Channels, DeliveryError, Line, Message
from yamlboard.senders import _common, slack, teams

HOOK = "https://hooks.example.com/services/T000/B000/s3cret"
LINK = "https://board.example.com/?report=orders&from=2026-12-23"


def message(n=2, **over):
    lines = tuple(Line("start", f"region: R{i}", "42", "2026-12-24T06:00:00", f"{LINK}&region=R{i}")
                  for i in range(n))
    values = {"kind": "alert", "report": "orders", "title": "Orders", "alert": "Orders too low", "lines": lines,
              "limit": "below 100", "period": "2026-12-23", "note": "Check the import.", "link": LINK}
    return Message(**{**values, **over})


def failure():
    line = Line("start", None, "", "2026-12-24T06:00:00")
    return Message("failure", "orders", "Orders", "Orders too low", (line,), error="database <down>")


class Response(io.BytesIO):
    status = 200


@pytest.fixture
def posts(monkeypatch):
    sent = []

    def open_(request, timeout):
        sent.append((request.full_url, json.loads(request.data), len(request.data), timeout))
        return Response(b"ok")

    monkeypatch.setattr(_common._OPENER, "open", open_)
    return sent


class SMTP:
    log: list
    refused: dict

    def __init__(self, host, port, timeout, context=None):
        self.log.append(("connect", type(self).__name__, host, port, timeout))

    def quit(self):
        pass

    def close(self):
        pass

    def starttls(self, context):
        self.log.append(("starttls",))

    def login(self, user, password):
        self.log.append(("login", user, password))

    def send_message(self, mail, to_addrs):
        assert to_addrs == [x.addr_spec for x in mail["To"].addresses]
        self.log.append(("send", mail))
        return self.refused


@pytest.fixture
def smtp(monkeypatch):
    fake = type("Plain", (SMTP,), {"log": [], "refused": {}})
    monkeypatch.setattr(smtplib, "SMTP", fake)
    monkeypatch.setattr(smtplib, "SMTP_SSL", type("Secure", (fake,), {}))
    return fake


def channels(**entry):
    return Channels({"c": entry})


EMAIL = {"type": "email", "host": "smtp.example.com", "sender": "board@example.com", "to": ["sales@example.com"]}


def test_email(smtp, monkeypatch):
    monkeypatch.setenv("SMTP_PASSWORD", "pw")
    monkeypatch.setenv("TO", "a@example.com, b@example.com")
    entry = {**EMAIL, "to": "${TO}", "user": "board", "password": "${SMTP_PASSWORD}"}
    channels(**entry).deliver("c", message(alert="Orders\ntoo low"))
    assert [x[0] for x in smtp.log] == ["connect", "starttls", "login", "send"]
    assert smtp.log[0][1:] == ("Plain", "smtp.example.com", 587, _common.TIMEOUT)
    mail = smtp.log[-1][1]
    assert mail["Subject"] == "[yamlboard] Orders too low: 2 started"
    assert mail["To"] == "a@example.com, b@example.com"
    body = mail.get_content()
    for part in ("below 100", "2026-12-23", "region: R0: 42", "region: R1: 42", "Check the import.",
                 f"{LINK}&region=R1", f"Open the report: {LINK}"):
        assert part in body


def test_email_over_tls_from_the_start(smtp):
    channels(**EMAIL, security="ssl").deliver("c", message())
    assert smtp.log[0][1:4] == ("Secure", "smtp.example.com", 465)
    assert [x[0] for x in smtp.log] == ["connect", "send"]


def test_email_refused_recipient_fails(smtp):
    smtp.refused["sales@example.com"] = (550, b"unknown")
    with pytest.raises(DeliveryError, match="refused sales@example.com"):
        channels(**EMAIL).deliver("c", message())


@pytest.mark.parametrize(("entry", "reason"), [
    ({**EMAIL, "user": "board"}, "go together"),
    ({**EMAIL, "user": "board", "password": "pw", "security": "none"}, "not sent"),
    ({**EMAIL, "to": []}, "at least one"),
    ({"type": "slack", "webhook": "http://hooks.example.com/x"}, "https"),
    ({"type": "teams", "webhook": "file:///etc/passwd"}, "https"),
])
def test_settings_refused(entry, reason):
    (problem,) = channels(**entry).problems()
    assert reason in problem


def test_slack(posts, monkeypatch):
    monkeypatch.setenv("HOOK", HOOK + "\n")
    channels(type="slack", webhook="${HOOK}").deliver("c", message(alert="<!channel> & co", n=1))
    ((url, payload, _, timeout),) = posts
    assert (url, timeout) == (HOOK, _common.TIMEOUT)
    text = payload["text"]
    assert "<!channel>" not in text and "&lt;!channel&gt; &amp; co" in text
    for part in ("Limit: below 100", "Period: 2026-12-23", "region: R0: 42", "Check the import.",
                 f"<{LINK.replace('&', '&amp;')}|Open the report>", "&amp;region=R0|open>"):
        assert part in text


def test_teams(posts):
    channels(type="teams", webhook=HOOK).deliver("c", message(alert="[click](https://evil.example)"))
    ((_, payload, _, _),) = posts
    (attachment,) = payload["attachments"]
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    card = attachment["content"]
    assert {x["type"] for x in card["body"]} == {"RichTextBlock"}  # never a TextBlock, which reads Markdown
    text = json.dumps(card["body"])
    for part in ("Limit: below 100", "region: R1: 42", "Check the import.", "&region=R1"):
        assert part in text
    assert card["actions"] == [{"type": "Action.OpenUrl", "title": "Open the report", "url": LINK}]


@pytest.mark.parametrize("kind", ["slack", "teams"])
def test_failed_check_goes_to_the_operations_channel(posts, kind):
    found = Channels({"ops": {"type": kind, "webhook": HOOK}}, operations="ops")
    assert found.problems() == []
    found.deliver(found.operations, failure())
    body = json.dumps(posts[0][1])
    assert "Check failed: Orders too low" in body and "Error: database " in body


@pytest.mark.parametrize(("kind", "limit"), [("slack", slack.MAX_CHARS), ("teams", teams.MAX_BYTES)])
def test_many_groups_make_one_message_under_the_limit(posts, kind, limit):
    ended = Line("end", "region: gone", "200", "2026-12-20T06:00:00")
    many = message(n=2000, note="é" * 5000)
    many = Message(**{**many.__dict__, "lines": (*many.lines, ended)})
    channels(type=kind, webhook=HOOK).deliver("c", many)
    ((_, payload, size, _),) = posts
    body = json.dumps(payload, ensure_ascii=False)
    assert (size if kind == "teams" else len(payload["text"])) <= limit
    assert "more not listed here" in body and "Open the report" in body
    assert "2000 started, 1 ended" in body  # the count stays whole


@pytest.mark.parametrize(("error", "reason"), [
    (urllib.error.HTTPError(HOOK, 404, "Not Found", {}, io.BytesIO(b"no_service")), "answered 404: no_service"),
    (urllib.error.URLError("no route"), "could not be reached: no route"),
    (TimeoutError(), "did not answer"),
    (ValueError("bad path /services/T000/B000/s3cret"), r"request failed \(ValueError\)"),
])
def test_failed_post_names_no_secret(monkeypatch, error, reason):
    def open_(request, timeout):
        raise error

    monkeypatch.setattr(_common._OPENER, "open", open_)
    with pytest.raises(DeliveryError, match=reason) as e:
        channels(type="slack", webhook=HOOK).deliver("c", message())
    assert "s3cret" not in str(e.value)


def test_redirect_is_not_followed():
    assert _common._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://example.com") is None
