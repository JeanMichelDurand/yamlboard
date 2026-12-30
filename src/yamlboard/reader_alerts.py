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
from yamlboard.schema import ALERT_PERIODS, Alert, Report
from yamlboard.store import Person

MAX_ALERTS = 20  # a person's: each is one or two queries at each check
PERIODS = tuple(p for p in ALERT_PERIODS if p != "last_7_days")  # a new period every day, so an email every day
REMINDERS = {None: "No reminder", "1d": "Every day", "7d": "Every week"}


CHANGED = "changed"  # the report no longer allows it
GONE = "gone"  # the report is gone, or is not one they may see: nothing more is said of it
UNREAD = "unread"  # its figures could not be read: a database that is down
ABSENT = "absent"  # its person's rights are not known, or they cannot be written to
PASSED = "passed"  # another account signed in with their address after them: nothing goes to it until they sign in again
LASTING = (CHANGED, GONE)  # it will not pass by itself: its person is written to, once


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
        return f"Not checked since {at.day} {at:%b %Y}: {self.why}"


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
    raw = json.loads(doc)
    filters = []
    for entry in raw.pop("filters", []):
        found, lost = settings.checked_filters(report, [entry])
        if lost:
            name = entry.get("field") if isinstance(entry, dict) else None
            title = report.field_map[name].title if name in report.field_map else name
            raise NotAllowed(f"the report does not allow its filter on {title}")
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
            out[rg.start], out[rg.end] = times.period_bounds(name, settings.day_range(report, rg))
    return out


def measured(alert: Alert, report: Report) -> str:
    return charts.measure_label(report, q.Measure(alert.measure.field, alert.measure.aggregation))


def described(alert: Alert, report: Report) -> str:
    """The number an alert watches, and its limit: ``Sum of amount below 100, last week``."""
    period = f", {alert.period.replace('_', ' ')}" if alert.period else ""
    by = f", by {report.field_map[alert.by].title}" if alert.by in report.field_map else ""
    return f"{measured(alert, report)} {alerts.limit_text(alert)}{period}{by}"


# --- the message -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class AlertMail(Message):
    """To the person who set the alert: the values, and the report with their own rights."""

    filters: tuple[str, ...] = ()
    what: str = "Value"  # the number watched

    def text(self) -> str:
        facts = [f"{label}: {value}" for label, value in (
            ("Report", self.title), ("Limit", self.limit), ("Period", self.period), ("Filters", " · ".join(self.filters)))
            if value]
        lines = [f"- {x.group or self.what}: {x.value}{' (still on)' if x.event == 'reminder' else ''}"
                 for x in self.lines]
        out = ["\n".join(facts), "\n".join(lines)]
        if self.link:
            out.append(f"Open the report: {self.link}")
        out.append('You set this alert on the board. To delete it, open the report there, then "Alert me".')
        return "\n\n".join(out)


@dataclass(frozen=True)
class StoppedMail(Message):
    """To the person whose alert is not checked any more, and why (``note``). It names the alert only: they may not see
    the report any more. ``link``: the board."""

    def text(self) -> str:
        out = [f"The alert you set on the board is not checked any more: {self.note}.",
               "You will get no email from it, whatever its number is, unless that changes.",
               'To delete it, or to set another, open a report on the board, then "Alert me".']
        return "\n\n".join(out + ([self.link] if self.link else []))


def filter_texts(report: Report, filters: Sequence[q.Filter]) -> tuple[str, ...]:
    return tuple(dashboards.filter_text(f, report) for f in filters)
