"""``yamlboard export``: run a report's view with no browser and write the result to a CSV, Excel or HTML file.

The same code as the board: the report's SQL, the query builder (every value bound), the coerced parameters and
rules, the datasources file. What differs is who reads: nobody is signed in, so the access rules are applied as
described in ``check_access``, and a report that binds the reader's values is refused (never run with empty ones).

Exit codes, for a scheduler:

  0  written
  1  the database failed (connection, SQL)
  2  usage or configuration: unknown report or view, invalid parameters, a broken report, datasources or access.yml
  3  written, but cut: more than ``query.MAX_GROUPS`` groups, ``export.max_rows()`` rows, or ``html_report.MAX_ROWS``
     rows in an HTML file's table
  4  refused by the access rules
  5  the output file, or the audit trail (``--audit``) once the export has run, could not be written
"""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy.exc import ArgumentError, NoSuchModuleError

from yamlboard import (
    access,
    audit,
    dashboard_figures,
    dashboards,
    export,
    html_dashboard,
    html_file,
    html_report,
    logs,
    settings,
    theme,
)
from yamlboard import query as q
from yamlboard.engine import DB_ERRORS, SourceSetupError, Workspace, columns_for, dialect_of, error_text, every_row, run
from yamlboard.i18n import language, mailed, spoken
from yamlboard.schema import Report, ReportError, load_report
from yamlboard.sources import engine_at

OK, DB_FAILED, USAGE, TRUNCATED, REFUSED, WRITE_FAILED = 0, 1, 2, 3, 4, 5
VIEWS = ("aggregate", "detail")
_VIEW_ALIASES = {"chart": "aggregate", "pivot": "aggregate"}
FORMATS = {"csv": "CSV", "xlsx": "XLSX", "html": "HTML"}


class Failed(Exception):
    """The export stops with ``code``; ``str(self)`` is the one line printed."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def find_report(ws: Workspace, folder: Path, name: str) -> Report:
    """``name``: a report id of ``folder``, or the path of a report file in it."""
    if name in ws.reports:
        return ws.reports[name]
    if name in ws.errors:
        raise Failed(USAGE, ws.errors[name])
    path = Path(name)
    if path.suffix in (".yml", ".yaml") and path.is_file():
        try:
            rid = load_report(path, folder).id
        except ReportError as e:
            raise Failed(USAGE, str(e)) from e
        if rid in ws.reports:
            return ws.reports[rid]
        if rid in ws.errors:
            raise Failed(USAGE, ws.errors[rid])
    raise Failed(USAGE, f"no report {name!r} in {folder}: ids are {', '.join(sorted(ws.reports)) or '(none)'}")


def check_access(report: Report, folder: Path, held: Sequence[str]) -> None:
    """Refuse a report the access rules keep from the export.

    Export has no signed-in reader. Without ``access.yml`` every report exports (as on the board). With one, a
    report naming no ``rights`` exports; one naming rights needs ``--rights`` naming a right it lists, each defined
    in ``access.yml``: the person who runs the command already reads the reports and their credentials, so the
    sign-in gate adds nothing, but a schedule must say which right it acts under. A report that binds the reader's
    values (``:reader_<name>``, row-level security) is always refused: with no reader it would return every row or none.
    """
    if report.reader_values:
        raise Failed(REFUSED, f"report {report.id!r} binds the reader's values (:reader_...): "
                     "it can only run for a signed-in reader, not from export")
    try:
        rules = access.load(folder)
    except access.AccessError as e:
        raise Failed(USAGE, str(e)) from e
    if rules is None:
        if held:
            raise Failed(USAGE, f"--rights given but {folder} has no {access.ACCESS_FILE}")
        return
    if undefined := rules.undefined(held):
        raise Failed(USAGE, f"--rights: not defined in {access.ACCESS_FILE}: {', '.join(undefined)}")
    if report.rights and not set(report.rights) & set(held):
        raise Failed(REFUSED, f"report {report.id!r} needs one of the rights {', '.join(report.rights)}: "
                     "pass --rights NAME to export it as a holder")


def parameters(report: Report, given: Sequence[str]) -> dict:
    """The report's parameters: ``given`` (``NAME=VALUE``), a range left out as the board opens it (its default
    period ending now), the rest at their defaults; typed and checked as the board does."""
    raw: dict[str, str] = {}
    for item in given:
        name, sep, value = item.partition("=")
        if not sep:
            raise Failed(USAGE, f"-p {item!r}: expected NAME=VALUE")
        raw[name] = value
    for rg in report.ranges:
        if rg.start in raw or rg.end in raw:
            continue
        offered = settings.periods(report, rg)
        period = settings.default_period(report, rg, offered)
        if period != settings.CUSTOM:
            raw[rg.start], raw[rg.end] = settings.period_ends(report, rg, period)
    try:
        return q.coerce_parameters(report, raw)
    except q.InvalidParameters as e:
        raise Failed(USAGE, "; ".join(e.problems)) from e


def _aggregate(report: Report, engine, params: dict, cmap: dict) -> tuple[pd.DataFrame, bool]:
    """The report's opening view, as the app's first query: groups and measures, partial periods dropped as the
    view says."""
    dialect = dialect_of(engine)
    plan = q.default_plan(report, params)
    stmt = q.aggregate(report, dialect, params, plan.filters, plan.rows, plan.columns, plan.measures,
                       limit=q.MAX_GROUPS + 1, columns_map=cmap)
    df = run(engine, stmt)
    truncated = len(df) > q.MAX_GROUPS
    df = df.head(q.MAX_GROUPS)
    df = q.numbers(report, df, plan.measures)
    if report.view.hide_partial:
        keep = pd.Series(True, index=df.index)
        for g in [g for g in plan.rows + plan.columns if g.grain and g.grain in q.PERIODS]:
            span = q.extents(report, dialect, params, g, plan.filters, columns_map=cmap)
            keep &= q.complete_periods(df[g.field], report, g.field, g.grain, params, plan.filters,
                                       spans=run(engine, span))
        df = df[keep]
    return df, truncated


def _page(report: Report, engine, params: dict, cmap: dict, url: Any) -> tuple[pd.DataFrame, bool, html_file.Page]:
    """The opening view as the board draws it, its first measure split where the view says so, and the page that shows it, in
    the board's language."""
    with spoken(mailed()):
        report = report.told(language())
        plan = dashboards.with_grains(dashboards.plan(dashboards.Cell(report.id), report), report, params)
        got = html_report.fetch(report, plan, params, q.place(report, url, params), url, dialect_of(engine), cmap,
                                lambda at, s: run(engine_at(at), s), DB_ERRORS)
        card = html_report.planned(report, plan, params, got)
        page = html_report.page(report, params, plan.filters, got.df.attrs.get("read_at"), card)
        return got.df.head(q.MAX_GROUPS), len(got.df) > q.MAX_GROUPS or html_report.is_cut(card), page


def _detail(report: Report, engine, params: dict, cmap: dict) -> tuple[pd.DataFrame, bool]:
    """The visible fields' rows, ``export.max_rows()`` at most, in the SQL's order of fields: the file of the board's Detail.
    Its ``attrs["unsorted"]``: the fields that the database cannot sort."""
    shown = [f.name for f in report.field_map.values() if f.visible]
    most = export.max_rows()
    df, unsorted = every_row(functools.partial(run, engine), q.EveryRow(
        report, dialect_of(engine), params, most=most, columns=shown, settled=True, columns_map=cmap), str(engine.url))
    df.attrs["unsorted"] = unsorted
    return df.head(most), len(df) > most


def write(df: pd.DataFrame | None, fmt: str, path: Path, sheet: str, page: html_file.Page | None = None,
          columns: export.Columns | None = None, zone: str | None = None) -> None:
    """``df`` in ``fmt``, or ``page``, at ``path``, atomically: a reader of the file never sees half of one."""
    try:
        with spoken(mailed()) if page else contextlib.nullcontext():
            content = html_file.render(page) if page else export.render(df, fmt, sheet=sheet, columns=columns, zone=zone)
    except Exception as e:
        raise Failed(WRITE_FAILED, f"cannot write {path}: {type(e).__name__}: {e}") from e
    data = content.encode("utf-8") if isinstance(content, str) else content
    tmp = path.with_name(f".{path.name}.{os.getpid()}.part")  # a plain file: the umask sets its mode
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError as e:
        with contextlib.suppress(OSError):  # the directory may not exist at all
            tmp.unlink()
        raise Failed(WRITE_FAILED, f"cannot write {path}: {e.strerror or e}") from e


def _audit(outcome: str = "ok", reason: str | None = None, **known: Any) -> None:
    audit.write("export", outcome, reason=reason, channel="command", **known)


_WHY = {REFUSED: ("refused", "rights"), WRITE_FAILED: ("failed", "write"), USAGE: ("failed", "configuration")}


def export_report(folder: str, name: str, *, view: str, fmt: str, out: str, params: Sequence[str] = (),
                  rights: Sequence[str] = (), datasources: str | None = None) -> tuple[int, str]:
    """Run the export; the exit code and the line to print (empty: nothing)."""
    view = _VIEW_ALIASES.get(view.lower(), view.lower())
    log = logging.getLogger(logs.LOGGER)
    where = f"report={name} view={view} reader=export"
    what = {"report": name, "view": view if view in VIEWS else None, "format": fmt.lower()}
    try:
        if view not in VIEWS:
            raise Failed(USAGE, f"unknown view {view!r}: {', '.join(VIEWS)}")
        if Path(out).suffix.lower() != "." + fmt.lower():
            raise Failed(USAGE, f"-o {out}: a .{fmt.lower()} file is expected for --format {fmt.lower()}")
        if fmt.lower() == "html" and view != "aggregate":
            raise Failed(USAGE, "--format html has the opening view only: use csv or xlsx for --view detail")
        ws = Workspace.open(folder, datasources)
        report = find_report(ws, Path(folder), name)
        where = f"report={report.id} view={view} reader=export" + (f" rights={','.join(rights)}" if rights else "")
        what["report"] = report.id
        check_access(report, Path(folder), rights)
        values = parameters(report, params)
        try:
            engine = engine_at(q.place(report, ws.url(report), values))
        except SourceSetupError as e:  # the same, of one source
            raise Failed(USAGE, str(e)) from e
        except (ArgumentError, NoSuchModuleError, ImportError) as e:  # a bad URL, an unknown or missing driver
            raise Failed(USAGE, f"datasource {report.datasource!r}: {e}") from e
        cmap = columns_for(engine, report, values)
        page = None
        if fmt.lower() == "html":
            df, truncated, page = _page(report, engine, values, cmap, ws.url(report))
        else:
            df, truncated = (_aggregate if view == "aggregate" else _detail)(report, engine, values, cmap)
        _audit(rows=len(df), run_id=df.attrs.get("run_id"), **what)  # first: no file without its record
        plan = q.default_plan(report, values) if view == "aggregate" else None
        grains = {g.field: g.grain for g in [*plan.rows, *plan.columns]} if plan else {}
        write(df, FORMATS[fmt.lower()], Path(out), sheet=view, page=page, zone=report.time_zone,
              columns={name: (f, grains.get(name)) for name, f in report.field_map.items()})
    except audit.AuditError:
        raise
    except Failed as e:
        outcome, reason = _WHY[e.code]
        _audit(outcome, "reader_values" if e.code == REFUSED and report.reader_values else reason, **what)
        log.warning("export refused or failed [%s] code %d: %s", where, e.code, e)
        return e.code, f"yamlboard export: {e}"
    except q.ColumnMismatch as e:
        _audit("failed", "configuration", **what)
        log.warning("export failed [%s]: %s", where, e)
        return USAGE, f"yamlboard export: {e}"
    except ValueError as e:  # a missing ${VAR} of a datasource URL, a bad date
        _audit("failed", "configuration", **what)
        log.warning("export failed [%s]: %s", where, e)
        return USAGE, f"yamlboard export: {e}"
    except DB_ERRORS as e:
        _audit("failed", "database", run_id=getattr(e, "run_id", None), **what)
        log.warning("export failed [%s]: %s", where, error_text(e))
        return DB_FAILED, f"yamlboard export: the database failed: {error_text(e)}"
    except Exception as e:
        _audit("failed", "error", **what)
        log.exception("export failed [%s]", where)
        return DB_FAILED, f"yamlboard export: unexpected {type(e).__name__}: {e} (see the log)"
    log.info("export [%s]: %d rows to %s%s", where, len(df), out, " (cut)" if truncated else "")
    if truncated:
        if page:
            return TRUNCATED, f"yamlboard export: wrote {out}, cut: the file says where"
        limit = q.MAX_GROUPS if view == "aggregate" else export.max_rows()
        loose = ", ".join(df.attrs.get("unsorted", ()))
        return TRUNCATED, (f"yamlboard export: wrote {out}, cut at {limit:,} {'groups' if view == 'aggregate' else 'rows'}" +
                           (f"; the database cannot sort {loose}: another run may keep other rows" if loose else ""))
    return OK, ""


def find_dashboard(folder: Path, name: str) -> dashboards.Dashboard:
    """``name``: a dashboard as the board lists it, or its file in ``dashboards/``."""
    found, errors = dashboards.load_dir(folder / "dashboards")
    for d in found:
        if name in (d.label, d.file):
            return d
    if name in errors:
        raise Failed(USAGE, f"{name}: {errors[name]}")
    listed = ", ".join(sorted(d.label for d in found)) or "(none)"
    raise Failed(USAGE, f"no dashboard {name!r} in {folder / 'dashboards'}: they are {listed}")


def export_dashboard(folder: str, name: str, *, fmt: str, out: str, rights: Sequence[str] = (),
                     datasources: str | None = None) -> tuple[int, str]:
    """Write a dashboard as one HTML file; the exit code and the line to print. A chart whose report is refused, or cannot be
    read, stops it: the file of the last good run stays."""
    log = logging.getLogger(logs.LOGGER)
    where = f"dashboard={name} reader=export" + (f" rights={','.join(rights)}" if rights else "")
    what: dict[str, Any] = {"dashboard": name, "view": "Dashboard", "format": fmt.lower()}
    try:
        if fmt.lower() != "html":
            raise Failed(USAGE, "a dashboard is exported with --format html")
        if Path(out).suffix.lower() != ".html":
            raise Failed(USAGE, f"-o {out}: a .html file is expected for --format html")
        ws = Workspace.open(folder, datasources)
        d = find_dashboard(Path(folder), name)
        what["dashboard"] = d.label
        for rid in dict.fromkeys(c.report for c in d.cells if c.report in ws.reports):
            check_access(ws.reports[rid], Path(folder), rights)
        with spoken(mailed()):  # the file's, not what the command prints
            found = html_dashboard.made(d, ws.told(language()), None, dashboard_figures.Reads())
            page = html_dashboard.page(d, [m.card for m in found])
            cut = any(map(html_report.is_cut, page.cards))
        if failed := [m.card.heading for m in found if m.failed]:
            raise Failed(DB_FAILED, f"could not be read, see the log: {', '.join(failed)}")
        for m in found:  # first: no file without its record
            for run_id, rows in m.runs:
                _audit(**what, report=m.report, rows=rows, run_id=run_id)
        write(None, "HTML", Path(out), sheet="", page=page)
    except audit.AuditError:
        raise
    except Failed as e:
        outcome, reason = _WHY.get(e.code, ("failed", "database"))
        _audit(outcome, reason, **what)
        log.warning("export refused or failed [%s] code %d: %s", where, e.code, e)
        return e.code, f"yamlboard export: {e}"
    except (ValueError, OSError) as e:  # the datasources file, a missing ${VAR}
        _audit("failed", "configuration", **what)
        log.warning("export failed [%s]: %s", where, e)
        return USAGE, f"yamlboard export: {e}"
    except Exception as e:
        _audit("failed", "error", **what)
        log.exception("export failed [%s]", where)
        return DB_FAILED, f"yamlboard export: unexpected {type(e).__name__}: {e} (see the log)"
    log.info("export [%s]: %d charts to %s%s", where, len(found), out, " (cut)" if cut else "")
    return (TRUNCATED, f"yamlboard export: wrote {out}, cut: the file says where") if cut else (OK, "")


def main(args) -> int:
    logs.setup("yamlboard-export.log", stderr=False)
    code = USAGE
    try:
        audit.start(args.audit)  # not writable: nothing runs
        code = WRITE_FAILED
        code, message = _main(args)
    except audit.AuditError as e:
        logging.getLogger(logs.LOGGER).error("%s", e)
        message = f"yamlboard export: {e}: nothing was written"
    if message:
        print(message, file=sys.stderr)
    return code


@contextlib.contextmanager
def _themed(folder: str) -> Iterator[None]:
    """An HTML file has the look of the board of ``folder``: its theme, unless ``$YAMLBOARD_THEME`` names one."""
    found = None if os.environ.get(theme.VAR) else theme.find(folder)
    if found:
        os.environ[theme.VAR] = str(found.absolute())
    try:
        theme.current()  # refused before a query runs
        yield
    finally:
        if found:
            del os.environ[theme.VAR]


def _main(args) -> tuple[int, str]:
    if args.format != "html":
        return _export(args)
    try:
        with _themed(args.reports):
            return _export(args)
    except theme.ThemeError as e:
        _audit("failed", "configuration", report=args.report, dashboard=args.dashboard, format=args.format)
        return USAGE, f"yamlboard export: {e}"


def _export(args) -> tuple[int, str]:
    rights = [r for part in args.rights for r in part.split(",") if r]
    if (args.report is None) == (args.dashboard is None):
        return USAGE, "yamlboard export: name a report, or a dashboard with --dashboard"
    if args.dashboard is not None:
        if args.param or args.view != "aggregate":
            return USAGE, "yamlboard export: --dashboard takes neither -p nor --view: its file says what each chart shows"
        return export_dashboard(args.reports, args.dashboard, fmt=args.format, out=args.output, rights=rights,
                                datasources=args.datasources)
    return export_report(args.reports, args.report, view=args.view, fmt=args.format, out=args.output,
                         params=args.param, rights=rights,
                         datasources=args.datasources)
