"""*Send* on the Dashboards page: ask for the dashboard on screen to be sent by email, or its link posted to Slack or Teams,
see what one sends and receives, and stop it. The board sends nothing itself: ``yamlboard send`` does (``send_cmd``)."""

from __future__ import annotations

import re

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from yamlboard import board, kept_dashboards, mailings, times, ui
from yamlboard.channels import People
from yamlboard.i18n import known, mark, tr, trn
from yamlboard.mailings import DAYS, Every, Mailing, Mailings, When
from yamlboard.store import Person, StoreError

K = "dashboard:mail:"  # the form's keys in the session
_EVERY = {Every.ONCE: mark("Once, soon"), Every.DAY: mark("Every day"), Every.WEEKDAY: mark("Monday to Friday"),
          Every.WEEK: mark("Every week"), Every.MONTH: mark("Every month")}


def _said(text: str, failed: bool = False) -> None:
    st.session_state[K + "said"] = (text, failed)


def _ask(kept: Mailings, who: Person, dashboard: str, name: str, shared: bool, allowed: People | None, mine: bool) -> None:
    """``mine``: to themselves only, no address was asked."""
    state = st.session_state
    to = [who.email or ""] if mine else [t for t in re.split(r"[\s,;]+", state.get(K + "to") or "") if t]
    chats = [] if mine else [mailings.CHANNEL + c for c in state.get(K + "channels") or []]
    refused = []
    for t in to:
        try:
            allowed.allowed(t)
        except ValueError:
            refused.append(t)
    every = state[K + "every"]
    try:
        if refused:
            _said(tr("Not possible for {addresses}: this board writes to addresses of {domains} only.",
                     addresses=kept_dashboards.as_text(", ".join(refused[:3])), domains=", ".join(allowed.domains)), True)
            return
        to += chats
        if why := mailings.may_send(who, to, shared):
            _said(why, True)
            return
        day = state.get(K + "weekday", 0) if every is Every.WEEK else state.get(K + "day", 1) if every is Every.MONTH else 0
        when = When(every, 0 if every is Every.ONCE else state.get(K + "hour", 0), day, None if every is Every.ONCE else board.zone())
        asked = board.asked("mailing_create", lambda: kept.ask(who, dashboard, name, to, when), dashboard=name,
                            dashboard_id=None if dashboard.startswith(mailings.FILE) else dashboard)
    except StoreError as e:
        _said(str(e), True)
        return
    leaves = times.wall(asked.due, asked.when.zone)
    _said(tr("It leaves with the next sending.") if asked.when.every is Every.ONCE else
          tr("The first one leaves on {day}, at {time} {zone} or soon after.", day=f"{leaves:%Y-%m-%d}", time=f"{leaves:%H:%M}",
             zone=times.place(asked.when.zone)))


def _stop(kept: Mailings, who: Person, m: Mailing) -> None:
    try:
        board.asked("mailing_delete", lambda: kept.stop(who, m.id), dashboard=m.name,
                    dashboard_id=None if m.file else m.dashboard,
                    own=(m.owner.issuer, m.owner.subject) == (who.issuer, who.subject))
    except StoreError as e:
        _said(str(e), True)
        return
    _said(tr("Stopped."))


def _to(m: Mailing) -> str:
    chats = [t.removeprefix(mailings.CHANNEL) for t in m.to if t.startswith(mailings.CHANNEL)]
    n = len(m.to) - len(chats)
    names, people = ", ".join(chats), trn("{n} person", "{n} people", n) if n else ""
    return tr("to {whom}", whom=tr("{names} and {last}", names=people, last=names) if names and people else names or people)


def show(tools: DeltaGenerator, kept: Mailings, who: Person, dashboard: str, name: str, shared: bool,
         allowed: People | None, posts: tuple[str, ...] = ()) -> None:
    """The button and its form. ``dashboard``: as ``Mailing.dashboard``; ``shared``: everyone may open it. ``allowed``: who
    may be written to, None for nobody; ``posts``: the channels it may be posted to."""
    others = mailings.may_send(who, ["someone else"], shared) is None
    by_email = allowed is not None and bool(who.email)
    if not by_email and not (others and posts):
        return
    with tools.popover(ui.icon("mail", tr("Send this dashboard")), type="tertiary", help=tr("Send this dashboard")):
        st.markdown(tr("**Send this dashboard**"))
        if others:
            if by_email:
                st.session_state.setdefault(K + "to", who.email)
                st.text_area(tr("To"), key=K + "to", height=68, help=tr("Addresses, with a comma or a new line between them."))
                st.caption(tr("Each person receives the charts and the rows that their own rights let them see. Someone"
                              " who has not signed in to this board in the last {days} days receives nothing.", days=allowed.sign_in_days))
            if posts:
                st.multiselect(tr("Channels"), posts, key=K + "channels", placeholder=tr("None"))
                st.caption(tr("A channel gets the dashboard's name and its link, without figures: whoever opens it sees their own."))
        else:
            st.caption(tr("To you, {email}.", email=kept_dashboards.as_text(who.email)) + " " + (
                tr("Share the dashboard to send it to others.") if not shared and who.profile in mailings.SHARERS else
                tr("Only an editor or an admin sends to others.")))
        row = st.container(horizontal=True, vertical_alignment="bottom")
        every = row.selectbox(tr("When"), list(Every), key=K + "every", format_func=lambda e: known(_EVERY[e]), width=180)
        if every is Every.WEEK:
            row.selectbox(tr("Day"), range(7), key=K + "weekday", format_func=lambda d: known(DAYS[d]), width=140)
        if every is Every.MONTH:
            row.number_input(tr("Day of the month"), 1, 28, key=K + "day", width=140)
        if every is not Every.ONCE:
            row.selectbox(tr("Hour ({zone})", zone=times.place(board.zone())), range(24), 7, key=K + "hour", format_func=lambda h: f"{h:02d}:00", width=120)
        st.caption(tr("It is sent as it is saved, without the filters changed on this page. In an email, figures come as tables."))
        st.button(tr("Send") if every is Every.ONCE else tr("Schedule"), key=K + "ask", type="primary", on_click=_ask,
                  args=(kept, who, dashboard, name, shared, allowed, not others))
        if said := st.session_state.pop(K + "said", None):
            (st.error if said[1] else st.success)(said[0])
        try:
            mine, received = kept.sent_by(who), kept.sent_to(who)
        except StoreError as e:
            st.caption(str(e))
            return
        for title, found in ((tr("What you send"), mine), (tr("What others send you"), received)):
            if found:
                st.markdown(f"**{title}**")
            for m in found:
                line = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute")
                by = tr("by {owner}", owner=m.owner.shown) if found is received else _to(m)
                line.markdown(kept_dashboards.as_text(f"{m.name}: {m.when.text()}, {by}"))
                line.button(tr("Stop"), key=f"{K}stop:{m.id}", on_click=_stop, args=(kept, who, m))
