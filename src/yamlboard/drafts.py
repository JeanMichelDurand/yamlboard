"""The dashboard being built or edited in this session: started on the Dashboards page, or by *Send to dashboard* on a
report, and written to the reports folder's ``dashboards/`` where the board edits its files (``editing``), else kept by
the board's storage for its author (``store``), else downloaded.

The draft holds the dashboard as it was when the reader took it, and the version of its file, so that saving over what
someone else wrote meanwhile is refused. What the reader changed is the page's state (``board_pages/dashboard.py``).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

import streamlit as st

from yamlboard import board, dashboards, editing, kept_dashboards, propose_dialog, settings, unsaved
from yamlboard.board import dashboards_dir, hidden_reports, person
from yamlboard.dashboards import Dashboard
from yamlboard.i18n import tr
from yamlboard.schema import Report
from yamlboard.store import Action, Entry, Store, Stored, StoreError, may

DRAFT = "dash:draft"
INCOMING = "dash:incoming"  # what a report page sent, until the Dashboards page places it: report, title, view, settings
DASHBOARD_PAGE = "board_pages/dashboard.py"  # for st.switch_page, relative to app.py
_NEW = "\0new"
# What the page holds of the draft (its keys under ``prefix``) that its author chose: not its buttons nor the editor's own.
_CHOSEN = re.compile(r"(columns|height|height_was|layout|period|dates|grain|vars|colors|name|description|added|views|titles"
                     r"|only_theirs|selected|var:.*|c.*:(period|dates|grain|chart|" + "|".join(dashboards.FLAGS) + "))", re.DOTALL)


@dataclass(frozen=True)
class Draft:
    dashboard: Dashboard
    version: str | None = None  # of its file, as ``editing.read`` gave it; None: a new file, or a board that writes none
    kept: Stored | None = None  # the storage's dashboard it changes, as it was when taken
    personal: bool = False  # goes to the storage, on a board that edits its files too
    hidden: frozenset[str] = frozenset()  # the reports its author was not told of when taken, whatever they may see since
    proposal: dict[str, Any] | None = None  # its file is on the repository's main branch, and it goes there (``propose_dialog``)
    left_out: int = 0  # the charts of such reports that a copy does not hold


def current() -> Draft | None:
    return st.session_state.get(DRAFT)


def stop() -> None:
    st.session_state.pop(DRAFT, None)
    unsaved.drop(unsaved.DASHBOARD)


def prefix(d: Dashboard) -> str:
    """Of the page's state for ``d``: a copy of a file has its own."""
    return f"dash:{d.label}:{d.sig}:"


def keep_unsaved(size: int) -> None:
    """The draft and what its author changed, over a reload of the page (``unsaved``). ``size``: its text's length.
    Not a proposal: see ``report_editor.sync_unsaved``."""
    state, draft = st.session_state, current()
    if draft.proposal:
        return
    start = prefix(draft.dashboard)
    held = {k: v for k, v in state.items() if str(k).startswith(start) and _CHOSEN.fullmatch(str(k)[len(start):])}
    unsaved.keep(unsaved.DASHBOARD, {"draft": draft, "state": held, "from": state.get("dashboard_from"),
                                     "folder": dashboards_dir()}, size)


def put_back(kept: Mapping[str, Any]) -> bool:
    """Open again the draft that ``keep_unsaved`` kept, before the page runs."""
    state, draft = st.session_state, kept["draft"]
    if current() is not None or kept["folder"] != dashboards_dir() or (draft.version is not None and not editing.enabled()):
        return False
    state.update(kept["state"])
    state[DRAFT] = state["dashboard_edited"] = draft  # the page starts over from a draft it did not edit
    state["dashboard_from"] = kept["from"]
    return True


def new_name() -> str:
    return tr("My dashboard")


def new() -> None:
    st.session_state[DRAFT] = Draft(Dashboard(new_name(), [], sig=uuid.uuid4().hex[:12]))


def take(d: Dashboard) -> None:
    """Edit ``d``. Raises ``editing.EditError``, ``OSError`` or ``DashboardError`` when its file cannot be."""
    version = None
    folder = dashboards_dir()
    if d.file and folder is not None and editing.enabled():
        path = folder / d.file
        text, version = editing.read(path.resolve())
        d = replace(dashboards.load(text, path.parent, path.stem, d.folder), file=d.file, twin=d.twin)
    elif keeper() is not None:  # the storage reads no view file: each view is written in the dashboard
        d = replace(d, cells=[replace(c, raw={**c.raw, "report": c.report, "view": c.view})
                              if not c.error and isinstance(c.raw.get("view"), str) else c for c in d.cells])
    st.session_state[DRAFT] = Draft(d, version)


def take_kept(stored: Stored, hidden: Collection[str]) -> None:
    """Edit a dashboard of the storage, or a personal copy of it when its reader may not change it. ``hidden``: the reports
    they are not told of (``kept_dashboards.hidden_in``)."""
    d = kept_dashboards.load(stored)
    if may(person(), Action.CHANGE, stored.entry):
        st.session_state[DRAFT] = Draft(d, kept=stored, personal=True, hidden=frozenset(hidden))
        return
    seen, _ = kept_dashboards.without(d, hidden, board.workspace().reports)
    st.session_state[DRAFT] = Draft(seen, personal=True, left_out=len(d.cells) - len(seen.cells))


def take_proposal(d: Dashboard) -> None:
    """Change ``d`` as its file is on the repository's main branch, to propose it. Raises ``propose_dialog.Refused``."""
    there, hidden, proposal = propose_dialog.opened_dashboard(d)
    st.session_state[DRAFT] = Draft(there, hidden=hidden, proposal=proposal)


def keeper(draft: Draft | None = None) -> Store | None:
    """The storage, when ``draft`` (a new one by default) is saved there: a board that edits its files writes a file."""
    if draft and draft.proposal or editing.enabled() and not (draft and draft.personal):
        return None
    kept = board.storage()
    return kept if kept is not None and kept.keeps_dashboards and may(person(), Action.BUILD) else None


def keep(kept: Store, draft: Draft, text: str, hidden: Collection[str], fields: Collection[str], copy: bool = False) -> Entry:
    """Save the draft in the storage: over the dashboard it was taken from, with what its author was not shown
    (``kept_dashboards.with_hidden``), or as a new personal one (``copy``). Raises ``StoreError`` (``Conflict``); the draft is still there."""
    if draft.kept is None or copy:
        return board.changed(Action.BUILD, lambda: kept.save_dashboard(person(), text)).entry
    entry = draft.kept.entry
    text = kept_dashboards.with_hidden(text, draft.kept.doc, hidden, fields)
    save = lambda: kept.save_dashboard(person(), text, entry.id, entry.version)
    return board.changed(Action.CHANGE, save, entry).entry


def save(draft: Draft, name: str, text: str, copy: bool = False) -> str:
    """Write the draft, a new file unless it came from one (``copy``: a new one all the same, beside it). Its path from
    the dashboards' directory. Raises ``editing.EditError`` (``Changed``) or ``OSError``; the draft is still there then."""
    folder = dashboards_dir()
    if folder is None:
        raise editing.EditError(tr("no folder of reports"))
    if draft.version is not None and not copy:
        editing.save((folder / draft.dashboard.file).resolve(), text, draft.version)
        return draft.dashboard.file
    beside = PurePosixPath(draft.dashboard.file).parent
    here = Path(folder, beside)
    file = dashboards.file_name(name, [p.name for p in here.iterdir()] if here.is_dir() else [])
    editing.save((here / file).resolve(), text, None)
    return (beside / file).as_posix()


def view_shown(report: Report) -> tuple[dict[str, Any], dict[str, Any]]:
    """The report as its page shows it, as a dashboard's cell keeps it: its view, and its settings."""
    state: Mapping[str, Any] = st.session_state
    view = settings.export(state, {report.id: report})["reports"].get(report.id, {})
    own: dict[str, Any] = {}
    for rg in report.ranges[:1]:  # a view keeps no date, a cell does
        days = state.get(f"{report.id}:range:{rg.start}") or ()
        if state.get(f"{report.id}:period:{rg.start}") == settings.CUSTOM and len(days) == 2:
            own = dashboards.Settings(settings.CUSTOM, (days[0], days[1])).to_dict()
    return view, own


def send_to_dashboard(slot: Any, report: Report) -> None:
    """The *Send to dashboard* button, in ``slot``: the report as shown becomes a chart of a new dashboard or of one that
    exists, which opens for the reader to place it. Nothing is written before they save."""
    state = st.session_state
    key = f"yb:send:{report.id}"
    with slot.popover(tr("Send to dashboard"), icon=":material/dashboard_customize:", type="tertiary",
                      help=tr("Put this chart, as shown, on a dashboard")):
        draft = current()
        found: dict[str, Dashboard] = {}
        kept: dict[str, Entry] = {}
        if draft is not None:
            name = state.get(f"dash:{draft.dashboard.label}:{draft.dashboard.sig}:name", draft.dashboard.name)
            st.markdown(tr("To **{name}**, the dashboard you are editing.", name=kept_dashboards.as_text(name)))
            target = None
        else:
            hidden = set() if editing.enabled() else hidden_reports()
            found = {d.label: d for d in board.dashboard_files()[0]
                     if any(c.report not in hidden for c in d.cells)}
            if (store := board.storage()) is not None and store.keeps_dashboards:
                try:
                    kept = {n: e for n, e in kept_dashboards.options(
                                store.dashboards(person()), person(), hidden, board.workspace().reports, found).items()
                            if may(person(), Action.CHANGE, e)}
                except StoreError as e:
                    st.caption(tr(":material/cloud_off: {why} Your own dashboards are not listed.", why=e))
            target = st.selectbox(tr("Dashboard"), [_NEW, *kept, *found], key=key + ":to",
                                  format_func=lambda o: tr("A new dashboard") if o == _NEW else o)
        title = st.text_input(tr("Title of the chart"), report.title, key=key + ":title")
        if st.button(tr("Add this chart"), icon=":material/add:", type="primary", key=key + ":add"):
            view, own = view_shown(report)
            try:
                if target == _NEW:
                    new()
                elif target in kept:
                    take_kept(store.dashboard(person(), kept[target].id), hidden)
                elif target is not None:
                    take(found[target])
            except (StoreError, editing.EditError, OSError, dashboards.DashboardError) as e:
                st.error(str(e), icon=":material/error:")
                return
            state[INCOMING] = [*state.get(INCOMING, ()), {
                "report": report.id, "title": title.strip() if title.strip() != report.title else None, "view": view,
                "settings": own}]
            # An empty mapping: without one, switch_page raises on the report page's bound `report`
            st.switch_page(DASHBOARD_PAGE, query_params={})
