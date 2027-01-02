"""What an editor holds and has not saved, kept over a reload of the page: the dashboard editor's draft and the report
editor's.

A reload starts a new session, so the draft waits in this process's memory. The browser's tab keeps a random key and
nothing else (its session storage: a tab closed forgets it). A draft is found with the key *and* the person who signed
in, so whoever signs in next in the same tab finds nothing; signing out deletes that person's drafts. Without a sign-in
the key is all there is. An editor gives what its author chose, never a result's rows.

A board started again has forgotten them, and so has another replica.
"""

from __future__ import annotations

import logging
import pickle
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import streamlit as st

from yamlboard import board, store
from yamlboard.i18n import tr

DASHBOARD, REPORT = "dashboard", "report"
KEY = "yb:unsaved"  # this tab's key, once the session has one; "": it has none to keep
COMPONENT = "yb:unsaved_tab"  # the component's
BACK = "yb:unsaved_back"  # the editors whose draft was put back: each says so until it is saved or dropped
KEPT_FOR = 12 * 3600  # seconds since the last change: a working day
MAX_DRAFTS = 500  # of everyone; the oldest goes
MAX_EACH = 20  # of one person who signed in, whose oldest goes: they push nobody else's out
MAX_SIZE = 200_000  # bytes of a draft with all it holds, 60 times the largest example dashboard (2026-12-31): 100 MB in all
log = logging.getLogger("yamlboard")

# A trigger only when the tab has a key the session does not know: a page without a draft costs no other run.
JS = """
let asked = false  // once a page: Streamlit 1.64 calls this again before the answer is taken
export default function (component) {
  const { data, setTriggerValue } = component
  try {
    const held = window.sessionStorage.getItem("yamlboard:unsaved")
    if (data.key === null) { if (held && !asked) { asked = true; setTriggerValue("found", held) } }
    else if (data.key) window.sessionStorage.setItem("yamlboard:unsaved", data.key)
    else window.sessionStorage.removeItem("yamlboard:unsaved")
  } catch (e) { /* blocked: a reload loses the draft */ }
}
"""


@dataclass
class _Kept:
    what: bytes  # pickled: a copy, and its size with it. Written and read here only
    at: float


_Name = tuple[str, str, str, str]  # issuer, subject, the tab's key, the editor
_KEPT: OrderedDict[_Name, _Kept] = OrderedDict()  # the least recently written first
_LOCK = threading.Lock()


def _owner() -> tuple[str, str] | None:
    """Whose drafts this session reads and writes; None: someone signed in that no other could be told from."""
    who = board.person()
    return (who.issuer, who.subject) if who.known or who is store.NOBODY else None


def _tidy(now: float, owner: tuple[str, str] | None = None) -> None:
    """``owner``: who has just kept a draft. Those of people who did not sign in are told apart by nothing a browser does not
    choose: they share ``MAX_DRAFTS``."""
    if owner and owner != (store.NOBODY.issuer, store.NOBODY.subject):
        for name in [n for n in _KEPT if n[:2] == owner][:-MAX_EACH]:
            del _KEPT[name]
    while _KEPT and (len(_KEPT) > MAX_DRAFTS or now - next(iter(_KEPT.values())).at > KEPT_FOR):
        _KEPT.popitem(last=False)


def _name(editor: str) -> _Name | None:
    key, owner = st.session_state.get(KEY), _owner()
    return (*owner, key, editor) if key and owner else None


def keep(editor: str, what: Any) -> None:
    """Keep ``what`` this editor holds, in place of what it held. Too large, it is not kept."""
    if (name := _name(editor)) is None:
        return
    try:
        held = pickle.dumps(what)
    except Exception as e:  # noqa: BLE001 — an object that is no plain data: the editor goes on without; no traceback, it could quote a value
        log.warning("the changes of the %s editor are not kept: %s", editor, type(e).__name__)
        held = None
    with _LOCK:
        _KEPT.pop(name, None)
        if held is not None and len(held) <= MAX_SIZE:
            _KEPT[name] = _Kept(held, time.monotonic())
        _tidy(time.monotonic(), name[:2])


def drop(editor: str) -> None:
    """Nothing is left to save there."""
    st.session_state.get(BACK, set()).discard(editor)
    if name := _name(editor):
        with _LOCK:
            _KEPT.pop(name, None)


def say_back(editor: str) -> None:
    """In the editor: what it shows is from before a reload. Not a toast: the page's next run would take it away."""
    if editor in st.session_state.get(BACK, ()):
        st.caption(tr(":material/history: Your changes from before the page was reloaded are back. They are not saved yet."))


def forget(who: store.Person) -> None:
    """``who`` signs out: none of their drafts stays, whatever the tab."""
    with _LOCK:
        for name in [n for n in _KEPT if n[:2] == (who.issuer, who.subject)]:
            del _KEPT[name]


def _held(editor: str) -> Any | None:
    if (name := _name(editor)) is None:
        return None
    with _LOCK:
        _tidy(time.monotonic())
        kept = _KEPT.get(name)
        return pickle.loads(kept.what) if kept else None


def _tab(key: str | None, found: Callable[[str], None]) -> None:
    """Have the browser's tab keep ``key``, forget its own (""), or, with None, give the one it has to ``found``."""
    def told() -> None:
        if (said := st.session_state.get(COMPONENT)) is not None:  # None: its reader had changed page meanwhile
            found(str(said.found or ""))

    # Registered on each call, as sort_table: the registry is the runtime's.
    st.components.v2.component("yamlboard_unsaved", js=JS)(
        data={"key": key}, key=COMPONENT, height=0, on_found_change=told)


def sync(editing: bool, put_back: Mapping[str, Callable[[Any], bool]]) -> None:
    """On a page with an editor, before anything reads its state. ``editing``: one is open, so the tab needs a key.
    ``put_back``: for each editor, what opens it again on what it held, before the page runs; False: it cannot."""
    state = st.session_state
    if editing and not state.get(KEY):
        state[KEY] = secrets.token_urlsafe(32)

    def found(key: str) -> None:
        if state.get(KEY):  # an editor was opened before the browser answered: that one counts
            return
        state[KEY] = key[:100]
        state[BACK] = {editor for editor, open_ in put_back.items() if (what := _held(editor)) is not None and open_(what)}
        if not state[BACK]:
            state[KEY] = ""

    _tab(state.get(KEY), found)
