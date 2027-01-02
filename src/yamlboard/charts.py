"""The chart of an aggregate result: one row group on the axis, optionally split by a column field, or several
measures over it (a combo: each one a column, a line or an area, on the primary or the secondary axis).

Shared by the board and the dev app, so a report's chart looks the same in both. Bars and slices of a
date grouped by a grain sit on a band axis, one per period (``2026-03``), not on a continuous timeline
where a month is one hair-thin day. Lines and areas keep a time axis, with one tick per period when the
periods are few.

An empty cell, a period with no rows or a split value missing at a row group, is a row ``fill`` adds with no
measure: the chart leaves a gap there and a line breaks, unless the chart's format says zero or connect (Excel's
*Hidden and empty cells*).
"""

from __future__ import annotations

import base64
import itertools
import json
import textwrap
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import altair as alt
import numpy as np
import pandas as pd

from yamlboard import formats, theme, times
from yamlboard import query as q
from yamlboard.formats import Formats
from yamlboard.i18n import ENGLISH, known, mark, number, spoken, tr, trn, within
from yamlboard.schema import (
    AGG_LABELS,  # noqa: F401  page_parts reads it here
    EMPTY,
    Aggregation,
    AxisDef,
    AxisSide,
    ChartFormat,
    ChartType,
    Empty,
    FieldDef,
    FieldType,
    Grain,
    Report,
    Series,
    Share,
    Units,
    value_key,
)

PALETTE = theme.SERIES[theme.LIGHT]  # the series' colours without a theme; ``theme.series`` is the board's
BANDED = (ChartType.COLUMN, ChartType.COLUMN_STACKED, ChartType.BAR, ChartType.BAR_STACKED, ChartType.COLUMN_PERCENT,
          ChartType.BAR_PERCENT)
BARS = (ChartType.BAR, ChartType.BAR_STACKED, ChartType.BAR_PERCENT)  # across: the measure on the x axis
PERCENT = (ChartType.COLUMN_PERCENT, ChartType.BAR_PERCENT)
# The charts whose measures can each have a chart of their own (a combo): the upright ones. Bars run across, a pie
# shows one measure.
COMBO = (ChartType.COLUMN, ChartType.COLUMN_STACKED, ChartType.COLUMN_PERCENT, ChartType.LINE, ChartType.AREA)
# d3 time formats of a time axis, per grain (%G-W%V: the ISO week).
AXIS_FORMATS = {Grain.MINUTE: "%Y-%m-%d %H:%M", Grain.HOUR: "%Y-%m-%d %H:00", Grain.DAY: "%Y-%m-%d",
                Grain.WEEK: "%G-W%V", Grain.MONTH: "%Y-%m", Grain.QUARTER: "%Y-Q%q", Grain.YEAR: "%Y"}
DAY_FORMAT = "%Y-%m-%d"
MAX_TICKS = 24
# What a report on incidents wants: red, dark red, bright green, grey.
INCIDENTS = ["#d00000", "#8b1a00", "#00cc00", "#9e9e9e"]
SERIES = "*"  # the colour key of a chart with one series: no split, no slices
# A chart of several measures draws them as series: the colour key of their legend, and the two columns of its
# data, one row per row group and measure.
MEASURE, VALUE = "__measure", "__value"
# The selections a chart reports to Python: a click on a mark, a click on the legend (see ``picked``).
CLICK, LEGEND = "click", "legend"
# The fields a pie, a donut or a stacked chart computes for its tooltip: the sum of the slices (or of one column
# or bar), a slice's measure and its share of that sum.
TOTAL, SHARE = "__total", "__share"
# The measures an empty cell reads 0 on with ``Empty.ZERO``: no rows, nothing counted or summed. An average, a min,
# a max or a median of no rows has no value: a gap.
ADDITIVE = (Aggregation.COUNT, Aggregation.COUNT_DISTINCT, Aggregation.SUM)
# The share line (``view.share``): the columns ``add_share`` gives the chart's rows, the same on every row of a row
# group: the percentage, the sum of the listed values, the sum of them all. Drawn over these charts only, and of
# these aggregations: a sum of averages or of distinct counts means nothing.
LINE, PART, WHOLE = "__line", "__part", "__whole"
LINE_COLUMNS = (LINE, PART, WHOLE)
LINE_NAME = "__line_name"  # the line's name, on the same rows
# A chart that keeps its split with several measures (``keeps_split``): what marks the rows of the other measures, one
# per row group, and the selection a click on their points makes.
WHOLE_ROW, ROW_CLICK = "__whole_row", "click_row"  # the mark: the measure's name
SHARE_CHARTS = (ChartType.COLUMN, ChartType.COLUMN_STACKED, ChartType.COLUMN_PERCENT)
LABEL_VALUES, LABEL_CHARS = 3, 40  # of the line's default name
# Display units: what an axis's values are divided by, and the text after them.
UNITS = {Units.THOUSANDS: (1_000, " k"), Units.MILLIONS: (1_000_000, " M"), Units.BILLIONS: (1_000_000_000, " bn")}


def quick_colors() -> list[str]:
    """The colours offered in one click on the board, beside the picker."""
    return list(dict.fromkeys([c.lower() for c in theme.series()] + INCIDENTS))


def swatch(hex_color: str) -> str:
    """A pill's label: a square of the colour, as an inline SVG image (a pill shows images like icons)."""
    svg = f"<svg xmlns='http://www.w3.org/2000/svg' width='16' height='16'><rect width='16' height='16' rx='3' fill='{hex_color}'/></svg>"
    return f"![{hex_color}](data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()})"

_CHART_NAMES = {
    ChartType.COLUMN: mark("Column"), ChartType.COLUMN_STACKED: mark("Stacked column"),
    ChartType.COLUMN_PERCENT: mark("100% stacked column"), ChartType.BAR: mark("Bar"), ChartType.BAR_STACKED: mark("Stacked bar"),
    ChartType.BAR_PERCENT: mark("100% stacked bar"), ChartType.LINE: mark("Line"), ChartType.AREA: mark("Area"),
    ChartType.PIE: mark("Pie"), ChartType.DONUT: mark("Donut"), ChartType.KPI: mark("KPI cards")}
_OF = {Aggregation.COUNT: mark("Count of {field}"), Aggregation.COUNT_DISTINCT: mark("Distinct count of {field}"),
       Aggregation.SUM: mark("Sum of {field}"), Aggregation.AVG: mark("Average of {field}"), Aggregation.MIN: mark("Min of {field}"),
       Aggregation.MAX: mark("Max of {field}"), Aggregation.MEDIAN: mark("Median of {field}"),
       Aggregation.P90: mark("90th percentile of {field}"), Aggregation.P95: mark("95th percentile of {field}")}


def chart_name(c: ChartType) -> str:
    return known(_CHART_NAMES[c])


def grain_name(g: Grain) -> str:
    """``month``."""
    return known(_GRAINS[g])


_GRAINS = {Grain.MINUTE: mark("minute"), Grain.HOUR: mark("hour"), Grain.DAY: mark("day"), Grain.WEEK: mark("week"),
           Grain.MONTH: mark("month"), Grain.QUARTER: mark("quarter"), Grain.YEAR: mark("year")}


def measure_label(report: Report, m: q.Measure) -> str:
    """What the page calls a measure, in the reader's language."""
    if m.field == "*":
        return tr("Row count")
    title = " ".join(report.field_map[m.field].title.splitlines())  # a value of the chart: Vega's parser refuses U+2028 in one
    if m.aggregation in _OF:
        return known(_OF[m.aggregation]).replace("{field}", title)
    return tr("{name} of {field}", name=report.aggregations[m.aggregation].label or m.aggregation.value, field=title)


def measure_key(report: Report, m: q.Measure) -> str:
    """The key of a measure's colour, in a saved view or a dashboard: its label in English and in the report's own words,
    whoever reads the page."""
    with spoken(ENGLISH):
        return measure_label(report.own, m)


def series_names(report: Report, measures: Iterable[q.Measure]) -> dict[str, str]:
    """What a chart or a table of several measures calls each, by alias: its label, and what tells it from another of the
    same label (two fields with one label, an aggregation called as a built-in one is in the reader's language)."""
    measures = list(measures)
    names = {m.alias: measure_label(report, m) for m in measures}
    for label in {n for n in names.values() if list(names.values()).count(n) > 1}:
        alike = [m for m in measures if names[m.alias] == label]
        for tell in (lambda m: m.field, lambda m: m.aggregation.value, lambda m: m.alias):
            own = {m.alias: f"{label} ({tell(m)})" for m in alike}
            if len(set(own.values())) == len(own) and not set(own.values()) & set(names.values()):
                break
        names |= own
    return names


def series_hues(report: Report, measures: Iterable[q.Measure], by_key: Mapping[str, str]) -> dict[str, str]:
    """The colour of each measure, by alias, of those of their keys: two of one key do not look alike."""
    hues: dict[str, str] = {}
    seen: set[str] = set()
    for m in measures:
        key = measure_key(report, m)
        hues[m.alias] = theme.apart([*by_key.values(), *hues.values()], [*theme.series(), theme.line(), theme.ink()]) \
            if key in seen else by_key[key]
        seen.add(key)
    return hues


def measure_labels(report: Report, measures: Iterable[q.Measure]) -> dict[str, str]:
    """What the page calls each measure, by the key of its colour."""
    return {measure_key(report, m): measure_label(report, m) for m in measures}


def adds_up(report: Report, kind: ChartType, measures: q.Measure | Sequence[q.Measure], color: str | None,
            fmt: ChartFormat | None = None, x: str | None = None, x_grain: Grain | None = None,
            color_grain: Grain | None = None) -> str | None:
    """Why a page draws no chart: it would add up a measure whose results do not add up (``query.adds_up``)."""
    known = q.vouched(report, kind, _measures(measures), x, color, x_grain, color_grain)
    if not (m := q.adds_up(report, kind, _measures(measures), color is not None, fmt, known)):
        return None
    label = measure_label(report, m)
    if q.own_area(kind, _measures(measures), color is not None, fmt):
        return (tr("The {label} is split and drawn as an area, which adds up its parts, and it cannot be added up: pick a line for it.",
                   label=label) if kind.stacked else
                tr("The {label} is split and drawn as an area, which adds up its parts, and it cannot be added up: pick a column or a "
                   "line for it.", label=label))
    shape = {ChartType.PIE: tr("A pie"), ChartType.DONUT: tr("A donut"), ChartType.AREA: tr("A split area chart")}.get(
        kind, tr("A percent chart") if kind in PERCENT else tr("A stacked chart"))
    return tr("{shape} adds up its parts, and the {label} cannot be added up: pick a column, a bar or a line chart.", shape=shape,
              label=label)


def instead(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: Sequence[q.Measure], color: str | None,
            fmt: ChartFormat, x_grain: Grain | None = None,
            color_grain: Grain | None = None) -> tuple[ChartType, ChartFormat, str | None]:
    """The chart and the format that draw ``df``, the rows before ``fill``, and what the page says above it: that its parts do
    not add up (``_added``), that a share of a negative number means nothing, that a stack has no log scale."""
    kind, fmt, note = _added(df, kind, report, x, measures, color, fmt, x_grain, color_grain)
    notes = [note] if note else []
    if kind.one_dimension or kind in PERCENT:
        below = [m for m in q.added(kind, measures, color is not None, fmt) if (pd.to_numeric(df[m.alias], errors="coerce") < 0).any()]
        if below:
            notes.append(tr("{measures}: some values are below zero, and a share of them means nothing. Columns or lines show them.",
                            measures=_and([measure_label(report, m) for m in below])))
    linear = {side: a.model_copy(update={"log": False}) for side, a in fmt.axes.items() if a.log and side in _piled(kind, measures, color, fmt)}
    if linear:  # a log scale has no zero to stack from: Vega-Lite draws an empty frame
        fmt = replace(fmt, axes={**fmt.axes, **linear})
        notes.append(tr("A log scale cannot show a stack or an area: this one is linear. Columns or lines can have it."))
    return kind, fmt, " ".join(notes) or None


def _piled(kind: ChartType, measures: Sequence[q.Measure], color: str | None, fmt: ChartFormat) -> set[AxisSide]:
    """The axes, as the chart draws them, that bars stacked on one another or an area start from the zero of. A 100% chart's
    own has no scale to set, unless another measure shares it."""
    stacked = (ChartType.COLUMN_STACKED, ChartType.BAR_STACKED, ChartType.AREA)
    if kind.one_dimension or kind.cards:
        return set()
    if len(measures) == 1:
        return {AxisSide.PRIMARY} if kind in stacked else set()
    # Split, the first measure's own chart is the one drawn; without a split, a share has no axis of its own.
    drawn_as = q.split_kind(kind, fmt.chart_of(measures[0].alias)) if color is not None else ChartType.COLUMN
    sides = split_sides(drawn_as, measures, fmt)
    if color is not None:
        first, *others = [m.alias for m in measures]
        shapes = {first: q.split_kind(kind, fmt.chart_of(first)), **{a: fmt.chart_of(a) for a in others}}
        return {sides[a] for a, s in shapes.items() if s in stacked}
    drawn = marks(kind, measures, fmt)
    bars = {sides[a] for a, mk in drawn.items() if mk in (ChartType.COLUMN, ChartType.BAR)} if kind.stacked else set()
    if kind in PERCENT:
        bars &= {sides[a] for a, mk in drawn.items() if mk not in (ChartType.COLUMN, ChartType.BAR)}
    return bars | {sides[a] for a, mk in drawn.items() if mk is ChartType.AREA}


def _added(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: Sequence[q.Measure], color: str | None,
           fmt: ChartFormat, x_grain: Grain | None, color_grain: Grain | None) -> tuple[ChartType, ChartFormat, str | None]:
    """What the page says where the parts that a chart adds up do not add up. The chart picked is the chart drawn: only, among several measures that do add up, one that does not leaves
    their stack for a line. None: nothing to say, as of a stack of one part a bar, or of a chart that ``adds_up`` refuses."""
    known = q.vouched(report, kind, measures, x, color, x_grain, color_grain)
    parts = q.added(kind, measures, color is not None, fmt)
    wrong = [m for m in parts if not q.summed(report, m) and m not in known]
    if not wrong or q.adds_up(report, kind, measures, color is not None, fmt, known):
        return kind, fmt, None
    if color is None and not kind.one_dimension and len(measures) == 1:  # one part a bar (``unsplit_stack``)
        return kind, fmt, None
    labels, one = [measure_label(report, m) for m in wrong], len(wrong) == 1
    if color is None and not kind.one_dimension and len(parts) - len(wrong) > 1 and kind in COMBO:  # the others stay stacked
        series = {m.alias: Series(ChartType.LINE, AxisSide.SECONDARY if kind in PERCENT else fmt.axis_of(m.alias)) for m in wrong}
        return kind, replace(fmt, series={**fmt.series, **series}), (
            tr("{measure} does not add up: drawn as a line, not in the stack.", measure=labels[0]) if one else
            tr("{measures} do not add up: drawn as lines, not in the stack.", measures=_and(labels)))
    first = measures[0].alias
    shape = q.split_kind(kind, fmt.chart_of(first)) if keeps_split(kind, measures, color) else kind
    if color is not None and shape not in PERCENT and not kind.one_dimension and _one_part(df, x, color, first, shape):
        return kind, fmt, None
    if kind.one_dimension or shape in PERCENT:
        return kind, fmt, (
            tr("{measure} does not add up: each share is of the sum of the parts shown, not of a real total.", measure=labels[0]) if one else
            tr("{measures} do not add up: each share is of the sum of the parts shown, not of a real total.", measures=_and(labels)))
    return kind, fmt, (tr("{measure} does not add up: compare the parts, their sum is not a real total.", measure=labels[0]) if one else
                       tr("{measures} do not add up: compare the parts, their sum is not a real total.", measures=_and(labels)))


def unsplit_stack(kind: ChartType, report: Report, measures: Sequence[q.Measure], color: str | None, df: pd.DataFrame | None = None) -> str | None:
    """Why a stack looks like plain columns or bars: it has one part a bar. None: it has more, or is no stack."""
    if not kind.stacked:
        return None
    if color is None:
        return tr("Nothing to stack yet: pick a field in “Split by”.") if len(measures) == 1 else None
    if df is None or df[color].nunique(dropna=False) != 1:
        return None
    return tr("Nothing to stack: {field} has one value here.", field=report.field_map[color].title)


def _one_part(df: pd.DataFrame, x: str, color: str, alias: str, shape: ChartType) -> bool:
    """Whether nothing is stacked on anything: one ``color`` value in each bar, or in the whole of an area chart."""
    rows = df[df[alias].notna()]
    if shape is ChartType.AREA:
        return rows[color].nunique(dropna=False) <= 1
    return not (rows.groupby(x, dropna=False)[color].nunique(dropna=False) > 1).any()


def _measures(measure: q.Measure | Sequence[q.Measure]) -> list[q.Measure]:
    return [measure] if isinstance(measure, q.Measure) else list(measure)


def _and(texts: Sequence[str]) -> str:
    """``A``, ``A and B``, ``A, B and C``."""
    return texts[0] if len(texts) == 1 else tr("{names} and {last}", names=", ".join(texts[:-1]), last=texts[-1])


def title(report: Report, measure: q.Measure | Sequence[q.Measure], x: str | None, x_grain: Grain | None = None,
          color: str | None = None, color_grain: Grain | None = None) -> str:
    """``Sum of Amount by Order date (month), split by Region``, ``Sum of Amount and Row count by Region``: the
    field labels as the report writes them."""
    fields = report.field_map

    def name(f: str, g: Grain | None) -> str:
        return fields[f].title + (f" ({grain_name(g)})" if g else "")

    labels = [measure_label(report, m) for m in _measures(measure)]
    text = _and(labels[:1] if color else labels)
    if x:
        text = tr("{measures} by {field}", measures=text, field=name(x, x_grain))
    if color:
        text = tr("{chart}, split by {field}", chart=text, field=name(color, color_grain))
        if labels[1:]:
            text = tr("{chart}, with {measures}", chart=text, measures=_and(labels[1:]))
    return text


AMOUNTS = (Aggregation.SUM, Aggregation.AVG, Aggregation.MIN, Aggregation.MAX, Aggregation.MEDIAN, Aggregation.P90, Aggregation.P95)


def sign(report: Report, measure: q.Measure) -> formats.Sign:
    """The currency of a measure's numbers, as the board writes it: the field's, where they are amounts of it and not a count."""
    field = report.field_map.get(measure.field)
    return formats.of(report).sign(field.currency if field and measure.aggregation in AMOUNTS else None)


def money(report: Report, measures: Sequence[q.Measure], axis: AxisDef) -> AxisDef:
    """``axis`` with the currency its measures share. A text of its own, before or after, wins; measures of two currencies have
    none."""
    signs = {sign(report, m) for m in measures}
    if axis.prefix or axis.suffix or axis.units is Units.PERCENT or len(signs) != 1:
        return axis
    before, after = signs.pop()
    return axis.model_copy(update={"prefix": before, "suffix": after}) if before or after else axis


def with_money(report: Report, kind: ChartType, measures: Sequence[q.Measure], color: str | None, fmt: ChartFormat | None) -> ChartFormat:
    """``fmt`` with each value axis in the currency of its measures."""
    fmt = fmt or ChartFormat()
    if keeps_split(kind, measures, color):
        sides = split_sides(kind, measures, fmt)
    else:
        sides = {m.alias: fmt.axis_of(m.alias) for m in measures}
        if len(set(sides.values())) < 2:
            sides = dict.fromkeys(sides, AxisSide.PRIMARY)
    axes = {side: money(report, on, fmt.axis(side)) for side in AxisSide if (on := [m for m in measures if sides[m.alias] is side])}
    changed = {side: a for side, a in axes.items() if a != fmt.axis(side)}
    return replace(fmt, axes={**fmt.axes, **changed}) if changed else fmt


def axis_format(report: Report, grain: Grain) -> str:
    """How a time axis writes a period, as ``times.period_label`` does."""
    return formats.of(report).d3(DAY_FORMAT if grain is Grain.WEEK and report.first_day else AXIS_FORMATS[grain])


def _ticks(values: pd.Series) -> list[str]:
    """A time axis's tick values: ISO-8601 UTC instants. Streamlit's Vega-Lite draws no label at epoch milliseconds."""
    ts = pd.to_datetime(values, utc=True).drop_duplicates().sort_values()
    return ts.dt.strftime("%Y-%m-%dT%H:%M:%SZ").tolist()


def _instants(values: pd.Series) -> pd.Series:
    """Dates as instants in UTC. A day without a zone reaches the browser as midnight in its own: a click on it filtered
    another day than the one shown."""
    if isinstance(values.dtype, pd.DatetimeTZDtype):
        return values
    try:
        return pd.to_datetime(values, utc=True)
    except (ValueError, OverflowError):  # the year 9999: as it is
        return values


DATE = "__date"  # a date as its tooltip writes it


# What a time axis is cut by when yamlboard writes it: minutes, then days, then months.
_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 180, 360, 720)
_CLOCK_TICKS = 8  # labels of a day and an hour, side by side in a chart as wide as a laptop's


def clock_ticks(values: pd.Series, zone: str, grain: Grain | None) -> list[datetime]:
    """Where a time axis of instants has its labels, round times of the clock of ``zone``: neither Vega nor Plotly knows
    another zone than UTC and the browser's. The points themselves when they are few."""
    known = pd.to_datetime(values, utc=True).dropna().drop_duplicates().sort_values().dt.tz_localize(None)
    if known.empty:
        return []
    if grain and len(known) <= MAX_TICKS:
        return [t.to_pydatetime() for t in known]
    first, last = known.iloc[0].to_pydatetime(), known.iloc[-1].to_pydatetime()
    start, end = times.wall(first, zone), times.wall(last, zone)
    minutes = next((s for s in _STEPS if (end - start) / timedelta(minutes=s) <= _CLOCK_TICKS), None)
    days = (end - start).days
    freq = (f"{minutes}min" if minutes else f"{-(-days // _CLOCK_TICKS)}D" if days <= 60 else
            f"{-(-days // (30 * _CLOCK_TICKS))}MS")
    there = pd.date_range(pd.Timestamp(start).floor(f"{minutes}min" if minutes else "D"), end, freq=freq)
    found = dict.fromkeys(times.utc(t.to_pydatetime(), zone) for t in there)
    return [t for t in found if first <= t <= last] or [first]


def clock_text(at: Sequence[datetime], zone: str) -> list[str]:
    """Instants as the labels of an axis: the day alone where all are midnights."""
    said = times.period_label(pd.Series(pd.to_datetime(list(at), utc=True)), Grain.MINUTE, 0, zone).tolist()
    return [t.removesuffix(" 00:00") for t in said] if all(t.endswith(" 00:00") for t in said) else said


def on_the_clock(field: FieldDef, grain: Grain | None) -> bool:
    """Whether a time axis of ``field`` holds instants to write by the clock of its zone: not days, already named there."""
    return field.zone is not None and grain in (None, Grain.MINUTE, Grain.HOUR)


def _by_clock(value: str, values: pd.Series, zone: str, written: str) -> str:
    """A Vega expression: the time of the clock of ``zone`` at the instant ``value``, among ``values``, as d3's ``written``."""
    known = pd.to_datetime(values, utc=True).dropna()
    if known.empty:
        return "null"
    first, last = (t.tz_convert(None).to_pydatetime() for t in (known.min(), known.max()))
    found = times.changes(zone)
    ends = (times.LAST, *(start for start, _ in found))
    near = [(i, c) for i, (c, end) in enumerate(zip(found, ends, strict=False)) if c[0] <= last and end > first] or [(0, found[0])]
    at = f"toNumber(toDate({value}))"
    offset, again = str(near[-1][1][1] * 1000), "''"
    for i, (start, seconds) in reversed(near[:-1]):
        ms = int(pd.Timestamp(start, tz="UTC").timestamp() * 1000)
        offset = f"({at} >= {ms} ? {seconds * 1000} : {offset})"
        if (before := found[i + 1][1]) > seconds:
            sign, m = "-" if seconds < 0 else "+", abs(seconds) // 60
            again = f"({at} >= {ms} && {at} < {ms + (before - seconds) * 1000} ? ' {sign}{m // 60:02d}:{m % 60:02d}' : {again})"
    for end, sign in zip(times.ENDS, ("<", ">="), strict=True):  # no clock there (``times.wall``)
        if first < end if sign == "<" else last >= end:
            offset = f"({at} {sign} {(end - datetime(1970, 1, 1)) // timedelta(milliseconds=1)} ? 0 : {offset})"
    return f"utcFormat({at} + {offset}, '{written}')" + ("" if again == "''" else f" + {again}")


def _time_of(values: pd.Series, grain: Grain | None) -> str:
    """The time a tooltip writes after the day: of an hour or a minute, and without a ``grain`` when one of ``values`` has any."""
    at = _instants(values).dropna()
    if grain in (Grain.HOUR, Grain.MINUTE):
        return " %H:%M"
    if grain is None and pd.api.types.is_datetime64_any_dtype(at) and (at != at.dt.normalize()).any():
        return " %H:%M:%S" if (at != at.dt.floor("min")).any() else " %H:%M"
    return ""


def _dated(chart: alt.Chart, x: str, report: Report, grain: Grain | None, values: pd.Series) -> alt.Chart:
    """``chart`` with the date ``x`` as text, in UTC as its axis has it: Vega-Lite writes a tooltip's in the browser's zone,
    so west of UTC a day was the one before. Of a board with a time zone, an instant by the clock there. ``values``: those of
    ``x``."""
    field, fm, timed = report.field_map[x], formats.of(report), _time_of(values, grain)
    x = f"datum[{_quote(x)}]"
    if on_the_clock(field, grain):
        return chart.transform_calculate(**{
            DATE: f"{x} == null ? null : " + _by_clock(x, values, field.zone, fm.d3(f"%Y-%m-%d{timed or ' %H:%M'}"))})
    written = fm.d3(f"%Y-%m-%d{timed}") if fm.dates else f"%b %d, %Y{timed}"
    return chart.transform_calculate(**{DATE: f"{x} == null ? null : utcFormat(toDate({x}), '{written}')"})


def _units(chart: Any) -> Iterator[alt.Chart]:
    """The charts of a layered one, at any depth; itself, when it is not."""
    if isinstance(chart, alt.LayerChart):
        for layer in chart.layer:
            yield from _units(layer)
    else:
        yield chart


def _channel(value: Any, key: str, expr: str) -> None:
    """The labels of an axis or a legend through ``expr``."""
    now = value[key]
    if now is not None:
        value[key] = (alt.Axis if key == "axis" else alt.Legend)(**({} if now is alt.Undefined else now.to_dict()), labelExpr=expr)


def _written(chart: Any, report: Report, dates: Collection[str], measures: Sequence[q.Measure]) -> Any:
    """``chart`` in the report's formats (``formats``): what it shows, its data as they were, so that a colour, a click and the
    order of the bands do not change. ``dates``: the fields that hold a day or a period, whose texts are ISO's."""
    fm = formats.of(report)
    signs = {m.alias: s for m in measures if (s := sign(report, m)) != formats.NO_SIGN}
    if fm == formats.PLAIN and not signs:
        return chart
    signs |= {PART: signs[measures[0].alias], WHOLE: signs[measures[0].alias]} if measures and measures[0].alias in signs else {}
    for unit in _units(chart):
        encoding = unit.encoding
        for name, key in (("x", "axis"), ("y", "axis"), ("color", "legend")):
            channel = encoding[name]
            if fm.dates and channel is not alt.Undefined and channel.shorthand in {f"{d}:{t}" for d in dates for t in "NO"}:
                _channel(channel, key, fm.vega("datum.label"))
        tips = encoding["tooltip"]
        if not isinstance(tips, list):
            continue
        said: dict[str, str] = {}
        for i, tip in enumerate(tips):
            field, _, kind = str(tip.shorthand).rpartition(":")
            field, kind = (field, kind) if kind in ("N", "O", "Q", "T") and field else (str(tip.shorthand), "")
            if field in dates and fm.dates and kind != "T":
                name = f"__said_{i}"
                value = f"datum[{_quote(field)}]"
                said[name] = f"{value} == null ? null : " + fm.vega(f"toString({value})")
                tips[i] = alt.Tooltip(f"{name}:N", title=tip._get("title"))
            elif field in signs or (field == VALUE and signs):
                name = f"__said_{i}"
                said[name] = _amount(f"datum[{_quote(field)}]", _quoted(signs[field]) if field in signs else _by_name(report, measures))
                tips[i] = alt.Tooltip(f"{name}:N", title=tip._get("title"))
            elif fm.numbers and tip._get("format") is alt.Undefined and field not in dates and kind in ("Q", "") and _numeric(unit, chart, field):
                tips[i] = alt.Tooltip(f"{field}:Q", title=tip._get("title"), format=",.12~g")
        if said:
            own = [] if unit.transform is alt.Undefined else list(unit.transform)
            unit.transform = own + [alt.CalculateTransform(**{"as": k, "calculate": v}) for k, v in said.items()]
    return chart.configure(locale=fm.locale) if fm.numbers else chart


def _quoted(sign: formats.Sign) -> tuple[str, str]:
    return _quote(sign[0]), _quote(sign[1])


def _by_name(report: Report, measures: Sequence[q.Measure]) -> tuple[str, str]:
    """The currency of a row of ``_combo``, which names its measure."""
    names = series_names(report, measures)
    signs = {names[m.alias]: sign(report, m) for m in measures}
    return tuple(f"({json.dumps({k: v[i] for k, v in signs.items()}, ensure_ascii=False)})[datum[{_quote(MEASURE)}]]" for i in (0, 1))


def _amount(value: str, sign: tuple[str, str]) -> str:
    """``formats.signed`` in Vega, on a number of a row; both parts of ``sign`` are expressions."""
    return f"isValid({value}) ? ({value} < 0 ? '-' : '') + {sign[0]} + format(abs({value}), ',.12~g') + {sign[1]} : null"


def _numeric(unit: alt.Chart, chart: Any, field: str) -> bool:
    """Whether ``field`` is a column of numbers of the data a layer draws, its own or the chart's."""
    data = next((d for d in (unit.data, getattr(chart, "data", None)) if isinstance(d, pd.DataFrame)), None)
    if data is None or field not in data:
        return field == VALUE
    return pd.api.types.is_numeric_dtype(data[field]) and not pd.api.types.is_bool_dtype(data[field])


def _text(values: pd.Series, temporal: bool, grain: Grain | None, first_day: int | None = None, zone: Any = ...) -> pd.Series:
    """Values as a legend shows them, the keys of their colours: a period of a grouped date, else the value. ``zone``: the
    field's (``FieldDef.zone``), which a date cannot leave out: it would be written in UTC, with no error."""
    if temporal and grain and first_day is None:
        raise TypeError("a period's name needs the first day of the board's week (`report.first_day`)")
    if temporal and zone is ...:
        raise TypeError("a date's text needs the time zone of its field (`FieldDef.zone`, None for UTC)")
    if temporal and grain:
        return times.period_label(values, grain, first_day, zone)
    if temporal and zone:
        values = times.on_clock(values, zone)

    def one(v: Any) -> str:
        if pd.isna(v):
            return EMPTY
        if isinstance(v, float) and v.is_integer():  # an integer column with a NULL comes back as floats
            v = int(v)
        return value_key(v.item() if hasattr(v, "item") else v)

    return values.map(one).astype(object)


def _with_share(chart: alt.Chart, y: str, y_title: str, tooltip: list[alt.Tooltip],
                groupby: list[str], fm: Formats, currency: formats.Sign = formats.NO_SIGN) -> tuple[alt.Chart, list[alt.Tooltip]]:
    """``chart`` computing each mark's measure with its share of its group's sum, ``13502 (95.9%)``, and
    ``tooltip`` showing that instead of the bare measure. ``groupby``: none for a pie (the whole)."""
    total = {TOTAL: f"sum({y})"}
    value, share = f"datum[{y!r}]", f"datum[{y!r}] / datum[{TOTAL!r}]"
    shown = f"format({value}, ',.12~g')" if fm.numbers else value
    if currency != formats.NO_SIGN:
        shown = f"({_amount(value, _quoted(currency))})"
    chart = (chart.transform_joinaggregate(**total, groupby=groupby) if groupby else
             chart.transform_joinaggregate(**total)).transform_calculate(
        **{SHARE: f"isValid({value}) ? {shown} + ' (' + format({share}, '.1%') + ')' : {shown}"})
    return chart, [alt.Tooltip(f"{SHARE}:N", title=y_title) if t.shorthand == y else t for t in tooltip]


def several(kind: ChartType, measures: Sequence[q.Measure]) -> bool:
    """Whether the chart draws several measures, each a series: not a pie, which shows its first."""
    return len(measures) > 1 and not kind.one_dimension


def keeps_split(kind: ChartType, measures: Sequence[q.Measure], color: str | None) -> bool:
    """Whether the chart splits its first measure by ``color`` and draws the others over it, each a series of the row
    group's own value (``view.split_first``). Their numbers come from a statement grouped by the row group alone: an
    average, a median or a distinct count is not the sum of its parts' (``fill_split``)."""
    return color is not None and several(kind, measures) and not kind.cards


def legend(df: pd.DataFrame, kind: ChartType, report: Report, x: str, color: str | None = None,
           x_grain: Grain | None = None, color_grain: Grain | None = None,
           measures: Sequence[q.Measure] = ()) -> tuple[str | None, list[str]]:
    """The field the chart colours by (the slices of a pie, else the split, else none) and its values as text,
    in legend order (the values' own order, empty last). One series: (None, [SERIES]). Several ``measures``:
    (MEASURE, the keys of their colours: ``measure_labels``)."""
    if several(kind, measures) and not color:
        return MEASURE, [measure_key(report, m) for m in measures]
    field, grain = (x, x_grain) if kind.one_dimension else (color, color_grain)
    if not field:
        return None, [SERIES]
    values = q.ordered(report, df[[field]].drop_duplicates(), field)[field]
    return field, _text(values, report.field_map[field].type.temporal, grain, report.first_day, report.field_map[field].zone).drop_duplicates().tolist()


def palette(report: Report, field: str | None, values: list[str],
            colors: Mapping[str, str] | None = None) -> dict[str, str]:
    """Each value's colour: the user's (``colors``), else the report's, else the palette's in legend order."""
    if field is None:
        preset = {SERIES: report.view.color} if report.view.color else {}
    else:
        preset = report.field_map[field].colors if field in report.field_map else {}
    chosen = {**preset, **(colors or {})}
    hues = theme.series()
    return {v: chosen.get(v, hues[i % len(hues)]) for i, v in enumerate(values)}


PLACE = "__place"  # a split value's place in its stack
NAMED = 8  # the split values a legend names by itself, and the colours it has for them: past that, colours were used twice


def largest(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: Sequence[q.Measure], color: str | None,
            x_grain: Grain | None = None, color_grain: Grain | None = None, colors: Mapping[str, str] | None = None,
            before: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """The split values that a chart of more than ``NAMED`` names, in legend order, each with its colour: all those given one
    (``colors``, the report's), then up to ``NAMED`` those named ``before`` that are still there, in the same colour, and the largest,
    by the sum of their absolute values. None: a chart that names them all, or has no split."""
    if kind.one_dimension or not color or (several(kind, measures) and not keeps_split(kind, measures, color)):
        return None
    if df[color].nunique(dropna=False) <= NAMED:  # most charts: nothing else to work out
        return None
    _, values = legend(df, kind, report, x, color, x_grain, color_grain)
    if len(values) <= NAMED:
        return None
    field = report.field_map[color]
    texts = _text(df[color], field.type.temporal, color_grain, report.first_day, field.zone)
    sums = pd.to_numeric(df[measures[0].alias]).abs().groupby(texts.to_numpy()).sum()
    by_size = sorted(values, key=lambda v: -float(sums.get(v, 0)))  # as large: in legend order
    given = {**field.colors, **(colors or {})}
    chosen = [v for v in values if v in given]
    kept = {v: hue for v, hue in (before or {}).items() if v in sums.index and v not in given}
    rest = [v for v in dict.fromkeys((*(v for v in by_size if v in kept), *by_size)) if v not in given]
    picked = {*chosen, *rest[:max(0, NAMED - len(chosen))]}
    if len(picked) == len(values):
        return None
    taken = {given[v].upper() for v in chosen}  # a colour given to one is no other's, its owner's until then either
    hues = {v: hue for v, hue in kept.items() if v in picked and hue.upper() not in taken}
    taken |= {hue.upper() for hue in hues.values()}
    free = itertools.cycle([h for h in theme.few() if h.upper() not in taken] or theme.few())
    return {v: given.get(v) or hues.get(v) or next(free) for v in values if v in picked}


def on_this_side(named: Mapping[str, str] | None) -> dict[str, str] | None:
    """``named`` (``largest``) as a reader of one side of the theme saw it, for a file that is drawn on another: the same values,
    each in the colour of the same place."""
    here, there = theme.few(), {h: i for side in reversed(theme.current().sides) for i, h in enumerate(theme.few(side))}
    return {v: here[there[h] % len(here)] if h in there and h not in here else h for v, h in named.items()} if named else None


def few_hues(report: Report, field: str, values: Iterable[str], named: Mapping[str, str], colors: Mapping[str, str] | None = None) -> dict[str, str]:
    """Every split value's colour in a chart that names a few (``largest``): the others are grey, but those given a colour."""
    grey = theme.others()
    return {v: grey for v in values} | dict(named) | dict(report.field_map[field].colors) | dict(colors or {})


def few_title(named: int, total: int) -> str:
    """What the legend says of it."""
    return tr("{n} of {total} named, the others in grey", n=number(named), total=number(total))


def _clear(used: Collection[str], candidates: Sequence[str]) -> Sequence[str]:
    """``candidates`` for a line over values in the colours ``used``: its greys last where some are in grey (``few_hues``)."""
    return theme.coloured_first(candidates) if theme.others() in used else candidates


def over_palette(report: Report, measures: Sequence[q.Measure], used: Iterable[str],
                 colors: Mapping[str, str] | None = None) -> dict[str, str]:
    """The colours of the measures drawn over a split one, by their key: the user's, else the first of the theme's
    that looks like no split value's (``used``) and no other line's."""
    taken, hues = list(used), {}
    for key in (measure_key(report, m) for m in measures):
        hues[key] = theme.apart(taken, _clear(taken, [*theme.series(), theme.line(), theme.ink()]))
        taken.append(hues[key])
    return {key: (colors or {}).get(key, hue) for key, hue in hues.items()}


def line_color(report: Report, color: str | None, values: list[str], colors: Mapping[str, str] | None) -> str:
    """The share line's colour over columns split by ``color`` into ``values``."""
    used = palette(report, color, values, colors).values()
    return theme.apart(used, _clear(used, [theme.line(), *theme.series(), theme.ink()]))


def family(kind: ChartType, chart: ChartType | None = None) -> ChartType:
    """The mark a measure is drawn with: its own ``chart`` in a combo (column, line or area), else its chart's:
    COLUMN for any column chart, BAR for any bar chart, LINE, AREA."""
    if chart is not None and kind in COMBO:
        return chart
    if kind in BARS:
        return ChartType.BAR
    return kind if kind in (ChartType.LINE, ChartType.AREA) else ChartType.COLUMN


def marks(kind: ChartType, measures: Sequence[q.Measure], fmt: ChartFormat | None = None,
          color: str | None = None) -> dict[str, ChartType]:
    """Each measure's mark (``family``) by alias, in a chart of several measures; none in a chart of one. Split by
    ``color`` (``keeps_split``), the first has its own and the others are lines, or areas."""
    if not several(kind, measures):
        return {}
    fmt = fmt or ChartFormat()
    if color is not None:
        first, *others = measures
        return {first.alias: family(q.split_kind(kind, fmt.chart_of(first.alias))),
                **{m.alias: ChartType.AREA if fmt.chart_of(m.alias) is ChartType.AREA else ChartType.LINE for m in others}}
    return {m.alias: family(kind, fmt.chart_of(m.alias)) for m in measures}


def selections(kind: ChartType, x: str, color: str | None,
               drawn: Mapping[str, ChartType] | None = None) -> dict[str, list[str]]:
    """The fields each selection of the chart picks: a bar or a slice picks its row group and its split value, a
    line or an area only its series (a click on one is not on a period); the legend picks what it colours.
    ``drawn``: the ``marks`` of a chart of several measures, where a column or a bar picks its row group and
    nothing else picks (a measure is no filter); with a split too (``keeps_split``), the split measure picks as it does
    alone, and a point of the others its row group."""
    if drawn and color:
        return selections(q.split_kind(kind, next(iter(drawn.values()))), x, color) | {ROW_CLICK: [x]}
    if drawn:
        return {CLICK: [x]} if any(m in (ChartType.COLUMN, ChartType.BAR) for m in drawn.values()) else {}
    color = None if kind.one_dimension else color
    click = [color] if kind in (ChartType.LINE, ChartType.AREA) else [x, color]
    legend = x if kind.one_dimension else color
    out = {CLICK: [f for f in click if f]}
    if legend:
        out[LEGEND] = [legend]
    return {name: fields for name, fields in out.items() if fields}


def picked(df: pd.DataFrame, report: Report, state: Mapping[str, Any], x: str, color: str | None = None,
           x_grain: Grain | None = None, color_grain: Grain | None = None) -> list[tuple[str, Any, Grain | None]]:
    """What a click picked on the chart of ``df``, from its selection ``state`` (``{selection: [{field: value}]}``):
    each (field, value, grain), the value as the result holds it, not as the chart labels it (``2026-03`` back to
    the first of March, ``(empty)`` back to None)."""
    grains = {x: x_grain, **({color: color_grain} if color else {})}
    fields = report.field_map
    out: list[tuple[str, Any, Grain | None]] = []
    for points in state.values():
        for point in points if isinstance(points, list) else [points]:
            for f, v in (point.items() if isinstance(point, Mapping) else ()):
                if f not in grains:
                    continue
                temporal = fields[f].type.temporal
                labels = dict(zip(_text(df[f], temporal, grains[f], report.first_day, fields[f].zone), df[f], strict=True))
                if isinstance(v, str) and v in labels:
                    v = labels[v]
                elif temporal and isinstance(v, int | float):  # a time axis gives epoch milliseconds
                    v = pd.Timestamp(v, unit="ms", tz="UTC")
                v = None if v is None or pd.isna(v) else v
                item = (f, v.item() if hasattr(v, "item") else v, grains[f] if temporal else None)
                if item not in out:
                    out.append(item)
    return out


def share_label(s: Share, known: Sequence[Any] | None = None) -> str:
    """The share line's name: its own, else ``Share of A, B`` (``Share of A, B, C +2``). ``known``: the only values it
    may name (``add_share``), the others are counted."""
    if s.label:
        return s.label
    named = (s.values if known is None else known)[:LABEL_VALUES]
    if not named:
        return tr("Share of the listed values")
    names = ", ".join(value_key(v) for v in named)
    names = names if len(names) <= LABEL_CHARS else names[:LABEL_CHARS - 1] + "…"
    return tr("Share of {what}", what=names) + (f" +{len(s.values) - len(named)}" if len(s.values) > len(named) else "")


def no_share(report: Report, kind: ChartType, measures: Sequence[q.Measure], color: str | None) -> str | None:
    """Why this chart cannot have a share line; None: it can."""
    if kind not in SHARE_CHARTS:
        return tr("it is drawn over columns only")
    if len(measures) != 1:
        return tr("it needs one measure")
    if not q.summed(report, measures[0]) and measures[0] not in q.vouched(report, kind, measures, None, color):
        label = measure_label(report, measures[0])
        return tr("the {measure} cannot be added up: pick a row count, a count or a sum", measure=within(label))
    if color is None:
        return tr("the chart is not split")
    return tr("the chart is split by a date") if report.field_map[color].type.temporal else None


def _listed(values: pd.Series, ftype: FieldType, listed: Sequence[Any]) -> pd.Series:
    """Which of a split field's values the share line adds up (``query.same_as``)."""
    wanted = {q.same_as(ftype, v) for v in listed}
    return pd.Series([q.same_as(ftype, v) in wanted for v in values], index=values.index, dtype=bool)


def add_share(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: Sequence[q.Measure],
              color: str | None, fmt: ChartFormat, truncated: bool = False) -> tuple[pd.DataFrame, list[str]]:
    """``df``, the whole result before ``fill``, with the share line's columns, and what the page says of it: why
    there is no line, or what it leaves out. A row group with no total, a zero one or a negative amount has no
    share: a gap. ``truncated``: the result was cut, so its last row group misses values: a gap too. In a report with
    row-level security, a listed value the reader's rows do not hold is counted, never named: it may be of rows they
    must not know of."""
    s = fmt.share
    if s is None or (color is not None and s.field != color):
        return df, []
    if why := no_share(report, kind, measures, color):
        return df, [tr("No share line: {why}.", why=why) if report.reader_values and not s.label else
                    tr("No {name} line: {why}.", name=share_label(s), why=why)]
    y = pd.to_numeric(df[measures[0].alias]).astype(float)
    ftype = report.field_map[color].type
    listed = _listed(df[color], ftype, s.values)
    held = {q.same_as(ftype, v) for v in df[color].unique()}
    absent = [v for v in s.values if q.same_as(ftype, v) not in held]
    label = share_label(s, [v for v in s.values if v not in absent] if report.reader_values else None)
    by = df[x]
    part = y.where(listed).groupby(by, dropna=False).transform("sum")
    whole = y.groupby(by, dropna=False).transform("sum")
    negative = (y < 0).groupby(by, dropna=False).transform("any")
    known = (whole > 0) & ~negative
    if truncated and len(df):
        last = by.iloc[-1]
        known &= ~(by.isna() if pd.isna(last) else by == last)
    out = df.assign(**{LINE: (100 * part / whole.where(known)), PART: part.where(known), WHOLE: whole.where(known),
                       LINE_NAME: label})
    notes = []
    if below := by[negative].nunique(dropna=False):
        notes.append(tr("{label}: {n} without a share, for a negative amount.", label=label, n=number(below)))
    if absent and len(df):
        notes.append(trn("{label}: {n} of its values is not in these rows.", "{label}: {n} of its values are not in these rows.",
                         len(absent), label=label)
                     if report.reader_values else
                     tr("{label}: not in these rows: {values}.", label=label, values=", ".join(value_key(v) for v in absent)))
    return out, notes


def split_share(df: pd.DataFrame, x: str) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """The rows of a chart without the share line's columns, and the line's own: one per row group; None: no line."""
    if LINE not in df:
        return df, None
    line = df.groupby(x, dropna=False, sort=False)[list(LINE_COLUMNS)].max().reset_index()  # a row of ``fill`` has none
    line[LINE_NAME] = next(iter(df[LINE_NAME].dropna()), "")
    return df.drop(columns=[*LINE_COLUMNS, LINE_NAME]), line


def share_axis(a: AxisDef) -> tuple[AxisDef, float, float]:
    """The share line's axis: ``a``'s decimals and texts around a percentage, and its bounds, 0 to 100 unless ``a``
    says other ones. Its units and its log scale are not a percentage's."""
    lo, hi = 0 if a.min is None else a.min, 100 if a.max is None else a.max
    if lo >= hi:
        lo, hi = 0, 100
    return AxisDef(decimals=a.decimals, prefix=a.prefix, suffix="%" + a.suffix[:7]), lo, hi


def share_titles(report: Report, measure: q.Measure, line: pd.DataFrame) -> tuple[str, str, str]:
    """The tooltip's lines: the share, and the two amounts behind it."""
    y = measure_label(report, measure)
    return str(line[LINE_NAME].iloc[0]) if len(line) else "", tr("{measure}, those values", measure=y), tr("{measure}, all", measure=y)


def share_text(line: pd.DataFrame) -> pd.Series:
    """The percentage as a tooltip shows it."""
    return line[LINE].map(lambda v: "" if pd.isna(v) else f"{v:.1f}%").astype(object)


def fill(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: Sequence[q.Measure],
         color: str | None = None, x_grain: Grain | None = None, empty: Empty = Empty.GAPS,
         span: tuple[datetime, datetime] | None = None, at: datetime | None = None,
         trim: bool = False) -> pd.DataFrame | None:
    """``df`` with a row for each empty cell of its chart, its measures empty: every ``x_grain`` period of date field
    ``x`` from ``span``'s start (``query.timeframe``; else the first in ``df``) to its end or ``at`` (default:
    now), whichever comes first (else the last in ``df``); with a split, each ``color`` value at each row group.
    ``trim``: from the first period in ``df`` to the last, whatever ``span`` (a year's range on 90 days of data).
    ``Empty.ZERO``: a count or a sum reads 0 there. A pie has no empty cell. None when the cells would pass
    ``query.MAX_GROUPS``: the chart shows ``df`` as it is."""
    fields = report.field_map
    temporal = x_grain is not None and fields[x].type.temporal
    if kind.one_dimension or not (temporal or color):
        return df
    colors = df[color].drop_duplicates() if color else None
    per_x = len(colors) if colors is not None else 1
    work = df
    if temporal:
        stamps = pd.to_datetime(df[x], utc=True)
        work = df.assign(**{x: stamps})
        known = stamps.dropna()
        first, last = (span[0], min(span[1], at or fields[x].now())) if span and not trim else (None, None)
        zone = fields[x].zone
        if x_grain not in (Grain.MINUTE, Grain.HOUR):  # ``df`` names a day of the board's clock, not an instant
            first, last = (t and times.wall(t, zone) for t in (first, last))
            zone = None
        if len(known):
            lo, hi = (t.tz_convert(None).to_pydatetime() for t in (known.min(), known.max()))
            first, last = min(first or lo, lo), max(last or hi, hi)
        starts: list[datetime] = []
        if first is not None and first <= last:
            if times.period_count(first, last, x_grain, report.first_day, zone) * per_x > q.MAX_GROUPS:
                return None
            starts = times.period_starts(first, last, x_grain, report.first_day, zone)
        generated = pd.Series(pd.to_datetime(starts, utc=True), dtype=stamps.dtype)
        xs = pd.concat([generated, known]).drop_duplicates().sort_values()
        if stamps.isna().any():
            xs = pd.concat([xs, stamps[stamps.isna()].head(1)])
    else:
        xs = df[x].drop_duplicates()
    if len(xs) * per_x > q.MAX_GROUPS:
        return None
    out, added = _on_grid(work, x, xs, color, colors)
    if empty is Empty.ZERO and added.any():
        for m in measures:
            if (m.aggregation in ADDITIVE or q.additive(report, m.aggregation)) and m.alias in out:
                out[m.alias] = out[m.alias].astype(float).where(~added, 0)
    return out


def _on_grid(rows: pd.DataFrame, x: str, xs: pd.Series, color: str | None, colors: pd.Series | None) -> tuple[pd.DataFrame, pd.Series]:
    """``rows`` in the order of ``xs`` and, in each, of ``colors``, with an empty one where a cell has none; which were added.
    The left join of the grid and ``rows``, by position, as a cell has one row: 1.8 ms in place of 4.6 on 1,300 cells
    (pandas 3.0, 2027-01-02). A cell with several: the join."""
    at, n = pd.Index(xs).get_indexer(rows[x]), len(xs)
    known = (at >= 0).all()
    if color:
        split = pd.Index(colors).get_indexer(rows[color])
        at, n, known = at * len(colors) + split, n * len(colors), known and (split >= 0).all()
    found = np.full(n, -1, dtype=np.intp)
    found[at] = np.arange(len(at))
    added = found < 0
    if not known or n - added.sum() != len(rows):
        keys = [x, color] if color else [x]
        grid = (pd.MultiIndex.from_product([xs, colors], names=keys).to_frame(index=False) if color else
                xs.rename(x).reset_index(drop=True).to_frame())
        joined = grid.merge(rows, on=keys, how="left", indicator=True)
        return joined, joined.pop("_merge") == "left_only"
    rest = rows[[c for c in rows if c not in (x, color)]]
    out = rest.reset_index(drop=True).reindex(found) if added.any() else rest.take(found)
    out.index = pd.RangeIndex(n)
    if color:
        xs, colors = (v.where(v.notna(), np.nan) if v.dtype == object else v for v in (xs, colors))  # as the join writes them
        out.insert(0, color, colors.take(np.tile(np.arange(len(colors)), len(xs))).array)
        xs = xs.take(np.repeat(np.arange(len(xs)), len(colors)))
    out.insert(0, x, xs.array)
    return out, pd.Series(added)


def fill_split(df: pd.DataFrame, totals: pd.DataFrame, kind: ChartType, report: Report, x: str,
               measures: Sequence[q.Measure], color: str, x_grain: Grain | None = None, empty: Empty = Empty.GAPS,
               span: tuple[datetime, datetime] | None = None, at: datetime | None = None,
               trim: bool = False) -> tuple[pd.DataFrame, bool]:
    """The rows of a chart that keeps its split (``keeps_split``): ``df``, the first of ``measures`` by row group and
    ``color``, with the others' value of the row group, from ``totals``, on each of its rows; and whether the empty
    cells of both are filled (``fill``)."""
    split = fill(df, kind, report, x, measures[:1], color, x_grain, empty, span, at, trim)
    whole = fill(totals, kind, report, x, measures[1:], None, x_grain, empty, span, at, trim)
    filled = split is not None and whole is not None
    if not filled:
        split, whole = df, totals
    return split.merge(whole[[x, *(m.alias for m in measures[1:])]], on=x, how="left"), filled


def headings(values: Iterable[Any], report: Report, field: str, grain: Grain | None, fm: Formats = formats.PLAIN) -> list[str]:
    """What the columns of a pivot split by ``field`` are called, "(empty)" for the empty one. On a board with a time zone or a
    date format, a period by its name, not by the midnight in UTC that stands for it, and an instant by the clock there; else
    each value as it is. ``fm``: how a day is written; a file has none."""
    values, f = list(values), report.field_map[field]
    texts: Iterable[Any] = values
    if f.type.temporal and grain and (report.time_zone or fm.dates):
        texts = times.period_label(pd.Series(values), grain, report.first_day, f.zone)
    elif f.type is FieldType.TIMESTAMP and report.time_zone and not grain:
        texts = times.on_clock(pd.Series(values), f.zone) if f.zone else times.walls(pd.Series(values), None)
    return ["(empty)" if pd.isna(v) else fm.say(str(t)) if f.type.temporal else str(t) for v, t in zip(values, texts, strict=True)]


def split_table(df: pd.DataFrame, totals: pd.DataFrame, report: Report, x: str, color: str, measures: Sequence[q.Measure],
                color_grain: Grain | None = None, fm: Formats = formats.PLAIN) -> pd.DataFrame:
    """The numbers of such a chart, one line per row group: the first measure in a column per ``color`` value, called as
    ``headings`` says, then the others' own value of the row group."""
    wide = df.set_index([x, color])[measures[0].alias].unstack(color)
    wide = wide[[*(c for c in wide.columns if not pd.isna(c)), *(c for c in wide.columns if pd.isna(c))]]  # the empty one last
    others = [m.alias for m in measures[1:]]
    names = headings(wide.columns, report, color, color_grain, fm)
    wide.columns = [f"{measures[0].alias}: {n}" if n in (x, *others) else n for n in names]
    out = q.ordered(report, wide.reset_index().merge(totals[[x, *others]], on=x, how="left"), x).reset_index(drop=True)
    out.attrs = dict(df.attrs)
    return out


def can_sort(report: Report, kind: ChartType, x: str | None) -> bool:
    """Whether the bars of a ``kind`` chart by field ``x`` can go by value: a date keeps its order."""
    return kind in BANDED and x in report.field_map and not report.field_map[x].type.temporal


def by_value(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure,
             fmt: ChartFormat, color: str | None = None, color_grain: Grain | None = None) -> list[str] | None:
    """The row groups, as text, from the highest ``measure`` to the lowest; None: the chart keeps the field's order.
    With a split, a row group's value is its parts' sum, as a stack shows it, or the highest of them where they stand side by
    side and do not add up (an average, a distinct count). Equal ones stay in the field's order, those with no value go last."""
    if not fmt.sort_by_value or not can_sort(report, kind, x):
        return None
    y = pd.to_numeric(df[measure.alias]).astype(float)
    groups = y.groupby(df[x], dropna=False, sort=True)  # the field's order, the empty group last
    summed = kind.stacked or q.summed(report, measure) or measure in q.vouched(report, kind, [measure], x, color, None, color_grain)
    whole = groups.sum(min_count=1) if summed else groups.max()
    whole = whole.sort_values(ascending=False, kind="stable", na_position="last")
    return _text(whole.index.to_series(), False, None).drop_duplicates().tolist()


def label_expr(a: AxisDef) -> str | None:
    """The Vega expression of a value axis's labels: in its units, with its decimals, its text before and after;
    None: the axis's own labels."""
    d = a.decimals
    if a.units is Units.PERCENT:
        core = f"format(datum.value, '.{d}%')" if d is not None else "format(datum.value, '.2~%')"
    elif a.units in UNITS:
        div, unit = UNITS[a.units]
        core = f"format(datum.value / {div}, '{f',.{d}f' if d is not None else ',.2~f'}') + {_quote(unit)}"
    elif d is not None:
        core = f"format(datum.value, ',.{d}f')"
    elif a.prefix or a.suffix:
        core = "datum.label"
    else:
        return None
    return " + ".join([*([_quote(a.prefix)] if a.prefix else []), core, *([_quote(a.suffix)] if a.suffix else [])])


def _quote(text: str) -> str:
    """A string literal of a Vega expression."""
    return json.dumps(text, ensure_ascii=False)


def _value(a: AxisDef, percent: bool) -> dict[str, Any]:
    """A value channel's ``scale`` and ``axis`` from its axis's format. A 100% chart's axis is set: 0 to 100%."""
    if percent:
        return {"axis": alt.Axis(format="%")}
    out: dict[str, Any] = {}
    scale = {k: v for k, v in (("domainMin", a.min), ("domainMax", a.max)) if v is not None}
    if a.log:
        scale["type"] = "log"
    if scale:
        out["scale"] = alt.Scale(**scale)
    if expr := label_expr(a):
        out["axis"] = alt.Axis(labelExpr=expr)
    return out


def _mark(mark: ChartType, empty: Empty, a: AxisDef) -> dict[str, Any]:
    """A mark's options: how a line shows an empty cell (it breaks there, Vega-Lite's default, or runs from one
    point to the next), clipped to the axis's bounds. A bar leaves an empty cell out: no bar."""
    out: dict[str, Any] = {}
    if mark in (ChartType.LINE, ChartType.AREA) and empty is Empty.CONNECT:
        out["invalid"] = "filter"
    if a.min is not None or a.max is not None:
        out["clip"] = True
    return out


def _positive(values: pd.Series) -> pd.Series:
    """A log scale has no zero, no negative: those values are left out (Excel will not draw them either)."""
    return values.where(values > 0)


def _x(data: pd.DataFrame, report: Report, x: str, x_grain: Grain | None, banded: bool,
       channel: type[alt.X | alt.Y] = alt.X, order: Sequence[str] | None = None) -> alt.X | alt.Y:
    """The row group's channel: a band per value or per period, or a time axis in UTC (not the browser's zone).
    Every period of the data has its band, an empty one too (Vega-Lite drops a band whose bars have no value).
    ``order``: the bands in this order (``by_value``)."""
    field = report.field_map[x]
    # A date without a grain has its time: Streamlit's theme cuts a label at 100 px, before the seconds (1.64.0).
    whole = {"axis": alt.Axis(labelLimit=0)} if field.type.temporal and not x_grain else {}
    if order is not None:
        return channel(f"{x}:N", title=field.title, scale=alt.Scale(domain=list(order)), **whole)
    if field.type.temporal and not banded:
        axis = alt.Axis(format=axis_format(report, x_grain), labelAngle=0) if x_grain else alt.Axis()
        if on_the_clock(field, x_grain):
            ticks = clock_ticks(data[x], field.zone, x_grain)
            said = {str(int(pd.Timestamp(t, tz="UTC").timestamp() * 1000)): formats.of(report).say(v)
                    for t, v in zip(ticks, clock_text(ticks, field.zone), strict=True)}
            axis = alt.Axis(values=[t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in ticks], labelAngle=0, labelOverlap=True,
                            labelExpr=f"({json.dumps(said, ensure_ascii=False)})[toString(toNumber(toDate(datum.value)))]")
        elif x_grain and data[x].nunique() <= MAX_TICKS:
            axis = alt.Axis(format=axis_format(report, x_grain), values=_ticks(data[x].dropna()), labelAngle=0)
        return channel(f"{x}:T", title=field.title, scale=alt.Scale(type="utc"), axis=axis)
    if field.type.temporal:  # the dates' and the periods' labels sort in time order, the empty one last
        periods = sorted(set(data[x]) - {EMPTY}) + ([EMPTY] if EMPTY in set(data[x]) else [])
        # Vega cuts a label at 180 pixels: the offset of an hour that comes twice was what it lost.
        whole = {"axis": alt.Axis(labelLimit=260)} if x_grain and on_the_clock(field, x_grain) else whole
        return channel(f"{x}:O", title=field.title, scale=alt.Scale(domain=periods), **whole)
    return channel(f"{x}:N", title=field.title)


LEGEND_WIDTH = 640  # pixels a legend may take on the Reports page: the chart's width on a laptop, less its margins
LABEL_PX = 8  # one character of a legend label, with room to spare (Vega draws 10 px text, measured wider in Chromium)
SWATCH_PX = 36  # a legend entry's symbol and its gap, as Vega lays it out


def fit_legend(labels: Sequence[str], width: int = LEGEND_WIDTH) -> alt.Legend:
    """A legend above the chart that wraps into rows to fit ``width`` pixels, as many entries a row as the longest
    label allows (one when it is wider), where Vega's one row runs past the chart and is cut. A label past a third of
    the width is shortened with an ellipsis (the tooltip has it whole)."""
    longest = min(max((len(str(v)) for v in labels), default=1) * LABEL_PX, width / 3)
    columns = max(1, int(width // (longest + SWATCH_PX)))
    return alt.Legend(orient="top", title=None, columns=columns, labelLimit=int(longest) + 12)


def narrow_legends(chart: Any, width: int) -> Any:
    """``chart`` whose legends, laid out for ``width`` pixels, wrap further where the page gives it much less, as on a phone, which
    only the browser knows: an entry past the edge was cut. An entry takes 24 px and 6.7 a character (Chromium, 2026-12-30)."""
    for unit in _units(chart):
        for name in ("color", "stroke", "strokeDash"):
            legend, scale = (unit.encoding[name]._get(k) if unit.encoding[name] is not alt.Undefined else None for k in ("legend", "scale"))
            if not isinstance(legend, alt.Legend) or not isinstance(columns := legend._get("columns"), int):
                continue
            labels = scale._get("domain") if isinstance(scale, alt.Scale) else None
            if isinstance(few := legend._get("values"), list):
                labels = few
            if not isinstance(labels, list) or not labels:
                continue
            entry = round(24 + 6.7 * max(len(str(v)) for v in labels))
            legend.columns = alt.ExprRef(f"width < {width * 0.7:.0f} ? max(1, min({columns}, floor(width / {entry}))) : {columns}")
            if isinstance(limit := legend._get("labelLimit"), int | float):
                legend.labelLimit = alt.ExprRef(f"min({limit}, max(40, width - 24))")
    return chart


# A chart of bars that run across names one a line. Streamlit's theme writes the labels 12 px high; its axis below and
# that axis's title take 80 px (Vega-Lite) or 85 (Plotly) of the chart's height (Chromium, 2026-12-30).
BAR_PX, AXIS_PX, LEGEND_ROW_PX = 14, 85, 22
MAX_LABELS = 200  # past that, 2,800 px of bars: the chart keeps its height, and leaves labels out


def bars_height(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: Sequence[q.Measure],
                color: str | None = None, width: int = LEGEND_WIDTH, colors: Mapping[str, str] | None = None) -> int | None:
    """The least height, in pixels, at which every bar of a chart that runs across has its label; None: another chart,
    or too many bars. ``colors``: those given to split values, which the legend then names."""
    bars = df[x].nunique(dropna=False)
    if kind not in BARS or bars > MAX_LABELS:
        return None
    dim, values = legend(df, kind, report, x, color, measures=measures)
    few = len(values) > NAMED and color is not None and (not several(kind, measures) or keeps_split(kind, measures, color))
    shown = max(NAMED, sum(v in {**report.field_map[color].colors, **(colors or {})} for v in values)) if few and color else len(values)
    titled = 0 if shown == len(values) else len(title_lines(few_title(shown, len(values)), width))
    rows = (-(-shown // fit_legend(values, width).columns) + titled) if dim else 0
    if keeps_split(kind, measures, color):
        rows += 1  # the other measures' names
    return bars * BAR_PX + AXIS_PX + rows * LEGEND_ROW_PX


def build(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure | Sequence[q.Measure],
          color: str | None = None, x_grain: Grain | None = None, color_grain: Grain | None = None,
          colors: Mapping[str, str] | None = None, *args: Any, named: Mapping[str, str] | None = None, **kwargs: Any) -> alt.Chart | alt.LayerChart:
    """The chart of ``_chart``, which has the same arguments, its numbers and dates as the board writes them. ``named``: the split
    values its legend names, where there are many (``largest``, which says it when it is not given)."""
    dates = [f for f in (x, color) if f and report.field_map[f].type.temporal]
    measures = _measures(measure)
    named = named or largest(df, kind, report, x, measures, color, x_grain, color_grain, colors)
    values: list[str] = []
    if named and color:
        _, values = legend(df, kind, report, x, color, x_grain, color_grain)
        colors = few_hues(report, color, values, named, colors)
        if kind is ChartType.LINE:  # drawn first, so under the others: the axis has an order of its own
            f = report.field_map[color]
            df = df.iloc[_text(df[color], f.type.temporal, color_grain, report.first_day, f.zone).isin(list(named)).to_numpy().argsort(kind="stable")]
    chart = _chart(df, kind, report, x, measure, color, x_grain, color_grain, colors, *args, **kwargs)
    if named and color:
        _name_few(chart, color, list(named), len(values), kwargs.get("legend_width", LEGEND_WIDTH))
        _others_last(chart, color, values, named)
    return _written(chart, report, dates, measures)


def title_lines(text: str, width: int) -> list[str]:
    """A legend's title for a legend of ``width`` pixels: on two lines where it may not fit, as the browser cuts it. A character takes 7
    pixels, and the axis a quarter of a chart this narrow (Chromium, 2027-01-02)."""
    return [text] if len(text) * 7 <= width * 0.75 else textwrap.wrap(text, max(len(text) * 3 // 5, 12))


def _name_few(chart: Any, color: str, named: list[str], total: int, width: int) -> None:
    """``named`` alone in the legend of the split, which says so, and the lines of the others thinner."""
    for unit in _units(chart):
        shade = unit.encoding.color
        if shade is alt.Undefined or shade._get("shorthand") != f"{color}:N" or not isinstance(shade._get("legend"), alt.Legend):
            continue
        fitted = fit_legend(named, width)
        fitted.values, fitted.title, fitted.titleAnchor = named, title_lines(few_title(len(named), total), width), "start"
        fitted.titleLimit = width  # else 180 pixels
        shade.legend = fitted
        mark = unit.mark if isinstance(unit.mark, str) else unit.mark.type
        if mark == "line":
            unit.encoding.strokeWidth = alt.condition(alt.FieldOneOfPredicate(field=color, oneOf=named), alt.value(2), alt.value(1))


def _others_last(chart: Any, color: str, values: list[str], named: Collection[str]) -> None:
    """The values a stack does not name, in grey, together at its end, not between those it names."""
    from_axis = [v for v in reversed(values) if v in named] + [v for v in reversed(values) if v not in named]
    for unit in _units(chart):
        shade = unit.encoding.color
        value = [e for e in (unit.encoding.x, unit.encoding.y) if e is not alt.Undefined and e._get("stack") not in (None, alt.Undefined)]
        if value and shade is not alt.Undefined and shade._get("shorthand") == f"{color}:N":
            unit.transform = [*(unit.transform if unit.transform is not alt.Undefined else ()), alt.CalculateTransform(
                calculate=f"indexof({json.dumps(from_axis)}, datum[{json.dumps(color)}])", **{"as": PLACE})]
            unit.encoding.order = alt.Order(f"{PLACE}:Q")


def _chart(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure | Sequence[q.Measure],
           color: str | None = None, x_grain: Grain | None = None, color_grain: Grain | None = None,
           colors: Mapping[str, str] | None = None, selectable: bool = False,
           fmt: ChartFormat | None = None, legend_width: int = LEGEND_WIDTH,
           measure_colors: Mapping[str, str] | None = None) -> alt.Chart | alt.LayerChart:
    """``kind`` of ``measure`` by field ``x``, split by field ``color`` (ignored by a one-dimension chart).

    ``x_grain`` and ``color_grain``: the grain each date field is grouped by, for its labels. ``colors``: the
    user's colour of each value of the coloured field (see ``legend``), over the report's own. ``selectable``:
    a click on a mark or on the legend is reported (see ``selections`` and ``picked``). Several measures are
    drawn unsplit, each a series (a pie draws its first); with ``color``, the first is split and the others go over it
    (``keeps_split``, the rows of ``fill_split``), in ``measure_colors``. ``fmt``: empty cells, each measure's chart and axis,
    each axis's format. ``legend_width``: the pixels the legend may take (see ``fit_legend``).
    """
    measures = _measures(measure)
    fmt = with_money(report, kind, measures, color, fmt)
    order = by_value(df, kind, report, x, measures[0], fmt, color, color_grain)
    if order is not None:  # by its text, as the order names it: ``picked`` reads it back
        df = df.assign(**{x: _text(df[x], False, None)})
    if report.field_map[x].type.temporal and not kind.one_dimension and not (kind in BANDED and x_grain):
        # A band per date is named by its text, as in the legend, which ``picked`` reads back.
        df = df.assign(**{x: _text(df[x], True, None, None, report.field_map[x].zone) if kind in BANDED else _instants(df[x])})
    if keeps_split(kind, measures, color):
        return _split_combo(df, kind, report, x, measures, color, x_grain, color_grain, colors, measure_colors, selectable,
                            fmt, legend_width, order)
    if several(kind, measures):
        return _combo(df, kind, report, x, measures, x_grain, colors, selectable, fmt, legend_width, order)
    df, line = split_share(df, x)
    chart = _build(df, kind, report, x, measures[0], color, x_grain, color_grain, colors, fmt, legend_width, order)
    if line is not None:
        _, values = legend(df, kind, report, x, color, x_grain, color_grain)
        name, *_ = share_titles(report, measures[0], line)
        widths = [min(len(str(v)) * LABEL_PX, legend_width / 3) + SWATCH_PX for v in (*values, name)]
        named = min(len(values), sum(c != theme.others() for c in palette(report, color, values, colors).values()))  # the grey ones have no entry
        beside = max(widths[:-1], default=0) * named + widths[-1] <= legend_width
        return _over(chart, line, kind, report, x, measures[0], color, x_grain, selectable, fmt,
                     "top" if beside else "bottom", legend_width, line_color(report, color, values, colors), order)
    if not selectable:
        return chart
    params = [alt.selection_point(name=name, fields=fields, bind="legend") if name == LEGEND
              else alt.selection_point(name=name, fields=fields, on="click", clear=False)
              for name, fields in selections(kind, x, color).items()]
    return chart.add_params(*params) if params else chart


def drawable(chart: Any) -> Any:
    """``chart``, a new one, with titles that Vega-Lite can draw. It writes them into expressions, a tooltip's and a mark's
    description, and escapes their quotes alone (6.5.0): with a backslash before one, or a line's end, nothing is drawn.
    Such a mark goes without a description: a title escaped for it would show its backslashes twice on the axis."""
    if isinstance(chart, alt.LayerChart):
        for layer in chart.layer:
            drawable(layer)
        return chart
    if not isinstance(chart, alt.Chart) or chart.encoding is alt.Undefined:
        return chart
    odd = False
    for name in chart.encoding._kwds:
        channel = chart.encoding[name]
        for c in channel if isinstance(channel, list) else [channel]:
            text = c._kwds.get("title") if isinstance(c, alt.SchemaBase) else None
            if not isinstance(text, str) or ("\\" not in text and len(text.splitlines()) < 2):
                continue
            odd, text = True, " ".join(text.splitlines())
            c.title = text.replace("\\", r"\\") if name == "tooltip" else text
    if odd:
        mark = {"type": chart.mark} if isinstance(chart.mark, str) else chart.mark.to_dict()
        if point := mark.get("point"):  # a line's points are a mark of their own
            mark["point"] = (point if isinstance(point, dict) else {}) | {"description": ""}
        chart.mark = alt.MarkDef(**mark | {"description": ""})
    return chart


def _over(chart: alt.Chart, line: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure,
          color: str, x_grain: Grain | None, selectable: bool, fmt: ChartFormat, orient: str,
          legend_width: int, hue: str, order: Sequence[str] | None = None) -> alt.LayerChart:
    """The share ``line`` over the columns of ``chart``: on the right, or on the one axis of a 100% chart. Its legend
    is its own (a stroke's), so a click on it is not one on a split value: at ``orient``, under the chart where the
    values' leaves no room beside it (Vega would cut it). The clicks are the columns'."""
    percent = kind in PERCENT
    field = report.field_map[x]
    label, part, whole = share_titles(report, measure, line)
    text, name = "__line_text", LINE_NAME
    data = line.assign(**{text: share_text(line)})
    if field.type.temporal and x_grain:
        data[x] = times.period_label(data[x], x_grain, report.first_day, report.field_map[x].zone)
    if percent:
        data[LINE] = data[LINE] / 100
        y = alt.Y(f"{LINE}:Q", title=None, axis=alt.Axis(format="%"))
    else:
        axis, lo, hi = share_axis(fmt.axis(AxisSide.SECONDARY))
        y = alt.Y(f"{LINE}:Q", title=label, scale=alt.Scale(domain=[lo, hi], nice=False),
                  axis=alt.Axis(labelExpr=label_expr(axis), grid=False, orient="right"))
    category = _x(data, report, x, x_grain, True, order=order)
    over = alt.Chart(data).mark_line(clip=True, strokeWidth=2.5, point={"filled": True, "color": hue, "size": 45}
                                     if len(data) < 60 else False).encode(
        x=category, y=y,
        stroke=alt.Stroke(f"{name}:N", scale=alt.Scale(domain=[label], range=[hue]),
                          legend=alt.Legend(orient=orient, title=None, symbolType="stroke",
                                            labelLimit=legend_width - SWATCH_PX)),
        tooltip=[alt.Tooltip(category.shorthand, title=field.title), alt.Tooltip(f"{text}:N", title=label),
                 alt.Tooltip(f"{PART}:Q", title=part, format=",.12~g"),
                 alt.Tooltip(f"{WHOLE}:Q", title=whole, format=",.12~g")])
    columns = "yb_pick_0"
    out = alt.layer(chart.properties(name=columns), over)
    if not percent:
        out = out.resolve_scale(y="independent")
    if selectable:
        on = f"click[!event.item || !event.item.datum || !isDefined(event.item.datum.{LINE})]"
        # Vega-Lite hears a click on any layer
        out.params = [alt.TopLevelSelectionParameter(
            name=n, bind="legend" if n == LEGEND else alt.Undefined, views=[columns],
            select=alt.PointSelectionConfig(type="point", fields=fs, **({} if n == LEGEND else
                                                                       {"on": on, "clear": False})))
            for n, fs in selections(kind, x, color).items()]
    return out


def _build(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure, color: str | None,
           x_grain: Grain | None, color_grain: Grain | None, colors: Mapping[str, str] | None,
           fmt: ChartFormat, legend_width: int = LEGEND_WIDTH, order: Sequence[str] | None = None,
           side: AxisSide = AxisSide.PRIMARY) -> alt.Chart:
    fields = report.field_map
    y = measure.alias
    y_title = measure_label(report, measure)
    fm = formats.of(report)
    if kind.one_dimension:
        color = None
    banded = kind in BANDED or kind.one_dimension
    dim, values = legend(df, kind, report, x, color, x_grain, color_grain)
    hues = palette(report, dim, values, colors)
    percent = kind in PERCENT
    axis = fmt.axis(side)
    labels: dict[str, pd.Series] = {}
    if fields[x].type.temporal and banded and x_grain:
        labels[x] = times.period_label(df[x], x_grain, report.first_day, report.field_map[x].zone)
    if dim:  # coloured by text, so the colours of the values match the legend's
        labels[dim] = _text(df[dim], fields[dim].type.temporal, x_grain if dim == x else color_grain, report.first_day, fields[dim].zone)
    if axis.log and not percent and not kind.one_dimension:
        labels[y] = _positive(df[y])
    data = df.assign(**labels) if labels else df

    tooltip = [alt.Tooltip(c, title=fields[c].title if c in fields else y_title) for c in df.columns]
    base = alt.Chart(data)
    top_legend = fit_legend(values, legend_width)
    scale = alt.Scale(domain=values, range=[hues[v] for v in values])
    if kind.one_dimension:  # a slice's measure with its share of the whole
        arc = base.mark_arc(innerRadius=70) if kind is ChartType.DONUT else base.mark_arc()
        arc, tooltip = _with_share(arc, y, y_title, tooltip, [], fm, sign(report, measure))
        return arc.encode(theta=alt.Theta(f"{y}:Q", title=y_title),
                          color=alt.Color(f"{x}:N", title=fields[x].title, scale=scale, legend=top_legend),
                          tooltip=tooltip)
    if (kind.stacked or kind is ChartType.AREA) and color:  # a value's share of its column, bar or period
        base, tooltip = _with_share(base, y, y_title, tooltip, [x], fm, sign(report, measure))
    if pd.api.types.is_datetime64_any_dtype(data[x]):
        base = _dated(base, x, report, x_grain, data[x])
        tooltip = [alt.Tooltip(f"{DATE}:N", title=fields[x].title) if t.shorthand == x else t for t in tooltip]

    x_enc = _x(data, report, x, x_grain, banded, alt.Y if kind in BARS else alt.X, order)
    stack = "normalize" if percent else (True if kind.stacked else None)
    y_label = tr("Share of {what}", what=within(y_title)) if percent else y_title
    value = _value(axis, percent)
    y_enc = alt.Y(f"{y}:Q", title=y_label, stack=stack, **value)
    enc: dict[str, Any] = {"tooltip": tooltip}
    mark = _mark(family(kind), fmt.empty, axis)
    if color:
        enc["color"] = alt.Color(f"{color}:N", title=fields[color].title, scale=scale, legend=top_legend)
    else:
        mark["color"] = hues[SERIES]

    if kind in BARS:
        y_enc = alt.X(f"{y}:Q", title=y_label, stack=stack, **value)
        if color and kind is ChartType.BAR:
            enc["yOffset"] = f"{color}:N"
        return base.mark_bar(**mark).encode(y=x_enc, x=y_enc, **enc)
    if kind in (ChartType.COLUMN, ChartType.COLUMN_STACKED, ChartType.COLUMN_PERCENT):
        if color and kind is ChartType.COLUMN:
            enc["xOffset"] = f"{color}:N"
        return base.mark_bar(**mark).encode(x=x_enc, y=y_enc, **enc)
    if kind is ChartType.AREA:
        return base.mark_area(**mark).encode(x=x_enc, y=y_enc.stack(True), **enc)
    return base.mark_line(point=len(df) < 60, **mark).encode(x=x_enc, y=y_enc, **enc)


def split_sides(kind: ChartType, measures: Sequence[q.Measure], fmt: ChartFormat) -> dict[str, AxisSide]:
    """Each measure's axis in a chart that keeps its split. A 100% chart's axis is a share's: the others are on the
    second one. A second axis alone is the first."""
    first, *others = measures
    if kind in PERCENT:
        return {first.alias: AxisSide.PRIMARY, **{m.alias: AxisSide.SECONDARY for m in others}}
    sides = {m.alias: fmt.axis_of(m.alias) for m in measures}
    return sides if len(set(sides.values())) > 1 else dict.fromkeys(sides, AxisSide.PRIMARY)


def split_titles(kind: ChartType, report: Report, measures: Sequence[q.Measure],
                 sides: Mapping[str, AxisSide]) -> dict[AxisSide, str]:
    """The title of each axis: the measures on it."""
    out = {}
    for side in AxisSide:
        names = [name for a, name in series_names(report, measures).items() if sides[a] is side]
        if names and kind in PERCENT and side is AxisSide.PRIMARY:
            names = [tr("Share of {what}", what=within(names[0]))]
        if names:
            out[side] = _and(names)
    return out


def _split_combo(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: list[q.Measure], color: str,
                 x_grain: Grain | None, color_grain: Grain | None, colors: Mapping[str, str] | None,
                 measure_colors: Mapping[str, str] | None, selectable: bool, fmt: ChartFormat, legend_width: int,
                 order: Sequence[str] | None) -> alt.LayerChart:
    """The first measure split by ``color``, as it is drawn alone, and each other one a line over it, or an area. Their
    names are a legend of strokes beside the split values' (under the chart where there is no room), so neither is taken
    for the other. A line's points, drawn on a short one, take the clicks: a line itself tells no row group."""
    first, *others = measures
    drawn = marks(kind, measures, fmt, color)
    kind = q.split_kind(kind, drawn[first.alias])
    fields, banded, across = report.field_map, kind in BANDED, kind in BARS
    sides = split_sides(kind, measures, fmt)
    titles = split_titles(kind, report, measures, sides)
    _, values = legend(df, kind, report, x, color, x_grain, color_grain)
    called = series_names(report, measures)
    names = {m.alias: called[m.alias] for m in others}
    by_key = over_palette(report, others, palette(report, color, values, colors).values(), measure_colors)
    hues = {names[a]: hue for a, hue in series_hues(report, others, by_key).items()}

    split = _build(df[[x, color, first.alias]], kind, report, x, first, color, x_grain, color_grain, colors, fmt,
                   legend_width, order, sides[first.alias])
    measured = "x" if across else "y"
    split.encoding[measured].title = titles[sides[first.alias]]
    split = split.properties(name="yb_pick")
    # Vega-Lite lets the pointer through an area only in a chart that has a selection: a dashboard's gets one that hears
    # nothing, and no hand over parts that take no click.
    through = not selectable and ChartType.AREA in [drawn[m.alias] for m in others]
    if through:
        mark = {"type": split.mark} if isinstance(split.mark, str) else split.mark.to_dict()
        split.mark = alt.MarkDef(**mark | {"cursor": "default"})

    data = df[[x, *names]].drop_duplicates(x)
    if fields[x].type.temporal and banded and x_grain:
        data[x] = times.period_label(data[x], x_grain, report.first_day, report.field_map[x].zone)
    widths = [min(len(v) * LABEL_PX, legend_width / 3) + SWATCH_PX for v in (*values, *names.values())]
    beside = max(widths) * len(widths) <= legend_width
    stroke_legend = alt.Legend(orient="top" if beside else "bottom", title=None, symbolType="stroke", symbolStrokeWidth=3,
                               columns=max(1, int(legend_width // max(widths))), labelLimit=int(legend_width / 3) + 12)
    if not beside:  # rows of their own: as many as leave each name whole
        widest = max(len(v) * LABEL_PX for v in names.values()) + SWATCH_PX
        stroke_legend.columns, stroke_legend.labelLimit = max(1, int(legend_width // widest)), int(legend_width) - SWATCH_PX
    scale = alt.Scale(domain=list(hues), range=list(hues.values()))
    category = _x(data, report, x, x_grain, banded, alt.Y if across else alt.X, order)
    # The split measure's axis first: what is drawn later lies over it, and its columns would hide the lines.
    under = sides[first.alias]
    layers: dict[AxisSide, list[alt.Chart]] = {side: [] for side in sorted(AxisSide, key=lambda s: s is not under)}
    layers[under].append(split)
    for m in others:
        side, name = sides[m.alias], names[m.alias]
        axis = fmt.axis(side)
        rows = data[[x, m.alias]].assign(**{WHOLE_ROW: name}, **({m.alias: _positive(data[m.alias])} if axis.log else {}))
        value = (alt.X if across else alt.Y)(f"{m.alias}:Q", title=titles[side], stack=None, **_value(axis, False))
        base = alt.Chart(rows).encode(**({"x": value, "y": category} if across else {"x": category, "y": value}))
        shown = category.shorthand
        if shown.endswith(":T"):
            base, shown = _dated(base, x, report, x_grain, data[x]), f"{DATE}:N"
        tooltip = [alt.Tooltip(shown, title=fields[x].title),
                   alt.Tooltip(f"{m.alias}:Q", title=name, format=",.12~g")]
        opts = _mark(drawn[m.alias], fmt.empty, axis)
        orient = {"orient": "horizontal"} if across else {}
        if drawn[m.alias] is ChartType.AREA:
            # No tooltip: Vega-Lite then lets the pointer through to the parts under it. Its line and points have one.
            layers[side].append(base.mark_area(color=hues[name], opacity=0.25, **opts, **orient))
        layers[side].append(base.mark_line(strokeWidth=2.5, **opts, **orient).encode(
            stroke=alt.Stroke(f"{WHOLE_ROW}:N", scale=scale, legend=stroke_legend), tooltip=tooltip))
        layers[side].append(base.mark_point(filled=True, color=hues[name], size=45, opacity=1 if len(data) < 60 else 0,
                                            **{k: v for k, v in opts.items() if k == "clip"}).encode(tooltip=tooltip).properties(name="yb_row"))
    if under is AxisSide.SECONDARY:  # Vega-Lite puts the first axis on the left, with the grid: each keeps its place
        for side, group in layers.items():
            main = side is AxisSide.PRIMARY
            place = {"orient": ("bottom" if main else "top") if across else ("left" if main else "right"), "grid": main}
            for layer in group:
                channel = layer.encoding[measured]
                format_ = {} if channel["axis"] is alt.Undefined else channel["axis"].to_dict()
                channel["axis"] = alt.Axis(**format_ | place)
    out = alt.layer(*(alt.layer(*g) for g in layers.values() if g))
    # Altair 6 ends the name of each layer of a group with the group's number, here and when it writes the chart: names
    # that end so already stay, one each.
    views: dict[str, list[str]] = {"yb_pick": [], "yb_row": []}
    for i, group in enumerate(out.layer):
        for j, layer in enumerate(group.layer):
            for what, found in views.items():
                if isinstance(layer.name, str) and layer.name.startswith(what):
                    layer.name = f"{what}_l{j}_{i}"
                    found.append(layer.name)
    if len(out.layer) > 1:
        out = out.resolve_scale(**{measured: "independent"})
    if selectable:  # Vega-Lite hears a click on any layer (as in ``_combo``): each selection keeps those on its own marks
        ours = f"event.item && event.item.datum && isDefined(event.item.datum.{WHOLE_ROW})"
        out.params = [alt.TopLevelSelectionParameter(
            name=n, bind="legend" if n == LEGEND else alt.Undefined, views=views["yb_row" if n == ROW_CLICK else "yb_pick"][:1],
            select=alt.PointSelectionConfig(type="point", fields=fs, **({} if n == LEGEND else {
                "clear": False, "on": f"click[{ours} && event.item.mark.marktype === 'symbol']" if n == ROW_CLICK
                else f"click[!({ours})]"})))
            for n, fs in selections(kind, x, color, drawn).items()]
    elif through:
        out.params = [alt.TopLevelSelectionParameter(
            name="through", views=views["yb_pick"][:1], select=alt.PointSelectionConfig(type="point", on="click[false]"))]
    return out


def _combo(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: list[q.Measure],
           x_grain: Grain | None, colors: Mapping[str, str] | None, selectable: bool,
           fmt: ChartFormat, legend_width: int = LEGEND_WIDTH, order: Sequence[str] | None = None) -> alt.LayerChart:
    """Several measures over ``x``, each a series in one legend: one layer per mark and axis. The measures on the
    secondary axis get their own scale, on the other side; columns of several measures stand side by side, or
    stacked in a stacked chart."""
    fields = report.field_map
    banded = kind in BANDED
    across = kind in BARS
    percent = kind in PERCENT
    names = series_names(report, measures)
    by_key = palette(report, MEASURE, [measure_key(report, m) for m in measures], colors)
    hues = {names[a]: hue for a, hue in series_hues(report, measures, by_key).items()}
    drawn = marks(kind, measures, fmt)
    sides = {a: fmt.axis_of(a) for a in names}
    if len(set(sides.values())) < 2:  # a secondary axis needs a primary one
        sides = dict.fromkeys(names, AxisSide.PRIMARY)

    wide = df
    if fields[x].type.temporal and banded and x_grain:
        wide = df.assign(**{x: times.period_label(df[x], x_grain, report.first_day, report.field_map[x].zone)})
    data = wide.melt(id_vars=[x], value_vars=list(names), var_name=MEASURE, value_name=VALUE)
    data[VALUE] = pd.to_numeric(data[VALUE])
    for side in set(sides.values()):
        if fmt.axis(side).log and not percent:
            on = data[MEASURE].isin([a for a, s in sides.items() if s is side])
            data[VALUE] = data[VALUE].where(~on, _positive(data[VALUE]))
    data[MEASURE] = data[MEASURE].map(names)

    category = _x(data, report, x, x_grain, banded, alt.Y if across else alt.X, order)
    x_type = category.shorthand.rsplit(":", 1)[1]
    columns = [names[a] for a, mk in drawn.items() if mk in (ChartType.COLUMN, ChartType.BAR)]
    side_by_side = len(columns) > 1 and not kind.stacked
    color = alt.Color(f"{MEASURE}:N", title=None, legend=fit_legend(list(names.values()), legend_width),
                      scale=alt.Scale(domain=list(hues), range=list(hues.values())))
    on_time = x_type == "T"
    tooltip = [alt.Tooltip(f"{DATE}:N" if on_time else f"{x}:{x_type}", title=fields[x].title),
               alt.Tooltip(f"{MEASURE}:N", title=tr("Measure")), alt.Tooltip(f"{VALUE}:Q", title=tr("Value"))]
    pickable: list[str] = []
    layers: list[alt.Chart | alt.LayerChart] = []
    for side in AxisSide:
        on_side = [a for a in names if sides[a] is side]
        if not on_side:
            continue
        axis = fmt.axis(side)
        side_title = _and([names[a] for a in on_side])
        side_layers = []
        for mk in dict.fromkeys(drawn[a] for a in on_side):
            group = [names[a] for a in on_side if drawn[a] is mk]
            bars = mk in (ChartType.COLUMN, ChartType.BAR)
            stack = ("normalize" if percent else True) if bars and kind.stacked else None
            shares = stack == "normalize"
            value_title = tr("Share of {what}", what=within(side_title)) if shares else side_title
            value = (alt.X if across else alt.Y)(f"{VALUE}:Q", title=value_title, stack=stack,
                                                 **_value(axis, shares))
            enc: dict[str, Any] = {"x": value, "y": category} if across else {"x": category, "y": value}
            if bars and side_by_side:
                offset = alt.YOffset if across else alt.XOffset
                enc["yOffset" if across else "xOffset"] = offset(f"{MEASURE}:N", scale=alt.Scale(domain=columns))
            base = alt.Chart().transform_filter(alt.FieldOneOfPredicate(field=MEASURE, oneOf=group))
            base = _dated(base, x, report, x_grain, data[x]) if on_time else base
            opts = _mark(mk, fmt.empty, axis)
            if bars:
                name = f"yb_pick_{len(layers)}"  # the group's number: Altair 6 ends the name with it
                pickable.append(name)
                layer = base.mark_bar(**opts).properties(name=name)
            elif mk is ChartType.AREA:  # measures of different things: overlaid, not stacked
                layer = base.mark_area(opacity=0.5, **opts)
            else:
                layer = base.mark_line(point=len(df) < 60, **opts)
            side_layers.append(layer.encode(color=color, tooltip=tooltip, **enc))
        layers.append(alt.layer(*side_layers) if len(side_layers) > 1 else side_layers[0])
    chart = alt.layer(*layers, data=data)
    if len(layers) > 1:
        chart = chart.resolve_scale(**{"x" if across else "y": "independent"})
    if selectable and pickable:
        chart.params = [alt.TopLevelSelectionParameter(
            name=CLICK, select=alt.PointSelectionConfig(type="point", fields=[x], on="click", clear=False),
            views=pickable[:1])]  # one is enough, as a click anywhere on the chart counts; two make Vega refuse the chart
    return chart
