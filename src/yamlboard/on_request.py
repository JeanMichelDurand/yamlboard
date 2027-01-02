"""A report that runs when its reader asks (``run: on_request``, docs/design/search-and-request.md): who has asked, for what, and what the
report's page shows before.

A request is for the parameters, the period and the filters as they are: after a change of one, *Run* is back. It is the session's: in no address,
saved view or file, so a link never starts a query. Its clock is held: a period that ends now would else be another one each minute, and each
click another slow query.
"""

from __future__ import annotations

import functools
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple

import streamlit as st

from yamlboard import query as q
from yamlboard import times, ui
from yamlboard.i18n import tr
from yamlboard.plain_text import as_text
from yamlboard.schema import Report


class NotRun(Exception):
    """What is asked for is not there, and its reader has not asked for the report to run. ``had``: this request had it already, and its result is gone.
    ``lost``: it was shown, and is no longer kept; else the query had failed."""

    def __init__(self, had: bool = False, lost: bool = False) -> None:
        super().__init__()
        self.had, self.lost = had, lost


TOO_LARGE = "too_large"  # in a result's ``attrs``: the store has no room for it


@dataclass(frozen=True)
class Ask:
    """How a statement of such a report is asked (``board.fetch``): for which request, and what that one has."""

    place: str  # on the reader's pages: the report's, or a dashboard's chart
    request: str  # its own name
    found: dict[str, str]  # the results it was shown, by what was asked; "" when it failed
    columns: dict[str, dict[str, str]]  # the types of the report's columns
    only: bool = False  # ``NotRun`` rather than a statement


class Kept(NamedTuple):
    """What a page needs of a board that keeps the results of such a report."""

    newer: Callable[[Any], bool]  # whether there is newer data than a result's
    cancel: Callable[[str], None]  # what this session waits for in a place, ``Ask.place``


@dataclass
class _Shown:
    """What a session has in one place. It stays as it is, whatever comes in the database, until *Run* or another choice."""

    at: datetime  # its clock
    asked: bool  # *Run* was pressed; else it is what others have run
    choices: str | None = None  # what it is for
    found: dict[str, str] = field(default_factory=dict)  # as in ``Ask``
    columns: dict[str, dict[str, str]] = field(default_factory=dict)
    name: str = field(default_factory=lambda: uuid.uuid4().hex)

    def ask(self, place: str, only: bool) -> Ask:
        return Ask(place, self.name, self.found, self.columns, only)


# --- a place, on any page -----------------------------------------------------------------------------------------------------

def press(*names: str) -> None:
    """*Run* was pressed, for one place or several. An ``on_click``."""
    for name in names:
        st.session_state[f"{name}:run"] = True


def begin(name: str, report: Report, url: Any, stands_at: Callable[[Any, int | None], datetime | None] | None) -> _Shown:
    """What the place ``name`` shows of ``report``, first on each run of its page. Nothing yet: with the clock that all the board's readers have
    for this data (``stands_at``), so that what one has run is found by the others."""
    key = f"{name}:asked"
    pressed, shown = st.session_state.pop(f"{name}:run", False), st.session_state.get(key)
    if pressed or not shown or not (shown.asked or shown.found):
        at = stands_at(url, report.cache) if stands_at else None
        shown = st.session_state[key] = _Shown(at or times.now(), pressed)
    return shown


def forget() -> None:
    """All that this session has asked for and was shown: another person signed in."""
    for key in [k for k in st.session_state if str(k).endswith((":asked", ":run", ":goes_on"))]:
        del st.session_state[key]


def tell_too_large(df: Any, where: Any) -> bool:
    """Beside a result that will not be there at the next click."""
    if large := bool(df.attrs.get(TOO_LARGE)):
        where.caption(tr("This result is too large to keep: it goes at the next click."))
    return large


def _tell(name: str, lost: bool, asked: bool) -> None:
    """Why the button is there, when it is not the first time. After *Cancel*, once."""
    if lost:
        st.caption(tr("What you ran is no longer kept.") if asked else tr("What was shown is no longer kept."))
    if st.session_state.pop(f"{name}:goes_on", False):
        st.caption(tr("This database cannot be told to stop: the query before goes on to its end, or to its time limit."))


# --- the report's page --------------------------------------------------------------------------------------------------------


class Page:
    """One run of the page of a report that runs on request."""

    def __init__(self, source: Any, rid: str, ttl: int | None, choices: object, stops: bool) -> None:
        """``choices``: all that a request is for. Once it is another one, the page starts again as not asked. ``stops``: whether the database can be
        told to stop a query."""
        self.source, self.rid, self.ttl, self.drawn, self.whole, self.stops = source, rid, ttl, 0, True, stops
        self.state: _Shown = st.session_state[f"{rid}:asked"]
        if self.state.choices not in (None, repr(choices)):
            del st.session_state[f"{rid}:asked"]
            st.rerun()
        self.state.choices = repr(choices)
        self.above: Any = None  # where newer data is told
        self.lost = False  # something that was shown is no longer kept

    def clock(self) -> AbstractContextManager[None]:
        """Around the detail, which runs again alone."""
        return times.holding(self.state.at)

    def fetch(self, place: q.Place, sql: str, binds: dict[str, Any]) -> Any:
        df = self._read(functools.partial(self.source.fetch, place, sql, binds, ttl=self.ttl))
        if self.above and self.whole and self.source.kept and self.source.kept.newer(df):
            with self.above.container(horizontal=True, vertical_alignment="center"):
                st.caption(tr("Newer data is there: this is what was run before."))
                self._run_button()
            self.above = None
        if (where := st if not self.whole else self.above) and tell_too_large(df, where):
            self.above = None
        return df

    def columns(self, place: q.Place, definition: str, params: dict[str, Any]) -> dict[str, str]:
        return self._read(functools.partial(self.source.resolved_columns, place, definition, params))

    def _read(self, read: Callable[..., Any]) -> Any:
        if not self.source.kept:
            return self._run(read)
        try:
            return read(ask=self.state.ask(self.rid, only=True))
        except NotRun as e:
            self.lost = self.lost or e.lost
            if e.had:
                raise
            return self._run(functools.partial(read, ask=self.state.ask(self.rid, only=False)))

    def _run(self, read: Callable[[], Any]) -> Any:
        if not self.state.asked:
            raise NotRun
        with self._waiting():
            return read()

    @contextmanager
    def _waiting(self) -> Iterator[None]:
        """The seconds that pass, and *Cancel*: a click on it runs the page again beside this run, which then ends."""
        slot = st.empty()
        self.drawn += 1
        with slot.container(horizontal=True, vertical_alignment="center"):
            if self.whole and self.source.kept:  # a part of the page that reruns alone is waited for
                st.button(tr("Cancel"), icon=":material/stop_circle:", key=f"{self.rid}:cancel:{self.drawn}", on_click=self._cancel)
            with st.spinner(tr("Running the report…"), show_time=True):
                yield
        slot.empty()

    def _cancel(self) -> None:
        if st.session_state.pop(f"{self.rid}:asked", None) and not self.stops:
            st.session_state[f"{self.rid}:goes_on"] = True
        self.source.kept.cancel(self.rid)

    def _run_button(self) -> None:
        self.drawn += 1
        st.button(tr("Run"), icon=":material/play_arrow:", type="primary", key=f"{self.rid}:run_it:{self.drawn}", on_click=press, args=(self.rid,))

    def prompt(self) -> None:
        """In place of what is not there."""
        with st.container(border=True):
            _tell(self.rid, self.lost, self.state.asked)
            st.markdown(tr("This report runs when you ask for it."))
            self._run_button()

    @contextmanager
    def shown(self) -> Iterator[None]:
        """What is not there, said once: the views under it wait as well."""
        try:
            yield
        except NotRun:
            self.prompt()
            st.stop()


# --- a dashboard's chart ------------------------------------------------------------------------------------------------------


class Chart:
    """One run of the page, for one of its charts. Its statements are asked in threads: nothing is drawn there."""

    def __init__(self, name: str, state: _Shown, cancel: Callable[[str], None]) -> None:
        self.name, self.state, self._cancel = name, state, cancel

    def choose(self, choices: object) -> None:
        """What the chart is for, its grouping apart. Another one than before: it is not asked any more."""
        if self.state.choices not in (None, repr(choices)):
            self.state.asked, self.state.found, self.state.columns = False, {}, {}
        self.state.choices = repr(choices)

    def ask(self, only: bool) -> Ask:
        return self.state.ask(self.name, only)

    def prompt(self, lost: bool = False) -> None:
        _tell(self.name, lost, self.state.asked)
        st.caption(tr("This report runs when you ask for it."))
        st.button(tr("Run"), icon=":material/play_arrow:", key=f"{self.name}:run_it", on_click=press, args=(self.name,))

    def again(self) -> None:
        """Beside a chart whose data is not the last."""
        st.button(ui.icon("play_arrow", tr("Run")), key=f"{self.name}:run_it", type="tertiary", on_click=press, args=(self.name,),
                  help=tr("Newer data is there: this is what was run before."))

    @contextmanager
    def waiting(self, stops: bool) -> Iterator[None]:
        """``stops``: as ``Page``'s."""
        row = st.container(horizontal=True, vertical_alignment="center")
        st.empty()  # in place of the button that was under it, which would stay there, grey
        with row:
            st.button(tr("Cancel"), icon=":material/stop_circle:", key=f"{self.name}:cancel", on_click=self._left, args=(stops,))
            with st.spinner(tr("Running the report…"), show_time=True):
                yield

    def _left(self, stops: bool) -> None:
        if st.session_state.pop(f"{self.name}:asked", None) and not stops:
            st.session_state[f"{self.name}:goes_on"] = True
        self._cancel(self.name)


# --- a filter's values --------------------------------------------------------------------------------------------------------


def typed(of: Any, key: str, held: list[Any]) -> list[Any] | None:
    """A filter's values, written by the reader: a list of them would run the report. None: one is not of the field's type."""
    if of.type.value == "boolean":
        return st.multiselect(tr("Values"), [True, False], default=held or None, placeholder=tr("Choose"), key=f"{key}:values")
    found = st.multiselect(tr("Values"), held, default=held or None, format_func=lambda v: tr("(empty)") if v is None else str(v), accept_new_options=True,
                           placeholder=tr("Type a value, then Enter"), key=f"{key}:values")
    out = []
    for v in found:
        try:
            out.append(q.coerce(of.type, v) if isinstance(v, str) else v)
        except (TypeError, ValueError):
            v = as_text(v)
            st.caption({"integer": tr("{value} is not a whole number.", value=v), "number": tr("{value} is not a number.", value=v),
                        "date": tr("{value} is not a day, as 2026-12-31.", value=v)}.get(of.type.value, tr("{value} is not a time, as 2026-12-31T14:30:00Z.", value=v)))
            return None
    return out
