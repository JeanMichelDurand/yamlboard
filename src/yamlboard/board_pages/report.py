"""The Reports page: pick a report, then see it with every control the board gives (``report_view``)."""

from __future__ import annotations

from dataclasses import replace

import streamlit as st

from yamlboard import board, report_state, report_view
from yamlboard.board import reports_dir, workspace
from yamlboard.schema import Report

ws = workspace()
reports = sorted((r for r in ws.reports.values() if r.active), key=lambda r: (r.folder.lower(), r.title.lower()))

# Each report as its reader left it, in the board's storage or in this browser: read before anything is drawn.
report_state.start(ws.reports, str(reports_dir()))

with st.sidebar:
    st.header("yamlboard", anchor=False)
    if ws.errors:
        with st.expander(f"{len(ws.errors)} report(s) not loaded", icon=":material/error:"):
            for err in ws.errors.values():
                st.caption(err)
    folder = reports_dir()
    if not reports:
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
    report_state.follow(ws.reports, rid, advanced, str(folder))

with report_state.kept(report):
    report_view.show(report, ws.url(report), ws.reports, advanced,
                     replace(board.SOURCE, drawn=report_state.drawn, forget=report_state.forget))
