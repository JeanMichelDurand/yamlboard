"""Each report as its reader left it: kept by the board's storage for who is signed in (``board.storage``), else by
their browser (``local_settings``). The Reports page asks here, and does not know which one answers.

What is kept is a saved view file's content for one report (``settings``), and no more. It is checked again each time it
opens, against the report as it is now and for a reader who may see it: what the report no longer offers is left out.

The rules (docs/design/storage.md, "A report reopens as it was left"):

- the page address wins, then what the session holds (a dashboard's chart, a saved view), then the store, then the YAML;
- only a change by the reader writes: opening a report or a link does not;
- a state that was not read is not written over.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import streamlit as st

from yamlboard import board, local_settings, settings
from yamlboard.i18n import tr
from yamlboard.schema import Report
from yamlboard.store import Preferences, Store, StoreError

KEPT = "yb:kept"  # (issuer, subject, report id) -> _Kept
PREFERENCES = "yb:preferences"  # the last ones kept, or those the page opened on; None: they could not be read
# What the page address says of a report. An address that says any of it says all of it: what it leaves out is the
# report's own (``report_view.URL``, ``url_state``).
ADDRESS = ("chart", "row", "col", "measures", "split_first", "filters")


@dataclass
class _Kept:
    """One report in this session."""

    report: Report
    given: bool = False  # the session held a view of it when it opened: a dashboard's chart, a saved view
    seen: str | None = None  # its settings when last looked at
    advanced: bool = False  # the mode it was drawn in: each has controls of its own
    whole: bool = False  # drawn to its end: a setting that appears from now on is the reader's, not a default
    drawing: bool = False
    read: bool = False  # what the store holds of it is known
    due: bool = False  # the reader changed something the store does not have
    text: str | None = None  # ...what it is to hold; None: nothing, they went back to the report's own view
    older: bool = False  # the store holds a state that could not be read before the reader changed something
    problem: str = ""  # why nothing is read or written


def _key(rid: str) -> tuple[str, str, str]:
    who = board.person()
    return who.issuer, who.subject, rid


def _all() -> dict[tuple[str, str, str], _Kept]:
    return st.session_state.setdefault(KEPT, {})


# --- the last report, and the advanced mode ----------------------------------------------------------------------

def start(reports: Mapping[str, Report], folder: str) -> None:
    """Before the page draws anything, once a session: the report it opens on, and in which mode."""
    state, storage = st.session_state, board.storage()
    if storage is None:
        local_settings.read(reports, folder)
        return
    if PREFERENCES in state:
        return
    try:
        kept = storage.preferences(board.person())
    except StoreError:
        state[PREFERENCES] = None
        return
    state[PREFERENCES] = kept
    last = reports.get(kept.last_report or "")
    if last and last.active and "report" not in state and "report" not in st.query_params:
        state["report"] = last.id
    if kept.advanced is not None and "advanced" not in state:
        state["advanced"] = kept.advanced


def follow(reports: Mapping[str, Report], rid: str, advanced: bool, folder: str) -> None:
    """The page shows ``rid``: the next session opens on it."""
    state, storage = st.session_state, board.storage()
    if storage is None:
        local_settings.write(reports, rid, folder)
        return
    before, now = state.get(PREFERENCES), Preferences(rid, advanced)
    if before is None:
        return
    if PREFERENCES + ":shown" not in state:  # what the page opened on, maybe a link's: not a choice
        state[PREFERENCES], state[PREFERENCES + ":shown"] = now, True
        return
    if before == now:
        return
    try:
        storage.keep_preferences(board.person(), now)
        state[PREFERENCES] = now
    except StoreError:
        pass  # tried again on the next run


# --- one report --------------------------------------------------------------------------------------------------

@contextmanager
def kept(report: Report) -> Iterator[None]:
    """Around the drawing of ``report``: it opens as it was left, and what the reader changes is kept."""
    storage, rid = board.storage(), report.id
    if storage is None:
        if st.session_state.pop(local_settings.NOTICE, False) and rid in st.session_state.get(local_settings.RESTORED, []):
            _opened(browser=True)
        yield
        return
    entry, advanced = _all().get(_key(rid)), bool(st.session_state.get("advanced"))
    if entry is None:
        given = any(str(k).startswith(f"{rid}:") for k in st.session_state)
        entry = _all()[_key(rid)] = _Kept(report, given, advanced=advanced)
        _read(storage, entry)
    else:
        if entry.report != report or entry.advanced != advanced:
            # Its file changed, or the other mode's controls come with their defaults: nobody chose what differs.
            entry.report, entry.advanced, entry.seen, entry.whole = report, advanced, None, False
        _look(entry)
        if not entry.read and not entry.older:
            _read(storage, entry)
    _write(storage, entry)  # before the queries: a reader who closes a slow page has their choice kept
    _say(entry)
    entry.drawing, whole = True, False
    try:
        yield
        whole = True
    finally:  # stopped by an error, or by the reader's next click, too
        entry.drawing = False
        if entry.whole:
            _look(entry)  # a filter added while the page was drawn
            _write(storage, entry)
        else:
            entry.seen, entry.whole = _settings(rid, entry.report), whole


def drawn(rid: str) -> None:
    """A part of the page that reruns alone was drawn (the detail's rows): the reader may have changed its sort."""
    entry, storage = _all().get(_key(rid)), board.storage()
    if entry is not None and storage is not None and not entry.drawing:
        _look(entry)
        _write(storage, entry)


def opened(rid: str) -> None:
    """The session was given another view of ``rid``, a dashboard's chart: the reader changed nothing yet."""
    _all().pop(_key(rid), None)


def forget(rid: str) -> None:
    """Back to ``rid``'s own view, as its YAML sets it, now and the next time it opens."""
    local_settings.forget(rid)
    entry, storage = _all().get(_key(rid)), board.storage()
    if entry is not None and storage is not None:
        _all()[_key(rid)] = entry = _Kept(entry.report, advanced=entry.advanced, read=True, due=True)
        _write(storage, entry)


def _reopen(rid: str) -> None:
    """What was left of ``rid`` could not be read when it opened, and can be now: in place of what the page shows."""
    local_settings.forget(rid)
    _all().pop(_key(rid), None)


def _settings(rid: str, report: Report) -> str:
    own = {k: v for k, v in st.session_state.to_dict().items() if str(k).startswith(f"{rid}:")}
    return settings.dumps(settings.export(own, {rid: report}))


def _look(entry: _Kept) -> None:
    """Whether the reader changed something since the last look."""
    now = _settings(entry.report.id, entry.report)
    if entry.seen is not None and now != entry.seen:
        entry.seen, entry.text, entry.due = now, now, True


def _read(storage: Store, entry: _Kept) -> None:
    rid = entry.report.id
    try:
        text = storage.report_state(board.person(), rid)
    except StoreError as e:
        entry.problem = str(e)
        return
    entry.problem = ""
    if text is not None and entry.due:
        entry.older = True
        return
    entry.read = True
    if text is None or entry.given:
        return
    keys = _stored_keys(text, entry.report)
    if any(k.startswith(f"{rid}:") for k in st.query_params):
        said = {f"{rid}:{name}" for name in ADDRESS}
        keys = {k: v for k, v in keys.items() if k not in said and not k.startswith(f"{rid}:period:")}
    if not keys:
        return
    state = st.session_state
    state.update(settings.over_page(keys, [entry.report]))
    state[local_settings.RESTORED] = sorted({*state.get(local_settings.RESTORED, []), rid})
    entry.seen, entry.whole = None, False  # what it draws now is where it starts from
    _opened()


def _stored_keys(text: str, report: Report) -> dict[str, Any]:
    try:
        keys, _ = settings.restore(text, {report.id: report})
    except settings.SettingsError:  # an older format: the report opens as its YAML sets it
        return {}
    return {k: v for k, v in keys.items() if k.startswith(f"{report.id}:")}


def _write(storage: Store, entry: _Kept) -> None:
    if not (entry.due and entry.read):
        return
    rid, state = entry.report.id, st.session_state
    try:
        storage.keep_report_state(board.person(), rid, entry.text)
    except StoreError as e:
        entry.problem = str(e)  # still due: tried again on the next run
        return
    entry.due, entry.problem = False, ""
    others = {r for r in state.get(local_settings.RESTORED, []) if r != rid}
    state[local_settings.RESTORED] = sorted(others if entry.text is None else {*others, rid})


def _opened(browser: bool = False) -> None:
    st.toast((tr("Opened as you left it in this browser.") if browser else tr("Opened as you left it.")) + " "
             + tr("*Report's own view* goes back to the report as its file sets it."), icon=":material/history:")


def _say(entry: _Kept) -> None:
    """One line when what the reader does here is not kept."""
    if entry.older:
        line = st.container(horizontal=True, vertical_alignment="center")
        line.caption(tr(":material/cloud_off: The view you had left could not be read when this report opened, so what you "
                     "change here is not kept."))
        line.button(tr("Open it as I had left it"), key=f"yb:reopen:{entry.report.id}", type="tertiary",
                    on_click=_reopen, args=(entry.report.id,))
    elif entry.problem and not entry.read:
        st.caption(tr(":material/cloud_off: {why} This report opens as its file sets it, and what you "
                      "change is not kept.", why=entry.problem))
    elif entry.problem:
        st.caption(tr(":material/cloud_off: {why} Your last changes to this report are not kept yet.", why=entry.problem))
