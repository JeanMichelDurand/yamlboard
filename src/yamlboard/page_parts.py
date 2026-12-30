"""What the dev and lite apps' Report pages share: one runs on a server, the other in the browser (stlite), so
their pages differ only in how they run SQL."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import pandas as pd
import streamlit as st

from yamlboard import chart_engine, charts, kpi, settings, times
from yamlboard import query as q
from yamlboard.schema import Aggregation, FieldType, Grain, Parameter, Report

TYPE_WORDS = {"string": "Text", "integer": "Whole number", "number": "Number", "date": "Date",
              "timestamp": "Date and time", "boolean": "Yes or no"}


def type_words(name: str) -> str:
    return TYPE_WORDS[name]


def param_widget(p: Parameter, report: Report, values: Mapping[str, Any] | None = None) -> Any:
    """``values``: what the widgets open on, by parameter, over the defaults."""
    values = st.session_state.get("tested_params", {}) if values is None else values
    key = f"report_param:{report.id}:{p.name}"
    label = p.title + (" *" if p.required else "")
    try:  # the value last run on the Query page, where the bind may have had another type
        tested = q.coerce(p.type, values.get(p.name))
    except (TypeError, ValueError):
        tested = None
    default = tested if tested is not None else q.coerce(p.type, p.default)
    if p.type.temporal:
        starts = {r.start for r in report.ranges}
        today = times.today()
        return st.date_input(label + " (UTC)", value=default or (today - timedelta(days=30) if p.name in starts
                                                                  else today), key=key)
    if p.type.numeric:
        return st.number_input(label, value=default, step=1 if p.type is FieldType.INTEGER else None, key=key)
    if p.type is FieldType.BOOLEAN:
        return st.checkbox(label, value=bool(default), key=key)
    return st.text_input(label, value=default or "", key=key)


def field_frame(report: Report) -> pd.DataFrame:
    """What each result column allows, one row per field."""
    return pd.DataFrame([{
        "field": f.name, "label": f.label or "", "type": f.type.value, "visible": f.visible, "filter": f.filterable, "rows": f.groupable_rows,
        "columns": f.groupable_columns, "grains": [g.value for g in f.grains],
        "measures": [a.value for a in f.measures],
        "colors": ", ".join(f"{v} {c}" for v, c in f.colors.items()),
    } for f in report.field_map.values()])


def fields_table(report: Report, key: str | None = None) -> pd.DataFrame:
    """``field_frame`` shown; with ``key``, an editor of it (the dev app), and the table as edited."""
    df = field_frame(report)
    # Plain words for who never wrote the YAML; the help names its key.
    config = {
        "field": st.column_config.TextColumn("Field", help="The SQL's column (`name`)"),
        "label": st.column_config.TextColumn("Label", help="What the board shows; empty: the field's name (`label`)"),
        "type": st.column_config.SelectboxColumn("Type", width=130, options=list(TYPE_WORDS), required=True,
                                                 format_func=type_words, help="What its values are (`type`)"),
        "visible": st.column_config.CheckboxColumn("Shown", help="A column of the detail table, before the reader "
                                                                 "picks any (`visible`)"),
        "filter": st.column_config.CheckboxColumn("Filter by", help="Readers may filter on it (`filterable`)"),
        "rows": st.column_config.CheckboxColumn("Group by", help="One bar, one point or one row for each value "
                                                                 "(`groupable_rows`)"),
        "columns": st.column_config.CheckboxColumn("Split by", help="One colour, or one column of the pivot, for each "
                                                                    "value (`groupable_columns`)"),
        "grains": st.column_config.MultiselectColumn(
            "Date steps", width="medium", options=[g.value for g in Grain], format_func=lambda g: f"By {g}",
            help="How dates are grouped. A date: day to year; a date and time: minute to year (`grains`)"),
        "measures": st.column_config.MultiselectColumn(
            "Calculations", options=[*(a.value for a in Aggregation), *report.aggregations],
            format_func=lambda a: (report.aggregations[a].label or a if a in report.aggregations
                                   else charts.AGG_LABELS[Aggregation(a)]),
            help="What readers may compute from it. Sum, average, min, max, median, percentiles: numbers only (`measures`)"),
        "colors": st.column_config.TextColumn("Colours", width="small",
                                              help="Its values' colours in a chart, set in the YAML (`colors`)"),
    }
    if key is None:  # lists as text, no type picker: the lite app runs on stlite, whose Arrow is a stub
        st.dataframe(df.assign(grains=df["grains"].str.join(", "), measures=df["measures"].str.join(", ")),
                     hide_index=True, column_config={k: config[k] for k in ("visible", "filter", "rows", "columns")})
        return df
    return st.data_editor(df, hide_index=True, column_config=config, key=key, disabled=["field", "colors"],
                          num_rows="fixed")


def field_edits(df: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """``fields_table``'s rows as ``discover.with_fields`` takes them, by field name."""
    return {r["field"]: {"label": (r["label"] or "").strip(), "type": r["type"], "visible": bool(r["visible"]), "filterable": bool(r["filter"]),
                         "groupable_rows": bool(r["rows"]), "groupable_columns": bool(r["columns"]),
                         "grains": list(r["grains"] or []), "measures": list(r["measures"] or [])}
            for r in df.to_dict("records")}


def view_chart(report: Report, df: pd.DataFrame, params: dict[str, Any]) -> None:
    """The chart the board opens on, from the result of ``q.default_view``."""
    view = report.view
    measures = q.view_measures(report)
    shown = measures[:1] if view.chart.one_dimension else measures
    if view.chart.cards:
        kpi.show(report, measures, kpi.values(df, measures), kpi.Compared(), view.chart_format())
    elif view.rows and len(df):  # the chart the board opens on
        x = view.rows[0]
        split = [c for c in view.columns[:1] if not view.chart.one_dimension and c != x and len(measures) == 1]
        color = split[0] if split else None
        filters = settings.view_filters(report)
        x_grain = q.default_grain(report, x, params, filters)
        df = df.assign(**{m.alias: pd.to_numeric(df[m.alias]) for m in shown})
        fmt = view.chart_format()
        span = q.timeframe(report, x, params, filters) if x_grain else None
        color_grain = q.default_grain(report, color, params, filters) if color else None
        kind, fmt, note = charts.instead(df, view.chart, report, x, shown, color, fmt, x_grain, color_grain)
        filled = charts.fill(df, kind, report, x, shown, color, x_grain, fmt.empty, span, trim=fmt.trim_empty)
        chart_engine.show(df if filled is None else filled, kind, report, x, shown, color, x_grain, color_grain, fmt=fmt)
        if note:
            st.caption(note)
    elif not view.rows:
        st.caption("No `view.rows`: the board opens on the pivot, not a chart.")
