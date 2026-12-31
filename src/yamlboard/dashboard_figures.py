"""A dashboard's figures with no browser, for one person: what ``yamlboard send`` writes in a message, and what an HTML
file draws (``html_dashboard``).

The same steps as the Dashboards page: the charts of reports the person may not see are left out
(``kept_dashboards.without``), each cell is planned (``dashboards.plan``), its parameters checked with the person's
reader values, its statement built by ``query``. What a chart draws is given as a table; a map, a schedule and a graph
are named only, as a table says nothing of them.

Pure: no Streamlit.
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, TypeVar

import pandas as pd
from sqlalchemy.exc import ArgumentError

from yamlboard import charts, dashboards, formats, kept_dashboards, kpi, logs, times
from yamlboard import query as q
from yamlboard.dashboards import Cell, Dashboard, Plan
from yamlboard.dialects import Dialect
from yamlboard.engine import DB_ERRORS, SourceSetupError, Workspace, columns_for, dialect_of, error_text, redact, run
from yamlboard.i18n import number, tr, trn
from yamlboard.schema import AxisDef, ChartType, Report
from yamlboard.sources import engine_at

log = logging.getLogger(logs.LOGGER)
T = TypeVar("T")
MAX_ROWS = 20  # of a table; a choice, to read on a phone
MAX_COLUMNS = 6  # the most values of a split that become columns


@dataclass(frozen=True)
class Panel:
    """One chart. ``note``: what is left out, or why there is no table. ``failed``: it says nothing, for a
    reason the operator can mend: a query that did not run, a report that is gone."""

    title: str
    about: str = ""  # what it shows, its period, its filters, when it was read
    header: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    note: str = ""
    failed: bool = False
    report: str = ""  # whose figures it holds, for the audit trail; "" when it holds none
    runs: tuple[tuple[str | None, int], ...] = ()  # each query it was made with: its run's id, and the rows it returned


@dataclass
class Reads:
    """The statements of one mailing, each run once for the people it is the same for: their values are among its binds,
    as in the board's cache."""

    kept: dict[tuple[Any, ...], Any] = field(default_factory=dict)

    def __call__(self, place: q.Place, statement: q.Statement) -> pd.DataFrame:
        return self.once(("run", statement.sql, _typed(statement.binds)), place,
                         lambda: run(engine_at(place), statement)).copy()

    def columns(self, place: q.Place, report: Report, params: Mapping[str, Any]) -> dict[str, str]:
        return self.once(("columns", report.id, _typed(params)), place,
                         lambda: columns_for(engine_at(place), report, dict(params)))

    def once(self, key: tuple[Any, ...], place: q.Place, make: Callable[[], Any]) -> Any:
        key = (place if isinstance(place, str) else place.key, *key)
        if key not in self.kept:
            self.kept[key] = make()
        return self.kept[key]


@dataclass
class Noted:
    """``read`` for one chart, which keeps what each query returned."""

    read: Reads
    runs: list[tuple[str | None, int]] = field(default_factory=list)

    def __call__(self, place: q.Place, statement: q.Statement) -> pd.DataFrame:
        df = self.read(place, statement)
        self.runs.append((df.attrs.get("run_id"), len(df)))
        return df


def _typed(binds: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(f"{k}={v!r}" for k, v in sorted(binds.items()))  # 1 is not True


def seen_by(d: Dashboard, ws: Workspace, hidden: Collection[str]) -> Dashboard:
    """``d`` without what someone who may not see the ``hidden`` reports is told nothing of."""
    return kept_dashboards.without(d, hidden, ws.reports)[0]


def panels(d: Dashboard, ws: Workspace, values: Mapping[str, tuple[Any, ...]] | None, read: Reads) -> list[Panel]:
    """Each chart of ``d`` (``seen_by``), computed with the reader ``values`` of the person it is for."""
    return [each(c, d, ws, values, read, _table) for c in d.cells]


def only_there(mode: str) -> str:
    """Why a map, a schedule or a graph is not drawn here, by a plan's mode."""
    return {"Map": tr("This map shows on the board only."), "Gantt": tr("This schedule shows on the board only."),
            "Graph": tr("This graph shows on the board only.")}[mode]


def each(cell: Cell, d: Dashboard, ws: Workspace, values: Mapping[str, tuple[Any, ...]] | None, read: Reads,
         make: Callable[..., T], colors: Mapping[str, Mapping[str, str]] | None = None) -> T | Panel:
    """What ``make`` makes of one chart, given its title, what it shows, its report, its plan, its parameters, where it
    reads and in which SQL, ``ws`` and ``read``; a ``Panel`` that says why there is none. ``colors``: the dashboard's palette."""
    report = ws.reports.get(cell.report or "")
    title = cell.title or (report.title if report else cell.report) or tr("Chart")
    if report is None or not report.active or cell.error:
        return Panel(title, note=tr("This chart cannot be shown."), failed=True)
    opened = False
    try:
        titles = dashboards.filter_titles(r for c in d.cells if (r := ws.reports.get(c.report or "")) and r.active)
        plan = dashboards.plan(cell, report, cell.settings.over(d.settings), d.variables, colors, titles)
        params = q.coerce_parameters(report, plan.raw_params, values)
        plan = dashboards.with_grains(plan, report, params)
        about = " · ".join(x for x in (dashboards.chart_title(plan, report), plan.period, *(
            dashboards.filter_text(f, report) for f in plan.filters if f.field in report.field_map),
            *dashboards.not_applied(plan)) if x)
        if plan.mode != "Chart":
            return Panel(title, about, note=only_there(plan.mode))
        with logs.context(report=report.id, view="Dashboard", dashboard=d.label):
            place = q.place(report, ws.url(report), params)
            dialect = dialect_of(engine_at(place))
            opened = True
            return make(title, about, report, plan, params, place, dialect, ws, read)
    except (q.InvalidParameters, q.NotAllowed, q.ColumnMismatch) as e:
        log.warning("report %s of the dashboard %s: %s", report.id, d.label, e)
        return Panel(title, note=tr("This chart cannot be shown."), failed=True)
    except DB_ERRORS as e:  # nor in the message: a value of someone else's row
        # Not its text: it can quote the row-level values of the person it is for. The run's own line of the log says more.
        # What comes before any connection has no such line, and names only what is written in the files.
        said = f"{type(e).__name__}, run {getattr(e, 'run_id', '-')}"
        if not opened and not hasattr(e, "run_id") and isinstance(e, SourceSetupError | ArgumentError):
            said = redact(error_text(e))
        log.warning("report %s of the dashboard %s: %s", report.id, d.label, said)
        return Panel(title, note=tr("This chart could not be read from its database."), failed=True)
    except Exception as e:  # noqa: BLE001 — a datasource that cannot be opened (a variable not set, a driver missing) is this chart's
        # An error met while reading rows, or while computing with them, can quote one: its text is written only when
        # the datasource was not open yet, else where it was.
        said = (f"{type(e).__name__}, run {e.run_id}" if hasattr(e, "run_id") else
                f"{type(e).__name__} at {_line(e)}" if opened else redact(error_text(e)))
        log.warning("report %s of the dashboard %s: %s", report.id, d.label, said)
        return Panel(title, note=tr("This chart could not be read from its database."), failed=True)


def _line(e: Exception) -> str:
    """The last line of ours that ``e`` went through, not pandas'."""
    return [f"{Path(x.filename).name}:{x.lineno}" for x in traceback.extract_tb(e.__traceback__)
            if Path(x.filename).is_relative_to(Path(__file__).parent)][-1]


def _table(title: str, about: str, report: Report, plan: Plan, params: dict[str, Any], place: q.Place, dialect: Dialect,
           ws: Workspace, read: Reads) -> Panel:
    cmap = read.columns(place, report, params)
    rows, columns = plan.groups()
    noted = Noted(read)
    df = noted(place, q.aggregate(report, dialect, params, plan.filters, rows, columns, plan.shown[:1] if plan.kept else
                                 plan.shown, limit=q.MAX_GROUPS + 1, columns_map=cmap))
    about = " · ".join(x for x in (about, times.as_of(df.attrs.get("read_at"), report.time_zone)) if x)
    made = _drawn(title, about, report, plan, params, place, ws.url(report), dialect, cmap, df, noted)
    return replace(made, report=report.id, runs=tuple(noted.runs))


def _drawn(title: str, about: str, report: Report, plan: Plan, params: dict[str, Any], place: q.Place, url: Any,
           dialect: Dialect, cmap: dict[str, str], df: pd.DataFrame, read: Noted) -> Panel:
    rows, columns = plan.groups()
    df = q.numbers(report, df, plan.shown)  # or refused, naming the field
    if plan.kind.cards or not rows + columns:
        was = kpi.compare(report, dialect, url, params, plan.filters, plan.shown, cmap, read,
                          DB_ERRORS) if plan.kind.cards else kpi.Compared()
        return _cards(title, about, report, plan, kpi.values(df, plan.shown), was)
    more = len(df) > q.MAX_GROUPS
    df = df.head(q.MAX_GROUPS)
    if plan.kept:  # `view.split_first`: the others are the row group's own value, as the board draws them
        totals = read(place, q.aggregate(report, dialect, params, plan.filters, rows, (), plan.shown[1:],
                                         limit=q.MAX_GROUPS + 1, columns_map=cmap))
        df = df.merge(totals[[rows[0].field, *(m.alias for m in plan.shown[1:])]], on=rows[0].field, how="left")
        df = q.numbers(report, df, plan.shown)
    said = None
    if rows:  # as the board: no chart whose total would be false, and why (``charts.instead``)
        (x,), split = rows, columns[0] if columns else None
        kind, fmt, said = charts.instead(df, plan.kind, report, x.field, plan.shown, split and split.field, plan.fmt, x.grain,
                                         split and split.grain)
        plan = replace(plan, kind=kind, fmt=fmt, measures=plan.shown)
    left_out = ""
    if plan.hide_partial:
        keep = pd.Series(True, index=df.index)
        for g in [g for g in rows + columns if g.grain and g.grain in q.PERIODS]:
            span = read(place, q.extents(report, dialect, params, g, plan.filters, columns_map=cmap))
            keep &= q.complete_periods(df[g.field], report, g.field, g.grain, params, plan.filters, spans=span)
        if hidden := int((~keep).sum()):
            left_out = trn("{n} partial hidden", "{n} partial hidden", hidden) + "."
        df = df[keep]
    if not len(df):
        return Panel(title, about, note=" ".join(x for x in (tr("No data."), left_out) if x))
    made = _grid(title, about, report, plan, df, rows, columns, more)
    return replace(made, note=" ".join(x for x in (said, made.note, left_out) if x))


def _axis(plan: Plan, report: Report, m: q.Measure) -> AxisDef:
    return charts.money(report, [m], plan.fmt.axis(plan.fmt.axis_of(m.alias)))


def _number(plan: Plan, report: Report, m: q.Measure, v: Any) -> str:
    return "–" if v is None or pd.isna(v) else kpi.number(v, _axis(plan, report, m), formats.of(report))


def _cards(title: str, about: str, report: Report, plan: Plan, now: dict[str, Any], was: kpi.Compared) -> Panel:
    rows, names = [], charts.series_names(report, plan.shown)
    for m in plan.shown:
        old = (was.values or {}).get(m.alias)
        axis = _axis(plan, report, m)
        change = () if was.values is None else (
            "–" if old is None or now[m.alias] is None else kpi.change(now[m.alias], old, axis, formats.of(report)),)
        rows.append((names[m.alias], _number(plan, report, m, now[m.alias]), *change))
    header = ("", tr("Value")) if was.values is None else ("", tr("Value"), tr("Change"))
    return Panel(title, about, header, tuple(rows), was.note.replace("`", ""))


def _grid(title: str, about: str, report: Report, plan: Plan, df: pd.DataFrame, rows: list[q.Group],
          columns: list[q.Group], more: bool) -> Panel:
    """The first group down, the second across when it has few values and one measure is split."""
    groups, fields, fm = rows + columns, report.field_map, formats.of(report)

    def texts(g: q.Group) -> pd.Series:
        temporal = fields[g.field].type.temporal
        shown = charts._text(df[g.field], temporal, g.grain, report.first_day, fields[g.field].zone)
        return shown.map(fm.say) if temporal else shown

    label = {g.field: texts(g) for g in groups}
    first, m = groups[0], plan.shown[0]
    names = list(dict.fromkeys(label[first.field]))  # in the field's order, as the statement gives them
    dated, total, said = fields[first.field].type.temporal, len(names), []
    if not dated and (plan.fmt.sort_by_value or total > MAX_ROWS):
        names = charts.by_value(df, ChartType.BAR, report, first.field, m, replace(plan.fmt, sort_by_value=True),
                                *((columns[0].field, columns[0].grain) if rows and columns else ())) or names
    if total > MAX_ROWS:
        names = names[-MAX_ROWS:] if dated else names[:MAX_ROWS]
        said.append(tr("The last {n} of {total}", n=MAX_ROWS, total=number(total)) if dated else
                    tr("The highest {n} of {total}", n=MAX_ROWS, total=number(total)))
    if more:
        said.append(tr("More than {n} groups: only the first were read", n=number(q.MAX_GROUPS)))
    others = plan.shown[1:] if plan.kept else []
    names_of = charts.series_names(report, plan.shown)
    if others:
        said.append(tr("{measures}: all the values of {field} together", field=fields[columns[0].field].title,
                       measures=", ".join(names_of[x.alias] for x in others)))
    note = "; ".join(said) + ("." if said else "")
    across = list(dict.fromkeys(label[columns[0].field])) if rows and columns else []
    if across and len(across) <= MAX_COLUMNS and (others or len(plan.shown) == 1):
        cells = {(r, c): v for r, c, v in zip(label[first.field], label[columns[0].field], df[m.alias], strict=True)}
        whole = {(r, x): v for x in others for r, v in zip(label[first.field], df[x.alias], strict=True)}
        table = [(n, *(_number(plan, report, m, cells.get((n, c))) for c in across),
                  *(_number(plan, report, x, whole.get((n, x))) for x in others)) for n in names]
        header = (fields[first.field].title, *across, *(names_of[x.alias] for x in others))
        return Panel(title, about, header, tuple(table), note)
    header = (*(fields[g.field].title for g in groups), *names_of.values())
    place = {n: i for i, n in enumerate(names)}
    lines = [(place[n], (*(label[g.field].loc[i] for g in groups), *(_number(plan, report, x, df[x.alias].loc[i]) for x in plan.shown)))
             for i, n in label[first.field].items() if n in place]
    lines.sort(key=lambda x: x[0])
    if len(lines) > MAX_ROWS:
        note = " ".join(x for x in (tr("The first {n} lines of {total}.", n=MAX_ROWS, total=number(len(lines))), said[-1] + "." if others else "") if x)
    return Panel(title, about, header, tuple(line for _, line in lines[:MAX_ROWS]), note)
