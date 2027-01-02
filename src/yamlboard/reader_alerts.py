"""Alerts that a reader sets on the board, for themselves (docs/design/reader-alerts.md): what is kept of one, and the
message it sends. The report's rules and the judging are ``alerts``'; whose rights they are checked with, ``mailings``'.

Pure: no Streamlit, no SQLAlchemy.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from yamlboard import alerts, charts, dashboards, settings, times
from yamlboard import query as q
from yamlboard.channels import Message
from yamlboard.i18n import known, mark, tr
from yamlboard.schema import ALERT_PERIODS, Alert, Report
from yamlboard.store import Person

MAX_ALERTS = 20  # a person's: each is one or two queries at each check
PERIODS = tuple(p for p in ALERT_PERIODS if p != "last_7_days")  # a new period every day, so an email every day
REMINDERS = {None: mark("No reminder"), "1d": mark("Every day"), "7d": mark("Every week")}
_PERIODS = {"last_hour": mark("last hour"), "last_day": mark("last day"), "last_week": mark("last week"),
            "last_month": mark("last month")}


CHANGED = "changed"  # the report no longer allows it
GONE = "gone"  # the report is gone, or is not one they may see: nothing more is said of it
UNREAD = "unread"  # its figures could not be read: a database that is down
ABSENT = "absent"  # its person's rights are not known, or they cannot be written to
LASTING = (CHANGED, GONE)  # it will not pass by itself: its person is written to, once


# Why an alert is not checked: kept in English in the storage, shown in the reader's language (``told_again``).
NO_SIGN_IN = mark("your rights were not known. Sign in to the board at least every {days} days")
OTHER_ACCOUNT = mark("another account signed in with your address since. Sign in again with this one")
NO_ADDRESS = mark("this board cannot write to your address")
NO_REPORT = mark("its report could not be read")
NO_LONGER_SEEN = mark("its report is gone, or is not one you may see")
NOT_ALLOWED = mark("the report does not allow what it watches")
NOT_FILTERED = mark("the report does not allow its filter on {field}")
NO_FIGURES = mark("its figures could not be read")
_WHYS = (NO_SIGN_IN, OTHER_ACCOUNT, NO_ADDRESS, NO_REPORT, NO_LONGER_SEEN, NOT_ALLOWED, NOT_FILTERED, NO_FIGURES)


def told_again(why: str) -> str:
    """A reason kept in English, in the reader's language."""
    for text in _WHYS:
        head, _, rest = text.partition("{")
        name, _, tail = rest.partition("}")
        if why == text:
            return known(text)
        if name and why.startswith(head) and why.endswith(tail):
            return known(text).replace(f"{{{name}}}", why[len(head):len(why) - len(tail)])
    return why


def period_name(period: str) -> str:
    """``last week``."""
    return known(_PERIODS[period]) if period in _PERIODS else period.replace("_", " ")


@dataclass(frozen=True)
class Unchecked:
    """Why an alert is not checked: ``why`` is for its person, and holds no value of a filter. ``since``: ISO-8601 UTC.
    ``mailed``: they were written to; ``operations``: so was the channel of that name."""

    kind: str
    why: str
    since: str
    mailed: bool = False
    operations: bool = False

    def dump(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    def text(self) -> str:
        at = times.parse_timestamp(self.since)
        return tr("Not checked since {day}: {why}", day=f"{at.day} {at:%b %Y}", why=told_again(self.why))


class NotAllowed(ValueError):
    """The report allows no filter on a field that the alert has one on. Its text is for the person, without values."""


@dataclass(frozen=True)
class Kept:
    """One alert as the storage has it. ``told``: what its person was last told, by group, as the state file of
    ``yamlboard alert`` keeps it. ``version``: one more each time ``told`` changes."""

    id: str
    owner: Person
    report: str
    name: str
    doc: str
    told: dict[str, dict[str, Any]] = field(default_factory=dict)
    version: int = 1
    unchecked: Unchecked | None = None  # None: it was checked the last time


class ReaderAlerts(Protocol):
    """What keeps them, beside a ``store.Store``. Every method may raise ``StoreError``."""

    def mine(self, who: Person) -> list[Kept]: ...

    def add(self, who: Person, report: str, name: str, doc: str) -> Kept: ...

    def remove(self, who: Person, id: str) -> None: ...


# --- the document ----------------------------------------------------------------------------------------------

def dump(alert: Alert, filters: Sequence[q.Filter]) -> str:
    own = alert.model_dump(mode="json", exclude_defaults=True, exclude={"notify", "send_to", "max_reminders", "message"})
    return json.dumps(own | ({"filters": settings.filter_entries(list(filters))} if filters else {}), default=str)


def load(report: Report, doc: str, values: Mapping[str, tuple[Any, ...]] | None) -> tuple[Alert, alerts.Asker]:
    """The alert, and what it is checked with for a person whose reader values are ``values``. ``ValueError`` when the
    report no longer allows it: a filter that is gone would make it watch more than was asked."""
    if report.on_request:
        raise ValueError(tr("this report runs when someone asks for it, and an alert would run it each time it is checked"))
    raw = json.loads(doc)
    filters = []
    for entry in raw.pop("filters", []):
        found, lost = settings.checked_filters(report, [entry])
        if lost:
            name = entry.get("field") if isinstance(entry, dict) else None
            title = report.field_map[name].title if name in report.field_map else name
            raise NotAllowed(NOT_FILTERED.replace("{field}", str(title)))
        filters += found
    alert = Alert.model_validate({**raw, "notify": ["you"]})
    asker = alerts.Asker(values, tuple(filters), _opening(report))
    if why := alerts.problem(report, alert, asker):
        raise ValueError(why)
    return alert, asker


def _opening(report: Report) -> dict[str, Any]:
    """The dates the report opens on, ending now: what an alert without a period of its own looks at."""
    out: dict[str, Any] = {}
    for rg in report.ranges:
        name = settings.default_period(report, rg, settings.periods(report, rg))
        if name != settings.CUSTOM:
            out[rg.start], out[rg.end] = settings.period_ends(report, rg, name)
    return out


def measured(alert: Alert, report: Report) -> str:
    return charts.measure_label(report, q.Measure(alert.measure.field, alert.measure.aggregation))


def described(alert: Alert, report: Report) -> str:
    """The number an alert watches, and its limit: ``Sum of amount below 100, last week``."""
    period = f", {period_name(alert.period)}" if alert.period else ""
    by = ", " + tr("by {field}", field=report.field_map[alert.by].title) if alert.by in report.field_map else ""
    return f"{measured(alert, report)} {alerts.limit_text(alert)}{period}{by}"


# --- the message -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class AlertMail(Message):
    """To the person who set the alert: the values, and the report with their own rights."""

    filters: tuple[str, ...] = ()
    what: str = "Value"  # the number watched

    def text(self) -> str:
        facts = [f"{label}: {value}" for label, value in (
            (tr("Report"), self.title), (tr("Limit"), self.limit), (tr("Period"), self.period), (tr("Filters"), " · ".join(self.filters)))
            if value]
        lines = [f"- {x.group or self.what}: {x.value}{' ' + tr('(still on)') if x.event == 'reminder' else ''}"
                 for x in self.lines]
        out = ["\n".join(facts), "\n".join(lines)]
        if self.link:
            out.append(tr("Open the report: {link}", link=self.link))
        out.append(tr('You set this alert on the board. To delete it, open the report there, then "Alert me".'))
        return "\n\n".join(out)


@dataclass(frozen=True)
class StoppedMail(Message):
    """To the person whose alert is not checked any more, and why (``note``). It names the alert only: they may not see
    the report any more. ``link``: the board."""

    def text(self) -> str:
        out = [tr("The alert you set on the board is not checked any more: {why}.", why=told_again(self.note)),
               tr("You will get no email from it, whatever its number is, unless that changes."),
               tr('To delete it, or to set another, open a report on the board, then "Alert me".')]
        return "\n\n".join(out + ([self.link] if self.link else []))


def filter_texts(report: Report, filters: Sequence[q.Filter]) -> tuple[str, ...]:
    return tuple(dashboards.filter_text(f, report) for f in filters)
