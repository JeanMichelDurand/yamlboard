"""A report's figures as a card of ``html_file``: the period and filters in words, the chart's specification with its
data, what it shows in words, and its numbers as a table. A page has one, or one per chart of a dashboard
(``html_dashboard``).

It opens no database: ``fetch`` runs its statements through the function it is given, and the board's pages hand over
what they read. So the file holds what their reader may see, and of it only what is shown. Pure: no Streamlit."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any

import altair as alt
import numpy as np
import pandas as pd

from yamlboard import charts, dashboards, formats, kpi, times
from yamlboard import query as q
from yamlboard.dashboards import Plan
from yamlboard.dialects import Dialect
from yamlboard.formats import Formats
from yamlboard.html_file import Card, Number, Page, Table, render
from yamlboard.i18n import known, mark, number, tr, trn
from yamlboard.schema import AxisDef, ChartFormat, ChartType, FieldDef, FieldType, Grain, Report

MAX_ROWS = 2_000  # of the table
# Of all the charts of a file. Two of 10,000 columns: 1.4 MB, drawn in 2.4 s; four: 3.7 s; one: 1.2 s (headless Chromium,
# 2026-12-30).
MAX_POINTS = 20_000
MAX_ACROSS = 12  # split values with a column each; past it, a line each: a printed page is that wide
WIDTH, HEIGHT = 900, 340  # of a chart, in pixels, before it is fitted to the page


def read_at(report: Report, when: float | None) -> str:
    """When the figures were read, whole, by the board's clock: a file is opened another day."""
    if not when:
        return ""
    zone = report.time_zone
    at = times.wall(datetime(1970, 1, 1) + timedelta(seconds=when), zone)
    return tr("Figures read on {day} at {time} {zone}", day=formats.of(report).day(at.date()), time=f"{at:%H:%M}", zone=times.place(zone))


def _shown(v: Any, fm: Formats, zone: str | None) -> str:
    """A parameter's value, or an end of a period, as the board writes it. ``zone``: the one its instants are shown in."""
    if isinstance(v, tuple):
        return ", ".join(_shown(one, fm, zone) for one in v)
    if isinstance(v, bool):
        return tr("yes") if v else tr("no")
    if isinstance(v, datetime):
        return fm.day(times.wall(v, zone))
    return fm.day(v) if isinstance(v, date) else fm.number(v, str(v))


def _span(lo: Any, hi: Any, fm: Formats, zone: str | None) -> str:
    return tr("{start} to {end}", start="…" if lo is None else _shown(lo, fm, zone), end="…" if hi is None else _shown(hi, fm, zone))


def context(report: Report, params: Mapping[str, Any], filters: Sequence[q.Filter]) -> list[tuple[str, str]]:
    """The parameters a reader sets, a range as one, and the filters. A named period has its dates too: the file is read
    later. Never the reader's own values (row-level security), which no parameter of the report names."""
    out, fm = [], formats.of(report)
    ends = {}
    for rg in report.ranges:
        start, end = report.param_map[rg.start], report.param_map[rg.end]
        ends |= {rg.start: rg, rg.end: rg}
        lo, hi = (params.get(p.name) for p in (start, end))
        out.append((f"{start.title} – {end.title}", _span(lo, hi, fm, start.zone)))
    out += [(p.title, _shown(params[p.name], fm, p.zone)) for p in report.parameters
            if p.name not in ends and params.get(p.name) not in (None, "")]
    for f in filters:
        words = dashboards.filter_text(f, report, len(f.values))
        if f.op == "period":  # with their time of day: a file does not say when it was opened
            of = report.field_map[f.field]
            words = f"{of.title}: {times.period_name(f.values[0])} ({_span(*of.period(f.values[0], of.type is FieldType.DATE), fm, of.zone)})"
        out.append((tr("Filter"), words))
    return out


# --- the chart ----------------------------------------------------------------


def _when(values: pd.Series, report: Report, field: FieldDef, grain: Grain | None) -> pd.Series:
    """Dates as text, by the clock of their field: a grain's period, else the day, with its time where one has any."""
    if not grain:
        at = times.walls(values, field.zone)
        if (at.dropna() != at.dropna().dt.normalize()).any():
            grain = Grain.MINUTE  # it tells the hour that comes twice
    if grain:
        text = times.period_label(values, grain, report.first_day, field.zone)
    else:
        text = at.dt.strftime("%Y-%m-%d").where(at.notna(), charts.EMPTY)
    return text.map(formats.of(report).say)


def _typed(chart: alt.Chart, df: pd.DataFrame) -> None:
    """Say each field's type, which Altair would read from the frame that ``_inlined`` takes away."""
    if chart.encoding is alt.Undefined:
        return
    for channel in chart.encoding._kwds.values():
        for c in channel if isinstance(channel, list) else [channel]:
            kwds = getattr(c, "_kwds", {})
            if isinstance(kwds.get("shorthand"), str) and kwds.get("type") is alt.Undefined:
                kwds["type"] = alt.utils.parse_shorthand(kwds["shorthand"], data=df).get("type", alt.Undefined)


def _inlined(chart: Any, df: pd.DataFrame | None = None) -> Any:
    """``chart`` with its data in it. Not left to Altair's data transformer: it is global to the process, and Streamlit
    sets its own while it draws a chart for another reader. Naive dates are UTC's, else a browser takes its own zone's."""
    if isinstance(chart.data, pd.DataFrame):
        dates = {n: c for n, c in chart.data.items() if pd.api.types.is_datetime64_any_dtype(c.dtype)}
        df = chart.data.assign(**{n: pd.to_datetime(c, utc=True) for n, c in dates.items()})
        chart.data = alt.InlineData(values=alt.to_values(df)["values"])
    if isinstance(chart, alt.LayerChart):
        chart.layer = [_inlined(layer, df) for layer in chart.layer]
    elif df is not None:
        _typed(chart, df)
    return chart


def specification(df: pd.DataFrame, kind: ChartType, report: Report, x: q.Group, measures: Sequence[q.Measure],
                  color: q.Group | None, colors: Mapping[str, str] | None, fmt: ChartFormat,
                  measure_colors: Mapping[str, str] | None, named: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The board's chart (``charts.build``) as a Vega-Lite specification, with the columns it draws and no other. ``named``: the values
    that the legend of the one on screen names, where there are many; None: the largest."""
    share = (charts.LINE, charts.PART, charts.WHOLE, charts.LINE_NAME)
    drawn = [x.field, *([color.field] if color else []), *(m.alias for m in measures), *share]
    df = df[[c for c in df.columns if c in drawn]]
    split = color and color.field
    chart = charts.build(df, kind, report, x.field, measures, split, x.grain, color and color.grain, colors, fmt=fmt,
                         legend_width=WIDTH - 80, measure_colors=measure_colors, named=charts.on_this_side(named))
    height = max(HEIGHT, charts.bars_height(df, kind, report, x.field, measures, split, WIDTH - 80, colors) or 0)
    spec = _inlined(charts.drawable(chart.copy(deep=True))).to_dict()
    spec.pop("$schema", None)
    locale = {k: v for k, v in spec.pop("config", {}).items() if k == "locale"}  # the rest is the page's (``html_file``)
    return spec | ({"config": locale} if locale else {}) | {"width": WIDTH, "height": height, "autosize": {"type": "fit-x", "contains": "padding"}}


# --- the numbers --------------------------------------------------------------


def _numbers(report: Report, m: q.Measure, values: pd.Series) -> list[str]:
    """A measure's numbers, as the board writes them and with their currency: without decimals when they are all whole, else two, and as many as three significant digits take
    below 1. Without a value: empty."""
    fm, sign = formats.of(report), charts.sign(report, m)
    whole = all(float(v).is_integer() for v in values if not pd.isna(v))

    def said(v: float) -> str:
        if pd.isna(v):
            return ""
        v += 0.0  # -0.0 is 0
        two = f"{v:,.0f}" if whole else f"{v:,.2f}"
        return formats.signed(fm.restyle(max(two, f"{v:.3g}", key=len) if 0 < abs(v) < 1 else two), sign)

    return [said(v) for v in values.astype(float)]


def _cell(report: Report, m: q.Measure, v: float) -> str:
    return kpi.number(float(v), charts.money(report, [m], AxisDef()), formats.of(report))


def _labels(report: Report, df: pd.DataFrame, g: q.Group) -> pd.Series:
    field = report.field_map[g.field]
    return _when(df[g.field], report, field, g.grain) if field.type.temporal else charts._text(df[g.field], False, None)


def table(report: Report, df: pd.DataFrame, totals: pd.DataFrame | None, rows: Sequence[q.Group], columns: Sequence[q.Group],
          measures: Sequence[q.Measure], limit: int = MAX_ROWS) -> Table:
    """The chart's numbers: a line per row group, with a column per split value when they are few, else a line for each. The
    measures drawn over a split one (``totals``) have a column each."""
    def title(g: q.Group) -> str:
        return report.field_map[g.field].title + (f" ({charts.grain_name(g.grain)})" if g.grain else "")

    names = charts.series_names(report, measures)
    label = {m: names[m.alias] for m in measures}
    groups = [*rows, *columns]
    split = measures[:1] if totals is not None else measures
    if not (rows and columns and len(split) == 1 and df[columns[0].field].nunique(dropna=False) <= MAX_ACROSS):
        # ``totals`` on a line per split value: their own value of the row group, on each.
        if totals is not None:
            df = df.merge(totals, on=rows[0].field, how="left")
        head = df.head(limit)
        cells = [_labels(report, head, g) for g in groups] + [_numbers(report, m, df[m.alias])[:limit] for m in measures]
        return Table([*((title(g), False) for g in groups), *((label[m], True) for m in measures)],
                     list(zip(*cells, strict=True)), len(df))
    x, by, m = rows[0], columns[0], split[0]
    at, found = pd.factorize(df[x.field], use_na_sentinel=False)
    across, values = pd.factorize(df[by.field], use_na_sentinel=False, sort=True)  # the empty one last
    of = dict(zip(zip(at, across, strict=True), _numbers(report, m, df[m.alias]), strict=True))
    firsts = _labels(report, pd.DataFrame({x.field: found[:limit]}), x)
    over = [] if totals is None else [_numbers(report, o, pd.DataFrame({x.field: found}).merge(totals, on=x.field, how="left")[o.alias])
                                      for o in measures[1:]]
    lines = [[first, *(of.get((i, j), "") for j in range(len(values))), *(column[i] for column in over)]
             for i, first in enumerate(firsts)]
    return Table([(title(x), False), *((v, True) for v in _labels(report, pd.DataFrame({by.field: values}), by)),
                  *((label[o], True) for o in measures[1:len(over) + 1])], lines, len(found))


def alternative(report: Report, kind: ChartType, df: pd.DataFrame, totals: pd.DataFrame | None, rows: Sequence[q.Group],
                columns: Sequence[q.Group], measures: Sequence[q.Measure], heading: str) -> str:
    """The chart in words: its kind, what it shows, how many row groups, and where each measure is lowest and highest."""
    x = rows[0]
    words = [tr("{kind} chart: {what}", kind=charts.chart_name(kind), what=heading) + "."]
    names, called = _labels(report, df, x), charts.series_names(report, measures)
    if n := df[x.field].nunique(dropna=False):
        words.append(trn("{field}: {n} value, {first}.", "{field}: {n} values, from {first} to {last}.", n,
                         field=report.field_map[x.field].title, first=names.iloc[0], last=names.iloc[-1]))
    for i, m in enumerate(measures):
        frame, groups = (df, [*rows, *columns]) if totals is None or i == 0 else (totals, list(rows))
        y = pd.to_numeric(frame[m.alias]).astype(float).reset_index(drop=True).dropna()
        if y.empty:
            continue

        def place(at: int, frame: pd.DataFrame = frame, groups: list[q.Group] = groups) -> str:
            return ", ".join(_labels(report, frame.iloc[[at]], g).iloc[0] for g in groups)

        low, high = y.idxmin(), y.idxmax()
        words.append(tr("{measure}: {low} at the lowest ({low_at}), {high} at the highest ({high_at}).", measure=called[m.alias],
                        low=_cell(report, m, y[low]), low_at=place(low), high=_cell(report, m, y[high]), high_at=place(high))
                     if y[low] != y[high] else f"{called[m.alias]}: {_cell(report, m, y[low])}.")
    return " ".join([*words, tr("The table below has the figures.")])


INFINITE = mark("The table has infinite values (inf), which the chart leaves out.")

# --- the card -----------------------------------------------------------------


def card(report: Report, kind: ChartType, df: pd.DataFrame, rows: Sequence[q.Group], columns: Sequence[q.Group],
         measures: Sequence[q.Measure], fmt: ChartFormat, *, chart_df: pd.DataFrame | None = None,
         totals: pd.DataFrame | None = None, was: kpi.Compared | None = None, colors: Mapping[str, str] | None = None,
         measure_colors: Mapping[str, str] | None = None, notes: Sequence[str] = (), truncated: bool = False,
         drawn: bool = True, limit: int = MAX_ROWS, hidden: int = 0, unfilled: bool = False,
         named: Mapping[str, str] | None = None) -> Card:
    """A result as the board draws it: ``kind`` and ``fmt`` are those of ``charts.instead``, and ``notes`` has what it says.
    ``df``: its rows, by ``rows`` and ``columns``; ``chart_df``: with their empty cells
    (``charts.fill``), None to draw ``df``; ``totals``: the measures over a split first one, by row group; ``was``: a KPI
    card's period before; ``truncated``: the result itself was cut; ``drawn``: False for the numbers alone;
    ``hidden``: the partial groups left out; ``unfilled``: ``chart_df`` lacks its empty cells, which are too many;
    ``named``: see ``specification``."""
    shown = measures[:1] if kind.one_dimension else measures
    x, color = (rows[0] if rows else None), (columns[0] if columns else None)
    heading = charts.title(report, measures, x and x.field, x and x.grain, color and color.field, color and color.grain)
    notes = [*notes, *([tr("More than {n} groups: these are the first {n}.", n=number(q.MAX_GROUPS))] if truncated else []),
             *([trn("{n} partial hidden", "{n} partial hidden", hidden)] if hidden else [])]
    if not (rows or columns):  # one line; a pivot has several, in a report whose chart is KPI cards too
        found = kpi.cards(report, measures, kpi.values(df, measures), was or kpi.Compared(), fmt)
        return Card(heading, numbers=[Number(c.label, c.value, c.change, c.good, c.said) for c in found],
                    notes=[*notes, *([was.note] if was and was.note else [])])
    numbers, drawn = table(report, df, totals, rows, columns, measures, limit), drawn and not kind.cards
    if why := charts.adds_up(
            report, kind, measures, color and color.field, fmt, x and x.field, x and x.grain, color and color.grain) if drawn else None:
        notes.append(why)
    if x is None or df.empty or why or not drawn:
        return Card(heading, table=numbers, notes=notes if len(df) else [*notes, tr("No rows.")])
    spec = specification(df if chart_df is None else chart_df, kind, report, x, shown, None if kind.one_dimension else color,
                         colors, fmt, measure_colors, named)
    if any(np.isinf(f[m.alias].astype(float)).any() for f in (df, totals) if f is not None for m in shown if m.alias in f):
        notes.append(known(INFINITE))
    if unfilled:
        notes.append(tr("With its empty cells, the chart would pass {n} groups: they are not drawn. Use a coarser date step.",
                        n=number(q.MAX_GROUPS)))
    return Card(heading, chart=spec, alternative=alternative(report, kind, df, totals, rows, columns, shown, heading),
                table=numbers, notes=notes)


# --- from a plan, as the board draws one -----------------------------------------


@dataclass(frozen=True)
class Read:
    """What a chart's statements returned: its rows, those of the measures over a split first one, the extent of each date
    period when the partial ones are hidden, and a KPI card's period before. ``named``: what the legend on screen names
    (``specification``)."""

    df: pd.DataFrame
    totals: pd.DataFrame | None = None
    spans: Mapping[q.Group, pd.DataFrame] = field(default_factory=dict)
    was: kpi.Compared | None = None
    named: Mapping[str, str] | None = None


def fetch(report: Report, plan: Plan, params: Mapping[str, Any], place: q.Place, url: Any, dialect: Dialect,
          cmap: Mapping[str, str], run: Callable[[q.Place, q.Statement], pd.DataFrame],
          errors: tuple[type[Exception], ...]) -> Read:
    """Run the statements of the chart ``plan`` describes. ``errors``: what a KPI card's second one may raise."""
    rows, columns = plan.groups()

    def groups(by: Sequence[q.Group], measures: Sequence[q.Measure]) -> pd.DataFrame:
        return run(place, q.aggregate(report, dialect, params, plan.filters, rows, by, measures, limit=q.MAX_GROUPS + 1,
                                      columns_map=cmap))

    df = groups(columns, plan.shown[:1] if plan.kept else plan.shown)
    if plan.kind.cards:
        return Read(df, was=kpi.compare(report, dialect, url, params, plan.filters, plan.shown, cmap, run, errors))
    dated = [g for g in rows + columns if g.grain and g.grain in q.PERIODS] if plan.hide_partial else []
    spans = {g: run(place, q.extents(report, dialect, params, g, plan.filters, columns_map=cmap)) for g in dated}
    return Read(df, groups((), plan.shown[1:]) if plan.kept else None, spans)


def planned(report: Report, plan: Plan, params: Mapping[str, Any], got: Read, limit: int = MAX_ROWS) -> Card:
    """The chart of ``plan`` from what ``fetch`` or the Dashboards page read, as the board draws it."""
    rows, columns = plan.groups()
    truncated = len(got.df) > q.MAX_GROUPS
    df = q.numbers(report, got.df.head(q.MAX_GROUPS), plan.shown)
    totals = None if got.totals is None else q.numbers(report, got.totals, plan.shown)
    chart_df, said, over, mine, hidden, unfilled = None, [], None, None, 0, False

    def whole(frame: pd.DataFrame) -> pd.DataFrame:
        keep = pd.Series(True, index=frame.index)
        for g, data in got.spans.items():
            if g.field in frame:
                keep &= q.complete_periods(frame[g.field], report, g.field, g.grain, params, plan.filters, spans=data)
        return frame[keep]

    if rows and not plan.kind.cards:
        x, color = rows[0], columns[0] if columns else None
        split = color and color.field
        kind, fmt, why = charts.instead(df, plan.kind, report, x.field, plan.shown, split, plan.fmt, x.grain, color and color.grain)
        plan = replace(plan, kind=kind, fmt=fmt, measures=plan.shown)
        chart_df, said = charts.add_share(df, plan.kind, report, x.field, plan.shown, split, plan.fmt, truncated)
        span = q.timeframe(report, x.field, params, plan.filters) if x.grain else None
        if plan.kept:
            chart_df, filled = charts.fill_split(chart_df, totals, plan.kind, report, x.field, plan.shown, split, x.grain,
                                                 plan.fmt.empty, span, trim=plan.fmt.trim_empty)
            unfilled = not filled
        else:
            full = charts.fill(chart_df, plan.kind, report, x.field, plan.shown, split, x.grain, plan.fmt.empty, span,
                               trim=plan.fmt.trim_empty)
            chart_df, unfilled = (chart_df, True) if full is None else (full, False)
        said = [why, *said] if why else said
        chart_df = whole(chart_df)
        dim, _ = charts.legend(chart_df, plan.kind, report, x.field, split, x.grain, color and color.grain, plan.shown)
        mine, over = plan.colors.get(dim or charts.SERIES), plan.colors.get(charts.MEASURE)
    hidden, df, totals = len(df) - len(whole(df)), whole(df), None if totals is None else whole(totals)
    return card(report, plan.kind, df, rows, columns, plan.shown, plan.fmt, chart_df=chart_df, totals=totals, was=got.was,
                colors=mine, measure_colors=over, notes=said, truncated=truncated, limit=limit,
                hidden=hidden, unfilled=unfilled, named=got.named)


def about(report: Report, plan: Plan, params: Mapping[str, Any], read: float | None) -> str:
    """A dashboard's chart: what it shows, its parameters and filters, and when it was read."""
    said = [value if what == tr("Filter") else f"{what}: {value}" for what, value in context(report, params, plan.filters)]
    return " · ".join(x for x in (dashboards.chart_title(plan, report), *said, *dashboards.not_applied(plan), read_at(report, read)) if x)


# --- the page -----------------------------------------------------------------


def _points(spec: Any) -> int:
    """The rows a specification holds. Altair keeps them in its ``datasets``, once each, which its layers name; a layer may
    also have its own."""
    if isinstance(spec, dict):
        if "datasets" in spec:
            rest = {k: v for k, v in spec.items() if k != "datasets"}
            return sum(map(len, spec["datasets"].values())) + _points(rest)
        data = spec.get("data")
        own = len(data["values"]) if isinstance(data, dict) and isinstance(data.get("values"), list) else 0
        return own + sum(_points(v) for k, v in spec.items() if k != "data")
    return sum(map(_points, spec)) if isinstance(spec, list) else 0


UNDRAWN = mark("This file has too many points for one more chart: here are its numbers alone. The board draws it.")


def fitted(cards: Sequence[Card]) -> list[Card]:
    """``cards`` with the charts that ``MAX_POINTS`` has room for, in order. A chart alone is always drawn: its result is
    cut at ``query.MAX_GROUPS``."""
    left, out = MAX_POINTS, []
    for c in cards:
        need = _points(c.chart) if c.chart else 0
        if need > left and any(o.chart for o in out):
            c = replace(c, chart=None, notes=[*c.notes, known(UNDRAWN)])
            need = 0
        left -= need
        out.append(c)
    return out


def is_cut(c: Card) -> bool:
    """Whether it leaves something out: rows of its table, or its chart."""
    return known(UNDRAWN) in c.notes or (c.table is not None and c.table.total > len(c.table.rows))


def page(report: Report, params: Mapping[str, Any], filters: Sequence[q.Filter], read: float | None, *cards: Card) -> Page:
    return Page(report.title, fitted(cards), read=read_at(report, read), context=context(report, params, filters))


def write(report: Report, params: Mapping[str, Any], filters: Sequence[q.Filter], kind: ChartType, df: pd.DataFrame,
          *shown: Any, **options: Any) -> str:
    """A result as a file (``card``'s arguments)."""
    return render(page(report, params, filters, df.attrs.get("read_at"), card(report, kind, df, *shown, **options)))
