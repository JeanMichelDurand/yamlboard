"""The page of ``yamlboard theme``: what a theme looks like on every component, chart and message, with its contrasts.
Made-up data; no report, no database. Run with ``yamlboard theme FOLDER``.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from yamlboard import board, chart_engine, chart_table, charts, gantt, graphs, theme, ui
from yamlboard import query as q
from yamlboard.schema import Aggregation, ChartFormat, ChartType, Good, Grain, Report, Share
from yamlboard.sort_table import sort_table

ASSETS = Path(__file__).with_name("assets")
TEAMS = ("Access", "Billing", "Network", "Phone", "Print", "Security", "Storage", "Web")
REPORT = Report.model_validate({
    "id": "sample", "title": "Sample", "datasource": "none", "sql": "select 1",
    "fields": [
        {"name": "month", "label": "Month", "type": "date", "groupable": True, "grains": "all"},
        {"name": "team", "label": "Team", "groupable": True},
        {"name": "hours", "label": "Hours", "type": "number", "measures": ["avg"]},
        {"name": "task", "label": "Task"}, {"name": "start", "label": "Start", "type": "date"},
        {"name": "end", "label": "End", "type": "date"}, {"name": "source", "label": "From"}, {"name": "target", "label": "To"}],
    "gantt": {"label": "task", "start": "start", "end": "end", "color": "team"},
    "graph": {"source": "source", "target": "target"}})
COUNT, HOURS = q.Measure(), q.Measure("hours", Aggregation.AVG)


def rows(teams: int = 3) -> pd.DataFrame:
    """Tickets by month and team, and the hours of each month."""
    months = pd.date_range("2026-01-01", periods=6, freq="MS")
    return pd.DataFrame([{"month": m, "team": t, COUNT.alias: 20 + (i * 7 + j * 11) % 30, HOURS.alias: 20.0 + (i * 5) % 17}
                         for i, m in enumerate(months) for j, t in enumerate(TEAMS[:teams])])


def contrasts(look: theme.Theme) -> None:
    found = theme.checks(look)
    low = [c for c in found if c.low]
    st.subheader("Contrasts")
    if low:
        st.warning(f"{len(low)} of {len(found)} are under the minimum of WCAG 2.2, level AA.", icon=":material/contrast:")
    else:
        st.success(f"All {len(found)} reach the minimum of WCAG 2.2, level AA.", icon=":material/check:")
    table = pd.DataFrame([{"Side": c.mode, "Result": "too low" if c.low else "ok", "Contrast": c.shown, "Minimum": f"{c.least:g}",
                           "Colour": c.what.rstrip(","), "On": c.where} for c in sorted(found, key=lambda c: not c.low)])
    st.html(chart_table.html(table, "Contrasts of the theme, those too low first"))
    st.caption("Not checked: the logo, the borders, a colour set in a report, and whether two chart colours can be told apart.")


def components() -> None:
    st.subheader("Texts and controls")
    st.markdown("A text, **in bold**, *in italics*, with [a link](https://yamlboard.example) and `some code`.")
    st.caption("A caption: a hint, a date, a count.")
    st.code("select team, count(*)\nfrom tickets  -- a comment\ngroup by team", language="sql")
    with st.container(horizontal=True):
        st.button("Main button", type="primary")
        st.button("Button")
        st.button("Quiet button", type="tertiary", icon=":material/restart_alt:")
        st.button("Disabled", disabled=True)
    left, right = st.columns(2)
    with left.container(border=True):
        st.selectbox("A list", TEAMS)
        st.multiselect("Several values", TEAMS, TEAMS[:2])
        st.text_input("A text", placeholder="A hint")
    with right.container(border=True):
        st.segmented_control("A choice", ["Chart", "Pivot", "Detail"], default="Chart")
        st.toggle("A switch", value=True)
        st.checkbox("A box", value=True)
        st.date_input("A date", datetime(2026, 1, 31))
    with st.expander("A part that opens"):
        st.write("Its content.")


def states() -> None:
    st.subheader("Good, warning and bad")
    st.success("A success", icon=":material/check:")
    st.info("An information", icon=":material/info:")
    st.warning("A warning", icon=":material/warning:")
    st.error("An error", icon=":material/error:")
    st.markdown(":green-badge[:material/check: good] :orange-badge[:material/warning: warning] :red-badge[:material/error: bad]")
    with st.container(horizontal=True):
        for label, value, change, good in (("Answered", "1,204", "+86 (+7.7%)", Good.UP), ("Late", "38", "+5 (+15.2%)", Good.DOWN),
                                           ("Open", "212", "+3 (+1.4%)", None)):
            st.metric(label, value, change, delta_color={Good.UP: "normal", Good.DOWN: "inverse"}.get(good, "off"))


def drawings() -> None:
    st.subheader("Charts")
    df = rows()
    shared, _ = charts.add_share(df, ChartType.COLUMN_STACKED, REPORT, "month", [COUNT], "team",
                                 ChartFormat(share=Share("team", (TEAMS[0],))))
    drawn = [(rows(len(TEAMS)), ChartType.COLUMN_STACKED, COUNT, "team"), (df, ChartType.LINE, COUNT, "team"),
             (df, ChartType.COLUMN, [COUNT, HOURS], "team"), (shared, ChartType.COLUMN_STACKED, COUNT, "team"),
             (df.groupby("team", as_index=False)[COUNT.alias].sum(), ChartType.DONUT, COUNT, None)]
    names = ["Eight colours", "Lines", "A line over columns", "A share line", "Donut"]
    plotly = importlib.util.find_spec("plotly") is not None
    if not plotly:
        st.caption("Plotly is not installed: only Vega-Lite's charts are drawn (`pip install 'yamlboard[plotly]'`).")
    for tab, (data, kind, measures, color) in zip(st.tabs(names), drawn, strict=True):
        x, grain = ("team", None) if kind.one_dimension else ("month", Grain.MONTH)
        with tab:
            slots = st.columns(2) if plotly else [st.container()]
            with slots[0]:
                st.caption("Vega-Lite")
                chart_engine.show(data, kind, REPORT, x, measures, color, grain, legend_width=360)
            if plotly:
                from yamlboard import charts_plotly

                with slots[1]:
                    st.caption("Plotly")
                    charts_plotly.show(data, kind, REPORT, x, measures, color, grain, key=f"plotly:{kind}:{color}:{len(data)}:{len(data.columns)}",
                                       height=chart_engine.PAGE_HEIGHT)


def others() -> None:
    st.subheader("Table, schedule, graph and map")
    df = rows().assign(month=lambda d: d["month"].dt.strftime("%Y-%m"))[["month", "team", COUNT.alias]]
    sort_table(df.head(6), {"month": "Month", "team": "Team", COUNT.alias: "Tickets"}, [], key="table", on_sort=lambda order: None)
    tasks = pd.DataFrame({"yb_label": ["Plan", "Build", "Test"], "yb_color": TEAMS[:3],
                          "yb_start": pd.to_datetime(["2026-01-05", "2026-01-19", "2026-02-16"]),
                          "yb_end": pd.to_datetime(["2026-01-16", "2026-02-20", "2026-03-06"])})
    chart_engine.show_gantt(gantt.bars(tasks, REPORT, datetime(2026, 2, 10)), REPORT)
    links = pd.DataFrame({"yb_source": ["Web", "Web", "Phone"], "yb_target": ["Billing", "Access", "Billing"],
                          "yb_n": [12, 7, 4], "yb_m": [12, 7, 4]})
    st.graphviz_chart(graphs.dot(links, REPORT.graph, {}, True))
    ends = theme.scale()
    st.markdown(f"The maps' scale: {charts.swatch(ends[0])} low, {charts.swatch(ends[1])} high." if ends else
                "The maps keep yamlboard's scale: the theme has no `scale` on this side.")


def main() -> None:
    look = theme.current()
    st.set_page_config(page_title=f"Theme check · {look.title}", page_icon=look.icon or str(ASSETS / "yamlboard.png"), layout="wide")
    ui.logo(look.logo_of(theme.mode()) or str(ASSETS / "yamlboard.svg"))
    ui.follow_theme(look)
    with st.sidebar:
        st.header(board.title())
        st.write("Made-up data, in your theme.")
        st.caption("Restart the command to see a change of the file."
                   + (" The page's menu (⋮) shows the other side." if len(look.sides) > 1 else ""))
    board.foot()
    st.title(f"Theme check: the {theme.mode()} side")
    contrasts(look)
    components()
    states()
    drawings()
    others()


main()
