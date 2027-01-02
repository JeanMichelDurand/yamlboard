"""The pages read ahead of their readers when new data is there: ``prepare`` in ``board.yml`` (docs/design/fresh-data.md).

What is asked here is what each page asks when it opens, built by the same functions (``dashboards.plan``, ``query``): the results are
found by their statement, so one that differed would be read for nobody. ``tests/test_prepare.py`` prepares the pages, opens them, and
counts what they still ask.

Nothing here has a reader: a report that binds a reader's value is left out. No Streamlit: ``board`` gives what reads and keeps.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from yamlboard import dashboards, kpi, settings
from yamlboard import query as q
from yamlboard.dashboards import Cell, Dashboard, Plan
from yamlboard.dialects import Dialect, as_offered
from yamlboard.region import Prepare
from yamlboard.said import Said
from yamlboard.schema import Report


@dataclass(frozen=True)
class Opening:
    """What one report's page, or one chart of a dashboard, asks when it opens."""

    page: str  # the name of the page on the list
    report: Report
    cell: Cell | None = None
    dashboard: Dashboard | None = None
    variable: str = ""  # not the chart: the values that the dashboard's filter on this field offers


NO_VERSION = "it has no `version`, nor has its datasource, so the board cannot know when its data changes"


def why_not(report: Report, url: Any) -> str | None:
    """Why the results of ``report``, which reads at ``url`` (``Workspace.url``), are not prepared; None: they are."""
    if report.sources:
        return "it joins several datasources, which is not prepared yet"
    if not getattr(url, "watched", ()):
        return NO_VERSION
    if report.reader_values:
        return "it binds a reader's values, which is not prepared yet"
    if report.cache == 0:
        return "its `cache` is off"
    return None


def openings(asked: Prepare, reports: Mapping[str, Report], found: list[Dashboard]) -> tuple[list[Opening], list[Said]]:
    """What the pages of the list ask, in its order, and the names that are no page."""
    out, wrong = [], []
    for i, name in enumerate(asked.dashboards):
        those = [d for d in found if name in (d.label, d.name, d.file)]
        those = [d for d in those if d.label == name] or those  # a name alone can be that of several folders
        if len(those) != 1:
            what = "several dashboards have this name: write the folder too, as the board lists it" if those else "no such dashboard"
            wrong.append(Said(f"prepare: dashboards: {name!r}: {what}", ("prepare", "dashboards", i), sorted(d.label for d in those or found)))
            continue
        drawn = [(report, cell) for cell in those[0].cells
                 if (report := reports.get(cell.report or "")) is not None and report.active and not cell.error]
        for v in those[0].variables:  # drawn above the charts, each report asked once
            first: dict[str, tuple[Report, Cell]] = {}
            for report, cell in drawn:
                if (f := report.field_map.get(v.field)) and f.filterable:
                    first.setdefault(report.id, (report, cell))
            if first and not next(iter(first.values()))[0].field_map[v.field].type.temporal:  # of dates, a calendar
                out += [Opening(name, r, c, those[0], v.field) for r, c in first.values()]
        out += [Opening(name, r, c, those[0]) for r, c in drawn]
    for i, rid in enumerate(asked.reports):
        report = reports.get(rid)
        if report is None or not report.active:
            wrong.append(Said(f"prepare: reports: {rid!r}: {'not active' if report else 'no such report'}", ("prepare", "reports", i),
                              sorted(k for k, r in reports.items() if r.active)))
            continue
        out.append(Opening(rid, report))
    return out, wrong


def problems(asked: Prepare, reports: Mapping[str, Report], found: list[Dashboard], urls: Mapping[str, Any]) -> tuple[list[Said], list[Said]]:
    """What is wrong in the list, and what to say of it. ``urls``: where each report reads, by its id."""
    every, wrong = openings(asked, reports, found)
    notes: list[Said] = []
    for kind, names in (("dashboards", asked.dashboards), ("reports", asked.reports)):
        for i, name in enumerate(names):
            of = [o.report for o in every if o.page == name and (o.dashboard is not None) == (kind == "dashboards")]
            reasons = {r.id: why_not(r, urls[r.id]) for r in of}
            at = ("prepare", kind, i)
            if reasons and set(reasons.values()) == {NO_VERSION}:
                wrong.append(Said(f"prepare: {kind}: {name!r}: " + (NO_VERSION if kind == "reports" else
                                  "none of its reports has a `version`, nor have their datasources, so the board cannot know when its data changes"), at))
                continue
            notes += [Said(f"prepare: {kind}: {name!r}: " + (f"report {rid!r} is not prepared: {why}" if kind == "dashboards" else
                           f"not prepared: {why}"), at) for rid, why in reasons.items() if why]
    return wrong, notes


# --- what a page asks ---------------------------------------------------------------------------------------------------


class Asks(Protocol):
    """What reads, and keeps what it read where the pages look for it."""

    errors: tuple[type[Exception], ...]  # what a KPI card's second statement may raise

    def dialect(self, place: q.Place) -> Dialect: ...
    def columns(self, place: q.Place, definition: str, params: dict[str, Any]) -> dict[str, str]: ...
    def fetch(self, place: q.Place, sql: str, binds: dict[str, Any]) -> Any: ...


@dataclass
class _Asked:
    """One report's statements, each with what they all take."""

    report: Report
    url: Any
    params: dict[str, Any]
    filters: list[q.Filter]
    asks: Asks

    def __post_init__(self) -> None:
        self.place = q.place(self.report, self.url, self.params)
        self.dialect = self.asks.dialect(self.place)
        self.cmap = self.asks.columns(self.place, self.report.own.model_dump_json(), self.params)

    def run(self, stmt: q.Statement) -> Any:
        return self.asks.fetch(self.place, stmt.sql, stmt.binds)

    def groups(self, rows: list[q.Group], columns: list[q.Group], measures: list[q.Measure]) -> None:
        self.run(q.aggregate(self.report, self.dialect, self.params, self.filters, rows, columns, measures, limit=q.MAX_GROUPS + 1,
                             columns_map=self.cmap))

    def chart(self, plan: Plan, measures: list[q.Measure]) -> None:
        """The chart of ``measures``, or the pivot."""
        rows, columns = plan.groups()
        split = plan.kept and bool(rows and columns)
        self.groups(rows, columns, measures[:1] if split else measures)
        if plan.kind.cards:
            kpi.compare(self.report, self.dialect, self.url, self.params, self.filters, measures, self.cmap,
                        lambda at, s: self.asks.fetch(at, s.sql, s.binds), self.asks.errors)
            return
        if split:
            self.groups(rows, [], measures[1:])
        for g in [g for g in rows + columns if g.grain and g.grain in q.PERIODS] if plan.hide_partial else []:
            self.run(q.extents(self.report, self.dialect, self.params, g, self.filters, columns_map=self.cmap))

    def map(self, m: q.Measure) -> None:
        if not q.map_takes(self.report, m):
            return
        levels = self.run(q.map_levels(self.report, self.dialect, self.params, self.filters, columns_map=self.cmap)).iloc[0].to_dict()
        self.run(q.map_points(self.report, self.dialect, self.params, self.filters, m, columns_map=self.cmap) if q.map_points_fit(self.report, levels)
                 else q.map_cells(self.report, self.dialect, self.params, q.map_grid(levels), self.filters, m, columns_map=self.cmap))

    def graph(self, m: q.Measure | None) -> None:
        self.run(q.graph_edges(self.report, self.dialect, self.params, self.filters, m, columns_map=self.cmap))

    def gantt(self) -> None:
        self.run(q.gantt_rows(self.report, self.dialect, self.params, self.filters, columns_map=self.cmap))

    def values(self, name: str, period: q.Filter | None) -> None:
        self.run(q.distinct_values(self.report, self.dialect, self.params, name, [period] if period and period.field != name else [],
                                   limit=dashboards.VALUES_LIMIT, columns_map=self.cmap))


def read(one: Opening, url: Any, asks: Asks) -> None:
    """Ask all that the page asks when it opens, in the period that ends now (``times.holding``). What refuses a report, or stops a
    query, is raised."""
    report, d = one.report, one.dashboard
    if d is None or one.cell is None:
        _report(report, url, asks)
        return
    if one.variable:
        plan = dashboards.plan(one.cell, report, d.settings)
        _asked(report, url, plan, asks).values(one.variable, plan.period_filter)
        return
    plan = dashboards.plan(one.cell, report, one.cell.settings.over(d.settings), d.variables)
    asked = _asked(report, url, plan, asks)
    plan = dashboards.with_grains(plan, report, asked.params)
    if plan.mode == "Map":
        if plan.measures:
            asked.map(plan.measures[0])
    elif plan.mode == "Graph":
        asked.graph(next(iter(plan.measures), None))
    elif plan.mode == "Gantt":
        asked.gantt()
    else:
        asked.chart(plan, plan.shown)


def _asked(report: Report, url: Any, plan: Plan, asks: Asks) -> _Asked:
    return _Asked(report, url, q.coerce_parameters(report, plan.raw_params, None), plan.filters, asks)


def _report(report: Report, url: Any, asks: Asks) -> None:
    """The Reports page, as a reader finds it who has chosen nothing (``report_view``)."""
    opened = Cell(report.id)
    params = q.coerce_parameters(report, dashboards.plan(opened, report).raw_params, None)
    report = as_offered(report, asks.dialect(q.place(report, url, params)))
    plan = dashboards.with_grains(dashboards.plan(opened, report), report, params)
    asked = _Asked(report, url, params, plan.filters, asks)
    drawn = settings.opens_on(report)
    if drawn == "Gantt":
        asked.gantt()
    elif plan.measures and drawn == "Graph":
        asked.graph(plan.measures[0])
    elif plan.measures and drawn == "Map":
        asked.map(plan.measures[0])
    elif plan.measures:
        asked.chart(plan, plan.measures)
