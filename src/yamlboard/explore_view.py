"""The Explore page of a report with ``explore`` (docs/design/explore.md): the period with its hours and minutes, the search box, how many rows
there are in time, and the rows, the newest first, 100 at a time.

``report_view.show`` calls it in place of the report's own page. Every statement is ``explore.Look``'s, and runs for ``explore.timeout`` at most. The
period is fixed when it is chosen: the bars and each page of rows are of the same one, until *Up to now* or another period.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator, Mapping
from datetime import date, datetime, timedelta
from typing import Any
from zlib import crc32

import pandas as pd
import streamlit as st

from yamlboard import chart_engine, chart_table, explore, formats, links, logs, on_request, times
from yamlboard import query as q
from yamlboard.formats import NUMBER_STYLES
from yamlboard.i18n import number as amount
from yamlboard.i18n import tr, trn, within
from yamlboard.plain_text import as_text, without_links
from yamlboard.schema import ChartType, Grain, Parameter, Report, longest_of_period
from yamlboard.settings import CUSTOM
from yamlboard.sort_table import NumberFormat, sort_table
from yamlboard.source import Source

KEEP = {"persist_state": "session"}
OWN, EXPLORE = "report", "explore"  # the two pages of a report that opens on a chart of its own
CHART_HEIGHT = 280  # pixels, of which the dates under the bars take half
TICK = timedelta(microseconds=1)


def chosen(report: Report) -> bool:
    """Whether the page is *Explore*: always, for a report without a chart of its own; else what its reader picks."""
    if not report.view.charted:
        return True
    names = {OWN: tr("Report"), EXPLORE: tr("Explore")}
    return st.segmented_control(tr("Page"), list(names), default=OWN, format_func=names.__getitem__, key=f"{report.id}:explore_page",
                                label_visibility="collapsed", required=True, **KEEP) == EXPLORE


# --- the period and the text ------------------------------------------------------------------------------------------------


def _clock(p: Parameter, at: datetime) -> datetime:
    """An end of the period as the clock of the board shows it."""
    return times.wall(at, p.zone)


def _ends(report: Report, name: str) -> tuple[datetime, datetime]:
    """A period by name, which ends now, as the parameters are written. A whole month ends with its last instant: the next one is out."""
    since, until = report.param_map[explore.period_of(report).start].period(name, False)
    if name in times.CALENDAR:
        return since, until + TICK
    late = times.since_the_minute()  # the rows of this very minute are often the ones looked for
    return since + late, until + late


def _period(report: Report, slot: Any, fm: formats.Formats) -> tuple[datetime, datetime]:
    """The period chosen, and where it is chosen. It stays as it was resolved until it is chosen again."""
    from yamlboard.report_view import period_label

    rid, r, e = report.id, explore.period_of(report), report.explore
    start, end = report.param_map[r.start], report.param_map[r.end]
    held, name_key = f"{rid}:explore_ends", f"{rid}:explore_period"
    offered = [n for n in times.PERIODS if longest_of_period(n) <= e.longest]

    def again() -> None:
        if st.session_state.get(name_key) != CUSTOM:
            st.session_state.pop(held, None)

    name = slot.selectbox(tr("Period"), [*offered, CUSTOM], offered.index(e.opens_on), format_func=period_label, key=name_key, on_change=again,
                          width=220, **KEEP)
    if held not in st.session_state:
        st.session_state[held] = _ends(report, e.opens_on if name == CUSTOM else name)
    since, until = st.session_state[held]
    if name != CUSTOM:
        if name not in times.CALENDAR:
            slot.button(tr("Up to now"), icon=":material/update:", key=f"{rid}:explore_now", on_click=again,
                        help=tr("Moves the end of the period to now, and shows the rows written since"))
        return since, until
    with st.form(f"{rid}:explore_custom", border=False):
        line, picked = st.container(horizontal=True, vertical_alignment="bottom"), []
        for p, at, label in ((start, since, tr("From")), (end, until, tr("To"))):
            there = _clock(p, at)
            day = line.date_input(label, there.date(), key=f"{rid}:explore_{p.name}:day", width=150, **{"format": "YYYY-MM-DD", **fm.date_box})
            hour = line.time_input(tr("{end}, time", end=label), there.time().replace(second=0, microsecond=0), step=60, key=f"{rid}:explore_{p.name}:time", width=120)
            picked.append((p, day, hour))
        if line.form_submit_button(tr("Apply"), icon=":material/check:") and all(isinstance(d, date) and h is not None for _, d, h in picked):
            since, until = st.session_state[held] = tuple(times.utc(datetime.combine(d, h), p.zone) for p, d, h in picked)
    return since, until


def _said(report: Report, since: datetime, until: datetime, fm: formats.Formats) -> str:
    """The period in words: a *last hour* chosen ten minutes ago is not the last one."""
    r = explore.period_of(report)
    ends = [_clock(report.param_map[n], at) for n, at in ((r.start, since), (r.end, until))]
    start, end = (fm.say(f"{at:%Y-%m-%d %H:%M}") + (f"{at::%S}" if at.second and not at.microsecond else "") for at in ends)
    return tr("{start} to {end}, {zone}", start=start, end=end, zone=times.place(report.time_zone))


# --- the page ---------------------------------------------------------------------------------------------------------------


def draw(report: Report, url: Any, reports: Mapping[str, Report], advanced: bool, source: Source, actions: Callable[[Any], None] | None, linked: bool) -> None:
    from yamlboard import report_view

    rid, e, fm = report.id, report.explore, formats.of(report)
    head = st.container(horizontal=True, vertical_alignment="center")
    head.title(report.title, anchor=False, width="content")
    if actions:
        actions(head.container(horizontal=True, width="content", gap="small"))
    report_view.about(report)
    if report.deprecated:
        st.warning(report.deprecation, icon=":material/warning:")
    controls = st.container(horizontal=True, vertical_alignment="bottom")
    since, until = _period(report, controls, fm)
    searched = ", ".join(report.field_map[n].title for n in e.search)
    text = controls.text_input(tr("Search in {columns}", columns=within(searched)), key=f"{rid}:explore_text", max_chars=q.LONGEST_SEARCH,
                               placeholder=tr("A text, then Enter"), **KEEP).strip() if e.search else ""
    st.caption(_said(report, since, until, fm))
    if since >= until:
        st.error(tr("The period ends before it begins."), icon=":material/error:")
        return
    if most := explore.too_long(report, since, until):
        st.error(tr("This period is too long: this report shows {length} at most.", length=_length(most)), icon=":material/error:")
        return

    r = explore.period_of(report)
    try:
        params = q.coerce_parameters(report, {r.start: since, r.end: until}, source.reader() if source.reader else None)
    except q.InvalidParameters as problem:
        st.error("\n".join(f"- {without_links(p)}" for p in problem.problems), icon=":material/error:")
        return
    except q.NotAllowed as refused:
        if source.refused:
            source.refused(refused)
        st.error(without_links(str(refused)), icon=":material/lock:")
        return
    if any(not v for k, v in params.items() if k.startswith(q.READER_PREFIX)):  # IN (NULL): no row can show
        st.info(tr("Your account gives you no rows in this report."), icon=":material/lock:")
    place = q.place(report, url, params)
    if source.within:
        place = source.within(place, e.timeout)
    dialect = source.dialect(place)
    asking = on_request.Page(source, rid, report.cache, (report.own.model_dump_json(), since, until, text, [
        (k, v) for k, v in params.items() if k.startswith(q.READER_PREFIX)]), dialect.stops) if report.on_request else None

    def fetch(statement: q.Statement, doing: str) -> pd.DataFrame:
        if asking:  # it says by itself that it waits
            return asking.fetch(place, statement.sql, statement.binds)
        with st.spinner(doing):
            return source.fetch(place, statement.sql, statement.binds, ttl=report.cache)

    @contextlib.contextmanager
    def shown() -> Iterator[None]:
        """A query that was stopped says what its reader can do; the rest as on any page."""
        with source.shown_errors(), asking.shown() if asking else contextlib.nullcontext():
            try:
                yield
            except source.errors as error:
                if not (source.too_long and source.too_long(error)):
                    raise
                st.warning(tr("Stopped after {n} s, without an answer: nothing is known of these rows. Choose a shorter period.", n=getattr(error, "seconds", e.timeout)),
                           icon=":material/timer_off:")

    def sql(statement: q.Statement, df: pd.DataFrame, label: str) -> None:
        if not advanced:
            return
        with st.expander(label, icon=":material/code:"):
            st.code(statement.sql, language="sql")
            st.caption(tr("Binds: {binds}", binds=as_text(str(statement.binds))))
            if run_id := df.attrs.get("run_id"):
                st.caption(tr("Run `{run}` in the log (an earlier run when the result came from the cache).", run=run_id))

    look = None
    with shown():
        cmap = (asking.columns if asking else source.resolved_columns)(place, report.own.model_dump_json(), params)
        look = explore.Look(report, dialect, params, (), text, cmap)
    if look is None:
        return

    above, below = st.container(border=True), st.container(border=True)

    @st.fragment  # an older page runs this card alone, not the chart above
    def rows() -> None:
        if source.recheck:
            source.recheck(report)
        with logs.context(report=rid, view="Explore"), shown():
            _rows(look, lambda s: fetch(s, tr("Reading the rows…")), (since, until, text), reports if linked else None, source, sql)

    with below:  # the newest rows come first, in a few milliseconds where there is an index: the count can take seconds
        rows()
    with above, logs.context(view="Explore"), shown():
        bars = explore.bars(look)
        df = fetch(bars.statement, tr("Counting the rows in time…"))
        _chart(bars, df, report, rid, fm)
        sql(bars.statement, df, tr("SQL of the chart"))


def _length(span: timedelta) -> str:
    hours, minutes = divmod(span // timedelta(minutes=1), 60)
    if minutes:
        return trn("{n} minute", "{n} minutes", hours * 60 + minutes)
    return trn("{n} hour", "{n} hours", hours) if hours % 24 else trn("{n} day", "{n} days", hours // 24)


def _step(step: timedelta) -> str:
    minutes, hours = step // timedelta(minutes=1), step // timedelta(hours=1)
    if hours < 1:
        return trn("a bar is {n} minute", "a bar is {n} minutes", minutes)
    return trn("a bar is {n} hour", "a bar is {n} hours", hours) if hours < 24 else trn("a bar is {n} day", "a bar is {n} days", step.days)


def _chart(bars: explore.Bars, df: pd.DataFrame, report: Report, rid: str, fm: formats.Formats) -> None:
    counted = bars.counted(df.itertuples(index=False, name=None))
    total = sum(n for _, n in counted)
    head = st.container(horizontal=True, vertical_alignment="center")
    head.markdown(trn("**{n}** row in this period", "**{n}** rows in this period", total, n=amount(total)))
    if not total:
        return
    grain = Grain.MINUTE if bars.step < timedelta(hours=1) else Grain.HOUR if bars.step < timedelta(days=1) else Grain.DAY
    x, measure = bars.field.name, q.Measure()
    # A day is named by its date there, an hour by its instant.
    at = [times.wall(a, bars.field.zone) if grain is Grain.DAY else a for a, _ in counted]
    shown = pd.DataFrame({x: pd.to_datetime(pd.Series(at), utc=True), measure.alias: [n for _, n in counted]})
    head.caption(_step(bars.step))
    name = tr("{measure} by {field}", measure=tr("Row count"), field=within(bars.field.title))
    chart_table.button(head, lambda: chart_table.numbers(shown, report, [q.Group(x, grain)], [measure]), name, f"{rid}:explore:table", fm)
    chart_engine.show(shown, ChartType.COLUMN, report, x, measure, None, x_grain=grain, height=CHART_HEIGHT, key=chart_engine.cell_key(f"{rid}:explore:chart"))


def _rows(look: explore.Look, fetch: Callable[[q.Statement], pd.DataFrame], choices: tuple[Any, ...], reports: Mapping[str, Report] | None,
          source: Source, sql: Callable[[q.Statement, pd.DataFrame, str], None]) -> None:
    """A page of rows. Where each page was read on from is kept, so that *Newer* goes back to the same ones."""
    from yamlboard.report_view import by_clock

    report, e = look.report, look.report.explore
    key = f"{report.id}:explore_places"
    of, places = st.session_state.get(key, (None, []))
    if of != choices:
        of, places = st.session_state[key] = (choices, [])
    past = places[-1] if places else None
    statement = explore.rows(look, past)
    try:
        df = fetch(statement)
    except source.errors as error:
        if source.too_long and source.too_long(error):  # the way back, and the same page again
            line = st.container(horizontal=True, horizontal_alignment="center")
            line.button(tr("Newer"), icon=":material/chevron_left:", key=f"{report.id}:explore_newer", disabled=not places, type="tertiary",
                        on_click=lambda: st.session_state.update({key: (choices, places[:-1])}))
            line.button(tr("Try again"), icon=":material/refresh:", key=f"{report.id}:explore_again", type="tertiary")
        raise
    more, df = len(df) > explore.PAGE, df.head(explore.PAGE)
    if df.empty:
        nothing = tr("No older row in this period.") if past else tr("No row with “{text}” in this period.", text=as_text(look.text)) if look.text else tr("No row in this period.")
        st.info(nothing, icon=":material/search_off:")
    else:
        fields = report.field_map
        fm = formats.of(report)
        table = f"{report.id}:explore_rows:{crc32(repr((choices, len(places))).encode())}"  # another page is another table: it starts at its top
        # An order or a customer is found by its number as it is written elsewhere: 1000000, not 1 000 000.
        names = {c: df[c].map(lambda v: None if pd.isna(v) else str(int(v))).astype(object) for c in (e.key, *e.longest_for) if fields[c].type.value == "integer"}
        sort_table(by_clock(df, fields).assign(**names), {f.name: f.title for f in fields.values()}, [], key=table, on_sort=None, fm=fm,
                   number=NumberFormat(style=fm.numbers or next(iter(NUMBER_STYLES))),
                   integers={f.name for f in fields.values() if f.type.value == "integer"},
                   signs={f.name: fm.sign(f.currency) for f in fields.values() if f.currency},
                   links={c: (links.words(report, c, to), links.hrefs(report, c, to, df, source.framed))
                          for c, to in links.targets(report, reports, df.columns).items()} if reports else None)
    line = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="center")
    line.button(tr("Newer"), icon=":material/chevron_left:", key=f"{report.id}:explore_newer", disabled=not places, type="tertiary",
                on_click=lambda: st.session_state.update({key: (choices, places[:-1])}))
    first = len(places) * explore.PAGE
    if len(df):
        line.caption(tr("rows {first} to {last}, the newest first", first=amount(first + 1), last=amount(first + len(df))))
    onward = explore.place(look, list(zip(df[e.time], df[e.key], strict=True))) if more else None
    line.button(tr("Older"), icon=":material/chevron_right:", key=f"{report.id}:explore_older", disabled=not onward, type="tertiary",
                on_click=lambda: st.session_state.update({key: (choices, [*places, onward])}))
    if said := source.as_of(df, report.time_zone):
        line.caption(said)
    sql(statement, df, tr("SQL of the rows"))
