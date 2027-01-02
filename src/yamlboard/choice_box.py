"""The box where a reader searches a long list and ticks values from it: a filter's, a parameter's (``choices.py`` is its SQL).

What is typed is sent after a pause by ``st.text_input(live=…)``, from Streamlit 1.64 on; no other widget sends it, and before 1.64, so
in lite, the box searches on Enter and says so (tried on 1.61, 1.64 and 1.69, 2027-01-02). The search reruns alone, as a fragment; a tick
reruns the page, which then knows what is chosen. Each choice is a checkbox that keeps its place: the keyboard stays on it.
"""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Any

import pandas as pd
import streamlit as st

from yamlboard import choices, logs
from yamlboard import query as q
from yamlboard.i18n import known, mark, number, tr, trn
from yamlboard.plain_text import as_label, as_text
from yamlboard.schema import Report
from yamlboard.source import Source

LIVE = "live" in inspect.signature(st.text_input).parameters
# Between the last key and the search. Streamlit ends one run of a fragment before the next, so a search sent too soon is waited for, unless
# the board can stop it (``board.search``, ``Dialect.stops``).
# 100 ms, with 20 choices, is what it takes to have them on screen within 200 (docs/design/search-and-request.md). Its price: about four searches a word.
PAUSE, LONGER = "100ms", "250ms"
TALL = 6  # choices shown without scrolling
HEIGHT = 260
NOT_LISTED = mark("not in the list")


@dataclass(frozen=True)
class Row:
    value: Any
    label: str  # what is read first
    more: tuple[str, ...] = ()  # beside it

    @property
    def text(self) -> str:
        """The choice on one line, as a widget's label."""
        return as_label(" · ".join((self.label, *self.more)))


@dataclass(frozen=True)
class Box:
    """A list as this reader searches it now. ``filters``: the page's, the same list object as it changes them."""

    source: Source
    report: Report
    given: Report  # the report as the page was given it, for ``Source.recheck``
    item: choices.Item
    place: q.Place
    columns: Mapping[str, str]
    params: Mapping[str, Any]
    filters: Sequence[q.Filter]

    @property
    def pause(self) -> str:
        place = self._place()
        return PAUSE if self.source.search and place is not None and self.source.dialect(place).stops else LONGER

    def _place(self) -> q.Place | None:
        if not choices.apart(self.report, self.item):
            return self.place
        return self.source.listed(self.report, choices.datasource(self.report, self.item)) if self.source.listed else None

    def _where(self) -> tuple[q.Place, Mapping[str, str]]:
        """Where the list is read, and its columns there."""
        name = choices.datasource(self.report, self.item)
        if name is None:
            return self.place, self.columns
        if (place := self._place()) is None:
            raise q.NotAllowed(tr("This list is read on {datasource}, which is not connected here.", datasource=name))
        listed = choices.listing(self.report, self.item)
        choices.check(listed, self.source.dialect(place))
        return place, self.source.resolved_columns(place, listed.model_dump_json(), choices.bound(listed, self._reader()))

    def _reader(self) -> dict[str, Any] | None:
        return self.source.reader() if self.source.reader else None

    def _ask(self, place: q.Place, stmt: q.Statement) -> pd.DataFrame:
        if self.source.search:
            return self.source.search(place, stmt.sql, stmt.binds, self.item.name, ttl=self.report.cache, datasource=choices.datasource(self.report, self.item))
        return self.source.fetch(place, stmt.sql, stmt.binds, ttl=self.report.cache)

    def _rows(self, df: pd.DataFrame) -> list[Row]:
        c, out = self.item.choices, {}
        names = (self.item.name,) if c.sql is None else c.shown
        for cells in df[list(names)].itertuples(index=False, name=None):
            cells = [None if pd.isna(v) else v.item() if hasattr(v, "item") else v for v in cells]
            by = dict(zip(names, cells, strict=True))
            value = by[names[0]]
            if value is None or value in out:  # an empty one has its own match, *Empty*
                continue
            first = by.get(c.label) if c.label else None
            rest = [v for n, v in by.items() if v is not None and n != c.label] if first is not None else [v for v in cells if v is not None]
            lead, *more = [first, *rest] if first is not None else rest
            out[value] = Row(value, str(lead), tuple(str(v) for v in more))
        return list(out.values())

    def search(self, text: str) -> tuple[list[Row], bool]:
        """The choices that have ``text``, and whether there are more. One that is exactly it comes first."""
        c, (place, columns) = self.item.choices, self._where()
        dialect = self.source.dialect(place)
        found = self._ask(place, choices.search(self.report, self.item, dialect, text, self.params, self.filters, self._reader(), columns))
        rows, more = self._rows(found), len(found) > c.limit
        exact = [r for r in rows if r.value == text or r.label == text]
        rest = sorted((r for r in rows if r not in exact), key=lambda r: (r.label.casefold(), str(r.value)))
        return [*exact, *rest][:c.limit], more

    def past(self, text: str, rows: Sequence[Row]) -> list[Row]:
        """The choice whose value is ``text``, when ``rows`` are only some of those found and it is not among them: a statement of its own."""
        place, columns = self._where()
        if any(str(r.value) == text for r in rows):
            return []
        stmt = choices.exact(self.report, self.item, self.source.dialect(place), text, self.params, self.filters, self._reader(), columns)
        return self._rows(self._ask(place, stmt)) if stmt else []

    def named(self, values: Sequence[Any]) -> dict[Any, Row | None]:
        """The rows of ``values``, chosen already; None: not in the list as it is narrowed now, for this reader. Empty when the values are
        the report's own, or when the list cannot be read: a value is then shown as it is."""
        if self.item.choices.sql is None or not (values := [v for v in values if v is not None]):
            return {}
        try:
            place, columns = self._where()
            stmt = choices.by_value(self.report, self.item, self.source.dialect(place), values, self._reader(), columns, self.params, self.filters)
            rows = {r.value: r for r in self._rows(self._ask(place, stmt))}
        except (q.NotAllowed, q.ColumnMismatch, *self.source.errors):
            return {}
        return {v: rows.get(v) for v in values}


def said(value: Any, names: Mapping[Any, Row | None]) -> str:
    """A chosen value: its label, with the value when they differ. Plain text."""
    row = names.get(value)
    if row is None:
        return f"{value} ({known(NOT_LISTED)})" if value in names else str(value)
    return row.label if row.label == str(value) else f"{row.label} ({value})"


def _key(value: Any) -> str:
    return hashlib.sha256(repr(value).encode("utf-8", "surrogatepass")).hexdigest()[:16]


def pick(box: Box, key: str, chosen: Sequence[Any], one: bool = False) -> list[Any]:
    """The box, its choices, and what is ticked under them; the values ticked. ``chosen``: those at first. ``key`` starts the key of all
    its widgets. ``one``: a tick takes the place of the one before."""
    state: MutableMapping[str, Any] = st.session_state
    held: list[Any] = state.setdefault(f"{key}:chosen", list(chosen))

    def tick(value: Any, at: str) -> None:
        if state[at] and value not in held:
            held[:] = [value] if one else [*held, value]
        elif not state[at] and value in held:
            held.remove(value)
        state[f"{key}:ticked"] = True

    def untick() -> None:
        held[:] = state[f"{key}:values"]

    @st.fragment
    def searched() -> None:
        if box.source.recheck:
            box.source.recheck(box.given)
        if state.pop(f"{key}:ticked", None):
            state[f"{key}:search"] = state.get(f"{key}:search", "")  # kept: Streamlit 1.61 forgets a box that a run stopped short of
            st.rerun(scope="app")  # what is chosen is shown under this box, and the page's button waits for it
        with logs.context(report=box.report.id), box.source.clock(box.report, box.place):  # a fragment rerun calls this alone, outside the page's
            _search(box, key, held, tick)

    searched()
    if held:
        names = box.named(held)
        state[f"{key}:values"] = list(held)
        st.multiselect(tr("Chosen"), list(held), format_func=lambda v: said(v, names), key=f"{key}:values", on_change=untick)
    return list(held)


def _search(box: Box, key: str, held: Sequence[Any], tick: Any) -> None:
    c = box.item.choices
    hint = {"live": box.pause} if LIVE else {}
    text = st.text_input(tr("Search"), key=f"{key}:search", placeholder=tr("Any case") if LIVE else tr("Any case, then Enter"), width=360,
                         max_chars=q.LONGEST_SEARCH, autocomplete="off", **hint).strip()
    status = st.empty()
    if not choices.ready(c, text):
        missing = c.min_length - len(text)
        status.caption(trn("Type {n} more character.", "Type {n} more characters.", missing) if text else
                       trn("Type {n} character to search.", "Type {n} characters to search.", missing))
        return
    try:
        with status, st.spinner(tr("Searching…")):
            rows, more = box.search(text)
    except box.source.errors as e:
        if box.source.too_long and box.source.too_long(e):
            status.warning(tr("The search took too long: type more letters."), icon=":material/timer_off:")
        else:
            box.source.error(e)
        return
    except (q.NotAllowed, q.ColumnMismatch) as e:
        status.error(as_text(str(e)), icon=":material/error:")
        return
    if not rows:
        status.caption(tr("Nothing found for “{text}”.", text=as_text(text)) if text else tr("The list is empty."))
        return
    status.caption(tr("More than {n}: keep typing.", n=number(c.limit)) if more else trn("{n} choice", "{n} choices", len(rows)))
    with st.container(height=HEIGHT if len(rows) > TALL else "content", border=len(rows) > TALL, gap="xsmall"):
        first = st.container(gap="xsmall") if more else None
        for row in rows:
            _choice(row, key, held, tick)
    if first is not None:  # once the others are there: a slow list is read twice, and nobody waits for the second time
        try:
            found = box.past(text, rows)
        except (q.NotAllowed, q.ColumnMismatch, *box.source.errors):
            return
        for row in found:
            with first:
                _choice(row, key, held, tick)


def _choice(row: Row, key: str, held: Sequence[Any], tick: Any) -> None:
    at = f"{key}:pick:{_key(row.value)}"
    st.session_state[at] = row.value in held
    st.checkbox(row.text, key=at, on_change=tick, args=(row.value, at))
