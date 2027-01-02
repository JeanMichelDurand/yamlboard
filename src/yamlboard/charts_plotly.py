"""The chart of ``charts.build``, drawn with Plotly: the same data, colours, order, axis formats and clicks. What
differs is listed in ``docs/how-to/plotly.md``.

Plotly reads a few HTML tags in every label it draws, so each text that comes from the data or the report is escaped.
"""

from __future__ import annotations

import html
import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd
import plotly.graph_objects as go

from yamlboard import charts, formats, theme, times
from yamlboard import gantt as gantt_view
from yamlboard import query as q
from yamlboard.i18n import tr, within
from yamlboard.schema import EMPTY, AxisDef, AxisSide, ChartFormat, ChartType, Empty, Grain, Report, Units

HEIGHT = 350  # pixels: Vega-Lite's chart on the page is about as high; Plotly's own default is 450
MARKERS_BELOW = 60  # as charts._build: a line of fewer rows has its points
LINES = (ChartType.LINE, ChartType.AREA)


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=False)


def _numbers(values: pd.Series) -> list[float | None]:
    return [None if pd.isna(v) else float(v) for v in values]


def _shown(values: pd.Series, report: Report, measure: q.Measure) -> list[str]:
    """The numbers of ``measure`` as a tooltip shows them."""
    fm, sign = formats.of(report), charts.sign(report, measure)

    def one(v: Any, text: str) -> str:
        if sign == formats.NO_SIGN or pd.isna(v):
            return fm.number(v, text)
        return formats.signed(fm.number(v, f"{v:,.12g}"), sign)

    return [_escape(one(v, text)) for v, text in zip(values.tolist(), charts._text(values, False, None), strict=True)]


def _shares(values: pd.Series, groups: pd.Series | None) -> pd.Series:
    """Each value's share of its group's sum (none: of the whole)."""
    total = values.sum() if groups is None else values.groupby(groups, dropna=False).transform("sum")
    return values / total


def _with_share(values: pd.Series, shares: pd.Series, report: Report, measure: q.Measure) -> list[str]:
    fm = formats.of(report)
    return [t if pd.isna(s) else f"{t} ({fm.restyle(f'{s:.1%}')})" for t, s in zip(_shown(values, report, measure), shares, strict=True)]


def _hover(titles: Sequence[str], pie: bool = False) -> str:
    """One tooltip line per title, from ``customdata[2:]``: the first two are what a click picks. Plotly.js puts a pie's
    in a list, as a slice may gather several rows."""
    row = "customdata[0]" if pie else "customdata"
    return "<br>".join(f"{_escape(t)}: %{{{row}[{i + 2}]}}" for i, t in enumerate(titles)) + "<extra></extra>"


def _custom(pick_x: list[Any], pick_color: list[Any], lines: Sequence[list[str]]) -> list[list[Any]]:
    return [list(row) for row in zip(pick_x, pick_color, *lines, strict=True)]


def _value_axis(a: AxisDef, title: str, percent: bool) -> tuple[dict[str, Any], float]:
    """A value axis's settings, and what its values are divided by (display units: Plotly has no label expression,
    so the values themselves are scaled and the tooltip keeps them as they are)."""
    out: dict[str, Any] = {"title": {"text": _escape(title)}, "rangemode": "tozero"}
    if percent:
        return out | {"tickformat": ".0%"}, 1
    divisor, unit = charts.UNITS.get(a.units, (1, ""))
    d = a.decimals
    if a.units is Units.PERCENT:
        out["tickformat"] = f".{d}%" if d is not None else ".2~%"
    elif d is not None:
        out["tickformat"] = f",.{d}f"
    elif unit:
        out["tickformat"] = ",.2~f"
    else:  # 10,000 as Vega-Lite writes it, where Plotly would write 10k
        out["tickformat"] = ",.12~g"
    if a.prefix:
        out["tickprefix"] = _escape(a.prefix)
    if unit or a.suffix:
        out["ticksuffix"] = _escape(unit + (a.suffix or ""))
    lo, hi = (None if v is None else v / divisor for v in (a.min, a.max))
    if a.log:
        out["type"] = "log"
        out["dtick"] = "D2"  # labels at 1, 2 and 5: at every digit they overlap on a chart this high
        del out["rangemode"]
        lo, hi = (math.log10(v) if v is not None and v > 0 else None for v in (lo, hi))
    # As limits of the autorange, not as a ``range``: with one, 1 load in 5 of the page lost it and autoranged
    # (headless Chrome, 2026-12-24).
    bounds = {k: v for k, v in (("minallowed", lo), ("maxallowed", hi)) if v is not None}
    if bounds:
        out["autorangeoptions"] = bounds | {"include": list(bounds.values())}
    return out, divisor


def _category(df: pd.DataFrame, report: Report, x: str, x_grain: Grain | None,
              banded: bool, order: list[str] | None = None,
              joined: bool = False) -> tuple[pd.DataFrame, list[Any], dict[str, Any]]:
    """The rows in the row group's order, each one's position on its axis, and the axis: a band per value or per
    period, or a time axis in UTC (naive strings: Plotly then keeps the browser's zone out).
    ``order``: the bands in this order (``charts.by_value``). ``joined``: the rows too, for a line, which Plotly draws
    from row to row and not from band to band."""
    field = report.field_map[x]
    axis: dict[str, Any] = {"title": {"text": _escape(field.title)}}
    if field.type.temporal and not banded:
        stamps = pd.to_datetime(df[x], utc=True)
        rows = df.assign(**{x: stamps}).dropna(subset=[x]).sort_values(x, kind="stable")
        positions = rows[x].dt.strftime("%Y-%m-%d %H:%M:%S").tolist()
        axis |= {"type": "date"}
        if charts.on_the_clock(field, x_grain):
            at = charts.clock_ticks(rows[x], field.zone, x_grain)
            axis |= {"tickvals": [t.strftime("%Y-%m-%d %H:%M:%S") for t in at],
                     "ticktext": [formats.of(report).say(t) for t in charts.clock_text(at, field.zone)]}
        elif x_grain:
            ticks = rows[x].drop_duplicates()
            if len(ticks) <= charts.MAX_TICKS:
                axis |= {"tickvals": ticks.dt.strftime("%Y-%m-%d %H:%M:%S").tolist(),
                         "ticktext": [formats.of(report).say(t) for t in times.period_label(ticks, x_grain, report.first_day, field.zone)]}
            else:
                axis["tickformat"] = charts.axis_format(report, x_grain)
        return rows, positions, axis
    rows = q.ordered(report, df, x)
    labels = charts._text(rows[x], field.type.temporal, x_grain, report.first_day, field.zone)
    if order is not None:
        if joined:
            rank = {v: i for i, v in enumerate(order)}
            labels = labels.sort_values(key=lambda v: v.map(rank), kind="stable")
            rows = rows.loc[labels.index]
    elif field.type.temporal and x_grain:  # the periods' labels sort in time order, the empty one last
        order = sorted(set(labels) - {EMPTY}) + ([EMPTY] if EMPTY in set(labels) else [])
    else:
        order = labels.drop_duplicates().tolist()
    positions = [_escape(v) for v in labels]
    axis |= {"type": "category", "categoryorder": "array", "categoryarray": [_escape(v) for v in order]}
    return rows, positions, axis


def build(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure | Sequence[q.Measure],
          color: str | None = None, x_grain: Grain | None = None, color_grain: Grain | None = None,
          colors: Mapping[str, str] | None = None, fmt: ChartFormat | None = None,
          measure_colors: Mapping[str, str] | None = None, named: Mapping[str, str] | None = None) -> go.Figure:
    """``charts.build``'s chart as a Plotly figure. Each point's ``customdata`` starts with the row group and the
    split value a click on it picks (see ``clicked``; a pie's
    picks nothing)."""
    measures = charts._measures(measure)
    fmt = charts.with_money(report, kind, measures, color, fmt)
    if named := named or charts.largest(df, kind, report, x, measures, color, x_grain, color_grain, colors):
        _, values = charts.legend(df, kind, report, x, color, x_grain, color_grain)
        colors = charts.few_hues(report, color, values, named, colors)
    if charts.keeps_split(kind, measures, color):
        figure = _split_combo(df, kind, report, x, measures, color, x_grain, color_grain, colors, measure_colors, fmt)
    elif charts.several(kind, measures):
        figure = _combo(df, kind, report, x, measures, x_grain, colors, fmt)
    elif kind.one_dimension:
        figure = _pie(df, kind, report, x, measures[0], x_grain, color_grain, colors)
    else:
        df, line = charts.split_share(df, x)
        figure = _series(df, kind, report, x, measures[0], color, x_grain, color_grain, colors, fmt)
        if line is not None:
            _, values = charts.legend(df, kind, report, x, color, x_grain, color_grain)
            _over(figure, line, kind, report, x, measures[0], x_grain, fmt, charts.line_color(report, color, values, colors))
    figure.update_layout(height=HEIGHT, margin={"l": 0, "r": 0, "t": 30, "b": 0}, clickmode="event+select",
                         legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0, "title": None,
                                 "traceorder": "normal"})
    if named:
        _name_few(figure, [_escape(v) for v in values], [_escape(v) for v in named])
    if charts.keeps_split(kind, measures, color) and "xaxis2" in figure.layout:
        # The legend goes over the axis at the top, 45 pixels high: its place is a share of the bars' height.
        bars = df[x].nunique(dropna=False) * charts.BAR_PX
        figure.update_layout(legend={"y": 1 + 45 / min(max(bars, 140), HEIGHT)})
    _written(figure, report, x, color)
    return figure


def _name_few(figure: go.Figure, values: list[str], named: list[str]) -> None:
    """``charts._name_few``: the others out of the legend, their lines thinner and under those it names."""
    others = {*values} - {*named}
    # A measure or a share drawn over the split may have the name of a value: its points have no split value.
    drawn = [t for t in figure.data if t.name in others and any(row[1] is not None for row in t.customdata)]
    for trace in drawn:
        trace.showlegend, trace.legendgroup = False, "others"  # in a group, a double click on a name hides them with the rest
        if trace.type == "scatter" and trace.stackgroup is None:
            trace.line.width = 1
    if all(t.type == "scatter" and t.stackgroup is None for t in drawn):
        figure.data = [*drawn, *(t for t in figure.data if not any(t is other for other in drawn))]
    elif drawn:  # a stack: together at its end, and a line over it stays over them
        split = [t for t in figure.data if t.name in values and any(row[1] is not None for row in t.customdata)]
        figure.data = [*(t for t in split if t.name not in others), *drawn,
                       *(t for t in figure.data if not any(t is s for s in split))]
    figure.update_layout(legend_title={"text": charts.few_title(len(named), len(values)), "side": "top", "font": {"color": theme.soft(), "size": 12}})


def _written(figure: go.Figure, report: Report, x: str, color: str | None) -> None:
    """``charts._written``: the days and periods as the board writes them, on the axis, in the legend and in the tooltips. What a
    click picks, the first two of ``customdata``, stays ISO's."""
    fm, fields = formats.of(report), report.field_map
    if fm.numbers:
        figure.update_layout(separators=fm.separators)
    on_x, on_color = fields[x].type.temporal, bool(color) and fields[color].type.temporal
    if not fm.dates or not (on_x or on_color):
        return

    def said(values: Sequence[Any]) -> list[Any]:
        return [fm.say(v) if isinstance(v, str) else v for v in values]

    if on_x:
        for name in ("xaxis", "yaxis"):
            axis = figure.layout[name]
            if axis.type == "category":
                axis.categoryarray = said(axis.categoryarray)
                figure.for_each_trace(lambda t, at=name[0]: t.update({at: said(t[at])}), selector=lambda t: "x" in t)
    for trace in figure.data:
        split = on_color and trace.customdata is not None and any(row[1] is not None for row in trace.customdata)
        if trace.customdata is not None:
            trace.customdata = [[*row[:2], *(said([v])[0] if (i == 2 and on_x) or (i == 3 and split) else v
                                             for i, v in enumerate(row[2:], 2))] for row in trace.customdata]
        if split:
            trace.name = fm.say(trace.name)
        if trace.type == "pie" and on_x:
            trace.labels = said(trace.labels)


def _pie(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure, x_grain: Grain | None,
         color_grain: Grain | None, colors: Mapping[str, str] | None) -> go.Figure:
    dim, values = charts.legend(df, kind, report, x, None, x_grain, color_grain)
    hues = charts.palette(report, dim, values, colors)
    rows = q.ordered(report, df, x)
    labels = charts._text(rows[x], report.field_map[x].type.temporal, x_grain, report.first_day, report.field_map[x].zone).tolist()
    y = rows[measure.alias]
    custom = _custom([None] * len(labels), [None] * len(labels), [[_escape(v) for v in labels], _with_share(y, _shares(y, None), report, measure)])
    return go.Figure(go.Pie(
        labels=[_escape(v) for v in labels], values=_numbers(y), sort=False, direction="clockwise",
        hole=0.5 if kind is ChartType.DONUT else 0, marker={"colors": [hues[v] for v in labels]},
        customdata=custom, textinfo="none",
        hovertemplate=_hover([report.field_map[x].title, charts.measure_label(report, measure)], pie=True)))


def _trace(mark: ChartType, across: bool, positions: list[Any], values: list[float | None], name: str, hue: str,
           empty: Empty, markers: bool, **options: Any) -> go.Bar | go.Scatter:
    """One series as a bar, a line or an area."""
    if mark in (ChartType.COLUMN, ChartType.BAR):
        x, y = (values, positions) if across else (positions, values)
        return go.Bar(x=x, y=y, name=name, orientation="h" if across else "v", marker={"color": hue}, **options)
    if mark is ChartType.AREA and "stackgroup" not in options:
        options |= {"fill": "tozerox" if across else "tozeroy"}
    # A click selects points: a line without markers would report none, so a long one has them, not drawn.
    x, y = (values, positions) if across else (positions, values)
    return go.Scatter(x=x, y=y, name=name, mode="lines+markers", line={"color": hue},
                      marker={"color": hue, "opacity": 1 if markers else 0}, connectgaps=empty is Empty.CONNECT,
                      **options)


def _series(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure, color: str | None,
            x_grain: Grain | None, color_grain: Grain | None, colors: Mapping[str, str] | None,
            fmt: ChartFormat, side: AxisSide = AxisSide.PRIMARY) -> go.Figure:
    """One measure over ``x``: a trace per split value."""
    fields = report.field_map
    banded = kind in charts.BANDED
    across = kind in charts.BARS
    percent = kind in charts.PERCENT
    mark = charts.family(kind)
    y_title = charts.measure_label(report, measure)
    dim, values = charts.legend(df, kind, report, x, color, x_grain, color_grain)
    hues = charts.palette(report, dim, values, colors)
    axis = fmt.axis(side)
    rows, positions, category = _category(df, report, x, x_grain, banded,
                                          charts.by_value(df, kind, report, x, measure, fmt, color, color_grain))
    rows = rows.reset_index(drop=True)
    y = pd.to_numeric(rows[measure.alias])
    x_labels = charts._text(rows[x], fields[x].type.temporal, x_grain, report.first_day, fields[x].zone)
    split = charts._text(rows[color], fields[color].type.temporal, color_grain, report.first_day, fields[color].zone) if color else None
    title = tr("Share of {what}", what=within(y_title)) if percent else y_title
    value, divisor = _value_axis(axis, title, percent)
    drawn = _shares(y, x_labels) if percent else y / divisor
    if axis.log and not percent:
        drawn = charts._positive(drawn)
    shared = color and (kind.stacked or kind is ChartType.AREA)
    y_shown = _with_share(y, _shares(y, x_labels), report, measure) if shared else _shown(y, report, measure)
    lines = [[_escape(v) for v in x_labels], *([[_escape(v) for v in split]] if color else []), y_shown]
    custom = _custom(x_labels.tolist(), split.tolist() if color else [None] * len(rows), lines)
    hover = _hover([fields[x].title, *([fields[color].title] if color else []), y_title])

    figure = go.Figure()
    piled = kind.stacked or mark is ChartType.AREA
    # Vega-Lite stacks the first value on top of a column or an area, and at the start of a bar that runs across.
    for series in reversed(values) if piled and not across else values:
        at = [i for i in range(len(rows)) if not color or split.iat[i] == series]
        options: dict[str, Any] = {"customdata": [custom[i] for i in at], "hovertemplate": hover,
                                   "showlegend": bool(color), "legendrank": values.index(series) + 1}
        if mark is ChartType.AREA and color:
            options["stackgroup"] = "area"
        figure.add_trace(_trace(mark, across, [positions[i] for i in at], _numbers(drawn.iloc[at]), _escape(series),
                                hues[series], fmt.empty, len(df) < MARKERS_BELOW, **options))
    figure.update_layout(barmode="relative" if kind.stacked else "group")
    if across:
        figure.update_layout(xaxis=value, yaxis=category | {"autorange": "reversed"})  # the first on top
    else:
        figure.update_layout(xaxis=category, yaxis=value)
    return figure


def _split_combo(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: list[q.Measure], color: str,
                 x_grain: Grain | None, color_grain: Grain | None, colors: Mapping[str, str] | None,
                 measure_colors: Mapping[str, str] | None, fmt: ChartFormat) -> go.Figure:
    """``charts._split_combo``: the first measure split, the others lines or areas over it. In one legend, a square is a
    split value and a line a measure."""
    first, *others = measures
    drawn = charts.marks(kind, measures, fmt, color)
    kind = q.split_kind(kind, drawn[first.alias])
    across = kind in charts.BARS
    sides = charts.split_sides(kind, measures, fmt)
    titles = charts.split_titles(kind, report, measures, sides)
    _, values = charts.legend(df, kind, report, x, color, x_grain, color_grain)
    names = charts.series_names(report, measures)
    hues = charts.series_hues(report, others, charts.over_palette(
        report, others, charts.palette(report, color, values, colors).values(), measure_colors))
    figure = _series(df, kind, report, x, first, color, x_grain, color_grain, colors, fmt, sides[first.alias])
    value = "xaxis" if across else "yaxis"
    second = {value: value[0] + "2"}
    if sides[first.alias] is AxisSide.SECONDARY:
        figure.update_traces(**second)

    data = df[[x, *(m.alias for m in others)]].drop_duplicates(x)
    rows, positions, _ = _category(data, report, x, x_grain, kind in charts.BANDED,
                                   charts.by_value(df, kind, report, x, first, fmt, color, color_grain), joined=True)
    x_labels = charts._text(rows[x], report.field_map[x].type.temporal, x_grain, report.first_day, report.field_map[x].zone).tolist()
    axes = {side: _value_axis(fmt.axis(side), title, kind in charts.PERCENT and side is AxisSide.PRIMARY)
            for side, title in titles.items()}
    for m in others:
        side, mark, name = sides[m.alias], drawn[m.alias], names[m.alias]
        y = pd.to_numeric(rows[m.alias])
        drawn_y = charts._positive(y) if fmt.axis(side).log else y
        options: dict[str, Any] = second if side is AxisSide.SECONDARY else {}
        figure.add_trace(_trace(
            mark, across, positions, _numbers(drawn_y / axes[side][1]), _escape(name), hues[m.alias], fmt.empty,
            len(rows) < MARKERS_BELOW, legendrank=len(values) + len(figure.data) + 1, showlegend=True,
            customdata=_custom(x_labels, [None] * len(rows), [[_escape(v) for v in x_labels], _shown(y, report, m)]),
            hovertemplate=_hover([report.field_map[x].title, name]), **options))
    layout = {value: axes[AxisSide.PRIMARY][0]}
    if AxisSide.SECONDARY in axes:
        layout[f"{value}2"] = axes[AxisSide.SECONDARY][0] | {
            "side": "top" if across else "right", "showgrid": False}
        # The axis that lies over the other is the one without the split measure: its columns would hide the lines.
        over, under = (value, f"{value}2") if sides[first.alias] is AxisSide.SECONDARY else (f"{value}2", value)
        # Its ticks are its own round ones: Plotly's default there is the other axis's positions.
        layout[over] |= {"overlaying": under.replace("axis", ""), "tickmode": "auto"}
    figure.update_layout(**layout)
    return figure


def _over(figure: go.Figure, line: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure,
          x_grain: Grain | None, fmt: ChartFormat, hue: str) -> None:
    """``charts._over``: the share ``line`` over the columns, on the right or on the one axis of a 100% chart."""
    percent = kind in charts.PERCENT
    label, part, whole = charts.share_titles(report, measure, line)
    rows, positions, _ = _category(line, report, x, x_grain, True)
    shown = [_escape(v) for v in charts._text(rows[x], report.field_map[x].type.temporal, x_grain, report.first_day, report.field_map[x].zone)]
    nothing = [None] * len(rows)
    options: dict[str, Any] = {} if percent else {"yaxis": "y2"}
    figure.add_trace(_trace(
        ChartType.LINE, False, positions, _numbers(rows[charts.LINE] / (100 if percent else 1)), _escape(label),
        hue, Empty.GAPS, len(line) < MARKERS_BELOW, legendrank=len(figure.data) + 1, showlegend=True,
        customdata=_custom(nothing, nothing, [shown, charts.share_text(rows).tolist(), _shown(rows[charts.PART], report, measure),
                                              _shown(rows[charts.WHOLE], report, measure)]),
        hovertemplate=_hover([report.field_map[x].title, label, part, whole]), **options))
    if percent:
        return
    own, lo, hi = charts.share_axis(fmt.axis(AxisSide.SECONDARY))
    axis, _ = _value_axis(own.model_copy(update={"min": lo, "max": hi}), label, False)
    figure.update_layout(yaxis2=axis | {"overlaying": "y", "side": "right", "showgrid": False, "tickmode": "auto"})


def _combo(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measures: list[q.Measure],
           x_grain: Grain | None, colors: Mapping[str, str] | None, fmt: ChartFormat) -> go.Figure:
    """``charts._combo``: several measures, each a series on the primary or the secondary axis."""
    fields = report.field_map
    across = kind in charts.BARS
    percent = kind in charts.PERCENT
    names = charts.series_names(report, measures)
    by_key = charts.palette(report, charts.MEASURE, [charts.measure_key(report, m) for m in measures], colors)
    hues = charts.series_hues(report, measures, by_key)
    drawn = charts.marks(kind, measures, fmt)
    sides = {a: fmt.axis_of(a) for a in names}
    if len(set(sides.values())) < 2:  # a secondary axis needs a primary one
        sides = dict.fromkeys(names, AxisSide.PRIMARY)
    lines = any(mark in (ChartType.LINE, ChartType.AREA) for mark in drawn.values())
    rows, positions, category = _category(df, report, x, x_grain, kind in charts.BANDED,
                                          charts.by_value(df, kind, report, x, measures[0], fmt), joined=lines)
    rows = rows.reset_index(drop=True)
    x_labels = charts._text(rows[x], fields[x].type.temporal, x_grain, report.first_day, fields[x].zone).tolist()
    x_shown = [_escape(v) for v in x_labels]
    nothing = [None] * len(rows)
    bars = (ChartType.COLUMN, ChartType.BAR)
    data = {a: pd.to_numeric(rows[a]) for a in names}
    of = {m.alias: m for m in measures}

    axes: dict[AxisSide, dict[str, Any]] = {}
    divisors: dict[AxisSide, float] = {}
    for side in AxisSide:
        on_side = [a for a in names if sides[a] is side]
        if not on_side:
            continue
        shares = percent and all(drawn[a] in bars for a in on_side)
        title = charts._and([names[a] for a in on_side])
        if shares:
            title = tr("Share of {what}", what=within(title))
        axes[side], divisors[side] = _value_axis(fmt.axis(side), title, shares)

    figure = go.Figure()
    ranks = {a: i + 1 for i, a in enumerate(names)}
    # Stacked as in ``_series``: the first measure on top of a column, at the start of a bar that runs across.
    for alias in reversed(names) if kind.stacked and not across else names:
        name = names[alias]
        side, mark = sides[alias], drawn[alias]
        y = data[alias]
        if percent and mark in bars:  # of the columns of its axis
            total = sum(data[a].fillna(0) for a in names if sides[a] is side and drawn[a] in bars)
            values = y / total
        else:
            values = y / divisors[side]
        if fmt.axis(side).log and not percent:
            values = charts._positive(values)
        pick = x_labels if mark in bars else nothing
        options: dict[str, Any] = {
            "customdata": _custom(pick, nothing, [x_shown, [_escape(name)] * len(rows), _shown(y, report, of[alias])]),
            "hovertemplate": _hover([fields[x].title, tr("Measure"), tr("Value")]), "legendrank": ranks[alias]}
        if side is AxisSide.SECONDARY:
            options["xaxis" if across else "yaxis"] = "x2" if across else "y2"
        if mark in bars and not kind.stacked:
            options["offsetgroup"] = alias  # side by side even across the two axes
        if mark is ChartType.AREA:  # measures of different things: overlaid, not stacked
            options["opacity"] = 0.5
        figure.add_trace(_trace(mark, across, positions, _numbers(values), _escape(name), hues[alias], fmt.empty,
                                len(df) < MARKERS_BELOW, **options))

    value = "xaxis" if across else "yaxis"
    layout: dict[str, Any] = {value: axes[AxisSide.PRIMARY], "yaxis" if across else "xaxis": category,
                              "barmode": "relative" if kind.stacked else "group"}
    if across:
        layout["yaxis"] = category | {"autorange": "reversed"}
    if AxisSide.SECONDARY in axes:
        layout[f"{value}2"] = axes[AxisSide.SECONDARY] | {
            "overlaying": value[0], "side": "top" if across else "right", "showgrid": False,
            "tickmode": "auto"}  # its own round ticks, not the primary axis's positions
    figure.update_layout(**layout)
    return figure


def gantt(b: gantt_view.Bars, report: Report, colors: Mapping[str, str] | None = None,
          legend_width: int = charts.LEGEND_WIDTH) -> go.Figure:
    """The Gantt chart of ``gantt.build``."""
    figure, shown, rows = go.Figure(), gantt_view.tips(report), b.rows
    hover = "<br>".join(f"{_escape(t)}: %{{customdata[{i}]}}" for i, t in enumerate(shown.values())) + "<extra></extra>"

    def common(part: pd.DataFrame) -> dict[str, Any]:
        return {"y": [_escape(v) for v in part["line"]], "hovertemplate": hover,
                "customdata": [[_escape(v) for v in r] for r in part[list(shown)].itertuples(index=False)]}

    def at(values: pd.Series) -> list[str]:  # Plotly has no time zone: the UTC time as it reads
        return values.dt.strftime("%Y-%m-%dT%H:%M:%S").tolist()

    def add(part: pd.DataFrame, start: str, end: str, hue: str, width: float, **more: Any) -> None:
        lasts = ((part[end] - part[start]).dt.total_seconds() * 1000).tolist()
        figure.add_trace(go.Bar(base=at(part[start]), x=lasts, orientation="h", width=width,
                                marker={"color": hue, "line": {"color": hue, "width": 1}}, **common(part), **more))

    planned = rows[rows["planned_start"].notna()]
    if len(planned):
        add(planned, "planned_start", "planned_end", gantt_view.PLANNED, 0.7, showlegend=False)
    for value, hue in gantt_view.kinds(b, report, colors).items():
        mine = rows[rows["start"].notna() & (rows["kind"] == value)]
        lasting, marks = mine[mine["end"] > mine["start"]], mine[mine["end"] == mine["start"]]
        named = {"name": _escape(value), "legendgroup": value}
        if len(lasting):
            add(lasting, "start", "end", hue, 0.4 if len(planned) else 0.6, showlegend=bool(value), **named)
        if len(marks):
            figure.add_trace(go.Scatter(x=at(marks["start"]), mode="markers", showlegend=bool(value) and not len(lasting),
                                        marker={"symbol": "diamond", "size": 11, "color": hue}, **common(marks), **named))
    if b.shows_now:
        figure.add_vline(x=b.now.strftime("%Y-%m-%dT%H:%M:%S"), line={"dash": "dash", "width": 1, "color": theme.soft()})
    figure.update_layout(
        barmode="overlay", height=gantt_view.height(b, report, legend_width),
        margin={"l": 0, "r": 0, "b": 0, "t": gantt_view.AXIS + gantt_view.legend_height(b, report, legend_width)},
        # Above the axis: its place is a share of the bars' height.
        legend={"orientation": "h", "yanchor": "bottom", "y": 1 + 40 / (max(len(b.lines), 1) * gantt_view.LINE)},
        xaxis={"type": "date", "side": "top", "showgrid": True},
        yaxis={"type": "category", "categoryorder": "array", "categoryarray": [_escape(v) for v in b.lines],
               "range": [len(b.lines) - 0.5, -0.5], "automargin": True, "showgrid": False})
    return figure


def clicked(points: Sequence[Mapping[str, Any]], fields: Sequence[str], x: str,
            color: str | None, over: bool = False) -> dict[str, list[dict[str, Any]]]:
    """A Plotly selection as ``charts.picked`` reads one: of each point, the values of ``fields`` (those a click on
    this chart picks, ``charts.selections``), from its ``customdata``. ``over``: measures are drawn over the split one,
    whose points have no split value and pick their row group."""
    out: list[dict[str, Any]] = []
    for point in points:
        custom = point.get("customdata") or [None, None]
        values = {x: custom[0], **({color: custom[1]} if color else {})}
        picked = {f: values[f] for f in ([x] if over and custom[1] is None else fields) if values.get(f) is not None}
        if picked:
            out.append(picked)
    return {charts.CLICK: out}


class _Kept(go.Figure):
    """A figure already made, as its ``to_dict`` was: Streamlit takes that as it is, where it would check a plain dictionary
    again, trace by trace (29 ms for 100 series, 2027-01-02). Only ``to_dict`` may be read: a copy, ``data`` or ``layout`` raise."""

    def __init__(self, made: dict[str, Any]) -> None:
        object.__setattr__(self, "_made", made)

    def to_dict(self) -> dict[str, Any]:
        return self._made


def show(df: pd.DataFrame, kind: ChartType, report: Report, x: str, measure: q.Measure | Sequence[q.Measure],
         color: str | None = None, x_grain: Grain | None = None, color_grain: Grain | None = None,
         colors: Mapping[str, str] | None = None, fmt: ChartFormat | None = None, *, key: str | None = None,
         on_pick: Callable[[Any], None] | None = None, height: int | str = "content", every_label: bool = False,
         measure_colors: Mapping[str, str] | None = None, named: Mapping[str, str] | None = None,
         kept: Callable[[Callable[[], dict[str, Any]]], dict[str, Any]] = lambda make: make()) -> None:
    """Draw it on the page; ``on_pick`` on a click (see ``chart_engine.show``). ``kept``: gives the figure made before for the same
    chart, else what it is called with makes."""
    import streamlit as st

    def make() -> dict[str, Any]:
        figure = build(df, kind, report, x, measure, color, x_grain, color_grain, colors, fmt, measure_colors, named)
        ink = theme.soft()  # Streamlit's light grey has a contrast of 3.7 on white (1.64.0)
        figure.update_xaxes(tickfont_color=ink, title_font_color=ink)
        figure.update_yaxes(tickfont_color=ink, title_font_color=ink)
        if every_label:  # Plotly leaves some out from about 10 px a bar
            figure.update_yaxes(tickmode="linear", dtick=1)
        return figure.to_dict()

    options: dict[str, Any] = {"height": height}
    if key:
        options["key"] = key
    if on_pick and key:
        split = None if kind.one_dimension else color
        drawn = charts.marks(kind, charts._measures(measure), fmt, split)
        fields = charts.selections(kind, x, split, drawn).get(charts.CLICK, [])

        def pick() -> None:
            on_pick(clicked(st.session_state[key].selection["points"], fields, x, split, bool(drawn and split)))

        options |= {"on_select": pick, "selection_mode": "points"}
    st.plotly_chart(_Kept(kept(make)), **options)
