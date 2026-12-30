"""*Send by email* on the Dashboards page: ask for the dashboard on screen to be sent, see what one sends and receives, and
stop it. The board sends nothing itself: ``yamlboard send`` does (``send_cmd``)."""

from __future__ import annotations

import re

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from yamlboard import kept_dashboards, mailings
from yamlboard.channels import People
from yamlboard.mailings import DAYS, Every, Mailing, Mailings, When
from yamlboard.store import Person, StoreError

K = "dashboard:mail:"
_EVERY = {Every.ONCE: "Once, soon", Every.DAY: "Every day", Every.WEEKDAY: "Monday to Friday", Every.WEEK: "Every week",
          Every.MONTH: "Every month"}


def _said(text: str, failed: bool = False) -> None:
    st.session_state[K + "said"] = (text, failed)


def _ask(kept: Mailings, who: Person, dashboard: str, name: str, shared: bool, allowed: People) -> None:
    state = st.session_state
    to = [t for t in re.split(r"[\s,;]+", state.get(K + "to") or "") if t] if K + "to" in state else [who.email or ""]
    refused = []
    for t in to:
        try:
            allowed.allowed(t)
        except ValueError:
            refused.append(t)
    every = state[K + "every"]
    try:
        if refused:
            _said(f"Not possible for {kept_dashboards.as_text(', '.join(refused[:3]))}: this board writes to addresses of "
                  f"{', '.join(allowed.domains)} only.", True)
            return
        if why := mailings.may_send(who, to, shared):
            _said(why, True)
            return
        day = state.get(K + "weekday", 0) if every is Every.WEEK else state.get(K + "day", 1) if every is Every.MONTH else 0
        when = When(every, 0 if every is Every.ONCE else state.get(K + "hour", 0), day)
        asked = kept.ask(who, dashboard, name, to, when)
    except StoreError as e:
        _said(str(e), True)
        return
    _said("It leaves with the next sending." if asked.when.every is Every.ONCE else
          f"The first one leaves on {asked.due:%Y-%m-%d}, at {asked.due:%H:%M} UTC or soon after.")


def _stop(kept: Mailings, who: Person, m: Mailing) -> None:
    try:
        kept.stop(who, m.id)
    except StoreError as e:
        _said(str(e), True)
        return
    _said("Stopped.")


def show(tools: DeltaGenerator, kept: Mailings, who: Person, dashboard: str, name: str, shared: bool,
         allowed: People) -> None:
    """The button and its form. ``dashboard``: as ``Mailing.dashboard``; ``shared``: everyone may open it."""
    with tools.popover(":material/mail:", type="tertiary", help="Send by email"):
        st.markdown("**Send by email**")
        if not who.email:
            st.caption("Your sign-in vouches for no email address: nothing can be sent for you.")
            return
        if mailings.may_send(who, [who.email, "someone else"], shared) is None:
            st.session_state.setdefault(K + "to", who.email)
            st.text_area("To", key=K + "to", height=68, help="Addresses, with a comma or a new line between them.")
            st.caption("Each person receives the charts and the rows that their own rights let them see. Someone who has not signed "
                       f"in to this board for {mailings.SIGN_IN_AGE.days} days receives nothing.")
        else:
            st.session_state.pop(K + "to", None)
            st.caption(f"To you, {kept_dashboards.as_text(who.email)}. " + (
                "Share the dashboard to send it to others." if not shared and who.profile in mailings.SHARERS else
                "Only an editor or an admin sends to others."))
        row = st.container(horizontal=True, vertical_alignment="bottom")
        every = row.selectbox("When", list(Every), key=K + "every", format_func=_EVERY.get, width=180)
        if every is Every.WEEK:
            row.selectbox("Day", range(7), key=K + "weekday", format_func=DAYS.__getitem__, width=140)
        if every is Every.MONTH:
            row.number_input("Day of the month", 1, 28, key=K + "day", width=140)
        if every is not Every.ONCE:
            row.selectbox("Hour (UTC)", range(24), 7, key=K + "hour", format_func=lambda h: f"{h:02d}:00", width=120)
        st.caption("It is sent as it is saved, without the filters changed on this page. Figures come as tables.")
        st.button("Send" if every is Every.ONCE else "Schedule", key=K + "ask", type="primary", on_click=_ask,
                  args=(kept, who, dashboard, name, shared, allowed))
        if said := st.session_state.pop(K + "said", None):
            (st.error if said[1] else st.success)(said[0])
        try:
            mine, received = kept.sent_by(who), kept.sent_to(who)
        except StoreError as e:
            st.caption(str(e))
            return
        for title, found in (("What you send", mine), ("What others send you", received)):
            if found:
                st.markdown(f"**{title}**")
            for m in found:
                line = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute")
                by = f", by {m.owner.shown}" if found is received else f", to {len(m.to)} {'people' if len(m.to) > 1 else 'person'}"
                line.markdown(kept_dashboards.as_text(f"{m.name}: {m.when.text()}{by}"))
                line.button("Stop", key=f"{K}stop:{m.id}", on_click=_stop, args=(kept, who, m))
