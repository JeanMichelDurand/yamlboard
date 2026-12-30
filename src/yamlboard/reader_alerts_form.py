"""*Alert me* on the Reports page: a person asks to be told when a number of the report crosses a limit, sees the alerts
they have, and deletes them. The board checks nothing itself: ``yamlboard alert`` does (``reader_alerts_run``)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from yamlboard import board, charts, kept_dashboards, reader_alerts, settings, ui
from yamlboard import query as q
from yamlboard.channels import People
from yamlboard.reader_alerts import PERIODS, REMINDERS, Kept, ReaderAlerts
from yamlboard.schema import Alert, FieldType, Report
from yamlboard.store import Person, StoreError

K = "alert:"
WHEN = {"above": "is above", "below": "is below", "up": "rises by more than (%)", "down": "falls by more than (%)"}
_PERIODS = {None: "The whole report", **{p: p.replace("_", " ").capitalize() for p in PERIODS}}


def _said(text: str, failed: bool = False) -> None:
    st.session_state[K + "said"] = (text, failed)


def _filters(report: Report) -> list[q.Filter]:
    return st.session_state.get(f"{report.id}:filters", settings.view_filters(report))


def _asked(report: Report) -> Alert:
    """What the form says; ``ValueError`` when it is no alert."""
    state = st.session_state
    m, how, limit = settings.measures(report)[state[K + "measure"]], state[K + "when"], state[K + "limit"]
    if limit is None:
        raise ValueError("give the limit")
    when = {how: float(limit)} if how in ("above", "below") else {"change": {"above" if how == "up" else "below": float(limit)}}
    period = state.get(K + "period")
    raw = {"name": "alert", "measure": {"field": m.field, "aggregation": m.aggregation.value}, "when": when,
           "by": state.get(K + "by"), "period": period, "date": state.get(K + "date") if period else None,
           "remind": state.get(K + "remind"), "notify": ["you"]}
    alert = Alert.model_validate({k: v for k, v in raw.items() if v is not None})
    return alert.model_copy(update={"name": (state.get(K + "name") or "").strip() or reader_alerts.described(alert, report)})


def _add(kept: ReaderAlerts, who: Person, report: Report, values: Mapping[str, tuple[Any, ...]] | None) -> None:
    try:
        alert = _asked(report)
        doc = reader_alerts.dump(alert, _filters(report))
        reader_alerts.load(report, doc, values)  # what the report does not allow is said now, not in a log
        board.asked("alert_create", lambda: kept.add(who, report.id, alert.name, doc), report=report.id)
    except ValueError as e:
        _said(f"Not possible: {kept_dashboards.as_text(str(e))}", True)
        return
    except StoreError as e:
        _said(str(e), True)
        return
    st.session_state[K + "name"] = ""
    _said("You will get an email when it happens.")


def _remove(kept: ReaderAlerts, who: Person, a: Kept) -> None:
    try:
        board.asked("alert_delete", lambda: kept.remove(who, a.id), report=a.report)
    except StoreError as e:
        _said(str(e), True)


def show(slot: DeltaGenerator, kept: ReaderAlerts, who: Person, report: Report, values: Mapping[str, tuple[Any, ...]] | None,
         people: People) -> None:
    with slot.popover(ui.icon("notifications", "Alert me"), type="tertiary", help="Alert me"):
        st.markdown("**Alert me by email**")
        try:
            to = people.allowed(who.email or "")
        except ValueError:
            st.caption("This board cannot write to you: " + (
                f"it writes to addresses of {', '.join(people.domains)} only." if who.email else
                "your sign-in vouches for no email address."))
            return
        _form(report)
        st.button("Create the alert", key=K + "add", type="primary", on_click=_add, args=(kept, who, report, values))
        if said := st.session_state.pop(K + "said", None):
            (st.error if said[1] else st.success)(said[0])
        st.caption(f"To {kept_dashboards.as_text(to)}, once when it starts. It is checked with your own rights, as long as you sign in "
                   f"to this board every {people.sign_in_days} days.")
        try:
            mine = kept.mine(who)
        except StoreError as e:
            st.caption(str(e))
            return
        if mine:
            st.markdown("**Your alerts**")
        for a in sorted(mine, key=lambda a: a.report != report.id):  # this report's first
            line = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute")
            stopped = a.unchecked
            of = "" if a.report == report.id or stopped and stopped.kind == reader_alerts.GONE else f" ({a.report})"
            text = kept_dashboards.as_text(a.name + of + (" · now on" if a.told and not stopped else ""))
            line.markdown(text + (f"  \n:orange[{kept_dashboards.as_text(stopped.text())}]" if stopped else ""))
            line.button("Delete", key=f"{K}delete:{a.id}", on_click=_remove, args=(kept, who, a))


def _offered(report: Report, dates: list[str]) -> list[str | None]:
    """The periods that the report's dates can be cut into; None: all of it."""
    params = report.param_map
    types = {report.field_map[n].type for n in dates} | {params[n].type for r in report.ranges for n in (r.start, r.end)}
    if not types:
        return [None]
    return [None, *(p for p in PERIODS if p != "last_hour" or types == {FieldType.TIMESTAMP})]


def _form(report: Report) -> None:
    offered, state = settings.measures(report), st.session_state
    fields = [f.name for f in report.field_map.values() if (f.groupable_rows or f.groupable_columns) and not f.type.temporal]
    dates = [f.name for f in report.field_map.values() if f.type.temporal and f.filterable]
    title = {f.name: f.title for f in report.field_map.values()}
    if state.get(K + "report") != report.id:  # another report has other fields
        for key in ("measure", "by", "date", "when", "period"):
            state.pop(K + key, None)
        state[K + "report"] = report.id
    row = st.container(horizontal=True, vertical_alignment="bottom")
    row.selectbox("When", list(offered), key=K + "measure", format_func=lambda a: charts.measure_label(report, offered[a]),
                  width=220)
    offered_periods = _offered(report, dates)
    how = row.selectbox("Condition", list(WHEN) if len(offered_periods) > 1 else ["above", "below"], key=K + "when", format_func=WHEN.get, width=200)
    row.number_input("Limit", value=None, key=K + "limit", width=120, min_value=0.0 if how in ("up", "down") else None)
    row = st.container(horizontal=True, vertical_alignment="bottom")
    periods = [p for p in offered_periods if p or how not in ("up", "down")]  # a change is from one period to the next
    if state.get(K + "period") not in periods:
        state.pop(K + "period", None)
    period = row.selectbox("Period", periods, key=K + "period", format_func=_PERIODS.get, width=180,
                           help="The last complete one, in UTC.")
    if period and len(dates) > 1:
        row.selectbox("Date", dates, key=K + "date", format_func=title.get, width=160)
    if fields:
        row.selectbox("For each", [None, *fields], key=K + "by", width=180,
                      format_func=lambda f: "All together" if f is None else title[f])
    row.selectbox("Then remind me", list(REMINDERS), key=K + "remind", format_func=REMINDERS.get, width=160)
    st.text_input("Name", key=K + "name", placeholder="Optional: the subject of the email", max_chars=200)
    filters = reader_alerts.filter_texts(report, _filters(report))
    st.caption(kept_dashboards.as_text("With the filters now on the page: " + " · ".join(filters) if filters else
                                       "On all your rows: filter the page first to watch some of them."))
