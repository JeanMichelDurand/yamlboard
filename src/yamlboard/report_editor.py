"""Edit a report from its own page (``yamlboard run REPORTS --edit``): a dialog of tabs on the report's file, and
*New report*, which leads to the same dialog.

The dialog holds a YAML text. Its forms are drawn from ``base``, and what they change is written over it on every
run (``report_forms``, ``yaml_edit``): the draft. A button, or the YAML tab, makes a new ``base``, and the forms are
drawn again (``turn``, in their keys). Nothing is written before *Save*: ``editing.save``, once the draft loads and
its query runs. The page then opens on the new report (``after_save``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitAPIException

from yamlboard import (
    board,
    charts,
    datasource_form,
    dev_datasources,
    discover,
    drafts,
    editing,
    page_parts,
    propose,
    propose_dialog,
    report_page,
    settings,
    snippets,
    ui,
    unsaved,
    yaml_edit,
)
from yamlboard import query as q
from yamlboard import report_forms as forms
from yamlboard.engine import Workspace, columns_for, error_text, refusal
from yamlboard.i18n import known, mark, tr, trn
from yamlboard.report_forms import CHART, FIELDS, SETTINGS, SQL, TABS, TITLE, YAML
from yamlboard.schema import ChartType, FieldType, Report, ReportError, parse_report, sql_binds
from yamlboard.sources import engine_at

STATE = "yb:edit"  # the dialog: what it edits; absent: it is closed
SAVED = "yb:edit_saved"  # the report just saved, for the page's next run
TEST_ROWS = 50
KINDS = [t.value for t in FieldType]
log = logging.getLogger("yamlboard")


# --- on the page ------------------------------------------------------------------------------------------------------

def edit_button(slot: Any, report: Report) -> None:
    slot.button(tr("Edit"), icon=":material/edit:", key="yb:edit_open", type="tertiary", on_click=_open, args=(report,),
                help=tr("Change this report: its fields, its opening chart, its settings, its SQL"))


def propose_button(slot: Any, report: Report) -> None:
    slot.button(tr("Propose a change"), icon=":material/rate_review:", key="yb:propose_open", type="tertiary", on_click=_open_proposal,
                args=(report,), help=tr("Change this report and send it for review: nothing changes on the board before it is accepted"))


def _open_proposal(report: Report) -> None:
    try:
        text, proposal = propose_dialog.opened(report)
    except propose_dialog.Refused as e:
        st.session_state["settings_msg"] = ("error", tr("No change can be proposed: {why}.", why=e))
        return
    st.session_state[STATE] = _state(report.id, report.path, text, text, None) | {"proposal": proposal}


def _allowed(edit: Mapping[str, Any]) -> bool:
    return propose_dialog.enabled() if edit.get("proposal") else editing.enabled()


def new_button(slot: Any) -> None:
    slot.button(tr("New report"), icon=":material/add:", key="yb:edit_new", width="stretch",
                on_click=lambda: st.session_state.update({STATE: {"draft": False, "id": None}}))


def _page_view(report: Report) -> dict[str, Any]:
    """The ``view`` the page shows. A date step nobody picked, the period's own, is not part of it: the report's stays."""
    state, view = st.session_state, settings.view_of(st.session_state, report)
    grains, own = dict(view.get("grains") or {}), {f: g.value for f, g in report.view.grains.items()}
    for f in list(grains):
        if (auto := state.get(f"{report.id}:grain_default:{f}")) is not None and state.get(f"{report.id}:grain:{f}") == auto:
            grains = {k: v for k, v in grains.items() if k != f} | ({f: own[f]} if f in own else {})
    return {k: v for k, v in view.items() if k != "grains"} | ({"grains": grains} if grains else {})


def opening_button(slot: Any, report: Report) -> None:
    """*Open on this chart*: the chart the page shows becomes the one the report opens on, from the page itself."""
    key, report = "yb:edit_opening", report.own  # what its file has, not the reader's language
    with slot.popover(tr("Open on this chart"), icon=":material/push_pin:", type="tertiary", key=key, on_change="rerun",
                      help=tr("Make the chart shown now the one this report opens on")) as shown:
        if not shown.open:  # reads the file
            return
        view = _page_view(report)
        now = report.model_copy(update={"view": type(report.view).model_validate(view)})
        st.markdown(tr("The report opens on: {view}", view=forms.view_words(report)))
        if now.view == report.view:
            st.caption(tr("The page shows that chart. Change it on the page, then come back here."))
            return
        st.markdown(tr("It will open on: {view}", view=forms.view_words(now)))
        if forms.view_words(now) == forms.view_words(report):
            st.caption(tr("What changes is in the details: a date step, a filter, a colour or an axis."))
        try:
            text, version = editing.read(report.path)
            new = yaml_edit.rewrite(text, forms.with_view(forms.load(text) or {}, view))
            parse_report(new, "report", snippets.shared(editing.root() or Path()))
        except (editing.EditError, yaml_edit.CannotEdit, ReportError, OSError) as e:
            st.error(tr("This report cannot be edited here: {why}", why=e), icon=":material/error:")
            return
        _told_lost(yaml_edit.lost_comments(text, new))
        st.caption(tr("Its groups, measures, filters, colour and axes go with it; not the period nor the parameters."))
        if st.button(tr("Save"), icon=":material/save:", type="primary", key="yb:edit_opening_save"):
            try:
                editing.save(report.path, new, version)
            except (editing.EditError, OSError) as e:
                st.error(tr("Not saved: {why}", why=e), icon=":material/error:")
                return
            _saved(report.id, report.path, report)
            st.session_state.pop(key, None)
            st.rerun()


def _told_lost(lost: list[str]) -> None:
    if lost:
        st.warning(tr("Saving takes these comments out of the file, their lines being written again:")
                   + "\n" + "\n".join(f"- `{c}`" for c in dict.fromkeys(lost)), icon=":material/comments_disabled:")


def _saved(rid: str, path: str, page: Report | None) -> None:
    """The file is written: the page's next run shows the report (``after_save``), read again now."""
    st.session_state[SAVED] = {"id": rid, "file": Path(path).name,
                               "view": report_page.view_signature(page) if page and page.id == rid else None}
    board.read_again()


# --- over a reload ----------------------------------------------------------------------------------------------------

def sync_unsaved() -> None:
    """On the board's pages, before they read their state: what an editor had not saved is there again after a reload.
    Never a proposal: it holds a file of the main branch, which this person may no longer be allowed to read."""
    edit, draft = st.session_state.get(STATE), drafts.current()
    editor = bool(edit and not edit.get("proposal")) or bool(draft and not draft.proposal)
    with st.sidebar:  # out of the page's own flow
        unsaved.sync(editor, {unsaved.DASHBOARD: drafts.put_back, unsaved.REPORT: _put_back})


def _keep_unsaved(what: Mapping[str, Any]) -> None:
    unsaved.keep(unsaved.REPORT, {**what, "root": editing.root()})


def _put_back(kept: Mapping[str, Any]) -> bool:
    state = st.session_state
    if STATE in state or not editing.enabled() or kept["root"] != editing.root():
        return False
    if "typed" in kept:  # a new report not drafted yet
        state.update(kept["typed"])
        state[STATE] = {"draft": False, "id": None}
        return True
    if kept["id"] is not None:
        if not Path(kept["path"]).is_file():
            return False
        state["report"] = kept["id"]
    state[STATE] = _state(kept["id"], kept["path"], kept["base"], kept["saved"], kept["version"]) | {
        "lost": kept["lost"], "matched": kept["matched"]}
    return True


def _open(report: Report) -> None:
    path = str(Path(report.path).resolve())
    try:
        text, version = editing.read(path)
    except (editing.EditError, OSError) as e:
        st.session_state["settings_msg"] = ("error", tr("This report cannot be edited here: {why}", why=e))
        return
    st.session_state[STATE] = _state(report.id, path, text, text, version)


def _state(rid: str | None, path: str, base: str, saved: str, version: str | None) -> dict[str, Any]:
    return {"draft": True, "id": rid, "path": path, "base": base, "saved": saved, "version": version, "turn": 0,
            "lost": [], "test": None, "periods": None, "redraw": False, "saving": False, "leaving": False, "proposal": None,
            "matched": _sql_of(forms.load(base))}  # the SQL whose columns the fields were last seen to be


def after_save(reports: Mapping[str, Report]) -> None:
    """First thing on the page: the report just saved is the one shown. Its controls and its filters stay as they are,
    except on a new opening view; those the report no longer allows go."""
    state, saved = st.session_state, st.session_state.pop(SAVED, None)
    report = reports.get(saved["id"]) if saved else None
    if report is None:
        return
    state["report"] = rid = report.id
    if saved["view"] is not None:
        filters = state.get(f"{rid}:filters")
        state[f"view_sig:{rid}"] = saved["view"]
        report_page.follow_view(report.own)
        if filters is not None:
            state[f"{rid}:filters"] = filters
    for name in ("row", "col", "measures"):  # set again, or the browser keeps showing a field's old label
        if (key := f"{rid}:{name}") in state:
            state[key] = state[key]
    st.toast(tr("Saved in {file}", file=saved["file"]), icon=":material/check_circle:")


def dialog(ws: Workspace, report: Report | None) -> None:
    """The dialog, while it is open: drawn on every run of the page, for one that refreshes must not close it.
    ``report``: the one the page shows."""
    edit = st.session_state.get(STATE)
    if not edit:
        return
    if not _allowed(edit) or (edit["id"] is not None and (report is None or edit["id"] != report.id)):
        del st.session_state[STATE]  # another report was opened
        unsaved.drop(unsaved.REPORT)
        return
    if not edit["draft"]:
        st.dialog(tr("New report"), width="large", dismissible=False)(_guarded)(_start, ws)
        return
    report = report and report.own  # what its file has: the page has it in the reader's language
    title = (tr("Propose a change to {report}", report=report.title) if edit["proposal"] and report else
             tr("Edit {report}", report=report.title) if edit["id"] and report else tr("New report"))
    st.dialog(title, width="large", dismissible=False)(_guarded)(_editor, ws, report if edit["id"] else None)


def _guarded(form: Callable[..., None], *args: Any) -> None:
    """``form``; should it raise, what happened and the way out: the dialog closes by its own buttons only. The dialog
    reruns alone, and runs SQL: once the folder has access rules, the page closes it (``dialog``)."""
    edit = st.session_state[STATE]
    if not _allowed(edit):
        st.rerun(scope="app")
    if edit.get("proposal"):
        board.recheck(args[1])
    try:
        form(*args)
    except Exception as e:
        log.exception("the report editor")
        st.error(tr("This report cannot be edited here: the form met something it does not know ({name}: "
                    "{why}). Its file is as it was. *Close*, then change the file itself.", name=type(e).__name__, why=e), icon=":material/error:")
        if st.button(tr("Close"), key="yb:edit_cancel"):
            _close()


def _again() -> None:
    """Draw the dialog again: alone, or with its page when that is what runs."""
    try:
        st.rerun(scope="fragment")
    except StreamlitAPIException:
        st.rerun()


def _close() -> None:
    del st.session_state[STATE]
    unsaved.drop(unsaved.REPORT)
    st.rerun()


def _failed(e: Exception) -> str:
    return str(e) if isinstance(e, ValueError) else error_text(e)


# --- the editor -------------------------------------------------------------------------------------------------------

def _editor(ws: Workspace, page: Report | None) -> None:
    """``page``: the report as the page shows it, None for a new one."""
    edit = st.session_state[STATE]
    proposal = edit["proposal"]
    shared = propose_dialog.shared() if proposal else snippets.shared(editing.root() or Path())
    if proposal and proposal["sent"]:
        propose_dialog.done(proposal)
        if st.button(tr("Close"), key="yb:edit_cancel"):
            _close()
        return
    base, doc = edit["base"], forms.load(edit["base"])
    drawn = _parsed(base, shared)[0] or forms.without_view(doc, shared)  # what the forms show
    if proposal:
        propose_dialog.about(proposal)
    else:
        st.caption(tr("`{file}` · nothing is written before *Save*.", file=Path(edit['path']).name))
        unsaved.say_back(unsaved.REPORT)
    new, problems = dict(doc or {}), []
    if drawn is not None and doc is not None:
        _title(new, drawn, edit)
    slots = {TITLE: st.container()}
    tabs = dict(zip(TABS, st.tabs([f":material/{i}: {known(t)}" for i, t in zip(
        ("table_rows", "bar_chart", "tune", "terminal", "code"), TABS, strict=True)]), strict=True))
    if drawn is None or doc is None:
        for name in (FIELDS, CHART, SETTINGS, SQL):
            tabs[name].info(tr("The YAML has a mistake: correct it in the YAML tab first."), icon=":material/code:")
    else:
        with tabs[FIELDS]:
            behind = st.container()  # what the SQL has and the table does not
            _fields(new, drawn, edit)
        with tabs[CHART]:
            long = proposal and _long(new)  # not loaded, as below
            _opening(new, doc, not long and forms.without_view(new, shared) or drawn, drawn, edit)
        with tabs[SETTINGS]:
            _settings(new, doc, drawn, edit)
        with tabs[SQL]:
            new["sql"] = _sql(doc, edit)
    # Each tab's mistakes, under what is typed there: above, they would push it down
    slots |= {name: tabs[name].container() for name in (FIELDS, CHART, SETTINGS, SQL)}
    fields_changed = doc is not None and not yaml_edit.same(new.get(forms.fields_key(new)), doc.get(forms.fields_key(doc)))
    draft, unwritten = base, False
    if proposal and _long(new):  # typed in a form
        problems.append(propose_dialog.too_much("x" * (propose.TEXT + 1)))
        unwritten = True
    elif doc is not None:
        try:
            draft = yaml_edit.rewrite(base, new)
        except yaml_edit.CannotEdit as e:
            problems.append(str(e))
            unwritten = True
    lost = [*edit["lost"], *yaml_edit.lost_comments(base, draft)]

    def turn(text: str, forgotten: list[str]) -> None:
        edit.update(base=text, turn=edit["turn"] + 1, lost=forgotten)
        _again()

    def apply(changed: Mapping[str, Any]) -> None:
        """A button's change, over what the forms hold."""
        try:
            text = yaml_edit.rewrite(draft, changed)
        except yaml_edit.CannotEdit as e:
            st.error(str(e), icon=":material/error:")
            return
        turn(text, [*lost, *yaml_edit.lost_comments(draft, text)])

    with tabs[YAML]:
        st.caption(tr("The whole file. What the other tabs do not show is here: colours, tests, alerts, a map…"))
        typed = st.text_area("YAML", value=draft, height=460, key=f"yb:edit:yaml:{edit['turn']}:{hash(draft)}",
                             label_visibility="collapsed")
        slots[YAML] = st.container()
        if typed != draft:  # what is typed here is meant: no comment taken out is told
            if proposal and (why := propose_dialog.too_much(typed)):  # left there, and nowhere else
                problems.append(why)
                unwritten = True
            else:
                turn(typed, lost)

    if proposal and (why := propose_dialog.too_much(draft)):
        report, found = None, [why]
    else:
        report, found = _parsed(draft, shared)
    if proposal:
        found = [said for p in found for said in propose_dialog.problem(p, edit["saved"] + draft)]
    problems += found
    if report is not None:
        problems += _on_board(report, ws, edit)
        if proposal:
            problems += propose_dialog.several(report, draft)
    with tabs[CHART]:
        _chart(new, report, page, apply, any(p.startswith("view") for p in found))
    with tabs[SQL]:
        params = _test(new, found, ws, shared, edit, apply, behind if drawn is not None and doc is not None else None)
    where = {_plain(p): forms.tab_of(p, fields_changed) for p in problems}
    for p, tab in where.items():
        slots[tab].error(p, icon=":material/error:")

    changed = draft != edit["saved"]
    if changed:
        _told_lost(lost)
        if not proposal:
            _keep_unsaved({"id": edit["id"], "path": edit["path"], "base": draft, "saved": edit["saved"], "version": edit["version"],
                           "lost": lost, "matched": edit["matched"]})
    elif not unwritten:
        unsaved.drop(unsaved.REPORT)
    if set(where.values()) - {TITLE}:  # the title's is beside its box, whatever the tab
        named = charts._and([f"**{known(tab)}**" for tab in TABS if tab in where.values()])
        st.error(tr("Not ready to propose: see what to correct in {tabs}.", tabs=named) if proposal else
                 tr("Not ready to save: see what to correct in {tabs}.", tabs=named), icon=":material/error:")
    if proposal:
        propose_dialog.ask_why(proposal)
    said = st.container()
    row = st.container(horizontal=True, vertical_alignment="center")
    # Never disabled, and kept over a redraw: the click that leaves a text box is the one that saves what it holds.
    row.button(tr("Propose") if proposal else tr("Save"), type="primary", key="yb:edit_save",
               icon=":material/rate_review:" if proposal else ":material/save:",
               on_click=lambda: edit.update(saving=True, leaving=False))
    # Asked below, not in a popover of its own: a button that changes under the click that leaves a text box loses it
    row.button(tr("Close"), key="yb:edit_cancel", on_click=lambda: edit.update(leaving=True))
    if edit["leaving"] == "asked" and not (changed or unwritten):
        edit["leaving"] = False  # the change was undone by hand while it was asked
    if edit["leaving"]:
        if not (changed or unwritten):
            _close()
        edit["leaving"] = "asked"
        with said.container(border=True):
            st.markdown(tr("Your change is not proposed.") if proposal else
                        tr("Your changes are not saved. The report stays as its file is.") if edit["id"] else
                        tr("This report is not saved."))
            ask = st.container(horizontal=True)
            if ask.button(tr("Yes, discard them") if edit["id"] and not proposal else tr("Yes, discard it"), type="primary", key="yb:edit_discard"):
                _close()
            ask.button(tr("Keep editing"), key="yb:edit_keep", on_click=lambda: edit.update(leaving=False))
    if not where:
        row.caption(tr("Unsaved changes") if changed else tr("No change yet"))
    if edit["redraw"]:
        edit["redraw"] = False
        _again()
    saving, edit["saving"] = edit["saving"], False
    if saving and not changed:
        said.info(tr("Nothing to propose: nothing was changed.") if proposal else tr("Nothing to save: nothing was changed."),
                  icon=":material/info:")
    elif saving and proposal and report is not None and page is not None and not problems:
        _propose(draft, report, page, ws, params, proposal, said)
    elif saving and report is not None and not problems:
        _save(draft, report, page, ws, params, edit, said)


def _long(new: Mapping[str, Any]) -> bool:
    """What the forms hold is more than a proposal may."""
    return len(repr(new)) > 2 * propose.TEXT


def _parsed(text: str, shared: Mapping[str, snippets.Snippet]) -> tuple[Report | None, list[str]]:
    try:
        return parse_report(text, "report", shared), []
    except ReportError as e:
        return None, forms.problems_of(e)


def _on_board(report: Report, ws: Workspace, edit: Mapping[str, Any]) -> list[str]:
    """What the file alone does not tell: the report would load, and the board not show it."""
    if edit["proposal"]:  # said without what the board knows and this person may not: other reports, datasources
        out = [tr("sql: the report reads a datasource that this board cannot use for it")] if refusal(report, ws.datasources) else []
        if report.id != edit["id"]:
            out.append(tr("id: it cannot be changed in a proposal"))
        return out + ([] if report.title.strip() else ["title: empty"])
    out = [why] if (why := refusal(report, ws.datasources)) else []
    if not report.title.strip():
        out.append("title: empty")
    if report.id != edit["id"] and report.id in ws.files:
        out.append(tr("id: {report} is another report's, in {file}", report=repr(report.id), file=Path(ws.files[report.id]).name))
    return out


def _plain(problem: str) -> str:
    """A mistake in the words of the forms."""
    if forms.tab_of(problem) == TITLE:
        return tr("Give the report a title.")
    if problem.startswith(("view.rows", "view.columns")):
        name = problem.split("'")[1] if "'" in problem else "a field"
        tick = tr("Group by") if problem.startswith("view.rows") else tr("Split by")
        return tr("The opening chart uses `{field}`: keep *{tick}* ticked for it in Fields, or change the opening chart.", field=name,
                  tick=tick)
    if problem.startswith("sql uses undeclared parameters"):
        return problem.replace("sql uses undeclared parameters", tr("The SQL uses parameters the report does not declare"))
    if problem.startswith("parameters never used in sql"):
        return problem.replace("parameters never used in sql", tr("The SQL does not use these parameters"))
    if re.match(r"(ranges|customParametersFormType)\.\d+\.(start|end|paramsId|optionalParamsId): Field required", problem):
        return tr("A period needs both its start and its end: choose the missing one in Periods.")
    if m := re.match(r"ranges: unknown parameter '(.*)'", problem):
        return tr("A period uses `{name}`, which is not the name of a parameter (renamed or removed?): choose another in "
                  "Periods, or delete the period.", name=m[1])
    if re.match(r"(parameters|customParameters)\.\d+\.(name|mapping): Field required", problem):
        return tr("A parameter has no name: type it in Parameters, as in the SQL, without the colon.")
    return problem


def _fields(new: dict[str, Any], report: Report, edit: Mapping[str, Any]) -> None:
    st.caption(tr("One line for each column of the SQL. Tick what readers may do with it. Double-click a label, a type "
               "or a list to change it."))
    before = page_parts.field_edits(page_parts.field_frame(report))
    after = page_parts.field_edits(page_parts.fields_table(report, f"yb:edit:fields:{edit['turn']}"))
    if after != before:
        key = forms.fields_key(new)
        new[key] = forms.with_fields(new[key], before, after, discover.declared_aggregations(new))


def _title(new: dict[str, Any], report: Report, edit: Mapping[str, Any]) -> None:
    left, right = st.columns([2, 3])
    title = left.text_input(tr("Title"), value=report.title, key=f"yb:edit:title:{edit['turn']}").strip()
    about = right.text_area(tr("Description"), value=report.description, height=68, key=f"yb:edit:description:{edit['turn']}",
                            help=tr("The line under the title"))
    if title != report.title:
        new["title"] = title
    if about != report.description:
        new["description"] = about


def _settings(new: dict[str, Any], doc: Mapping[str, Any], report: Report, edit: dict[str, Any]) -> None:
    turn = edit["turn"]
    st.markdown(tr("**Parameters**"), help=tr("The values readers give before the SQL runs, written `:name` in it"))
    before, key = forms.parameter_frame(report), forms.parameters_key(doc)
    after = st.data_editor(before, num_rows="dynamic", hide_index=True, key=f"yb:edit:parameters:{turn}", column_config={
        "name": st.column_config.TextColumn(tr("Name"), help=tr("As in the SQL, without the colon")),
        "label": st.column_config.TextColumn(tr("Label")),
        "type": st.column_config.SelectboxColumn(tr("Type"), options=KINDS, format_func=page_parts.type_words),
        "required": st.column_config.CheckboxColumn(tr("Required")),
        "default": st.column_config.TextColumn(tr("Default"), help=tr("A date: YYYY-MM-DD"))})
    if (now := forms.with_parameters(doc.get(key) or [], before, after)) != list(doc.get(key) or []):
        _set(new, key, now)
        new.update(forms.carried(new, "parameters", forms.renamed_parameters(before, after)))
    st.markdown(tr("**Periods**"), help=tr("Two date parameters readers pick as one period, such as *Last 7 days*. With a "
                                    "field, yamlboard applies the period to it: the SQL does not name the two"))
    names = [n for p in now if isinstance(n := p.get(forms.key_of(p, "name", "mapping")), str)]
    before, table = forms.range_frame(report), edit["periods"]
    if table is None or table["turn"] != turn:
        table = edit["periods"] = {"turn": turn, "drawn": 0, "names": names, "rows": before, "places": list(before.index)}
    # Streamlit forgets what was typed in a table whose choices change: it is drawn with those it had, then once more
    # with the new ones, from its rows as they are now.
    after = st.data_editor(table["rows"], num_rows="dynamic", hide_index=True,
                           key=f"yb:edit:ranges:{turn}:{table['drawn']}", column_config={
        "start": st.column_config.SelectboxColumn(tr("Start"), options=table["names"]),
        "end": st.column_config.SelectboxColumn(tr("End"), options=table["names"]),
        "field": st.column_config.SelectboxColumn(tr("Applied to the field"), options=[
            f.name for f in report.fields if f.type.temporal])})
    after.index = [table["places"][i] if i < len(table["places"]) else -1 - i for i in after.index]  # those in the file
    if not after.equals(before):
        changed = forms.with_ranges(doc, before, after)
        key = forms.key_of(doc, "ranges", "customParametersFormType")
        _set(new, key, changed.get(key) or [])
    if names != table["names"]:
        table.update(drawn=table["drawn"] + 1, names=names, places=list(after.index),
                     rows=after.reset_index(drop=True))
        edit["redraw"] = True


def _set(new: dict[str, Any], key: str, items: list[Any]) -> None:
    if items:
        new[key] = items
    else:
        new.pop(key, None)


_NONE = "\0none"  # a selectbox shows a None option as no choice at all


def _opening(new: dict[str, Any], doc: Mapping[str, Any], fields: Report, report: Report, edit: Mapping[str, Any]) -> None:
    """The chart the report opens on, picked here. ``report``: what the pickers start from; ``fields``: the report with
    what the Fields tab changed, whose fields they offer."""
    st.caption(tr("The chart readers see first."))
    state, was = st.session_state, forms.opening(report)
    key = lambda name: f"yb:edit:opening:{name}:{edit['turn']}"
    # Set on each run, not given as `value`: a picker whose choices change would start over.
    now = {name: state.get(key(name), value) for name, value in was.items()}
    offered = settings.measures(fields)
    names = charts.series_names(fields, offered.values())
    by_name = fields.field_map
    row = st.container(horizontal=True, vertical_alignment="bottom")

    def pick(name: str, label: str, allowed: list[str]) -> None:
        kept = now[name]
        state[key(name)] = kept if kept is not None else _NONE
        options = [_NONE, *allowed, *([kept] if kept not in (None, _NONE, *allowed) else [])]
        picked = row.selectbox(label, options, key=key(name), width=200,
                               format_func=lambda f: tr("None") if f == _NONE else by_name[f].title if f in by_name else f)
        now[name] = None if picked == _NONE else picked

    def keep_split() -> None:
        if len(state[key("measures")]) > 1 and state.get(key("split_alone")):
            state[key("split_first")] = True

    state[key("chart")] = now["chart"]
    now["chart"] = row.selectbox(tr("Chart"), list(ChartType), key=key("chart"), format_func=charts.chart_name, width=200)
    state[key("measures")] = now["measures"]
    now["measures"] = row.multiselect(tr("Measures"), list(dict.fromkeys([*offered, *now["measures"]])), key=key("measures"), placeholder=tr("Pick a measure"), width=300,
                                      on_change=keep_split, format_func=lambda m: names.get(m, m))
    if not now["chart"].cards:  # one number each, over the whole period
        pick("row", tr("Group by"), [f.name for f in fields.fields if f.groupable_rows])
        if not now["chart"].one_dimension:
            pick("column", tr("Split by"), [f.name for f in fields.fields if f.groupable_columns and f.name != now["row"]])
            split = bool(now["row"] and now["column"])
            state[key("split_alone")] = split and len(now["measures"]) == 1
            if split and len(now["measures"]) > 1:
                state[key("split_first")] = now["split_first"]
                now["split_first"] = row.toggle(
                    tr("Split the first measure"), key=key("split_first"),
                    help=tr("The first measure is split, and each other one is a line over it. Off: none is split."))
    if now != was and now["measures"]:
        new.update(forms.with_opening(new, report, was, now, offered))
        for old in ("slice", "options"):
            new.pop(old, None)


def _chart(new: Mapping[str, Any], report: Report | None, page: Report | None,
           apply: Callable[[Mapping[str, Any]], None], broken: bool) -> None:
    if report is not None:
        st.markdown(tr("Opens on: {view}", view=forms.view_words(report)))
    if page is not None:
        view = _page_view(page)
        shown = page.model_copy(update={"view": type(page.view).model_validate(view)})
        st.markdown(tr("The page shows: {view}", view=forms.view_words(shown)))
        if st.button(tr("Open on what the page shows now"), icon=":material/push_pin:",
                     key="yb:edit_view", disabled=report is not None and report.view == shown.view,
                     help=tr("Chart, groups, measures, filters, colour and axes. Not the period nor the parameters.")):
            apply(forms.with_view(new, view))
    if broken and (view := forms.suggested_view(new)) and st.button(
            tr("Suggest an opening chart"), icon=":material/auto_awesome:", key="yb:edit_suggest"):
        apply(forms.with_view(new, view))


def _sql(doc: Mapping[str, Any], edit: Mapping[str, Any]) -> str:
    sql = str(doc.get("sql") or "")
    typed = st.text_area("SQL", value=sql, height=240, key=f"yb:edit:sql:{edit['turn']}",
                         help=tr("`:name` is a parameter. Write `cast(:name as date)`, not `:name::date`."))
    if typed == sql:
        return sql
    if not typed.strip():
        return ""
    return typed.rstrip() + "\n" * (not sql or sql.endswith("\n"))  # blank lines pasted at the end are not the query's


def _test(new: Mapping[str, Any], found: list[str], ws: Workspace, shared: Mapping[str, snippets.Snippet],
          edit: dict[str, Any], apply: Callable[[Mapping[str, Any]], None], behind: Any | None) -> dict[str, Any]:
    """The test run and what it tells of the fields; the parameters' values, for *Save* to run the query too.
    ``behind``: where the Fields tab says that the SQL has other columns, or may."""
    missing, unused = forms.parameter_gaps(found)
    if (missing or unused) and propose_dialog.unsaid() not in found and st.button(tr("Match the parameters to the SQL"), icon=":material/sync_alt:", key="yb:edit_params",
                                         help=tr("Declares those the SQL uses, as text to change in Settings; takes out "
                                              "those it no longer uses, with their period and rules")):
        apply(forms.match_parameters(new, missing, unused))
    if edit["proposal"] and not propose_dialog.runs_sql():
        st.info(tr("The query is not run here: this board's database account may read more than you. It is checked in the review."),
                icon=":material/shield:")
        return {}
    # Tested as they would be matched: a query is tried before the rest is made to follow it.
    report = forms.without_view(forms.match_parameters(new, missing, unused), shared)
    if report is None:
        return {}
    with st.container(horizontal=True, vertical_alignment="bottom"):
        raw = {p.name: page_parts.param_widget(p, report, _page_values(edit["id"])) for p in report.parameters}
        run = st.button(tr("Test the SQL"), icon=":material/play_arrow:", key="yb:edit_run")
    sql = _sql_of(new)
    tested = edit["test"] is not None and edit["test"]["sql"] == new["sql"]
    if behind is not None and sql != edit["matched"] and not tested:
        with behind.container(border=True):
            st.markdown(tr(":material/difference: The SQL changed. Its columns are not read yet, so this table may miss some."))
            run = st.button(tr("Read the columns"), icon=":material/play_arrow:", key="yb:edit_read",
                            help=tr("Runs the query, as *Test the SQL* does in the SQL tab")) or run
    if run:
        try:
            result = _preview(report, ws, raw)
            edit["test"] = {"sql": new["sql"], "result": result}
        except Exception as e:  # noqa: BLE001 — a bad value or any driver's SQL error: shown to the author
            edit["test"] = {"sql": new["sql"], "error": _failed(e)}
        if behind is not None:
            _again()  # the notice says what was found
    test = edit["test"]
    if test is None or test["sql"] != new["sql"]:
        return raw
    if "error" in test:
        if not (edit["proposal"] and test["error"] in propose_dialog.several(report, "")):  # said below already
            st.error(test["error"], icon=":material/error:")
        if behind is not None and sql != edit["matched"]:
            behind.warning(tr("The SQL changed and does not run: see the SQL tab. This table may miss some of its columns."),
                           icon=":material/difference:")
        return raw
    result: pd.DataFrame = test["result"]
    added, gone = forms.field_gaps(report, [str(c) for c in result.columns])
    if added or gone:
        said = [tr("new columns: {names}", names=", ".join(f"`{c}`" for c in added))] * bool(added) + [
            tr("fields with no column left: {names}", names=", ".join(f"`{c}`" for c in gone))] * bool(gone)
        differ = tr("The SQL and the fields differ: {what}", what="; ".join(said))
        for where, key in ((st.container(), "yb:edit_columns"), *(((behind, "yb:edit_columns_here"),) if behind is not None else ())):
            where.warning(differ, icon=":material/difference:")
            if where.button(tr("Match the fields to the SQL"), icon=":material/sync_alt:", key=key):
                edit["matched"] = sql
                apply(forms.match_fields(new, result, added, gone))
    else:
        edit["matched"] = sql
    st.caption(tr("The first {n} rows", n=len(result)) if len(result) == TEST_ROWS else trn("{n} row", "{n} rows", len(result)))
    st.html(ui.NO_CSV_BUTTON)
    st.dataframe(result, hide_index=True, height=220)
    return raw


def _sql_of(doc: Mapping[str, Any] | None) -> str:
    return str((doc or {}).get("sql") or "").strip()


def _page_values(rid: str | None) -> dict[str, Any]:
    prefix = f"{rid}:param:"
    return {k.removeprefix(prefix): v for k, v in st.session_state.items() if str(k).startswith(prefix)} if rid else {}


def _placed(report: Report, ws: Workspace, raw: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
    if why := refusal(report, ws.datasources):
        raise ValueError(why)
    if several := propose_dialog.several(report, ""):  # run, it would do what the others write
        raise ValueError(several[0])
    params = q.coerce_parameters(report, {k: v for k, v in raw.items() if k in report.param_map})
    return engine_at(q.place(report, ws.url(report), params)), params


def _preview(report: Report, ws: Workspace, raw: Mapping[str, Any]) -> pd.DataFrame:
    engine, params = _placed(report, ws, raw)
    return discover.preview(engine, report.sql, params, TEST_ROWS)


def _runs(report: Report, ws: Workspace, raw: Mapping[str, Any], said: Any) -> str | None:
    """Why the report's query does not run; None: it does."""
    try:
        with said, st.spinner(tr("Running the query…")):
            engine, params = _placed(report, ws, raw)
            columns_for(engine, report, params)
    except Exception as e:  # noqa: BLE001 — as in `_test`
        return _failed(e)
    return None


def _propose(draft: str, report: Report, page: Report, ws: Workspace, raw: Mapping[str, Any], proposal: dict[str, Any], said: Any) -> None:
    if propose_dialog.runs_sql() and forms.runs_differently(page, report) and (why := _runs(report, ws, raw, said)):
        said.error(tr("Not proposed, the query does not run. **SQL**: {why}", why=why), icon=":material/error:")
        return
    try:
        with said, st.spinner(tr("Sending your proposal…")):
            propose_dialog.send(draft, report, page, proposal)
    except propose_dialog.Refused as e:
        said.error(tr("Not proposed: {why}. What you typed is still here.", why=e), icon=":material/error:")
        return
    _again()


def _save(draft: str, report: Report, page: Report | None, ws: Workspace, raw: Mapping[str, Any], edit: dict[str, Any],
          said: Any) -> None:
    if forms.runs_differently(page, report) and (why := _runs(report, ws, raw, said)):
        said.error(tr("Not saved, the query does not run. **SQL**: {why}", why=why), icon=":material/error:")
        return
    try:
        editing.save(edit["path"], draft, edit["version"])
    except editing.Changed as e:
        said.error(tr("Not saved: {why}. Copy your text from the YAML tab, *Close*, then edit it again.", why=e),
                   icon=":material/error:")
        return
    except (editing.EditError, OSError) as e:
        said.error(tr("Not saved: {why}", why=e), icon=":material/error:")
        return
    _saved(report.id, edit["path"], page)
    _close()


# --- a new report -----------------------------------------------------------------------------------------------------

@st.cache_data(ttl=60, max_entries=16, show_spinner=False)
def _tables(url: str) -> pd.DataFrame:
    from yamlboard.engine import engine_for
    return discover.tables(engine_for(url))


def _start(ws: Workspace) -> None:
    """What the report reads: a table or a query. Its first rows then give a draft, opened in the editor."""
    from yamlboard.engine import engine_for
    sources = {k: v for k, v in ws.datasources.items() if isinstance(v, str)}
    if all(url == dev_datasources.MEMORY for url in sources.values()):  # none, or the empty one of a folder without a file
        st.info(tr("The folder has no database yet: add one, or write a query that reads a file."), icon=":material/link_off:")
        if st.button(tr("Add a datasource"), icon=":material/database:", type="primary" if not sources else "secondary", key="yb:edit_add_datasource"):
            datasource_form.start()
            _close()
    if not sources:
        if st.button(tr("Close"), key="yb:edit_cancel"):
            _close()
        return
    unsaved.say_back(unsaved.REPORT)
    title = st.text_input(tr("Title"), key="yb:edit_title", placeholder=tr("Sales by region"))
    row = st.container(horizontal=True, vertical_alignment="bottom")
    name = row.selectbox(tr("Datasource"), list(sources), key="yb:edit_datasource", width=240)
    kind = row.segmented_control(tr("From"), [mark("A table"), mark("A query")], default="A table", key="yb:edit_from", format_func=known)
    sql, raw, types = "", {}, {}
    try:
        if kind == "A query":
            sql = st.text_area("SQL", height=200, key="yb:edit_query",
                               placeholder="SELECT order_date, region, amount FROM sales.orders")
            raw, types = _binds(sql)
        else:
            with st.spinner(tr("Reading the tables…")):
                tables = _tables(sources[name])
            places = list(tables[["schema", "table"]].itertuples(index=False, name=None))
            picked = st.selectbox(tr("Table"), places, index=None, format_func=lambda t: f"{t[0]}.{t[1]}" if t[0] else t[1],
                                  placeholder=tr("Type to search"), key=f"yb:edit_table:{name}")
            if picked:
                sql = discover.select_all(engine_for(sources[name]), *picked)
    except Exception as e:  # noqa: BLE001 — a database that does not answer
        st.error(_failed(e), icon=":material/error:")
    typed = {k: st.session_state[k] for k in ("yb:edit_title", "yb:edit_from", "yb:edit_query", "yb:edit_datasource")
             if st.session_state.get(k)}
    if typed.get("yb:edit_title") or typed.get("yb:edit_query"):
        _keep_unsaved({"typed": typed})
    said, row = st.container(), st.container(horizontal=True)
    if row.button(tr("Continue"), type="primary", key="yb:edit_continue"):
        if not (title.strip() and sql.strip()):
            said.info(tr("Give the report a title, and choose a table or write a query."), icon=":material/info:")
            return
        try:
            params = {n: q.coerce(types[n], raw[n]) for n in raw}
            result = discover.preview(engine_for(sources[name]), sql, params)
        except Exception as e:  # noqa: BLE001 — as in `_test`
            said.error(_failed(e), icon=":material/error:")
        else:
            rid, file = forms.new_file(editing.root() or Path(), title, set(ws.files))
            text = discover.to_yaml(discover.draft_report(sql, result, title.strip(), types, name, rid))
            st.session_state[STATE] = _state(None, file, text, "", None)
            st.rerun()
    if row.button(tr("Close"), key="yb:edit_cancel"):
        _close()


def _binds(sql: str) -> tuple[dict[str, str], dict[str, FieldType]]:
    """A value and a type for each parameter of a new query."""
    raw, types = {}, {}
    for name in sorted(sql_binds(sql)):
        row = st.container(horizontal=True)
        types[name] = FieldType(row.selectbox(tr(":{name} type", name=name), KINDS, format_func=page_parts.type_words, key=f"yb:edit_bind_type:{name}"))
        raw[name] = row.text_input(tr(":{name} value", name=name), key=f"yb:edit_bind:{name}",
                                   placeholder="YYYY-MM-DD" if types[name].temporal else None)
    return raw, types
