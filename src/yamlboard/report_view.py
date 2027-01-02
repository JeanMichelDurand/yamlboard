"""A report as the board shows it: parameters, filters, views, chart, pivot and detail, all its controls.

The board's Reports page and the dev app's Report page both call ``show``, so a report under test looks as its
readers will see it.
"""

from __future__ import annotations

import contextlib
import functools
import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx

from yamlboard import (
    chart_engine,
    chart_table,
    charts,
    choice_box,
    choices,
    explore_view,
    export,
    formats,
    gantt,
    graphs,
    kpi,
    links,
    local_settings,
    logs,
    maps,
    on_request,
    settings,
    theme,
    times,
    ui,
    url_state,
)
from yamlboard import query as q
from yamlboard.charts import measure_label
from yamlboard.dialects import as_offered
from yamlboard.formats import NUMBER_STYLES
from yamlboard.i18n import LANGUAGES, known, language, later, mark, spoken, tr, trn, within
from yamlboard.i18n import number as amount  # `number` is a format here
from yamlboard.plain_text import as_text, without_links
from yamlboard.schema import (
    MAX_DECIMALS,
    SERIES_CHARTS,
    AxisSide,
    ChartType,
    Empty,
    FieldDef,
    FieldType,
    Grain,
    MapMode,
    Parameter,
    Report,
    Units,
)
from yamlboard.sort_table import NumberFormat, sort_table
from yamlboard.source import Source

PAGE_SIZES = settings.PAGE_SIZES
DEFAULT_PAGE_SIZE = 50
VIEWS = settings.VIEWS
DETAIL = "detail-rows"  # the place of the detail in the page, for a link to it
CUSTOM = settings.CUSTOM  # a range entered as two dates
MOST_WHOLE = 2**53  # from there on, the number box of a browser refuses a whole number
DATED = ("in", "between", "period")  # what keeps dates: a period takes the place of the others on its field
MAX_SEGMENTS = 4  # more grains than this: a dropdown
BASIC_VIEWS = ("Chart", "Map", "Graph", "Gantt", "Detail")  # the pivot and the SQL need the advanced mode
# The view's main choices go in the page address, so a link reopens them; every report-scoped widget keeps its
# value for the session, so a report left and opened again is as it was, and an export holds them all.
URL = {"bind": "query-params"}
REFRESH_EVERY = [None, 30, 60, 300, 900]  # seconds; None: off
# An Excel download built on every run, not on click (``Source.deferred_downloads``). Its time goes with the cells,
# not the rows (export.to_xlsx on CPython, 2026-12-23): 0.24 s for 5,000 rows of 4 columns (20,000 cells), 0.35 s
# for 200 rows of 241 columns, 4.8 s for 2,430 rows of 241; more on Pyodide. CSV and JSON take 0.07 s at 20,000 rows.
EAGER_XLSX_CELLS = 20_000


def refresh_label(every: int | None) -> str:
    return tr("Off") if every is None else f"{every} s" if every < 60 else f"{every // 60} min"


def period_label(name: str) -> str:
    return times.period_name(name) if name in times.PERIODS else tr("Custom dates")


KEEP = {"persist_state": "session"}
EMPTY_LABELS = {Empty.GAPS: mark("Gaps"), Empty.ZERO: mark("Zero"), Empty.CONNECT: mark("Connect")}
UNIT_LABELS = {Units.NONE: mark("None"), Units.THOUSANDS: mark("Thousands (k)"), Units.MILLIONS: mark("Millions (M)"),
               Units.BILLIONS: mark("Billions (bn)"), Units.PERCENT: mark("Percent (0.1 = 10%)")}
SIDE_LABELS = {AxisSide.PRIMARY: mark("Primary"), AxisSide.SECONDARY: mark("Secondary")}
# What a control of several choices holds, in English whoever reads it (a saved view, a test), and shows (``known``).
_CHOICES = (mark("Chart"), mark("Map"), mark("Graph"), mark("Gantt"), mark("Pivot"), mark("Detail"), mark("Include"), mark("Exclude"),
            mark("Contains"), mark("Period"), mark("Range"), mark("Values"), mark("Empty"))
# The hint of a column's search box in the detail, by field type (see query.search_filter).
SEARCH_HINTS = {FieldType.STRING: mark("Contains…"), FieldType.INTEGER: "12, 10..20, >=5, <=9",
                FieldType.NUMBER: "1 234,5, 10..20, >=5", FieldType.DATE: "2026-03-01, a..b",
                FieldType.TIMESTAMP: mark("2026-03-01 (the day), a..b"), FieldType.BOOLEAN: mark("true or false")}
OP_LABELS = {"in": mark("{field} is any of {values}"), "not_in": mark("{field} is none of {values}"),
             "between": mark("{field} between {values}"), "not_between": mark("{field} is not between {values}"),
             "is_null": mark("{field} is empty"), "not_null": mark("{field} is not empty"),
             "contains": mark("{field} contains {values}"), "not_contains": mark("{field} does not contain {values}")}
# A filter added by a click on the chart lands in the closed Filters popover: its button pulses and wears a "NEW"
# badge, both fading out. Injected for one run only, so the animation plays once. KEY: the popover's key class.
# A sort set from a column header pulses the Sort button the same way, without the badge (PULSE_CSS).
PULSE_CSS = """<style>
.KEY button { position: relative; animation: yb-new-filter-pulse 1s ease-out 3; border-radius: 0.5rem; }
@keyframes yb-new-filter-pulse { 0% { box-shadow: 0 0 0 0 rgba(232, 89, 12, 0.7); }
                                 100% { box-shadow: 0 0 0 0.7rem rgba(232, 89, 12, 0); } }
</style>"""
NEW_FILTER_CSS = PULSE_CSS + """<style>
.KEY button::after {
  content: "NEW_WORD"; position: absolute; top: -0.55rem; right: -0.9rem; padding: 0 0.3rem; border-radius: 0.5rem;
  font-size: 0.6rem; font-weight: 700; line-height: 1rem; color: white; background: #e8590c;
  pointer-events: none; animation: yb-new-filter-badge 6s forwards;
}
@keyframes yb-new-filter-badge { 0%, 75% { opacity: 1; } 100% { opacity: 0; } }
</style>"""


# Full screen: one card (Chart, Map or Detail) over the whole window, under the title line and its Filters. The
# sidebar, the page header and the controls line go; CONTROLS: the controls line's key class.
FOCUS_CSS = """<style>
section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], header[data-testid="stHeader"],
.CONTROLS { display: none !important; }
[data-testid="stMainBlockContainer"] { max-width: none; padding: 1rem 1.5rem; }
</style>"""
# On a phone, two controls a line, but for a list of several values: each was as wide as on a laptop, most of them alone on theirs.
PHONE_CSS = """<style>@media (max-width: 640px) {
[data-testid="stMainBlockContainer"] { padding-top: 4.5rem; }
.CONTROLS > div { flex: 1 1 calc(50% - 1rem); min-width: calc(50% - 1rem) !important; width: auto !important; }
.CONTROLS > div:has([data-testid="stMultiSelect"]) { flex-basis: 100%; }
.CONTROLS [data-testid="stCheckbox"] p { white-space: normal; }
}</style>"""
FOCUS_HEIGHT = "calc(100vh - 13rem)"  # the card's chart, map or table in full screen: the window less the lines above
FOCUS_TABLE_HEIGHT = "calc(100vh - 17rem)"  # the table's pager stays in sight below it
# A chart's height is in pixels: Streamlit's height="stretch" leaves it 0 high in a container set to the window's.
FOCUS_CHART_HEIGHT = 680
FOCUS_HELP = {"Chart": mark("Full screen: the chart alone, the filters still at hand"),
              "Map": mark("Full screen: the map alone, the filters still at hand"),
              "Graph": mark("Full screen: the graph alone, the filters still at hand"),
              "Gantt": mark("Full screen: the schedule alone, the filters still at hand"),
              "Detail": mark("Full screen: the rows alone, the filters still at hand")}


def _reworded(key: str, *names: Callable[[], Mapping[Any, str]]) -> bool:
    """Whether the address was written again for the control ``key``, bound to it: it holds the label of what was picked,
    which whoever sent the link may have read in another language. ``names``: the label of each option in the language
    spoken, then what the links made before may hold; the first option of a label is meant."""
    if key in st.session_state or key not in st.query_params:
        return False
    given, labels = st.query_params.get_all(key), names[0]()
    if set(given) <= {"", *labels.values()}:  # empty: nothing picked, which is kept
        return False
    meant: dict[str, Any] = {}
    for option, text in labels.items():
        meant.setdefault(text, option)
    for called in names:
        for lang in LANGUAGES:
            with spoken(lang):
                for option, text in called().items():
                    meant.setdefault(text, option)
    st.query_params[key] = list(dict.fromkeys(labels[meant[g]] for g in given if g in meant))
    return True


def _titles(report: Report, names: Iterable[str]) -> dict[str, str]:
    return {n: report.field_map[n].title for n in names}


def key_class(key: str) -> str:
    """The CSS class Streamlit gives an element keyed ``key`` (its frontend's rule)."""
    return "st-key-" + re.sub(r"[^a-zA-Z0-9_-]", "-", key.strip())


# --- report and parameters ---------------------------------------------------


def show(report: Report, url: str | Mapping[str, str], reports: Mapping[str, Report], advanced: bool, source: Source,
         defaults: Mapping[str, Any] | None = None, on_address: Callable[[], None] | None = None,
         actions: Callable[[Any], None] | None = None, linked: bool = False) -> None:
    """``report`` on the database at ``url`` (each source's with ``sources``: ``Workspace.url``), its
    queries run by ``source``; ``reports``: those an opened view may name. Its parameters go in the sidebar, the rest in the main area. ``defaults``: parameter values over the
    report's own (the dev app's, tested on its Query page); one that does not fit its parameter is ignored.
    ``on_address``: called once the page address holds this run's filters, periods and parameters.
    ``linked``: a field's ``link`` makes its values links to the reports of ``reports``, as addresses of this page.
    ``actions``: draws the page's own buttons in the row of tools beside the title, which it is given.
    Its runs are logged with the report's id, and each view's with the view (``logs.context``)."""
    with logs.context(report=report.id), times.holding(on_request.begin(report.id, report, url, source.stands_at).at) if report.on_request else source.clock(report, url):
        if report.explore and explore_view.chosen(report):
            explore_view.draw(report, url, reports, advanced, source, actions, linked)
        else:
            _show(report, url, reports, advanced, source, defaults, on_address, actions, linked)


def about(report: Report) -> None:
    """Under its title: what it says of itself."""
    if report.description:
        st.caption(report.description)
    said = [tr("Owner: {name}", name=report.owner) if report.owner else "", tr("Tags: {names}", names=", ".join(report.tags)) if report.tags else ""]
    if any(said):
        st.caption(" · ".join(a for a in said if a))


@contextlib.contextmanager
def _both(outer: contextlib.AbstractContextManager[Any], inner: contextlib.AbstractContextManager[Any]) -> Iterator[None]:
    with outer, inner:
        yield


def by_clock(df: pd.DataFrame, fields: Mapping[str, FieldDef], grains: Mapping[str, Grain | None] | None = None) -> pd.DataFrame:
    """``df`` for the eye, its instants as the clock of the board shows them, each with its offset; an hour or a minute of a
    group (``grains``), by its name, which sorts as text: ``written`` puts it in the board's format. A column on that clock already (``local_time``) says no zone, as its values have none."""
    out = {}
    for name, field in fields.items():
        grain = (grains or {}).get(name)
        if name not in df or field.type is not FieldType.TIMESTAMP or not field._board or (grains is not None and name not in grains):
            continue
        if not field.zone:
            out[name] = times.walls(df[name], None) if grain is None else df[name]
        elif grain in (Grain.MINUTE, Grain.HOUR):
            out[name] = times.period_label(df[name], grain, 0, field.zone)
        elif grain is None:
            out[name] = times.on_clock(df[name], field.zone)
    return df.assign(**out) if out else df


# A table past this many cells shows its values plain. Python writes the text of each cell: 100,000 take 0.6 s of the server and send
# 2.4 MB more, 250,000 1.5 s and 6 MB, on each run of the page (0.004 and 0.009 s without; one core, 2026-12-30). pandas
# and Streamlit refuse more than 262,144.
STYLED_CELLS = 100_000


def too_large(df: pd.DataFrame, fm: formats.Formats, signs: Mapping[str, formats.Sign] | None = None) -> bool:
    """Whether ``written`` leaves ``df`` plain for its size."""
    return df.size > STYLED_CELLS and (fm != formats.PLAIN or bool(signs))


def written(df: pd.DataFrame, fm: formats.Formats, periods: Mapping[str, Callable[[pd.Series], pd.Series]] | None = None,
            signs: Mapping[str, formats.Sign] | None = None) -> Any:
    """``df`` for ``st.dataframe``, its numbers and days as the board writes them; sorted by what they are. ``periods``: the
    columns that hold the start of a period, and what names it; ``signs``: those of a currency. Streamlit takes the texts of a column, not of an index.
    A table that is ``too_large`` is given back as it is."""
    if (fm == formats.PLAIN and not signs) or too_large(df, fm, signs):
        return df

    def said(v: Any) -> str:
        if v is None or pd.isna(v):
            return ""
        v = v.item() if hasattr(v, "item") and not isinstance(v, pd.Timestamp) else v
        if isinstance(v, date):
            return fm.say(str(v.date()) if isinstance(v, pd.Timestamp) and v == v.normalize() else str(v))
        return fm.number(v, str(v))

    # Not the texts: a value of the data that looks like a day is not one.
    shown = [c for c in df.columns if not pd.api.types.is_string_dtype(df[c]) or df[c].map(lambda v: isinstance(v, date)).any()]
    out = df.style.format(said, subset=shown) if shown else df.style
    for c, mark_ in (signs or {}).items():
        out = out.format(lambda v, mark_=mark_: "" if pd.isna(v) else formats.signed(said(v) if fm.numbers else f"{v:,.12g}", mark_), subset=[c])
    for c, name in (periods or {}).items():
        out = out.format(lambda v, name=name: fm.say(name(pd.Series([v])).iloc[0]), subset=[c])
    return out


def _show(report: Report, url: str | Mapping[str, str], reports: Mapping[str, Report], advanced: bool, source: Source,
          defaults: Mapping[str, Any] | None, on_address: Callable[[], None] | None,
          actions: Callable[[Any], None] | None, linked: bool) -> None:
    rid, given, fm = report.id, report, formats.of(report)
    asked_for: dict[str, Any] = {}  # by the names of the periods: their ends move with the clock
    fetch, shown_errors = functools.partial(source.fetch, ttl=report.cache), source.shown_errors

    def data(name: str, build: Callable[[], Any]) -> Any:
        """A download's data: built on click where the source allows it, else now (``Source.deferred_downloads``)."""
        build = source.download(build) if source.download else build
        return ui.on_click(rid, name, build) if source.deferred_downloads else build()

    aside = st.container() if source.framed else st.sidebar
    bound = {} if source.framed else URL

    # The page address, read once a session per report: its filters, periods and parameters (``url_state``). Kept
    # in the session, so the widgets' first values stay the same on every run.
    link_key = f"{rid}:link"
    if link_key not in st.session_state:
        link = url_state.read(report, {k: st.query_params[k] for k in st.query_params})
        if link.filters is not None:
            st.session_state[f"{rid}:filters"] = link.filters
        st.session_state[link_key] = (link.periods, link.params)
        if link.skipped:
            st.session_state[f"{rid}:link_skipped"] = link.skipped
    link_periods, link_params = st.session_state[link_key]

    def default_of(p: Parameter, linked: bool = True) -> Any:
        if linked and p.name in link_params:
            return link_params[p.name]
        read = functools.partial(q.typed, p) if p.multiple else functools.partial(q.coerce, p.type)
        try:
            value = read((defaults or {}).get(p.name))
        except (TypeError, ValueError):
            value = None
        return value if value is not None else read(p.default)

    def import_settings() -> None:
        """Apply an uploaded settings file before the widgets are drawn, then clear the uploader."""
        state = st.session_state
        upload = state.get(f"settings_file:{state.get('settings_upload', 0)}")
        state["settings_upload"] = state.get("settings_upload", 0) + 1
        if upload is None:
            return
        try:
            keys, skipped = settings.restore(upload.getvalue(), reports)
        except settings.SettingsError as e:
            state["settings_msg"] = ("error", f"{upload.name}: {e}")
            return
        state.update(settings.over_page(keys, reports.values()))
        state["settings_msg"] = ("warning" if skipped else "success",
                                 f"Imported {upload.name}." + "".join(f"\n- skipped {s}" for s in skipped))


    def param_widget(p: Parameter) -> Any:
        key = f"{rid}:param:{p.name}"
        label = p.title + (" *" if p.required else "")
        default = default_of(p)
        if p.type.temporal:
            return st.date_input(f"{label} ({times.place(report.time_zone)})", value=default or times.today(report.time_zone), key=key, **fm.date_box)
        if p.type is FieldType.INTEGER:
            return st.number_input(label, value=default, step=1, key=key)
        if p.type is FieldType.NUMBER:
            return st.number_input(label, value=default, key=key)
        if p.type is FieldType.BOOLEAN:
            return st.checkbox(label, value=bool(default), key=key)
        return st.text_input(label, value=default or "", key=key)

    def searched(p: Parameter, others: Mapping[str, Any]) -> tuple[Any, list[Any]]:
        """``p``'s value, and what is ticked for it since, which *Run* makes its value: a tick would be a query each. ``others``: the
        parameters that may narrow its list. Above the form, where a box does not search as one types."""
        key = f"{rid}:param:{p.name}"
        first = default_of(p)
        st.session_state.setdefault(key, first)
        value = st.session_state[key]
        holds = [] if value is None else list(value) if isinstance(value, tuple) else [value]
        with aside:
            st.markdown(as_text(p.title) + (" *" if p.required else ""))
            box = choice_box.Box(source, report, given, p, url, {}, others, ())
            return value, choice_box.pick(box, key, holds, one=not p.multiple)

    def first_value(p: Parameter) -> Any:
        """``p``'s widget's value when the report opens, the link aside: only a value that differs goes in it."""
        default = default_of(p, linked=False)
        if p.type.temporal:
            return default or times.today(report.time_zone)
        if p.type is FieldType.BOOLEAN:
            return bool(default)
        return "" if default is None and p.type is FieldType.STRING else default


    raw_params: dict[str, Any] = {}
    if report.parameters:
        aside.subheader(tr("Parameters"))
        params = report.param_map
        # A range is a period ending now, kept by name and resolved on every run, or two dates (Custom). The period
        # choice sits outside the form, so Custom shows its dates at once.
        chosen = []
        for rg in report.ranges:
            start, end = params[rg.start], params[rg.end]
            days = settings.day_range(report, rg)
            offered = settings.periods(report, rg)
            options = [*offered, CUSTOM]
            period = aside.selectbox(
                f"{start.title} – {end.title}", options, index=options.index(link_periods.get(rg.start) or settings.default_period(report, rg, offered)),
                format_func=period_label,
                key=f"{rid}:period:{rg.start}", **KEEP,
            )
            bounds = None if period == CUSTOM else settings.period_ends(report, rg, period)
            if bounds:
                lo, hi = (times.wall(v, p.zone) if isinstance(v, datetime) else v for v, p in zip(bounds, (start, end), strict=True))
                if day := times.frozen():
                    shown = fm.span(period, lo, hi) if period in times.CALENDAR else tr("{start} to {end}", start=fm.day(lo), end=fm.day(hi))
                    aside.caption(tr("{period}, {zone}: the board's clock is set to {day}", zone=times.place(report.time_zone), period=shown, day=fm.day(day)))
                elif period in times.CALENDAR:
                    aside.caption(f"{fm.span(period, lo, hi)}, {times.place(report.time_zone)}")
                else:
                    aside.caption(tr("{start} to today, {zone}", start=fm.day(lo), zone=times.place(report.time_zone)) if days else
                                  tr("{start} to now ({time}), {zone}", start=fm.day(lo), time=f"{hi:%H:%M}", zone=times.place(report.time_zone)))
            chosen.append((rg, bounds))
            asked_for[rg.start] = period
        ticked = {}
        for p in (p for p in report.parameters if p.choices):
            others = {n: st.session_state.get(f"{rid}:param:{n}", default_of(params[n])) for n in p.choices.narrowed_by.values()}
            others |= {n: tuple(held) for n, held in ticked.items() if n in others}
            asked_for[p.name], ticked[p.name] = searched(p, others)
            raw_params[p.name] = asked_for[p.name]

        def run(declared: Mapping[str, Parameter] = params) -> None:
            for name, held in ticked.items():
                st.session_state[f"{rid}:param:{name}"] = (tuple(held) if declared[name].multiple else held[0]) if held else None
            if report.on_request:
                on_request.press(rid)

        with aside.form(f"{rid}:params", border=False):
            in_range = set()
            for rg, bounds in chosen:
                start, end = params[rg.start], params[rg.end]
                if bounds is None:
                    linked = (link_params.get(rg.start), link_params.get(rg.end))
                    picked = st.date_input(f"{start.title} – {end.title} ({times.place(report.time_zone)})",
                                           value=linked if None not in linked else settings.default_range(report, start),
                                           key=f"{rid}:range:{rg.start}", **fm.date_box)
                    bounds = (picked[0] if len(picked) > 0 else None, picked[1] if len(picked) > 1 else None)
                raw_params[rg.start], raw_params[rg.end] = bounds
                if asked_for[rg.start] == CUSTOM:
                    asked_for[rg.end] = bounds
                in_range |= {rg.start, rg.end}
            for p in report.parameters:
                if p.name not in in_range and p.name not in ticked:
                    asked_for[p.name] = raw_params[p.name] = param_widget(p)
            if any(held != ([] if (v := raw_params[n]) is None else list(v) if isinstance(v, tuple) else [v]) for n, held in ticked.items()):
                st.caption(tr("Press *Run* to apply what you chose."))
            st.form_submit_button(tr("Run"), icon=":material/play_arrow:", type="primary",
                                  help=tr("Runs again: a period ending now moves to the current minute."),
                                  on_click=run)

    # The title line: the report's name, then its tools as icons, so the chart and the rows get the room.
    head = st.container(horizontal=True, vertical_alignment="center")
    head.title(report.title, anchor=False, width="content")
    tools = head.container(horizontal=True, width="content", gap="small")
    filter_slot = tools.container(width="content")
    if report.readme:
        with tools.popover(ui.icon("info", tr("About this report")), help=tr("About this report"), type="tertiary"):
            st.html(report.readme)
    if not source.framed:
        # Save this view to a file, open one again. Built on click, so the file holds the view as it is then (a sort
        # changed in the detail's fragment too); in lite, as the page last drew it. Streamlit builds it on a thread
        # with no script context, where st.session_state is empty: read the session's own state, captured here.
        session = get_script_run_ctx().session_state
        tools.download_button(
            ui.icon("bookmark", tr("Save this view")),
            data("view", lambda: settings.dumps(settings.export(session.filtered_state, {rid: report}, rid))),
            f"{report.filename or rid}-view.json", "application/json", key=f"{rid}:save_view", on_click="ignore",
            type="tertiary", help=tr("Save this view to a file: views, chart, grouping, measures, date steps, partial periods hidden, "
            "colours, the chart's format, filters, period, detail columns, sort. Not custom dates: a period such as *Last 7 days* ends when the view is opened."),
        )
        kept = rid in st.session_state.get(local_settings.RESTORED, [])  # in words when the report is not as its YAML has it
        tools.button(tr(":material/restart_alt: Report's own view") if kept else ui.icon("restart_alt", tr("Report's own view")), key=f"yb:defaults:{rid}",
                     on_click=source.forget or local_settings.forget, args=(rid,),
                     type="tertiary", help=tr("Back to the report's defaults: its view as its YAML sets it"))
        with tools.popover(ui.icon("folder_open", tr("Open a saved view")), help=tr("Open a saved view"), type="tertiary"):
            st.file_uploader(tr("Open a saved view"), type=["json"], key=f"settings_file:{st.session_state.get('settings_upload', 0)}",
                             on_change=import_settings)
    if actions:
        actions(tools)
    focus_key = f"{rid}:focus"  # the view shown full screen, if any
    if not st.session_state.get(focus_key):
        about(report)
    if report.deprecated:
        st.warning(report.deprecation, icon=":material/warning:")
    if msg := st.session_state.pop("settings_msg", None):
        getattr(st, msg[0])(msg[1], icon=":material/bookmark:")

    try:
        params = q.coerce_parameters(report, raw_params, source.reader() if source.reader else None)
    except q.InvalidParameters as e:
        st.error("\n".join(f"- {without_links(p)}" for p in e.problems), icon=":material/error:")
        st.stop()
    except q.NotAllowed as e:
        if source.refused:
            source.refused(e)
        st.error(without_links(str(e)), icon=":material/lock:")
        st.stop()
    if any(not params[k] for k in params if k.startswith(q.READER_PREFIX)):  # IN (NULL): no row can show
        st.info(tr("Your account gives you no rows in this report."), icon=":material/lock:")

    place = q.place(report, url, params)  # where every query below runs
    dialect = source.dialect(place)
    report = as_offered(report, dialect)
    fields = report.field_map

    filters_key = f"{rid}:filters"
    st.session_state.setdefault(filters_key, settings.view_filters(report))
    filters: list[q.Filter] = st.session_state[filters_key]
    filters[:] = [f for f in filters if f.field in fields and fields[f.field].filterable]  # the YAML may have changed

    asking = on_request.Page(source, rid, report.cache, (given.own.model_dump_json(), asked_for, filters, [
        (k, v) for k, v in params.items() if k.startswith(q.READER_PREFIX)]), dialect.stops) if report.on_request else None
    if asking:
        fetch = asking.fetch
        shown_errors = lambda: _both(source.shown_errors(), asking.shown())
    spinner = (lambda _: contextlib.nullcontext()) if asking else st.spinner  # one that runs on request has its own
    cmap = None  # a report that nobody has asked for: its columns are not known yet
    try:
        with st.spinner(tr("Loading the sources…")) if report.sources and not asking else contextlib.nullcontext():
            cmap = (asking.columns if asking else source.resolved_columns)(place, report.own.model_dump_json(), params)
    except on_request.NotRun:
        pass
    except (q.ColumnMismatch, q.NotAllowed) as e:  # NotAllowed: the failure cannot be recorded (``board.NotAudited``)
        st.error(without_links(str(e)), icon=":material/error:")
        st.stop()
    except source.errors as e:
        source.error(e)
        st.stop()


    # --- filters -----------------------------------------------------------------

    # What the lists of their fields call the values filtered on, looked up by their key: a link, a saved view hold the values alone.
    labels = {name: choice_box.Box(source, report, given, fields[name], place, cmap, params, filters).named(values)
              for name, values in choices.chosen(fields, filters).items()}

    def describe(f: q.Filter) -> str:
        if f.op == "period":
            of = fields[f.field]
            return f"{of.title}: {fm.period(f.values[0], *map(of.clock, q.dated(of, f).values))}"
        def said(v: Any) -> str:
            if isinstance(v, datetime):
                v = times.wall(v, fields[f.field].zone)
            return fm.day(v) if isinstance(v, date) else as_text(v) if isinstance(v, str) else fm.number(v, str(v))

        names = labels.get(f.field, {})
        values = ", ".join(tr("(empty)") if v is None else as_text(choice_box.said(v, names)) if v in names else said(v) for v in f.values)
        if f.op in ("between", "not_between"):
            lo, hi = f.values
            values = tr("{names} and {last}", names="…" if lo is None else said(lo), last="…" if hi is None else said(hi))
        return known(OP_LABELS[f.op], field=fields[f.field].title, values=values)


    def filtered() -> str:
        return trn("{n} filter", "{n} filters", len(filters)) if filters else ""


    def joined(*parts: str) -> str:
        return " · ".join(p for p in parts if p)


    def changeable(f: q.Filter) -> bool:
        """Whether ``filter_builder`` has the widgets for ``f``: not for a list of dates or of decimal numbers, from a click,
        nor for a bound that its box cannot hold."""
        kind, ftype = q.NEGATED.get(f.op, f.op), fields[f.field].type
        if kind == "between":
            if ftype.temporal:  # the box lists every year it reaches; 0001-01-01 and 9999-12-31 stand for no start and no end
                return all(v in (None, "") or 1900 <= v.year < 2200 for v in f.values)
            try:
                return ftype in (FieldType.NUMBER, FieldType.INTEGER) and all(
                    v in (None, "") or (abs(v) < MOST_WHOLE and v == int(v) if ftype is FieldType.INTEGER else math.isfinite(v)) for v in f.values)
            except (TypeError, ValueError, OverflowError):  # not a number, or none that a float holds
                return False
        return kind != "in" or not (ftype.temporal or ftype is FieldType.NUMBER)


    def boxed(field: FieldDef, v: Any) -> Any:
        """A bound as its box shows it: the day of an instant, a click's on an hour, or a number of the box's type."""
        if v in (None, ""):
            return None
        if field.type.temporal:
            day = field.clock(v)
            return day.date() if isinstance(day, datetime) else day
        return int(v) if field.type is FieldType.INTEGER else float(v)


    def untouched(field: FieldDef, was: Sequence[Any], now: Sequence[Any]) -> tuple[Any, ...]:
        """The bounds ``now`` in the boxes, each one that still shows ``was``'s as it was there: its time of day, or all its digits."""
        lo, hi = (old if box == boxed(field, old) else box for old, box in zip(was, now, strict=True))
        if isinstance(lo, datetime) and times.is_day(hi):  # one kind for both, as a filter's chip and its link keep them
            hi = times.day_end(hi, field.zone) - timedelta(microseconds=1)
        elif isinstance(hi, datetime) and times.is_day(lo):
            lo = times.day_start(lo, field.zone)
        return lo, hi


    def box_of(field: FieldDef) -> choice_box.Box:
        return choice_box.Box(source, report, given, field, place, cmap, params, filters)


    def filter_builder(field: FieldDef, key: str, was: q.Filter | None = None) -> q.Filter | None:
        """Widgets for one filter on ``field``, on the values of ``was`` when there is one; the filter once complete, else None.

        Dates take a period or a range, numbers a range, other fields a list of values, a text field a
        text its values contain, any
        field can match empty (NULL) values; each one can be negated.
        """
        kind = q.NEGATED.get(was.op, was.op) if was else None
        bounds = was.values if was and kind == "between" else (None, None)
        lo, hi = (boxed(field, v) for v in bounds)
        ranged = field.type.temporal or field.type is FieldType.NUMBER or kind == "between"  # whole numbers too, from the YAML
        row = st.container(horizontal=True)
        exclude = row.segmented_control(tr("Keep"), ["Include", "Exclude"], default="Exclude" if was and was.op != kind else "Include", key=f"{key}:not", format_func=known,
                                        label_visibility="collapsed") == "Exclude"
        texts = ["Contains"] if field.type is FieldType.STRING else []
        first = "Period" if field.type.temporal else "Range" if ranged else "Values"
        default = {"is_null": "Empty", "contains": "Contains"}.get(kind or "", first)
        match = row.segmented_control(tr("Match"), [first, *texts, "Empty"], default=default, key=f"{key}:match", format_func=known,
                                      label_visibility="collapsed")
        if match is None:
            return None
        if match == "Empty":
            return q.Filter(field.name, "not_null" if exclude else "is_null")
        if match == "Contains":
            text = st.text_input(tr("Text"), value=was.values[0] if was and kind == "contains" else "", key=f"{key}:text", placeholder=tr("Any case"), width=260)
            return q.Filter(field.name, "not_contains" if exclude else "contains", (text,)) if text else None
        if field.type.temporal and not exclude:  # a period is kept by its name: leaving one out takes its dates
            names = [*q.period_names(field.type), CUSTOM]
            opened = CUSTOM if kind == "between" else was.values[0] if was and kind == "period" else "last_7_days"
            period = st.selectbox(tr("Period"), names, key=f"{key}:period", width=260, index=names.index(opened), format_func=period_label)
            if period != CUSTOM:
                days = fm.span(period, *map(field.clock, field.period(period, field.type is FieldType.DATE)))
                st.caption(f"{days}, {times.place(report.time_zone)}")
                return q.Filter(field.name, "period", (period,))
        if ranged:
            row = st.container(horizontal=True)
            if field.type.temporal:  # UTC days; a timestamp keeps the whole "To" day
                today = times.today(report.time_zone)  # by default a box reaches ten years around its first value, not to today
                years = [today.year, *(v.year for v in (lo, hi) if v)]
                reach = {"min_value": date(min(years) - 10, 1, 1), "max_value": date(max(years) + 10, 12, 31)}
                lo = row.date_input(tr("From ({zone})", zone=times.place(report.time_zone)), value=lo, key=f"{key}:lo", **reach, **fm.date_box)
                hi = row.date_input(tr("To ({zone})", zone=times.place(report.time_zone)), value=hi, key=f"{key}:hi", **reach, **fm.date_box)
            else:
                of = {"step": 1} if field.type is FieldType.INTEGER else {}
                lo = row.number_input(tr("Min"), value=lo, **of, key=f"{key}:lo")
                hi = row.number_input(tr("Max"), value=hi, **of, key=f"{key}:hi")
            if lo is not None and hi is not None and lo > hi:
                st.caption(tr(":red[The start is after the end.]"))
                return None
            op = "not_between" if exclude else "between"
            return q.Filter(field.name, op, untouched(field, bounds, (lo, hi))) if lo is not None or hi is not None else None

        if asking and not (field.choices and field.choices.sql):
            values = on_request.typed(field, key, list(was.values) if was and kind == "in" else [])
            return q.Filter(field.name, "not_in" if exclude else "in", tuple(values)) if values else None

        if field.choices:
            picked = choice_box.pick(box_of(field), key, was.values if was and kind == "in" else ())
            return q.Filter(field.name, "not_in" if exclude else "in", tuple(picked)) if picked else None

        limit = 500
        others = [f for f in filters if f.field != field.name]  # this field's own filters would hide its values
        stmt = q.distinct_values(report, dialect, params, field.name, others, limit=limit + 1, columns_map=cmap)
        with st.spinner(tr("Loading values…")):
            values = fetch(place, stmt.sql, stmt.binds)[field.name].tolist()
        if len(values) > limit:
            st.caption(tr("First {n} values only: add another filter first to reach the others.", n=limit))
            values = values[:limit]
        values = [None if pd.isna(v) else v for v in values]
        held = list(was.values) if was and kind == "in" else []
        values = [*(v for v in held if v not in values), *values]  # past the first ones, or in no row now
        picked = st.multiselect(tr("Values"), values, default=held or None, format_func=lambda v: tr("(empty)") if v is None else str(v), placeholder=tr("Choose"),
                                key=f"{key}:values")
        return q.Filter(field.name, "not_in" if exclude else "in", tuple(picked)) if picked else None


    def change_filter(i: int, new: q.Filter) -> int:
        """Put ``new`` in the place of the filter ``i``, by the rules of ``add_filter``; where it is then."""
        rest = [f for f in filters[:i] if new.op not in DATED or f.field != new.field or f.op not in DATED or "period" not in (f.op, new.op)]
        filters.pop(i)
        add_filter(new)
        if filters[-1] == new:  # not merged into another one
            filters.insert(len(rest), filters.pop())
        return next(n for n, f in enumerate(filters) if f.field == new.field and f.op == new.op and set(new.values) <= set(f.values))


    def add_filter(new: q.Filter) -> bool:
        """Append ``new``, or merge its values into the list filter of the same kind on its field; False if it
        changed nothing. A period and other dates of its field replace each other: as alternatives, a click on a bar
        of the last 7 days would show the 7 days."""
        if new in filters:
            return False
        if new.op in DATED:
            filters[:] = [f for f in filters if f.field != new.field or f.op not in DATED
                          or "period" not in (f.op, new.op)]
        for i, f in enumerate(filters):
            if f.op in ("in", "not_in") and (f.field, f.op) == (new.field, new.op):
                merged = q.Filter(f.field, f.op, tuple(dict.fromkeys(f.values + new.values)))
                filters[i] = merged
                return merged != f
        filters.append(new)
        return True


    filterable = [f.name for f in fields.values() if f.filterable]
    title = lambda name: fields[name].title
    title_of = lambda name: fields[name].title if name in fields else str(name)
    filters_open, changing = f"{rid}:filters_open", f"{rid}:filter_changing"
    added = st.session_state.pop(f"{rid}:filters_added", None)  # by a click on the chart, the run before
    if added:  # out of sight in the Filters popover: say so, and flag its button for a few seconds
        st.toast(tr("Filter added: {filters}. Remove it in Filters.",
                    filters=" · ".join(describe(f) for f in added if f.field in fields)), icon=":material/filter_alt:")
        st.html(NEW_FILTER_CSS.replace("KEY", key_class(filters_open)).replace("NEW_WORD", tr("NEW")))
    with filter_slot.popover(ui.icon("filter_alt", tr("Filters"), len(filters)),
                             help=tr("Filters"), type="tertiary", key=filters_open):  # keyed: stays open
        ui.enter_by_keyboard(f"{rid}:filters_enter")
        for i, f in enumerate(filters):
            row = st.container(horizontal=True, vertical_alignment="center")
            row.markdown(describe(f))
            # Which filter is open, as it was then, and how many were opened before: its widgets are new each time.
            n, at, was, now = st.session_state.get(changing, (0, None, None, None))
            opened = at == i and now == f
            if changeable(f) and row.button(tr("Close") if opened else tr("Edit"), key=f"{rid}:change:{i}", type="tertiary",
                                            icon=":material/expand_less:" if opened else ":material/edit:",
                                            help=tr("Change the values of this filter")):
                st.session_state[changing] = (n, None, None, None) if opened else (n + 1, i, f, f)
                st.rerun()
            if row.button(tr("Remove"), icon=":material/close:", key=f"{rid}:rm:{i}:{f}", type="tertiary"):
                filters.pop(i)
                st.session_state[changing] = (n, None, None, None)
                st.rerun()
            if opened:
                with st.container(border=True):
                    new = filter_builder(fields[f.field], f"{rid}:changed:{n}", was)
                    # Stays open and enabled: the keyboard is on it, and would be lost with it.
                    if st.button(tr("Apply"), icon=":material/check:", key=f"{rid}:apply", type="primary"):
                        if new is None:
                            st.caption(tr("Choose a value first, or remove the filter."))
                        elif new != f:
                            at = change_filter(i, new)
                            st.session_state[changing] = (n, at, was, filters[at])
                            st.rerun()
        if filterable:
            field = st.selectbox(tr("Add a filter on"), filterable, index=None, format_func=title,
                                 placeholder=tr("Choose a field"), key=f"{rid}:new_field", width=260)
            new = filter_builder(fields[field], f"{rid}:new:{field}") if field else None
            if st.button(tr("Add filter"), icon=":material/add:", disabled=new is None, key=f"{rid}:add"):
                add_filter(new)
                for k in [k for k in st.session_state if str(k).startswith(f"{rid}:new")]:
                    del st.session_state[k]  # start the next filter from blank widgets
                st.rerun()
            if len(filters) > 1:
                st.caption(tr("Filters on different fields must all match. On one field, a row matches any inclusion "
                           "and no exclusion; a period and other dates replace each other."))
        else:
            st.caption(tr("This report has no filterable field."))
    if filters:  # what applies, readable with the expander closed
        st.caption(":material/filter_alt: " + " · ".join(describe(f) for f in filters))
    if skipped := st.session_state.pop(f"{rid}:link_skipped", None):
        st.warning(tr("Left out of the link, not valid for this report:")
                   + "\n" + "\n".join(f"- {without_links(s)}" for s in skipped), icon=":material/link_off:")
    def write_address() -> None:
        periods = {rg.start: st.session_state.get(f"{rid}:period:{rg.start}") for rg in report.ranges}
        wanted = url_state.write(report, filters, periods, raw_params, {p.name: first_value(p) for p in report.parameters})
        for k in [k for k in st.query_params if url_state.is_link_key(k) and k not in wanted]:
            del st.query_params[k]  # another report's, opened before: a copied link carries only this one's
        for k, v in wanted.items():
            if v is None:
                st.query_params.pop(k, None)
            elif st.query_params.get(k) != v:
                st.query_params[k] = v

    # The page address follows the filters, periods and parameters: a copied link reopens this view. A frame's is only
    # read: written, it would add to the history of the page around it, and keep what the reader picked.
    if not source.framed:
        write_address()
    if on_address:
        on_address()


    # --- views, grouping and measure ------------------------------------------------

    row_fields = [f.name for f in fields.values() if f.groupable_rows]
    col_fields = [f.name for f in fields.values() if f.groupable_columns]
    measures = settings.measures(report)
    view = report.view
    if not source.framed and any([
            _reworded(f"{rid}:chart", lambda: {c: charts.chart_name(c) for c in ChartType}),
            *(_reworded(f"{rid}:{name}", lambda offered=offered: _titles(report.told(language()), offered),
                        lambda offered=offered: _titles(report.own, offered)) for name, offered in (("row", row_fields), ("col", col_fields))),
            _reworded(f"{rid}:measures", lambda: charts.series_names(report.told(language()), measures.values()),
                      lambda: {a: measure_label(report.told(language()), m) for a, m in measures.items()},
                      lambda: charts.series_names(report.own, measures.values()),
                      lambda: {a: measure_label(report.own, m) for a, m in measures.items()})]):
        st.rerun()  # a control reads the address as it was when the run began

    # One row of controls, each as wide as its content needs; it wraps on a narrow screen.
    top = st.container(horizontal=True, vertical_alignment="bottom", key=f"{rid}:controls")
    st.html(PHONE_CSS.replace("CONTROLS", key_class(f"{rid}:controls")))
    offered = [v for v in (VIEWS if advanced else BASIC_VIEWS)
               if (v != "Map" or report.map) and (v != "Graph" or report.graph) and (v != "Gantt" or report.gantt)]
    picked = top.segmented_control(  # one key per mode: the basic one has no pivot to keep
        tr("View"), offered, selection_mode="multi", format_func=known,
        default=["Pivot"] if (first := settings.opens_on(report)) == "Chart" and advanced and not (view.rows or view.chart.cards) else [first],
        key=f"{rid}:mode:{'advanced' if advanced else 'basic'}", help=tr("Pick several to stack them, top to bottom."), **KEEP,
    )
    modes = [v for v in VIEWS if v in picked]
    if "Detail" in modes[1:]:  # below the others, mostly out of the window
        top.markdown(tr(":material/arrow_downward: [See the rows](#{anchor})", anchor=DETAIL), width="content")
    kind = None
    if "Chart" in modes:
        kind = top.selectbox(
            tr("Chart"), list(ChartType), index=list(ChartType).index(view.chart), key=f"{rid}:chart", width=170, **bound,
            format_func=charts.chart_name,  # a selectbox shows no icon markup
        )
    aggregated = "Chart" in modes or "Pivot" in modes
    mapped = "Map" in modes or "Graph" in modes

    split_seen = f"yb:split:{rid}"  # the field the chart was last split by, and how many measures it showed

    def measures_picked() -> None:
        """A measure added beside one that is split: it stays split, the other one a line over it."""
        if (st.session_state.get(split_seen) or ("", 0))[1] == 1 and len(st.session_state[f"{rid}:measures"]) > 1:
            st.session_state[f"{rid}:split_first"] = True

    def pick_measures() -> list[q.Measure]:
        return [measures[a] for a in top.multiselect(
            tr("Measures"), list(measures), default=settings.default_measures(report), placeholder=tr("Pick a measure"),
            format_func=charts.series_names(report, measures.values()).get, key=f"{rid}:measures", width=300, on_change=measures_picked, **bound,
            help=tr("Several: one series each, unsplit, or the first one split and the others over it (*Split the first "
                 "measure*); the chart's format (:material/tune:) "
                 "puts each on its own chart and axis. A map shows the first."),
        )]

    rows: list[q.Group] = []
    columns: list[q.Group] = []
    chosen: list[q.Measure] = []
    hide_partial = False
    if aggregated:
        row_picked = col_picked = None
        if not (kind and kind.cards):  # cards: the whole period, no group
            row_picked = top.selectbox(
                tr("Group by"), row_fields,
                index=row_fields.index(view.rows[0]) if view.rows and view.rows[0] in row_fields else None,
                format_func=title, placeholder=tr("None"), key=f"{rid}:row", width=200, **bound,
            )
        if not (kind and (kind.one_dimension or kind.cards)):  # a pie's only dimension is its slices: no split, and none kept
            col_picked = top.selectbox(
                tr("Split by"), col_fields, index=col_fields.index(view.columns[0]) if view.columns else None,
                format_func=title, placeholder=tr("None"), key=f"{rid}:col", width=200, **bound,
            )
        chosen = pick_measures()
        if not (kind and (kind.one_dimension or kind.cards)):
            st.session_state[split_seen] = (col_picked, len(chosen)) if row_picked and col_picked and col_picked != row_picked else None
        elif was := st.session_state.get(split_seen):
            st.caption(tr("Not split by {field}: each card is one number.", field=title(was[0])) if kind.cards else
                        tr("Not split by {field}: the slices are the groups.", field=title(was[0])))
        grains = {}
        kept = False  # several measures: the first one split, the others over it (``charts.keeps_split``)
        if row_picked and col_picked and col_picked != row_picked and len(chosen) > 1:
            split_key = f"{rid}:split_first"
            # The view's value as the default: the address then says a split turned off, and stays short otherwise.
            kept = top.toggle(tr("Split the first measure"), view.split_first, key=split_key, **bound,
                              help=tr("{measure} is split by {field}, and each other measure is a line over it, of the row group's "
                                      "own value. Off: no measure is split.", measure=measure_label(report, chosen[0]), field=title(col_picked)))
        split_field = col_picked if len(chosen) < 2 or kept else None
        for f in [fields[n] for n in (row_picked, split_field) if n and fields[n].grains]:
            # The default follows the period shown: a new period resets the grain to its default, a grain picked
            # for this period stays. Set through the state, not `default`, which a keyed widget reads only once.
            key, seen = f"{rid}:grain:{f.name}", f"{rid}:grain_default:{f.name}"
            auto = q.default_grain(report, f.name, params, filters)
            before = st.session_state.get(seen)
            st.session_state[seen] = auto
            if key not in st.session_state or (before is not None and before != auto):
                st.session_state[key] = auto
            span = q.timeframe(report, f.name, params, filters)
            span = span and tuple(times.wall(t, f.zone) for t in span)
            tip = (tr("Default: the finest date step with at most {n} periods from {start} to {end}.", n=times.AUTO_PERIODS,
                      start=fm.day(span[0].date()), end=fm.day(span[1].date())) if span else None)
            if len(f.grains) <= MAX_SEGMENTS:
                grains[f.name] = top.segmented_control(tr("{field} by", field=f.title), f.grains, format_func=charts.grain_name,
                                                       key=key, help=tip, **KEEP)
            else:  # minute to year would wrap the controls' line
                grains[f.name] = top.selectbox(tr("{field} by", field=f.title), f.grains, format_func=lambda g: charts.grain_name(g).capitalize(),
                                               key=key, help=tip, width=130, **KEEP)
        rows = [q.Group(row_picked, grains.get(row_picked))] if row_picked else []
        if col_picked and len(chosen) > 1 and not kept:
            st.caption(tr("Several measures: not split by {field}.", field=title(col_picked)))
        elif col_picked and col_picked != row_picked:
            columns = [q.Group(col_picked, grains.get(col_picked))]
        elif col_picked:
            st.caption(tr("{field} already groups the chart: not split by it too.", field=title(col_picked)))
        if (kept and kind and kind not in charts.PERCENT) or (kind in charts.COMBO and len(chosen) > 1 and not kept):
            fmt, _ = settings.format_of(st.session_state, report)
            if all(fmt.axis_of(m.alias) is AxisSide.PRIMARY for m in chosen):
                second, first = chosen[-1], charts.marks(kind, chosen, fmt, col_picked if kept else None)
                solid = first[second.alias] in (ChartType.COLUMN, ChartType.AREA)  # on another scale, it would hide them
                to = {f"{rid}:series_axis:{second.alias}": AxisSide.SECONDARY}
                if solid:
                    to[f"{rid}:series_chart:{second.alias}"] = ChartType.LINE
                name = measure_label(report, second)
                st.button(tr("Put {measure} on a second axis, as a line", measure=name) if solid else
                          tr("Put {measure} on a second axis", measure=name), icon=":material/straighten:",
                          key=f"{rid}:second_axis", type="tertiary", on_click=st.session_state.update,
                          args=(to,),
                          help=tr("Its own scale, on the other side. The chart's format (:material/tune:) changes it back."))
        if kind and kind.one_dimension and len(chosen) > 1:
            st.caption(tr("A pie shows one measure: {measure}.", measure=measure_label(report, chosen[0])) if kind is ChartType.PIE else
                        tr("A donut shows one measure: {measure}.", measure=measure_label(report, chosen[0])))
        if any(g.grain for g in rows + columns):
            st.session_state.setdefault(f"{rid}:hide_partial", view.hide_partial)  # not `value`: a sync sets it
            hide_partial = top.checkbox(
                tr("Hide partial periods"), key=f"{rid}:hide_partial", **KEEP,
                help=tr("Leave out the periods the result holds only part of: today, the first day of a period that "
                "starts at noon, a first or last period the data covers less than all the others (data from 14:00 on "
                "the first day, from midnight on the others). A partial period is lower for want of time, not of "
                "activity."),
            )

    elif mapped:
        chosen = pick_measures()

    every = None
    if advanced and source.refresh and not asking:  # for a log still being pulled (fetch --follow), or a table still being written
        every = top.selectbox(tr("Auto-refresh"), REFRESH_EVERY, format_func=refresh_label, key=f"{rid}:refresh_every",
                              width=130, help=tr("Run the queries again on a timer, not from the cache"), **KEEP)
        top.button(ui.icon("refresh", tr("Refresh")), help=tr("Run the queries again now, not from the cache"), key=f"{rid}:refresh",
                   on_click=source.refresh, type="tertiary")

    if not modes:
        st.info(tr("Pick a view. Pick several to stack them."), icon=":material/view_agenda:")
        st.stop()

    # Full screen: that view alone. Its controls are still drawn, hidden, so they keep their values.
    focus = st.session_state.get(focus_key)
    if focus not in modes:
        focus = st.session_state[focus_key] = None
    if focus:
        modes = [focus]
        st.html(FOCUS_CSS.replace("CONTROLS", key_class(f"{rid}:controls")))


    if asking and cmap is None:
        asking.prompt()
        st.stop()
    if asking:
        asking.above = st.empty()

    # --- results: one card per result, its title and downloads on top, its SQL below ------------

    def card_header(heading: str, subtitle: str, df: pd.DataFrame, name: str, slot: Any,
                    tools: Callable[[Any], pd.DataFrame] | None = None, view: str | None = None,
                    table: pd.DataFrame | None = None, dates: export.Columns | None = None,
                    page: Callable[[], Callable[[], str]] | None = None,
                    files: Callable[[list[str], pd.DataFrame], bool] | None = None) -> pd.DataFrame:
        """The card's title and subtitle on the left, its tools and downloads on the right.

        ``tools`` draws more icons in the header and returns the frame to show and download. ``view``: the view the
        card's full-screen icon shows alone. ``table``: the numbers of its chart, for a reader who does not see it.
        ``dates``: the columns that hold some, for the files of a board with a time zone.
        ``page``, called once the tools are drawn: what builds the HTML file; None: this card has none.
        ``files``: draws the downloads of a card that shows a page of its rows, given the formats and the page; True: those
        of the page alone are to follow.
        """
        header = slot.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute")
        text = header.container(gap=None)
        text.markdown(f"**{heading}**")
        subtitle = " · ".join(x for x in (subtitle, source.as_of(df, report.time_zone)) if x)
        if subtitle:
            text.caption(subtitle)
        icons = header.container(horizontal=True, width="content", gap="small", vertical_alignment="center")
        if tools:
            df = tools(icons)
        if table is not None:
            chart_table.button(icons, lambda: table, heading, f"{rid}:{name}:table", fm)
        offered = [f for f in export.formats(report.formats) if f != "HTML" or page is not None]
        with icons.popover(tr("Download"), icon=":material/download:", type="tertiary") if offered else contextlib.nullcontext():
            part = ""
            if files and offered:
                if files(offered, df):
                    st.caption(trn("This page ({n} row)", "This page ({n} rows)", len(df)))
                    part = "-page"
                else:
                    offered = []
            for fmt in offered:
                # Built on click, not on every rerun: an Excel file of 10,000 rows takes about half a second. Where
                # the source cannot (lite), every run builds each file: no Excel past EAGER_XLSX_CELLS.
                if fmt == "XLSX" and not source.deferred_downloads and df.size > EAGER_XLSX_CELLS:
                    st.caption(tr("Excel: up to {n} cells here (rows × columns); take the CSV.", n=amount(EAGER_XLSX_CELLS)))
                    continue
                build = page() if fmt == "HTML" else functools.partial(export.render, df, fmt, sheet=name, columns=dates,
                                                                       zone=report.time_zone)
                if source.recorded:
                    build = source.recorded(name, fmt, df, build)
                file_button(name + part, fmt, data(f"{name}{part}.{fmt}", build))
        if view:  # rerun the whole page, from the detail's fragment too
            st.html(ui.NO_FULL_SCREEN)
            full = st.session_state.get(focus_key) == view
            if icons.button(ui.icon("fullscreen_exit", tr("Leave full screen")) if full else ui.icon("fullscreen", tr("Full screen")), key=f"{rid}:focus:{name}",
                            help=tr("Leave full screen") if full else known(FOCUS_HELP[view]), type="tertiary"):
                st.session_state[focus_key] = None if full else view
                st.rerun(scope="app")
        return df


    def file_button(name: str, fmt: str, content: Any, label: str = "", part: str = "") -> None:
        st.download_button(label or known(export.LABELS[fmt]), content, f"{report.filename or report.id}-{name}{part}.{fmt.lower()}", export.MIME[fmt],
                           icon=":material/download:", key=f"{rid}:{name}:{fmt.lower()}", on_click="ignore", width="stretch")


    def show_sql(stmt: q.Statement, df: pd.DataFrame, label: str = "SQL") -> None:
        if not advanced:
            return
        with st.expander(label, icon=":material/code:"):
            st.code(stmt.sql, language="sql")
            st.caption(tr("Binds: {binds}", binds=as_text(str(stmt.binds))))
            if run_id := df.attrs.get("run_id"):
                st.caption(tr("Run `{run}` in the log (an earlier run when the result came from the cache).", run=run_id))


    def color_picker(dim: str | None, values: list[str], hues: Mapping[str, str] | None = None) -> None:
        """Change the colour of one value of ``dim`` (of the single series without one); the others keep theirs.
        ``hues``: those drawn, when they are not the palette's own."""
        key = dim or charts.SERIES
        mine: dict[str, dict[str, str]] = st.session_state.setdefault(f"{rid}:colors", {})
        hues = hues or charts.palette(report, dim, values, mine.get(key))
        target = charts.SERIES
        if dim and not values:
            st.caption(tr("No value to colour."))
            return
        # The keys of the measures' colours are in English; the page shows their names.
        names = charts.measure_labels(report, chosen) if dim == charts.MEASURE else {charts.SERIES: tr("series")}
        if dim:
            value_key = f"{rid}:color_value:{dim}"
            if st.session_state.get(value_key) not in values:  # another period or filter: other values
                st.session_state.pop(value_key, None)
            target = st.selectbox(tr("Measure") if dim == charts.MEASURE else title(dim), values, key=value_key, format_func=lambda v: names.get(v, v))

        def store(widget: str, value: str) -> None:
            if st.session_state[widget]:  # a pill clicked off is None
                mine.setdefault(key, {})[value] = st.session_state[widget]

        # Keyed on the colour shown too: a reset or an opened view shows its colour, not the last one picked.
        picker = f"{rid}:color:{key}:{target}:{hues[target]}"
        st.pills(tr("Quick colours"), charts.quick_colors(), format_func=charts.swatch, key=picker + ":quick",
                 on_change=store, args=(picker + ":quick", target))
        st.color_picker(tr("Any colour"), hues[target], key=picker, on_change=store, args=(picker, target),
                        help=tr("Pick, then click the swatch again to apply it."))
        if mine.get(key):
            st.caption(tr("Changed: {values}", values=", ".join(as_text(names.get(v, v)) for v in mine[key])))
            st.button(tr("Reset colours"), icon=":material/format_color_reset:", key=f"{rid}:color_reset:{key}",
                      type="tertiary", on_click=lambda: mine.pop(key, None))


    def format_chart(kind: ChartType, shown: list[q.Measure], drawn: Mapping[str, ChartType], split: str | None,
                     split_values: list[Any]) -> None:
        """The chart's format: the share line of some of the ``split`` field's values; empty cells; with several
        measures, each one's chart and axis; each axis's bounds, scale and labels. Opens on the view's own (``view.empty``, ``view.measures``, ``view.axes``)."""
        state = st.session_state
        defaults = settings.format_keys(report)
        for m in shown:
            defaults.setdefault(f"{rid}:series_chart:{m.alias}", None)
            defaults.setdefault(f"{rid}:series_axis:{m.alias}", AxisSide.PRIMARY)
        share_key = f"{rid}:share:{split}"
        can_share = charts.no_share(report, kind, shown, split) is None
        for k, v in defaults.items():
            state.setdefault(k, v)  # not each widget's `value`: an opened view or a YAML edit sets them
        if can_share:
            offered = settings.share_choices(state, report, split, split_values)
            st.multiselect(tr("Share line: {split}", split=title(split)), offered, key=share_key, placeholder=tr("No line"), **KEEP,
                           format_func=lambda v: tr("(empty)") if v is None else str(v),
                           help=tr("A line over the columns: the share of these values, added up, in each one's total."))
        st.segmented_control(
            tr("Empty cells"), list(Empty), format_func=lambda e: known(EMPTY_LABELS[e]), key=f"{rid}:empty", **KEEP,
            help=tr("A period with no rows, or a split value missing at a row group. **Gaps**: nothing drawn, a line "
                 "breaks. **Zero**: a count or a sum reads 0 (no rows, nothing counted); an average, a min, a max or a "
                 "median stays a gap. **Connect**: a line joins the points either side."),
        )
        st.checkbox(
            tr("Trim empty periods"), key=f"{rid}:trim_empty", **KEEP,
            help=tr("The time axis runs from the first period with data to the last, not over the whole period shown: "
                 "a year asked for, 90 days of data, the chart shows the 90 days. Empty periods between keep their "
                 "format above."),
        )
        if charts.can_sort(report, kind, rows[0].field):
            st.checkbox(tr("Sort by value"), key=f"{rid}:sort_by_value", **KEEP,
                        help=tr("The highest first, by the first measure; with a split, by the whole bar."))
        sides = [AxisSide.PRIMARY]
        if drawn:
            st.markdown(tr(":material/functions: **Measures**"))
            for m in shown:
                row = st.container(horizontal=True, vertical_alignment="bottom")
                if kind in charts.COMBO:
                    over = split is not None and m is not shown[0]  # a line, or an area
                    unset = tr("Line") if over else tr("As the chart")
                    row.selectbox(measure_label(report, m), [None, *SERIES_CHARTS], key=f"{rid}:series_chart:{m.alias}",
                                  format_func=lambda c, over=over, unset=unset: unset if c is None else
                                  tr("Column (a line here)") if over and c is ChartType.COLUMN else charts.chart_name(c),
                                  placeholder=unset, width=200, **KEEP)
                else:
                    row.markdown(measure_label(report, m))
                if split is not None and kind in charts.PERCENT:  # their axes are set: the shares', and the others'
                    continue
                row.segmented_control(tr("Axis"), list(AxisSide), key=f"{rid}:series_axis:{m.alias}",
                                      format_func=lambda a: known(SIDE_LABELS[a]), **KEEP)
            fmt, _ = settings.format_of(state, report)
            if (split is not None and kind in charts.PERCENT) or {fmt.axis_of(m.alias) for m in shown} == set(AxisSide):
                sides.append(AxisSide.SECONDARY)
        shares = can_share and settings.format_of(state, report)[0].share is not None and kind not in charts.PERCENT  # its axis is the second one
        if shares:
            sides.append(AxisSide.SECONDARY)
        for side in sides:
            st.markdown(tr(":material/straighten: **Primary axis**") if side is AxisSide.PRIMARY else tr(":material/straighten: **Secondary axis**"))
            if side is AxisSide.PRIMARY and kind in charts.PERCENT:
                st.caption(tr("A 100% chart's axis runs from 0 to 100%."))
                continue
            k = f"{rid}:axis:{side.value}:"
            percent_axis = shares and side is AxisSide.SECONDARY  # the share line's: no log scale, no units
            row = st.container(horizontal=True, vertical_alignment="bottom")
            row.number_input(tr("Minimum"), value=None, key=k + "min", placeholder="0" if percent_axis else tr("Auto"), width=120,
                             **KEEP)
            row.number_input(tr("Maximum"), value=None, key=k + "max", placeholder="100" if percent_axis else tr("Auto"), width=120,
                             **KEEP)
            if not percent_axis:
                row.checkbox(tr("Log scale"), key=k + "log", help=tr("Zero and negative values are left out."), **KEEP)
            row = st.container(horizontal=True, vertical_alignment="bottom")
            if not percent_axis:
                row.selectbox(tr("Display units"), list(Units), format_func=lambda u: known(UNIT_LABELS[u]), key=k + "units", width=160, **KEEP)
            row.selectbox(tr("Decimals"), [None, *range(MAX_DECIMALS + 1)], key=k + "decimals", width=90,
                          format_func=lambda d: tr("Auto") if d is None else str(d), placeholder=tr("Auto"), **KEEP)
            row.text_input(tr("Before"), key=k + "prefix", max_chars=8, placeholder="$", width=75, **KEEP)
            row.text_input(tr("After"), key=k + "suffix", max_chars=8, placeholder=" €", width=75, **KEEP)
        for problem in settings.format_of(state, report)[1]:
            st.caption(tr(":red[{problem}: not applied.]", problem=problem))
        st.button(tr("Reset the format"), icon=":material/restart_alt:", key=f"{rid}:format_reset", type="tertiary",
                  on_click=lambda: state.update(defaults), help=tr("Back to the view's format"))


    def aggregate_views() -> None:
        if not chosen:
            st.info(tr("Pick a measure."), icon=":material/functions:")
            return
        kept = bool(rows and columns) and len(chosen) > 1  # the first measure split, the others by row group alone
        split_by = chosen[:1] if kept else chosen
        stmt = q.aggregate(report, dialect, params, filters, rows, columns, split_by, limit=q.MAX_GROUPS + 1,
                           columns_map=cmap)
        over_stmt = q.aggregate(report, dialect, params, filters, rows, (), chosen[1:], limit=q.MAX_GROUPS + 1,
                                columns_map=cmap) if kept else None
        totals = None
        with spinner(tr("Running query…")):
            df = fetch(place, stmt.sql, stmt.binds)
            if over_stmt:
                totals = fetch(place, over_stmt.sql, over_stmt.binds)
                totals = q.numbers(report, totals, chosen[1:])
        truncated = len(df) > q.MAX_GROUPS
        df = df.head(q.MAX_GROUPS)
        df = q.numbers(report, df, split_by)
        if "Chart" in modes and kind.cards:
            was = kpi.compare(report, dialect, url, params, filters, chosen, cmap,
                              lambda at, s: fetch(at, s.sql, s.binds), source.errors)
        x, color = (rows[0] if rows else None), (columns[0] if columns else None)
        charted = "Chart" in modes and x is not None
        shown = chosen[:1] if kind and kind.one_dimension else chosen  # the chart's measures: a pie shows one
        fmt, _ = settings.format_of(st.session_state, report)
        # The chart's rows: the result and its empty cells (a day with no rows, a region with no Gizmo).
        chart_df, unfilled = df, False
        said: list[str] = []
        warned: list[str] = []  # above the chart: what its shape could make one believe
        as_kind = kind  # the chart drawn
        if charted:
            as_kind, fmt, note = charts.instead(df, kind, report, x.field, shown, color and color.field, fmt,
                                                x.grain, color and color.grain)
            chart_df, said = charts.add_share(df, as_kind, report, x.field, shown, color and color.field, fmt, truncated)
            warned = [x for x in (note, charts.unsplit_stack(kind, report, shown, color and color.field, df)) if x]
            span = q.timeframe(report, x.field, params, filters) if x.grain and fields[x.field].type.temporal else None
            if kept and not as_kind.one_dimension:
                chart_df, whole_cells = charts.fill_split(chart_df, totals, as_kind, report, x.field, shown, color.field, x.grain,
                                                          fmt.empty, span, trim=fmt.trim_empty)
                unfilled = not whole_cells
            else:
                filled = charts.fill(chart_df, as_kind, report, x.field, shown, color and color.field, x.grain, fmt.empty, span,
                                     trim=fmt.trim_empty)
                chart_df, unfilled = (chart_df, True) if filled is None else (filled, False)
        hidden = 0
        if hide_partial:
            spans = {}
            for g in [g for g in rows + columns if g.grain and g.grain in q.PERIODS]:
                span_stmt = q.extents(report, dialect, params, g, filters, columns_map=cmap)
                spans[g] = fetch(place, span_stmt.sql, span_stmt.binds)

            def whole(frame: pd.DataFrame) -> pd.Series:
                keep = pd.Series(True, index=frame.index)
                for g, data_spans in spans.items():
                    if g.field not in frame:  # the other measures have no split
                        continue
                    keep &= q.complete_periods(frame[g.field], report, g.field, g.grain, params, filters,
                                               spans=data_spans)
                return keep

            chart_df = chart_df[whole(chart_df)]
            shown_rows = whole(df)
            hidden = int((~shown_rows).sum())
            df = df[shown_rows]
            totals = totals[whole(totals)] if totals is not None else None
        heading = charts.title(report, chosen, x and x.field, x and x.grain, color and color.field, color and color.grain)
        dim, values = (charts.legend(chart_df, as_kind, report, x.field, color and color.field, x.grain,
                                     color and color.grain, shown) if charted else (None, []))
        drawn = charts.marks(as_kind, shown, fmt, color and color.field) if charted else {}
        hued = st.session_state.get(f"{rid}:colors", {}).get(dim)
        named = chart_engine.named(rid, chart_df, as_kind, report, x.field, shown, color and color.field, x.grain, color and color.grain,
                                   hued) if charted else None
        drawn_hues = charts.few_hues(report, dim, values, named, hued) if named else charts.palette(report, dim, values, hued)
        over_hues = charts.over_palette(  # of the measures drawn over a split one
            report, shown[1:], drawn_hues.values(),
            st.session_state.get(f"{rid}:colors", {}).get(charts.MEASURE)) if kept and charted else {}
        groups = len(df)
        table = charts.split_table(df, totals, report, rows[0].field, columns[0].field, chosen, columns[0].grain) if kept else df

        def chart_tools(slot: Any) -> pd.DataFrame:
            with slot.popover(ui.icon("palette", tr("Colours")), help=tr("Colours"), type="tertiary", key=f"{rid}:colors_open"):
                color_picker(dim, values, drawn_hues)
                if over_hues:
                    st.divider()
                    color_picker(charts.MEASURE, list(over_hues), over_hues)
            if not as_kind.one_dimension:
                with slot.popover(ui.icon("tune", tr("Format the chart")), help=tr("Format the chart: a share line, empty cells, each measure's chart and "
                                  "axis, the axes' bounds, scale and labels"), type="tertiary", key=f"{rid}:format_open"):
                    found = df[color.field].drop_duplicates().sort_values(na_position="last") if color else ()
                    format_chart(as_kind, shown, drawn, color and color.field,
                                 [None if pd.isna(v) else settings.plain(fields[color.field], v) for v in found])
            return table

        def html_page() -> Callable[[], str]:
            """The card as a file, with the colours picked: it is built in a thread that has no session, on the theme's side
            for a page, whatever side this reader sees."""
            picked = st.session_state.get(f"{rid}:colors", {})
            drawn_as = as_kind or view.chart  # the pivot alone: its numbers, in the report's chart
            return later(times.still(functools.partial(
                source.html, report, dict(params), list(filters), drawn_as, df, rows, columns, chosen, fmt,
                chart_df=chart_df if charted else None, totals=totals, was=was if kind and kind.cards else None,
                colors=picked.get(dim or charts.SERIES), measure_colors=picked.get(charts.MEASURE), notes=[*warned, *said],
                truncated=truncated, drawn=charted, hidden=hidden, unfilled=unfilled, named=named)))

        with st.container(border=True):
            card_header(heading, joined(
                tr("Whole period") if as_kind and as_kind.cards else trn("{n} group", "{n} groups", groups),
                filtered(), trn("{n} partial hidden", "{n} partial hidden", hidden) if hidden else ""), table,
                        "aggregate", st, chart_tools if charted else None, view="Chart" if "Chart" in modes else None,
                        table=chart_table.numbers(chart_df, report, rows + columns, shown, as_kind, fmt) if charted else None,
                        dates={g.field: (fields[g.field], g.grain) for g in rows + columns},
                        page=html_page if source.html else None)
            if truncated:
                st.warning(tr("More than {n} groups: showing the first {n}. Use a coarser date step or a filter.",
                              n=amount(q.MAX_GROUPS)), icon=":material/warning:")
            if "Chart" in modes:
                if as_kind.cards:
                    kpi.show(report, chosen, kpi.values(df, chosen), was, fmt)
                elif not rows and not columns:
                    tiles = st.container(horizontal=True)
                    for m in chosen:
                        value = df[m.alias].iloc[0] if len(df) else None
                        tiles.metric(measure_label(report, m), "–" if value is None or pd.isna(value) else formats.signed(fm.restyle(f"{value:,}"), charts.sign(report, m)))
                elif not rows:
                    st.info(tr("Pick a field in *Group by* to draw a chart."), icon=":material/bar_chart:")
                else:
                    if unfilled and not df.empty:
                        st.caption(tr("With its empty cells, the chart would pass {n} groups: they are not drawn. Use a coarser "
                                      "date step.", n=amount(q.MAX_GROUPS)))
                    mine = st.session_state.get(f"{rid}:colors", {}).get(dim or charts.SERIES)
                    split = None if as_kind.one_dimension else color
                    # A click is consumed once: the chart's key changes after each one, so its selection starts empty
                    # on the next run. Kept, it would be reported again whenever the chart is drawn anew (a filter
                    # removed) and would bring back a filter the user had removed.
                    picks_key = f"{rid}:chart_picks"
                    chart_key = f"{rid}:chart_pick:{st.session_state.get(picks_key, 0)}"

                    def pick(state: Any) -> None:  # a click on a mark or on the legend: a filter on the whole report
                        added = [f for name, value, grain in charts.picked(chart_df, report, state, x.field,
                                                                           split and split.field, x.grain,
                                                                           split and split.grain)
                                 if add_filter(f := q.within_period(
                                     fields[name], q.pick_filter(fields[name], value, grain), filters))]
                        if added:  # the next run flags the Filters button
                            st.session_state[f"{rid}:filters_added"] = added
                        st.session_state[f"{rid}:page"] = 1
                        st.session_state[picks_key] = st.session_state.get(picks_key, 0) + 1  # last: taken once

                    clickable = [f for fs in charts.selections(as_kind, x.field, split and split.field, drawn).values()
                                 for f in fs]  # none on a line with one series
                    selectable = (chart_engine.reports_clicks(as_kind) and bool(clickable)
                                  and all(fields[f].filterable for f in clickable))
                    for note in warned:
                        st.caption(ui.warned(note))
                    chart_engine.show(chart_df, as_kind, report, x.field, shown, split and split.field, x.grain,
                                      color and color.grain, mine, fmt=fmt, key=chart_key, measure_colors=over_hues, named=named,
                                      on_pick=pick if selectable else None,
                                      height=FOCUS_CHART_HEIGHT if focus else "content")
                    if selectable:
                        st.caption(chart_engine.click_hint(bool(drawn), charts.LINE in chart_df, bool(over_hues)))
                    for note in said:
                        st.caption(note)
            if "Pivot" in modes:
                st.html(ui.NO_CSV_BUTTON)  # the card has its Download
                index = [g.field for g in rows]
                if kept:  # the same as the download, its headings in the board's format
                    table = charts.split_table(df, totals, report, rows[0].field, columns[0].field, chosen, columns[0].grain, fm)
                df, table = (by_clock(d, fields, {g.field: g.grain for g in (rows if columns and index else rows + columns)}) for d in (df, table))
                names: dict[str, Any] = {}
                if kept:  # the split measure's columns, then the others' own
                    pivot = table.set_index(index).rename(columns=charts.series_names(report, chosen))
                elif columns and index:
                    # One row per group already; pivot_table would drop the NULL groups the chart shows.
                    pivot = df.set_index([*index, columns[0].field])[chosen[0].alias].unstack(columns[0].field)
                    pivot.columns = [tr("(empty)") if pd.isna(c) else h for c, h in zip(
                        pivot.columns, charts.headings(pivot.columns, report, columns[0].field, columns[0].grain, fm), strict=True)]
                else:
                    pivot, index = df, index[:1]
                    names = {f: fields[f].title for f in df.columns if f in fields} | charts.series_names(report, chosen)
                # A group's value as a link, where it is a value of the field and not a period.
                to = links.targets(report, reports, index) if linked and rows and not rows[0].grain else {}
                flat = pivot.reset_index() if columns and index else pivot
                named = {g.field: functools.partial(times.period_label, grain=g.grain, first_day=report.first_day, zone=fields[g.field].zone)
                         for g in rows + columns if g.grain and g.field in flat and not charts.on_the_clock(fields[g.field], g.grain)}
                # named by the clock already (``by_clock``): only the format is missing
                named |= {g.field: lambda values: values for g in rows + columns if g.grain and g.field in flat and charts.on_the_clock(fields[g.field], g.grain)}
                signs = {c: s for m in chosen if (s := charts.sign(report, m)) != formats.NO_SIGN
                         for c in ([m.alias] if m.alias in flat else [c for c in flat if c != index[0]] if columns and index else [])}
                shown_links = links.as_links(report, index[0], to[index[0]], flat) if to and index[0] in flat else None
                if shown_links is not None:
                    st.dataframe(written(shown_links, fm, named, signs), hide_index=True, column_config=names | {
                        index[0]: st.column_config.LinkColumn(fields[index[0]].title, display_text=links.SHOWN,
                                                              help=links.words(report, index[0], to[index[0]]))})
                elif columns and index:
                    if fm == formats.PLAIN and not signs:
                        st.dataframe(pivot)
                    else:
                        st.dataframe(written(flat, fm, named, signs), hide_index=True, column_config={
                            index[0]: st.column_config.Column(fields[index[0]].title, pinned=True)})
                else:
                    st.dataframe(written(df, fm, named, signs), hide_index=True, column_config=names)
                if too_large(flat, fm, signs):
                    st.caption(tr("More than {n} cells: numbers and dates are shown plain, without the board's formats or a currency's sign.",
                                  n=amount(STYLED_CELLS)))
            show_sql(stmt, df)
            if over_stmt:
                show_sql(over_stmt, totals, tr("SQL of the other measures"))


    def map_view() -> None:
        """The rows on a map: each a point, or grouped by the database into the cells of a grid that the browser
        gathers by zoom (``q.map_points_fit``)."""
        if not chosen:
            st.info(tr("Pick a measure."), icon=":material/functions:")
            return
        m = chosen[0]
        label = measure_label(report, m)
        named = within(label)  # in a sentence: "the average of Power (kW)"
        if not q.map_takes(report, m):
            st.info(tr("A map cannot show the {measure}: a cluster of places could not combine it. Pick a count, a sum, an "
                       "average, a min or a max.", measure=named), icon=":material/map:")
            return
        levels_stmt = q.map_levels(report, dialect, params, filters, columns_map=cmap)
        with spinner(tr("Placing the rows…")):
            levels = fetch(place, levels_stmt.sql, levels_stmt.binds).iloc[0].to_dict()
        points = q.map_points_fit(report, levels)
        size = q.map_grid(levels)
        stmt = (q.map_points(report, dialect, params, filters, m, columns_map=cmap) if points
                else q.map_cells(report, dialect, params, size, filters, m, columns_map=cmap))
        with spinner(tr("Running query…")):
            cells = fetch(place, stmt.sql, stmt.binds)
        truncated = len(cells) > q.MAX_CELLS
        cells = cells.head(q.MAX_CELLS)
        if not points:  # a point with no number is drawn grey
            cells = q.numbers(report, cells, [m], maps.MEASURED)
        total = int(pd.to_numeric(cells["yb_n"]).sum()) if len(cells) else 0
        counts = {"rows": amount(total), "n": amount(len(cells))}
        subtitle = joined(tr("{rows} rows, each a point", **counts) if points
                          else tr("{rows} rows in {n} cells of {size}°", size=f"{size:g}", **counts) if size != q.GRID[0]
                          else tr("{rows} rows at {n} locations", **counts), filtered())
        shown = cells.rename(columns={"yb_lat": "lat", "yb_lon": "lon", "yb_n": "rows", "yb_s": "sum", "yb_c": "count",
                                      "yb_min": "min", "yb_max": "max", "yb_label": "label"})
        with st.container(border=True):
            card_header(tr("{measure} by place", measure=label), subtitle, shown, "map", st, view="Map", table=chart_table.titled(cells, {c: known(t) for c, t in maps.TABLE.items()}))
            if report.map.mode is MapMode.POINTS and int(levels["yb_rows"] or 0) > q.MAX_CELLS:
                st.caption(tr("Too many rows to draw each ({n} at most): gathered by place. Add a filter.", n=amount(q.MAX_CELLS)))
            if truncated:
                st.warning(tr("More than {n} cells even on a {size}° grid: showing {n}. Add a filter.", n=amount(q.MAX_CELLS), size=f"{size:g}"), icon=":material/warning:")
            if len(chosen) > 1:
                st.caption(tr("A map shows one measure: {measure}.", measure=label))
            measure = maps.map_measure(m.field, m.aggregation, label)
            value_label = "" if m.field == "*" else report.field_map[m.field].title
            circles = view.color or theme.series()[0]
            maps.map_chart(cells, report.map, measure, key=f"{rid}:map", color=circles,
                           signature=f"{stmt.sql}|{sorted(stmt.binds.items(), key=lambda kv: kv[0])!r}",
                           height=FOCUS_HEIGHT if focus else maps.HEIGHT,
                           points=points, value_label=value_label, fm=fm)
            if points:
                v = {"field": value_label}
                st.caption(tr("Each row is a point.") if measure.kind == "count" else
                           tr("Each row is a point, grey without a {field}.", **v) if measure.kind == "count_field" else
                           tr("Each row is a point, sized and coloured by its {field} ({scale}; grey: none).",
                              scale=known(theme.scale_said()), **v)
                           if not measure.additive else
                           tr("Each row is a point, sized by its {field} ({colour}: below zero).",
                              colour=known(maps.negative(circles)[1]), **v) if maps.below_zero(cells) else
                           tr("Each row is a point, sized by its {field}.", **v))
                show_sql(stmt, shown)
                return
            sized = (tr("Circles are sized by the {measure}.", measure=named) if measure.additive else
                     tr("Circles are sized by the rows, coloured by the {measure} ({scale}).",
                        measure=named, scale=known(theme.scale_said())))
            st.caption(f"{sized} " + tr("Zoomed out, nearby places are gathered; zoom in, or click a group, to split it."))
            show_sql(stmt, shown)


    def graph_view() -> None:
        """The rows as edges between nodes: the database groups them by pair, Graphviz lays them out."""
        if not chosen:
            st.info(tr("Pick a measure."), icon=":material/functions:")
            return
        m = chosen[0]
        label = measure_label(report, m)
        g = report.graph
        stmt = q.graph_edges(report, dialect, params, filters, m, columns_map=cmap)
        with spinner(tr("Running query…")):
            edges = fetch(place, stmt.sql, stmt.binds)
        truncated = len(edges) > q.MAX_EDGES
        edges = q.numbers(report, edges.head(q.MAX_EDGES), [m], ["yb_m"])
        nodes = len(set(edges["yb_source"].astype(str)) | set(edges["yb_target"].astype(str))) if len(edges) else 0
        subtitle = joined(tr("{nodes} nodes, {links} links", nodes=amount(nodes), links=amount(len(edges))), filtered())

        def named(of: Mapping[str, FieldDef]) -> pd.DataFrame:
            return edges.rename(columns={"yb_source": of[g.source].title, "yb_target": of[g.target].title,
                                      "yb_n": "rows", "yb_m": charts.measure_key(report, m), "yb_source_kind": "source kind",
                                      "yb_target_kind": "target kind", "yb_label": "label"})

        shown = named(report.own.field_map)  # a file's columns are the same in every language
        # Auto, one line, or a number of steps a line holds; the YAML's choice first.
        yaml_wrap = g.wrap or graphs.ONE_LINE
        wraps: list[int | str] = ["auto", graphs.ONE_LINE, *range(2, max(nodes, 2) + 1)]
        if yaml_wrap not in wraps:
            wraps.append(yaml_wrap)
        if st.session_state.get(f"{rid}:graph_wrap", yaml_wrap) not in wraps:  # a filter left fewer steps
            st.session_state.pop(f"{rid}:graph_wrap")

        def graph_tools(slot: Any) -> pd.DataFrame:  # its own keys: the Detail view, shown under it, has its format
            with slot.popover(ui.icon("wrap_text", tr("Steps per line")), help=tr("Steps per line, for a long chain"), type="tertiary"):
                st.selectbox(tr("Steps per line"), wraps, index=wraps.index(yaml_wrap), key=f"{rid}:graph_wrap", width=160,
                             format_func=lambda w: tr("Auto") if w == "auto" else tr("One line") if w == graphs.ONE_LINE else str(w),
                             help=tr("Auto: the line length that draws the graph largest in the card"), **KEEP)
            with slot.popover(ui.icon("decimal_increase", tr("Number format")), help=tr("Number format"), type="tertiary"):
                st.selectbox(tr("Separators"), list(NUMBER_STYLES), key=f"{rid}:graph_number_style", width=160,
                                 index=list(NUMBER_STYLES).index(fm.numbers or NumberFormat.style), **KEEP)
                st.number_input(tr("Decimals"), 0, MAX_DECIMALS, NumberFormat.decimals, key=f"{rid}:graph_decimals",
                                width=160, help=tr("None on a whole number"), **KEEP)
            return shown

        with st.container(border=True):
            # The download keeps English names; the table is for the page.
            table = named(fields).rename(columns={charts.measure_key(report, m): label, "rows": tr("Rows"), "source kind": tr("Source kind"),
                                          "target kind": tr("Target kind"), "label": tr("Label")})
            card_header(tr("{measure} by link", measure=label), subtitle, shown, "graph", st, graph_tools, view="Graph", table=table)
            number = NumberFormat(st.session_state.get(f"{rid}:graph_decimals", NumberFormat.decimals),
                                  st.session_state.get(f"{rid}:graph_number_style", fm.numbers or NumberFormat.style))
            g = g.model_copy(update={"wrap": st.session_state.get(f"{rid}:graph_wrap", yaml_wrap) or None})
            if truncated:
                st.warning(tr("More than {n} links: showing the {n} heaviest. Add a filter.", n=amount(q.MAX_EDGES)),
                           icon=":material/warning:")
            if not len(edges):
                st.info(tr("No link in the result."), icon=":material/hub:")
                return
            kinds = graphs.report_kinds(edges, report)
            st.graphviz_chart(graphs.dot(edges, g, kinds, graphs.weighted(edges, m), number), width="stretch",
                              height=FOCUS_CHART_HEIGHT if focus else graphs.HEIGHT)
            legend = graphs.legend_html(kinds)
            st.caption((legend + " · " if legend else "") + tr("Each link reads its {measure}; the thicker, the more.", measure=within(label)), unsafe_allow_html=True)
            show_sql(stmt, shown)


    def gantt_view() -> None:
        """The rows as bars in time, over what was planned."""
        g = report.gantt
        stmt = q.gantt_rows(report, dialect, params, filters, columns_map=cmap)
        with spinner(tr("Running query…")):
            df = fetch(place, stmt.sql, stmt.binds)
        truncated = len(df) > q.MAX_BARS
        df = df.head(q.MAX_BARS)
        bars = gantt.bars(df, report, times.now())
        subtitle = joined(tr("{bars} bars on {lines} lines", bars=amount(len(bars.rows)), lines=amount(len(bars.lines))), filtered())
        roles = {f"yb_{r}": getattr(g, r) for r in type(g).model_fields}
        spans, own = {c: fields[n] for c, n in roles.items() if n}, report.own.field_map
        shown = df.rename(columns={c: own[f.name].title for c, f in spans.items()})
        table = by_clock(df, spans).rename(columns={c: f.title for c, f in spans.items()})
        with st.container(border=True):
            card_header(tr("Schedule by {field}", field=fields[g.label].title), subtitle, shown, "gantt", st, view="Gantt", table=table,
                        dates={own[f.name].title: (f, None) for f in spans.values()})
            if truncated:
                st.warning(tr("More than {n} rows: showing the first {n} to start. Add a filter.", n=amount(q.MAX_BARS)),
                           icon=":material/warning:")
            if not len(bars.rows):
                st.info(tr("No bar to draw."), icon=":material/view_timeline:")
            else:
                colors = st.session_state.get(f"{rid}:colors", {}).get(g.color or charts.SERIES)
                chart_engine.show_gantt(bars, report, colors, height=FOCUS_CHART_HEIGHT if focus else None)
            if said := gantt.caption(bars, report):
                st.caption(said)
            show_sql(stmt, shown)


    def turn_page(step: int) -> None:
        st.session_state[f"{rid}:page"] = st.session_state.get(f"{rid}:page", 1) + step


    def move_column(col: str, step: int) -> None:
        key = f"{rid}:detail_cols"
        cols = list(st.session_state.get(key) or [])
        if col in cols and 0 <= (i := cols.index(col)) + step < len(cols):
            cols[i], cols[i + step] = cols[i + step], cols[i]
            st.session_state[key] = cols


    @st.fragment  # the pager, the page size, the sort and the columns rerun this card only, not the chart above
    def detail_view() -> None:
        if source.recheck:
            source.recheck(given)
        if st.session_state.get(f"{rid}:run"):  # *Run*, pressed in this card
            st.rerun(scope="app")
        with logs.context(report=rid, view="Detail"), asking.clock() if asking else source.clock(report, place):  # a fragment rerun calls this alone, outside show's context
            detail_rows()
        if source.drawn:
            source.drawn(rid)

    def detail_rows() -> None:
        page_key = f"{rid}:page"
        order_key, sorted_key = f"{rid}:order", f"{rid}:sorted"  # the sort keys; set by a header click
        refilter_key = f"{rid}:refilter"
        if st.session_state.pop(refilter_key, False):  # a search added a filter: it applies to the whole report
            st.rerun(scope="app")
        with st.container(border=True), shown_errors():
            header = st.container()
            # (field, descending) pairs, first one first, less the fields the YAML dropped.
            order = st.session_state[order_key] = [(f, bool(d)) for f, d in st.session_state.get(order_key, [])
                                                   if f in fields]
            size = st.session_state.get(f"{rid}:page_size", DEFAULT_PAGE_SIZE)  # its widget is on the pager line
            count_stmt = q.count(report, dialect, params, filters, columns_map=cmap)
            with spinner(tr("Counting rows…")):
                total = int(fetch(place, count_stmt.sql, count_stmt.binds)["n"].iloc[0])
            pages = max(1, -(-total // size))
            page = min(max(st.session_state.get(page_key, 1), 1), pages)  # a new filter can shrink the result
            st.session_state[page_key] = page
            stmt = q.detail(report, dialect, params, filters, order=order, limit=size, offset=(page - 1) * size, columns_map=cmap)
            with spinner(tr("Running query…")):
                df = fetch(place, stmt.sql, stmt.binds)

            def set_order(new: list[tuple[str, bool]]) -> None:
                st.session_state.update({order_key: new, page_key: 1})

            def add_key() -> None:
                if field := st.session_state.pop(f"{rid}:sort_add", None):
                    set_order([*order, (field, False)])

            def detail_tools(slot: Any) -> pd.DataFrame:
                sort_open = f"{rid}:sort_open"
                if st.session_state.pop(sorted_key, False):  # set from a header, out of sight: flag the button
                    st.html(PULSE_CSS.replace("KEY", key_class(sort_open)))
                with slot.popover(ui.icon("sort", tr("Sort"), len(order)),
                                  help=tr("Sort every row. Or click a column's arrows: a click sorts by that column "
                                  "alone, a Shift+click adds it to the sort."), type="tertiary",
                                  key=sort_open):  # keyed: stays open when its label changes
                    for i, (f, d) in enumerate(order):
                        line = st.container(horizontal=True, vertical_alignment="center", gap="small")
                        line.markdown(f"{i + 1}. {title(f)}", width="stretch")
                        line.button(tr("Descending") if d else tr("Ascending"), key=f"{rid}:sort_dir:{f}",
                                    icon=":material/arrow_downward:" if d else ":material/arrow_upward:",
                                    on_click=set_order, args=([(g, not e if g == f else e) for g, e in order],),
                                    help=tr("Click to reverse"), type="tertiary")
                        moved = [order[:i - 1] + [order[i], order[i - 1]] + order[i + 1:],
                                 order[:i] + order[i + 1:i + 2] + [order[i]] + order[i + 2:]]
                        line.button(ui.icon("keyboard_arrow_up", tr("Sort by it first")), key=f"{rid}:sort_up:{f}", disabled=i == 0,
                                    on_click=set_order, args=(moved[0],), help=tr("Sort by it first"), type="tertiary")
                        line.button(ui.icon("keyboard_arrow_down", tr("Sort by it later")), key=f"{rid}:sort_down:{f}",
                                    disabled=i == len(order) - 1, on_click=set_order, args=(moved[1],),
                                    help=tr("Sort by it later"), type="tertiary")
                        line.button(ui.icon("close", tr("Remove")), key=f"{rid}:sort_rm:{f}", help=tr("Remove"),
                                    on_click=set_order, args=([o for o in order if o[0] != f],), type="tertiary")
                    st.selectbox(tr("Then by") if order else tr("Sort by"), [f for f in fields if f not in dict(order)],
                                 index=None, format_func=title, placeholder=tr("Add a column"), key=f"{rid}:sort_add",
                                 on_change=add_key, width=240)
                    if order:
                        st.button(tr("Clear the sort"), icon=":material/close:", key=f"{rid}:sort_clear",
                                  on_click=set_order, args=([],), type="tertiary")
                cols_key = f"{rid}:detail_cols"
                shown = [f.name for f in fields.values() if f.visible and f.name in df.columns] or list(df.columns)
                # The picked columns in their order, which the arrows change. Set through the state, not `default`,
                # so the arrows can rewrite it; the columns of a result that changed are dropped.
                st.session_state[cols_key] = [c for c in st.session_state.get(cols_key, shown) if c in df.columns]
                with slot.popover(ui.icon("view_column", tr("Columns")), help=tr("Columns and their order"), type="tertiary"):
                    picked = st.multiselect(tr("Columns"), list(df.columns), format_func=title_of, key=cols_key,
                                            placeholder=tr("Pick the columns to show"), **KEEP)
                    if not picked:
                        st.caption(tr("No column picked: showing the default ones."))
                    for i, c in enumerate(picked):
                        line = st.container(horizontal=True, vertical_alignment="center", gap="small")
                        line.markdown(title_of(c), width="stretch")
                        line.button(ui.icon("arrow_upward", tr("Move left")), key=f"{rid}:col_up:{c}", help=tr("Move left"),
                                    disabled=i == 0, on_click=move_column, args=(c, -1), type="tertiary")
                        line.button(ui.icon("arrow_downward", tr("Move right")), key=f"{rid}:col_down:{c}", help=tr("Move right"),
                                    disabled=i == len(picked) - 1, on_click=move_column, args=(c, 1), type="tertiary")
                with slot.popover(ui.icon("decimal_increase", tr("Number format")), help=tr("Number format"), type="tertiary"):
                    st.selectbox(tr("Separators"), list(NUMBER_STYLES), key=f"{rid}:number_style", width=160,
                                 index=list(NUMBER_STYLES).index(fm.numbers or NumberFormat.style), **KEEP)
                    st.number_input(tr("Decimals"), 0, MAX_DECIMALS, NumberFormat.decimals, key=f"{rid}:decimals",
                                    width=160, help=tr("None on an integer column"), **KEEP)
                return df[picked or shown]

            def detail_files(offered: list[str], shown: pd.DataFrame) -> bool:
                """The files of every row, not of the page: read on the click, in one statement. Each says before it how many
                it has; one that is cut, in its name too. True: the page has fewer."""
                most, columns = export.max_rows(), list(shown.columns)
                kept = min(total, most)
                part = f"-first-{most}" if total > most else ""
                if part:
                    st.caption(trn("The first row of {total}", "The first {n} of {total} rows", most, total=amount(total)))
                rows = q.EveryRow(report, dialect, params, filters, most, columns, order, settled=total > most, columns_map=cmap)
                stmt = rows.statement()
                dates = {name: (f, None) for name, f in fields.items()}
                for fmt in offered:
                    write = functools.partial(export.render, fmt=fmt, sheet="detail", columns=dates, zone=report.time_zone)
                    name, kind = f"detail.{fmt}", known(export.LABELS[fmt])
                    label = (trn("{format}, first row", "{format}, first {n} rows", most, format=kind) if part else
                             trn("{format}, {n} row", "{format}, {n} rows", total, format=kind))
                    if source.whole:
                        file_button("detail", fmt, data(name, source.whole(given, place, rows, kept, report.cache, fmt, write)), label, part)
                        why, note = ui.last_click(rid, name)
                        if why:
                            st.error(without_links(why), icon=":material/error:")
                        elif note:
                            st.caption(note)
                        continue
                    if fmt == "XLSX" and kept * len(columns) > EAGER_XLSX_CELLS:
                        st.caption(tr("Excel: up to {n} cells here (rows × columns); take the CSV.", n=amount(EAGER_XLSX_CELLS)))
                        continue
                    # No file on a click here (``Source.deferred_downloads``): a first one prepares it, a second one takes it.
                    ready, asked = f"{rid}:{name}:ready", (fmt, stmt.sql, repr(sorted(stmt.binds.items())))
                    held = st.session_state.get(ready)
                    if not held or held[0] != asked:
                        st.session_state.pop(ready, None)
                        if not st.button(tr("Prepare {file}", file=label), key=f"{rid}:{name}:prepare",
                                         width="stretch"):
                            continue
                        held = st.session_state[ready] = (asked, None)  # kept: a source that cannot wait runs the page again
                    if held[1] is None:
                        try:
                            with spinner(tr("Running query…")):
                                held = st.session_state[ready] = (asked, write(fetch(place, stmt.sql, stmt.binds).head(most)))
                        except Exception:
                            del st.session_state[ready]
                            raise
                    file_button("detail", fmt, held[1], label, part)
                return len(shown) < kept

            page_rows = df  # with the columns not shown: a link may read them
            df = card_header(tr("Detail"), filtered(), df, "detail", header, detail_tools,
                             view="Detail", files=detail_files)
            number = NumberFormat(st.session_state.get(f"{rid}:decimals", NumberFormat.decimals),
                                  st.session_state.get(f"{rid}:number_style", fm.numbers or NumberFormat.style))

            def search(name: str, text: str) -> None:  # a search under a header: a filter on every row
                try:
                    add_filter(q.search_filter(fields[name], text, fm))
                except q.NotAllowed as e:
                    st.toast(f"{fields[name].title}: {without_links(str(e))}", icon=":material/error:")
                    return
                st.session_state[page_key] = 1
                st.session_state[refilter_key] = True  # the chart and the filter list are outside this fragment

            sort_table(by_clock(df, fields), {f.name: f.title for f in fields.values()}, order, key=f"{rid}:table",
                       on_sort=lambda new: st.session_state.update({order_key: new, page_key: 1, sorted_key: True}),
                       height=FOCUS_TABLE_HEIGHT if focus else "560px", fm=fm,
                       signs={f.name: fm.sign(f.currency) for f in fields.values() if f.currency},
                       number=number, integers={f.name for f in fields.values() if f.type is FieldType.INTEGER},
                       searches={c: known(SEARCH_HINTS[fields[c].type]) for c in df.columns
                                 if c in fields and fields[c].filterable}, on_search=search,
                       links={c: (links.words(report, c, to), links.hrefs(report, c, to, page_rows, source.framed))
                              for c, to in links.targets(report, reports, df.columns).items()} if linked else None)
            pager = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="center")
            pager.selectbox(tr("Rows per page"), PAGE_SIZES, index=PAGE_SIZES.index(DEFAULT_PAGE_SIZE), width=130,
                            format_func=lambda n: tr("{n} / page", n=n), label_visibility="collapsed",
                            key=f"{rid}:page_size", on_change=lambda: st.session_state.update({page_key: 1}), **KEEP)
            pager.button(ui.icon("chevron_left", tr("Previous page")), help=tr("Previous page"), key=f"{rid}:prev", disabled=page <= 1,
                         on_click=turn_page, args=(-1,), type="tertiary")
            pager.markdown(tr("Page **{page}** of {pages}", page=amount(page), pages=amount(pages)))
            pager.button(ui.icon("chevron_right", tr("Next page")), help=tr("Next page"), key=f"{rid}:next", disabled=page >= pages,
                         on_click=turn_page, args=(1,), type="tertiary")
            pager.caption(trn("{n} row found", "{n} rows found", total))
            show_sql(stmt, df)


    if "Chart" in modes or "Pivot" in modes:
        with shown_errors(), logs.context(view="+".join(m for m in modes if m in ("Chart", "Pivot"))):
            aggregate_views()
    if "Map" in modes:
        with shown_errors(), logs.context(view="Map"):
            map_view()
    if "Graph" in modes:
        with shown_errors(), logs.context(view="Graph"):
            graph_view()
    if "Gantt" in modes:
        with shown_errors(), logs.context(view="Gantt"):
            gantt_view()
    if "Detail" in modes:
        st.html(f'<div id="{DETAIL}" tabindex="-1"></div>')  # where the link beside *View* leads, the keyboard with it
        detail_view()
    if asking:
        asking.whole = False  # from here on, the detail alone runs again
    if source.auto_refresh:
        source.auto_refresh(f"{rid}:page_run", every)
