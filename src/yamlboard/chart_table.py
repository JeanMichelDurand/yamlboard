"""The numbers of a chart as a table: what a reader who does not see the chart reads in its place, whatever draws it
(either engine, a map, a graph, a Gantt chart). ``numbers`` and ``html`` are pure; ``button`` puts it on the page.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from html import escape
from typing import Any

import pandas as pd

from yamlboard import charts, formats
from yamlboard import query as q
from yamlboard.formats import PLAIN, Formats
from yamlboard.i18n import number, tr
from yamlboard.schema import EMPTY, AxisSide, ChartFormat, ChartType, Report

SIGNS = "yb_signs"  # of ``numbers``, in the table's ``attrs``: the columns that are amounts of a currency
ROWS = 500  # at most, written into the page: past that, the download has them all


def _shares(df: pd.DataFrame, kind: ChartType, groups: Sequence[q.Group], measures: Sequence[q.Measure],
            fmt: ChartFormat) -> dict[str, pd.Series]:
    """The percentages ``kind`` draws or tells, by measure: of the whole for a slice; of its row group for a value of a
    100% chart, and of a stacked or an area one that is split (``charts._with_share``). Measures drawn as columns add up
    with those on the same axis (``charts._combo``)."""
    if not groups:
        return {}
    values = {m.alias: pd.to_numeric(df[m.alias]) for m in measures}
    if kind.one_dimension:
        return {a: 100 * v / v.sum() for a, v in values.items()}
    split = len(groups) > 1
    if not (kind in charts.PERCENT or (split and (kind.stacked or kind is ChartType.AREA))):
        return {}
    if not charts.several(kind, measures):
        return {a: 100 * v / v.groupby(df[groups[0].field], dropna=False).transform("sum") for a, v in values.items()}
    drawn = charts.marks(kind, measures, fmt)
    bars = [a for a in values if drawn[a] in (ChartType.COLUMN, ChartType.BAR)]
    sides = {a: fmt.axis_of(a) for a in values}
    if len(set(sides.values())) < 2:
        sides = dict.fromkeys(values, AxisSide.PRIMARY)
    return {a: 100 * values[a] / sum(values[b].fillna(0) for b in bars if sides[b] is sides[a]) for a in bars}


def _refused(report: Report, groups: Sequence[q.Group], measures: Sequence[q.Measure], kind: ChartType,
             fmt: ChartFormat | None) -> bool:
    """Whether the page draws no chart, as its shares would be of a false total (``charts.adds_up``): the table has none."""
    if not groups:
        return False
    x, color = groups[0], None if kind.one_dimension or len(groups) < 2 else groups[1]
    return charts.adds_up(report, kind, measures, color and color.field, fmt, x.field, x.grain, color and color.grain) is not None


def numbers(df: pd.DataFrame, report: Report, groups: Sequence[q.Group], measures: Sequence[q.Measure],
            kind: ChartType = ChartType.COLUMN, fmt: ChartFormat | None = None) -> pd.DataFrame:
    """An aggregate result under the titles its chart shows, a period as the chart writes it; each measure of a ``kind``
    chart that draws shares with its percentage, and the share line, last."""
    if len(groups) > 1 and charts.keeps_split(kind, measures, groups[1].field):
        return _split(df, report, groups, measures, kind, fmt or ChartFormat())
    fields = report.field_map
    fm = formats.of(report)

    def texts(g: q.Group) -> pd.Series:
        temporal = fields[g.field].type.temporal
        shown = charts._text(df[g.field], temporal, g.grain, report.first_day, fields[g.field].zone)
        return shown.map(fm.say) if temporal else shown

    columns = [(fields[g.field].title, texts(g)) for g in groups]
    shares = {} if _refused(report, groups, measures, kind, fmt) else _shares(df, kind, groups, measures, fmt or ChartFormat())
    names = charts.series_names(report, measures)
    for m in measures:
        columns.append((names[m.alias], df[m.alias]))
        if m.alias in shares:
            columns.append((f"{names[m.alias]} (%)", shares[m.alias].round(1)))
    if charts.LINE in df:
        name = next(iter(df[charts.LINE_NAME].dropna()), tr("Share"))
        columns.append((f"{name} (%)", df[charts.LINE].round(1)))
    out = pd.concat([values for _, values in columns], axis=1) if columns else pd.DataFrame(index=df.index)
    out.columns = [title for title, _ in columns]
    out.attrs[SIGNS] = {names[m.alias]: s for m in measures if (s := charts.sign(report, m)) != formats.NO_SIGN}
    return out


def _split(df: pd.DataFrame, report: Report, groups: Sequence[q.Group], measures: Sequence[q.Measure], kind: ChartType,
           fmt: ChartFormat) -> pd.DataFrame:
    """``numbers`` of a chart that keeps its split (``view.split_first``): one row a row group, the first measure in a
    column for each split value, in the legend's order, and the others' own value of the row group once."""
    (x, color), (first, *others) = groups, measures
    df = df.reset_index(drop=True)
    drawn = q.split_kind(kind, charts.marks(kind, measures, fmt, color.field)[first.alias])
    parts = numbers(df, report, groups, [first], drawn, fmt)  # the row group, the split value, then the measure
    row, rows = pd.factorize(df[x.field], use_na_sentinel=False)
    whole = numbers(df.drop_duplicates(x.field), report, [x], others).reset_index(drop=True)
    columns, signs = [whole.iloc[:, 0]], dict(whole.attrs[SIGNS])
    for at, value in df[color.field].drop_duplicates().sort_values(na_position="last").items():
        mine = df[color.field].isna() if pd.isna(value) else df[color.field] == value
        for k in range(2, parts.shape[1]):  # its number, and its share if the chart shows one
            cells = pd.Series(parts.iloc[:, k][mine].to_numpy(), index=row[mine]).reindex(range(len(rows)))
            columns.append(cells.rename(f"{parts.iloc[at, 1]}: {parts.columns[k]}"))
            if own := parts.attrs[SIGNS].get(parts.columns[k]):
                signs[columns[-1].name] = own
    out = pd.concat([*columns, whole.iloc[:, 1:]], axis=1)
    out.attrs[SIGNS] = signs
    return out


def _text(value: Any, fm: Formats = PLAIN) -> str:
    """A value of the table. A float has 15 significant digits: all that it surely holds, and at least those of the
    chart's tooltip (Vega writes 12 of them, Plotly every one, 0.30000000000000004 included: Chromium, 2026-12-30)."""
    from yamlboard.sort_table import _cell

    value = value.item() if hasattr(value, "item") else value
    if isinstance(value, float) and not math.isnan(value):
        plain = str(int(value)) if value.is_integer() and abs(value) < 1e15 else f"{value:.15g}"
        return fm.restyle(f"{int(value):,}" if plain.isdigit() else f"{value:,.15g}") if fm.numbers else plain
    text = _cell(value, None, False, fm)
    return EMPTY if text is None else fm.number(value, text)


def _amount(value: Any, fm: Formats, sign: formats.Sign) -> str:
    text = _text(value, fm)
    if sign == formats.NO_SIGN or text == EMPTY:
        return text
    return formats.signed(text if fm.numbers else f"{value:,.15g}", sign)


def html(df: pd.DataFrame, name: str, fm: Formats = PLAIN) -> str:
    """``df`` as an HTML table named ``name``: every text escaped, one row a line, numbers on the right."""
    from yamlboard.sort_table import is_number

    shown, signs = df.head(ROWS), df.attrs.get(SIGNS, {})
    right = [is_number(shown.iloc[:, i]) for i in range(shown.shape[1])]
    align = [' style="text-align: right"' if r else ' style="text-align: left"' for r in right]
    marks = [signs.get(c, formats.NO_SIGN) for c in shown.columns]
    head = "".join(f'<th scope="col"{a}>{escape(str(c))}</th>' for c, a in zip(shown.columns, align, strict=True))
    body = "".join("<tr>" + "".join(f"<td{a}>{escape(_amount(v, fm, s))}</td>" for v, a, s in zip(row, align, marks, strict=True)) + "</tr>"
                   for row in shown.itertuples(index=False, name=None))
    return (f'<div class="yb-table" tabindex="0" role="region" aria-label="{escape(name)}"><table><caption>{escape(name)}'
            f"</caption><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>")


def button(slot: Any, table: Callable[[], pd.DataFrame], name: str, key: str, fm: Formats = PLAIN) -> None:
    """The *Table* icon, in ``slot``: what ``table`` gives under the name of its chart, made and written into the page only
    once opened."""
    import streamlit as st

    from yamlboard import ui

    box = slot.popover(ui.icon("table", tr("Table")), help=tr("The numbers of the chart, as a table"), type="tertiary", key=key,
                       on_change="rerun")
    if not box.open:
        return
    df = table()
    with box:
        st.html(html(df, name, fm))
        if len(df) > ROWS:
            st.caption(tr("The first {shown} of {n} rows.", shown=number(ROWS), n=number(len(df))))


def titled(df: pd.DataFrame, titles: Mapping[str, str]) -> pd.DataFrame:
    """The columns of ``df`` that ``titles`` names, under those titles."""
    kept = [c for c in df.columns if c in titles]
    return df[kept].set_axis([titles[c] for c in kept], axis=1)
