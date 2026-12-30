"""Dashboards sent by email (docs/design/send-dashboards.md): what a person asks for, when it is due, and whose rights a
message is computed with. The board writes a ``Mailing`` in the storage; ``yamlboard send`` (``send_cmd``) sends it.

Pure: no Streamlit, no SQLAlchemy.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Protocol

from yamlboard import access, times
from yamlboard.i18n import known, mark, tr
from yamlboard.store import SHARERS, Person, Refused

MAX_MAILINGS = 20  # a person's: a runaway's limit, not a use's
MAX_TO = 50  # the people of one mailing; `max_people` of the channel limits a whole run
SIGN_IN_DAYS = 30  # as long as the board's sign-in cookie: a right taken at the provider ends as late. `sign_in_days` lowers it
GIVE_UP = timedelta(hours=24)  # a message that cannot be delivered is tried at each run until then, from the first attempt
FILE = "file:"  # before the path of a dashboard that is a file of the reports' folder; else a stored one's id


CHANNEL = "channel:"  # before the name of a Slack or Teams channel, among the addresses of a mailing


class Every(str, Enum):
    ONCE = "once"
    DAY = "day"
    WEEKDAY = "weekday"
    WEEK = "week"
    MONTH = "month"


DAYS = (mark("Monday"), mark("Tuesday"), mark("Wednesday"), mark("Thursday"), mark("Friday"), mark("Saturday"), mark("Sunday"))


@dataclass(frozen=True)
class When:
    """``hour`` on the clock of ``zone``, None for UTC: the board's when it was asked for. It is kept with it, so that a board
    that takes a time zone later moves nobody's message. ``day``: 0 (Monday) to 6 for a week, 1 to 28 for a month, which every
    month has."""

    every: Every = Every.ONCE
    hour: int = 0
    day: int = 0
    zone: str | None = None

    def __post_init__(self) -> None:
        days = {Every.WEEK: range(7), Every.MONTH: range(1, 29)}.get(self.every, range(1))
        if self.hour not in range(24) or self.day not in days:
            raise Refused(tr("This is not a time to send at."))

    def text(self) -> str:
        at = {"time": f"{self.hour:02d}:00", "zone": times.place(self.zone)}
        return {Every.ONCE: tr("once"), Every.DAY: tr("every day at {time} {zone}", **at),
                Every.WEEKDAY: tr("Monday to Friday at {time} {zone}", **at),
                Every.WEEK: tr("every {day} at {time} {zone}", day=known(DAYS[self.day % 7]), **at),
                Every.MONTH: tr("on day 1 of each month at {time} {zone}", **at) if self.day == 1 else
                tr("on day {day} of each month at {time} {zone}", day=self.day, **at)}[self.every]

    def next(self, after: datetime) -> datetime | None:
        """The first time later than ``after``, both naive UTC; None: it was for once. Once a day of the zone's clock: at the
        first of two in the hour that comes twice, and as the clock jumps when it skips that hour."""
        if self.every is Every.ONCE:
            return None
        there = times.wall(after, self.zone).replace(hour=self.hour, minute=0, second=0, microsecond=0)
        while (at := times.utc(there, self.zone)) <= after or not self._on(there):
            there += timedelta(days=1)
        return at

    def _on(self, at: datetime) -> bool:
        return {Every.WEEKDAY: at.weekday() < 5, Every.WEEK: at.weekday() == self.day,
                Every.MONTH: at.day == self.day}.get(self.every, True)


@dataclass(frozen=True)
class Mailing:
    """``to`` and ``done``: addresses in lower case, and CHANNEL and a name. ``due``: when it is next to be sent. ``done``: who is dealt with already for this
    time, when a run could not write to everyone."""

    id: str
    owner: Person
    dashboard: str  # a stored one's id, or FILE and a path
    name: str  # the dashboard's, when it was asked for
    to: tuple[str, ...]
    when: When
    due: datetime
    done: tuple[str, ...] = ()
    tried: datetime | None = None  # the first attempt for this time: GIVE_UP counts from it, not from ``due``
    last_tried: datetime | None = None  # the last one, whatever the time it was for: who was tried the longest ago goes first

    @property
    def file(self) -> str | None:
        return self.dashboard.removeprefix(FILE) if self.dashboard.startswith(FILE) else None


@dataclass(frozen=True)
class Known:
    """Someone who signed in to the board: what ``access.yml`` can match of them, as their last sign-in gave it."""

    person: Person
    reader: access.Reader
    signed_in: datetime


class Mailings(Protocol):
    """What keeps the mailings, beside a ``store.Store``. Every method may raise ``StoreError``."""

    def signed_in(self, who: Person, reader: access.Reader, at: datetime) -> None:
        """Note ``who``'s last sign-in."""

    def sent_by(self, who: Person) -> list[Mailing]: ...

    def sent_to(self, who: Person) -> list[Mailing]:
        """Those of others that write to ``who``'s email."""

    def ask(self, who: Person, dashboard: str, name: str, to: Iterable[str], when: When) -> Mailing: ...

    def stop(self, who: Person, id: str) -> None:
        """Delete ``who``'s own; take their address out of someone else's."""


# --- a sign-in as it is kept ------------------------------------------------------------------------------------

def signed_in_at(claims: Mapping[str, Any]) -> datetime | None:
    """When the ID token was issued; None when it does not say, and nothing is then sent on its rights."""
    at = claims.get("iat")
    if isinstance(at, bool) or not isinstance(at, int | float):
        return None
    try:
        return datetime.fromtimestamp(at, timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None


def dump_reader(reader: access.Reader) -> str:
    return json.dumps({"email": reader.email, "domain": reader.domain, "tenant": reader.tenant,
                       "groups": sorted(reader.groups), "roles": sorted(reader.roles)})


def load_reader(text: str) -> access.Reader:
    return access.Reader.model_validate_json(text)


# --- who may be written to, and with what rights -----------------------------------------------------------------

@dataclass(frozen=True)
class Rights:
    """What one person may see, as the board's ``gate`` finds it."""

    known: Known
    person: Person  # with the profile that access.yml gives them now
    held: frozenset[str]
    values: dict[str, tuple[Any, ...]]


PASSED_ON = "another account signed in with their address after them"


def rights(rules: access.Access, known: Known | None, now: datetime, days: int = SIGN_IN_DAYS) -> Rights | str:
    """The person's rights under ``rules``, or why nothing can be computed for them: a sign-in older than ``days``, say.
    Their roles, and the sign-in name of Entra ID as their email, were kept because ``tenants`` listed their tenant then:
    it must still."""
    if known is None:
        return "has not signed in to the board since this was set up"
    if now - known.signed_in > timedelta(days=days):
        return f"has not signed in for {days} day{'s' if days > 1 else ''}"
    if why := rules.refusal(known.reader):
        return f"may not open the board: {why}"
    if known.reader.tenant and known.reader.tenant.lower() not in rules.tenants:
        return "may not open the board: their organisation is not in `tenants`"
    p = known.person
    person = Person(p.issuer, p.subject, p.email, p.name, rules.profile_of(known.reader))
    return Rights(known, person, rules.rights_of(known.reader), rules.reader_values(known.reader))


def may_send(who: Person, to: Iterable[str], shared: bool) -> str | None:
    """Why ``who`` may not send a dashboard to ``to``; None: they may. ``shared``: everyone who may open the board can
    open it. To oneself, anyone may."""
    others = {t.lower() for t in to} - {(who.email or "").lower()}
    if not others:
        return None
    if who.profile not in SHARERS:
        return tr("Your profile ({profile}) lets you send a dashboard to yourself only.", profile=who.profile.value)
    if not shared:
        return tr("Only you can open this dashboard: share it before you send it to others.")
    return None


def checked(who: Person, name: str, to: Iterable[str]) -> tuple[str, ...]:
    """The addresses, each once, in lower case. That each is one the operator allows is ``channels.People.allowed``'s."""
    found = tuple(dict.fromkeys(t if t.startswith(CHANNEL) else t.lower() for t in map(str.strip, to) if t))
    if not found:
        raise Refused(tr("Say who it goes to."))
    if not who.email and not all(t.startswith(CHANNEL) for t in found):
        raise Refused(tr("Your sign-in vouches for no email address: nothing can be sent for you."))
    if len(found) > MAX_TO:
        raise Refused(tr("{n} addresses: {most} at most.", n=len(found), most=MAX_TO))
    return found


def clock() -> datetime:
    """Now, naive UTC. Not ``times.now``: a board whose day is set (``--today``) still sends on the real one."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def first(when: When) -> datetime:
    now = clock()
    return when.next(now) or now
