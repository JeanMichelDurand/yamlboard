"""The numbers of a chart as a table: what a reader who does not see the chart reads in its place, whatever draws it
(either engine, a map, a graph, a Gantt chart). ``numbers`` and ``html`` are pure; ``button`` puts it on the page.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape
from typing import Any

import pandas as pd

from yamlboard import charts
from yamlboard import query as q
from yamlboard.schema import EMPTY, Report

ROWS = 500  # at most, written into the page: past that, the download has them all


def numbers(df: pd.DataFrame, report: Report, groups: Sequence[q.Group], measures: Sequence[q.Measure]) -> pd.DataFrame:
    """An aggregate result under the titles its chart shows, a period as the chart writes it; the share line, last."""
    fields = report.field_map
    columns = [(fields[g.field].title, charts._text(df[g.field], fields[g.field].type.temporal, g.grain)) for g in groups]
    columns += [(charts.measure_label(report, m), df[m.alias]) for m in measures]
    if charts.LINE in df:
        name = next(iter(df[charts.LINE_NAME].dropna()), "Share")
        columns.append((f"{name} (%)", df[charts.LINE].round(1)))
    out = pd.concat([values for _, values in columns], axis=1) if columns else pd.DataFrame(index=df.index)
    out.columns = [title for title, _ in columns]
    return out


def html(df: pd.DataFrame, name: str) -> str:
    """``df`` as an HTML table named ``name``: every text escaped, one row a line, numbers on the right."""
    from yamlboard.sort_table import cells, is_number

    shown = df.head(ROWS)
    right = [is_number(shown.iloc[:, i]) for i in range(shown.shape[1])]
    align = [' style="text-align: right"' if r else ' style="text-align: left"' for r in right]
    head = "".join(f'<th scope="col"{a}>{escape(str(c))}</th>' for c, a in zip(shown.columns, align, strict=True))
    unique = shown.set_axis([str(i) for i in range(shown.shape[1])], axis=1)  # two columns may have the same title
    body = "".join("<tr>" + "".join(f"<td{a}>{escape(EMPTY if v is None else v)}</td>" for v, a in zip(row, align, strict=True))
                   + "</tr>" for row in cells(unique))
    return (f'<div class="yb-table" tabindex="0" role="region" aria-label="{escape(name)}"><table><caption>{escape(name)}'
            f"</caption><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>")


def button(slot: Any, df: pd.DataFrame, name: str, key: str) -> None:
    """The *Table* icon, in ``slot``: ``df`` under the name of its chart, written into the page only once opened."""
    import streamlit as st

    from yamlboard import ui

    box = slot.popover(ui.icon("table", "Table"), help="The numbers of the chart, as a table", type="tertiary", key=key,
                       on_change="rerun")
    if not box.open:
        return
    with box:
        st.html(html(df, name))
        if len(df) > ROWS:
            st.caption(f"The first {ROWS:,} of {len(df):,} rows.")


def titled(df: pd.DataFrame, titles: Mapping[str, str]) -> pd.DataFrame:
    """The columns of ``df`` that ``titles`` names, under those titles."""
    kept = [c for c in df.columns if c in titles]
    return df[kept].set_axis([titles[c] for c in kept], axis=1)
