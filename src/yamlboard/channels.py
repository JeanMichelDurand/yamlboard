"""Where alerts go: the channels of ``channels.yml``, and the interface a sender implements
(``docs/design/alerts-delivery.md``). Server-only: lite has no ``alert`` command.

A sender is a ``Channel`` subclass registered under its ``type``, in a module of ``yamlboard.senders``::

    @register("email")
    class Email(Channel):
        to: list[str]
        password: str = ""

        def send(self, message: Message) -> None: ...
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, quote_plus, unquote, unquote_plus, urlsplit

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError
from pydantic import Field as F

from yamlboard import yaml_text
from yamlboard.engine import _ENV, expand_env
from yamlboard.theme import File

_KEYS = ("operations", "url", "people", "dashboards", "channels")


CHATS = ("slack", "teams")  # the types that post to many people at once


class ChannelError(ValueError):
    """``channels.yml``, or one of its channels, is not usable."""


class DeliveryError(RuntimeError):
    """A message did not reach its channel. Its text holds no secret."""


class AddressRefused(DeliveryError):
    """The server refused this one address, or this one message: the others may still be written to."""


# One plain address: no display name, no list, no quoted part, ASCII as SMTP servers without SMTPUTF8 need. Nor what
# leads to another domain than the one after the @: `=?…?=`, which a header reads as other text (RFC 2047), and `%`
# and `!`, which a mail server may read as a route (Postfix's allow_percent_hack and swap_bangpath, on by default).
_LOCAL = r"(?!.*=\?)[A-Za-z0-9#$&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9#$&'*+/=?^_`{|}~-]+)*"
_DOMAIN = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+"


def address(value: Any) -> str:
    """``value`` as one email address; ValueError when it is not one."""
    text = str(value).strip()  # a CHAR column pads its values
    if len(text) > 254 or not re.fullmatch(f"{_LOCAL}@{_DOMAIN}", text):
        raise ValueError("not one plain email address")
    return text


def _domain(value: str) -> str:
    if not re.fullmatch(_DOMAIN, value):
        raise ValueError("a domain is written example.com, here and not in the environment")
    return value.lower()


Domain = Annotated[str, AfterValidator(_domain)]


class People(BaseModel):
    """The keys of a channel that writes to the people an alert names (``send_to``). They hold no ``${VAR}``: who may
    be written to is read in the file."""

    model_config = ConfigDict(frozen=True)

    domains: list[Domain] = F(min_length=1)
    max_people: int = F(100, ge=1, strict=True)
    sign_in_days: int = F(30, ge=1, le=30, strict=True)  # how old a sign-in may be to compute rights with: the board's own lasts 30

    def allowed(self, value: Any) -> str:
        """``value`` as an address of ``domains``; ValueError otherwise."""
        found = address(value)
        if found.rpartition("@")[2].lower() not in self.domains:
            raise ValueError("its domain is not in the channel's `domains`")
        return found


@dataclass(frozen=True)
class Line:
    """What changed for one group of an alert, or for the whole alert (``group`` None)."""

    event: str  # "start", "reminder" or "end"
    group: str | None  # "region: North"
    value: str  # as text, such as "42" or "no data"; "" for a failed check
    since: str  # when the channel was first told, ISO-8601 UTC
    link: str | None = None  # the report filtered to this group; None without `url` in channels.yml


@dataclass(frozen=True)
class Message:
    """One alert's changes for one channel. A sender may format the parts, or send ``subject()`` and ``text()``."""

    kind: str  # "alert", or "failure": the check itself failed
    report: str  # the report's id, or its file when it did not load
    title: str  # the report's title
    alert: str  # the alert's name; "" when the report did not load
    lines: tuple[Line, ...]
    limit: str = ""  # "below 100"
    period: str = ""  # "2026-12-23", "2026-12-14 to 2026-12-20"; "" for the whole result
    note: str = ""  # the author's `message`
    link: str | None = None  # the report with the alert's period
    error: str = ""  # a failed check's reason
    to: str = ""  # the person written to, for an alert with `send_to`; "" for a channel's own recipients
    test_for: str = ""  # in a test, the person `to` stands for

    def html(self) -> str | None:
        """The message as an HTML email shows it beside ``text()``; None: its text is all there is."""
        return None

    def images(self) -> Mapping[str, File]:
        """The images ``html()`` shows, by name: ``cid:<name>@yamlboard`` is its address there."""
        return {}

    def subject(self) -> str:
        name = self.alert or self.title
        if self.to:
            return f"[test for {self.test_for}] {name}" if self.test_for else name
        if self.kind == "failure":
            word = {"start": "failed", "reminder": "still fails", "end": "works again"}[self.lines[0].event]
            return f"[yamlboard] Check {word}: {name}"
        counts = [(sum(x.event == e for x in self.lines), word)
                  for e, word in (("start", "started"), ("reminder", "still on"), ("end", "ended"))]
        return f"[yamlboard] {name}: " + ", ".join(f"{n} {word}" for n, word in counts if n)

    def text(self) -> str:
        """The whole message as plain text."""
        if self.to:
            return self._personal()
        out = [f"{self.alert} (report {self.title})" if self.alert else f"Report {self.title}"]
        out += [f"{label}: {value}" for label, value in
                (("Limit", self.limit), ("Period", self.period), ("Error", self.error)) if value]
        if self.kind == "alert":
            for x in self.lines:
                what = {"start": "started", "reminder": "still on", "end": "ended"}[x.event]
                line = f"- {what}: {x.group + ': ' if x.group else ''}{x.value} (since {x.since})"
                out.append(line + (f"\n  {x.link}" if x.link and x.group else ""))
        if self.note:
            out.append(self.note)
        if self.link:
            out.append(f"Open the report: {self.link}")
        return "\n".join(out)

    def _personal(self) -> str:
        """What one person reads: the author's words first, and no link, as the board may show everybody's rows."""
        facts = [f"Period: {self.period}"] if self.period else []
        facts += [f"{x.group + ': ' if x.group else ''}{x.value} ({self.limit})" for x in self.lines]
        return "\n\n".join(x for x in (self.note, "\n".join(facts), f"Sent by yamlboard, report {self.title}") if x)


class Channel(BaseModel):
    """A sender's settings, the keys of its entry besides ``type``, and how it sends."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    @classmethod
    def key_problems(cls, keys: set[str]) -> list[str]:
        """What is wrong with the keys given together, whatever their values."""
        return []

    def send(self, message: Message) -> None:
        """Deliver ``message``; raise on any failure. Set a timeout on every network call and do not retry: the
        next check sends again. Log nothing that holds a setting."""
        raise NotImplementedError


TYPES: dict[str, type[Channel]] = {}


def register(name: str) -> Callable[[type[Channel]], type[Channel]]:
    def add(cls: type[Channel]) -> type[Channel]:
        TYPES[name] = cls
        return cls

    return add


@dataclass(frozen=True)
class Channels:
    """``channels.yml``. Values keep their ``${VAR}`` until a message is sent."""

    entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    operations: str | None = None  # the channel told when a check fails
    url: str | None = None  # the board's address, for links
    send_with: str | None = None  # `people`: the channel that sends dashboards to the people of the board (`yamlboard send`)
    posts: tuple[str, ...] = ()  # `dashboards`: the Slack and Teams channels a shared dashboard's link may be posted to

    def problems(self) -> list[str]:
        """What ``validate`` refuses, read without the environment's secrets."""
        import yamlboard.senders  # noqa: F401 — registers the types

        out = []
        for name, entry in self.entries.items():
            cls = TYPES.get(str(entry.get("type")))
            if cls is None:
                out.append(f"channel {name!r}: unknown type {entry.get('type')!r} "
                           f"(known: {', '.join(sorted(TYPES)) or 'none'})")
                continue
            settings = {k: v for k, v in entry.items() if k != "type"}
            unknown = sorted(set(settings) - set(cls.model_fields))
            missing = sorted(k for k, f in cls.model_fields.items() if f.is_required() and k not in settings)
            out += [f"channel {name!r}: unknown key {yaml_text.key(k)!r}" for k in unknown]
            out += [f"channel {name!r}: {k!r} is missing" for k in missing]
            pairs = [] if unknown or missing else cls.key_problems(set(settings))
            out += [f"channel {name!r}: {p}" for p in pairs]
            if "domains" in settings and not unknown:
                try:
                    self.people(name)
                except ValidationError as e:
                    out.append(f"channel {name!r}: {_details(e)}")
                    continue
            if not unknown and not missing and not pairs and not _ENV.search(str(settings)):
                try:
                    cls.model_validate(settings)
                except ValidationError as e:
                    out.append(f"channel {name!r}: {_details(e)}")
        if self.operations is not None and self.operations not in self.entries:
            out.append(f"operations: unknown channel {self.operations!r}")
        elif self.operations is not None and "domains" in self.entries[self.operations]:
            out.append(f"operations: channel {self.operations!r} has `domains`: it writes only to the people of an alert")
        if self.send_with is not None and "domains" not in self.entries.get(self.send_with, {}):
            out.append(f"people: {self.send_with!r} is not an email channel with `domains`")
        out += [f"dashboards: {name!r} is not a slack or teams channel" for name in self.posts
                if self.entries.get(name, {}).get("type") not in CHATS]
        if self.posts and not self.url:
            out.append("dashboards: `url`, the board's address, is missing: what is posted is a link")
        return out

    def people(self, name: str) -> People | None:
        """Who channel ``name`` may write to; None when it has recipients of its own."""
        entry = self.entries.get(name, {})
        if "domains" not in entry:
            return None
        return People.model_validate({k: entry[k] for k in People.model_fields if k in entry})

    def sends_dashboards(self) -> People | None:
        """Who a dashboard may be sent to; None: this board sends none."""
        return None if self.send_with is None else self.people(self.send_with)

    def posts_to(self) -> tuple[str, ...]:
        """The channels a dashboard may be posted to; none when a link to it cannot be made."""
        return tuple(n for n in self.posts if self.entries.get(n, {}).get("type") in CHATS) if self.url else ()

    def deliver(self, name: str, message: Message) -> None:
        """Send ``message`` to channel ``name``, its ``${VAR}`` replaced from the environment; DeliveryError if it
        could not be, with those values taken out of the reason."""
        import yamlboard.senders  # noqa: F401 — registers the types

        secrets: dict[str, str] = {}
        try:
            entry = dict(self.entries[name])
            cls = TYPES[str(entry.pop("type", None))]
        except KeyError as e:
            raise DeliveryError(f"channel {name!r}: unknown channel or type {e}") from None
        try:
            cls.model_validate(_expanded(entry, secrets)).send(message)
        except Exception as e:  # noqa: BLE001 — whatever a sender raises is a failed delivery
            reason = _details(e) if isinstance(e, ValidationError) else f"{type(e).__name__}: {e}"
            for value in sorted(secrets, key=len, reverse=True):
                reason = reason.replace(value, f"${{{secrets[value]}}}")
            kind = AddressRefused if isinstance(e, AddressRefused) else DeliveryError
            raise kind(f"channel {name!r}: {reason}") from None


def _details(e: ValidationError) -> str:
    """Pydantic's reasons without the values it was given, which may be secrets."""
    return "; ".join(f"{yaml_text.where(err['loc'])}: {err['msg'].removeprefix('Value error, ')}" for err in e.errors())


def _expanded(value: Any, secrets: dict[str, str]) -> Any:
    """``value`` with every ``${VAR}`` of its texts replaced, each replacement noted in ``secrets``."""
    if isinstance(value, dict):
        return {k: _expanded(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_expanded(v, secrets) for v in value]
    if not isinstance(value, str):
        return value
    values: dict[str, str] = {}
    out = expand_env(value, values)  # raises, naming the variable or the file, when one has no value
    for var, given in values.items():
        for form in _forms(given):
            secrets[form] = var
    return out


def _forms(secret: str) -> set[str]:
    """``secret`` as an error may quote it: whole, URL-encoded or decoded, and, when it is a URL, the parts an HTTP
    library names alone (a webhook's token is its path)."""
    found = {secret}
    try:
        url = urlsplit(secret)
    except ValueError:  # not a URL after all
        url = None
    if url and url.scheme and url.netloc:
        found |= {url.path, url.query, url.password or "", f"{url.path}?{url.query}" if url.query else ""}
        found |= set(url.path.split("/")[-1:])  # the last segment alone: the token of most webhooks
    found |= {form(v) for v in found for form in (unquote, unquote_plus, quote_plus, lambda x: quote(x, safe=""))}
    return found - {"", "/"}


def load(path: str | Path) -> Channels:
    """The channels of a file; none when there is no file."""
    path = Path(path)
    if not path.exists():
        return Channels()
    try:
        data = yaml_text.load(path.read_text(encoding="utf-8")) or {}
    except UnicodeDecodeError as e:
        raise ChannelError(f"{path}: cannot be read: {yaml_text.unread(e)}") from None
    except yaml.YAMLError as e:
        raise ChannelError(f"{path}: invalid YAML: {e}") from e
    entries = data.get("channels", {}) if isinstance(data, dict) else None
    posts = (data.get("dashboards") or []) if isinstance(data, dict) else []
    if (not isinstance(entries, dict) or set(data) - set(_KEYS)
            or not all(isinstance(v, dict) for v in entries.values())):
        raise ChannelError(f"{path}: expected the keys {', '.join(_KEYS)}, each of `channels` a mapping with a `type`")
    if not isinstance(posts, list):
        raise ChannelError(f"{path}: `dashboards` is a list of channels")
    return Channels({str(k): v for k, v in entries.items()}, data.get("operations"), data.get("url"),
                    data.get("people"), tuple(map(str, posts)))

