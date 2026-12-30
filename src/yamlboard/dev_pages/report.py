"""Edit a report YAML and check it, then see the report as the board shows it (``report_page``), on the
connection in the sidebar. *Save* writes the YAML to a file, and the connection to ``datasources.yml``."""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st
import yaml

from yamlboard import board, dev_datasources, dev_state, region, report_page
from yamlboard.schema import Report

state = st.session_state


def editor_text() -> str:
    """The editor's text in a button's callback: an edit made just before the click is not in ``yaml_text`` yet."""
    return state.get(f"yaml_editor:{state.yaml_version}", state.yaml_text)


def save_file(rid: str) -> None:
    """Write the connection the YAML was written on to ``datasources.yml``, then the YAML. A new file whose datasource
    name is another connection's there takes this one's name; a file that exists keeps the name it has, and is told."""
    path = Path(state.yaml_path or f"{rid}.yml").expanduser().resolve()
    text, new = editor_text(), not path.exists()
    notes: list[tuple[str, str]] = []
    try:
        if made := make_folder(path.parent):
            notes.append(("info", made))
    except (OSError, ValueError) as e:
        state["save_msg"] = [("error", f"Not saved: {dev_state.error_text(e)}")]
        return
    if path.parent.is_dir():  # else there is no report to add a connection for
        try:
            text = add_connection(path, text, new, notes)
        except (OSError, ValueError) as e:
            why = ("the file is not valid YAML" if isinstance(e.__cause__, yaml.YAMLError)  # which quotes its lines
                   else dev_state.error_text(e))
            notes.append(("warning", f"The connection was not added to `datasources.yml`: {why}"))
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as e:
        state["save_msg"] = [("error", f"Not saved: {dev_state.error_text(e)}"), *notes]
        return
    if text != editor_text():
        dev_state.set_yaml(text)
    state["save_msg"] = [("success", f"Saved to `{path}`."), *notes]


def make_folder(folder: Path) -> str | None:
    """Make the folder of the file to save, and say so; None: it is there. ``ValueError``: it would be outside the folder
    the dev app was started in, where a slip in the path would leave folders nobody looks for."""
    if folder.is_dir():
        return None
    here = Path.cwd().resolve()
    if not folder.is_relative_to(here):
        raise ValueError(f"there is no folder {folder}. Make it first: the dev app makes one only inside {here}")
    folder.mkdir(parents=True, exist_ok=True)
    return f"The folder `{folder.relative_to(here)}` was made."


def add_connection(path: Path, text: str, new: bool, notes: list[tuple[str, str]]) -> str:
    """Add the page's connection to ``datasources.yml`` if it is not there, and what to say to ``notes``. The report's
    text, which reads it when the report is new. Nothing for a report that does not run on it: it joins datasources of
    its own, or nothing was opened."""
    try:
        report = yaml.safe_load(text)
    except yaml.YAMLError:  # saved as it is, for later
        return text
    if (not isinstance(report, dict) or report.get("sources") or not state.url
            or (state.url == dev_datasources.MEMORY and not state.file)):
        return text
    given = os.environ.get("YAMLBOARD_DEV_DATASOURCES") if os.environ.get("YAMLBOARD_DEV_DATASOURCES_GIVEN") else None
    named = str(report.get("datasource", "default"))
    change = dev_datasources.plan(dev_datasources.file_for(path, given), named, state.url, path)
    dev_datasources.add(change)
    if change.line:
        notes.append(("success", f"Datasource `{change.name}` added to `{change.path}`."))
        if change.variables and not dev_datasources.works(change, state.url):
            names = ", ".join(f"`{k}`" for k, _ in change.variables)
            notes.append((
                "warning", (f"No password is written in that file. Before `yamlboard run`, set the environment variable "
                            f"{names} to the one of this connection, its special characters written as in a URL "
                            "(`@` is `%40`, `+` is `%2B`).")))
    if named == change.name:
        return text
    if new and (renamed := dev_datasources.renamed(text, change.name)):
        notes.append(("info", f"The report now reads `{change.name}`: `{named}` is already another connection."))
        return renamed
    notes.append((
        "warning", (f"The report still reads the datasource `{named}`. This connection is `{change.name}`: "
                    f"write `datasource: {change.name}` in the YAML to use it.")))
    return text


def toolbar(report: Report, yaml_text: str) -> None:
    rid = report.id
    row = st.container(horizontal=True, vertical_alignment="bottom")
    row.text_input("File", key="yaml_path", placeholder=f"{rid}.yml", persist_state="session",
                   help="Where *Save* writes the YAML, on this machine; relative to the directory the dev app runs "
                        "in. A folder that is not there is made, inside that directory. An existing file is replaced.")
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


def place() -> region.Board:
    """The settings of the board the file is for: the totals here are those its readers will see."""
    try:
        folder = region.above(Path(state.yaml_path or "report.yml").expanduser())
        return region.load(folder) if folder else region.Board()
    except region.RegionError as e:
        st.error(f"The board's regional settings do not load: {e}", icon=":material/public_off:")
        st.stop()


report_page.draw(dev_state.set_yaml, toolbar, state.url, board.SOURCE,
                 lambda: st.info("Connect to a database to see the report.", icon=":material/link_off:"),
                 "the connection in the sidebar", joined=dev_state.source_urls, place=place())
