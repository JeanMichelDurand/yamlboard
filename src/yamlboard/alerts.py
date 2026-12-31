"""``yamlboard alert``: run each report's ``alerts``, and tell their channels what started, lasts or ended.
Server-only. The queries are the reader's own (``query.aggregate``), so an alert checks nothing a reader could not.

The state file keeps what each channel was last told, per alert and group. It changes only once a message is
delivered, so a failed delivery is sent again at the next check.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pandas as pd

from yamlboard import query as q
from yamlboard import settings, times, url_state
from yamlboard.channels import AddressRefused, Channels, DeliveryError, Line, Message, People, address
from yamlboard.dialects import DIALECTS
from yamlboard.engine import Workspace, columns_for, dialect_of, error_text, redact, run
from yamlboard.i18n import tr
from yamlboard.said import Said
from yamlboard.schema import Aggregation, Alert, FieldType, Report
from yamlboard.sources import engine_at

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

STATE_FILE = "alerts-state.json"
CHECK_FAILED, DELIVERY_FAILED, BOTH_FAILED = 1, 3, 4  # exit codes; 2 is a wrong command line
# Over no row, these are 0; the average, minimum, maximum, median and percentiles of nothing have no value.
_ZERO_OVER_NOTHING = (Aggregation.COUNT, Aggregation.COUNT_DISTINCT, Aggregation.SUM)
MAX_REMINDERS = 3  # to a person, in a period: chosen, not measured
# A scheduler starts a run a few minutes early or late: without this, a daily reminder skips the day a run starts a
# minute earlier than the day before. Chosen, not measured.
_EARLY = timedelta(minutes=5)
_FAILURES_IN_A_ROW = 3  # then a channel's other people wait for the next check: a server that is down takes 30 s each


@dataclass(frozen=True)
class Window:
    """A complete period, ``start`` included, ``end`` excluded: of hours, two instants (naive UTC); of days, two midnights of
    the board's clock."""

    start: datetime
    end: datetime
    hourly: bool = False
    zone: str | None = None

    @property
    def last_day(self) -> date:
        return (self.end - timedelta(days=1)).date()

    def text(self) -> str:
        if self.hourly:
            start, end = (times.wall(t, self.zone) for t in (self.start, self.end))
            return f"{start:%Y-%m-%d %H:%M} to {end:%H:%M} {times.place(self.zone)}"
        first, last = self.start.date(), self.last_day
        return str(first) if first == last else f"{first} to {last}"


def windows(period: str, first_day: int = 0, zone: str | None = None) -> tuple[Window, Window]:
    """The last complete ``period`` of ``schema.ALERT_PERIODS``, and the one before it. ``first_day``: that of the board's
    week (``Report.first_day``); ``zone``: where its days are counted (``Report.time_zone``)."""
    if period == "last_hour":
        end = times.period_start(times.now(zone), "hour", 0, zone)
        hour = timedelta(hours=1)
        return Window(end - hour, end, True, zone), Window(end - 2 * hour, end - hour, True, zone)
    today = datetime.combine(times.today(zone), datetime.min.time())
    grain, step = {"yesterday": ("day", pd.DateOffset(days=1)), "last_7_days": ("day", pd.DateOffset(days=7)),
                   "last_week": ("week", pd.DateOffset(days=7)), "last_month": ("month", pd.DateOffset(months=1)),
                   "last_quarter": ("quarter", pd.DateOffset(months=3)),
                   "last_year": ("year", pd.DateOffset(years=1))}[period]
    end = times.period_start(today, grain, first_day)
    start = (pd.Timestamp(end) - step).to_pydatetime()
    return Window(start, end), Window((pd.Timestamp(start) - step).to_pydatetime(), start)


@dataclass(frozen=True)
class Scope:
    """How one period applies to a report: parameter values, a filter on its date field, the ranges set."""

    params: dict[str, Any]
    filters: tuple[q.Filter, ...]
    ranges: tuple[str, ...]  # the start parameters of the ranges set


def scope(report: Report, alert: Alert, window: Window | None) -> Scope:
    """``window`` applied through the report's ``ranges``, else as a filter on the date field; NotAllowed when the
    report does not say which field, or does not allow it."""
    if window is None:
        return Scope(dict(alert.parameters), (), ())
    if alert.date is not None:
        field = report.field_map.get(alert.date)
        if field is None or not field.type.temporal:
            raise q.NotAllowed(f"date: {alert.date!r} is not a date or timestamp field")
        ranges = [r for r in report.ranges if r.field in (None, alert.date)]
        filtered = not any(r.field == alert.date for r in ranges)
        name = alert.date
    else:
        ranges, filtered, name = list(report.ranges), False, None
        if len(ranges) > 1:
            raise q.NotAllowed("the report has several ranges: name the date field with `date:`")
        if not ranges:
            dates = [f.name for f in report.fields if f.type.temporal and f.filterable]
            if len(dates) != 1:
                raise q.NotAllowed("`period` needs `date:`, a filterable date field: the report has "
                                   + (f"several ({', '.join(dates)})" if dates else "none"))
            filtered, name = True, dates[0]
    if window.hourly:
        types = [report.field_map[name].type] if filtered else []
        types += [report.param_map[n].type for r in ranges for n in (r.start, r.end)]
        if FieldType.DATE in types:
            raise q.NotAllowed("last_hour needs timestamps, not dates")

    def ends(of: Any) -> tuple[datetime, datetime]:
        """The window's first and last instants, as ``of`` holds its values."""
        start, end = window.start, window.end
        if window.hourly:
            return of.typed(start), of.typed(end) - timedelta(microseconds=1)
        return times.utc(start, of.zone), times.utc(end, of.zone) - timedelta(microseconds=1)

    params = dict(alert.parameters)
    for r in ranges:
        for key, i, day in ((r.start, 0, window.start.date()), (r.end, 1, window.last_day)):
            p = report.param_map[key]
            params[key] = day if p.type is FieldType.DATE else ends(p)[i]
    filters: tuple[q.Filter, ...] = ()
    if filtered:
        bounds = ends(report.field_map[name]) if window.hourly else (window.start.date(), window.last_day)
        filters = (q.Filter(name, "between", bounds),)
    return Scope(params, filters, tuple(r.start for r in ranges))


@dataclass(frozen=True)
class Asker:
    """Whose alert it is, when a reader set it on the board (``reader_alerts``): the values of their row-level security,
    their filters, and the parameters the report opens with."""

    values: Mapping[str, tuple[Any, ...]] | None = None
    filters: tuple[q.Filter, ...] = ()
    params: Mapping[str, Any] = field(default_factory=dict)

    def over(self, at: Scope) -> Scope:
        """``at`` for them. The alert's period is what says the dates of its field, not a filter of theirs on it."""
        dated = {f.field for f in at.filters}
        return Scope({**self.params, **at.params, **q.reader_params(self.values)},
                     (*(f for f in self.filters if f.field not in dated), *at.filters), at.ranges)


NO_ONE = Asker()  # an alert of a report's file


def _split(alert: Alert) -> list[str]:
    """The fields that cut an alert into groups: the person, then ``by``."""
    return [name for name in (alert.send_to, alert.by) if name]


def _statement(report: Report, alert: Alert, dialect, at: Scope, columns_map=None) -> q.Statement:
    """The measure and the row count, per value of ``by``."""
    measure = q.Measure(alert.measure.field, alert.measure.aggregation)
    measures = list(dict.fromkeys([measure, q.Measure()]))
    rows, columns = [], []
    for name in _split(alert):
        field = report.field_map.get(name)
        if field and field.type.temporal:
            raise q.NotAllowed(f"by: {name!r} is a date: `period` is what cuts the time")
        (rows if not field or field.groupable_rows else columns).append(q.Group(name))
    values = q.coerce_parameters(report, at.params)
    return q.aggregate(report, dialect, values, at.filters, rows=rows, columns=columns, measures=measures, limit=q.MAX_GROUPS + 1,
                       columns_map=columns_map)


def _personal_problem(report: Report, alert: Alert) -> str | None:
    """What an alert with ``send_to`` cannot do."""
    if alert.send_to is None:
        return "`max_reminders` goes with `send_to`" if alert.max_reminders is not None else None
    field = report.field_map.get(alert.send_to)
    if field is None or field.type is not FieldType.STRING:
        return f"send_to: {alert.send_to!r} is not a text field"
    if alert.by == alert.send_to:
        return "`by` splits a person's rows: it is another field than `send_to`"
    if alert.when.no_data:
        return "`send_to` cannot find a person with no row: list the people in the SQL and count, or sum, what they have"
    if alert.period == "last_7_days":
        return "with `send_to`, last_7_days is a new period every day, and an email: use last_week"
    if alert.max_reminders is not None and alert.remind is None:
        return "`max_reminders` needs `remind`"
    return None


def channel_problems(alert: Alert, channels: Channels) -> list[str]:
    """What the alert's channels cannot do for it; a channel that does not exist is another check's."""
    out = []
    for name in alert.notify:
        personal = "domains" in channels.entries.get(name, {})
        if name in channels.entries and personal != (alert.send_to is not None):
            out.append(f"alert {alert.name!r}: channel {name!r} "
                       + ("writes to the people of a `send_to`, which is missing" if personal
                          else "has no `domains`: `send_to` needs an email channel that has"))
    return out


def problems(report: Report) -> list[str]:
    """What ``validate`` refuses in a report's alerts: what the report does not allow a reader."""
    if report.alerts and report.reader_values:
        return [Said("alerts: the report's rows depend on the reader (:reader_ values): nobody is signed in when "
                     "`yamlboard alert` runs", ("alerts",))]
    return [Said(f"alert {alert.name!r}: {why}", ("alerts", i)) for i, alert in enumerate(report.alerts)
            if (why := problem(report, alert))]


def problem(report: Report, alert: Alert, asker: Asker = NO_ONE) -> str | None:
    """Why the report does not allow ``alert``; None: it does."""
    try:
        if alert.date and not alert.period:
            raise q.NotAllowed("`date` names the field of `period`, which is missing")
        if alert.when.change and not alert.period:
            raise q.NotAllowed("`change` compares periods: it needs `period`")
        if alert.when.no_data and alert.by and not alert.period:
            raise q.NotAllowed("`no_data` with `by` needs `period`: the groups are those of the period before")
        if why := _personal_problem(report, alert):
            raise q.NotAllowed(why)
        for window in windows(alert.period, report.first_day, report.time_zone) if alert.period else (None,):
            _statement(report, alert, DIALECTS["duckdb"], asker.over(scope(report, alert, window)))
    except ValueError as e:  # NotAllowed, InvalidParameters
        return str(e)
    return None


@dataclass(frozen=True)
class Reading:
    """One group of an alert, now: ``on`` is None when there is no value to compare."""

    group: Any  # the value of `by`; with `send_to`, the address and that value
    on: bool | None
    value: str


# Characters of a group's value shown in a message: chosen, not measured.
_GROUP_MAX = 200


def _one_line(value: Any) -> str:
    """A database's value as one line of a message: a line break in it could pass for another group's line."""
    text = " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())
    return text if len(text) <= _GROUP_MAX else text[:_GROUP_MAX] + "…"


def _number(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:.6g}"


def judge(alert: Alert, now: tuple[float | None, int], before: tuple[float | None, int]) -> tuple[bool | None, str]:
    """Whether the alert is on, and the value as text, from (value, rows) of the period and of the one before."""
    (value, rows), when = now, alert.when
    if when.no_data:
        return rows == 0, "no data" if rows == 0 else f"{rows} rows"
    if value is None:
        return None, "no value"
    text = _number(value)
    if when.above is not None:
        return value > when.above, text
    if when.below is not None:
        return value < when.below, text
    if when.outside is not None:
        return not when.outside[0] <= value <= when.outside[1], text
    old = before[0]
    if old is None:
        return None, text
    change = (value - old) / abs(old) * 100 if old else 0.0 if value == old else float("inf") * (value - old)
    text += f" (was {_number(old)})" if not old else f" ({change:+.1f}% from {_number(old)})"
    up, down = when.change.above, when.change.below
    return (up is not None and change > up) or (down is not None and change < -down), text


def limit_text(alert: Alert) -> str:
    when = alert.when
    if when.no_data:
        return tr("no data")
    if when.above is not None:
        return tr("above {value}", value=_number(when.above))
    if when.below is not None:
        return tr("below {value}", value=_number(when.below))
    if when.outside is not None:
        return tr("outside {low} to {high}", low=_number(when.outside[0]), high=_number(when.outside[1]))
    up, down = (None if v is None else _number(v) for v in (when.change.above, when.change.below))
    if down is None:
        return tr("change up more than {value}%", value=up)
    if up is None:
        return tr("change down more than {value}%", value=down)
    return tr("change up more than {up}% or down more than {down}%", up=up, down=down)


def _groups(alert: Alert, df: pd.DataFrame) -> dict[str, tuple[Any, float | None, int]]:
    """The result's rows by group key: (group value, measured value, row count)."""
    if len(df) > q.MAX_GROUPS:
        raise q.NotAllowed(f"`by: {', '.join(_split(alert))}` has more than {q.MAX_GROUPS} values")
    names = _split(alert)
    first, at = len(names), [df.columns.get_loc(name) for name in names]
    counted = alert.measure.field == "*"  # the measure is the row count: one column
    out = {}
    for row in df.itertuples(index=False, name=None):
        values = [None if row[i] is None or pd.isna(row[i]) else getattr(row[i], "item", lambda g=row[i]: g)()
                  for i in at]
        group = (values[0], values[1] if alert.by else None) if alert.send_to else values[0] if values else None
        value, rows = row[first], int(row[first if counted else first + 1])
        if rows == 0 and alert.measure.aggregation in _ZERO_OVER_NOTHING:
            value = 0
        if alert.send_to and alert.measure.aggregation is Aggregation.SUM and pd.isna(value):
            value = 0  # a person listed with nothing to add up
        out[_key(group)] = (group, None if value is None or pd.isna(value) else float(value), rows)
    return out


def _key(group: Any) -> str:
    if isinstance(group, tuple):  # a person, and the value of `by`
        return json.dumps([times.iso(v) for v in group], default=str, ensure_ascii=False)
    return json.dumps(times.iso(group), default=str, ensure_ascii=False)


def evaluate(report: Report, alert: Alert, url: str | Mapping[str, str], known: Mapping[str, Any],
             asker: Asker = NO_ONE, runs: list[tuple[str | None, int]] | None = None) -> dict[str, Reading]:
    """Each group's reading. The groups are those of the period, of the one before it, and ``known`` (key -> value,
    those a channel was told are on): a group with no row left is read as none, not forgotten. A person is the
    exception: whoever the result no longer lists has left or is away, and is not written to. ``runs`` is given each query's
    run id and rows."""
    spans = windows(alert.period, report.first_day, report.time_zone) if alert.period else (None,)
    if not (alert.when.change or alert.by and not alert.send_to):
        spans = spans[:1]
    results, columns_map = [], None
    for window in spans:
        at = asker.over(scope(report, alert, window))
        engine = engine_at(q.place(report, url, at.params))  # a joined report's sources, loaded for this period
        if columns_map is None:
            columns_map = columns_for(engine, report, q.coerce_parameters(report, at.params))
        df = run(engine, _statement(report, alert, dialect_of(engine), at, columns_map))
        if runs is not None:
            runs.append((df.attrs.get("run_id"), len(df)))
        q.numbers(report, df, [q.Measure(alert.measure.field, alert.measure.aggregation)])  # or refused, naming the field
        results.append(_groups(alert, df))
    now, before = results[0], results[1] if len(results) > 1 else {}
    groups = {k: v[0] for k, v in {**before, **now}.items()} if alert.by else {_key(None): None}
    groups = {**{k: v for k, v in known.items() if alert.by}, **groups}
    if alert.send_to:
        groups = {k: v[0] for k, v in now.items()}
    nothing = (0.0 if alert.measure.aggregation in _ZERO_OVER_NOTHING else None, 0)
    out = {}
    for key, group in groups.items():
        on, value = judge(alert, now[key][1:] if key in now else nothing,
                          before[key][1:] if key in before else nothing)
        out[key] = Reading(group, on, value)
    return out


def link(report: Report, alert: Alert, url: str | None, window: Window | None, group: Any = ...,
         asker: Asker = NO_ONE) -> str | None:
    """The report on the board with the alert's period, and ``group``'s rows when one is given."""
    if not url:
        return None
    at = asker.over(scope(report, alert, window))
    filters = list(at.filters)
    if group is not ... and alert.by:
        filters.append(q.Filter(alert.by, "is_null") if group is None else q.Filter(alert.by, "in", (group,)))
    filters = [f for f in filters if report.field_map[f.field].filterable]
    values = q.coerce_parameters(report, at.params)
    defaults = {p.name: q.coerce(p.type, p.default) for p in report.parameters}
    keys = url_state.write(report, filters, dict.fromkeys(at.ranges, settings.CUSTOM), values, defaults)
    query = {url_state.OPEN: report.id, **{k: v for k, v in keys.items() if v is not None}}
    return f"{url.rstrip('/')}/?{urlencode(query)}"


def _due(entry: Mapping[str, Any], remind: int | None) -> datetime | None:
    """When a group's next reminder is."""
    return times.parse_timestamp(entry["sent"]) + timedelta(seconds=remind) if remind else None


def _early(remind: int) -> timedelta:
    return min(_EARLY, timedelta(seconds=remind) / 10)


def _sent(event: str, entry: Mapping[str, Any], remind: int | None, at: datetime) -> str:
    """What to note as sent now: a reminder sent early counts from when it was due, or each would be earlier."""
    due = _due(entry, remind) if event == "reminder" else None
    return times.iso(due if due and at < due <= at + _early(remind) else at)


def changes(readings: Mapping[str, bool | None], told: Mapping[str, dict], remind: int | None,
            at: datetime) -> dict[str, str]:
    """What a channel is to be told, by group: start, reminder or end."""
    out = {}
    for key, on in readings.items():
        if on and key not in told:
            out[key] = "start"
        elif on and remind and at >= _due(told[key], remind) - _early(remind):
            out[key] = "reminder"
        elif on is False and key in told:
            out[key] = "end"
    return out


def people_changes(readings: Mapping[str, bool | None], told: Mapping[str, dict], alert: Alert, period: str,
                   at: datetime) -> tuple[dict[str, str], list[str]]:
    """What each person is to be told, by group: start or reminder; and the groups to forget, without a word. A new
    period starts again, and a period has at most ``max_reminders``: what was told is kept to its end, so that a value
    going back and forth over the limit does not start each time. Without a period, an alert that ends is forgotten."""
    current = {k: v for k, v in told.items() if v.get("period", "") == period}
    most = MAX_REMINDERS if alert.max_reminders is None else alert.max_reminders
    events = {k: e for k, e in changes(readings, current, alert.remind, at).items()
              if e == "start" or e == "reminder" and current[k].get("reminders", 0) < most}
    over = [k for k in told if k not in current or not period and readings.get(k, False) is False]
    return events, over


def _lock(fd: int) -> None:
    """Lock an open file, or raise at once; the system releases it when the process ends, however it ends."""
    if fcntl:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)


@contextlib.contextmanager
def locked(state: Path) -> Iterator[bool]:
    """Hold ``state`` for one run: two at once would each send what the other sends. The lock is on a file beside it,
    as the state is replaced at each save; that file stays, since removing it would let two runs lock two files.
    BlockingIOError when another run holds it; False when the disk has no file locks."""
    path = state.with_name(state.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    except PermissionError:  # made by another user, as in a run by hand: reading is enough to lock it
        fd = os.open(path, os.O_RDONLY)
    try:
        try:
            _lock(fd)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):  # EACCES: Windows
                raise BlockingIOError(f"another `yamlboard alert` is running with {state}: nothing was checked or "
                                      "sent") from None
            print(f"warn   {path} cannot be locked ({e}): two runs at once could send everything twice. Keep the state "
                  "on a disk that has file locks (`--state`)", file=sys.stderr)
            yield False
            return
        try:
            yield True
        finally:
            if not fcntl:  # Windows may take a while to do it at the close
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class _Mail:
    """What one person is to be told of one alert."""

    report: Report
    alert: Alert
    message: Message
    events: dict[str, str]
    extra: dict[str, dict]


class _Run:
    """One ``yamlboard alert``: its state, channels and outcome. ``test_to``: the messages to people go to that
    address, and nothing else is checked, sent or kept."""

    def __init__(self, channels: Channels, path: Path, dry_run: bool, test_to: str | None = None):
        self.channels, self.path, self.dry_run, self.test_to = channels, path, dry_run, test_to
        self.mail: dict[str, list[_Mail]] = {}  # by channel, sent once every alert is checked
        # By report and alert, why some people were not told: a kind of reason, and its text.
        self.unsent: dict[tuple[str, str], list[tuple[str, str]]] = {}
        self.personal: list[tuple[Report, Alert]] = []
        self.check_failed = self.delivery_failed = False
        self.refused = False  # the last failure was one person's address
        self.held = True  # the state file is locked, or this run does not need it to be
        self.at = times.now()
        self.state: dict[str, Any] = {"alerts": {}, "failures": {}}
        if path.exists() and test_to is None:
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                self.state = {"alerts": dict(loaded["alerts"]), "failures": dict(loaded["failures"])}
            except (ValueError, KeyError, TypeError):
                print(f"warn   {path} is not readable: taken as lost, alerts still on are sent again", file=sys.stderr)

    def save(self) -> None:
        if self.dry_run or self.test_to is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_name(self.path.name + ".new")
        new.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(new, self.path)  # never a half-written state

    def told(self, kind: str, report: str, alert: str, channel: str) -> dict[str, dict]:
        return self.state[kind].setdefault(report, {}).setdefault(alert, {}).setdefault(channel, {})

    def send(self, channel: str, message: Message) -> bool:
        if self.test_to is not None and not message.to:
            return False
        if self.dry_run:
            if channel not in self.channels.entries:
                print(f"FAIL   channel {channel!r} is not defined", file=sys.stderr)
                self.delivery_failed = True
                return False
            print(f"would send to {channel}{f' ({message.to})' if message.to else ''}: {message.subject()}")
            print("".join(f"    {line}\n" for line in message.text().splitlines()), end="")
            return False
        try:
            self.channels.deliver(channel, message)
        except DeliveryError as e:
            print(f"FAIL   {e}", file=sys.stderr)
            self.delivery_failed, self.refused = True, isinstance(e, AddressRefused)
            return False
        print(f"sent   {channel}: {message.subject()}")
        return True

    def tell(self, kind: str, report: str, alert: str, channel: str, events: Mapping[str, str],
             message: Message, extra: Mapping[str, dict], remind: int | None) -> None:
        """Send ``message``, one line per event in order; once delivered, note what the channel now knows."""
        if not events or not self.send(channel, message):
            return
        told, now = self.told(kind, report, alert, channel), times.iso(self.at)
        for key, event in events.items():
            if event == "end":
                del told[key]
            else:
                entry = told.get(key, {}) if event == "reminder" else {}
                told[key] = {"since": entry.get("since", now), "sent": _sent(event, entry, remind, self.at),
                             **extra.get(key, {})}
        self.save()

    def failure(self, report: str, title: str, alert: str, error: str | None, remind: int | None = None,
                private: bool = False, delivery: bool = False,
                kinds: tuple[str, ...] = ("check",)) -> None:
        """Tell the operations channel that a check failed, or (``error`` None) that it works again. ``private``:
        the reason is printed but not sent. ``delivery``: it ran, but not everyone could be told. ``kinds``: of what
        reasons; when they change, the channel is told again, or a known problem would hide another."""
        if error is not None:
            self.check_failed |= not delivery
            self.delivery_failed |= delivery
            print(f"FAIL   {report}{' / ' + alert if alert else ''}: {error}", file=sys.stderr)
        channel = self.channels.operations
        if channel is None:
            return
        told = self.told("failures", report, alert, channel)
        events = changes({"": error is not None}, told, remind, self.at)
        if error is not None and told:
            known = set(told[""].get("kinds", ("check",)))  # 1.8.0 kept none, and knew only this one
            if known != set(kinds):
                events = {"": "start" if set(kinds) - known else "reminder"}
        if not events:
            return
        since = told.get("", {}).get("since", times.iso(self.at))
        sent = "see the output of `yamlboard alert`" if private and error else error or ""
        message = Message("failure", report, title, alert, (Line(events[""], None, "", since),), error=sent)
        self.tell("failures", report, alert, channel, events, message, {"": {"kinds": sorted(kinds)}}, remind)

    def alert(self, report: Report, alert: Alert, url: str | Mapping[str, str]) -> None:
        known = {k: v.get("group") for channel in alert.notify
                 for k, v in self.told("alerts", report.id, alert.name, channel).items()}
        try:
            found = problems(report.model_copy(update={"alerts": (alert,)})) + channel_problems(alert, self.channels)
            if found:
                raise ValueError(found[0])
            readings = evaluate(report, alert, url, known)
            window = windows(alert.period, report.first_day, report.time_zone)[0] if alert.period else None
            links = {} if alert.send_to else {
                k: link(report, alert, self.channels.url, window, r.group) for k, r in readings.items()}
            whole = link(report, alert, self.channels.url, window)
            people = {c: self.channels.people(c) for c in alert.notify} if alert.send_to else {}
        except Exception as e:  # noqa: BLE001 — any failure is this alert's; the others still run
            # A database's error can quote a value: a report limited by `rights` sends none of it.
            self.failure(report.id, report.title, alert.name, redact(error_text(e)), alert.remind,
                         private=bool(report.rights))
            return
        if not alert.send_to:
            self.failure(report.id, report.title, alert.name, None)
        on = sum(bool(r.on) for r in readings.values())
        unknown = sum(r.on is None for r in readings.values())
        print(f"ok     {report.id} / {alert.name}: {on} of {len(readings)} on"
              + (f", {unknown} with no value" if unknown else ""))
        if alert.send_to:
            self.personal.append((report, alert))
            for channel, who in people.items():
                self.address(report, alert, channel, who, readings, window.text() if window else "")
            return
        for channel in alert.notify:
            told = self.told("alerts", report.id, alert.name, channel)
            events = changes({k: r.on for k, r in readings.items()}, told, alert.remind, self.at)
            lines = tuple(
                Line(event, self._label(report, alert, readings[k].group), readings[k].value,
                     told.get(k, {}).get("since", times.iso(self.at)), links[k])
                for k, event in events.items())
            message = Message("alert", report.id, report.title, alert.name, lines, limit_text(alert),
                              window.text() if window else "", alert.message, whole)
            extra = {k: {"group": times.iso(readings[k].group)} for k in events}
            self.tell("alerts", report.id, alert.name, channel, events, message, extra, alert.remind)

    def address(self, report: Report, alert: Alert, channel: str, who: People | None,
                readings: Mapping[str, Reading], period: str) -> None:
        """Prepare one message per person of ``readings``, and note who cannot be written to."""
        why = self.unsent.setdefault((report.id, alert.name), [])
        if who is None:  # a channel that does not exist
            print(f"FAIL   channel {channel!r} is not defined", file=sys.stderr)
            self.delivery_failed = True
            return
        # A person's case and outer spaces are dropped from the key, so that a change of them is not a new start.
        usable: dict[str, tuple[str, str, Reading]] = {}  # key -> person, address, reading
        spellings: dict[str, set[str]] = {}  # by person
        refused = set()
        for reading in readings.values():
            value = reading.group[0]
            if value is None or not str(value).strip():
                why.append(("no_address", "some rows have no address"))
                continue
            try:
                to = who.allowed(value)
            except ValueError as e:
                if value not in refused:
                    refused.add(value)
                    print(f"FAIL   {report.id} / {alert.name}: {_one_line(value)!r}: {e}", file=sys.stderr)
                continue
            person = to.lower()
            spellings.setdefault(person, set()).add(str(value))
            usable[_key((person, reading.group[1]))] = person, to, reading
        if refused:
            why.append(("refused", f"{len(refused)} refused address{'es' if len(refused) > 1 else ''}"))
        # The database added up each spelling alone, and parts of a value say nothing about the whole (an average, or a
        # value to split by): such a person's readings count as unknown.
        parts = {person for person, ways in spellings.items() if len(ways) > 1}
        for person in sorted(parts):
            print(f"FAIL   {report.id} / {alert.name}: {person!r} is written in {len(spellings[person])} ways",
                  file=sys.stderr)
        if parts:
            text = (f"{len(parts)} address{'es' if len(parts) > 1 else ''} written in several ways (case or spaces), "
                    f"each with a part of the rows: use lower(trim({alert.send_to})) in the report's SQL")
            why.append(("spellings", text))
        told = self.told("alerts", report.id, alert.name, channel)
        now = {k: None if person in parts else reading.on for k, (person, _, reading) in usable.items()}
        events, over = people_changes(now, told, alert, period, self.at)
        for key in over:
            if key not in events:
                del told[key]
        field = report.field_map.get(alert.measure.field)
        measured = field.title if field else "Rows"
        by_person: dict[str, dict[str, str]] = {}
        for key, event in events.items():
            by_person.setdefault(usable[key][0], {})[key] = event
        for mine in by_person.values():
            to = usable[next(iter(mine))][1]
            lines = tuple(Line(event, self._label(report, alert, usable[k][2].group[1]),
                               f"{measured}: {usable[k][2].value}", "") for k, event in mine.items())
            message = Message("alert", report.id, report.title, alert.name, lines, limit_text(alert), period,
                              alert.message, to=to if self.test_to is None else self.test_to,
                              test_for="" if self.test_to is None else to)
            extra = {k: {"period": period, "reminders": told[k].get("reminders", 0) + 1 if event == "reminder" else 0}
                     for k, event in mine.items()}
            self.mail.setdefault(channel, []).append(_Mail(report, alert, message, mine, extra))

    def send_mail(self) -> None:
        """Write to the people of every alert: to nobody when a channel has more than its ``max_people``, or when
        another run could be writing to them too."""
        if not self.held:
            self.mail = {}
            why = ("nobody was: the state file cannot be locked, and two runs at once would write to them twice. Keep it "
                   "on a disk that has file locks (`--state`)")
            for report, alert in self.personal:
                self.unsent[report.id, alert.name].append(("lock", why))
        for channel, mails in self.mail.items():
            most = self.channels.people(channel).max_people
            people = {(m.message.test_for or m.message.to).casefold() for m in mails}
            if len(people) > most:
                for m in mails:
                    why = ("max_people",
                           f"{len(people)} people to write to, more than `max_people` ({most}): nobody was")
                    if why not in (reasons := self.unsent[m.report.id, m.alert.name]):
                        reasons.append(why)
                continue
            failed = 0
            for i, m in enumerate(mails):
                if failed == _FAILURES_IN_A_ROW:
                    print(f"FAIL   channel {channel!r}: {failed} failures in a row, {len(mails) - i} messages left for "
                          "the next check", file=sys.stderr)
                    break
                self.refused = False
                before = self.delivery_failed
                self.delivery_failed = False
                self.tell("alerts", m.report.id, m.alert.name, channel, m.events, m.message, m.extra, m.alert.remind)
                failed = failed + 1 if self.delivery_failed and not self.refused else 0
                self.delivery_failed |= before
        for report, alert in self.personal:
            why = list(dict.fromkeys(self.unsent[report.id, alert.name]))
            self.failure(report.id, report.title, alert.name,
                         "not everyone could be written to: " + "; ".join(text for _, text in why) if why else None,
                         alert.remind, delivery=True, kinds=tuple({kind for kind, _ in why}))

    @staticmethod
    def _label(report: Report, alert: Alert, group: Any) -> str | None:
        if not alert.by:
            return None
        return f"{report.field_map[alert.by].title}: {'(empty)' if group is None else _one_line(times.iso(group))}"

    def prune(self, ws: Workspace, selected: list[str]) -> None:
        """Forget the alerts, channels and reports that are gone. A file that does not load hides its report's id,
        so no report is taken as gone while one fails."""
        for kind in ("alerts", "failures"):
            for rid in list(self.state[kind]):
                report = ws.reports.get(rid)
                if report is None:
                    # A file that did not load is noted under its name, never a report: kept until the operations
                    # channel is told it works again.
                    ops = self.channels.operations
                    told = self.state[kind][rid].get("", {}).get(ops) if kind == "failures" else None
                    if told:
                        self.state[kind][rid] = {"": {ops: told}}
                    elif not ws.errors and not selected:
                        del self.state[kind][rid]
                    continue
                defined = {a.name: a.notify if kind == "alerts" else (self.channels.operations,)
                           for a in report.alerts}
                self.state[kind][rid] = {name: {c: v for c, v in by_channel.items() if c in defined[name]}
                                         for name, by_channel in self.state[kind][rid].items() if name in defined}


def run_alerts(ws: Workspace, channels: Channels, state: str | Path, dry_run: bool = False,
               selected: list[str] | None = None, test_to: str | None = None) -> int:
    """Check every alert of the workspace and tell the channels what changed; the exit code. ``test_to``: only the
    alerts to people, all sent to that address, whatever the state says and without changing it. OSError when the state
    cannot be kept, or another run holds it: nothing is sent then."""
    state = Path(state)
    if test_to is not None:
        test_to = address(test_to)
    with contextlib.nullcontext(True) if dry_run or test_to is not None else locked(state) as held:
        this = _Run(channels, state, dry_run, test_to)
        this.held = held
        return _check_and_send(ws, this, selected or [])


def _check_and_send(ws: Workspace, this: _Run, selected: list[str]) -> int:
    this.save()  # before anything is sent: a state that cannot be kept would send everything at each check
    for rid in selected:
        if rid not in ws.reports and rid not in ws.errors:
            print(f"FAIL   --select {rid!r}: no such report", file=sys.stderr)
            this.check_failed = True
    for key, error in ws.errors.items():  # a report that does not load: its alerts are not checked
        if not selected or key in selected:
            this.failure(Path(key).name, Path(key).name, "", redact(error))
    broken = {Path(key).name for key in ws.errors}
    for key, by_alert in list(this.state["failures"].items()):
        if "" in by_alert and key not in broken and not selected:
            this.failure(key, key, "", None)
    for report in ws.reports.values():
        if selected and report.id not in selected:
            continue
        for alert in report.alerts if report.active else ():
            if alert.send_to or this.test_to is None:
                this.alert(report, alert, ws.url(report))
    this.send_mail()
    this.prune(ws, selected)
    this.save()
    if this.check_failed and this.delivery_failed:
        return BOTH_FAILED
    return CHECK_FAILED if this.check_failed else DELIVERY_FAILED if this.delivery_failed else 0
