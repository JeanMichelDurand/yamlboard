"""*History* on a report's page: who changed it, when and why (``history``). Nothing is read before the button is pressed."""

from __future__ import annotations

import logging
import os
from typing import Any

import streamlit as st

from yamlboard import board, editing, embedding, formats, history, times
from yamlboard.i18n import tr, trn
from yamlboard.kept_dashboards import as_text
from yamlboard.names import HISTORY_VAR
from yamlboard.schema import Report

log = logging.getLogger("yamlboard")


def offered() -> bool:
    """Messages and names were written for the team: its own board shows them, another only when told to (``run --history``),
    and never a page in another application's frame."""
    folder = board.reports_dir()
    return (folder is not None and not embedding.framed() and not board.can_import()
            and (editing.enabled() or os.environ.get(HISTORY_VAR) == "1") and history.offered(folder))


def button(slot: Any, report: Report) -> None:
    if slot.button(tr("History"), icon=":material/history:", key="yb:history", type="tertiary",
                   help=tr("Who changed this report, when and why")):
        st.dialog(tr("History of {report}", report=as_text(report.title)), width="large")(_show)(report)


def _show(report: Report) -> None:
    board.recheck(report)
    try:
        with st.spinner(tr("Reading the history…")):
            found = history.of(report.path, report.id)
    except history.HistoryError as e:
        log.warning("the history of %s: %s", report.id, e)
        st.warning(tr("The history cannot be read. The board's log says why."), icon=":material/history_toggle_off:")
        return
    if found.unsaved:
        st.info(tr("The file has changes that are not in the history yet."), icon=":material/edit_note:")
    for change in found.changes:
        with st.container(border=True):
            st.markdown(f"**{as_text(change.what)}**" if change.what else tr("*No message*"))
            if change.why:
                st.markdown(as_text(change.why))
            at = times.wall(change.when.replace(tzinfo=None), report.time_zone)
            st.caption(tr("{who}, {when} {zone}", who=as_text(change.who), when=as_text(formats.of(report).day(at)),
                          zone=as_text(times.place(report.time_zone))))
    if found.partial:
        st.caption(tr("This copy of the folder does not hold older changes."))
    elif found.more:
        st.caption(trn("The last change: older ones are in Git.", "The last {n} changes: older ones are in Git.", len(found.changes)))
    elif not found.changes:
        st.caption(tr("No change to this report is recorded yet."))
    if found.changes:
        st.caption(tr("Changes to the report's own file: not to the snippets it uses, nor to its data."))
