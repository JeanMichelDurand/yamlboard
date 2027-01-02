"""The pages read ahead of their readers when new data is there: ``prepare`` in ``board.yml`` (docs/design/fresh-data.md).

What is asked here is what each page asks when it opens, built by the same functions (``dashboards.plan``, ``query``): the results are
found by their statement, so one that differed would be read for nobody. ``tests/test_prepare.py`` prepares the pages, opens them, and
counts what they still ask.

Nothing here has a reader: a report that binds a reader's value is left out. No Streamlit: ``board`` gives what reads and keeps.
"""

from __future__ import annotations

import logging
import os
import random
import threading
import time
from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from yamlboard import choices, dashboards, kpi, logs, settings
from yamlboard import query as q
from yamlboard.dashboards import Cell, Dashboard, Plan
from yamlboard.dialects import Dialect, as_offered
from yamlboard.engine import all_watched, watched_by
from yamlboard.names import RESULTS_VAR
from yamlboard.region import Prepare
from yamlboard.results import ROOM
from yamlboard.said import Said
from yamlboard.schema import Report

log = logging.getLogger(logs.LOGGER)

REST = 60.0  # seconds from the end of a round to the next one, whatever comes in between
RETRY = 1800.0  # seconds at most before a page that failed is read again: a minute, then twice as long each time it fails
SPREAD = 60.0  # seconds at most that a new day waits, by chance: the replicas do not all ask at midnight
LEAST = 1.0  # second between two turns of a thread that nobody called, whatever it waits for
TICK = 30.0  # seconds between two looks at the folder, at the day, and at versions that say nothing by themselves


@dataclass(frozen=True)
class Opening:
    """What one report's page, or one chart of a dashboard, asks when it opens."""

    page: str  # the name of the page on the list
    report: Report
    cell: Cell | None = None
    dashboard: Dashboard | None = None
    variable: str = ""  # not the chart: the values that the dashboard's filter on this field offers


NO_VERSION = "it has no `version`, nor has its datasource, so the board cannot know when its data changes"


def why_not(report: Report, url: Any, one: Opening | None = None) -> str | None:
    """Why the results of ``report``, which reads at ``url`` (``Workspace.url``), are not prepared as ``one`` asks for them, its own
    page by default; None: they are."""
    if report.on_request:
        return "it runs when a reader asks for it (`run: on_request`), and would be run each time its data changes"
    if not watched_by(url):
        return NO_VERSION
    if not all_watched(url):
        name = next(n for n, u in url.items() if not getattr(u, "watched", ()))
        return f"its source {name!r} has no `version`, so the board cannot know when its data changes"
    if report.reader_values:
        return "it binds a reader's values, which is not prepared yet"
    if report.cache == 0:
        return "its `cache` is off"
    try:
        q.coerce_parameters(report, _plan(one or Opening(report.id, report)).raw_params)
    except q.InvalidParameters as e:
        return f"it shows nothing before a reader fills in its parameters ({'; '.join(e.problems)})"
    return None


def _plan(one: Opening) -> Plan:
    """The chart as it opens: a cell of a dashboard can give the report's parameters."""
    if one.cell is None or one.dashboard is None:
        return dashboards.plan(Cell(one.report.id), one.report)
    if one.variable:  # its values are asked whatever the other variables hold
        return dashboards.plan(one.cell, one.report, one.dashboard.settings)
    return dashboards.plan(one.cell, one.report, one.cell.settings.over(one.dashboard.settings), one.dashboard.variables)


BRIEF = "without a `cache`, on the report or its datasource, it is ready only for the board's `--cache-ttl`, 10 minutes by default"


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
            of = [o for o in every if o.page == name and (o.dashboard is not None) == (kind == "dashboards")]
            reasons = list(dict.fromkeys((o.report.id, why_not(o.report, urls[o.report.id], o)) for o in of if not o.variable))
            ready = {rid for rid, why in reasons if not why}
            lists = [(o, why) for o in of if o.variable and o.report.id in ready and (why := why_not(o.report, urls[o.report.id], o))]
            at = ("prepare", kind, i)
            if reasons and {why for _, why in reasons} == {NO_VERSION}:
                wrong.append(Said(f"prepare: {kind}: {name!r}: " + (NO_VERSION if kind == "reports" else
                                  "none of its reports has a `version`, nor have their datasources, so the board cannot know when its data changes"), at))
                continue
            notes += [Said(f"prepare: {kind}: {name!r}: " + (f"report {rid!r} is not prepared: {why}" if kind == "dashboards" else
                           f"not prepared: {why}"), at) for rid, why in reasons if why]
            notes += [Said(f"prepare: {kind}: {name!r}: its filter on {o.variable!r}: the values that come from report {o.report.id!r} are not prepared: {why}",
                           at) for o, why in lists]
            notes += [Said(f"prepare: {kind}: {name!r}: " + (f"report {rid!r}: " if kind == "dashboards" else "") + BRIEF, at)
                      for rid in dict.fromkeys(o.report.id for o in of if o.report.cache is None) if rid in ready]
    return wrong, notes


# --- what a page asks ---------------------------------------------------------------------------------------------------


class Asks(Protocol):
    """What reads, and keeps what it read where the pages look for it."""

    errors: tuple[type[Exception], ...]  # what a KPI card's second statement may raise

    def dialect(self, place: q.Place) -> Dialect: ...
    def columns(self, place: q.Place, definition: str, params: dict[str, Any]) -> dict[str, str]: ...
    def fetch(self, place: q.Place, sql: str, binds: dict[str, Any]) -> Any: ...
    def search(self, place: q.Place, sql: str, binds: dict[str, Any], about: str) -> Any: ...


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

    def labels(self, opened: bool = False) -> None:
        """What the lists of their fields call the values filtered on, and on a report's page (``opened``) the parameters' values. Not of a list read elsewhere, which the version says nothing of."""
        of: dict[str, choices.Item] = {**self.report.field_map, **{f":{p.name}": p for p in self.report.parameters}}
        held = {f":{name}": values for name, values in choices.picked(self.report, self.params).items()} if opened else {}
        for name, values in {**held, **choices.chosen(self.report.field_map, self.filters)}.items():
            if choices.apart(self.report, item := of[name]):
                continue
            choices.check(listed := choices.listing(self.report, item), self.dialect)
            columns = self.asks.columns(self.place, listed.model_dump_json(), choices.bound(listed, None))
            stmt = choices.by_value(self.report, item, self.dialect, values, None, columns, self.params, self.filters)
            self.asks.search(self.place, stmt.sql, stmt.binds, item.name)

    def first_choices(self) -> None:
        """What a parameter's list shows before anything is typed, when it does: on a report's page, its box is there at once."""
        for p in self.report.parameters:
            if p.choices and choices.ready(p.choices, "") and not choices.apart(self.report, p):
                choices.check(listed := choices.listing(self.report, p), self.dialect)
                columns = self.asks.columns(self.place, listed.model_dump_json(), choices.bound(listed, None))
                stmt = choices.search(self.report, p, self.dialect, "", self.params, (), None, columns)
                self.asks.search(self.place, stmt.sql, stmt.binds, p.name)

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
        plan = _plan(one)
        _asked(report, url, plan, asks).values(one.variable, plan.period_filter)
        return
    plan = _plan(one)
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
    asked.labels(opened=True)
    asked.first_choices()
    drawn = settings.opens_on(report)
    if drawn == "Gantt":
        asked.gantt()
    elif plan.measures and drawn == "Graph":
        asked.graph(plan.measures[0])
    elif plan.measures and drawn == "Map":
        asked.map(plan.measures[0])
    elif plan.measures:
        asked.chart(plan, plan.measures)


# --- when ---------------------------------------------------------------------------------------------------------------


def files(folder: Path, datasources: str | None) -> tuple[Any, ...]:
    """What changes when a file of the reports folder does: its reports, its dashboards, its SQL. Cheap: nothing is read."""
    found = [p for p in folder.rglob("*") if p.suffix in (".yml", ".yaml", ".json", ".sql")] + ([Path(datasources)] if datasources else [])
    return tuple(sorted((str(p), s.st_mtime_ns, s.st_size) for p in found if (s := _stat(p))))


def _stat(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except OSError:  # taken away meanwhile
        return None


@dataclass(frozen=True)
class Now:
    """What a page would be read under: what was read before is not found any more once ``key``, the version, or ``day`` is another."""

    key: Hashable
    known: Any  # for ``Board.read``
    day: Hashable = None


class Board(Protocol):
    """What the rounds need of the board."""

    def where(self, url: Any) -> Hashable:
        """What tells a datasource from another."""

    def look(self, url: Any, wait: bool) -> Now | None:
        """What is known of the data there, read before anything else. None: nothing for now. ``wait``: for a first look."""

    def read(self, one: Opening, url: Any, known: Any) -> Callable[[], str]:
        """Read it, and give what tells later why it is not there any more: ``results.ROOM``, ``results.OLD``, or ``""``, it is."""


@dataclass
class _Line:
    """The pages of one datasource, in the order of the list: one query at a time there, whatever the others do."""

    name: str
    pages: list[tuple[Opening, Any]] = field(default_factory=list)
    done: dict[int, tuple[Hashable, Hashable]] = field(default_factory=dict)  # by place in ``pages``: the key and the day it was read under
    lost: dict[int, Callable[[], str]] = field(default_factory=dict)  # of those that were read: what ``Board.read`` gave
    failed: dict[int, tuple[int, float]] = field(default_factory=dict)  # how many times in a row, and when it is read again
    holds: tuple[Hashable, float] | None = None  # a new day, and until when it waits
    ended: float | None = None  # the last round
    rounds: int = 0
    unready: int = 0  # the rounds that ended with a page not ready
    running: bool = False  # it has a thread


def _on(report: Report) -> str:
    """The names of what it reads, for the log and the metrics."""
    return " + ".join(dict.fromkeys(s.datasource for s in report.sources.values())) or report.datasource


class Rounds:
    """Reads the pages again each time their data changes (``wake``, or a look every ``TICK``). A round reads what changed, then once more
    what changed meanwhile, and ends: data that changes all the time neither keeps it running nor leaves the last pages out.
    A page that fails is read again a minute later, then less and less often (``RETRY``).
    ``threads`` False: nothing runs by itself (``turn``), for tests."""

    def __init__(self, board: Board, threads: bool = True, clock: Callable[[], float] = time.monotonic,
                 spread: Callable[[], float] = lambda: random.uniform(0, SPREAD)) -> None:
        self._board, self._threads, self._clock, self._spread = board, threads, clock, spread
        self._changed = threading.Condition()
        self._lines: dict[Hashable, _Line] = {}
        self._calls = 0  # of ``wake``
        self._told: set[str] = set()

    def show(self, pages: Iterable[tuple[Opening, Any]]) -> None:
        """The list as it is now, each with where it reads (``Workspace.url``)."""
        with self._changed:
            new: dict[Hashable, list[tuple[Opening, Any]]] = {}
            for one, url in pages:
                new.setdefault(self._board.where(url), []).append((one, url))
            for where in dict.fromkeys([*self._lines, *new]):
                found = new.get(where, [])
                line = self._lines.setdefault(where, _Line(_on(found[0][0].report) if found else ""))
                line.pages, line.done, line.lost, line.failed, line.holds = found, {}, {}, {}, None
                if self._threads and found and not line.running:
                    line.running = True
                    threading.Thread(target=self._loop, args=(line,), name="yamlboard-prepare", daemon=True).start()
            self._told.clear()
            self._calls += 1
            self._changed.notify_all()

    def wake(self) -> None:
        """Something may have changed."""
        with self._changed:
            self._calls += 1
            self._changed.notify_all()

    def figures(self) -> dict[str, tuple[int, int]]:
        """By datasource: the rounds that ended, and those that left a page not ready."""
        out: dict[str, tuple[int, int]] = {}
        with self._changed:
            for line in self._lines.values():
                rounds, unready = out.get(line.name, (0, 0))
                out[line.name] = (rounds + line.rounds, unready + line.unready)
        return out

    def turn(self) -> int:
        """The round of each datasource that is due, in this thread; how many. Only without threads."""
        return sum(self._round(line) for line in list(self._lines.values()))

    def _loop(self, line: _Line) -> None:
        while True:
            with self._changed:
                calls = self._calls
                if not line.pages:
                    line.running = False  # with the lock: ``show`` starts another
                    return
            try:
                self._round(line)
            except Exception as e:  # noqa: BLE001 — the next round may do
                self._say(f"prepare: the pages on {line.name}: {type(e).__name__}")
            with self._changed:
                rest = 0.0 if line.ended is None else line.ended + REST - self._clock()
                if rest > 0:
                    self._changed.wait_for(lambda: False, min(rest, TICK))  # whoever calls: not before
                else:
                    left = line.holds[1] - self._clock() if line.holds else 0.0  # over: nothing to wait for but a change
                    self._changed.wait_for(lambda calls=calls: self._calls != calls, max(LEAST, min(left, TICK)) if left > 0 else TICK)

    def _round(self, line: _Line) -> bool:
        with self._changed:
            pages, done, lost, failed = line.pages, line.done, line.lost, line.failed
        began, read = self._clock(), set[int]()
        if line.ended is not None and began - line.ended < REST:
            return False
        first = self._due(line, wait=line.ended is None)
        if all(now is None or self._waits(line, i, now) for i, now in first):
            return False
        for due in (first, None):  # then once more, for what was read under what is not the last version any more
            for i, now in self._due(line) if due is None else due:
                if pages is not line.pages:  # another list since: the next round reads it
                    break
                now = now and self._board.look(pages[i][1], False)  # of now, not of when the round began
                if now is None or self._waits(line, i, now):
                    continue
                done[i] = now.key, now.day
                read.add(i)
                if found := self._read(*pages[i], now.known):
                    lost[i] = found
                    failed.pop(i, None)
                else:
                    lost.pop(i, None)
                    times = failed[i][0] + 1 if i in failed else 1
                    failed[i] = times, self._clock() + min(REST * 2 ** min(times - 1, 10), RETRY)
        gone = {i: why for i, tell in lost.items() if (why := tell())}
        due = self._due(line)
        left = {*failed, *gone, *(i for i, _ in due)} if pages is line.pages else set(range(len(pages)))
        with self._changed:
            line.ended, line.rounds, line.unready = self._clock(), line.rounds + 1, line.unready + bool(left)
        log.info("prepare: %d of %d ready on %s, %d read in %.1f s", len(pages) - len(left), len(pages), line.name, len(read), line.ended - began)
        if ROOM in gone.values():
            self._say(f"prepare: the results of the pages on {line.name} do not all fit in the memory for them: the first ones were dropped. Take "
                      f"pages out of the list, or raise {RESULTS_VAR}")
        return True

    def _a_day(self, line: _Line, i: int, now: Now | None) -> bool:
        """Whether the day alone is another for this page: no new data, and no failure to try again now."""
        before, failed = line.done.get(i), line.failed.get(i)
        return bool(now and before and before[0] == now.key and before[1] != now.day and not (failed and failed[1] <= self._clock()))

    def _waits(self, line: _Line, i: int, now: Now | None) -> bool:
        """Whether it is left for later: a new day waits a little, whatever the other pages do."""
        if not self._a_day(line, i, now):
            return False
        if line.holds is None or line.holds[0] != now.day:  # drawn once a day: a version that comes and goes does not put it off
            line.holds = now.day, self._clock() + self._spread()
        return self._clock() < line.holds[1]

    def _due(self, line: _Line, wait: bool = False) -> list[tuple[int, Now | None]]:
        """The pages that are not read under what is known now, and those that failed and are to be tried again, with that. None: nothing
        is known, so they are not ready either."""
        with self._changed:
            pages, done, failed = line.pages, line.done, line.failed
        now, clock = [self._board.look(url, wait) for _, url in pages], self._clock()
        return [(i, x) for i, x in enumerate(now) if x is None or (x.key, x.day) != done.get(i) or (i in failed and failed[i][1] <= clock)]

    def _read(self, one: Opening, url: Any, known: Any) -> Callable[[], str] | None:
        try:
            return self._board.read(one, url, known)
        except Exception as e:  # noqa: BLE001 — this page's: the others are read
            # Not its text, which can quote the data: a query that failed has its own line, with its run.
            self._say(f"prepare: {one.page}: report {one.report.id} is not ready: {type(e).__name__}")
            return None

    def _say(self, why: str) -> None:
        if why not in self._told:
            self._told.add(why)
            log.warning("%s", why)
