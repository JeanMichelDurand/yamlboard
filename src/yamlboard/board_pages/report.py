"""The Reports page: pick a report, then see it with every control the board gives (``report_view``)."""

from __future__ import annotations

import contextlib
from dataclasses import replace
from typing import Any

import streamlit as st
from streamlit.errors import StreamlitAPIException

from yamlboard import (
    board,
    datasource_form,
    deployed,
    drafts,
    editing,
    history_dialog,
    propose_dialog,
    reader_alerts_form,
    report_editor,
    report_state,
    report_view,
    theme,
    url_state,
)
from yamlboard.board import folder_name, reports_dir, workspace
from yamlboard.i18n import tr, trn
from yamlboard.schema import Report

ws = workspace()
reports = sorted((r for r in ws.reports.values() if r.active),
                 key=lambda r: (bool(r.deprecated), r.folder.lower(), r.title.lower()))

ANOTHER = "yb:another_report"  # the address named a report that is not here: said once
TAGS = "yb:tags"  # the tags picked above the list, in lower case


def _tagged(offered: list[Report]) -> list[Report]:
    """The reports with any of the tags picked above the list, and the one open now; no picker when none has tags."""
    known: dict[str, str] = {}  # as first written, by the tag in lower case
    for tag in (t for r in offered for t in r.tags):
        known.setdefault(tag.casefold(), tag)
    if not known:
        st.session_state.pop(TAGS, None)
        return offered
    if gone := [t for t in st.session_state.get(TAGS, []) if t not in known]:  # a tag whose last report went
        st.session_state[TAGS] = [t for t in st.session_state[TAGS] if t not in gone]
    picked = set(st.multiselect(tr("Tags"), sorted(known), format_func=lambda t: known.get(t, t), key=TAGS,
                                placeholder=tr("All"), **report_view.KEEP))
    now = st.session_state.get("report")
    return [r for r in offered if not picked or r.id == now or picked & {t.casefold() for t in r.tags}]


LABELS = url_state.labels(reports)

# A report named by its id, before the last one this reader opened is.
if (meant := st.query_params.get(url_state.OPEN)) is not None:
    del st.query_params[url_state.OPEN]
    if named := next((r for r in reports if r.id == meant), None):
        st.session_state["report"] = named.id
        st.query_params["report"] = LABELS[named.id]  # what the list writes there, for who copies the address

# Each report as its reader left it, in the board's storage or in this browser: read before anything is drawn.
report_state.start(ws.reports, folder_name())

report_editor.sync_unsaved()
report_editor.after_save(ws.reports)

with st.sidebar:
    st.header(board.title(), anchor=False)
    if ws.errors:
        with st.expander(trn("{n} report not loaded", "{n} reports not loaded", len(ws.errors)), icon=":material/error:"):
            for err in ws.errors.values():
                st.caption(err)
    folder = reports_dir()
    if editing.enabled():
        report_editor.new_button(st.container())
        datasource_form.button(st.container())
    if not reports:
        report_editor.dialog(ws, None)
        datasource_form.show()
        st.info(tr("No report to show.") if deployed.on()
                else tr("No report to show in `{folder}`.", folder=folder) if folder is not None
                else tr("Import a folder of reports to start.") if board.can_import()
                else tr("No folder of reports: start with `yamlboard run FOLDER`."))
        board.import_folder()
        st.stop()
    # Its label is in the page address: a "(deprecated)" in it would break the links to the report.
    by_id = {r.id: r for r in _tagged(reports)}
    asked = st.query_params.get("report")
    if "report" not in st.session_state and asked and asked not in {LABELS[i] for i in by_id} and (
            called := by_id.get(asked) or next((r for r in by_id.values() if url_state.named(r, asked)), None)):
        # An id, as the alerts sent before 1.14 have, or a link made in another language.
        del st.query_params["report"]
        st.query_params[url_state.OPEN] = called.id
        st.rerun()  # the list reads the address as it was when the run began
    if (opens := st.session_state.get("report")) not in by_id and asked not in {LABELS[i] for i in by_id}:
        opens = st.session_state["report"] = next(iter(by_id))
        if asked:
            with contextlib.suppress(StreamlitAPIException):  # the report open until now is gone: the list writes the address
                st.query_params["report"] = LABELS[opens]
                st.session_state[ANOTHER] = True  # the same words for a report this reader may not open and for one that never was
                st.rerun()
    if asked is None:
        with contextlib.suppress(StreamlitAPIException):  # already the list's to write: it does, as its choice changes
            st.query_params["report"] = LABELS[opens]
    # No option is the default: Streamlit leaves a default out of the address, which would open another report once one
    # comes before it in the list.
    rid = st.selectbox(tr("Report"), list(by_id), None, format_func=LABELS.__getitem__, key="report", bind="query-params")
    st.html('<style>.st-key-report button[aria-label="Clear value"] { display: none; }</style>')  # there is always one open
    report: Report = by_id[rid]
    advanced = st.toggle(tr("Advanced mode"), key="advanced",
                         help=tr("Adds the pivot view and the SQL of each result."))
    if board.can_import():
        with st.expander(tr("Import another folder"), icon=":material/folder_open:"):
            board.import_folder()
    report_state.follow(ws.reports, rid, advanced, folder_name())


def _buttons(slot: Any) -> None:
    if editing.enabled():
        report_editor.edit_button(slot, report)
        report_editor.opening_button(slot, report)
    elif propose_dialog.enabled():
        report_editor.propose_button(slot, report)
    if history_dialog.offered():
        history_dialog.button(slot, report)
    if not report.explore or report.view.charted:  # else there is no chart to send
        drafts.send_to_dashboard(slot, report)
    if (people := board.sends_dashboards()) is not None:
        reader_alerts_form.show(slot, board.asked_alerts(board.storage()), board.person(), report, board.reader_values(), people)


st.set_page_config(page_title=f"{report.title} · {theme.current().title}")
if st.session_state.pop(ANOTHER, False):
    st.warning(tr("The report the address names is not here: this is another one."), icon=":material/link_off:")
report_editor.dialog(ws, report)  # before the report, which stops the page where it cannot be shown
datasource_form.show()
with report_state.kept(report):
    report_view.show(report, ws.url(report), ws.reports, advanced,
                     replace(board.SOURCE, drawn=report_state.drawn, forget=report_state.forget), actions=_buttons,
                     linked=not board.can_import())  # an imported folder is this session's: a link opens another one
