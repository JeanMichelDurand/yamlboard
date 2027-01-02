"""The board's settings kept in the reader's browser (its local storage), so a report opens again as it was left.

What is kept is a saved view file's content (``settings``) for every report opened, and the report shown: read once
a session, before the page draws (``read``), then written on every run (``write``). A value the reports no longer allow is skipped, as
when a file is opened. A report the session already has a setting of (from a link, or a dashboard's chart opened)
keeps none of its stored ones: mixed in, they would make another view than the one asked for. Kept per browser and
per folder of reports; clearing the site's data forgets it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import streamlit as st

from yamlboard import settings, url_state
from yamlboard.i18n import tr
from yamlboard.schema import Report

STORE = "yamlboard:settings:"  # the storage item's name, before the folder's
KEY = "yb:local"  # the component's key
LOADED = "yb:local_loaded"  # the session read the browser's settings (or found none): it may write them now
RESTORED = "yb:local_restored"  # the reports whose settings came from the browser
NOTICE = "yb:local_notice"  # the settings were just read: the page says so once

JS = """
export default function (component) {
  const { data, setTriggerValue } = component
  let stored = null
  try { stored = window.localStorage.getItem(data.name) } catch (e) { stored = null }  // blocked: none kept
  if (data.read) {
    setTriggerValue("loaded", stored ?? "")
  } else if (typeof data.text === "string" && data.text !== stored) {
    try { window.localStorage.setItem(data.name, data.text) } catch (e) { /* full or blocked: not kept */ }
  }
}
"""


def restored_keys(text: str, reports: Mapping[str, Report], held: set[str]) -> tuple[dict[str, Any], list[str]]:
    """The session-state keys to set from the stored ``text``, and the reports they belong to. Less the keys already
    ``held`` (the page address's, the session's), and all those of a report with a key held. Nothing from a text
    that is not settings (an older format, a damaged item)."""
    try:
        keys, _ = settings.restore(text, reports)
    except settings.SettingsError:
        return {}, []
    # A link's filters, periods and parameters leave the report's stored chart, sort and columns (a filtered report
    # reloaded keeps them), but none of its stored filters, periods and parameters: an address does not write those at
    # their default (``url_state.write``), so what it leaves out is the report's own, not what the browser kept.
    taken = {k.split(":", 1)[0] for k in held if ":" in k and not url_state.is_link_key(k)}
    linked = {k.split(":", 1)[0] for k in held if url_state.is_link_key(k)}
    keys = {k: v for k, v in keys.items() if k not in held and not (url_state.is_link_key(k) and k.split(":", 1)[0] in linked) and k.split(":", 1)[0] not in taken}
    return keys, sorted({k.split(":", 1)[0] for k in keys if ":" in k and k.split(":", 1)[0] in reports})


def _store() -> Any:
    # Registered on each call, as sort_table: the registry is the runtime's (each AppTest has its own).
    return st.components.v2.component("yamlboard_local_settings", js=JS)


def read(reports: Mapping[str, Report], folder: str) -> None:
    """Once a session, before the page draws anything: the browser's settings of ``folder``, applied, then the page
    runs again. Drawn first, the page's report list would send its default back over the stored report. Nothing to
    read without a browser (AppTest)."""
    state = st.session_state
    if state.get(LOADED) or not st.context.headers:
        state[LOADED] = True
        return

    def loaded() -> None:
        if (said := state.get(KEY)) is None:  # its reader had changed page meanwhile, and the session forgot it: asked again there
            return
        state[LOADED] = True
        text = said.loaded
        if text:
            keys, rids = restored_keys(text, reports, {*st.query_params, *map(str, state)})
            state.update(keys)
            state[RESTORED], state[NOTICE] = rids, bool(rids)

    _store()(data={"name": STORE + folder, "read": True}, key=KEY, on_loaded_change=loaded)
    st.caption(tr("Opening the reports as you left them…"))
    st.button(tr("Open them as their YAML sets them"), icon=":material/restart_alt:", type="tertiary",
              on_click=lambda: state.update({LOADED: True}), help=tr("If this page stays here: the browser's settings "
              "are not read (scripts or storage blocked)"))
    st.stop()


def write(reports: Mapping[str, Report], current: str, folder: str) -> None:
    """The session's settings into the browser, every report opened and ``current``, the report the next session
    opens on."""
    text = settings.dumps(settings.export(st.session_state, reports, current))
    _store()(data={"name": STORE + folder, "text": text}, key=KEY, on_loaded_change=lambda: None)


def forget(rid: str) -> None:
    """Back to ``rid``'s defaults: its settings leave the session and the page address (a control bound to it would
    read it back), so the next write leaves them out of the browser."""
    state = st.session_state
    for k in [k for k in state if str(k).startswith(f"{rid}:")]:
        del state[k]
    for k in [k for k in st.query_params if k.startswith(f"{rid}:")]:
        del st.query_params[k]
    state[RESTORED] = [r for r in state.get(RESTORED, []) if r != rid]
