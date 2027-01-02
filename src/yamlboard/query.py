"""Turn a report and a user's choices into SQL that runs on the source database.

The report's SQL becomes a subquery. Every filter, grouping and measure is checked
against the permissions its field declares before any SQL is written. Values are
always bound, never inlined; identifiers only ever come from the report.

Field names match the SQL's columns ignoring case: ``probe`` asks the database for the
real column names, ``resolve_columns`` maps each field onto one, and the builders quote
that exact name. Output columns always carry the field name as written in the YAML.

Filters combine the same way everywhere: filters on different fields must all match; on one
field, the inclusions (``in``, ``between``, ``period``, ``is_null``, ``contains``) are alternatives and the exclusions
(``not_in``, ``not_between``, ``not_null``, ``not_contains``) all apply. An exclusion keeps NULL rows unless NULL
is one of its values or ``not_null`` is set. ``contains`` matches a text field's values holding a text, ignoring
case. ``period`` is a ``between`` whose value is a name of ``times.PERIODS`` (``last_7_days``), ending now: the name is
kept everywhere, and becomes two bounds when the SQL is written.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as dc_field
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

from yamlboard import region, times
from yamlboard.dialects import Dialect
from yamlboard.formats import PLAIN, Formats
from yamlboard.i18n import known, mark, tr
from yamlboard.rest import ApiSource, Request
from yamlboard.said import Said, under
from yamlboard.schema import (
    _BIND,
    _LITERALS,
    LISTED_ONLY,
    QUANTILES,
    READER_PREFIX,
    Aggregation,
    ChartFormat,
    ChartType,
    CustomAggregation,
    FieldDef,
    FieldType,
    Grain,
    MapMode,
    Match,
    Parameter,
    Report,
    Rule,
    sql_binds,
    value_key,
)

MAX_GROUPS = 10_000
MAX_PAGE = 10_000
MAX_IN_VALUES = 1_000  # far below the bind limits of every supported database
MAX_INTEGER = 10**38  # the 38 digits of the widest whole number of the supported databases
LIST_BIND = "yb_p_"  # those a parameter's values expand into
READER_BIND = "yb_r_"  # the binds a reader value expands into; the run log shows them masked (engine.run)


SEARCH_BIND = "yb_s_"  # the text a reader searches a list with, then its length: the run log says that alone (engine.run)


class NotAllowed(ValueError):
    """The request uses a field in a way the report does not allow."""


class ColumnMismatch(ValueError):
    """The report's fields and its SQL's columns do not match: a name, or what a column holds."""


class InvalidParameters(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


OPS = ("in", "not_in", "between", "not_between", "is_null", "not_null", "contains", "not_contains", "period")
NEGATED = {"not_in": "in", "not_between": "between", "not_null": "is_null", "not_contains": "contains"}


@dataclass(frozen=True)
class Filter:
    field: str
    op: str
    values: tuple[Any, ...] = ()


@dataclass(frozen=True)
class Group:
    field: str
    grain: Grain | None = None


@dataclass(frozen=True)
class Measure:
    field: str = "*"
    aggregation: Aggregation | CustomAggregation = Aggregation.COUNT

    @property
    def alias(self) -> str:
        return "count" if self.field == "*" else f"{self.aggregation.value}_{self.field}"


@dataclass(frozen=True)
class Statement:
    sql: str
    binds: dict[str, Any]


# --- parameters -------------------------------------------------------------


class ReaderValues(tuple):
    """A signed-in reader's values for one ``:reader_<name>`` (access.yml ``reader``), as the board computed them.

    The only way a ``reader_`` parameter gets in: ``coerce_parameters`` refuses that key with any other type, and a
    URL, a form, a saved view or a dashboard file holds strings and lists, never this."""

    __slots__ = ()


def reader_params(values: Mapping[str, Sequence[Any]] | None) -> dict[str, ReaderValues]:
    """The board's reader values (name -> values) as parameters: ``reader_<name>`` -> ``ReaderValues``."""
    return {READER_PREFIX + k: ReaderValues(v) for k, v in (values or {}).items()}


_TYPES = {FieldType.STRING: mark("string"), FieldType.INTEGER: mark("integer"), FieldType.NUMBER: mark("number"),
          FieldType.BOOLEAN: mark("boolean"), FieldType.DATE: mark("date"), FieldType.TIMESTAMP: mark("timestamp")}


def type_name(ftype: FieldType) -> str:
    """A type in a message to the reader."""
    return known(_TYPES[ftype])


def coerce(ftype: FieldType, value: Any) -> Any:
    """A user-entered value as the Python type its field or parameter declares.

    Dates and timestamps follow ``times``: strict ISO-8601 strings, timestamps as naive UTC.
    """
    if value is None or value == "":
        return None
    if ftype is FieldType.DATE:
        return times.parse_date(value)
    if ftype is FieldType.TIMESTAMP:
        return times.parse_timestamp(value)
    if ftype in (FieldType.INTEGER, FieldType.NUMBER):
        try:
            number = int(value) if ftype is FieldType.INTEGER else float(value)
        except OverflowError:  # int() of an infinity, float() of a whole number of hundreds of digits
            raise ValueError("a larger number than a database holds") from None
        if ftype is FieldType.INTEGER and abs(number) >= MAX_INTEGER:
            raise ValueError("a larger number than a database holds")
        return number
    if ftype is FieldType.BOOLEAN:
        return value if isinstance(value, bool) else str(value).strip().lower() in ("true", "1", "yes", "y")
    return str(value)


def typed(of: FieldDef | Parameter, value: Any) -> Any:
    """``coerce`` for a value of a field or a parameter: a day given to an instant is its first instant on the board's clock
    (``time_zone``). Of a parameter that is ``multiple``: a tuple, or None; as text, a JSON list, or one value."""
    if getattr(of, "multiple", False):
        return _several(of, value)
    out = coerce(of.type, value)
    return times.utc(out, of.zone) if of.zone and out is not None and times.is_day(value) else out


def _several(p: Parameter, value: Any) -> tuple[Any, ...] | None:
    if isinstance(value, str):
        try:
            value = found if isinstance(found := json.loads(value), list) else value
        except (ValueError, RecursionError):
            pass  # one value
    if isinstance(value, Mapping):
        raise TypeError("not a list of values")
    given = value if isinstance(value, list | tuple) else (value,)
    if any(isinstance(v, list | tuple | Mapping) for v in given):
        raise TypeError("not a list of values")
    if p.type is FieldType.INTEGER and any(isinstance(v, bool) or isinstance(v, float) and not v.is_integer() for v in given):
        raise ValueError("not a whole number")  # JSON's true, 1.5, NaN and 1e999: int() rounds them, or fails
    return tuple(dict.fromkeys(v for v in (coerce(p.type, v) for v in given) if v is not None)) or None


def coerce_value(ftype: FieldType, value: Any, field: str) -> Any:
    """``coerce`` for a filter value: one that does not fit its field is refused (a forged request, a stale
    settings file), not a crash."""
    try:
        return coerce(ftype, value)
    except (TypeError, ValueError):
        raise NotAllowed(tr("{value} is not a valid {type} for {field}", value=repr(value), type=type_name(ftype), field=repr(field))) from None


def same_as(ftype: FieldType, value: Any) -> Any:
    """``value`` as what it is compared by: a value listed in a report, or picked, and a result's are the same when
    this is, whatever type the database has for its field's (a boolean read as 0 or 1, a number as a Decimal or a text).
    None: an empty one."""
    if value is None or (not isinstance(value, str | bytes) and pd.isna(value)):
        return None
    v = value.item() if hasattr(value, "item") else value
    try:
        if ftype is FieldType.BOOLEAN:
            if isinstance(v, bytes):  # MySQL's bit(1)
                return any(v)
            return coerce(ftype, v) if isinstance(v, str) else v == 1
        if ftype.numeric:
            if isinstance(v, str):
                v = coerce(ftype, v)
            return int(v) if v == int(v) else float(v)
    except (TypeError, ValueError, ArithmeticError):
        pass  # not of its field's type: compared as text
    return value_key(int(v) if isinstance(v, float) and v.is_integer() else v)


def search_filter(field: FieldDef, text: str, fm: Formats = PLAIN) -> Filter:
    """The filter a search typed on ``field`` means: a text field's values containing it; on a number or a date,
    the value (a date: that whole day), or a range: ``a..b``, ``>=a``, ``<=b``, bounds included. A number may
    hold spaces between its thousands and a decimal comma (``1 234,5``), and is read as ``fm`` writes it. Refused if it does
    not fit the field."""
    text = text.strip()
    if field.type is FieldType.STRING:
        return Filter(field.name, "contains", (text,))

    def value(t: str) -> Any:
        t = t.strip()
        if field.type.numeric:
            t = fm.typed(t)
        if field.type is FieldType.TIMESTAMP:  # a day, the whole of it: see _between
            return coerce_value(FieldType.DATE, t, field.name)
        return coerce_value(field.type, t, field.name)

    if field.type is FieldType.BOOLEAN or not text:
        return Filter(field.name, "in", (value(text),))
    if ".." in text:
        lo, hi = text.split("..", 1)
        return Filter(field.name, "between", (value(lo) if lo.strip() else None, value(hi) if hi.strip() else None))
    if text.startswith(">="):
        return Filter(field.name, "between", (value(text[2:]), None))
    if text.startswith("<="):
        return Filter(field.name, "between", (None, value(text[2:])))
    v = value(text)
    return Filter(field.name, "between", (v, v)) if field.type.temporal else Filter(field.name, "in", (v,))


PERIODS = {Grain.MINUTE: pd.Timedelta(minutes=1), Grain.HOUR: pd.Timedelta(hours=1), Grain.DAY: pd.Timedelta(days=1),
           Grain.WEEK: pd.Timedelta(days=7), Grain.MONTH: pd.DateOffset(months=1),
           Grain.QUARTER: pd.DateOffset(months=3), Grain.YEAR: pd.DateOffset(years=1)}


def _after(start: datetime, grain: Grain) -> datetime | None:
    """The first instant after the period that starts at ``start``; None for that of 9999-12-31, the last day there is."""
    step = PERIODS[grain]
    try:
        # Not pandas' for a duration: pandas 2 cannot add one to a date of the year 1.
        return start + step.to_pytimedelta() if isinstance(step, pd.Timedelta) else (pd.Timestamp(start) + step).to_pydatetime()
    except (ValueError, OverflowError):
        if start.year < date.max.year:
            raise
        return None


def pick_filter(field: FieldDef, value: Any, grain: Grain | None = None) -> Filter:
    """The filter a click on a chart means: its value, empty values for None, or the whole period that starts at
    ``value`` when the date field is grouped by ``grain`` (a month: its first to its last day)."""
    if value is None:
        return Filter(field.name, "is_null")
    if not field.type.temporal:
        return Filter(field.name, "in", (value,))
    start = pd.Timestamp(value)
    start = start.tz_convert("UTC").tz_localize(None) if start.tzinfo else start  # naive UTC, as the queries bind
    if grain is None:
        return Filter(field.name, "in", (start.to_pydatetime(),))
    first, after = start.to_pydatetime(), _after(start.to_pydatetime(), grain)
    last = after - timedelta(microseconds=1) if after else times.day_end(date.max, None)
    if grain in (Grain.MINUTE, Grain.HOUR):  # a timestamp's own bounds, the last microsecond of the period
        return Filter(field.name, "between", (first, last))
    # Whole days: a timestamp field keeps the whole of its last one (see _between).
    return Filter(field.name, "between", (first.date(), last.date()))


def period_names(ftype: FieldType) -> tuple[str, ...]:
    """The periods a ``period`` filter takes on a field of this type: none but on a date."""
    return tuple(times.PERIODS) if ftype is FieldType.TIMESTAMP else times.DAY_PERIODS if ftype is FieldType.DATE else ()


def dated(field: FieldDef, f: Filter) -> Filter:
    """``f`` with a period's two bounds, as of now, in place of its name."""
    if f.op != "period":
        return f
    return Filter(f.field, "between", field.period(f.values[0], field.type is FieldType.DATE))


def within_period(field: FieldDef, pick: Filter, filters: Sequence[Filter]) -> Filter:
    """A click's dates (``pick_filter``) cut to the period the field is filtered on, if any: the first month of the
    last 7 days has only the days its bar shows."""
    period = next((dated(field, f) for f in filters if f.field == pick.field and f.op == "period"), None)
    if period is None or pick.op != "between":
        return pick
    (lo, hi), (first, last) = pick.values, period.values
    if field.type is FieldType.TIMESTAMP and times.is_day(lo):  # whole days, against instants
        start, end = times.day_start(lo, field.zone), times.day_end(hi, field.zone)
    else:
        start, end = lo, hi
    lo, hi = first if start < first else lo, last if end > last else hi
    if times.is_day(lo) != times.is_day(hi):  # one kind for both bounds, as a filter's chip and its link keep them
        lo = start if times.is_day(lo) else lo
        hi = end - timedelta(microseconds=1) if times.is_day(hi) else hi
    return Filter(pick.field, "between", (lo, hi))


def coerce_parameters(report: Report, raw: Mapping[str, Any],
                      reader: Mapping[str, Sequence[Any]] | None = None) -> dict[str, Any]:
    """The report's parameters, typed and checked against ``required`` and its rules; then the signed-in reader's
    values the report binds, from ``reader`` (name -> values) or already in ``raw`` as ``ReaderValues``.

    A report binding a reader value that neither gives is refused (``NotAllowed``): it never runs for all rows."""
    trusted = {k: v for k, v in raw.items() if k.startswith(READER_PREFIX) and isinstance(v, ReaderValues)}
    raw = {k: v for k, v in raw.items() if k not in trusted}  # any other reader_ key is refused below, as unknown
    trusted.update(reader_params(reader))
    values: dict[str, Any] = {}
    problems: list[str] = []
    for p in report.parameters:
        try:
            values[p.name] = typed(p, raw.get(p.name, p.default))
        except (TypeError, ValueError):
            problems.append(tr("{parameter}: {value} is not a valid {type}", parameter=p.title,
                               value=repr(raw.get(p.name, p.default)), type=type_name(p.type))
                            + (" (ISO-8601)" if p.type.temporal and p._board else " (ISO-8601, UTC)" if p.type.temporal else ""))
            values[p.name] = None
            continue
        if p.required and values[p.name] is None:
            problems.append(tr("{parameter} is required", parameter=p.title))
    unknown = set(raw) - set(values)
    problems += [tr("{parameter}: at most {n} values", parameter=p.title, n=MAX_IN_VALUES) for p in report.parameters
                 if p.multiple and len(values[p.name] or ()) > MAX_IN_VALUES]
    if unknown:
        problems.append(f"unknown parameters: {', '.join(sorted(unknown))}")
    if not problems:
        problems += check_rules(report, values)
    if problems:
        raise InvalidParameters(problems)
    missing = [n for n in report.reader_values if READER_PREFIX + n not in trusted]
    if missing:
        raise NotAllowed(f"this report shows each signed-in reader their own rows ({', '.join(missing)}): "
                         "it needs the board's sign-in (access.yml)")
    if long := [n for n in report.reader_values if len(trusted[READER_PREFIX + n]) > MAX_IN_VALUES]:
        raise NotAllowed(f"more than {MAX_IN_VALUES} values for the reader value(s) {', '.join(long)}: "
                         "access.yml gives this account too many")
    for n in report.reader_values:
        values[READER_PREFIX + n] = trusted[READER_PREFIX + n]
    return values


def _is_list(name: str, value: Any) -> bool:
    """Whether a bind is a list, which the driver never gets as it is: a reader's values, a ``multiple`` parameter's."""
    return name.startswith(READER_PREFIX) or isinstance(value, tuple)


def expanded(sql: str, binds: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """``sql``, written by an author and run as it is, and its ``binds``, with one bind per value of each list."""
    out = {k: v for k, v in binds.items() if not _is_list(k, v)}
    return _expand(sql, {k: v for k, v in binds.items() if k not in out}, out), out


def _expand(sql: str, binds: Mapping[str, Any], out: dict[str, Any]) -> str:
    """``sql`` with each list of ``binds`` turned into one bind per value (``:yb_r_x_0, :yb_r_x_1`` for ``:reader_x``, ``:yb_p_x_0`` for a
    parameter) put in ``out``, or ``NULL`` for none: ``IN (NULL)`` is true for no row on every database, so a reader without values gets no
    rows. String literals and comments are left as they are."""

    def code(part: str) -> str:
        def one(m: re.Match[str]) -> str:
            name = m.group(1)
            if name not in binds and not name.startswith(READER_PREFIX):
                return m.group(0)
            values = binds[name]
            if not values:
                return "NULL"
            start = f"{READER_BIND}{name.removeprefix(READER_PREFIX)}" if name.startswith(READER_PREFIX) else f"{LIST_BIND}{name}"
            names = [f"{start}_{i}" for i in range(len(values))]
            out.update(zip(names, values, strict=True))
            return ", ".join(":" + n for n in names)

        return _BIND.sub(one, part)

    pieces, last = [], 0
    for m in _LITERALS.finditer(sql):
        pieces += [code(sql[last:m.start()]), m.group(0)]
        last = m.end()
    return "".join([*pieces, code(sql[last:])])


def _bound(p: Parameter, value: Any) -> Any:
    """A min or max as its parameter compares: a date or timestamp parsed, a number as written (2.5 stays 2.5)."""
    return typed(p, value) if p.type.temporal else value


def check_rules(report: Report, values: dict[str, Any]) -> list[str]:
    """What breaks the report's rules in ``values``; a rule on a parameter not in ``values`` is skipped."""
    params = report.param_map
    problems = []
    held = {name: v if isinstance(v, tuple) else (v,) for name, v in values.items()}
    for r, v in [(rule, v) for rule in report.rules for v in held.get(rule.param, ())]:
        name = params[r.param].title
        if v is None:
            continue
        if r.rule in (Rule.MAX_DAYS, Rule.MAX_HOURS):
            other = values.get(r.other) if r.other else None
            if other is None:
                continue
            if isinstance(v, datetime) is not isinstance(other, datetime):  # the schema refuses mixed ends
                v, other = times.parse_timestamp(v), times.parse_timestamp(other)
            p = params[r.param]
            if r.rule is Rule.MAX_DAYS and p.zone:  # days of the board's clock: one has 23 or 25 hours
                v, other = times.wall(v, p.zone), times.wall(other, p.zone)
            if other < v:
                problems.append(tr("{parameter} must not be after {other}", parameter=name, other=params[r.other].title))
            limit = timedelta(days=r.value) if r.rule is Rule.MAX_DAYS else timedelta(hours=r.value)
            if other - v > limit:
                about = {"parameter": name, "other": params[r.other].title, "n": r.value}
                problems.append(tr("{parameter} to {other} spans more than {n} day(s)", **about) if r.rule is Rule.MAX_DAYS else
                                tr("{parameter} to {other} spans more than {n} hour(s)", **about))
        elif r.rule is Rule.MIN and v < _bound(params[r.param], r.value):
            problems.append(tr("{parameter} must be at least {value}", parameter=name, value=r.value))
        elif r.rule is Rule.MAX and v > _bound(params[r.param], r.value):
            problems.append(tr("{parameter} must be at most {value}", parameter=name, value=r.value))
        elif r.rule is Rule.MIN_LENGTH and len(str(v)) < r.value:
            problems.append(tr("{parameter} must be at least {n} characters", parameter=name, n=r.value))
        elif r.rule is Rule.MAX_LENGTH and len(str(v)) > r.value:
            problems.append(tr("{parameter} must be at most {n} characters", parameter=name, n=r.value))
        elif r.rule is Rule.PATTERN and not re.fullmatch(str(r.value), str(v)):
            problems.append(tr("{parameter} does not match {pattern}", parameter=name, pattern=r.value))
    return list(dict.fromkeys(problems))


# --- where a report's statements run ----------------------------------------


@dataclass(frozen=True)
class SourceQuery:
    """What loads one source of a joined report: its statement on its own datasource, its values in ``binds``."""

    name: str  # the table it becomes
    datasource: str
    url: str
    sql: str
    binds: tuple[tuple[str, Any], ...]
    types: tuple[tuple[str, FieldType], ...]
    max_rows: int


@dataclass(frozen=True)
class ApiQuery:
    """What loads one source that is an API: its request, and the values of its ``binds``, a reader's as a tuple."""

    name: str
    datasource: str
    source: ApiSource | None = dc_field(repr=False)  # None: only shown (`yamlboard sql`)
    # The datasource with its secrets, by ``ApiSource.identity``: neither its repr nor Streamlit's hash tells two apart.
    identity: str
    request: Request
    binds: tuple[tuple[str, Any], ...]
    types: tuple[tuple[str, FieldType], ...]
    max_rows: int


@dataclass(frozen=True)
class Under:
    """What a joined report's rows are loaded and kept under, when the versions of its data are known (``sources.engine_at``)."""

    numbers: tuple[tuple[Any, int], ...]  # of each version, by what tells it from another (``versions``)
    seconds: int  # the most they are reused
    after: int = 0  # the reader's last refresh, in ns since the epoch: rows read before are not for them
    from_ready: bool = False  # ``seconds`` count from when they are there, not asked for: a report on request, whose load can last longer
    day: tuple[Any, ...] = ()  # that of the board and that of its databases: a source's SQL can read it


@dataclass(frozen=True)
class Joined:
    """The rows a joined report's statements read: every source's statement, with one reader's values.

    Two are the same rows only when all of it is equal: this is what keeps a reader's rows from another
    (``sources.engine_at``)."""

    sources: tuple[SourceQuery | ApiQuery, ...]
    # When it was asked for: the cache's seconds, the number of the slot of that length, and the session's last refresh
    # in that slot, else 0 (``board.cache_key``). None: outside the board.
    slot: tuple[int, int, int] | None = None
    under: Under | None = None  # in place of ``slot``

    @property
    def key(self) -> tuple[str, ...]:
        """Equal only for the same statements on the same values, each compared with its type (``1`` is not ``True``)."""
        return tuple(repr(s) for s in self.sources)


Place = str | Joined


def place(report: Report, url: str | Mapping[str, str | ApiSource], params: Mapping[str, Any]) -> Place:
    """Where the report's statements run with these parameters, for ``sources.engine_at``: ``url``, or, for a report
    with ``sources``, their statements and requests; ``url`` is then each one's, by table name (``Workspace.url``).

    ``params`` are checked as for any statement: a source binding a reader value not given is refused."""
    if isinstance(url, str):
        if report.sources:
            raise ValueError(f"report {report.id!r} joins several datasources: it does not run on one")
        return url
    values = coerce_parameters(report, params)
    out = []
    for name, source in report.sources.items():
        used, types = source.binds, tuple(source.types.items())
        if source.request is not None:
            api = url[name] if isinstance(url[name], ApiSource) else None
            given = {k: values[k] for k in used} | source.request.days(times.today(report.time_zone), report.time_zone)
            if source.request.flux is not None and report.time_zone:  # Flux has no day: its first instant, the board's
                given = {k: times.day_start(v, report.time_zone) if isinstance(v, date) and not isinstance(v, datetime) else v
                         for k, v in given.items()}
            out.append(ApiQuery(name, source.datasource, api, api.identity if api else "", source.request,
                                tuple(sorted(given.items(), key=lambda v: v[0])), types, source.max_rows))
            continue
        sql, binds = expanded(source.sql.strip().rstrip(";").rstrip(), {k: v for k, v in values.items() if k in used})
        out.append(SourceQuery(name, source.datasource, url[name], sql, tuple(sorted(binds.items())),
                               types, source.max_rows))
    return Joined(tuple(out))


# --- column names -----------------------------------------------------------


class ZonedColumn(str):
    """The name of a column with a time zone that the driver drops, or in which the database would count its periods
    (``Dialect.zoned``): the database converts its values to UTC before they are read or grouped."""

    __slots__ = ()


# What names columns after the data: a pivot; DuckDB's COLUMNS(…), which renames by a pattern, and query(…), whose text can be any of them.
_NAMING = re.compile(r"""pivot|\b(columns|query|query_table)\b"?\s*(\(|/\*|--)""", re.IGNORECASE)


def _names_from_data(report: Report) -> bool:
    """Whether the names of the columns can depend on the rows: with those, or an API's answer whose columns are not chosen."""
    return any(_NAMING.search(sql) for sql in (report.sql, *(s.sql for s in report.sources.values() if s.sql))) or any(
        s.request is not None and not s.request.columns for s in report.sources.values())


def resolve_columns(report: Report, actual: Sequence[str]) -> dict[str, str]:
    """Each field's column in the SQL result, matched ignoring case. A ``ZonedColumn`` stays one."""
    by_lower: dict[str, list[str]] = {}
    for col in actual:
        by_lower.setdefault(col.lower(), []).append(col)
    resolved, missing, ambiguous = {}, [], []
    for name in report.field_map:
        found = by_lower.get(name.lower(), [])
        if len(found) == 1:
            resolved[name] = found[0]
        elif found:
            ambiguous.append(f"{name} ({', '.join(found)})")
        else:
            missing.append(name)
    problems = ([f"fields not in the SQL result: {', '.join(missing)}"] if missing else []) + (
        [f"fields matching several columns: {'; '.join(ambiguous)}"] if ambiguous else []
    )
    if problems:
        places = {f.name: ("result_columns", i, "name") for i, f in enumerate(report.fields)}
        # An answer in JSON never lists the columns: a name can be a cell. Where the SQL makes names of the rows, neither does it say
        # which fields are missing: a report with a field for each name that there can be would read the cell so. ``unnamed`` is for
        # an assistant, which is never told: the first line of a file can hold cells too.
        unnamed = Said("a field is not in the SQL result, or matches several of its columns. Their names can come from the data, so it is "
                       "not said which. `yamlboard check` without `--format json` says it", ("result_columns",))
        if _names_from_data(report):
            parts = [unnamed]
        else:
            parts = [Said(f"field {n!r} is not in the SQL result", places[n]) for n in missing]
            parts += [Said(f"field {n!r} matches several columns of the SQL result", places[n])
                      for n in (a.partition(" (")[0] for a in ambiguous)]
        error = ColumnMismatch(Said(f"report {report.id!r}: " + "; ".join(problems), parts=parts))
        error.unnamed = unnamed  # type: ignore[attr-defined]
        raise error
    return resolved


def numbers(report: Report, df: pd.DataFrame, measures: Sequence[Measure], columns: Sequence[str] = ()) -> pd.DataFrame:
    """``df``, a result, with each measure's column as numbers: PostgreSQL returns the sum and avg of integers as
    NUMERIC, which pandas keeps as Decimal objects. ``columns``: those of its first measure, where they do not have its
    alias (a map's, a graph's); one the result lacks is left out. A database may hold a text in a column that the report
    declares a number (SQLite in any column, the others in a text column): a ColumnMismatch, which names the field and
    never the value."""
    named = [(measures[0], c) for c in columns] if columns else [(m, m.alias) for m in measures]
    out = {}
    for m, column in named:
        if column not in df:
            continue
        try:
            out[column] = pd.to_numeric(df[column])
        except (TypeError, ValueError):
            raise ColumnMismatch(_not_numbers(report, m)) from None
    return df.assign(**out)


def ordered(report: Report, df: pd.DataFrame, field: str) -> pd.DataFrame:
    """``df`` in the order of ``field``'s values, the empty one last. Numbers and texts in one column have no order: a
    ColumnMismatch as ``numbers``'s, when the report declares the field a number."""
    try:
        return df.sort_values(field, na_position="last", kind="stable")
    except TypeError:
        if not report.field_map[field].type.numeric:
            raise
        raise ColumnMismatch(_not_numbers(report, Measure(field))) from None


def _not_numbers(report: Report, m: Measure) -> Said:
    said = f"report {report.id!r}: "
    if m.aggregation in report.aggregations:
        declared = report.aggregations[m.aggregation]
        return under(said, f"`aggregations.{m.aggregation.value}` ({declared.function}) returned a value that is not a number on "
                           f"{m.field!r}: use a function that returns one, or leave it out of the field's `measures`",
                     "aggregations", m.aggregation.value)
    place = next(i for i, f in enumerate(report.fields) if f.name == m.field and not f.exclude)
    return under(said, f"the field {m.field!r} is declared `type: {report.field_map[m.field].type.value}`, but its column holds a "
                       "value that is not a number. In the report's SQL, turn the column into a number (a cast, or NULL where it is "
                       "not one), or declare the field `type: string`, without the measures that need a number",
                 "result_columns", place, "type")


# --- permission checks ------------------------------------------------------


def _field(report: Report, name: str) -> FieldDef:
    try:
        return report.field_map[name]
    except KeyError:
        raise NotAllowed(f"{name!r} is not a field of report {report.id!r}") from None


def _check_filter(report: Report, f: Filter) -> FieldDef:
    field = _field(report, f.field)
    if not field.filterable:
        raise NotAllowed(f"{field.name!r} is not filterable")
    if f.op not in OPS:
        raise NotAllowed(f"unknown filter operator {f.op!r} (allowed: {', '.join(OPS)})")
    if NEGATED.get(f.op, f.op) == "is_null":
        if f.values:
            raise NotAllowed(f"{f.op} on {field.name!r} takes no value, got {len(f.values)}")
    elif NEGATED.get(f.op, f.op) == "contains":
        if field.type is not FieldType.STRING:
            raise NotAllowed(f"{f.op} needs a text field, {field.name!r} is {field.type.value}")
        if len(f.values) != 1 or not isinstance(f.values[0], str) or not f.values[0]:
            raise NotAllowed(f"{f.op} on {field.name!r} takes one non-empty text")
    elif f.op == "period":
        names = period_names(field.type)
        if not names:
            raise NotAllowed(f"period needs a date or timestamp field, {field.name!r} is {field.type.value}")
        if len(f.values) != 1 or f.values[0] not in names:
            raise NotAllowed(f"period on {field.name!r} takes one of {', '.join(names)}, got "
                             f"{', '.join(map(str, f.values)) or 'nothing'}")
    elif NEGATED.get(f.op, f.op) == "between":
        if len(f.values) != 2:
            raise NotAllowed(f"{f.op} on {field.name!r} takes 2 values, got {len(f.values)}")
        if all(v is None or v == "" for v in f.values):
            raise NotAllowed(f"{f.op} on {field.name!r} needs at least one bound")
    elif not f.values:
        raise NotAllowed(f"{f.op} on {field.name!r} needs at least one value")
    return field


def _check_group(report: Report, g: Group, axis: str) -> FieldDef:
    field = _field(report, g.field)
    if not getattr(field, f"groupable_{axis}"):
        raise NotAllowed(f"{field.name!r} cannot be grouped on {axis}")
    if g.grain is not None and g.grain not in field.grains:
        allowed = ", ".join(x.value for x in field.grains) or "none"
        raise NotAllowed(f"{field.name!r} cannot be grouped by {g.grain.value} (allowed: {allowed})")
    return field


def _check_measure(report: Report, m: Measure) -> None:
    if m.field == "*":
        if m.aggregation is not Aggregation.COUNT:
            raise NotAllowed(f"'*' only supports count, not {m.aggregation.value}")
        return
    field = _field(report, m.field)
    if m.aggregation not in field.measures or (  # a declared name, whatever built the measure
            not isinstance(m.aggregation, Aggregation) and m.aggregation not in report.aggregations):
        raise NotAllowed(f"{m.aggregation.value} of {field.name!r} is not allowed")


# --- SQL --------------------------------------------------------------------


def _union(values: Any) -> list[Any]:
    """The values once each, in first-seen order."""
    return list(dict.fromkeys(values))


class _Builder:
    def __init__(
        self, report: Report, dialect: Dialect, params: Mapping[str, Any], columns: Mapping[str, str] | None
    ):
        self.report = report
        self.d = dialect
        self.columns = columns
        self.binds: dict[str, Any] = coerce_parameters(report, params)
        # The lists never go to the driver as they are: ``source`` expands them, one bind per value.
        self.lists = {k: self.binds.pop(k) for k, v in list(self.binds.items()) if _is_list(k, v)}
        self._n = 0

    def raw(self, name: str) -> str:
        """The column of field ``name``: its resolved name, quoted, or else the name as the SQL folds it."""
        return self.d.column(self.d.quote(self.columns[name]) if self.columns else self.d.ref(name))

    def col(self, name: str) -> str:
        """The value of field ``name``: its column, in UTC when it is a ``ZonedColumn``. A comparison or a
        sort takes ``raw``: the database does those on the instant, and an index on the column can serve."""
        raw = self.raw(name)
        return self.d.in_utc(raw) if self.columns and isinstance(self.columns[name], ZonedColumn) else raw

    def bind(self, value: Any) -> str:
        name = f"yb_{self._n}"
        self._n += 1
        self.binds[name] = value
        return f":{name}"

    def source(self) -> str:
        base = self.report.sql.strip().rstrip(";").rstrip()
        if self.lists:
            base = _expand(base, self.lists, self.binds)
        return f"FROM (\n{base}\n) yb_base"

    def where(self, filters: Sequence[Filter]) -> str:
        """The report's field-bound ranges, then the user's filters, grouped by field."""
        clauses = self._range_clauses()
        by_field: dict[str, tuple[FieldDef, list[Filter]]] = {}
        for f in filters:
            field = _check_filter(self.report, f)
            by_field.setdefault(field.name, (field, []))[1].append(dated(field, f))
        for field, fs in by_field.values():
            clauses += self._field_clauses(field, fs)
        return "WHERE " + "\n  AND ".join(clauses) if clauses else ""

    def _range_clauses(self) -> list[str]:
        """``ranges`` with a ``field``: the parameters applied to that field, not written in the SQL."""
        clauses = []
        for r in self.report.ranges:
            if r.field is None:
                continue
            field, params = self.report.field_map[r.field], self.report.param_map
            lo, hi = (_across(params[p], field, self.binds.get(p)) for p in (r.start, r.end))
            if lo is not None or hi is not None:
                clauses.append(self._between(field, lo, hi, negate=False))
        return clauses

    def _field_clauses(self, field: FieldDef, filters: list[Filter]) -> list[str]:
        """One OR group for the inclusions, one clause per kind of exclusion."""
        # is_null / not_null are NULL added to the inclusions / exclusions.
        include_values = _union([v for f in filters if f.op == "in" for v in f.values]
                                + [None for f in filters if f.op == "is_null"])
        exclude_values = _union([v for f in filters if f.op == "not_in" for v in f.values]
                                + [None for f in filters if f.op == "not_null"])
        for values in (include_values, exclude_values):
            if len(values) > MAX_IN_VALUES:
                raise NotAllowed(f"at most {MAX_IN_VALUES} values in one filter on {field.name!r}")
        alternatives = [self._in(field, include_values, negate=False)] if include_values else []
        alternatives += [self._between(field, *f.values, negate=False) for f in filters if f.op == "between"]
        alternatives += [self._contains(field, f.values[0], negate=False) for f in filters if f.op == "contains"]
        clauses = []
        if alternatives:
            clauses.append(alternatives[0] if len(alternatives) == 1 else "(" + " OR ".join(alternatives) + ")")
        if exclude_values:
            clauses.append(self._in(field, exclude_values, negate=True))
        clauses += [self._between(field, *f.values, negate=True) for f in filters if f.op == "not_between"]
        clauses += [self._contains(field, f.values[0], negate=True) for f in filters if f.op == "not_contains"]
        return clauses

    def _contains(self, field: FieldDef, text: str, negate: bool) -> str:
        """The values holding ``text``, ignoring case; its ``%`` and ``_`` are plain characters. Negated, NULL rows
        are kept, as by every exclusion."""
        match = self.d.contains(self.col(field.name), self.bind(f"%{self._plain(text)}%"))
        return f"({self.col(field.name)} IS NULL OR NOT {match})" if negate else match

    def _plain(self, text: str) -> str:
        """``text`` in a LIKE pattern, where none of its characters stands for others."""
        return re.sub(f"([{re.escape(self.d.like_specials)}])", r"\\\1", text)

    def typed(self, searched: Mapping[str, Match], text: str) -> str:
        """The rows whose ``searched`` columns have ``text``, in any one of them."""
        def bind(pattern: str) -> str:
            name = f"{SEARCH_BIND}{len(text)}_{self._n}"
            self._n += 1
            self.binds[name] = pattern
            return f":{name}"

        plain = self._plain(text)
        found = [self.d.starts(self.col(c), bind(f"{plain}%")) if how is Match.START else self.d.contains(self.col(c), bind(f"%{plain}%"))
                 for c, how in searched.items()]
        return found[0] if len(found) == 1 else "(" + " OR ".join(found) + ")"

    @staticmethod
    def _value(field: FieldDef, value: Any) -> Any:
        """A filter's value as its column holds it."""
        out = coerce_value(field.type, value, field.name)
        return times.utc(out, field.zone) if field.zone and out is not None and times.is_day(value) else out

    def _in(self, field: FieldDef, raw: Sequence[Any], negate: bool) -> str:
        col = self.raw(field.name)
        # '' is a value of a text column, picked from its values: only a typed field reads it as empty.
        values = _union(v if v == "" and field.type is FieldType.STRING else self._value(field, v)
                        for v in raw)
        present = [v for v in values if v is not None]
        has_null = len(present) < len(values)
        listed = f"({', '.join(self.bind(v) for v in present)})"
        if not negate:
            parts = ([f"{col} IN {listed}"] if present else []) + ([f"{col} IS NULL"] if has_null else [])
            return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"
        if not present:
            return f"{col} IS NOT NULL"
        # NULL NOT IN (...) is never true: say what NULL rows do.
        if has_null:
            return f"({col} NOT IN {listed} AND {col} IS NOT NULL)"
        return f"({col} IS NULL OR {col} NOT IN {listed})"

    def _between(self, field: FieldDef, lo: Any, hi: Any, negate: bool) -> str:
        """``col BETWEEN lo AND hi``, bounds included, either one optional.

        A timestamp field given a date as its upper bound keeps the whole of that day:
        ``col < day + 1``, since ``col <= day`` stops at midnight. So does a date field where the database's dates
        have a time of day (Oracle).
        """
        col = self.raw(field.name)
        date_type = field.type is FieldType.DATE
        whole_day = hi is not None and hi != "" if date_type and self.d.timed_dates else (
            field.type is FieldType.TIMESTAMP and times.is_day(hi))
        lo = self._value(field, lo)
        hi = coerce_value(FieldType.DATE, hi, field.name) if whole_day else self._value(field, hi)
        if lo is not None and hi is not None and lo > (times.day_start(hi, field.zone) if whole_day and not date_type else hi):
            raise NotAllowed(f"between on {field.name!r}: {lo} is after {hi}")
        before = "<" if whole_day and hi < date.max else "<="  # 9999-12-31 has no day after: up to its last instant
        # A period's last microsecond, where it would lose its fractions: before the next period, and not `<=` its last second.
        up_to_next = (self.d.binds_seconds and isinstance(hi, datetime) and hi.microsecond == 999999
                      and hi < times.day_end(date.max, None))
        if up_to_next:
            before, hi = "<", hi + timedelta(microseconds=1)
        if whole_day:
            hi = hi + timedelta(days=1) if date_type and hi < date.max else times.day_end(hi, field.zone)
        if lo is not None and hi is not None and not whole_day and not up_to_next:
            expr = f"{col} BETWEEN {self.bind(lo)} AND {self.bind(hi)}"
        else:
            parts = ([f"{col} >= {self.bind(lo)}"] if lo is not None else []) + (
                [f"{col} {before} {self.bind(hi)}"] if hi is not None else [])
            expr = " AND ".join(parts)
        if negate:
            return f"({col} IS NULL OR NOT ({expr}))"
        return f"({expr})" if " AND " in expr and "BETWEEN" not in expr else expr

    def _span(self, field: FieldDef, filters: Sequence[Filter]) -> tuple[datetime | None, datetime | None]:
        """Between which instants the statement's own WHERE keeps ``field``, with a day to spare on both sides: "now" may
        pass a minute between here and there. None: open. Only what is written on that field: a range in the report's SQL
        may be on another one. An empty value is in no period, whatever the clock."""
        params = self.report.param_map
        spans = [tuple(_instant(_across(params[p], field, self.binds.get(p)), end, field.zone) for p, end in ((r.start, False), (r.end, True)))
                 for r in self.report.ranges if r.field == field.name]
        kept = []  # alternatives: together, from the first start to the last end
        for f in filters:
            if f.field != field.name or f.op not in ("in", "between", "period"):
                continue
            f = dated(field, f)
            values = [f.values] if f.op == "between" else [(v, v) for v in f.values if v not in (None, "")]
            kept += [tuple(_instant(None if v == "" else v, end, field.zone) for v, end in zip(pair, (False, True), strict=True))
                     for pair in values]
        if kept:
            spans.append((None if any(lo is None for lo, _ in kept) else min(lo for lo, _ in kept),
                          None if any(hi is None for _, hi in kept) else max(hi for _, hi in kept)))
        day = timedelta(days=1)
        lo, hi = max((lo for lo, _ in spans if lo), default=None), min((hi for _, hi in spans if hi), default=None)
        first, end = times.ENDS  # a day before or after is not always a date there, and no clock is
        return (lo - day if lo and lo >= first else None), (hi + day if hi and hi < end else None)

    def group_expr(self, g: Group, filters: Sequence[Filter] = ()) -> str:
        """The period of ``g``. ``filters``: those of the statement, which say what clock changes its SQL needs to hold."""
        col = self.col(g.field)
        if not g.grain:
            return col
        if g.grain is Grain.WEEK and (why := no_weeks(self.report, self.d)):
            raise NotAllowed(why)
        field = _field(self.report, g.field)
        if why := no_zone(field, self.d, g.grain):
            raise NotAllowed(why)
        return self.d.bucket(g.grain, col, field.type, self.report.first_day,
                             times.shifts(field.zone, g.grain, *self._span(field, filters)) if field.zone else ())

    def measure_expr(self, m: Measure) -> str:
        if m.aggregation in QUANTILES and not self.d.has_median:
            raise NotAllowed(f"{m.aggregation.value} is not available on {self.d.name}")
        if m.field == "*":
            return self.d.aggregate(m.aggregation, "*")
        if not isinstance(m.aggregation, Aggregation):
            if not self.d.has_functions:
                raise NotAllowed(f"{m.aggregation!s}: a report's own aggregations are not available on {self.d.name}")
            return self.d.custom_aggregate(self.report.aggregations[m.aggregation].function, self.col(m.field))
        integer = _field(self.report, m.field).type is FieldType.INTEGER
        return self.d.aggregate(m.aggregation, self.col(m.field), integer=integer)


def aggregate(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    filters: Sequence[Filter] = (),
    rows: Sequence[Group] = (),
    columns: Sequence[Group] = (),
    measures: Sequence[Measure] = (Measure(),),
    limit: int = MAX_GROUPS,
    columns_map: Mapping[str, str] | None = None,
) -> Statement:
    """One row per group: ``rows`` then ``columns`` as keys, one column per measure."""
    groups = [(g, "rows") for g in rows] + [(g, "columns") for g in columns]
    for g, axis in groups:
        _check_group(report, g, axis)
    names = [g.field for g, _ in groups]
    if len(set(names)) < len(names):
        raise NotAllowed("a field can be grouped only once")
    if not measures:
        raise NotAllowed("at least one measure is needed")
    for m in measures:
        _check_measure(report, m)
    if not 0 < limit <= MAX_GROUPS + 1:
        raise NotAllowed(f"limit must be between 1 and {MAX_GROUPS + 1}")

    b = _Builder(report, dialect, params, columns_map)
    keys = [b.group_expr(g, filters) for g, _ in groups]
    select = [f"{k} AS {dialect.quote(g.field)}" for k, (g, _) in zip(keys, groups, strict=True)]
    select += [f"{b.measure_expr(m)} AS {dialect.quote(m.alias)}" for m in measures]
    sql = [f"SELECT {', '.join(select)}", b.source(), b.where(filters)]
    if keys:
        sql += [f"GROUP BY {', '.join(keys)}", f"ORDER BY {', '.join(dialect.asc_group(k) for k in keys)}"]
    elif any(not isinstance(m.aggregation, Aggregation) for m in measures):
        # One row, whatever the function is: without it, one that does not aggregate would return a row per row.
        sql.append("HAVING count(*) >= 0")
    sql.append(dialect.limit(limit, ordered=bool(keys)))
    return Statement("\n".join(s for s in sql if s), b.binds)


def try_aggregation(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    name: str,
    columns_map: Mapping[str, str] | None = None,
    rows: bool = True,
) -> Statement:
    """What ``yamlboard check`` runs for one of the report's ``aggregations``: over each field that offers it, beside a
    row count, which a function that does not aggregate cannot stand next to. ``rows=False``: on none, which the
    database still refuses for a function that is missing or not the login's to run."""
    b = _Builder(report, dialect, params, columns_map)
    measures = [Measure(f.name, CustomAggregation(name)) for f in report.field_map.values() if name in f.measures]
    select = [f"count(*) AS {dialect.quote('yb_n')}"]
    select += [f"{b.measure_expr(m)} AS {dialect.quote(f'yb_{i}')}" for i, m in enumerate(measures)]
    return Statement("\n".join([f"SELECT {', '.join(select)}", b.source(), *([] if rows else ["WHERE 1 = 0"])]), b.binds)


def aggregation_problem(report: Report, name: str, result: pd.DataFrame) -> str | None:
    """What is wrong with ``try_aggregation``'s result: not what the report says the function returns."""
    if len(result) != 1:
        return Said(f"returned {len(result)} rows, not one: it is not an aggregate", bare="did not return one row: it is not an aggregate")
    returns = report.aggregations[name].returns
    for value in result.iloc[0, 1:]:
        scalar = pd.api.types.is_scalar(value)  # a list is not: ``isna`` would answer for each of its values
        if scalar and pd.isna(value):  # no row, or nothing to say of them
            continue
        try:
            number = float(value) if scalar and not isinstance(value, str | bool) else None
        except (TypeError, ValueError):
            number = None
        if number is None:
            return f"returned {type(value).__name__}, not the {returns.value} it declares"
        if returns is FieldType.INTEGER and not number.is_integer():
            return Said(f"returned {number:g}, not the integer it declares", bare="returned a number that is not the integer it declares")
    return None


def extents(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    group: Group,
    filters: Sequence[Filter] = (),
    columns_map: Mapping[str, str] | None = None,
) -> Statement:
    """The first and last value of a date field in each of its ``group`` periods: ``yb_start``, ``yb_lo``,
    ``yb_hi``, one row per period. What ``complete_periods`` reads to tell a period the data covers in part."""
    field = _check_group(report, group, "rows" if _field(report, group.field).groupable_rows else "columns")
    if not field.type.temporal or group.grain is None:
        raise NotAllowed(f"{group.field!r} by a grain is not a date period")
    b = _Builder(report, dialect, params, columns_map)
    key, col = b.group_expr(group, filters), b.col(field.name)
    q = b.d.quote
    sql = [f"SELECT {key} AS {q('yb_start')}, min({col}) AS {q('yb_lo')}, max({col}) AS {q('yb_hi')}", b.source(),
           b.where(filters),
           f"GROUP BY {key}", f"ORDER BY {dialect.asc_group(key)}", dialect.limit(MAX_GROUPS + 1, ordered=True)]
    return Statement("\n".join(s for s in sql if s), b.binds)


def detail(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    filters: Sequence[Filter] = (),
    order_by: str | None = None,
    descending: bool = False,
    limit: int = 100,
    offset: int = 0,
    columns_map: Mapping[str, str] | None = None,
    order: Sequence[tuple[str, bool]] = (),
    most: int = MAX_PAGE,
) -> Statement:
    """The report's rows, filtered, one page at a time, sorted by ``order``: (field, descending) pairs, the first
    one first. ``order_by`` and ``descending``: a single sort key, as before ``order``. ``most``: the largest page, more
    than a reader's for ``yamlboard compare``, which reads the rows in one go."""
    if not 0 < limit <= most or offset < 0:
        raise NotAllowed(f"limit must be between 1 and {most}, offset not negative")
    keys = [(order_by, descending)] if order_by else []
    keys += [(f, d) for f, d in order if f != order_by]
    return _rows(report, dialect, params, filters, list(report.field_map), keys, limit, offset, columns_map)


@dataclass(frozen=True)
class EveryRow:
    """The report's rows for a file, read in one statement: ``most`` of them, and one more, which tells a file that is cut.
    They are sorted by ``order``, with ``columns`` alone (none: every field). ``settled``: every other field sorts them too, so
    that a file that is cut holds the same rows each time, not whichever the database returns."""

    report: Report
    dialect: Dialect
    params: Mapping[str, Any]
    filters: Sequence[Filter] = ()
    most: int = 1
    columns: Sequence[str] = ()
    order: Sequence[tuple[str, bool]] = ()
    settled: bool = False
    columns_map: Mapping[str, str] | None = None

    def added(self) -> list[str]:
        """The fields that ``settled`` adds to the sort."""
        return [f for f in self.report.field_map if f not in dict(self.order)] if self.settled else []

    def statement(self, without: Collection[str] = ()) -> Statement:
        """``without``: fields that ``added`` names and that the database cannot sort."""
        if self.most < 1:
            raise NotAllowed("limit must be 1 at least")
        names = [_field(self.report, c).name for c in self.columns] or list(self.report.field_map)
        keys = list(dict(self.order).items()) + [(f, False) for f in self.added() if f not in without]
        return _rows(self.report, self.dialect, self.params, self.filters, names, keys, self.most + 1, 0, self.columns_map)

    def sorting(self, fields: Sequence[str]) -> Statement:
        """No rows, sorted by ``fields``: it fails when the database cannot sort one of them."""
        b = _Builder(self.report, self.dialect, self.params, self.columns_map)
        keys = ", ".join(f"{b.raw(f)} ASC" for f in fields)
        return Statement(f"SELECT {b.col(fields[0])} AS {self.dialect.quote('n')}\n{b.source()}\nWHERE 1 = 0\nORDER BY {keys}", b.binds)


def _rows(report: Report, dialect: Dialect, params: Mapping[str, Any], filters: Sequence[Filter], names: Sequence[str],
          keys: Sequence[tuple[str, bool]], limit: int, offset: int, columns_map: Mapping[str, str] | None) -> Statement:
    b = _Builder(report, dialect, params, columns_map)
    cols = ", ".join(f"{b.col(name)} AS {dialect.quote(name)}" for name in names)
    sql = [f"SELECT {cols}", b.source(), b.where(filters)]
    if keys:
        sql.append("ORDER BY " + ", ".join(f"{b.raw(_field(report, f).name)} {'DESC' if d else 'ASC'}"
                                           for f, d in keys))
    sql.append(dialect.limit(limit, offset, ordered=bool(keys)))
    return Statement("\n".join(s for s in sql if s), b.binds)


def count(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    filters: Sequence[Filter] = (),
    columns_map: Mapping[str, str] | None = None,
) -> Statement:
    b = _Builder(report, dialect, params, columns_map)
    sql = [f"SELECT {b.d.aggregate(Aggregation.COUNT, '*')} AS {b.d.quote('n')}", b.source(), b.where(filters)]
    return Statement("\n".join(s for s in sql if s), b.binds)


def distinct_values(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    field: str,
    filters: Sequence[Filter] = (),
    limit: int = 200,
    columns_map: Mapping[str, str] | None = None,
    having: tuple[Match, str] | None = None,
) -> Statement:
    """The values a filter on ``field`` can pick from (only for filterable fields). ``having``: those with this text, where."""
    _check_filter(report, Filter(field, "in", (None,)))
    b = _Builder(report, dialect, params, columns_map)
    col = b.col(field)
    where = b.where(filters)
    if having:
        where += ("\n  AND " if where else "WHERE ") + b.typed({field: having[0]}, having[1])
    # GROUP BY, not DISTINCT: SQL Server orders a DISTINCT only by what it selects, and asc() adds a NULL key.
    sql = [f"SELECT {col} AS {dialect.quote(field)}", b.source(), where, f"GROUP BY {col}",
           f"ORDER BY {dialect.asc_group(col)}", dialect.limit(limit, ordered=True)]
    return Statement("\n".join(s for s in sql if s), b.binds)


LONGEST_SEARCH = 200  # characters: no list is read by more, and the text goes to the database at each pause


def searched_for(stmt: Statement, value: Any, text: str) -> Statement:
    """``stmt`` with the bind of ``value``, which is the ``text`` a reader typed, named as such: the run log does not say it."""
    names = {n: f"{SEARCH_BIND}{len(text)}_{n}" for n, v in stmt.binds.items() if v == value and n.startswith("yb_") and not n.startswith(READER_BIND)}
    return replace(stmt, sql=re.sub(r":(yb_\w+)", lambda m: f":{names.get(m[1], m[1])}", stmt.sql), binds={names.get(n, n): v for n, v in stmt.binds.items()})


def search_choices(report: Report, dialect: Dialect, params: Mapping[str, Any], searched: Mapping[str, Match], text: str,
                   columns: Sequence[str], filters: Sequence[Filter] = (), limit: int = 50, columns_map: Mapping[str, str] | None = None) -> Statement:
    """The ``columns`` of the rows of a list (``choices.listing``) whose ``searched`` columns have ``text``, in the order the database finds them: a
    sort would read all that match, 136 ms and not 28 for a word one row in seven has (2 million rows, PostgreSQL 16,
    2027-01-02). An empty ``text``: its first rows."""
    if len(text) > LONGEST_SEARCH:
        raise NotAllowed(f"a search takes {LONGEST_SEARCH} characters at most")
    b = _Builder(report, dialect, params, columns_map)
    cols = ", ".join(f"{b.col(name)} AS {dialect.quote(name)}" for name in columns)
    where = b.where(filters)
    if text:
        where += ("\n  AND " if where else "WHERE ") + b.typed(searched, text)
    return Statement("\n".join(s for s in (f"SELECT {cols}", b.source(), where, dialect.limit(limit)) if s), b.binds)


def search_values(report: Report, dialect: Dialect, params: Mapping[str, Any], field: str, how: Match, text: str,
                  filters: Sequence[Filter] = (), limit: int = 50, columns_map: Mapping[str, str] | None = None) -> Statement:
    """``distinct_values`` of ``field`` that have ``text``: searched in the report's own rows."""
    if len(text) > LONGEST_SEARCH:
        raise NotAllowed(f"a search takes {LONGEST_SEARCH} characters at most")
    return distinct_values(report, dialect, params, field, filters, limit, columns_map, (how, text) if text else None)


# --- map -------------------------------------------------------------------------

# The map's grid: cell sizes in degrees, finest first. The finest (about 10 cm) keeps every distinct place.
GRID = (0.000001, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0)
MAX_CELLS = 50_000  # the cells sent to the browser at most, which clusters them by zoom
NEAR_UNIQUE = 0.9  # distinct places per row from which `mode: auto` draws the rows themselves
# A cluster of cells combines their measures: so can a count, a sum, a min, a max, and an average carried as a sum
# and a count. A distinct count, a median or a percentile of cells is not the one of their rows.
MAP_AGGREGATIONS = (Aggregation.COUNT, Aggregation.SUM, Aggregation.AVG, Aggregation.MIN, Aggregation.MAX)


def _map_fields(report: Report) -> tuple[str, str]:
    if report.map is None:
        raise NotAllowed(f"report {report.id!r} has no map")
    return report.map.lat, report.map.lon


def _cell_key(b: _Builder, lat: str, lon: str, size: float) -> tuple[str, str]:
    """A cell's row and column on the grid of ``size`` degrees: integers (sizes are constants, never data)."""
    return (b.d.integer(f"floor({b.col(lat)} / {size!r})"), b.d.integer(f"floor({b.col(lon)} / {size!r})"))


def _placed(b: _Builder, report: Report, filters: Sequence[Filter]) -> str:
    """The filters' WHERE, and only the rows with a place."""
    lat, lon = _map_fields(report)
    where = b.where(filters)
    placed = f"{b.col(lat)} IS NOT NULL AND {b.col(lon)} IS NOT NULL"
    return f"{where}\n  AND {placed}" if where else f"WHERE {placed}"


def map_levels(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    filters: Sequence[Filter] = (),
    columns_map: Mapping[str, str] | None = None,
) -> Statement:
    """How many cells each grid of ``GRID`` holds: one row, ``yb_0``, ``yb_1``..., and ``yb_rows``, the rows with a
    place. What ``map_points_fit`` and ``map_grid`` pick from."""
    lat, lon = _map_fields(report)
    b = _Builder(report, dialect, params, columns_map)
    counts = [f"count(*) AS {b.d.quote('yb_rows')}"]
    for i, size in enumerate(GRID):
        y, x = _cell_key(b, lat, lon, size)
        # One number per cell: a row index times more columns than the grid has (360 / 1e-6 < 1e9).
        counts.append(f"count(DISTINCT {y} * 1000000000 + {x}) AS {b.d.quote(f'yb_{i}')}")
    sql = [f"SELECT {', '.join(counts)}", b.source(), _placed(b, report, filters)]
    return Statement("\n".join(s for s in sql if s), b.binds)


def map_points_fit(report: Report, levels: Mapping[str, Any]) -> bool:
    """Whether the map draws each row (``map_points``) rather than cells, by its ``mode`` and ``map_levels``' row."""
    _map_fields(report)
    rows, places = int(levels.get("yb_rows") or 0), int(levels.get("yb_0") or 0)
    if report.map.mode is MapMode.AGGREGATE or not 0 < rows <= MAX_CELLS:
        return False
    return report.map.mode is MapMode.POINTS or places >= NEAR_UNIQUE * rows


def map_grid(levels: Mapping[str, Any]) -> float:
    """The finest grid of ``GRID`` with at most ``MAX_CELLS`` cells, by ``map_levels``' row; the coarsest if none."""
    for i, size in enumerate(GRID):
        if int(levels.get(f"yb_{i}") or 0) <= MAX_CELLS:
            return size
    return GRID[-1]


def map_takes(report: Report, measure: Measure) -> bool:
    """Whether a map can show it: its clusters combine the cells' values."""
    return measure.aggregation in MAP_AGGREGATIONS or additive(report, measure.aggregation)


def _map_measure(report: Report, measure: Measure | None) -> Measure:
    measure = measure or Measure()
    _check_measure(report, measure)
    if not map_takes(report, measure):
        raise NotAllowed(f"a map cannot show a {measure.aggregation.value}: its clusters could not combine it")
    return measure


def map_points(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    filters: Sequence[Filter] = (),
    measure: Measure | None = None,
    columns_map: Mapping[str, str] | None = None,
) -> Statement:
    """One row per row with a place, in the columns of ``map_cells`` (``yb_n`` is 1, the measure's parts are the
    row's own value), for a report whose rows ``map_points_fit``."""
    lat, lon = _map_fields(report)
    measure = _map_measure(report, measure)
    b = _Builder(report, dialect, params, columns_map)
    q = b.d.quote
    if additive(report, measure.aggregation):
        return _function_points(b, report, filters, measure)
    select = [f"{b.col(lat)} AS {q('yb_lat')}", f"{b.col(lon)} AS {q('yb_lon')}", f"1 AS {q('yb_n')}"]
    if measure.field != "*":
        col, agg = b.col(measure.field), measure.aggregation
        if agg in (Aggregation.SUM, Aggregation.AVG):
            select.append(f"{col} AS {q('yb_s')}")
        if agg in (Aggregation.COUNT, Aggregation.AVG):
            select.append(f"CASE WHEN {col} IS NULL THEN 0 ELSE 1 END AS {q('yb_c')}")
        if agg in (Aggregation.MIN, Aggregation.MAX):
            select.append(f"{col} AS {q(f'yb_{agg.value}')}")
    if report.map.label:
        select.append(f"{b.col(report.map.label)} AS {q('yb_label')}")
    sql = [f"SELECT {', '.join(select)}", b.source(), _placed(b, report, filters), dialect.limit(MAX_CELLS + 1)]
    return Statement("\n".join(s for s in sql if s), b.binds)


def _function_points(b: _Builder, report: Report, filters: Sequence[Filter], measure: Measure) -> Statement:
    """``map_points`` of a report's own aggregation: a row's part is what the function gives of that row alone, not its
    value, so each row is a group."""
    lat, lon = _map_fields(report)
    q = b.d.quote
    label = report.map.label
    columns = {"yb_lat": lat, "yb_lon": lon, "yb_v": measure.field, **({"yb_label": label} if label else {})}
    rows = ", ".join(f"{b.col(f)} AS {q(name)}" for name, f in columns.items())
    of_row = b.d.custom_aggregate(report.aggregations[measure.aggregation].function, q("yb_v"))
    select = [f"min({q('yb_lat')}) AS {q('yb_lat')}", f"min({q('yb_lon')}) AS {q('yb_lon')}", f"1 AS {q('yb_n')}",
              f"{of_row} AS {q('yb_s')}", *([f"min({q('yb_label')}) AS {q('yb_label')}"] if label else [])]
    sql = [f"SELECT {', '.join(select)}",
           f"FROM (SELECT {rows}, row_number() OVER (ORDER BY NULL) AS {q('yb_row')}", b.source(),
           _placed(b, report, filters), ") yb_rows", f"GROUP BY {q('yb_row')}", b.d.limit(MAX_CELLS + 1)]
    return Statement("\n".join(s for s in sql if s), b.binds)


def map_cells(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    size: float,
    filters: Sequence[Filter] = (),
    measure: Measure | None = None,
    columns_map: Mapping[str, str] | None = None,
) -> Statement:
    """One row per cell of the grid of ``size`` degrees: ``yb_lat``, ``yb_lon`` (the mean place of its rows),
    ``yb_n`` (its rows), the measure's parts (``yb_s`` sum and ``yb_c`` count, ``yb_min``, ``yb_max``: what a
    cluster of cells adds up) and ``yb_label`` (the label of a cell of one row)."""
    lat, lon = _map_fields(report)
    measure = _map_measure(report, measure)
    if size not in GRID:
        raise NotAllowed(f"{size!r} is not a grid size of the map")
    b = _Builder(report, dialect, params, columns_map)
    y, x = _cell_key(b, lat, lon, size)
    q = b.d.quote
    select = [f"avg({b.col(lat)}) AS {q('yb_lat')}", f"avg({b.col(lon)}) AS {q('yb_lon')}", f"count(*) AS {q('yb_n')}"]
    if measure.field != "*":
        col, agg = b.col(measure.field), measure.aggregation
        if agg in (Aggregation.SUM, Aggregation.AVG):
            select.append(f"sum({col}) AS {b.d.quote('yb_s')}")
        if additive(report, agg):
            select.append(f"{b.measure_expr(measure)} AS {b.d.quote('yb_s')}")
        if agg in (Aggregation.COUNT, Aggregation.AVG):
            select.append(f"count({col}) AS {b.d.quote('yb_c')}")
        if agg in (Aggregation.MIN, Aggregation.MAX):
            select.append(f"{agg.value}({col}) AS {b.d.quote(f'yb_{agg.value}')}")
    if report.map.label:
        select.append(f"min({b.col(report.map.label)}) AS {b.d.quote('yb_label')}")
    sql = [f"SELECT {', '.join(select)}", b.source(), _placed(b, report, filters),
           f"GROUP BY {y}, {x}", dialect.limit(MAX_CELLS + 1)]
    return Statement("\n".join(s for s in sql if s), b.binds)


MAX_EDGES = 1_000  # the edges drawn at most: past that, a layout is slow to compute and unreadable


def graph_edges(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    filters: Sequence[Filter] = (),
    measure: Measure | None = None,
    columns_map: Mapping[str, str] | None = None,
) -> Statement:
    """One row per edge, a pair of nodes: ``yb_source``, ``yb_target``, ``yb_n`` (its rows), ``yb_m`` (the
    measure), the nodes' kinds ``yb_source_kind`` and ``yb_target_kind``, and ``yb_label``; heaviest first."""
    g = report.graph
    if g is None:
        raise NotAllowed(f"report {report.id!r} has no graph")
    measure = measure or Measure()
    _check_measure(report, measure)
    b = _Builder(report, dialect, params, columns_map)
    src, tgt = b.col(g.source), b.col(g.target)
    q = b.d.quote
    select = [f"{src} AS {q('yb_source')}", f"{tgt} AS {q('yb_target')}", f"count(*) AS {q('yb_n')}",
              f"{b.measure_expr(measure)} AS {q('yb_m')}"]
    for role in ("source_kind", "target_kind", "label"):
        if name := getattr(g, role):
            select.append(f"min({b.col(name)}) AS {b.d.quote(f'yb_{role}')}")
    where = b.where(filters)
    linked = f"{src} IS NOT NULL AND {tgt} IS NOT NULL"
    sql = [f"SELECT {', '.join(select)}", b.source(), f"{where}\n  AND {linked}" if where else f"WHERE {linked}",
           f"GROUP BY {src}, {tgt}", f"ORDER BY {dialect.desc_nulls_last(b.measure_expr(measure))}",
           dialect.limit(MAX_EDGES + 1, ordered=True)]
    return Statement("\n".join(s for s in sql if s), b.binds)


# The bars drawn at most: past that, nobody reads the lines. 500 on 500 lines were on the page 0.9 s after it opened, with
# either engine (headless Chromium on Linux, 2026-12-29).
MAX_BARS = 500


def gantt_rows(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    filters: Sequence[Filter] = (),
    columns_map: Mapping[str, str] | None = None,
) -> Statement:
    """One row per bar: ``yb_label``, ``yb_start``, ``yb_end``, and where the report names them ``yb_color``,
    ``yb_planned_start`` and ``yb_planned_end``; the first to start first. A row with neither a start nor a plan comes
    too, last: the page counts those it cannot draw."""
    g = report.gantt
    if g is None:
        raise NotAllowed(f"report {report.id!r} has no gantt")
    b = _Builder(report, dialect, params, columns_map)
    roles = [r for r in ("label", "start", "end", "color", "planned_start", "planned_end") if getattr(g, r)]
    select = [f"{b.col(getattr(g, r))} AS {b.d.quote(f'yb_{r}')}" for r in roles]
    # Once each: SQL Server refuses a column twice in an ORDER BY.
    keys = dict.fromkeys(b.col(name) for name in (g.start, g.planned_start, g.label) if name)
    sql = [f"SELECT {', '.join(select)}", b.source(), b.where(filters),
           "ORDER BY " + ", ".join(dialect.asc(k) for k in keys), dialect.limit(MAX_BARS + 1, ordered=True)]
    return Statement("\n".join(s for s in sql if s), b.binds)


@dataclass(frozen=True)
class DefaultPlan:
    """What the app sends before any user choice (``default_plan``): the view's filters, groups and measures."""

    filters: list[Filter]
    rows: list[Group]
    columns: list[Group]
    measures: list[Measure]


def default_plan(report: Report, params: Mapping[str, Any]) -> DefaultPlan:
    """The report's ``view`` as the app opens it.

    As in the app: the first row group, split by the first column field unless the chart has one
    dimension (a pie) or shows cards, which have no group at all, the field is already the row group or the view has several measures, measured by its
    measures, with its filters.
    """
    view = report.view
    filters = [Filter(f.field, f.op, f.values) for f in view.filters]
    measures = view_measures(report)
    rows = [Group(f, default_grain(report, f, params, filters)) for f in view.rows[:1] if not view.chart.cards]
    columns = [Group(f, default_grain(report, f, params, filters)) for f in view.columns[:1]
               if not (view.chart.one_dimension or view.chart.cards) and f not in view.rows[:1] and len(measures) == 1]
    return DefaultPlan(filters, rows, columns, measures)


def default_view(
    report: Report,
    dialect: Dialect,
    params: Mapping[str, Any],
    columns_map: Mapping[str, str] | None = None,
    limit: int = MAX_GROUPS,
) -> Statement:
    """The aggregate of the report's ``view`` (``default_plan``): what the app sends before any user choice."""
    plan = default_plan(report, params)
    return aggregate(report, dialect, params, plan.filters, rows=plan.rows, columns=plan.columns,
                     measures=plan.measures, limit=limit, columns_map=columns_map)


def view_measures(report: Report) -> list[Measure]:
    """The measures of ``report``'s view, each once, in order."""
    return list(dict.fromkeys(Measure(m.field, m.aggregation) for m in report.view.measures))


PERCENT_CHARTS = (ChartType.COLUMN_PERCENT, ChartType.BAR_PERCENT)
COLUMN_CHARTS = (ChartType.COLUMN, ChartType.COLUMN_STACKED, ChartType.COLUMN_PERCENT)
BAR_CHARTS = (ChartType.BAR, ChartType.BAR_STACKED, ChartType.BAR_PERCENT)


def additive(report: Report, aggregation: Aggregation | CustomAggregation) -> bool:
    """Whether it is one of the report's own ``aggregations`` whose results the author says add up."""
    return aggregation in report.aggregations and report.aggregations[aggregation].additive


def summed(report: Report, m: Measure) -> bool:
    """Whether its results over the parts add up to the whole's: a count, a sum, or an ``additive`` aggregation."""
    return m.aggregation in (Aggregation.COUNT, Aggregation.SUM) or additive(report, m.aggregation)


def _divided(kind: ChartType, measures: Sequence[Measure], x: str | None,
             color: str | None) -> tuple[str | None, Sequence[Measure]]:
    """What a chart's parts are the values of, and the measures they are of: the slices' or the split's field, of the first
    measure; None, of several unsplit ones, which are the parts themselves."""
    if kind.one_dimension:
        return x, measures[:1]
    if color is not None:
        return color, measures[:1]
    return (x if len(measures) == 1 else None), measures


def _view_divided(report: Report) -> tuple[str | None, Sequence[Measure]]:
    view, measures = report.view, view_measures(report)
    x, color = next(iter(view.rows), None), next(iter(view.columns), None)
    return _divided(view.chart, measures, x, color if color != x and (len(measures) == 1 or view.split_first) else None)


def _said_grain(report: Report, name: str) -> Grain | None:
    """The grain the author of the view had a date's parts in; None: unknown, as the page then picks one from the period."""
    offered = report.field_map[name].grains
    return report.view.grains.get(name) or (offered[0] if len(offered) == 1 else None)


def _same_field(report: Report, field: str | None, grain: Grain | None) -> bool:
    """Whether a chart divided by ``field``, a date by ``grain``, has the view's own parts, or whole groups of them: what is
    in one month only is in one quarter only, and may be in two days. A week is in no month, quarter or year."""
    if field != _view_divided(report)[0]:
        return False
    if field is None or not report.field_map[field].grains:
        return True
    said, order = _said_grain(report, field), list(Grain)
    if said is None or grain is None:
        return False
    return grain == said or (said != Grain.WEEK and order.index(grain) > order.index(said))


def same_parts(report: Report, kind: ChartType, measures: Sequence[Measure], x: str | None, color: str | None,
               x_grain: Grain | None = None, color_grain: Grain | None = None) -> bool:
    """Whether what the view says of its parts holds for a chart's: the same measures, divided by the same field."""
    field, of = _divided(kind, measures, x, color)
    return (_same_field(report, field, x_grain if field == x else color_grain)
            and set(of) <= set(_view_divided(report)[1]))


def vouched(report: Report, kind: ChartType, measures: Sequence[Measure], x: str | None,
            color: str | None, x_grain: Grain | None = None, color_grain: Grain | None = None) -> frozenset[Measure]:
    """The measures whose parts ``view.parts_add_up`` says add up in this chart: the view's, divided by the field the view
    divides them by. Divided by another one, or by a finer grain of a date, a customer may be in two parts: the author said
    nothing of that. Never a median or a percentile: no parts make them add up."""
    if not report.view.parts_add_up:
        return frozenset()
    field, of = _divided(kind, measures, x, color)
    if not _same_field(report, field, x_grain if field == x else color_grain):
        return frozenset()
    known = _view_divided(report)[1]
    return frozenset(m for m in of if m in known and m.aggregation not in QUANTILES)


def _view_vouched(report: Report, measures: Sequence[Measure], split: bool) -> frozenset[Measure]:
    """``vouched`` of the view as it is written."""
    x, color = report.view.rows[0], report.view.columns[0] if split else None
    return vouched(report, report.view.chart, measures, x, color, _said_grain(report, x), color and _said_grain(report, color))


def _grain_missing(report: Report) -> str | None:
    """The date that divides the view and has no grain there: ``parts_add_up`` then says nothing."""
    field = _view_divided(report)[0]
    return field if field and report.field_map[field].grains and _said_grain(report, field) is None else None


def split_kind(kind: ChartType, first: ChartType | None) -> ChartType:
    """The chart of the measure that `view.split_first` splits: ``kind``, unless that measure has a chart of its own of
    another family (``first``). A bar chart, a pie and KPI cards take none."""
    if first is None or not (kind in COLUMN_CHARTS or kind in (ChartType.LINE, ChartType.AREA)):
        return kind
    return kind if first is ChartType.COLUMN and kind in COLUMN_CHARTS else first


def adds_up(report: Report, kind: ChartType, measures: Sequence[Measure], split: bool,
            fmt: ChartFormat | None = None, known: Collection[Measure] = ()) -> Measure | None:
    """The first measure that a ``kind`` chart would add up with others, as the slices of a whole or the parts of a
    stack, when its results do not add up: a percentile, or one of the report's own ``aggregations`` that its author does
    not say is ``additive``. None: none. ``known``: those its author says add up here (``vouched``)."""
    return next((m for m in added(kind, measures, split, fmt) if _unsummable(report, m) and m not in known), None)


def added(kind: ChartType, measures: Sequence[Measure], split: bool, fmt: ChartFormat | None = None) -> Sequence[Measure]:
    """The measures a ``kind`` chart adds up, as the slices of a whole or the parts of a stack."""
    if kind.one_dimension:
        parts = measures[:1]
    elif split and len(measures) > 1:  # `view.split_first`: the first alone has parts, drawn as `split_kind` says
        shape = split_kind(kind, fmt.chart_of(measures[0].alias) if fmt else None)
        parts = measures[:1] if shape.stacked or shape is ChartType.AREA else []
    elif len(measures) > 1:  # each a series: the bars of a stacked chart are its parts, not its lines and areas
        upright = kind in (ChartType.COLUMN_STACKED, ChartType.COLUMN_PERCENT)
        own = {m: fmt.chart_of(m.alias) if fmt and upright else None for m in measures}
        bars = [m for m in measures if own[m] in (None, ChartType.COLUMN)] if kind.stacked else []
        sides = [fmt.axis_of(m.alias) if fmt else None for m in bars]  # each axis has a stack of its own
        parts = bars if kind in PERCENT_CHARTS else [m for m, s in zip(bars, sides, strict=True) if sides.count(s) > 1]
    else:
        parts = measures if kind in PERCENT_CHARTS or (split and (kind.stacked or kind is ChartType.AREA)) else []
    return parts


def own_area(kind: ChartType, measures: Sequence[Measure], split: bool, fmt: ChartFormat | None) -> bool:
    """Whether the split first measure is an area by its own ``chart``, in a chart that is none."""
    return (split and len(measures) > 1 and fmt is not None and kind is not ChartType.AREA
            and split_kind(kind, fmt.chart_of(measures[0].alias)) is ChartType.AREA)


def _unsummable(report: Report, m: Measure) -> bool:
    """Not ``avg``, ``median`` and the like, drawn before: the page says what their sum is not (``charts.instead``), and does not refuse."""
    if isinstance(m.aggregation, Aggregation):
        return m.aggregation in LISTED_ONLY
    return not additive(report, m.aggregation)


def _not_additive(m: Measure) -> str:
    return "cannot be added up" if isinstance(m.aggregation, Aggregation) else "is not said to be additive"


def view_problem(report: Report) -> str | None:
    """Why the report's view cannot open on its chart: it adds up a measure that cannot be."""
    view = report.view
    if not view.rows:  # no row group: numbers, not a chart
        return None
    measures = view_measures(report)
    split = bool(view.columns) and view.columns[0] != view.rows[0] and (len(measures) == 1 or view.split_first)
    known = _view_vouched(report, measures, split)
    if m := adds_up(report, view.chart, measures, split, view.chart_format(), known):
        own = "" if isinstance(m.aggregation, Aggregation) else (
            f", or set aggregations.{m.aggregation.value}.additive if its results add up")
        if own and view.parts_add_up and (dated := _grain_missing(report)):
            own += f" (view.parts_add_up needs the grain they add up at: view.grains.{dated})"
        if own_area(view.chart, measures, split, view.chart_format()):  # not the fault of the view's chart
            return (f"view.measures: {m.aggregation.value} of {m.field!r} has chart: area, which with a split adds up its "
                    f"parts, and it {_not_additive(m)}: use {'' if view.chart.stacked else 'column or '}line there{own}")
        return (f"view.chart: {_a(view.chart)} chart{' with a split' if split else ''} adds up its parts, and "
                f"{m.aggregation.value} of {m.field!r} {_not_additive(m)}: use column, bar or line{own}")
    if view.share and split and len(measures) == 1 and _unsummable(report, measures[0]) and measures[0] not in known:
        return f"view.share: {measures[0].aggregation.value} of {measures[0].field!r} {_not_additive(measures[0])}"
    return None


def _a(kind: ChartType) -> str:
    return f"{'an' if kind is ChartType.AREA else 'a'} {kind.value}"


def view_note(report: Report) -> str | None:
    """What ``validate`` says of a view that loads and whose chart adds up what does not (``charts.instead``)."""
    view = report.view
    if not view.rows:
        return None
    measures = view_measures(report)
    split = bool(view.columns) and view.columns[0] != view.rows[0] and (len(measures) == 1 or view.split_first)
    known = _view_vouched(report, measures, split)
    wrong = [m for m in added(view.chart, measures, split, view.chart_format()) if not summed(report, m) and m not in known]
    if not wrong:
        return None
    names = ", ".join(f"{m.aggregation.value} of {m.field!r}" for m in wrong)
    when = " where a bar has several parts" if split and view.chart in (ChartType.COLUMN_STACKED, ChartType.BAR_STACKED) else ""
    way_out = ""
    if any(m.aggregation is Aggregation.COUNT_DISTINCT or not isinstance(m.aggregation, Aggregation) for m in wrong):
        dated = _grain_missing(report)
        sets = ([] if view.parts_add_up else ["view.parts_add_up: true"]) + ([f"view.grains.{dated}"] if dated else [])
        way_out = f"; if these parts do add up, set {' and '.join(sets)}" if sets else ""
    return (f"view.chart: the parts of {_a(view.chart)} chart are added up, and those of {names} do not add up: "
            f"the page says that their sum is not a real total{when}{way_out}")


def _instant(value: Any, end: bool, zone: str | None = None) -> datetime | None:
    """A bound as a naive UTC instant; a day as an end bound is its last instant, as ``_between`` keeps it. ``zone``: whose
    days (``FieldDef.zone``)."""
    if value is None:
        return None
    if not times.is_day(value):
        return times.parse_timestamp(value)
    day = times.parse_date(value)
    return times.day_end(day, zone) - timedelta(microseconds=1) if end else times.day_start(day, zone)


def _across(p: Parameter, field: FieldDef, value: Any) -> Any:
    """A parameter's value as ``field`` holds its own: one may be an instant and the other a time of the board's clock. A day
    is a day in both."""
    if value is None or p.type is not FieldType.TIMESTAMP or times.is_day(value):
        return value
    return field.typed(p.instant(times.parse_timestamp(value)))


def timeframe(report: Report, name: str, params: Mapping[str, Any],
              filters: Sequence[Filter] = ()) -> tuple[datetime, datetime] | None:
    """The first and last instants a date field can hold in the result; None when either end is open.

    The report's range on that field, else its range written in the SQL (``ranges`` with no ``field``),
    narrowed by a ``between`` or ``period`` filter on the field when it is the field's only inclusion (several
    inclusions are alternatives, which can only widen the period).
    """
    lo, hi = _ends(report, name, params, filters)
    return (lo, hi) if lo is not None and hi is not None and lo <= hi else None


def _ends(report: Report, name: str, params: Mapping[str, Any],
          filters: Sequence[Filter]) -> tuple[datetime | None, datetime | None]:
    """``timeframe``'s two ends, either one None when open."""
    ranges = [r for r in report.ranges if r.field == name] or [r for r in report.ranges if r.field is None]
    lo = hi = None
    if ranges:
        field, of = report.field_map[name], report.param_map
        lo, hi = (_instant(_across(of[p], field, params.get(p)), end, field.zone)
                  for p, end in ((ranges[0].start, False), (ranges[0].end, True)))
    inclusions = [dated(report.field_map[name], f) for f in filters
                  if f.field == name and f.op in ("in", "between", "period", "is_null")]
    if len(inclusions) == 1 and inclusions[0].op == "between":
        zone = report.field_map[name].zone
        f_lo, f_hi = _instant(inclusions[0].values[0], False, zone), _instant(inclusions[0].values[1], True, zone)
        lo = max((x for x in (lo, f_lo) if x is not None), default=None)
        hi = min((x for x in (hi, f_hi) if x is not None), default=None)
    return lo, hi


def _naive(values: Any) -> pd.Series:
    """Dates and timestamps, aware or not, as naive UTC."""
    return pd.to_datetime(pd.Series(values), utc=True).dt.tz_localize(None)


def _ends_of(starts: pd.Series, grain: Grain, zone: str | None) -> tuple[pd.Series, pd.Series]:
    """The first instants of periods and of those after them. In a ``zone``, a period of a day or longer is named by its day
    there (``times.period_start``)."""
    ends = starts + PERIODS[grain]
    if not zone or grain in (Grain.MINUTE, Grain.HOUR):
        return starts, ends
    last = pd.Timestamp(times.ENDS[1])  # from there on, the same on every clock, and no ``datetime`` in the year 10000
    at = {t: t if t >= last else pd.Timestamp(times.utc(t.to_pydatetime(), zone)) for t in {*starts.dropna(), *ends.dropna()}}
    return tuple(pd.to_datetime(s.map(at)) for s in (starts, ends))  # type: ignore[return-value]


def _cut_by_data(spans: pd.DataFrame, grain: Grain, zone: str | None = None) -> set[pd.Timestamp]:
    """The first and the last period when the data covers less of it than of any other period.

    ``spans``: ``extents``'s rows. The first period is cut when its first value comes later after its start than
    in every other period (data from 14:00 on the first day, from 00:00 on the others); the last, when its last
    value comes earlier before its end. Fewer than three periods: nothing to compare with, nothing cut.
    """
    spans = spans.dropna()
    if len(spans) < 3:
        return set()
    starts = _naive(spans["yb_start"]).reset_index(drop=True)
    lo, hi = _naive(spans["yb_lo"]).reset_index(drop=True), _naive(spans["yb_hi"]).reset_index(drop=True)
    begin, end = _ends_of(starts, grain, zone)
    head, tail = lo - begin, end - hi  # the room left before the first value, after the last
    cut = set()
    if head.iloc[0] > head.iloc[1:].max():
        cut.add(starts.iloc[0])
    if tail.iloc[-1] > tail.iloc[:-1].max():
        cut.add(starts.iloc[-1])
    return cut


def complete_periods(values: pd.Series, report: Report, name: str, grain: Grain, params: Mapping[str, Any],
                     filters: Sequence[Filter] = (), at: datetime | None = None,
                     spans: pd.DataFrame | None = None) -> pd.Series:
    """Which of ``values``, the starts of ``grain`` periods of date field ``name``, are whole in the result.

    A period is partial when it starts before the ``timeframe`` or ends after it, or after ``at`` (default:
    ``times.now()``): the first day of a month started at noon, today. With ``spans`` (``extents``'s result), the
    data tells too, for a timeframe with an open end: see ``_cut_by_data``. An empty value is kept.
    """
    lo, hi = _ends(report, name, params, filters)
    field = report.field_map[name]
    now = at or field.now()
    if at is None and (day := times.frozen()):  # a set clock's day is whole: the data stops at its end
        now = times.day_end(day, field.zone)
    last = now if hi is None else min(hi + timedelta(microseconds=1), now)  # the first instant not in the result
    starts = _naive(values).set_axis(values.index)
    begin, ends = _ends_of(starts, grain, field.zone)
    whole = ends <= last
    if lo is not None:
        whole &= begin >= lo
    if spans is not None:
        whole &= ~starts.isin(_cut_by_data(spans, grain, field.zone))
    return whole | starts.isna()


def no_weeks(report: Report, dialect: Dialect) -> str | None:
    """Why this database cannot cut the board's weeks; None: it can."""
    if not report.first_day or dialect.first_days:
        return None
    return (f"grain week: weeks that start on {region.day_name(report.first_day)}, as {region.BOARD_FILE} asks, are not available on "
            f"{dialect.name}: take `week` out of the field's `grains`, or write `first_day: monday` in {region.BOARD_FILE}")


def no_zone(field: FieldDef, dialect: Dialect, grain: Grain) -> str | None:
    """Why this database cannot cut the field into periods of the board's zone; None: it can."""
    if dialect.zones or not times.shifts(field.zone, grain):
        return None
    return (f"grain {grain.value}: periods in the time zone {field.zone}, as {region.BOARD_FILE} asks, are not available on {dialect.name}: "
            f"take `grains` out of {field.name!r}, or `time_zone` out of {region.BOARD_FILE}")


def clock_notes(report: Report) -> list[str]:
    """What ``validate`` says of the parameters a board with a time zone may compare wrongly: yamlboard does not read the
    SQL, so it names those that could be."""
    if not report.time_zone:
        return []
    used = {b for s in report.sources.values() for b in s.binds} | sql_binds(report.sql)
    stamps = [f for f in report.field_map.values() if f.type is FieldType.TIMESTAMP]
    out = []
    days = [p.name for p in report.parameters if p.name in used and p.type is FieldType.DATE]
    if days and any(f.zone for f in stamps):
        out.append(f"parameter {', '.join(days)}: a `date` compared with a timestamp in the SQL starts at midnight UTC, not at that "
                   f"of {report.time_zone}. Declare it `type: timestamp`, unless it is compared with dates only")
    instants = [p.name for p in report.parameters if p.name in used and p.zone]
    if instants and stamps and not any(f.zone for f in stamps):
        out.append(f"parameter {', '.join(instants)}: an instant in UTC, while every timestamp of the report is `local_time`. Write "
                   "`local_time: true` on it too, if the SQL compares it with one of them")
    return out


def default_grain(report: Report, name: str, params: Mapping[str, Any],
                  filters: Sequence[Filter] = ()) -> Grain | None:
    """The grain a date field opens on: picked from the period shown (``times.auto_grain``) when it is known,
    else the report's (``Report.default_grain``)."""
    field = report.field_map.get(name)
    span = timeframe(report, name, params, filters) if field and field.grains else None
    return times.auto_grain(*span, field.grains, report.first_day, field.zone) if span else report.default_grain(name)


def probe(report: Report, dialect: Dialect, params: Mapping[str, Any]) -> Statement:
    """No rows, only the SQL result's column names, for ``resolve_columns``."""
    b = _Builder(report, dialect, params, None)
    return Statement(f"SELECT *\n{b.source()}\nWHERE 1 = 0", b.binds)


def base_query(report: Report, dialect: Dialect, params: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The report's SQL as ``FROM (...) yb_base`` and its binds: what a data test is written on."""
    b = _Builder(report, dialect, params, None)
    return b.source(), b.binds
