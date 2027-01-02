"""The board: reports to filter and group on the fields they allow, and dashboards of saved views' charts.

Run with ``yamlboard run REPORTS_DIR``. Every interaction becomes SQL on the source database
(see ``query.py``); results are cached for ten minutes per statement. The pages are in ``board_pages/``.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from yamlboard import audit, board, embedding, first_screen, logs, theme, ui
from yamlboard.i18n import tr

ASSETS = Path(__file__).with_name("assets")
PAGES = Path(__file__).with_name("board_pages")
st.set_option("logger.enableRich", False)  # on where rich is installed: prints an error's text past ``logs.without_data``
logs.without_data()  # before anything that can fail; ``logs.setup`` asks for it too
look = theme.current()
st.set_page_config(page_title=look.title, page_icon=look.icon or str(ASSETS / "yamlboard.png"), layout="wide")
REPORTS = st.Page(PAGES / "report.py", title=tr("Reports"), icon=":material/table_chart:", default=True)
DASHBOARDS = st.Page(PAGES / "dashboard.py", title=tr("Dashboards"), icon=":material/dashboard:")
frame = None  # the page for another application that this address asks for (docs/design/embedding.md)
if embedding.offered():
    frames = [st.Page(PAGES / "embed.py", title=tr("Report"), url_path="embed"),
              st.Page(PAGES / "dashboard.py", title=tr("Dashboard"), url_path="embed-dashboard")]
    asked = st.navigation([REPORTS, DASHBOARDS, *frames], position="hidden")
    frame = asked if asked in frames else None
if frame is None:
    ui.logo(look.logo_of(theme.mode()) or str(ASSETS / "yamlboard.svg"))
else:
    st.html(ui.NAME_CSS + embedding.BARE)
ui.follow_theme(look)
try:
    logs.setup("yamlboard.log")
except logs.LogDirError as e:  # logging is compulsory: no log, no app
    st.error(tr("{why}. Fix it, or set another directory with `--log-dir`.", why=e), icon=":material/error:")
    st.stop()
try:
    audit.start()
except audit.AuditError as e:  # asked for and not writable: no trail, no app
    st.error(tr("{why}. Fix it, or start without `--audit`.", why=e), icon=":material/error:")
    st.stop()
board.settle()
if frame is not None:
    board.ask_application()  # before `gate`, which stops the page of a reader it does not know yet
    board.gate(frame=True)
    ui.speak()
    frame.run()
    st.stop()
board.gate()  # access.yml in the reports' folder: sign the reader in, or stop here
with st.sidebar:  # out of the page's own flow
    ui.speak()

pages = st.navigation([REPORTS, DASHBOARDS], position="top")
if pages is not DASHBOARDS:
    first_screen.left()
try:
    pages.run()
finally:  # a page that stops early too: under what it wrote in the sidebar
    board.foot()
