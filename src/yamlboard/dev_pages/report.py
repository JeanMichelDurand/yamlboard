"""Edit a report YAML and check it, then see the report as the board shows it (``report_page``), on the
connection in the sidebar. *Save* writes the YAML to a file, and the connection to ``datasources.yml``."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote

import streamlit as st
import yaml

from yamlboard import board, dev_datasources, dev_state, report_page
from yamlboard.schema import Report

state = st.session_state


def editor_text() -> str:
    """The editor's text in a button's callback: an edit made just before the click is not in ``yaml_text`` yet."""
    return state.get(f"yaml_editor:{state.yaml_version}", state.yaml_text)


def save_file(rid: str) -> None:
    """Write the YAML, and the connection it was written on to ``datasources.yml``. A new file whose datasource name is
    another connection's there takes this one's name; a file that exists keeps the name it has, and is told."""
    path = Path(state.yaml_path or f"{rid}.yml").expanduser().resolve()
    text, new = editor_text(), not path.exists()
    notes: list[tuple[str, str]] = []
    change = None
    try:
        change = connection_change(path, text)
        if change and (named := yaml.safe_load(text).get("datasource", "default")) != change.name:
            if new and (renamed := dev_datasources.renamed(text, change.name)):
                text = renamed
                notes.append(("info", f"The report now reads `{change.name}`: `{named}` is already another connection."))
            else:
                notes.append((
                    "warning", (f"The report still reads the datasource `{named}`. This connection is `{change.name}`: "
                                f"write `datasource: {change.name}` in the YAML to use it.")))
    except (OSError, ValueError, yaml.YAMLError) as e:
        change = None
        notes.append(("warning", f"The connection was not added to `datasources.yml`: {dev_state.error_text(e)}"))
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as e:
        state["save_msg"] = [("error", f"Not saved: {dev_state.error_text(e)}")]
        return
    if text != editor_text():
        dev_state.set_yaml(text)
    notes.insert(0, ("success", f"Saved to `{path}`."))
    if change and change.line:
        try:
            dev_datasources.add(change)
        except (OSError, ValueError) as e:
            notes.append(("warning", f"`{change.name}` was not added to `{change.path}`: {dev_state.error_text(e)}"))
        else:
            notes.append(("success", f"Datasource `{change.name}` added to `{change.path}`."))
            if unset := [f"`{k}`" for k, v in change.variables if unquote(os.environ.get(k, "")) != unquote(v)]:
                notes.append((
                    "warning", ("No password is written in that file. Before `yamlboard run`, set the environment "
                                f"variable {', '.join(unset)} to what you typed in the connection.")))
    state["save_msg"] = notes


def connection_change(path: Path, text: str) -> dev_datasources.Change | None:
    """What ``datasources.yml`` needs for this report; None when it does not run on the page's connection: it joins
    datasources of its own, or nothing was opened."""
    report = yaml.safe_load(text)
    if not isinstance(report, dict) or report.get("sources") or not state.url:
        return None
    if state.url == dev_datasources.MEMORY and not state.file:
        return None
    file = dev_datasources.file_for(path, os.environ.get("YAMLBOARD_DEV_DATASOURCES"),
                                    os.environ.get("YAMLBOARD_DEV_YAML"))
    return dev_datasources.plan(file, str(report.get("datasource", "default")), state.url)


def toolbar(report: Report, yaml_text: str) -> None:
    rid = report.id
    row = st.container(horizontal=True, vertical_alignment="bottom")
    row.text_input("File", key="yaml_path", placeholder=f"{rid}.yml", persist_state="session",
                   help="Where *Save* writes the YAML, on this machine; relative to the directory the dev app runs "
                        "in. An existing file is replaced.")
    row.button("Save", icon=":material/save:", on_click=save_file, args=(rid,), help="Write the YAML to the file, and its connection "
               "to `datasources.yml` if it is not there")
    row.download_button("Download", yaml_text, f"{rid}.yml", "application/x-yaml", icon=":material/download:")
    if row.button("Test its SQL", icon=":material/terminal:", disabled=bool(report.sources),
                  help="Not for `sources`: test each one's `sql` on the Query page, on its own database."
                  if report.sources else None):
        dev_state.set_sql(report.sql.strip(), {p.name: p.type for p in report.parameters})
        st.switch_page(dev_state.page("query"))
    for kind, text in state.pop("save_msg", []):
        getattr(st, kind)(text, icon=":material/save:" if kind == "success" else None)


report_page.draw(dev_state.set_yaml, toolbar, state.url, board.SOURCE,
                 lambda: st.info("Connect to a database to see the report.", icon=":material/link_off:"),
                 "the connection in the sidebar", joined=dev_state.source_urls)
