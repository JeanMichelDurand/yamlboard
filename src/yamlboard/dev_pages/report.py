"""Edit a report YAML and check it, then see the report as the board shows it (``report_page``), on the
connection in the sidebar. *Save* writes the YAML to a file."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from yamlboard import board, dev_state, report_page
from yamlboard.schema import Report

state = st.session_state


def editor_text() -> str:
    """The editor's text in a button's callback: an edit made just before the click is not in ``yaml_text`` yet."""
    return state.get(f"yaml_editor:{state.yaml_version}", state.yaml_text)


def save_file(rid: str) -> None:
    path = Path(state.yaml_path or f"{rid}.yml").expanduser().resolve()
    try:
        path.write_text(editor_text(), encoding="utf-8")
    except OSError as e:
        state["save_msg"] = ("error", f"Not saved: {dev_state.error_text(e)}")
        return
    state["save_msg"] = ("success", f"Saved to `{path}`.")


def toolbar(report: Report, yaml_text: str) -> None:
    rid = report.id
    row = st.container(horizontal=True, vertical_alignment="bottom")
    row.text_input("File", key="yaml_path", placeholder=f"{rid}.yml", persist_state="session",
                   help="Where *Save* writes the YAML, on this machine; relative to the directory the dev app runs "
                        "in. An existing file is replaced.")
    row.button("Save", icon=":material/save:", on_click=save_file, args=(rid,), help="Write the YAML to the file")
    row.download_button("Download", yaml_text, f"{rid}.yml", "application/x-yaml", icon=":material/download:")
    if row.button("Test its SQL", icon=":material/terminal:", disabled=bool(report.sources),
                  help="Not for `sources`: test each one's `sql` on the Query page, on its own database."
                  if report.sources else None):
        dev_state.set_sql(report.sql.strip(), {p.name: p.type for p in report.parameters})
        st.switch_page(dev_state.page("query"))
    if msg := state.pop("save_msg", None):
        getattr(st, msg[0])(msg[1], icon=":material/save:")


report_page.draw(dev_state.set_yaml, toolbar, state.url, board.SOURCE,
                 lambda: st.info("Connect to a database to see the report.", icon=":material/link_off:"),
                 "the connection in the sidebar", joined=dev_state.source_urls)
