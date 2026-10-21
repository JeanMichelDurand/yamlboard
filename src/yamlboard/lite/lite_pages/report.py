"""Edit a report YAML and check it, then see the report as the board shows it (``report_page``), on DuckDB-WASM
and the opened file."""

from __future__ import annotations

import streamlit as st

from yamlboard import report_page
from yamlboard.lite import report_source
from yamlboard.lite import state as lite_state
from yamlboard.schema import Report

state = st.session_state
src = state.source


def localize(sql: str) -> str:
    """A path in the SQL that names the opened file reads the copy opened here."""
    return lite_state.localize(sql, src["name"], src["path"]) if src and src["kind"] == "file" else sql


def toolbar(report: Report, yaml_text: str) -> None:
    row = st.container(horizontal=True)
    row.download_button("Download", yaml_text, f"{report.id}.yml", "application/x-yaml", icon=":material/download:")
    if row.button("Test its SQL", icon=":material/terminal:", disabled=src is None):
        lite_state.set_sql(localize(report.sql.strip()), {p.name: p.type for p in report.parameters})
        st.switch_page(lite_state.page("query"))


await report_source.settle()  # noqa: F704, PLE1142 — stlite runs the script in an event loop
report_page.draw(
    lite_state.set_yaml, toolbar, "duckdb" if src else None, report_source.make(localize),
    lambda: st.info("Open the report's file in the sidebar to run it.", icon=":material/upload_file:"),
    f"`{src['name']}` (a path in its SQL that names this file reads the copy opened here)" if src else "",
    edit_fields=False)
