"""What the dev and lite apps' Report pages share: one runs on a server, the other in the browser (stlite), so
their pages differ only in how they run SQL."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import pandas as pd
import streamlit as st

from yamlboard import charts, times
from yamlboard import query as q
from yamlboard.i18n import known, mark, tr
from yamlboard.schema import Aggregation, FieldType, Grain, Parameter, Report

TYPE_WORDS = {"string": mark("Text"), "integer": mark("Whole number"), "number": mark("Number"), "date": mark("Date"),
              "timestamp": mark("Date and time"), "boolean": mark("Yes or no")}


def type_words(name: str) -> str:
    return known(TYPE_WORDS[name])


def param_widget(p: Parameter, report: Report, values: Mapping[str, Any] | None = None) -> Any:
    """``values``: what the widgets open on, by parameter, over the defaults."""
    values = st.session_state.get("tested_params", {}) if values is None else values
    key = f"report_param:{report.id}:{p.name}"
    label = p.title + (" *" if p.required else "")
    try:  # the value last run on the Query page, where the bind may have had another type
        tested = q.typed(p, values.get(p.name)) if p.multiple else q.coerce(p.type, values.get(p.name))
    except (TypeError, ValueError):
        tested = None
    default = tested if tested is not None else q.typed(p, p.default) if p.multiple else q.coerce(p.type, p.default)
    if p.multiple:
        return st.multiselect(label, [str(v) for v in default or ()], default=[str(v) for v in default or ()], accept_new_options=True,
                              placeholder=tr("Type a value, then Enter"), key=key)
    if p.type.temporal:
        starts = {r.start for r in report.ranges}
        today = times.today(report.time_zone)
        return st.date_input(f"{label} ({times.place(report.time_zone)})", value=default or (today - timedelta(days=30) if p.name in starts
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
        "field": st.column_config.TextColumn(tr("Field"), help=tr("The SQL's column (`name`)")),
        "label": st.column_config.TextColumn(tr("Label"), help=tr("What the board shows; empty: the field's name (`label`)")),
        "type": st.column_config.SelectboxColumn(tr("Type"), width=130, options=list(TYPE_WORDS), required=True,
                                                 format_func=type_words, help=tr("What its values are (`type`)")),
        "visible": st.column_config.CheckboxColumn(tr("Shown"), help=tr("A column of the detail table, before the reader "
                                                                       "picks any (`visible`)")),
        "filter": st.column_config.CheckboxColumn(tr("Filter by"), help=tr("Readers may filter on it (`filterable`)")),
        "rows": st.column_config.CheckboxColumn(tr("Group by"), help=tr("One bar, one point or one row for each value "
                                                                       "(`groupable_rows`)")),
        "columns": st.column_config.CheckboxColumn(tr("Split by"), help=tr("One colour, or one column of the pivot, for each "
                                                                          "value (`groupable_columns`)")),
        "grains": st.column_config.MultiselectColumn(
            tr("Date steps"), width="medium", options=[g.value for g in Grain],
            format_func=lambda g: tr("By {grain}", grain=charts.grain_name(Grain(g))),
            help=tr("How dates are grouped. A date: day to year; a date and time: minute to year (`grains`)")),
        "measures": st.column_config.MultiselectColumn(
            tr("Measures"), options=[*(a.value for a in Aggregation), *report.aggregations],
            format_func=lambda a: (report.aggregations[a].label or a if a in report.aggregations
                                   else known(charts.AGG_LABELS[Aggregation(a)])),
            help=tr("What readers may compute from it. Sum, average, min, max, median, percentiles: numbers only (`measures`)")),
        "colors": st.column_config.TextColumn(tr("Colours"), width="small",
                                              help=tr("Its values' colours in a chart, set in the YAML (`colors`)")),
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
