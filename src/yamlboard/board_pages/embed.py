"""One report, alone, in another application's page: ``/embed?report=<id>`` (docs/design/embedding.md). ``app.py`` has had
``board.gate(frame=True)`` let its reader in. A dashboard is the Dashboards page itself, at ``/embed-dashboard``."""

from __future__ import annotations

from dataclasses import replace

import streamlit as st

from yamlboard import board, report_view

ws = board.workspace()
asked = st.query_params.get("report", "")
report = ws.reports.get(asked)
if report is None or not report.active:
    board.not_here("report", asked)
report_view.show(report, ws.url(report), ws.reports, False,  # those this reader may open: a link to another is no link
                 replace(board.SOURCE, framed=True, download=board.while_here), linked=True)
