"""The Dashboards page: a grid of charts, each a report seen through a saved view (see ``dashboards.py``).

Above the grid, the dashboard's settings (period, grain) and variables, for every chart; on each chart, its own
(:material/tune:), over the dashboard's. The page keeps them per dashboard file, and starts over when the file changes
or with *Reset*.

*New dashboard* and *Edit* open the editor (``dashboard_editor``) above the charts: it adds, moves, sizes and removes
them, and the chart selected in it shows its settings. *Save* writes the file where the board edits its files
(``yamlboard run --edit``), else the board's storage keeps it for its author (``yamlboard run --store``, with a
sign-in), who may share it with everyone as their profile lets them, else it is downloaded.

The grid is drawn whole first, each cell's title and a slot of the chart's height; the cells' queries then run
side by side (a DuckDB file's one at a time, see ``engine.run``), and each chart fills its slot as its result
comes. Drawn cell after cell, the page grew one chart at a time, each waiting for the queries above it.
"""

from __future__ import annotations

import contextlib
import threading
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import streamlit as st
from streamlit.delta_generator import DeltaGenerator
from streamlit.errors import StreamlitAPIException
from streamlit.runtime.scriptrunner import ScriptRunContext, add_script_run_ctx, get_script_run_ctx

from yamlboard import (
    board,
    chart_engine,
    chart_table,
    charts,
    dashboard_editor,
    dashboard_figures,
    dashboards,
    drafts,
    editing,
    embedding,
    first_screen,
    formats,
    gantt,
    graphs,
    html_dashboard,
    html_file,
    html_report,
    kept_dashboards,
    kpi,
    logs,
    mailing_form,
    mailings,
    maps,
    on_request,
    propose_dialog,
    report_editor,
    report_state,
    report_view,
    settings,
    theme,
    times,
    ui,
    unsaved,
    url_state,
)
from yamlboard import query as q
from yamlboard.board import (
    REPORT_PAGE,
    as_of,
    asked_mailings,
    cancel,
    changed,
    dashboards_dir,
    db_error,
    fetch,
    for_cells,
    held_rights,
    hidden_reports,
    newer,
    not_here,
    person,
    posts_to,
    reader_values,
    recorded_dashboard,
    refused_dashboard,
    refused_request,
    resolved_columns,
    sends_dashboards,
    shown_errors,
    stands_at,
    storage,
    workspace,
)
from yamlboard.charts import measure_label
from yamlboard.dashboards import Cell, Dashboard, DashboardError, Plan, Settings, Variable
from yamlboard.dialects import Dialect
from yamlboard.engine import DB_ERRORS, abandoned_when
from yamlboard.i18n import known, later, tr, trn, within
from yamlboard.i18n import number as amount  # `number` is a format there
from yamlboard.plain_text import without_links
from yamlboard.schema import ChartType, Grain, Report
from yamlboard.sort_table import NumberFormat
from yamlboard.sources import dialect_at
from yamlboard.store import Action, Conflict, Entry, Stored, StoreError, may

UPLOADED = "\0opened"  # the option of a dashboard opened from the reader's disk; no file is named so
WORKERS = 4  # the cells' queries running at once; a DuckDB file's still run one at a time (engine.run)
KEEP = {"persist_state": "session"}  # kept while the Reports page is shown
CUSTOM = settings.CUSTOM
HEIGHT_STEPS = (150, 200, 250, 320, 400, 500, 600, 800, 1000, 1200)  # within dashboards.HEIGHTS


UNSET = "\0unset"  # a choice left to the next level down: a selectbox shows a None option as no choice at all


def unset(v: Any) -> Any:
    return None if v == UNSET else v


def period_name(n: str, unset_label: str) -> str:
    return unset_label if n == UNSET else tr("Custom dates") if n == CUSTOM else times.period_name(n)


def grain_name(g: Grain | str, unset_label: str) -> str:
    return unset_label if g == UNSET else charts.grain_name(g).capitalize()


def chart_name(c: ChartType | str) -> str:
    return tr("As the view") if c == UNSET else charts.chart_name(c)

FRAMED = embedding.framed()  # alone in another application's page: the dashboard its address names, to read
ws = workspace()
if dashboards_dir() is None:
    st.info(tr("No folder of reports yet: import one on the Reports page."), icon=":material/folder_open:")
    st.stop()
found, errors = board.dashboard_files()
if not FRAMED:
    report_editor.sync_unsaved()
hidden = hidden_reports()  # access.yml: the reports this reader may not see
if editing.enabled() and not FRAMED:  # whoever edits the files reads them: a chart left out here would be lost by saving
    hidden = set()
# A dashboard drawing only such reports is not listed: it would show its name and an empty grid.
by_label = {d.label: d for d in found if not d.cells or any(c.report not in hidden for c in d.cells)}
for d in found:
    if d.label not in by_label and d.label == st.query_params.get("dashboard"):
        refused_dashboard(d.label)
state = st.session_state
kept_by_name: dict[str, Entry] = {}  # the dashboards of the storage: this person's, and the shared ones
kept_down = ""
if (kept := storage()) is not None and kept.keeps_dashboards:
    try:
        entries = kept.dashboards(person())
        kept_by_name = kept_dashboards.options(entries, person(), hidden, ws.reports, by_label)
        named = {r for e in entries for r in e.reports}  # nothing hidden: what the address may name
        for name, entry in kept_dashboards.options(entries, person(), (), named, by_label).items():
            if name == st.query_params.get("dashboard") and entry not in kept_by_name.values():
                refused_dashboard(entry.name, entry.id)
    except StoreError as e:
        kept_down = str(e)


def show_opened(text: str | bytes, name: str) -> None:
    """Show a dashboard that is in no file of the dashboards' directory: opened from a disk, or just made."""
    try:
        state["dashboard_opened"] = dashboards.load(text, name=name)
    except DashboardError as e:
        state["dashboard_msg"] = f"{name}: {e}"
        return
    state["dashboard_json"] = text
    state["dashboard"] = UPLOADED


def open_file() -> None:
    """Read an uploaded dashboard, show it, then clear the uploader."""
    upload = state.get(f"dashboard_file:{state.get('dashboard_upload', 0)}")
    state["dashboard_upload"] = state.get("dashboard_upload", 0) + 1
    if upload is not None:
        show_opened(upload.getvalue(), upload.name.removesuffix(".json"))


def make(doc: dict) -> None:
    """Show the dashboard just made, then clear the form's files for the next one."""
    show_opened(settings.dumps(doc), doc["name"])
    state["new_dashboard_upload"] = state.get("new_dashboard_upload", 0) + 1


def start(d: Dashboard | None, kept: Stored | None = None) -> None:
    """Edit ``d``, the ``kept`` one of the storage, or a new dashboard."""
    state["dashboard_from"] = choice if d else None
    try:
        if kept is not None:
            drafts.take_kept(kept, hidden)  # by then, those of the dashboard on screen
        elif d is None:
            drafts.new()
        else:
            drafts.take(d)
    except (editing.EditError, OSError, DashboardError) as e:
        state["dashboard_msg"] = tr("This dashboard cannot be edited: {why}", why=plain(str(e)))


def start_proposal(d: Dashboard) -> None:
    """Change ``d`` as it is on the repository's main branch, to propose it."""
    state["dashboard_from"] = choice
    try:
        drafts.take_proposal(d)
    except propose_dialog.Refused as e:
        state["dashboard_msg"] = tr("No change can be proposed: {why}.", why=e)


opened: Dashboard | None = state.get("dashboard_opened")
draft = None if FRAMED else drafts.current()
if FRAMED and (named := st.query_params.get("dashboard")) not in by_label:
    not_here("dashboard")
with st.sidebar:  # not shown in a frame
    st.header(board.title(), anchor=False)
    if errors and not FRAMED:
        with st.expander(trn("{n} dashboard not loaded", "{n} dashboards not loaded", len(errors)), icon=":material/error:"):
            for err in errors.values():
                st.caption(err)
    if kept_down:
        st.caption(tr(":material/cloud_off: {why} Personal and shared dashboards are not listed.", why=kept_down))
    options = [*by_label, *kept_by_name] + ([UPLOADED] if opened else [])
    # Whether the draft can be saved: in the storage, or in a file. Else it is downloaded.
    writes = draft is not None and (drafts.keeper(draft) is not None or editing.enabled())
    if draft:
        st.caption(tr("Editing a dashboard: propose it or close it to open another one.") if draft.proposal or (
                       propose_dialog.enabled() and not writes) else
                   tr("Editing a dashboard: save it or close it to open another one.") if writes else
                   tr("Editing a dashboard: download it or close it to open another one."))

    def listed(o: str) -> str:
        return tr("{name} (not saved)", name=opened.name) if o == UPLOADED and opened else o

    if options and not draft and not FRAMED and state.get("dashboard") not in options and (
            st.query_params.get("dashboard") not in map(listed, options)):
        state["dashboard"] = options[0]
        with contextlib.suppress(StreamlitAPIException):  # already the list's to write: it does, as its choice changes
            gone = "dashboard" in st.query_params
            st.query_params["dashboard"] = listed(options[0])
            if gone:  # the list reads the address as it was when the run began, and would clear the name it does not know
                state["dashboard_link"] = [tr("the dashboard it names, which is not here: this is another one")]
                for k in [k for k in st.query_params if url_state.is_dashboard_key(k)]:
                    del st.query_params[k]  # set on that one
                st.rerun()
    # No option is the default: Streamlit leaves a default out of the address, which would open another dashboard once one
    # comes before it in the list.
    choice = named if FRAMED else None if draft else st.selectbox(
        tr("Dashboard"), options, None, key="dashboard", bind="query-params", format_func=listed) if options else None
    st.html('<style>.st-key-dashboard button[aria-label="Clear value"] { display: none; }</style>')  # there is always one open
stored = draft.kept if draft else None  # the storage's dashboard on screen, as it was read
unread = ""
if choice in kept_by_name:
    try:
        stored = kept.dashboard(person(), kept_by_name[choice].id)
        dashboard = kept_dashboards.load(stored)
    except (StoreError, DashboardError) as e:
        dashboard, unread = None, tr("This dashboard does not open: {why}", why=kept_dashboards.as_text(str(e)))
else:
    dashboard = (draft.dashboard if draft else opened if choice == UPLOADED else by_label.get(choice) if choice
                 else None)


def plain(text: str) -> str:
    """``text`` of the dashboard, for Markdown: as it is from a file, which whoever maintains the reports wrote; as plain
    text from the storage, where anyone may have."""
    return kept_dashboards.as_text(text) if stored or (draft and draft.personal) else text


# What this reader is not told of: the charts of reports they may not see, and the filters and colours only these have.
left_out, only_theirs = 0, frozenset()
if dashboard:
    if stored:
        hidden = hidden | kept_dashboards.hidden_in((c.report for c in dashboard.cells), stored.entry, person(), hidden, ws.reports)
    if draft:  # a right gained meanwhile does not add a chart to the layout being edited
        hidden = hidden | draft.hidden
    whole = len(dashboard.cells)
    dashboard, only_theirs = kept_dashboards.without(dashboard, hidden, ws.reports)
    left_out = whole - len(dashboard.cells)

# --- the page's state of this dashboard: its settings, filters and layout, as the reader changes them ----------
P = drafts.prefix(dashboard) if dashboard else ""


def reset() -> None:
    for k in [k for k in state if isinstance(k, str) and k.startswith(P)]:
        del state[k]


if draft and state.get("dashboard_edited") is not draft:
    state["dashboard_edited"] = draft
    reset()  # the editor starts from the file: a period picked to read the dashboard is not written in it


def cells_now() -> dict[int | str, Cell]:
    """The dashboard's charts by key, with those added on the page, their titles and their views as changed there."""
    out: dict[int | str, Cell] = {c.key: c for c in dashboard.cells}
    for key, added in state.get(P + "added", {}).items():
        out[key] = Cell(added["report"], view=added.get("view") or {}, key=key,
                        settings=dashboards.read_settings(added.get("settings")),
                        raw={k: v for k, v in added.items() if v and k in ("report", "view")})
    changed, titles = state.get(P + "views", {}), state.get(P + "titles", {})
    return {k: dashboards.with_view(c, titles.get(k, c.title), changed.get(k, {})) if k in changed or k in titles else c
            for k, c in out.items()}


by_key = cells_now() if dashboard else {}


def cell_report(c: Cell) -> Report | None:
    report = ws.reports.get(c.report or "")
    return report if report is not None and report.active and not c.error else None


def clock(cell: Cell) -> Callable[[], datetime | None] | datetime | None:
    """What stands for now in the periods of a cell's report, the same for its titles, its queries and its chart (``times.holding``)."""
    if (report := cell_report(cell)) is None:
        return None
    return request(cell, report).state.at if report.on_request else lambda: stands_at(ws.url(report), report.cache)


requests: dict[int | str, on_request.Chart] = {}


def request(cell: Cell, report: Report) -> on_request.Chart:
    """Of a chart whose report runs on request, the same all along this run of the page."""
    if cell.key not in requests:
        name = f"dashboard:{dashboard.label}:c{cell.key}"
        requests[cell.key] = on_request.Chart(name, on_request.begin(name, report, ws.url(report), stands_at), cancel)
    return requests[cell.key]


def title_of(c: Cell) -> str:
    report = ws.reports.get(c.report or "")
    return c.title or (report.title if report else c.report) or tr("Chart")


def view_flag(c: Cell, report: Report, name: str) -> bool:
    """One of a cell's ``dashboards.FLAGS`` before its own settings: the dashboard's, else its view's."""
    shared = getattr(dashboard.settings, name)
    if shared is not None:
        return shared
    return bool(c.view.get(name, getattr(report.view, name)))


def is_date(name: str) -> bool:
    """The variable is on a date field (in the first report that has it): one date picker, not a list of values."""
    for c in by_key.values():
        if (report := cell_report(c)) is not None and (f := report.field_map.get(name)) is not None and f.filterable:
            return f.type.temporal
    return False


def days_of(values: Sequence[Any]) -> tuple[date, ...]:
    """A date variable's days as a file writes them (ISO text) or the picker holds them; none unless two."""
    days = []
    for v in values:
        if not isinstance(v, str | date):  # an open end, a number: no picker's
            return ()
        try:
            days.append(v if isinstance(v, date) else times.parse_date(v) if times.is_day(v) else
                        times.parse_timestamp(v).date())
        except ValueError:  # not a day: the variable is not filtered, as one with a single day is
            return ()
    return tuple(days) if len(days) == 2 and days[0] <= days[1] else ()


def init() -> None:
    """The dashboard's state as its file says it, for what the page does not hold yet."""
    d = dashboard
    today = times.today(board.zone())
    state.setdefault(P + "only_theirs", only_theirs)
    state.setdefault(P + "columns", d.columns)
    state.setdefault(P + "height", d.height)
    state.setdefault(P + "layout", [[c.key, c.width, c.height or d.height] for c in d.cells])
    state.setdefault(P + "period", d.settings.period or UNSET)
    state.setdefault(P + "dates", d.settings.dates or (today - timedelta(days=30), today))
    state.setdefault(P + "grain", d.settings.grain or UNSET)
    state.setdefault(P + "vars", [v.field for v in d.variables])
    state.setdefault(P + "colors", {f: dict(c) for f, c in d.colors.items()})
    for v in d.variables:
        state.setdefault(P + f"var:{v.field}", days_of(v.values) if is_date(v.field) else list(v.values))
    for c in by_key.values():
        k, own = P + f"c{c.key}:", c.settings
        state.setdefault(k + "period", own.period or UNSET)
        state.setdefault(k + "dates", own.dates or state[P + "dates"])
        state.setdefault(k + "grain", own.grain or UNSET)
        state.setdefault(k + "chart", own.chart or UNSET)
        if (report := cell_report(c)) is not None:
            for flag in dashboards.FLAGS:
                mine = getattr(own, flag)
                state.setdefault(k + flag, view_flag(c, report, flag) if mine is None else mine)


def follow_link() -> None:
    """The dashboard as the address asks for it, read once a session: past that, the address follows the page (``write_address``)."""
    if "dashboard_read" in state or draft or choice == UPLOADED:
        return
    state["dashboard_read"] = True
    asked = {k: st.query_params[k] for k in st.query_params if url_state.is_dashboard_key(k)}
    if not asked:
        return
    link = url_state.read_dashboard(asked, {v.field: next((
        r for c in by_key.values() if (r := cell_report(c)) is not None and (f := r.field_map.get(v.field)) and f.filterable), None)
        for v in dashboard.variables})
    if link.period:
        state[P + "period"] = UNSET if link.period == url_state.NONE else link.period
    if link.dates:
        state[P + "dates"] = link.dates
    if link.grain:
        state[P + "grain"] = UNSET if link.grain == url_state.NONE else Grain(link.grain)
    for name, values in link.values.items():
        state[P + f"var:{name}"] = days_of(values) if is_date(name) else values
    if link.skipped:
        state["dashboard_link"] = link.skipped


def write_address() -> None:
    """The address follows the period, the grain and the filters: a copied link opens the dashboard as it is shown. A frame's is
    only read, as a report's."""
    if FRAMED:
        return
    wanted = {} if draft or choice == UPLOADED else url_state.write_dashboard(dashboard.settings, shared(), dashboard.variables, variables())
    for k in [k for k in st.query_params if url_state.is_dashboard_key(k) and k not in wanted]:
        del st.query_params[k]
    for k, v in wanted.items():
        if st.query_params.get(k) != v:
            st.query_params[k] = v


def dates_of(key: str) -> tuple | None:
    picked = state.get(key) or ()
    return (picked[0], picked[1]) if len(picked) == 2 else None  # a range being picked has one date


def shared() -> Settings:
    """The dashboard's settings as the page shows them."""
    period = unset(state[P + "period"])
    return Settings(period, dates_of(P + "dates") if period == CUSTOM else None, unset(state[P + "grain"]),
                    *(getattr(dashboard.settings, k) for k in ("chart", *dashboards.FLAGS)))


def own(c: Cell) -> Settings:
    """A chart's own settings as the page shows them; a flag changed to what its view has is not the chart's own. A
    chart the page cannot draw offers none to change: they are the file's."""
    if (report := cell_report(c)) is None:
        return c.settings
    k = P + f"c{c.key}:"
    period = unset(state.get(k + "period", UNSET))
    flags = {f: getattr(c.settings, f) for f in dashboards.FLAGS}
    for f, mine in flags.items():
        if (v := state.get(k + f)) is not None and v != mine:
            flags[f] = None if v == view_flag(c, report, f) else v
    return Settings(period, dates_of(k + "dates") if period == CUSTOM else None, unset(state.get(k + "grain", UNSET)),
                    unset(state.get(k + "chart", UNSET)), **flags)


def variables() -> list[Variable]:
    """The variables as the page shows them; one not changed, as the file writes it."""
    given = {v.field: v for v in dashboard.variables}
    out = []
    for f in state[P + "vars"]:
        dated = is_date(f)
        v = given.get(f, Variable(f))
        values = days_of(state.get(P + f"var:{f}") or ()) if dated else tuple(state.get(P + f"var:{f}") or ())
        out.append(v if values == (days_of(v.values) if dated else v.values) else replace(v, values=values))
    return out


def layout() -> list[Cell]:
    """The cells as the page lays them out: their order, width and height."""
    columns = state[P + "columns"]
    return [replace(by_key[k], width=min(w, columns), height=h) for k, w, h in state[P + "layout"] if k in by_key]


def as_shown(name: str = "") -> str:
    """The dashboard as the page shows it, to save, under another ``name`` when one is given."""
    cells = [replace(c, settings=own(c)) for c in layout()]
    named = replace(dashboard, name=name or (state.get(P + "name") or "").strip() or dashboard.name,
                    description=(state.get(P + "description", dashboard.description) or "").strip())
    return settings.dumps(dashboards.dump(named, cells, state[P + "columns"], state[P + "height"], shared(),
                                          variables(), state[P + "colors"]))


def palette() -> dict[str, dict[str, str]]:
    """Each value's colour on every chart: the dashboard's, else the first chart's that sets one (grid order)."""
    return dashboards.palette([(c, r) for c in layout() if (r := cell_report(c)) is not None], state[P + "colors"])


def forget() -> None:
    """Leave the editor: the dashboard as it is kept again."""
    reset()
    if stored:
        show(stored.entry)
    elif (name := state.get("dashboard_from")) in by_label or name in kept_by_name:
        state["dashboard"] = name
    drafts.stop()
    state.pop("dashboard_conflict", None)


def show(entry: Entry) -> None:
    """Open a dashboard of the storage, by the name the list gives it now."""
    try:
        named = kept_dashboards.options(kept.dashboards(person()), person(), hidden, ws.reports, by_label)
    except StoreError:
        return
    if name := next((n for n, e in named.items() if e.id == entry.id), None):
        state["dashboard"] = name
    else:  # no longer theirs to see
        state.pop("dashboard", None)


def keep(name: str, copy: bool) -> None:
    """Save in the storage."""
    try:
        entry = drafts.keep(drafts.keeper(draft), draft, as_shown(name), hidden,
                            only_theirs | state.get(P + "only_theirs", frozenset()), copy)
    except Conflict as e:
        state["dashboard_conflict"] = str(e).rstrip(".")
        return
    except StoreError as e:
        state["dashboard_msg"] = tr("Not saved: {why} Your changes are still here.", why=e)
        return
    forget()
    show(entry)
    state["dashboard_saved"] = tr("Saved: everyone sees the change") if entry.shared else tr("Saved in your dashboards")


def change(action: Action) -> None:
    """Share the dashboard on screen, stop sharing it, or delete it. The storage logs who did."""
    entry = stored.entry
    try:
        if action is Action.DELETE:
            changed(action, lambda: kept.delete_dashboard(person(), entry.id, entry.version), entry)
        else:
            changed(action, lambda: kept.share(person(), entry.id, action is Action.SHARE, entry.version), entry)
    except StoreError as e:
        state["dashboard_msg"] = str(e)
        return
    show(entry)
    state["dashboard_saved"] = {Action.SHARE: tr("Shared with everyone"), Action.UNSHARE: tr("No longer shared"),
                                Action.DELETE: tr("Deleted")}[action]


def save(copy: bool = False) -> None:
    """Write the dashboard as the page shows it, and show it from its file; what went wrong is said, nothing is lost."""
    name = (state.get(P + "name") or "").strip()
    if not name:
        state["dashboard_msg"] = tr("Not saved: give the dashboard a title.")
        return
    if copy:
        name = tr("{name} (copy)", name=name)  # not in the page's state: a write that fails is tried again
    if drafts.keeper(draft):
        keep(name, copy)
        return
    try:
        file = drafts.save(draft, name, as_shown(name), copy)
    except editing.Changed as e:
        state["dashboard_conflict"] = str(e)
        return
    except (editing.EditError, OSError) as e:
        state["dashboard_msg"] = tr("Not saved: {why}", why=e)
        return
    forget()
    label = next((d.label for d in dashboards.load_dir(dashboards_dir())[0] if d.file == file), None)
    if label:
        state["dashboard"] = label
    state["dashboard_saved"] = tr("Saved in {file}", file=f"{dashboards_dir().name}/{file}")


def place(key: int | str, width: int = 1, height: int | None = None) -> None:
    """A chart after the others, and selected."""
    state[P + "layout"] = [*state[P + "layout"], [key, min(width, state[P + "columns"]), height or state[P + "height"]]]
    state[P + "selected"] = key


if dashboard:
    follow_link()
    init()
    if draft and (sent := state.pop(drafts.INCOMING, None)):  # from Send to dashboard
        for new in sent:
            key = f"{dashboard_editor.NEW}{uuid.uuid4().hex[:12]}"
            state[P + "added"] = {**state.get(P + "added", {}), key: new}
            if new["title"]:
                state[P + "titles"] = {**state.get(P + "titles", {}), key: new["title"]}
            place(key)
        by_key = cells_now()
        init()

# The title line: the dashboard's name, then its tools as icons, as on the Reports page.
head = st.container(horizontal=True, vertical_alignment="center")
if dashboard:
    st.set_page_config(page_title=f"{dashboard.name} · {theme.current().title}")
head.title(plain(dashboard.name) if dashboard and not draft else tr("Edit the dashboard") if draft and dashboard.cells else
           tr("New dashboard") if draft else tr("Dashboards"), anchor=False, width="content")
tools = head.container(horizontal=True, width="content", gap="small", vertical_alignment="center")
if saved := state.pop("dashboard_saved", None):
    st.toast(saved, icon=":material/check:")
if msg := state.pop("dashboard_msg", None):
    st.error(msg, icon=":material/error:")
if skipped := state.pop("dashboard_link", None):
    st.warning(tr("Left out of the link, not valid for this dashboard:") + "\n" + "\n".join(f"- {kept_dashboards.as_text(s)}" for s in skipped),
               icon=":material/link_off:")
LEFT_OUT = " " + tr("Charts of reports you may not open are not in the file.") if held_rights() is not None else ""
if dashboard and not draft and not FRAMED:
    changes = stored is None or may(person(), Action.CHANGE, stored.entry)
    proposes = not stored and choice != UPLOADED and dashboard.file and propose_dialog.enabled()
    if proposes:
        tools.button(tr("Propose a change"), icon=":material/rate_review:", key="dashboard:propose", on_click=start_proposal, args=(dashboard,),
                     help=tr("Change this dashboard and send it for review: nothing changes on the board before it is accepted"))
    tools.button(tr("Edit") if changes else tr("Edit a copy"), icon=":material/edit:", key="dashboard:edit", on_click=start,
                 args=(dashboard, stored), help=tr("Add, move, size and remove its charts, and change what each one shows") if changes
                 else tr("Make a personal dashboard from this one: only its owner or an admin changes the shared one"))
    if stored:
        entry = stored.entry
        if may(person(), Action.UNSHARE if entry.shared else Action.SHARE, entry):
            with tools.popover(ui.icon("group", tr("Sharing")), type="tertiary", help=tr("Who sees this dashboard")):
                st.markdown(tr("Once shared, it is in the list of everyone who may open this board. Each sees only the reports and the "
                            "rows they may see; the values picked in its filters and colours show to all.") if not entry.shared
                            else tr("Only its owner will see it."))
                st.button(tr("Stop sharing") if entry.shared else tr("Share with everyone"), key="dashboard:share", type="primary",
                          on_click=change, args=(Action.UNSHARE if entry.shared else Action.SHARE,))
        if may(person(), Action.DELETE, entry):
            with tools.popover(ui.icon("delete", tr("Delete")), type="tertiary", help=tr("Delete this dashboard")):
                st.markdown(tr("It is deleted for everyone, and cannot be brought back: download it first to keep it.")
                            if entry.shared else tr("It cannot be brought back: download it first to keep it."))
                st.button(tr("Yes, delete it"), key="dashboard:delete", type="primary", on_click=change, args=(Action.DELETE,))
    people, posts = sends_dashboards(), posts_to() if kept_dashboards.open_to_all(dashboard, ws.reports) else ()
    if (stored or dashboard.file) and (people is not None or posts):
        mailing_form.show(tools, asked_mailings(kept), person(), stored.entry.id if stored else mailings.FILE + dashboard.file,
                          dashboard.name, stored is None or stored.entry.shared, people, posts)
    tools.download_button(ui.icon("download", tr("Download this dashboard")), as_shown(), f"{dashboard.name}.json", "application/json",
                          on_click="ignore", type="tertiary", key="dashboard:save",
                          help=tr("Download this dashboard as it is shown: its settings, filters and layout. Put the file"
                                  " in `{folder}/`, in the reports' directory, to list it here for everyone (in "
                                  "place of its old file, to change that one).", folder=dashboards_dir().name) + LEFT_OUT)
# The HTML page's button, filled last, with what the charts read. None in a frame, whose dashboard has no download.
page_slot = tools.container(width="content") if dashboard and not draft and not FRAMED else None
if not draft and not FRAMED:
    tools.button(tr("New dashboard"), icon=":material/add:", key="dashboard:new", on_click=start, args=(None,),
                 type="secondary" if dashboard else "primary")
    with tools.popover(ui.icon("folder_open", tr("Open a dashboard")), help=tr("Open a dashboard file, or make one from saved views"),
                       type="tertiary"):
        st.file_uploader(tr("Open a dashboard file"), type=["json"], on_change=open_file,
                         key=f"dashboard_file:{state.get('dashboard_upload', 0)}",
                         help=tr("Its views must be written in: a file opened from your disk cannot point at others."))
        st.divider()
        st.caption(tr("Or make one from views saved with :material/bookmark: on the Reports page, in the order of the "
                   "grid: row by row."))
        name = st.text_input(tr("Title"), drafts.new_name(), key="new_dashboard:name")
        columns = st.number_input(tr("Charts per row"), 1, dashboards.MAX_COLUMNS, dashboards.DEFAULT_COLUMNS,
                                  key="new_dashboard:columns")
        views = st.file_uploader(tr("Saved views"), type=["json"], accept_multiple_files=True,
                                 key=f"new_dashboard:views:{state.get('new_dashboard_upload', 0)}")
        doc, skipped = dashboards.skeleton(name.strip() or drafts.new_name(),
                                           [(f.name, f.getvalue()) for f in views or []], int(columns))
        for s in skipped:
            st.caption(f":material/warning: {s}")
        st.button(tr("Make the dashboard"), icon=":material/dashboard:", type="primary", disabled=not doc["cells"],
                  on_click=make, args=(doc,), key="new_dashboard:make")
if unread:
    st.error(unread, icon=":material/error:")
    st.stop()
if dashboard is None:
    st.info(tr("No dashboard yet. Press **New dashboard**, then drag your reports onto it."), icon=":material/dashboard:")
    st.stop()
if dashboard.description and not draft:
    st.caption(plain(dashboard.description))
if stored:
    st.caption(kept_dashboards.as_text(kept_dashboards.about(stored.entry)))
    if draft and left_out:
        st.caption(trn("{n} chart of a report you may not open is not shown here. Saving keeps it.",
                       "{n} charts of reports you may not open are not shown here. Saving keeps them.", left_out))
if draft and draft.proposal:
    propose_dialog.about(draft.proposal)
    if left_out:
        st.caption(trn("{n} chart you cannot see is not shown here. Your proposal keeps it.",
                       "{n} charts you cannot see are not shown here. Your proposal keeps them.", left_out))
if draft and draft.left_out:
    st.caption(trn("{n} chart of the shared dashboard is not in your copy: you may not open its report, or it is gone.",
                   "{n} charts of the shared dashboard are not in your copy: you may not open their reports, or they are gone.",
                   draft.left_out))


def filter_fields() -> dict[str, str]:
    """The fields a variable can be on: those a chart's report filters on, by name, with their label."""
    return dashboards.filter_titles(r for c in by_key.values() if (r := cell_report(c)) is not None)


def values_of(name: str) -> list[Any]:
    """What a variable offers: its field's values in each report that has it, over the dashboard's period."""
    found: set[Any] = set()
    seen: set[str] = set()
    for c in by_key.values():
        report = cell_report(c)
        if report is None or report.on_request or report.id in seen or not (f := report.field_map.get(name)) or not f.filterable:
            continue
        seen.add(report.id)
        try:
            with times.holding(clock(c)):
                p = dashboards.plan(c, report, shared())
                params = q.coerce_parameters(report, p.raw_params, reader_values())
                place = q.place(report, ws.url(report), params)
                with logs.context(report=report.id, dashboard=dashboard.name, dashboard_id=stored and stored.entry.id):
                    stmt = q.distinct_values(report, dialect_at(place), params, name,
                                             [p.period_filter] if p.period_filter and p.period_filter.field != name else [],
                                             limit=dashboards.VALUES_LIMIT,
                                             columns_map=resolved_columns(place, report.own.model_dump_json(), params))
                    values = fetch(place, stmt.sql, stmt.binds, report.cache)[name].tolist()
            found |= {v for v in values if not pd.isna(v)}
        except (q.InvalidParameters, q.NotAllowed, q.ColumnMismatch, *DB_ERRORS):
            continue
    found |= set(state.get(P + f"var:{name}") or ())  # a value picked stays, though no longer in the data
    return sorted(found, key=str)


# --- the editor, above the charts -------------------------------------------------------------------------------

def kind_of(c: Cell, report: Report) -> str:
    """The chart a cell draws, for its icon; none for a map or a schedule."""
    p = dashboards.plan(c, report, own(c).over(shared()))
    return p.kind.value if p.mode == "Chart" else ""


def set_columns() -> None:
    columns = state[P + "columns"]
    state[P + "layout"] = [[k, min(w, columns), h] for k, w, h in state[P + "layout"]]


def set_height() -> None:
    old, new = state.get(P + "height_was", dashboard.height), state[P + "height"]
    state[P + "layout"] = [[k, w, new if h == old else h] for k, w, h in state[P + "layout"]]  # the cells left default


def put_back() -> None:
    k = unset(state.pop(P + "put_back", UNSET))
    if k is not None:
        place(k, by_key[k].width, by_key[k].height)


def twin(report: Report) -> str:
    """The report's id, when another one has its title."""
    return report.id if sum(r.title == report.title for r in ws.reports.values() if r.active) > 1 else ""


def arrange() -> None:
    """The editor, and what the reader did in it since the last run into the page's state."""
    cards = [dashboard_editor.Card(str(c.key), title_of(c), kind_of(c, r) if (r := cell_report(c)) else "", c.width,
                                   c.height, note=twin(r) if r else "") for c in layout()]
    offered = [dashboard_editor.Card(f"report:{r.id}", r.title, r.view.chart.value if r.view.charted else "", note=twin(r))
               for r in sorted(ws.reports.values(), key=lambda r: (bool(r.deprecated), r.title.casefold())) if r.active]
    picked = state.get(P + "selected")
    given = dashboard_editor.Layout(state[P + "columns"], tuple(cards), state[P + "height"],
                                    None if picked is None else str(picked))
    changed = dashboard_editor.edit(given, offered, [], P + "editor")
    if changed is None:
        return
    keys = {str(k): k for k in by_key}
    added = {c.key: dashboards.new_cell(ws.reports[c.source.removeprefix("report:")]) for c in changed.cards if c.key not in keys}
    state[P + "added"] = {**state.get(P + "added", {}), **added}
    state[P + "layout"] = [[keys.get(c.key, c.key), c.width, c.height or state[P + "height"]] for c in changed.cards]
    state[P + "selected"] = keys.get(changed.selected, changed.selected)


def tune_menu(slot: Any, cell: Cell, report: Report, plan: Plan, **look: Any) -> None:
    """The icon that opens the chart's own settings (``tune``). What it holds is made once it is open: the page of every
    reader carried the settings of every chart. Those picked are kept while it is closed (``KEEP``). Its label and its help
    never change: they are part of what Streamlit knows it by, and another one is a new menu, closed."""
    drop_unoffered(cell, report, plan)
    box = slot.popover(ui.icon("tune", tr("This chart's settings")), help=tr("This chart's settings"), on_change="rerun",
                       key=f"dashboard:{dashboard.label}:c{cell.key}:tune", **look)
    if box.open:
        with box:
            if mine := own(cell).to_dict(typed=True):
                st.caption(tr("Settings of its own: {n}", n=len(mine)))
            tune(cell, report, plan)


def own_periods(report: Report, plan: Plan) -> list[str] | None:
    """The periods a chart's own settings offer; None: it has no date to filter on."""
    dated = None if report.ranges else dashboards.period_field(report, plan.row, plan.column)
    if not report.ranges and not dated:
        return None
    return list(settings.periods(report, report.ranges[0]) if report.ranges else q.period_names(dated.type))


def own_grains(report: Report, plan: Plan) -> list[Grain]:
    """The date steps a chart's own settings offer."""
    if plan.mode in ("Gantt", "Graph"):  # its bars run from day to day; links have no date
        return []
    return sorted({g for f in (plan.row, plan.column) if f for g in report.field_map[f].grains}, key=list(Grain).index)


def drop_unoffered(cell: Cell, report: Report, plan: Plan) -> None:
    """A period or a date step picked for the chart that it offers no more goes back to the dashboard's; the file's is said not
    to apply, never dropped by looking at it."""
    k = P + f"c{cell.key}:"
    periods, grains = own_periods(report, plan), own_grains(report, plan)
    if periods is not None and state.get(k + "period") not in (UNSET, CUSTOM, *periods, cell.settings.period):
        state[k + "period"] = UNSET
    if grains and state.get(k + "grain") not in (UNSET, *grains, cell.settings.grain):
        state[k + "grain"] = UNSET


def tune(cell: Cell, report: Report, plan: Plan) -> None:
    """The chart's own settings, over the dashboard's."""
    k = P + f"c{cell.key}:"
    if (periods := own_periods(report, plan)) is not None:
        if (now := state.get(k + "period")) not in (UNSET, CUSTOM, *periods):
            periods = [*periods, now]  # the file's (``drop_unoffered``)
        st.selectbox(tr("Period"), [UNSET, *periods, CUSTOM], key=k + "period", **KEEP,
                     format_func=lambda n: period_name(n, tr("The dashboard's")))
        if state.get(k + "period") == CUSTOM:
            st.date_input(tr("From – to ({zone})", zone=times.place(board.zone())), key=k + "dates", **board.formats_of_board().date_box, **KEEP)
    if grains := own_grains(report, plan):
        if (now := state.get(k + "grain")) not in (UNSET, *grains):
            grains = [*grains, now]
        st.selectbox(tr("Date step"), [UNSET, *grains], key=k + "grain", **KEEP,
                     format_func=lambda g: grain_name(g, tr("The dashboard's")))
    if plan.mode == "Chart" and not plan.kind.cards:  # a map, a schedule or a KPI card has no periods to trim
        st.toggle(tr("Hide partial periods"), key=k + "hide_partial", **KEEP,
                  help=tr("Leaves out the periods the result holds only part of: the first and the last, mostly."))
        st.toggle(tr("Trim empty periods"), key=k + "trim_empty", **KEEP,
                  help=tr("The time axis runs from the first period with data to the last."))
        if charts.can_sort(report, plan.kind, plan.row):
            st.toggle(tr("Sort by value"), key=k + "sort_by_value", **KEEP, help=tr("The highest first, by the first measure."))

    def clear() -> None:  # not popped: the page would put the file's own settings back
        for name in ("period", "grain", "chart"):
            state[k + name] = UNSET
        for flag in dashboards.FLAGS:
            state[k + flag] = view_flag(cell, report, flag)

    st.button(tr("Back to the dashboard's"), icon=":material/restart_alt:", key=k + "clear", type="tertiary", on_click=clear)


def change_view(cell: Cell, name: str, widget: str) -> None:
    """What the reader picked in ``widget``, into the cell's view."""
    value: Any = state[widget]
    if name == "views":
        value = {m: [value or "Chart"] for m in settings.MODES}
    elif name == "measures" and not value:  # a chart shows one at least
        return
    else:
        value = unset(value)
    views = state.get(P + "views", {})
    state[P + "views"] = {**views, cell.key: {**views.get(cell.key, {}), name: value}}


def change_measures(cell: Cell, widget: str, split_alone: bool) -> None:
    """The measures picked. ``split_alone``: the chart showed one measure, split: it stays split beside a second one."""
    change_view(cell, "measures", widget)
    if split_alone and len(state[widget]) > 1:
        views = state[P + "views"]
        state[P + "views"] = {**views, cell.key: {**views[cell.key], "split_first": True}}


def change_title(cell: Cell, widget: str) -> None:
    state[P + "titles"] = {**state.get(P + "titles", {}), cell.key: state[widget].strip() or None}


def chart_settings(cell: Cell) -> None:
    """The settings of the chart selected in the editor: its title, what it shows and how."""
    report, k = cell_report(cell), P + f"c{cell.key}:"
    if report is None:
        why = cell.error or tr("No report `{report}` can be shown here.", report=cell.report)
        st.caption(plain(why).rstrip(".") + ". " + tr("Saving keeps what the file says of this chart."))
        return
    plan = dashboards.plan(cell, report, own(cell).over(shared()), variables())
    with st.container(gap="small"):
        state[k + "e:title"] = cell.title or ""
        st.text_input(tr("Title of the chart"), key=k + "e:title", on_change=change_title, args=(cell, k + "e:title"),
                      placeholder=report.title)
        modes = ["Chart", *(["Map"] if report.map else []), *(["Gantt"] if report.gantt else []),
                 *(["Graph"] if report.graph else [])]
        if len(modes) > 1:
            state[k + "e:views"] = plan.mode
            st.segmented_control(tr("View"), modes, key=k + "e:views", format_func=known, on_change=change_view, args=(cell, "views", k + "e:views"))
        if plan.mode == "Chart":
            state[k + "e:chart"] = plan.kind

            def set_chart() -> None:
                state[k + "chart"] = state[k + "e:chart"]

            st.selectbox(tr("Chart"), list(ChartType), key=k + "e:chart", format_func=chart_name, on_change=set_chart)
            if why := charts.unsplit_stack(plan.kind, report, plan.measures, plan.column):
                st.caption(ui.warned(why))

        def pick(label: str, name: str, value: str | None, fields: list[str], none: str, **more: Any) -> None:
            state[k + f"e:{name}"] = UNSET if value is None else value
            options = [UNSET, *fields] if value is None or value in fields else [UNSET, value, *fields]
            st.selectbox(label, options, key=k + f"e:{name}", on_change=change_view, args=(cell, name, k + f"e:{name}"),
                         format_func=lambda f: none if f == UNSET else report.field_map[f].title, **more)

        if plan.mode != "Gantt":
            offered = settings.measures(report)
            state[k + "e:measures"] = [m.alias for m in plan.measures]
            split_alone = (len(plan.measures) == 1 and bool(plan.row and plan.column) and plan.row != plan.column
                           and plan.mode == "Chart" and not (plan.kind.one_dimension or plan.kind.cards))
            st.multiselect(tr("Measures"), list(offered), key=k + "e:measures", placeholder=tr("Pick a measure"), on_change=change_measures,
                           args=(cell, k + "e:measures", split_alone), format_func=charts.series_names(report, offered.values()).get,
                           help=tr("A pie or a donut shows the first one."))
        if plan.mode == "Chart" and plan.kind.cards:
            st.caption(tr("One number per measure, over the whole period, and its change since the period before."))
        elif plan.mode == "Chart":
            pick(tr("Group by"), "row", plan.row, [f.name for f in report.fields if f.groupable_rows], tr("None"))
            several = len(plan.measures) > 1 and not plan.kind.one_dimension
            if several:
                state[k + "e:split_first"] = bool(plan.keys.get(f"{report.id}:split_first", report.view.split_first))
                st.toggle(tr("Split the first measure"), key=k + "e:split_first", on_change=change_view,
                          args=(cell, "split_first", k + "e:split_first"), disabled=plan.row is None,
                          help=tr("The first measure is split, and each other one is a line over it. Off: none is split."))
            alone = plan.kind.one_dimension or (several and not (plan.row and state[k + "e:split_first"]))
            pick(tr("Split by"), "column", plan.column,
                 [f.name for f in report.fields if f.groupable_columns and f.name != plan.row], tr("None"), disabled=alone,
                 help=tr("One colour for each value. With several measures shown, of the first one; not on a pie or a donut."))
            split = plan.keys.get(f"{report.id}:col", report.view.columns[0] if report.view.columns else None)
            if several and alone and split in report.field_map and split != plan.row:
                st.caption(tr("Several measures: not split by {field}.", field=report.field_map[split].title))
    drop_unoffered(cell, report, plan)
    with st.expander(tr("Period and date step")):
        tune(cell, report, plan)


# The settings stay beside the grid while a long one scrolls; on a phone they are below it.
BESIDE = """<style>@media (min-width: 641px) { [data-testid="stColumn"]:has(> div .st-key-dashboard-chart-settings) {
  position: sticky; top: 4rem; align-self: flex-start; max-height: calc(100vh - 5rem); overflow-y: auto; } }</style>"""

if draft:
    unsaved.say_back(unsaved.DASHBOARD)
    cannot = st.container()  # why there is no Save
    edit_head = st.container(horizontal=True, vertical_alignment="bottom", gap="small")
    state.setdefault(P + "name", dashboard.name)
    state.setdefault(P + "description", dashboard.description)
    edit_head.text_input(tr("Title"), key=P + "name", width=320, **KEEP)
    edit_head.text_input(tr("Description"), key=P + "description", width="stretch", placeholder=tr("Optional, under the name"),
                         **KEEP)
    save_slot = edit_head.container(horizontal=True, width="content", gap="small", vertical_alignment="bottom")
    conflict = st.container()
    edit_grid = st.container(horizontal=True, vertical_alignment="bottom", gap="small")
    editor_side, settings_side = st.columns([7, 3], gap="medium")
    with editor_side:
        arrange()
    by_key = cells_now()
    init()
    ready = bool(state[P + "layout"])
    # Save comes last: at the right edge, it stays under a click that leaves a text box, whatever the other button is
    as_taken = settings.dumps(dashboards.dump(
        dashboard, dashboard.cells, dashboard.columns, dashboard.height, dashboard.settings, dashboard.variables,
        dashboard.colors))
    untouched = as_shown() == as_taken
    if untouched:
        unsaved.drop(unsaved.DASHBOARD)
        save_slot.button(tr("Close"), key="dashboard:discard", on_click=forget)
    else:
        drafts.keep_unsaved()
        with save_slot.popover(tr("Close")):
            st.markdown(tr("Your change is not proposed.") if draft.proposal else
                        tr("Your changes are not saved. The dashboard goes back to what it was."))
            st.button(tr("Yes, discard it") if draft.proposal else tr("Yes, discard them"), key="dashboard:discard", on_click=forget, type="primary")
    to_store = drafts.keeper(draft) is not None
    if propose_dialog.enabled():
        if save_slot.button(tr("Propose"), icon=":material/rate_review:", type="primary" if draft.proposal else "secondary",
                            key="dashboard:propose_open", disabled=not ready or untouched or not state[P + "name"].strip(),
                            help=tr("Send it for review: nothing changes on the board before it is accepted")):
            try:
                state[P + "proposal"] = draft.proposal or state.get(P + "proposal") or propose_dialog.new_dashboard()
                state[P + "proposing"] = True
            except propose_dialog.Refused as e:
                st.error(tr("Not proposed: {why}. Your changes are still here.", why=e), icon=":material/error:")
        if state.get(P + "proposing"):  # held here: a page that runs again must not close it
            propose_dialog.ask_dashboard(state[P + "proposal"], lambda: state.pop(P + "proposing", None), forget, as_shown(), as_taken,
                                         draft.dashboard, hidden, only_theirs | state.get(P + "only_theirs", frozenset()))
    if draft.proposal:
        pass  # it goes nowhere else
    elif writes:
        where = (tr("Writes the dashboard's file, in the reports folder") if not to_store else
                 tr("Everyone who has this shared dashboard sees the change") if stored and stored.entry.shared else
                 tr("Kept in your dashboards: only you see it"))
        save_slot.button(tr("Save"), icon=":material/save:", type="primary", key="dashboard:write", on_click=save,
                         disabled=not ready, help=where if ready else tr("Add a report first"))
    else:
        save_slot.download_button(tr("Download"), as_shown(), f"{state[P + 'name'] or dashboard.name}.json",
                                  "application/json", on_click="ignore", type="primary", key="dashboard:write",
                                  icon=":material/download:", disabled=not ready,
                                  help=tr("Download this dashboard") + "." + LEFT_OUT)
        if not propose_dialog.enabled():  # there, *Propose* is what to do
            cannot.info(tr("This board does not write files, so there is no *Save*. Download the dashboard, then put its file in "
                           "`{folder}/`, in the reports folder, to list it here. Or start the board with `yamlboard run REPORTS "
                           "--edit`, which saves it.", folder=dashboards_dir().name), icon=":material/download:")
    if why := state.get("dashboard_conflict"):
        with conflict.container(border=True):
            st.warning(tr("Not saved: {why}. Your changes are still here.", why=why), icon=":material/sync_problem:")
            st.button(tr("Save mine as a copy"), key="dashboard:copy", on_click=save, args=(True,), type="primary")
            if stored:
                st.button(tr("Drop my changes, open the latest"), key="dashboard:latest", on_click=forget)
    st.html(BESIDE)
    with settings_side.container(border=True, key="dashboard-chart-settings"):
        if (picked := by_key.get(state.get(P + "selected"))) is not None:
            st.markdown(tr("**{chart}**: what this chart shows", chart=plain(title_of(picked))))
            chart_settings(picked)
        else:
            st.caption(tr("Click a chart to set what it shows.") if ready else tr("Add a report: its settings open here."))
    st.subheader(tr("Preview"), anchor="preview")

# --- the dashboard's settings and variables, above the grid ----------------------------------------------------
fields = filter_fields()
bar = st.container(horizontal=True, vertical_alignment="bottom", gap="small")
bar.selectbox(tr("Period"), [UNSET, *times.PERIODS, CUSTOM], key=P + "period", width=170, **KEEP,
              format_func=lambda n: period_name(n, tr("Each chart's own")),
              help=tr("For every chart, but those with a period of their own (:material/tune:)."))
if state[P + "period"] == CUSTOM:
    bar.date_input(tr("From – to ({zone})", zone=times.place(board.zone())), key=P + "dates", width=220, **board.formats_of_board().date_box, **KEEP)
bar.selectbox(tr("Date step"), [UNSET, *Grain], key=P + "grain", width=150, **KEEP,
              format_func=lambda g: grain_name(g, tr("Each chart's own")),
              help=tr("Of every chart's date fields, but those with a date step of their own (:material/tune:)."))
unused = [f for f in state[P + "vars"] if f not in fields]  # a filter that no chart's report allows any more
if draft and unused:
    st.caption(tr(":material/filter_alt_off: Not shown to readers, as no chart's report can be filtered on it: {fields}. Remove it from "
                  "*Dashboard filters*, or make the field `filterable` in a report.", fields=plain(", ".join(unused))))
for name in state[P + "vars"]:
    if name in unused:  # it would filter nothing; a chart says so when the file gives it a value
        continue
    with shown_errors():
        if is_date(name):
            state.setdefault(P + f"var:{name}", ())
            bar.date_input(f"{plain(fields.get(name, name))} ({times.place(board.zone())})", key=P + f"var:{name}", width=240, **board.formats_of_board().date_box, **KEEP,
                           help=tr("One date picker for every chart whose report has this field, from the first day "
                                "to the last, in place of its own filter on it. Empty: not filtered."))
        else:
            bar.multiselect(plain(fields.get(name, name)), values_of(name), key=P + f"var:{name}", width=220, **KEEP,
                            placeholder=tr("All"), format_func=str,
                            help=tr("Filters every chart whose report has this field, in place of its own filter on it."))
bar.button(ui.icon("restart_alt", tr("Back to the dashboard's file")), key=P + "reset", type="tertiary", on_click=reset,
           help=tr("Back to the dashboard's file: its settings, filters and layout."))
write_address()


if draft:
    grid = edit_grid
    state[P + "height_was"] = state[P + "height"]
    grid.number_input(tr("Charts per row"), 1, dashboards.MAX_COLUMNS, key=P + "columns", width=140, on_change=set_columns,
                      **KEEP)
    grid.selectbox(tr("Default height"), sorted({*HEIGHT_STEPS, state[P + "height"]}), key=P + "height", width=140, on_change=set_height,
                   format_func=lambda h: f"{h} px", **KEEP)
    grid.multiselect(tr("Dashboard filters"), placeholder=tr("None"), options=list(dict.fromkeys([*fields, *state[P + "vars"]])),
                     key=P + "vars", format_func=lambda f: fields.get(f, f),
                     width=360, **KEEP, help=tr("A filter above the grid for each field picked, on every chart whose "
                     "report has it."))
    grid.markdown(tr("[See the preview](#preview)"), width="content")
    colours = grid.popover(ui.icon("palette", tr("Colours")), help=tr("A value's colour on every chart"), type="tertiary")
    removed = [k for k in by_key if k not in {k for k, _, _ in state[P + "layout"]}]
    if removed:
        grid.selectbox(tr("Put back"), [UNSET, *removed], key=P + "put_back", width=220, on_change=put_back,
                       format_func=lambda k: tr("A removed chart…") if k == UNSET else title_of(by_key[k]))


def open_in_board(report: Report, keys: dict) -> None:
    """The cell's view on the Reports page, as an opened view: chart, grouping, filters, colours, period."""
    state.update(settings.over_page(settings.given_by_author(keys, report), [report]))
    report_state.opened(report.id)
    state["report"] = report.id
    # The Reports page's own URL: without query_params, switch_page clears them all, and raises on the bound `dashboard`
    st.switch_page(REPORT_PAGE, query_params={"report": report.id})


PAGE_PX = 940  # the grid's width in the board's wide layout on a 1400 px window (measured in Chromium)
CARD_PADDING_PX = 40  # a cell's border and padding


@dataclass(frozen=True)
class Pending:
    """A cell drawn but for its chart: the slot the chart goes in, and what its query needs."""

    slot: DeltaGenerator
    report: Report
    plan: Plan
    params: dict[str, Any]
    place: q.Place
    height: int
    dashboard: str  # its label, for the run log
    width: int = charts.LEGEND_WIDTH  # pixels its legend may take (see ``charts.fit_legend``)
    key: int = 0  # the cell's, which names its map across reruns
    table: DeltaGenerator | None = None  # where the table of its numbers goes
    line: DeltaGenerator | None = None  # the caption under its title, which reads ``said``
    said: str = ""
    dashboard_id: str | None = None  # of one the storage keeps
    now: Callable[[], datetime | None] | datetime | None = None  # what stands for now in its periods (``clock``)
    ask: on_request.Ask | None = None  # of a report that runs on request


def frame(cell: Cell) -> Pending | None:
    """One cell's title, what of its view was skipped, and a slot of the chart's height; None when the cell has
    no chart to wait for (an error in it stays in it)."""
    report = cell_report(cell)
    if report is None:
        st.markdown(f"**{plain(title_of(cell))}**")
        st.warning(plain(cell.error or tr("No report {report}.", report=repr(cell.report))), icon=":material/warning:")
        return None
    plan = dashboards.plan(cell, report, own(cell).over(shared()), variables(), hues, fields)
    try:
        params = q.coerce_parameters(report, plan.raw_params, reader_values())
    except (q.InvalidParameters, q.NotAllowed) as e:
        if isinstance(e, q.NotAllowed):
            with logs.context(report=report.id, view="Dashboard", dashboard=dashboard.label,
                              dashboard_id=stored and stored.entry.id):
                refused_request(e)
        st.markdown(f"**{plain(title_of(cell))}**")
        problems = e.problems if isinstance(e, q.InvalidParameters) else [str(e)]
        st.error("\n".join(f"- {without_links(plain(p))}" for p in problems), icon=":material/error:")
        if not draft:  # else beside the editor
            tune_menu(st, cell, report, plan)
        return None
    plan = dashboards.with_grains(plan, report, params)

    header = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute")
    text = header.container(gap=None)
    text.markdown(f"**{plain(title_of(cell))}**")
    filtered = [dashboards.filter_text(f, report, text=kept_dashboards.as_text) for f in plan.filters if f.field in report.field_map]
    about = plain(" · ".join(x for x in (dashboards.chart_title(plan, report), plan.period) if x))
    said = " · ".join(x for x in (about, *filtered, *map(plain, dashboards.not_applied(plan))) if x)
    line = text.empty()  # written again with when its rows were read, once they are there (``draw``)
    line.caption(said)
    icons = header.container(horizontal=True, width="content", gap="small")
    if report.deprecated:
        icons.badge(tr("deprecated"), icon=":material/warning:", color="orange", help=report.deprecation)
    if plan.skipped:
        icons.badge(tr("{n} skipped", n=len(plan.skipped)), icon=":material/warning:", color="orange",
                    help=tr("Skipped, the report no longer allows it:") + "\n" + "\n".join(f"- {plain(s)}" for s in plan.skipped))
    if others := [s for s in plan.unapplied if s not in plan.unfiltered]:  # those are written under the title
        icons.badge(tr("{n} not applied", n=len(others)), icon=":material/info:", color="gray",
                    help=tr("The dashboard's, not taken by this chart:") + "\n" + "\n".join(
                        f"- {kept_dashboards.as_text(s)}" for s in others))  # one can quote a value picked, or the address's
    if not draft:
        tune_menu(icons, cell, report, plan, type="tertiary")
    table = icons.container(width="content")
    if not FRAMED and icons.button(ui.icon("open_in_new", tr("Open on the Reports page")), key=f"dashboard:{cell.key}:open", type="tertiary",
                    help=tr("Open this view on the Reports page")):
        open_in_board(report, plan.keys)
    if report.on_request:
        request(cell, report).choose((report.own.model_dump_json(), params, plan.filters))
    slot = st.empty()
    slot.container(height=cell.height, border=False).caption("" if report.on_request else tr(":material/hourglass_top: Running query…"))
    cell_px = PAGE_PX * min(cell.width, state[P + "columns"]) // state[P + "columns"] - CARD_PADDING_PX
    return Pending(slot, report, plan, params, q.place(report, ws.url(report), params), cell.height, dashboard.label,
                   cell_px, cell.key, table, line, said, stored.entry.id if stored else None, clock(cell),
                   request(cell, report).ask(only=True) if report.on_request else None)


def result(p: Pending, ctx: ScriptRunContext | None, gone: threading.Event,
           asker: Callable[[], AbstractContextManager[None]]) -> tuple[pd.DataFrame, dict]:
    """The cell's rows, and the data's extent in each date period when partial periods are hidden: its columns
    probed, then its queries. Runs in a worker thread, given the page's context so that the cache and the
    session's refresh count are the page's; dropped before it starts once ``gone``. ``asker``: ``board.for_cells``."""
    add_script_run_ctx(threading.current_thread(), ctx)
    with asker(), abandoned_when(gone), times.holding(p.now), logs.context(report=p.report.id, view="Dashboard", dashboard=p.dashboard,
                                                                 dashboard_id=p.dashboard_id):
        cmap = resolved_columns(p.place, p.report.own.model_dump_json(), p.params, p.ask)
        rows, columns = p.plan.groups()
        dialect = dialect_at(p.place)
        if p.plan.mode == "Map":
            return map_result(p, dialect, cmap)
        if p.plan.mode == "Graph":
            stmt = q.graph_edges(p.report, dialect, p.params, p.plan.filters, next(iter(p.plan.measures), None), columns_map=cmap)
            return fetch(p.place, stmt.sql, stmt.binds, p.report.cache, p.ask), {}
        if p.plan.mode == "Gantt":
            stmt = q.gantt_rows(p.report, dialect, p.params, p.plan.filters, columns_map=cmap)
            return fetch(p.place, stmt.sql, stmt.binds, p.report.cache, p.ask), {}
        stmt = q.aggregate(p.report, dialect, p.params, p.plan.filters, rows, columns,
                           p.plan.shown[:1] if p.plan.kept else p.plan.shown, limit=q.MAX_GROUPS + 1, columns_map=cmap)
        df = fetch(p.place, stmt.sql, stmt.binds, p.report.cache, p.ask)
        if p.plan.kind.cards:
            return df, {"was": kpi.compare(
                p.report, dialect, ws.url(p.report), p.params, p.plan.filters, p.plan.shown, cmap,
                lambda at, s: fetch(at, s.sql, s.binds, p.report.cache, p.ask), DB_ERRORS)}
        spans = {}
        if p.plan.hide_partial:
            for g in [g for g in rows + columns if g.grain and g.grain in q.PERIODS]:
                span = q.extents(p.report, dialect, p.params, g, p.plan.filters, columns_map=cmap)
                spans[g] = fetch(p.place, span.sql, span.binds, p.report.cache, p.ask)
        if p.plan.kept:  # the other measures, by row group alone
            over = q.aggregate(p.report, dialect, p.params, p.plan.filters, rows, (), p.plan.shown[1:],
                               limit=q.MAX_GROUPS + 1, columns_map=cmap)
            spans["totals"] = fetch(p.place, over.sql, over.binds, p.report.cache, p.ask)
        return df, spans


def map_result(p: Pending, dialect: Dialect, cmap: dict[str, str]) -> tuple[pd.DataFrame, dict]:
    """A map cell's places (``q.map_points``, or ``q.map_cells`` on the grid ``q.map_levels`` picks), and
    what draws them."""
    if not p.plan.measures:
        return pd.DataFrame(), {"map": None, "measure": None}
    m = p.plan.measures[0]
    if not q.map_takes(p.report, m):
        return pd.DataFrame(), {"map": None, "measure": m}
    probe = q.map_levels(p.report, dialect, p.params, p.plan.filters, columns_map=cmap)
    levels = fetch(p.place, probe.sql, probe.binds, p.report.cache, p.ask).iloc[0].to_dict()
    points, size = q.map_points_fit(p.report, levels), q.map_grid(levels)
    stmt = (q.map_points(p.report, dialect, p.params, p.plan.filters, m, columns_map=cmap) if points
            else q.map_cells(p.report, dialect, p.params, size, p.plan.filters, m, columns_map=cmap))
    cells = fetch(p.place, stmt.sql, stmt.binds, p.report.cache, p.ask)
    signature = f"{stmt.sql}|{sorted(stmt.binds.items(), key=lambda kv: kv[0])!r}"
    return cells, {"map": size, "measure": m, "signature": signature, "points": points}


def draw_map(p: Pending, cells: pd.DataFrame, info: dict) -> None:
    report, m = p.report, info["measure"]
    if m is None:
        st.info(tr("Pick a measure."), icon=":material/functions:")
        return
    label = measure_label(report, m)
    if info["map"] is None:
        st.info(tr("A map cannot show the {measure}: pick a count, a sum, an average, a min or a max.", measure=within(label)), icon=":material/map:")
        return
    if len(cells) > q.MAX_CELLS:
        st.warning(tr("More than {n} cells: showing {n}. Add a filter.", n=amount(q.MAX_CELLS)), icon=":material/warning:")
    cells = cells.head(q.MAX_CELLS)
    if not info["points"]:  # a point with no number is drawn grey
        cells = q.numbers(report, cells, [m], maps.MEASURED)
    measure = maps.map_measure(m.field, m.aggregation, label)
    offer_table(p, len(cells), lambda: chart_table.titled(cells, {c: known(t) for c, t in maps.TABLE.items()}), tr("{measure} by place", measure=label))
    maps.map_chart(cells, report.map, measure, key=f"dashboard:{p.dashboard}:c{p.key}:map",
                   color=report.view.color or theme.series()[0], signature=info["signature"], height=p.height,
                   points=info["points"], value_label="" if m.field == "*" else report.field_map[m.field].title, fm=formats.of(report))


def draw_gantt(p: Pending, df: pd.DataFrame) -> None:
    if len(df) > q.MAX_BARS:
        st.warning(tr("More than {n} rows: showing the first {n} to start. Add a filter.", n=amount(q.MAX_BARS)),
                   icon=":material/warning:")
    df = df.head(q.MAX_BARS)
    bars = gantt.bars(df, p.report, times.now())
    roles = {f"yb_{r}": getattr(p.report.gantt, r) for r in type(p.report.gantt).model_fields}
    spans = {c: p.report.field_map[n] for c, n in roles.items() if n}
    offer_table(p, len(df), lambda: chart_table.titled(report_view.by_clock(df, spans), {c: f.title for c, f in spans.items()}), dashboards.chart_title(p.plan, p.report))
    if len(bars.rows):
        chart_engine.show_gantt(bars, p.report, p.plan.colors.get(p.report.gantt.color or charts.SERIES), p.width, p.height,
                                key=chart_engine.cell_key(f"dashboard:{p.dashboard}:c{p.key}:gantt"))
    else:
        st.info(tr("No bar to draw."), icon=":material/view_timeline:")
    if said := gantt.caption(bars, p.report):
        st.caption(said)


def draw_graph(p: Pending, edges: pd.DataFrame) -> None:
    """The links, as many as the cell shows large enough to read."""
    if not len(edges):  # nobody waits for nobody: no fault, and nothing to frame
        st.markdown(tr(":material/check_circle: No links to show."))
        return
    m, rid = next(iter(p.plan.measures), q.Measure()), p.report.id
    edges = q.numbers(p.report, edges, [m], ["yb_m"])
    kept = {k: p.plan.keys.get(f"{rid}:graph_{k}") for k in ("wrap", "decimals", "number_style")}  # the saved view's
    number = NumberFormat(NumberFormat.decimals if kept["decimals"] is None else kept["decimals"],
                          kept["number_style"] or formats.of(p.report).numbers or NumberFormat.style)
    graph = p.report.graph if kept["wrap"] is None else p.report.graph.model_copy(update={"wrap": kept["wrap"] or None})
    weighted = graphs.weighted(edges, m)
    shown, graph = graphs.readable(edges.head(q.MAX_EDGES), graph, (p.width / 96, (p.height - graphs.CAPTION) / 96),
                                   graphs.link_texts(edges.head(q.MAX_EDGES), weighted, number))
    kinds = graphs.report_kinds(shown, p.report, p.plan.colors)
    g, label = p.report.graph, measure_label(p.report, m)
    offer_table(p, len(edges), lambda: chart_table.titled(edges.head(q.MAX_EDGES), {"yb_source": p.report.field_map[g.source].title, "yb_target": p.report.field_map[g.target].title,
                                              "yb_m": label}), tr("{measure} by link", measure=label))
    st.graphviz_chart(graphs.dot(shown, graph, kinds, weighted, number), width="stretch", height=p.height - graphs.CAPTION)
    left = ("" if len(shown) == len(edges) else
            tr("The {n} heaviest of more than {most} links: open the report for the rest.", n=amount(len(shown)), most=amount(q.MAX_EDGES))
            if len(edges) > q.MAX_EDGES else
            tr("The {n} heaviest of {all} links: open the report for the rest.", n=amount(len(shown)), all=amount(len(edges))))
    if said := " · ".join(x for x in (graphs.legend_html(kinds), left) if x):
        st.caption(said, unsafe_allow_html=True)


def offer_table(p: Pending, rows: int, table: Callable[[], pd.DataFrame], name: str) -> None:
    """The chart's numbers behind the *Table* icon of its cell: ``table``, asked for once it is open. ``rows``: of the chart."""
    if p.table is not None and rows:
        chart_table.button(p.table, table, name, f"dashboard:{p.dashboard}:c{p.key}:table", formats.of(p.report))


def draw(p: Pending, future: Future) -> dict[str, dict[str, str]] | None:
    """The cell's chart in its slot, or the error its query met; the fields it colours by, each value with the
    colour drawn, when the dashboard can colour them (not a single series, nor a chart
    with no rows)."""
    try:
        with times.holding(p.now):
            return draw_result(p, future)
    except q.ColumnMismatch as e:  # this chart's own: the others are drawn
        st.error(without_links(str(e)), icon=":material/error:")
        return None


def draw_result(p: Pending, future: Future) -> dict[str, dict[str, str]] | None:
    report, plan = p.report, p.plan
    try:
        df, spans = future.result()
    except DB_ERRORS as e:
        db_error(e)
        return None
    if p.line is not None and (read := as_of(df, report.time_zone)):
        p.line.caption(f"{p.said} · {read}")
    if plan.mode == "Map":
        draw_map(p, df, spans)
        return None
    if plan.mode == "Graph":
        draw_graph(p, df)
        return None
    if plan.mode == "Gantt":
        draw_gantt(p, df)
        return None
    rows, columns = plan.groups()
    truncated = len(df) > q.MAX_GROUPS
    if truncated:
        st.caption(tr(":material/warning: The first {n} groups only: pick a coarser date step.", n=amount(q.MAX_GROUPS)))
    df = df.head(q.MAX_GROUPS)
    nothing = df.empty  # before its empty cells are filled
    df = q.numbers(report, df, plan.shown)
    if plan.kind.cards:
        with st.container(height=p.height, border=False):
            kpi.show(report, plan.shown, kpi.values(df, plan.shown), spans["was"], plan.fmt)
        return None
    if not rows:
        if columns:
            st.info(tr("This view has no row group: no chart."), icon=":material/bar_chart:")
            return None
        tiles = st.container(horizontal=True)
        for m in plan.shown:
            value = df[m.alias].iloc[0] if len(df) else None
            tiles.metric(measure_label(report, m), "–" if value is None or pd.isna(value) else formats.signed(formats.of(report).restyle(f"{value:,}"), charts.sign(report, m)),
                         height=p.height)
        return None
    x, color = rows[0], columns[0] if columns else None
    span = q.timeframe(report, x.field, p.params, plan.filters) if x.grain else None
    kind, fmt, note = charts.instead(df, plan.kind, report, x.field, plan.shown, color and color.field, plan.fmt,
                                    x.grain, color and color.grain)
    plan = replace(plan, kind=kind, fmt=fmt, measures=plan.shown)
    df, said = charts.add_share(df, plan.kind, report, x.field, plan.shown, color and color.field, plan.fmt, truncated)
    spans = dict(spans)
    totals = spans.pop("totals", None)
    result = df  # without its empty cells
    if plan.kept:
        totals = q.numbers(report, totals, plan.shown[1:])
        df, whole_cells = chart_engine.filled(charts.fill_split, (df, totals), plan.kind, report, x.field, plan.shown, color.field, x.grain,
                                              plan.fmt.empty, span, plan.fmt.trim_empty)
    else:
        filled = chart_engine.filled(charts.fill, (df,), plan.kind, report, x.field, plan.shown, color and color.field, x.grain,
                                     plan.fmt.empty, span, plan.fmt.trim_empty)
        df, whole_cells = (df, False) if filled is None else (filled, True)
    if spans:  # the periods the result holds only part of, left out
        def whole(frame: pd.DataFrame) -> pd.Series:
            keep = pd.Series(True, index=frame.index)
            for g, data in spans.items():
                keep &= q.complete_periods(frame[g.field], report, g.field, g.grain, p.params, plan.filters, spans=data)
            return keep

        df = df[whole(df)]
        if hidden := int((~whole(result)).sum()):
            said = [*said, trn("{n} partial hidden", "{n} partial hidden", hidden)]
    if not whole_cells and not nothing and not df.empty:
        said = [tr("With its empty cells, the chart would pass {n} groups: they are not drawn. Use a coarser date step.",
                   n=amount(q.MAX_GROUPS)), *said]
    dim, values = charts.legend(df, plan.kind, report, x.field, color and color.field, x.grain, color and color.grain,
                           plan.shown)
    mine = plan.colors.get(dim or charts.SERIES)
    named = chart_engine.named(f"dashboard:{p.dashboard}:c{p.key}", df, plan.kind, report, x.field, plan.shown, color and color.field, x.grain,
                               color and color.grain, mine)
    on_screen[p.key] = named
    hues = charts.few_hues(report, dim, values, named, mine) if named else charts.palette(report, dim, values, mine)
    over = charts.over_palette(report, plan.shown[1:], hues.values(),
                               plan.colors.get(charts.MEASURE)) if plan.kept else {}
    offer_table(p, len(df), lambda: chart_table.numbers(df, report, rows + columns, plan.shown, plan.kind, plan.fmt), dashboards.chart_title(plan, report))
    one = charts.unsplit_stack(plan.kind, report, plan.shown, color.field, result) if color and p.key == state.get(P + "selected") else None
    for text in (note, one):  # the second for whoever sets this chart: its editor does not know the rows
        if text:
            st.caption(ui.warned(text))
    chart_engine.show(df, plan.kind, report, x.field, plan.shown, color and color.field, x.grain,
                      color and color.grain, mine, fmt=plan.fmt, measure_colors=over, named=named,
                      legend_width=p.width, height=p.height,
                      key=chart_engine.cell_key(f"dashboard:{p.dashboard}:c{p.key}:chart"))
    for note in said:
        st.caption(note)
    return {} if nothing or df.empty else {d: v for d, v in ((dim, hues), (charts.MEASURE, over)) if d and v}


def colour_picker(seen: dict[str, dict[str, str]], titles: dict[str, str]) -> None:
    """Change a value's colour on every chart: a field the charts colour by, one of its values, its colour."""
    mine: dict[str, dict[str, str]] = state[P + "colors"]
    hues = palette()
    choices = dashboards.colourable(seen, hues)
    titles = {charts.MEASURE: tr("Measure"), **titles}
    names: dict[str, str] = {}  # of the measures, by the key of their colour
    for cell in layout():
        if (report := cell_report(cell)) is not None:
            names |= charts.measure_labels(report, settings.measures(report).values())
    if not choices:
        st.caption(tr("No chart is split by a field: no value to colour."))
        return
    field = st.selectbox(tr("Field"), list(choices), key=P + "color_field", format_func=lambda f: titles.get(f, f))
    values = choices[field]
    value_key = P + f"color_value:{field}"
    if state.get(value_key) not in values:
        state.pop(value_key, None)
    target = st.selectbox(plain(titles.get(field, field)), values, key=value_key,
                          format_func=lambda v: names.get(v, v) if field == charts.MEASURE else v)
    hue = hues.get(field, {}).get(target) or seen[field][target]  # with no colour of its own, a chart shows it

    def store(widget: str) -> None:
        if state[widget]:  # a pill clicked off is None
            mine.setdefault(field, {})[target] = state[widget]

    # Keyed on the colour shown too: a reset shows its colour, not the last one picked.
    picker = P + f"color:{field}:{target}:{hue}"
    st.pills(tr("Quick colours"), charts.quick_colors(), format_func=charts.swatch, key=picker + ":quick", on_change=store,
             args=(picker + ":quick",))
    st.color_picker(tr("Any colour"), hue, key=picker, on_change=store, args=(picker,),
                    help=tr("Pick, then click the swatch again to apply it."))
    if mine:
        st.caption(tr("Set on the dashboard: {values}", values="; ".join(  # the values are the data's, whoever wrote the dashboard
            f"{plain(titles.get(f, f))}: {', '.join(kept_dashboards.as_text(names.get(v, v) if f == charts.MEASURE else v) for v in c)}"
            for f, c in mine.items())))
        st.button(tr("Reset colours"), icon=":material/format_color_reset:", key=P + "color_reset", type="tertiary",
                  on_click=lambda: state[P + "colors"].clear(),
                  help=tr("Back to the charts' own colours: each value takes the first chart's that sets one."))


def as_page(read: dict[int | str, tuple[Pending, tuple[pd.DataFrame, dict]]], slot: DeltaGenerator, once_more: bool = False) -> None:
    """*HTML page*: the dashboard as it is shown, from what its charts just read, so with the rights of who sees it. Built
    on a click, in a thread without a session."""
    out = html_dashboard.not_offered(ws.reports)
    if not any(p.report.id not in out for p, _ in read.values()):
        return
    title = {c.key: title_of(c) for c in shown}
    keys = [c.key for c in shown]
    name, about = dashboard.name, dashboard.description
    at = {key: p.now() if callable(p.now) else p.now for key, (p, _) in read.items()}  # the file says the periods that its figures are of

    def one(key: int | str) -> html_file.Card:
        if key in requests and key not in read:
            return html_dashboard.told(title[key], tr("Not run: this report runs when it is asked for."))
        if key not in read:
            return html_dashboard.told(title[key], tr("This chart could not be shown."))
        p, (df, extra) = read[key]
        if p.report.id in out:
            return html_dashboard.told(title[key], tr("This chart's report is not offered as an HTML page."))
        if p.plan.mode != "Chart":
            return html_dashboard.told(title[key], dashboard_figures.only_there(p.plan.mode),
                                       dashboards.chart_title(p.plan, p.report))
        spans = dict(extra)
        got = html_report.Read(df, spans.pop("totals", None), was=spans.pop("was", None), spans=spans, named=on_screen.get(key))
        try:
            with times.holding(at[key]):
                return html_dashboard.drawn(title[key], p.report, p.plan, p.params, got)
        except q.ColumnMismatch:  # its own, as on the page: the others are drawn
            return html_dashboard.told(title[key], tr("This chart could not be shown."))

    def build() -> str:
        return html_file.render(replace(html_dashboard.page(dashboard, [one(k) for k in keys]), title=name, description=about))

    rows = [{"report": p.report.id, "rows": len(df), "run_id": df.attrs.get("run_id")} for p, (df, _) in (read[k] for k in keys if k in read)
            if p.report.id not in out and p.plan.mode == "Chart"]
    slot.download_button(ui.icon("html", tr("HTML page")),
                         ui.on_click(P, "html", recorded_dashboard(name, stored and stored.entry.id, rows, later(build))),
                         f"{name}.html", "text/html", on_click="ignore", type="tertiary", key="dashboard:html:2" if once_more else "dashboard:html",
                         help=tr("Download this dashboard as it is shown, as one HTML page: it opens without the board, and "
                                 "prints. Whoever has the file sees these figures."))


pending: list[Pending] = []
all_at_once = st.empty()  # *Run the 3 charts on request*
on_screen: dict[int | str, dict[str, str] | None] = {}  # by chart: the values its legend names, where it names a few
hues = palette()
shown = layout()
columns = state[P + "columns"]


def ask(rows: list[list[Cell]]) -> dict[Future, Pending]:
    """The frames of these rows of charts, and their queries."""
    global screens_left
    if pending:  # those of the first screen were drawn
        first_screen.opened(dashboard.label)
    asked = []
    for cells in rows:
        used = sum(c.width for c in cells)
        slots = st.columns([c.width for c in cells] + ([columns - used] if used < columns else []))
        for j, cell in enumerate(cells):
            with slots[j].container(border=True), shown_errors(), times.holding(clock(cell)):
                if (p := frame(cell)) is not None:
                    asked.append(p)
    pending.extend(asked)
    screens_left -= 1
    return {(apart if p.ask else pool).submit(result, p, ctx, gone, asker): p for p in asked}


def settled() -> None:
    """All is there but what runs on request: one button for those that wait for *Run*, and the page to download."""
    if len(unrun) > 1:
        all_at_once.button(tr("Run the {n} charts on request", n=amount(len(unrun))), icon=":material/play_arrow:", key="dashboard:run_all",
                           on_click=on_request.press, args=tuple(unrun))
    if html_slot is not None:
        as_page(results, html_slot)


# A rerun stops this script at its next Streamlit call: the queries not started yet are dropped, not waited for,
# those queued behind a DuckDB file's lock too (`gone`). One already running is stopped by `board.waited`.
# The reports that run on request have workers of their own: first to look for what was run already, then to run what their reader asked for.
pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="yamlboard-cell")
apart = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="yamlboard-request")
gone = threading.Event()
waits: dict[int | str, contextlib.ExitStack] = {}  # by cell: its seconds that pass, and *Cancel*
legends: dict[int, dict[str, dict[str, str]]] = {}  # by cell: the values each field colours, in the colours drawn
results: dict[int | str, tuple[Pending, tuple[pd.DataFrame, dict]]] = {}  # of the charts that were read, for the page to download
html_slot = page_slot.empty() if page_slot is not None else None
try:
    ctx = get_script_run_ctx()
    asker = for_cells()
    grid = first_screen.parts(dashboard.label if dashboard else "", dashboards.grid_rows(shown, columns), lambda c: c.height)
    screens_left = len(grid)
    futures: dict[Future, Pending] = {}  # those not given yet; a report on request goes back in when its reader asked for it
    unrun: list[str] = []  # the names of those that wait for *Run*
    drawn, read = False, 0
    for future, p in first_screen.in_order(grid, ask, left=futures):
        if p.key in waits:
            waits.pop(p.key).close()
        elif p.ask and isinstance(why := future.exception(), on_request.NotRun) and not why.had and requests[p.key].state.asked:
            with p.slot.container(height=p.height, border=False):
                waits[p.key] = contextlib.ExitStack()
                waits[p.key].enter_context(requests[p.key].waiting(dialect_at(p.place).stops))
            p = replace(p, ask=requests[p.key].ask(only=False))
            futures[apart.submit(result, p, ctx, gone, asker)] = p
        if p.key not in waits:
            if isinstance(future.exception(), on_request.NotRun):
                unrun.append(requests[p.key].name)
                with p.slot.container(height=p.height, border=False):
                    requests[p.key].prompt(future.exception().lost)
            else:
                if future.exception() is None:
                    results[p.key] = (p, future.result())
                with p.slot.container(), shown_errors():
                    legends[p.key] = draw(p, future) or {}
                    if p.ask and future.exception() is None:
                        on_request.tell_too_large(future.result()[0], st)
                if p.ask and future.exception() is None and newer(future.result()[0]):
                    with p.table:
                        requests[p.key].again()
        if not drawn and not screens_left and all(q.key in waits for q in futures.values()):
            drawn, read = True, len(results)
            settled()
    if not drawn:
        settled()
    elif html_slot is not None and len(results) > read:
        as_page(results, html_slot, once_more=True)
finally:
    gone.set()
    for stack in waits.values():
        stack.close()
    for each in (pool, apart):
        each.shutdown(wait=False, cancel_futures=True)
if draft:  # filled last: it offers the values the charts show
    titles = {f.name: f.title for c in shown if (r := cell_report(c)) is not None for f in r.fields}
    seen: dict[str, dict[str, str]] = {}  # a value two charts colour otherwise: the first one's, in the grid's order
    for p in reversed(pending):
        for field, drawn in legends.get(p.key, {}).items():
            seen.setdefault(field, {}).update(drawn)
    with colours, shown_errors():
        colour_picker(seen, titles)
if shown:
    with contextlib.nullcontext() if FRAMED else st.sidebar:  # out of the page's own flow; a frame has no sidebar
        first_screen.follow()
