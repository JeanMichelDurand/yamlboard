"""``yamlboard alert``: run each report's ``alerts``, and tell their channels what started, lasts or ended.
Server-only. The queries are the reader's own (``query.aggregate``), so an alert checks nothing a reader could not.

The state file keeps what each channel was last told, per alert and group. It changes only once a message is
delivered, so a failed delivery is sent again at the next check.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pandas as pd

from yamlboard import query as q
from yamlboard import settings, times, url_state
from yamlboard.channels import Channels, DeliveryError, Line, Message
from yamlboard.dialects import DIALECTS
from yamlboard.engine import Workspace, columns_for, dialect_of, error_text, redact, run
from yamlboard.schema import Aggregation, Alert, FieldType, Report
from yamlboard.sources import engine_at

STATE_FILE = "alerts-state.json"
CHECK_FAILED, DELIVERY_FAILED, BOTH_FAILED = 1, 3, 4  # exit codes; 2 is a wrong command line
# Over no row, these are 0; the average, minimum, maximum and median of nothing have no value.
_ZERO_OVER_NOTHING = (Aggregation.COUNT, Aggregation.COUNT_DISTINCT, Aggregation.SUM)


@dataclass(frozen=True)
class Window:
    """A complete period, ``start`` included, ``end`` excluded, naive UTC."""

    start: datetime
    end: datetime
    hourly: bool = False

    @property
    def last_day(self) -> date:
        return (self.end - timedelta(days=1)).date()

    def text(self) -> str:
        if self.hourly:
            return f"{self.start:%Y-%m-%d %H:%M} to {self.end:%H:%M} UTC"
        first, last = self.start.date(), self.last_day
        return str(first) if first == last else f"{first} to {last}"


def windows(period: str) -> tuple[Window, Window]:
    """The last complete ``period`` of ``schema.ALERT_PERIODS``, and the one before it."""
    if period == "last_hour":
        end = times.period_start(times.now(), "hour")
        hour = timedelta(hours=1)
        return Window(end - hour, end, True), Window(end - 2 * hour, end - hour, True)
    today = datetime.combine(times.today(), datetime.min.time())
    grain, step = {"yesterday": ("day", pd.DateOffset(days=1)), "last_7_days": ("day", pd.DateOffset(days=7)),
                   "last_week": ("week", pd.DateOffset(days=7)), "last_month": ("month", pd.DateOffset(months=1)),
                   "last_quarter": ("quarter", pd.DateOffset(months=3)),
                   "last_year": ("year", pd.DateOffset(years=1))}[period]
    end = times.period_start(today, grain)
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
    last_instant = window.end - timedelta(microseconds=1)
    params = dict(alert.parameters)
    for r in ranges:
        for key, at, day in ((r.start, window.start, window.start.date()), (r.end, last_instant, window.last_day)):
            params[key] = day if report.param_map[key].type is FieldType.DATE else at
    filters: tuple[q.Filter, ...] = ()
    if filtered:
        bounds = (window.start, last_instant) if window.hourly else (window.start.date(), window.last_day)
        filters = (q.Filter(name, "between", bounds),)
    return Scope(params, filters, tuple(r.start for r in ranges))


def _statement(report: Report, alert: Alert, dialect, at: Scope, columns_map=None) -> q.Statement:
    """The measure and the row count, per value of ``by``."""
    measure = q.Measure(alert.measure.field, alert.measure.aggregation)
    measures = list(dict.fromkeys([measure, q.Measure()]))
    group = [q.Group(alert.by)] if alert.by else []
    field = report.field_map.get(alert.by) if alert.by else None
    if field and field.type.temporal:
        raise q.NotAllowed(f"by: {alert.by!r} is a date: `period` is what cuts the time")
    on_rows = not field or field.groupable_rows
    values = q.coerce_parameters(report, at.params)
    return q.aggregate(report, dialect, values, at.filters, rows=group if on_rows else [],
                       columns=[] if on_rows else group, measures=measures, limit=q.MAX_GROUPS + 1,
                       columns_map=columns_map)


def problems(report: Report) -> list[str]:
    """What ``validate`` refuses in a report's alerts: what the report does not allow a reader."""
    if report.alerts and report.reader_values:
        return [("alerts: the report's rows depend on the reader (:reader_ values): nobody is signed in when "
                 "`yamlboard alert` runs")]
    out = []
    for alert in report.alerts:
        try:
            if alert.date and not alert.period:
                raise q.NotAllowed("`date` names the field of `period`, which is missing")
            if alert.when.change and not alert.period:
                raise q.NotAllowed("`change` compares periods: it needs `period`")
            if alert.when.no_data and alert.by and not alert.period:
                raise q.NotAllowed("`no_data` with `by` needs `period`: the groups are those of the period before")
            for window in windows(alert.period) if alert.period else (None,):
                _statement(report, alert, DIALECTS["duckdb"], scope(report, alert, window))
        except ValueError as e:  # NotAllowed, InvalidParameters
            out.append(f"alert {alert.name!r}: {e}")
    return out


@dataclass(frozen=True)
class Reading:
    """One group of an alert, now: ``on`` is None when there is no value to compare."""

    group: Any  # the value of `by`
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
        return "no data"
    if when.above is not None:
        return f"above {_number(when.above)}"
    if when.below is not None:
        return f"below {_number(when.below)}"
    if when.outside is not None:
        return f"outside {_number(when.outside[0])} to {_number(when.outside[1])}"
    parts = [f"{word} more than {_number(v)}%" for word, v in
             (("up", when.change.above), ("down", when.change.below)) if v is not None]
    return "change " + " or ".join(parts)


def _groups(alert: Alert, df: pd.DataFrame) -> dict[str, tuple[Any, float | None, int]]:
    """The result's rows by group key: (group value, measured value, row count)."""
    if len(df) > q.MAX_GROUPS:
        raise q.NotAllowed(f"`by: {alert.by}` has more than {q.MAX_GROUPS} values")
    first = 1 if alert.by else 0
    counted = alert.measure.field == "*"  # the measure is the row count: one column
    out = {}
    for row in df.itertuples(index=False, name=None):
        group = row[0] if alert.by else None
        group = None if group is None or pd.isna(group) else getattr(group, "item", lambda g=group: g)()
        value, rows = row[first], int(row[first if counted else first + 1])
        if rows == 0 and alert.measure.aggregation in _ZERO_OVER_NOTHING:
            value = 0
        out[_key(group)] = (group, None if value is None or pd.isna(value) else float(value), rows)
    return out


def _key(group: Any) -> str:
    return json.dumps(times.iso(group), default=str, ensure_ascii=False)


def evaluate(report: Report, alert: Alert, url: str | Mapping[str, str], known: Mapping[str, Any]) -> dict[str, Reading]:
    """Each group's reading. The groups are those of the period, of the one before it, and ``known`` (key -> value,
    those a channel was told are on): a group with no row left is read as none, not forgotten."""
    spans = windows(alert.period) if alert.period else (None,)
    if not (alert.by or alert.when.change):
        spans = spans[:1]
    results, columns_map = [], None
    for window in spans:
        at = scope(report, alert, window)
        engine = engine_at(q.place(report, url, at.params))  # a joined report's sources, loaded for this period
        if columns_map is None:
            columns_map = columns_for(engine, report, q.coerce_parameters(report, at.params))
        results.append(_groups(alert, run(engine, _statement(report, alert, dialect_of(engine), at, columns_map))))
    now, before = results[0], results[1] if len(results) > 1 else {}
    groups = {k: v[0] for k, v in {**before, **now}.items()} if alert.by else {_key(None): None}
    groups = {**{k: v for k, v in known.items() if alert.by}, **groups}
    nothing = (0.0 if alert.measure.aggregation in _ZERO_OVER_NOTHING else None, 0)
    out = {}
    for key, group in groups.items():
        on, value = judge(alert, now[key][1:] if key in now else nothing,
                          before[key][1:] if key in before else nothing)
        out[key] = Reading(group, on, value)
    return out


def link(report: Report, alert: Alert, url: str | None, window: Window | None, group: Any = ...) -> str | None:
    """The report on the board with the alert's period, and ``group``'s rows when one is given."""
    if not url:
        return None
    at = scope(report, alert, window)
    filters = list(at.filters)
    if group is not ... and alert.by:
        filters.append(q.Filter(alert.by, "is_null") if group is None else q.Filter(alert.by, "in", (group,)))
    filters = [f for f in filters if report.field_map[f.field].filterable]
    values = q.coerce_parameters(report, at.params)
    defaults = {p.name: q.coerce(p.type, p.default) for p in report.parameters}
    keys = url_state.write(report, filters, dict.fromkeys(at.ranges, settings.CUSTOM), values, defaults)
    query = {"report": report.id, **{k: v for k, v in keys.items() if v is not None}}
    return f"{url.rstrip('/')}/?{urlencode(query)}"


def changes(readings: Mapping[str, bool | None], told: Mapping[str, dict], remind: int | None,
            at: datetime) -> dict[str, str]:
    """What a channel is to be told, by group: start, reminder or end."""
    out = {}
    for key, on in readings.items():
        if on and key not in told:
            out[key] = "start"
        elif on and remind and at - times.parse_timestamp(told[key]["sent"]) >= timedelta(seconds=remind):
            out[key] = "reminder"
        elif on is False and key in told:
            out[key] = "end"
    return out


class _Run:
    """One ``yamlboard alert``: its state, channels and outcome."""

    def __init__(self, channels: Channels, path: Path, dry_run: bool):
        self.channels, self.path, self.dry_run = channels, path, dry_run
        self.check_failed = self.delivery_failed = False
        self.at = times.now()
        self.state: dict[str, Any] = {"alerts": {}, "failures": {}}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                self.state = {"alerts": dict(loaded["alerts"]), "failures": dict(loaded["failures"])}
            except (ValueError, KeyError, TypeError):
                print(f"warn   {path} is not readable: taken as lost, alerts still on are sent again", file=sys.stderr)

    def save(self) -> None:
        if self.dry_run:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_name(self.path.name + ".new")
        new.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(new, self.path)  # never a half-written state

    def told(self, kind: str, report: str, alert: str, channel: str) -> dict[str, dict]:
        return self.state[kind].setdefault(report, {}).setdefault(alert, {}).setdefault(channel, {})

    def send(self, channel: str, message: Message) -> bool:
        if self.dry_run:
            if channel not in self.channels.entries:
                print(f"FAIL   channel {channel!r} is not defined", file=sys.stderr)
                self.delivery_failed = True
                return False
            print(f"would send to {channel}: {message.subject()}")
            print("".join(f"    {line}\n" for line in message.text().splitlines()), end="")
            return False
        try:
            self.channels.deliver(channel, message)
        except DeliveryError as e:
            print(f"FAIL   {e}", file=sys.stderr)
            self.delivery_failed = True
            return False
        print(f"sent   {channel}: {message.subject()}")
        return True

    def tell(self, kind: str, report: str, alert: str, channel: str, events: Mapping[str, str],
             message: Message, extra: Mapping[str, dict]) -> None:
        """Send ``message``, one line per event in order; once delivered, note what the channel now knows."""
        if not events or not self.send(channel, message):
            return
        told, now = self.told(kind, report, alert, channel), times.iso(self.at)
        for key, event in events.items():
            if event == "end":
                del told[key]
            else:
                told[key] = {"since": told.get(key, {}).get("since", now), "sent": now, **extra.get(key, {})}
        self.save()

    def failure(self, report: str, title: str, alert: str, error: str | None, remind: int | None = None,
                private: bool = False) -> None:
        """Tell the operations channel that a check failed, or (``error`` None) that it works again. ``private``:
        the reason is printed but not sent."""
        if error is not None:
            self.check_failed = True
            print(f"FAIL   {report}{' / ' + alert if alert else ''}: {error}", file=sys.stderr)
        channel = self.channels.operations
        if channel is None:
            return
        told = self.told("failures", report, alert, channel)
        events = changes({"": error is not None}, told, remind, self.at)
        if not events:
            return
        since = told.get("", {}).get("since", times.iso(self.at))
        sent = "see the output of `yamlboard alert`" if private and error else error or ""
        message = Message("failure", report, title, alert, (Line(events[""], None, "", since),), error=sent)
        self.tell("failures", report, alert, channel, events, message, {})

    def alert(self, report: Report, alert: Alert, url: str | Mapping[str, str]) -> None:
        known = {k: v.get("group") for channel in alert.notify
                 for k, v in self.told("alerts", report.id, alert.name, channel).items()}
        try:
            if found := problems(report.model_copy(update={"alerts": (alert,)})):
                raise ValueError(found[0])
            readings = evaluate(report, alert, url, known)
            window = windows(alert.period)[0] if alert.period else None
            links = {k: link(report, alert, self.channels.url, window, r.group) for k, r in readings.items()}
            whole = link(report, alert, self.channels.url, window)
        except Exception as e:  # noqa: BLE001 — any failure is this alert's; the others still run
            # A database's error can quote a value: a report limited by `rights` sends none of it.
            self.failure(report.id, report.title, alert.name, redact(error_text(e)), alert.remind,
                         private=bool(report.rights))
            return
        self.failure(report.id, report.title, alert.name, None)
        on = sum(bool(r.on) for r in readings.values())
        unknown = sum(r.on is None for r in readings.values())
        print(f"ok     {report.id} / {alert.name}: {on} of {len(readings)} on"
              + (f", {unknown} with no value" if unknown else ""))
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
            self.tell("alerts", report.id, alert.name, channel, events, message, extra)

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
               selected: list[str] | None = None) -> int:
    """Check every alert of the workspace and tell the channels what changed; the exit code."""
    selected = selected or []
    this = _Run(channels, Path(state), dry_run)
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
            this.alert(report, alert, ws.url(report))
    this.prune(ws, selected)
    this.save()
    if this.check_failed and this.delivery_failed:
        return BOTH_FAILED
    return CHECK_FAILED if this.check_failed else DELIVERY_FAILED if this.delivery_failed else 0
