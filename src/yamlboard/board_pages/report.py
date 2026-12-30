"""The Reports page: pick a report, then see it with every control the board gives (``report_view``)."""

from __future__ import annotations

from typing import Any

import streamlit as st

from yamlboard import board, drafts, editing, local_settings, report_editor, report_view
from yamlboard.board import reports_dir, workspace
from yamlboard.schema import Report

ws = workspace()
reports = sorted((r for r in ws.reports.values() if r.active), key=lambda r: (r.folder.lower(), r.title.lower()))

# Each report as it was left in this browser: read once a session, before anything is drawn; written on every run.
local_settings.read(ws.reports, str(reports_dir()))

report_editor.after_save(ws.reports)

with st.sidebar:
    st.header("yamlboard", anchor=False)
    if ws.errors:
        with st.expander(f"{len(ws.errors)} report(s) not loaded", icon=":material/error:"):
            for err in ws.errors.values():
                st.caption(err)
    folder = reports_dir()
    if editing.enabled():
        report_editor.new_button(st.container())
    if not reports:
        report_editor.dialog(ws, None)
        st.info(f"No report to show in `{folder}`." if folder is not None
                else "Import a folder of reports to start." if board.can_import()
                else "No folder of reports: start with `yamlboard run FOLDER`.")
        board.import_folder()
        st.stop()
    by_id = {r.id: r for r in reports}
    rid = st.selectbox(
        "Report", list(by_id), format_func=lambda i: by_id[i].name, key="report", bind="query-params",
    )
    report: Report = by_id[rid]
    advanced = st.toggle("Advanced mode", key="advanced",
                         help="Adds the pivot view and the SQL of each result.")
    if board.can_import():
        with st.expander("Import another folder", icon=":material/folder_open:"):
            board.import_folder()
    local_settings.write(ws.reports, rid, str(folder))

if st.session_state.pop(local_settings.NOTICE, False) and rid in st.session_state.get(local_settings.RESTORED, []):
    st.toast("Opened as you left it in this browser. :material/restart_alt: goes back to the report's defaults.",
             icon=":material/history:")


def _buttons(slot: Any) -> None:
    if editing.enabled():
        report_editor.edit_button(slot, report)
    drafts.send_to_dashboard(slot, report)


report_editor.dialog(ws, report)  # before the report, which stops the page where it cannot be shown
report_view.show(report, ws.url(report), ws.reports, advanced, board.SOURCE, actions=_buttons)
