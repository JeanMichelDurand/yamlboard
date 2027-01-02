"""The statements of a report with ``explore``: the bars of how many rows there are in time, and the newest rows, a page at a time
(docs/design/explore.md).

Each goes through ``query``'s builder, on the report as a reader of ``explore`` may use it (``opened``): the author's SQL with the reader's
own values in it, every value bound. Each holds the period twice: in the author's SQL, where an index or a partition serves it, and around it,
so that no row outside it is ever shown or counted. Each refuses a period that is too long, whoever calls.

Pure: no Streamlit, no database.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from yamlboard import times
from yamlboard.dialects import Dialect
from yamlboard.i18n import tr
from yamlboard.query import LONGEST_SEARCH, Filter, InvalidParameters, NotAllowed, Statement, _across, _Builder, no_zone
from yamlboard.schema import Aggregation, ExploreDef, FieldDef, Grain, Match, ParamRange, Report, explorable, span_text

MAX_BARS = 120  # and one more where the period begins inside the first
PAGE, MAX_ROWS = 100, 1000
_MINUTE, _HOUR, _DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
STEPS = (*(n * _MINUTE for n in (1, 2, 5, 10, 15, 30)), *(n * _HOUR for n in (1, 2, 3, 6, 12)), _DAY, 7 * _DAY)


def _explored(report: Report) -> ExploreDef:
    if report.explore is None:
        raise NotAllowed(f"report {report.id!r} has no `explore`")
    return report.explore


def period_of(report: Report) -> ParamRange:
    """The range whose parameters the report's SQL limits its rows with."""
    _explored(report)
    return next(r for r in report.ranges if r.field is None)


def opened(report: Report) -> Report:
    """The report as a reader of ``explore`` may use it: the columns they may filter on are ``filterable``, and no other."""
    fields = []
    for f in report.fields:
        one = f.model_copy(update={"filterable": explorable(f)})
        one._board = f._board
        fields.append(one)
    return report.model_copy(update={"fields": tuple(fields)})


def longest(report: Report, filters: Sequence[Filter] = ()) -> timedelta:
    """The longest period allowed to one query, with its own ``filters``: ``longest_for``'s where they keep one value of its column, and no other. The rows
    around one without the filters, or a column's values without its own filter, get ``longest``."""
    e = _explored(report)
    kept = [e.longest]
    for name, seconds in e.longest_for.items():
        ways = [f for f in filters if f.field == name and f.op in ("in", "is_null", "between", "contains", "period")]  # alternatives: each adds rows
        if len(ways) == 1 and ways[0].op == "in" and len(set(ways[0].values)) == 1 and ways[0].values[0] not in (None, ""):
            kept.append(seconds)
    return timedelta(seconds=max(kept))


def too_long(report: Report, since: datetime, until: datetime, filters: Sequence[Filter] = ()) -> timedelta | None:
    """The longest period allowed with ``filters``, when this one is longer."""
    return None if _length(report.field_map[_explored(report).time], since, until) <= (most := longest(report, filters)) else most


def shortened(report: Report, since: datetime, until: datetime, filters: Sequence[Filter] = ()) -> datetime:
    """Where the period has to begin with ``filters``: ``since``, or later, when a value that allowed a longer one is no longer kept. Its end stays."""
    most = longest(report, filters)
    return since if _length(report.field_map[_explored(report).time], since, until) <= most else until - most


def _length(field: FieldDef, since: datetime, until: datetime) -> timedelta:
    """On the clock of the board when it is the shorter: *last 7 days* has an hour more in the week when the clocks go back."""
    return min(until - since, times.wall(until, field.zone) - times.wall(since, field.zone))


@dataclass(frozen=True)
class Look:
    """What a reader looks at: the report's parameters with the period, what is kept and left out, the text of the search box."""

    report: Report
    dialect: Dialect
    params: Mapping[str, Any]
    filters: Sequence[Filter] = ()
    text: str = ""
    columns_map: Mapping[str, str] | None = None

    def _begin(self) -> tuple[_Builder, FieldDef, datetime, datetime]:
        e = _explored(self.report)
        if len(self.text) > LONGEST_SEARCH:
            raise NotAllowed(f"a search takes {LONGEST_SEARCH} characters at most")
        if self.text and not e.search:
            raise NotAllowed("this report has no column to search")
        b = _Builder(opened(self.report), self.dialect, self.params, self.columns_map)
        field, ends, r = b.report.field_map[e.time], [], period_of(self.report)
        for name in (r.start, r.end):
            p = self.report.param_map[name]
            if b.binds[name] is None:
                raise InvalidParameters([tr("{parameter} is required", parameter=p.title)])
            ends.append(_across(p, field, b.binds[name]))
        since, until = ends
        if since >= until:
            raise NotAllowed("the period ends before it begins")
        if _length(field, since, until) > (most := longest(self.report, self.filters)):
            raise NotAllowed(f"the period is longer than {span_text(most)}, the most this report explores with these filters")
        return b, field, since, until

    def _where(self, b: _Builder, field: FieldDef, since: datetime, until: datetime, more: Iterable[str] = ()) -> str:
        col = b.raw(field.name)
        clauses = [f"{col} >= {_bind(b, since)}", f"{col} < {_bind(b, until)}"]  # an empty time is in no period
        if kept := b.where(self.filters):
            clauses.append(kept.removeprefix("WHERE "))
        if self.text:
            clauses.append(b.typed(dict.fromkeys(_explored(self.report).search, Match.ANYWHERE), self.text))
        return "WHERE " + "\n  AND ".join([*clauses, *more])


def _read(at: Any) -> datetime:
    """An instant of a result, without what it has beyond microseconds. SQLite's are texts."""
    if floor := getattr(at, "floor", None):
        at = floor("us").to_pydatetime(warn=False)
    return times.parse_timestamp(at if isinstance(at, datetime) or times.is_day(at) else datetime.fromisoformat(str(at)))


def _bind(b: _Builder, at: datetime) -> str:
    expr, value = b.d.instant(at)
    return expr.format(b.bind(value))


# --- the bars ---------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Bars:
    """The statement that counts the rows by minute, hour or day (``at``, ``n``), and the ``step`` of the bars, several of these together:
    so each database cuts time as it does for any chart, in the board's zone, and no one needs a way to cut it by 15 minutes."""

    statement: Statement
    step: timedelta
    since: datetime
    until: datetime
    field: FieldDef
    grain: Grain  # of the statement's rows
    first_day: int = 0

    def start_of(self, at: datetime) -> datetime:
        """Where the bar that holds ``at`` begins, on the board's clock: 6 hours are 00:00, 06:00, 12:00 and 18:00 there."""
        zone = self.field.zone
        there = times.wall(at, zone)
        if self.step < _HOUR:
            n = self.step // _MINUTE
            return at - timedelta(minutes=there.minute % n, seconds=at.second, microseconds=at.microsecond)
        if self.step == _HOUR:  # by the instant: an autumn's hour comes twice
            return at - timedelta(minutes=there.minute, seconds=at.second, microseconds=at.microsecond)
        day = datetime(there.year, there.month, there.day)
        if self.step < _DAY:
            return times.utc(day + timedelta(hours=there.hour - there.hour % (self.step // _HOUR)), zone)
        if self.step > _DAY:
            day -= timedelta(days=(day.weekday() - self.first_day) % 7)
        return times.utc(day, zone)

    def starts(self) -> Iterator[datetime]:
        """Where each bar begins, in order, the empty ones too."""
        tick = _MINUTE if self.step < _HOUR else _HOUR if self.step < _DAY else 12 * _HOUR  # no day of a clock is shorter
        at, last = self.start_of(self.since), None
        while at < self.until:
            if (start := self.start_of(at)) != last:
                yield (last := start)
            at += tick
        if (end := self.start_of(self.until - timedelta(microseconds=1))) != last:  # past a change of the clock, the ticks are an hour late
            yield end

    def counted(self, found: Iterable[tuple[Any, Any]]) -> list[tuple[datetime, int]]:
        """Each bar, where it begins and how many rows it has, from the statement's rows."""
        out = dict.fromkeys(self.starts(), 0)
        for at, n in found:
            at = _read(at)
            if self.grain is Grain.DAY:
                at = times.utc(at, self.field.zone)  # a day is named by its date there, an hour by its instant
            start = self.start_of(at)
            out[start] = out.get(start, 0) + int(n)
        return sorted(out.items())


def step_of(since: datetime, until: datetime) -> timedelta:
    """The shortest step that makes ``MAX_BARS`` at most."""
    return next((s for s in STEPS if until - since <= MAX_BARS * s), STEPS[-1])


def bars(look: Look) -> Bars:
    """How many rows there are in time."""
    b, field, since, until = look._begin()
    step = step_of(since, until)
    grain = Grain.MINUTE if step < _HOUR else Grain.HOUR if step < _DAY else Grain.DAY
    if grain is Grain.DAY and no_zone(field, look.dialect, grain):
        grain = Grain.HOUR  # this database counts no days of the zone; its hours make them
    if why := no_zone(field, look.dialect, grain):
        raise NotAllowed(why)
    shifts = times.shifts(field.zone, grain, since - _DAY, until + _DAY) if field.zone else ()
    at = look.dialect.bucket(grain, b.col(field.name), field.type, 0, shifts)
    quote = look.dialect.quote
    sql = [f"SELECT {at} AS {quote('at')}, {look.dialect.aggregate(Aggregation.COUNT, '*')} AS {quote('n')}", b.source(),
           look._where(b, field, since, until), f"GROUP BY {at}", f"ORDER BY {look.dialect.asc_group(at)}"]
    return Bars(Statement("\n".join(sql), b.binds), step, since, until, field, grain, look.report.first_day)


# --- the rows ---------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """A row, by its time and its key, to read on from."""

    at: datetime  # as Python has it: the database's can be a little off it (``Dialect.blur``)
    key: Any


def place(look: Look, shown: Sequence[tuple[Any, Any]], older: bool = True) -> Place:
    """Where to read on from after the rows ``shown``, a page's (time, key), the newest first."""
    if any(pd.isna(k) for _, k in shown):
        raise NotAllowed(f"explore.key: a row has no {_explored(look.report).key!r}, so the rows after it cannot be told from those before")
    at, key = shown[-1 if older else 0]
    return Place(_read(at), key)


def columns(report: Report) -> list[str]:
    """What the rows hold: what readers see, with the time and the key whatever they are."""
    e = _explored(report)
    return [f.name for f in report.fields if f.visible or f.name in (e.time, e.key)]


def rows(look: Look, past: Place | None = None, older: bool = True, limit: int = PAGE) -> Statement:
    """The newest rows of the period, or those ``older`` than ``past``, the newest first; else those newer than it, the oldest first. One row more
    than ``limit`` says that there are others. No row is skipped: those before ``past`` are not read, and one that is written in the
    meantime moves none."""
    if not 0 < limit <= MAX_ROWS:
        raise NotAllowed(f"limit must be between 1 and {MAX_ROWS}")
    b, field, since, until = look._begin()
    e, d = _explored(look.report), look.dialect
    at, key = b.raw(field.name), b.raw(e.key)
    more = []
    if past:
        # The bound on the time alone is what an index or a partition serves: with the OR by itself, PostgreSQL reads the whole period.
        start, end = past.at - d.blur, past.at + d.blur
        lo, hi = _bind(b, start), _bind(b, end)
        from_, to = [f"{at} >= {lo}"], [f"{at} <= {hi}"]
        if d.binds_seconds:  # Oracle: an index on a DATE column serves a time without fractions alone
            from_.append(f"{at} >= {b.bind(start.replace(microsecond=0))}")
            to.append(f"{at} <= {b.bind(end.replace(microsecond=0) + timedelta(seconds=1))}")
        own, before = b.bind(b._value(b.report.field_map[e.key], past.key)), "<" if older else ">"
        after = f"{key} {before} {own} OR {key} IS NULL"  # without a key: shown, and then refused (``place``), not missed
        if d.blur:  # the time of that row as the database has it, which Python has lost
            exact = f"(SELECT min({at}) {b.source()}\nWHERE {key} = {own} AND {' AND '.join([*from_, *to])})"
            after = f"{at} {before} {exact} OR ({at} = {exact} AND ({after}))"
        more = [*(to if older else from_), f"({at} {before} {lo if older else hi} OR {after})"]
    cols = ", ".join(f"{b.col(name)} AS {d.quote(name)}" for name in columns(look.report))
    way = "DESC" if older else "ASC"
    sql = [f"SELECT {cols}", b.source(), look._where(b, field, since, until, more), f"ORDER BY {at} {way}, {key} {way}", d.limit(limit + 1, ordered=True)]
    return Statement("\n".join(sql), b.binds)


# --- what ``yamlboard check`` proves ----------------------------------------------------------------------------------------

# Two periods where no log has a line, inside what every database's timestamps hold (ClickHouse's stop in 2106).
BEFORE, AFTER = datetime(1971, 1, 1), datetime(2100, 1, 1)


def outside(report: Report, dialect: Dialect, params: Mapping[str, Any], at: datetime) -> Statement:
    """A row that the report's own SQL gives for the hour from ``at``, where there is none: any one says that the SQL does not limit its rows to
    the period on that side. With nothing around it, so that it is the SQL that answers."""
    r = period_of(report)
    given = {n: report.param_map[n].typed(at + late) for n, late in ((r.start, timedelta(0)), (r.end, _HOUR))}
    b = _Builder(report.model_copy(update={"rules": ()}), dialect, {**params, **given}, None)  # which could refuse these years
    return Statement(f"SELECT 1 AS {dialect.quote('n')}\n{b.source()}\n{dialect.limit(1)}", b.binds)


def not_told_apart(look: Look) -> Statement:
    """A row when the period has two rows of one instant with the same key, or a row without a key."""
    b, field, since, until = look._begin()
    at, key = b.raw(field.name), b.raw(_explored(look.report).key)
    return Statement(f"SELECT 1 AS {look.dialect.quote('n')}\n{b.source()}\n{look._where(b, field, since, until)}\nGROUP BY {at}, {key}\n"
                     f"HAVING count(*) > 1 OR {key} IS NULL\n{look.dialect.limit(1)}", b.binds)


def params_of(report: Report, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The report's parameters with the period it opens on, where ``params`` gives none."""
    e, r = _explored(report), period_of(report)
    out = dict(params or {})
    if out.get(r.start) is None or out.get(r.end) is None:
        out[r.start], out[r.end] = report.param_map[r.start].period(e.opens_on, False)
    return out
