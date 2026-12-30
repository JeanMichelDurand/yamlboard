"""The board: reports to filter and group on the fields they allow, and dashboards of saved views' charts.

Run with ``yamlboard run REPORTS_DIR``. Every interaction becomes SQL on the source database
(see ``query.py``); results are cached for ten minutes per statement. The pages are in ``board_pages/``.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from yamlboard import audit, board, logs, theme, ui

ASSETS = Path(__file__).with_name("assets")
PAGES = Path(__file__).with_name("board_pages")
st.set_option("logger.enableRich", False)  # on where rich is installed: prints an error's text past ``logs.without_data``
logs.without_data()  # before anything that can fail; ``logs.setup`` asks for it too
look = theme.current()
st.set_page_config(page_title=look.title, page_icon=look.icon or str(ASSETS / "yamlboard.png"), layout="wide")
ui.logo(look.logo_of(theme.mode()) or str(ASSETS / "yamlboard.svg"))
ui.follow_theme(look)
try:
    logs.setup("yamlboard.log")
except logs.LogDirError as e:  # logging is compulsory: no log, no app
    st.error(f"{e}. Fix it, or set another directory with `--log-dir`.", icon=":material/error:")
    st.stop()
try:
    audit.start()
except audit.AuditError as e:  # asked for and not writable: no trail, no app
    st.error(f"{e}. Fix it, or start without `--audit`.", icon=":material/error:")
    st.stop()
board.gate()  # access.yml in the reports' folder: sign the reader in, or stop here

st.navigation([
    st.Page(PAGES / "report.py", title="Reports", icon=":material/table_chart:", default=True),
    st.Page(PAGES / "dashboard.py", title="Dashboards", icon=":material/dashboard:"),
], position="top").run()
