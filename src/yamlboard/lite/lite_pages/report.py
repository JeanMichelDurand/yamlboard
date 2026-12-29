"""Edit a report YAML and check it, then see the report as the board shows it (``report_page``), on DuckDB-WASM
and the opened file."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from yamlboard import report_page
from yamlboard.lite import report_source, share
from yamlboard.lite import state as lite_state
from yamlboard.schema import Report

state = st.session_state
src = state.source


def localize(sql: str) -> str:
    """A path in the SQL that names the opened file reads the copy opened here."""
    return lite_state.localize(sql, src["name"], src["path"]) if src and src["kind"] == "file" else sql


def share_link(yaml_text: str) -> str:
    """The address that reopens this YAML with the filters, periods and parameters now in the page address."""
    base = Path(share.BASE_FILE).read_text(encoding="utf-8") if Path(share.BASE_FILE).exists() else ""
    return share.link(base, yaml_text, {k: st.query_params[k] for k in st.query_params})


share_panels = []  # the Share panel of this run, drawn again once the report has written the address


def show_share(slot, yaml_text: str) -> None:
    address = share_link(yaml_text)
    with slot.container():
        st.code(address, language=None, wrap_lines=True)
        st.caption(":material/info: The link holds this report's YAML and its filters, nothing else: no data. A file "
                   "you opened stays in this tab, so whoever opens the link opens the same file to run it.")
        if share.too_long(address):
            st.warning(f"This link is {len(address) / 1024:.1f} KB. Past about 8 KB, chat tools and mail clients may "
                       "cut it; send the YAML file (Download) instead.", icon=":material/warning:")


def refresh_share() -> None:
    for slot, yaml_text in share_panels:
        show_share(slot, yaml_text)


def toolbar(report: Report, yaml_text: str) -> None:
    row = st.container(horizontal=True)
    row.download_button("Download", yaml_text, f"{report.id}.yml", "application/x-yaml", icon=":material/download:")
    if row.button("Share", icon=":material/link:", help="A link that reopens this report with its filters"):
        state.share_open = not state.get("share_open", False)
    if row.button("Test its SQL", icon=":material/terminal:", disabled=src is None or bool(report.sources)):
        lite_state.set_sql(localize(report.sql.strip()), {p.name: p.type for p in report.parameters})
        st.switch_page(lite_state.page("query"))
    if state.get("share_open"):
        slot = st.empty()
        share_panels.append((slot, yaml_text))
        show_share(slot, yaml_text)  # now too: with no file open, no report runs


if state.pop("shared", None):
    st.info("Opened from a share link. Read the report's SQL before you open a file to run it.",
            icon=":material/link:")
await report_source.settle()  # noqa: F704, PLE1142 — stlite runs the script in an event loop
report_page.draw(
    lite_state.set_yaml, toolbar, "duckdb" if src else None, report_source.make(localize),
    lambda: st.info("Open the report's file in the sidebar to run it.", icon=":material/upload_file:"),
    f"`{src['name']}` (a path in its SQL that names this file reads the copy opened here)" if src else "",
    edit_fields=False, on_address=refresh_share)
