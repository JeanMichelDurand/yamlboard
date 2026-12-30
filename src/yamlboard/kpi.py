"""KPI cards (``chart: kpi``): each measure as one number over the whole period, and its change since the period before.

Both numbers are the measure's own aggregation, one statement each with no group: never a sum of averages, nor a
distinct count added up. ``compare`` finds the period before and runs its statement; ``show`` draws the cards, the
same with either chart engine. Pure but for ``show``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

import pandas as pd

from yamlboard import charts, formats, times
from yamlboard import query as q
from yamlboard.dialects import Dialect
from yamlboard.formats import PLAIN, Formats
from yamlboard.i18n import tr
from yamlboard.rest import ApiSource
from yamlboard.schema import AxisDef, ChartFormat, Compare, FieldType, Good, Grain, Report, Units

log = logging.getLogger("yamlboard")

_LAST = timedelta(microseconds=1)  # what a period's last instant is before the next one's first
_INCLUSIONS = ("in", "between", "period", "is_null", "contains")


# --- the period before --------------------------------------------------------


@dataclass(frozen=True)
class Before:
    """The report's parameters and filters over the period before, and the two periods, as first and last instants on the
    clock of the board."""

    params: dict[str, Any]
    filters: list[q.Filter]
    now: tuple[datetime, datetime]
    was: tuple[datetime, datetime]


def _whole_days(lo: datetime, hi: datetime) -> bool:
    return lo.time() == time() and hi.time() >= time(23, 59)


def _day_end(day: date) -> datetime:
    return datetime.combine(day, time()) + timedelta(days=1) - _LAST


def _shift(lo: datetime, hi: datetime, at: datetime, timed: bool) -> tuple[datetime, datetime]:
    """The period before ``lo``..``hi``. Whole calendar months: as many calendar months. Else as long, just before.
    Of a period that is not over (``at``: now), the same part of the one before; ``timed``: to the time of day."""
    if not _whole_days(lo, hi):
        start = lo - (hi - lo)
        return start, min(start + (min(hi, max(at, lo)) - lo), lo - _LAST)
    first, last, today = lo.date(), hi.date(), at.date()
    end = min(last, max(today, first))
    after = last + timedelta(days=1)
    if first.day == after.day == 1:
        months = times.period_index(datetime.combine(after, time()), Grain.MONTH) - times.period_index(lo, Grain.MONTH)
        start = (pd.Timestamp(first) - pd.DateOffset(months=months)).date()
    else:
        start = first - (after - first)
    stop = first - timedelta(days=1)
    if end < last:
        stop = min(stop, start + (end - first))
    if timed and end == today and at.time() < time(23, 59):
        return datetime.combine(start, time()), datetime.combine(stop, at.time())
    return datetime.combine(start, time()), _day_end(stop)


def before(report: Report, params: Mapping[str, Any], filters: Sequence[q.Filter],
           at: datetime | None = None) -> Before | None:
    """The period before the one shown; None when the report shows none, or more than one.

    The period shown is the report's range, narrowed by a filter on its date; without a range, the one date
    field filtered on a period or between two dates."""
    fields, given = report.field_map, report.param_map
    ends = [(r, params.get(r.start), params.get(r.end)) for r in report.ranges]
    if any((lo is None) is not (hi is None) for _, lo, hi in ends):
        return None  # open on one side: the period before would fall out of it
    ends = [e for e in ends if e[1] is not None]
    if len(ends) > 1:
        return None
    range_, *bounds = ends[0] if ends else (None, None, None)
    dated = list(dict.fromkeys(f.field for f in filters if f.op in _INCLUSIONS and fields[f.field].type.temporal))
    name = range_.field if range_ and range_.field else dated[0] if len(dated) == 1 else None
    if len(dated) > 1 or (dated and dated != [name]) or (name is None and range_ is None):
        return None  # moving one date and not the other would compare two different things
    own = [q.dated(fields[name], f) for f in filters if f.field == name and f.op in _INCLUSIONS]
    if len(own) > 1 or (own and own[0].op != "between"):
        return None
    los, his = [bounds[0]], [bounds[1]]
    if own:
        los.append(own[0].values[0])
        his.append(own[0].values[1])
    field = fields[name] if name else None
    of = field or given[range_.start]  # whose values the bounds are, instants or times of the board's clock
    if range_ and field:
        los[0], his[0] = q._across(given[range_.start], field, los[0]), q._across(given[range_.end], field, his[0])
    los = [q._instant(v, False, of.zone) for v in los if v not in (None, "")]
    his = [q._instant(v, True, of.zone) for v in his if v not in (None, "")]
    if not los or not his or max(los) > min(his):
        return None
    lo, hi, at = max(los), min(his), at or of.now()
    if lo < times.ENDS[0] or hi >= times.ENDS[1]:
        return None  # 0001-01-01 and 9999-12-31 stand for no start and no end: open on that side, as above
    # Whole days are days of the board's clock, of 23 or 25 hours twice a year: moved there, then turned into instants.
    zone = of.zone
    if zone and _whole_days(there := times.wall(lo, zone), until := times.wall(hi, zone)):
        lo, hi, at = there, until, times.wall(at, zone)
    else:
        zone = None
    if field and field.type is FieldType.DATE:  # its values are days, whatever the bounds
        lo, hi = datetime.combine(lo.date(), time()), _day_end(hi.date())
    by_day = range_ is not None and report.param_map[range_.start].type is FieldType.DATE
    # To the time of day: only where a bound can say it, a parameter with a time or a filter on the field.
    timed = (field.type is FieldType.TIMESTAMP and (field.filterable or not by_day) if field
             else not by_day)
    start, stop = _shift(lo, hi, at, timed)
    days = _whole_days(start, stop)
    begin = times.utc(start, zone)
    end = times.day_start(stop.date() + timedelta(days=1), zone) - _LAST if days else times.utc(stop, zone)
    after = dict(params)
    if range_ and by_day:
        after |= {range_.start: start.date(), range_.end: stop.date()}
    elif range_:
        for p, v in ((given[range_.start], begin), (given[range_.end], end)):
            after[p.name] = p.typed(of.instant(v))
    kept = list(filters)
    if own or (range_ and by_day and not days):
        kept = [f for f in kept if f.field != name or f.op not in _INCLUSIONS]
        kept.append(q.Filter(name, "between", (start.date(), stop.date()) if days else (begin, end)))
    if zone is None:  # instants, shown as the clock of the board has them
        lo, hi, start, stop = (times.wall(t, of.zone) for t in (lo, hi, start, stop))
    return Before(after, kept, (lo, hi), (start, stop))


def span_text(span: tuple[datetime, datetime], fm: Formats = PLAIN) -> str:
    """``2026-03-01 to 2026-03-31``, one day alone, or with the times when it is not whole days."""
    lo, hi = span
    if _whole_days(lo, hi):
        return fm.day(lo.date()) if lo.date() == hi.date() else tr("{start} to {end}", start=fm.day(lo.date()), end=fm.day(hi.date()))
    return tr("{start} to {end}", start=fm.day(lo), end=fm.day(hi))


# --- its numbers --------------------------------------------------------------


@dataclass(frozen=True)
class Compared:
    """The numbers of the period before, by measure alias (None: no change to show), and what the cards say of it."""

    values: dict[str, Any] | None = None
    note: str = ""


def values(df: pd.DataFrame, measures: Sequence[q.Measure]) -> dict[str, Any]:
    """A result with no group: each measure's number by its alias, None without one."""
    out = {}
    for m in measures:
        v = pd.to_numeric(df[m.alias]).iloc[0] if len(df) else None
        out[m.alias] = None if v is None or pd.isna(v) else v.item() if hasattr(v, "item") else v
    return out


def compare(report: Report, dialect: Dialect, url: str | Mapping[str, str | ApiSource], params: Mapping[str, Any],
            filters: Sequence[q.Filter], measures: Sequence[q.Measure], columns_map: Mapping[str, str] | None,
            run: Callable[[q.Place, q.Statement], pd.DataFrame], errors: tuple[type[Exception], ...]) -> Compared:
    """The period before's numbers. It takes the same rules, reader values and limits as the period shown; whatever
    refuses or stops it leaves the first numbers alone, and is said in the note."""
    if report.view.kpi.compare is Compare.NONE:
        return Compared()
    if (b := before(report, params, filters)) is None:
        return Compared()
    fm = formats.of(report)
    dates = tr("{now}, compared with {before}", now=span_text(b.now, fm), before=span_text(b.was, fm))
    try:
        place = q.place(report, url, b.params)
        stmt = q.aggregate(report, dialect, b.params, b.filters, measures=measures, columns_map=columns_map)
    except (q.InvalidParameters, q.NotAllowed):
        return Compared(note=tr(
            "{now}. No comparison: this report does not go back to {before}.", now=span_text(b.now, fm), before=span_text(b.was, fm)))
    try:
        return Compared(values(q.numbers(report, run(place, stmt), measures), measures), dates)
    except q.ColumnMismatch as e:
        log.warning("no comparison with the period before: %s", e)  # for the report's author: the note is the reader's
        return Compared(note=tr(
            "{now}. No comparison: {before} holds a value that is not a number.", now=span_text(b.now, fm), before=span_text(b.was, fm)))
    except errors as e:
        run_id, spans = getattr(e, "run_id", None), {"now": span_text(b.now, fm), "before": span_text(b.was, fm)}
        return Compared(note=tr("{now}. No comparison: {before} could not be read (run `{run}` in the log).", run=run_id, **spans)
                        if run_id else tr("{now}. No comparison: {before} could not be read.", **spans))


def number(v: float, axis: AxisDef, fm: Formats = PLAIN) -> str:
    """A number as its value axis writes it: units, decimals, the text before and after. Decimals not set: none on a
    whole number, else two, or three digits below 1."""
    percent = axis.units is Units.PERCENT
    divisor, unit = (0.01, "%") if percent else charts.UNITS.get(axis.units, (1, ""))
    size = abs(v * 100 if percent else v / divisor)
    if axis.decimals is not None:
        text = f"{size:,.{axis.decimals}f}"
    elif float(size).is_integer():
        text = f"{size:,.0f}"
    else:
        text = f"{size:,.2f}" if size >= 1 else f"{size:.3g}"
    return f"{'-' if v < 0 else ''}{axis.prefix}{fm.restyle(text)}{unit}{axis.suffix}"


def change(now: float, was: float, axis: AxisDef, fm: Formats = PLAIN) -> str:
    """``+12 (+8.3%)``: the difference, and its share of the number before when that is not zero."""
    diff = now - was
    if not diff:
        return "0 (0%)" if was else "0"
    sign = "+" if diff > 0 else "-"
    if axis.units is Units.PERCENT:  # a difference of percentages is in points
        text = f"{fm.restyle(f'{abs(diff) * 100:,.{2 if axis.decimals is None else axis.decimals}f}')} {tr('pts')}"
    else:
        text = number(abs(diff), axis, fm)
    return f"{sign}{text}" + (f" ({sign}{fm.restyle(f'{abs(diff) / abs(was) * 100:,.1f}')}%)" if was else "")


# --- the cards ----------------------------------------------------------------


@dataclass(frozen=True)
class Shown:
    """A card, as text."""

    label: str
    value: str
    change: str  # "" without one
    flat: bool  # the change is of nothing
    good: bool | None  # whether the change is welcome; None: neither, or the measure's ``good`` does not say
    welcome: Good | None  # the measure's ``good``
    said: str  # of the period before


def cards(report: Report, measures: Sequence[q.Measure], now: Mapping[str, Any], was: Compared, fmt: ChartFormat) -> list[Shown]:
    """A card per measure."""
    good = {q.Measure(m.field, m.aggregation).alias: m.good for m in report.view.measures}
    out, names, fm = [], charts.series_names(report, measures), formats.of(report)
    for m in measures:
        axis, value = charts.money(report, [m], fmt.axis(fmt.axis_of(m.alias))), now.get(m.alias)
        delta = said = ""
        if was.values is not None and value is not None:
            old = was.values.get(m.alias)
            delta = "" if old is None else change(value, old, axis, fm)
            said = tr("No data in the period before") if old is None else tr("Before: {value}", value=number(old, axis, fm))
        flat, way = delta[:1] == "0", good.get(m.alias)
        up = {Good.UP: True, Good.DOWN: False}.get(way)
        out.append(Shown(names[m.alias], "–" if value is None else number(value, axis, fm), delta, flat,
                         None if up is None or flat or not delta else (delta[0] == "+") is up, way, said))
    return out


def show(report: Report, measures: Sequence[q.Measure], now: Mapping[str, Any], was: Compared, fmt: ChartFormat) -> None:
    """Draw a card per measure, and under them the two periods. The arrow and the sign tell the way; the colour, only
    for a measure whose ``good`` says which way is good."""
    import streamlit as st

    row = st.container(horizontal=True)
    for c in cards(report, measures, now, was, fmt):
        card = row.container(width=_width(c.value), gap=None)
        color = {Good.UP: "normal", Good.DOWN: "inverse"}.get(c.welcome, "off")
        card.metric(c.label, _plain(c.value), _plain(c.change) or None,
                    delta_color="off" if c.flat else color, delta_arrow="off" if c.flat else "auto")
        if c.said:
            card.caption(_plain(c.said))
    if was.note:
        st.caption(was.note)


def _width(text: str) -> int:
    """A card's width in pixels: 180, two in a half-width dashboard cell, or what a longer number needs. ``364 195,20`` took
    156 (Chromium, Streamlit's own font), and with `` €`` was cut at 180."""
    return 180 + 20 * max(0, len(text) - 10)


def _plain(text: str) -> str:
    """``text`` where Streamlit reads Markdown: a ``$`` starts a formula, a ``*`` or a ``_`` a style."""
    for c in "\\$*_~[]`":
        text = text.replace(c, "\\" + c)
    return text
