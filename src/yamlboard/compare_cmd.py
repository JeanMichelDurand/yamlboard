"""``yamlboard compare REPORT OLD``: a report beside what it replaces, a CSV or Excel export of the old tool, a SQL query
or another report.

The report runs as ``yamlboard export`` runs it: the same query builder, parameters, rules and access rules. Differences show
data, so they go to standard output and nowhere else: this command opens no log. ``--audit`` records that the report was read.

Exit codes, as ``diff``'s:

  0  the same: every row and every column, on both sides
  1  different, whatever a side that is cut leaves out
  2  not compared: a wrong option, a file that cannot be read, a refused report, a database that failed, an audit trail
     (``--audit``) that cannot be written, an error nobody expected
  3  not proved: no difference found, or only rows missing that a cut side may explain; and a side is cut or has a row limit in its
     SQL, a column has no match, or there are no rows
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine
from sqlalchemy.exc import ArgumentError, NoSuchModuleError

from yamlboard import audit, charts, compare, logs, region, times
from yamlboard import query as q
from yamlboard.compare import Column, CompareError, Kind, Reading, Result, Side, show
from yamlboard.engine import DB_ERRORS, Workspace, columns_for, dialect_of, error_text, execute
from yamlboard.export_cmd import REFUSED, Failed, check_access, find_report, parameters
from yamlboard.init_cmd import _say
from yamlboard.schema import (
    _LITERALS,
    Aggregation,
    CustomAggregation,
    FieldDef,
    FieldType,
    Grain,
    Report,
    sql_binds,
)
from yamlboard.sources import engine_at

SAME, DIFFERENT, NOT_COMPARED, NOT_PROVED = 0, 1, 2, 3
# In detail, on each side; the help of `compare` (cli.py) says it too. 200,000 rows of 6 columns on each side: 10 s with a CSV
# file, 13 s with an Excel one, 580 MB at most (DuckDB 1.5.6, Python 3.13, 4 cores, 2026-12-30).
MAX_ROWS = 200_000

_KINDS = {FieldType.INTEGER: Kind.NUMBER, FieldType.NUMBER: Kind.NUMBER, FieldType.DATE: Kind.DAY,
          FieldType.TIMESTAMP: Kind.INSTANT, FieldType.BOOLEAN: Kind.BOOLEAN, FieldType.STRING: Kind.TEXT}
# A row limit in a SQL, its texts, comments and quoted names aside; not a column (`c.limit`), nor `limit all`, which is none. One
# inside a view it reads is not seen, nor a row number that is compared (`row_number() ... <= 10`): the page says both.
_COUNT = r"(?:[\d.?@$]|:(?!:))"  # a number or a parameter, as databases write them, not a cast (`top::int`)
_LIMIT = re.compile(rf"(?<!\.)\b(?:limit\b(?!\s+(?:all|null)\b)|offset\s*\(?\s*(?!0\b){_COUNT}|top\s*\(?\s*{_COUNT}|fetch\s+(?:first\b|next\b|{_COUNT})|rownum\b|"
                    rf"select\s+(?:first|skip)\s*\(?\s*{_COUNT}|tablesample\b|using\s+sample\b|sample\s*(?:(?:bernoulli|system|block|row)\s*)?\(?\s*{_COUNT})", re.IGNORECASE)
_QUOTED = re.compile(r'"[^"]*"|`[^`]*`|\[[^\]]*\]')


def has_limit(sql: str) -> bool:
    return _LIMIT.search(_QUOTED.sub(" ", _LITERALS.sub(" ", sql))) is not None


def _pairs(option: str, items: Sequence[str]) -> list[tuple[str, str]]:
    if wrong := next((i for i in items if "=" not in i), None):
        raise CompareError(f"{option} {wrong!r}: expected {'OLD=NEW' if option == '--column' else 'FIELD=VALUE'}")
    # `a = b=net`: an old column's name may hold a `=`, the report's rarely
    return [tuple(i.rsplit("=", 1) if option == "--column" else i.split("=", 1)) for i in items]  # type: ignore[misc]


# --- the report's side ----------------------------------------------------------------------------------------------------

def _field(report: Report, name: str, option: str) -> FieldDef:
    if name not in report.field_map:
        raise CompareError(f"{option}: {name!r} is not a field of report {report.id!r}: they are {', '.join(report.field_map)}")
    return report.field_map[name]


def _groups(report: Report, given: Sequence[str], params: dict, filters: list[q.Filter]) -> list[q.Group]:
    if list(given) == ["none"]:
        return []
    out = []
    for text in given:
        name, _, grain = text.partition(":")
        field = _field(report, name, "--by")
        if grain and grain not in [g.value for g in Grain]:
            raise CompareError(f"--by {text}: unknown grain {grain!r}: {', '.join(g.value for g in field.grains) or 'the field has none'}")
        out.append(q.Group(name, Grain(grain) if grain else q.default_grain(report, name, params, filters)))
    return out


def _measures(report: Report, given: Sequence[str]) -> list[q.Measure]:
    out = []
    for text in given:
        if text == "count":
            out.append(q.Measure())
            continue
        name, _, agg = text.partition(":")
        _field(report, name, "--measure")
        if agg not in report.aggregations and agg not in [a.value for a in Aggregation]:
            raise CompareError(f"--measure {text!r}: expected FIELD:AGG, as {name}:sum, or count")
        out.append(q.Measure(name, CustomAggregation(agg) if agg in report.aggregations else Aggregation(agg)))
    return out


def _filters(report: Report, given: Sequence[str]) -> list[q.Filter]:
    values: dict[str, list[Any]] = {}
    for name, text in _pairs("--filter", given):
        _field(report, name, "--filter")
        values.setdefault(name, []).append(text or None)
    return [q.Filter(name, "in", tuple(v)) for name, v in values.items()]


def fetch(engine: Engine, statement: q.Statement, most: int) -> tuple[list[str], list[tuple], bool, str]:
    """The columns, ``most`` rows at most, whether there were more, and the run's id. Not through pandas, which would make floats of whole
    numbers beside an empty one."""
    names: list[str] = []

    def read(con: Any, sql: Any, binds: dict[str, Any]) -> list[tuple]:
        rows: list[Any] = []
        with con.execute(sql, binds, execution_options={"stream_results": True}) as result:
            names.extend(result.keys())
            while len(rows) <= most and (more := result.fetchmany(most + 1 - len(rows))):
                rows += more
        return [tuple(_utc(v) for v in r) for r in rows]

    rows, run_id = execute(engine, statement, read)
    return names, rows[:most], len(rows) > most, run_id


def _utc(v: Any) -> Any:
    if isinstance(v, datetime) and v.tzinfo is not None:
        return times.parse_timestamp(v)
    return bytes(v) if isinstance(v, memoryview | bytearray) else v


class Trail:
    """What the audit trail says of this command: a ``read`` for each query, before anything of it is printed, or why there was none."""

    def __init__(self, report: str, view: str):
        self.what: dict[str, Any] = {"report": report, "view": view, "channel": "command"}
        self.wrote = False

    def read(self, rows: int, run_id: str) -> None:
        audit.write("read", rows=rows, run_id=run_id, **self.what)
        self.wrote = True

    def stopped(self, outcome: str, reason: str, run_id: str | None = None) -> None:
        """Nothing after a ``read`` that went well: the file could not be compared, which is no reader's business."""
        if not self.wrote or reason == "database" or outcome == "refused":
            audit.write("read", outcome, reason=reason, run_id=run_id, **self.what)


class Seen:
    """A report as it ran: its rows, its columns, and the lines that say what it was asked."""

    def __init__(self, ws: Workspace, report: Report, given: Sequence[str], trail: Trail, *, view: str, by: Sequence[str] = (),
                 measures: Sequence[str] = (), filters: Sequence[str] = ()):
        self.report = report
        self.params = parameters(report, given)
        self.engine = engine_at(q.place(report, ws.url(report), self.params))
        cmap = columns_for(self.engine, report, self.params)
        own = _filters(report, filters)
        self.left_out: list[str] = []
        if view == "aggregate":
            plan = q.default_plan(report, self.params)
            asked = [*(f for f in plan.filters if f.field not in {o.field for o in own}), *own]
            groups = _groups(report, by, self.params, asked) if by else plan.rows + plan.columns
            wanted = _measures(report, measures) or list(plan.measures)
            rows = [g for g in groups if report.field_map[g.field].groupable_rows]
            columns = [g for g in groups if g not in rows]
            groups = rows + columns
            most = q.MAX_GROUPS
            stmt = q.aggregate(report, dialect_of(self.engine), self.params, asked, rows, columns, wanted, limit=most + 1, columns_map=cmap)
            self.columns = [self._group(g) for g in groups] + [self._measure(m) for m in wanted]
            shape = ", ".join(f"{g.field} by {g.grain.value}" if g.grain else g.field for g in groups) or "no group"
            self.left_out.append("the rows behind each figure (--view detail)")
            if report.view.hide_partial:
                self.left_out.append("that the board hides partial periods in this report: they were compared too")
        else:
            if by or measures:
                raise CompareError("--by and --measure go with the aggregate view")
            asked, most, shape = own, MAX_ROWS, "its rows"
            stmt = q.detail(report, dialect_of(self.engine), self.params, asked, limit=most + 1, columns_map=cmap, most=most + 1)
            shown = [f for f in report.field_map.values() if f.visible] or list(report.field_map.values())
            self.columns = [Column(f.name, (f.title,), _KINDS[f.type], local=self._local(f)) for f in shown]
            if hidden := [f.name for f in report.field_map.values() if f not in shown]:
                self.left_out.append(f"the report's hidden fields: {', '.join(hidden)}")
        names, rows_, cut, run_id = fetch(self.engine, stmt, most)
        trail.read(len(rows_), run_id)
        keep = [names.index(c.name) for c in self.columns]
        self.side = Side([c.name for c in self.columns], [tuple(r[i] for i in keep) for r in rows_],
                         cut=f"only {most:,} {'groups' if view == 'aggregate' else 'rows'} were read" if cut else None)
        self.limited = has_limit(report.sql) or any(has_limit(s.sql) for s in report.sources.values() if s.sql)
        typed = {p.partition("=")[0] for p in given}
        said = [f"{k}={show(on_board(v, report.time_zone) if report.param_map[k].zone else v)}{'' if k in typed else ' (not given: its default)'}" for k, v in self.params.items()]
        filtered = [f"{f.field} {f.op} {', '.join(map(show, f.values))}".strip() for f in asked]
        self.said = [f"report {report.id}, {shape}", f"parameters: {', '.join(said) or 'none'}", f"filters: {'; '.join(filtered) or 'none'}",
                     f"days: counted in {report.time_zone or 'UTC'}, weeks start on {region.day_name(report.first_day)}"]

    def _group(self, g: q.Group) -> Column:
        f = self.report.field_map[g.field]
        kind, grain = _KINDS[f.type], g.grain.value if g.grain else None
        if grain and g.grain not in (Grain.MINUTE, Grain.HOUR):
            kind = Kind.DAY
        called = (f.title, *((f"{f.title} {grain}", f"{f.name} {grain}", grain) if grain else ()))
        return Column(f.name, called, kind, key=True, grain=grain, local=self._local(f))

    def _local(self, f: FieldDef) -> str | None:
        return self.report.time_zone if f.local_time else None

    def _measure(self, m: q.Measure) -> Column:
        called = [charts.measure_label(self.report, m), *([] if m.field == "*" else [
            m.field, self.report.field_map[m.field].title, f"{m.aggregation.value} of {m.field}"])]
        return Column(m.alias, tuple(called), Kind.NUMBER, adds_up=q.summed(self.report, m))


# --- the old side ---------------------------------------------------------------------------------------------------------

def _query(path: Path, seen: Seen, trail: Trail) -> tuple[Side, list[str], bool]:
    """The rows of a SQL file, on the report's datasource, with the report's parameters, those it does not use, and whether it
    has a row limit. It runs as a
    report's SQL does, inside a SELECT, where a statement that writes is a syntax error, also on a database that cannot roll it back.
    That stops a mistake, not an author who closes the parenthesis: what protects the data is a read-only account."""
    try:
        sql = path.read_text(encoding="utf-8-sig").strip().rstrip(";").rstrip()
    except (OSError, UnicodeDecodeError) as e:
        raise CompareError(f"{path}: cannot be read: {getattr(e, 'strerror', None) or 'not UTF-8'}") from None
    binds = sql_binds(sql)
    if unknown := sorted(binds - set(seen.params)):
        raise CompareError(f"{path}: :{unknown[0]} is not a parameter of report {seen.report.id!r}")
    inside = f"SELECT *\nFROM (\n{sql}\n) yb_base\n{dialect_of(seen.engine).limit(MAX_ROWS + 1)}"
    trail.what["view"] = "query"
    names, rows, cut, run_id = fetch(seen.engine, q.Statement(*q.expanded(inside, {k: seen.params[k] for k in binds})), MAX_ROWS)
    trail.read(len(rows), run_id)
    if len(set(names)) < len(names):
        raise CompareError(f"{path}: two columns of its result have one name")
    return Side(names, rows, cut=f"only its first {MAX_ROWS:,} rows were read" if cut else None), sorted(set(seen.params) - binds), has_limit(sql)


# --- what is printed ------------------------------------------------------------------------------------------------------

def on_board(v: Any, zone: str | None) -> Any:
    """An instant as the board shows it, with its offset; in UTC without a zone. Anything else, as it is."""
    if not isinstance(v, datetime):
        return v
    if not zone:
        return f"{v.isoformat(' ')}Z"
    there = times.wall(v, zone)
    minutes = int((there - v).total_seconds()) // 60
    return f"{there.isoformat(' ')} {'-' if minutes < 0 else '+'}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def _cell(r: Result, i: int, v: Any, zone: str | None) -> str:
    return show(on_board(v, zone) if i in r.clocks and not r.clocks[i] else v)


def _named(r: Result, row: tuple, places: Sequence[int], zone: str | None) -> str:
    return ", ".join(f"{r.columns[i].name}={_cell(r, i, row[i], zone)}" for i in places) or "the only row"


def _signed(old: Any, new: Any) -> str:
    by = compare.difference(old, new)
    return "" if by is None else f" ({by:+})"


def lines(r: Result, most: int, zone: str | None = None) -> list[str]:
    """What differs, ``most`` rows at most; no value of either side when it is 0. ``zone``: the board's."""
    out = [f"rows      old {r.old_rows:,}   new {r.new_rows:,}"]
    for t in r.totals:
        if most:
            out.append(f"total     {t.column}: old {show(t.old)}   new {show(t.new)}{_signed(t.old, t.new) if t.old != t.new else ''}")
    if not r.differs:
        return out
    count = f"rows with other values: {len(r.changed):,}, only on the old side: {len(r.only_old):,}, only in the report: {len(r.only_new):,}"
    by_column = {c.name: sum(any(i == at for i, _, _ in cells) for _, cells in r.changed) for at, c in enumerate(r.columns)}
    if worst := ", ".join(f"{name} {n:,}" for name, n in by_column.items() if n):
        count += f" (values that differ, by column: {worst})"
    out += ["", count]
    every = range(len(r.columns))
    said = [f"  {_named(r, row, r.keys, zone)}: " + "; ".join(
        f"{r.columns[i].name} old {_cell(r, i, a, zone)}, new {_cell(r, i, b, zone)}{_signed(a, b)}" for i, a, b in cells) for row, cells in r.changed[:most]]
    said += [f"  only on the old side: {_named(r, row, every, zone)}" for row in r.only_old[:most]]
    said += [f"  only in the report: {_named(r, row, every, zone)}" for row in r.only_new[:most]]
    found = len(r.changed) + len(r.only_old) + len(r.only_new)
    out += said[:most]
    if most and found > most:
        out.append(f"  ... and {found - most:,} more (--show {found})")
    return out


def verdict(r: Result) -> tuple[int, str]:
    sums = f". It looks like sums of floating-point numbers: with --tolerance {r.float_sums:f} no value differs" if r.float_sums else ""
    if r.certain:
        return DIFFERENT, f"DIFFERENT{sums}"
    if r.differs:
        return NOT_PROVED, f"NOT PROVED: they differ, but rows are missing on a side that is cut, which may be why{sums}"
    if r.reasons():
        return NOT_PROVED, "NOT PROVED: no difference in what was compared, but not everything was"
    but = [t for t, n in (("within the tolerance", r.tolerated), ("but for the last digits of floating-point numbers", r.rounded)) if n]
    return SAME, f"SAME{' ' if but else ''}{' and '.join(but)}: {r.new_rows:,} {'row' if r.new_rows == 1 else 'rows'}, {len(r.columns)} {'column' if len(r.columns) == 1 else 'columns'}"


# --- the command ----------------------------------------------------------------------------------------------------------

def _zone(name: str | None) -> str | None:
    if name is not None and (found := times.known_zone(name)) is None:
        raise CompareError(f"--timezone {name}: not a zone, as Europe/Paris")
    return name and found


def _run(args: argparse.Namespace, trail: Trail) -> int:
    path, folder = Path(args.old), Path(args.reports)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".sql", ".yml", ".yaml"):
        hint = ": open it in Excel and save it as .xlsx" if suffix == ".xls" else ""
        raise CompareError(f"{path}: a .csv, .tsv, .xlsx, .sql or .yml file is expected{hint}")
    file = suffix not in (".sql", ".yml", ".yaml")
    if not file and (wrong := [o for o, v in (("--decimal", args.decimal), ("--date-format", args.date_format), ("--timezone", args.timezone),
                                              ("--empty", args.empty), ("--sheet", args.sheet)) if v]):
        raise CompareError(f"{wrong[0]} is for a CSV or Excel file")
    how = Reading(args.decimal, args.date_format, _zone(args.timezone), frozenset(t.strip() for t in args.empty))
    renamed = dict(_pairs("--column", args.column))
    old = compare.read_file(path, MAX_ROWS, args.sheet) if file else None  # before a query runs

    ws = Workspace.open(args.reports, args.datasources)
    rights = [r for part in args.rights for r in part.split(",") if r]
    report = find_report(ws, folder, args.report)
    before = find_report(ws, folder, args.old) if suffix in (".yml", ".yaml") else None
    for each in (*([before] if before else []), report):
        trail.what["report"] = each.id
        check_access(each, folder, rights)

    def of(r: Report) -> list[str]:  # a parameter that only the other report has is not an error here
        other = before if r is report else report
        return [p for p in args.param if other is None or p.partition("=")[0] in r.param_map or p.partition("=")[0] not in other.param_map]

    seen = Seen(ws, report, of(report), trail, view=args.view, by=args.by, measures=args.measure, filters=args.filter)
    left_out = list(seen.left_out)
    limited = False
    if before:
        trail.what["report"] = before.id
        was = Seen(ws, before, of(before), trail, view=args.view)
        old, name, said, limited = was.side, before.id, "; ".join(was.said), was.limited
        left_out += [t for t in was.left_out if t not in left_out]
    elif old is None:
        (old, unused, limited), name = _query(path, seen, trail), path.name
        if unused:
            left_out.insert(0, f"parameters that {path.name} does not use, and so does not apply: {', '.join(unused)}")
        said = f"{path.name}, on the report's datasource"
    else:
        name, said = path.name, "; ".join([path.name, *old.notes])
        left_out.insert(0, "the filters and the period of the old file, which it does not say: check that they are those above")

    if old.cut is None and not args.old_complete:
        if limited:
            old.cut = ("its SQL has a row limit, and what it leaves out was not compared. Take the limit out, or say --old-complete when the "
                       "question itself is a top 10, say")
        elif not before and compare.looks_cut(len(old.rows)):
            old.cut = f"exactly {len(old.rows):,} rows looks like a limit of the old tool. If they are all there, say --old-complete"
    if seen.side.cut is None and seen.limited and not args.report_complete:
        seen.side.cut = ("its SQL has a row limit, and what it leaves out was not compared. Take the limit out, or say --report-complete when "
                         "the report itself is a top 10, say")

    result = compare.compare(old, seen.side, seen.columns, renamed=renamed, ignored=args.ignore, key=args.key, whole=args.view == "detail",
                             tolerance=args.tolerance, how=how, old_name=name, first_day=report.first_day)
    if args.ignore:
        left_out.append(f"the columns to ignore: {', '.join(args.ignore)}")
    left_out.append("the order of the rows, the chart, the formats, who may see the report")
    code, says = verdict(result)
    keys = ", ".join(result.columns[i].name for i in result.keys) if result.by_key else "none, whole rows"
    out = [says, "", *(f"{'new       ' if not i else '          '}{t}" for i, t in enumerate(seen.said)), f"old       {said}",
           f"columns   {', '.join(c.name if o == c.name else f'{o} = {c.name}' for o, c in zip(result.old_names, result.columns, strict=True))}", f"key       {keys or 'none, one row'}", *lines(result, args.show, report.time_zone)]
    for title, items in (("Not proved, because of:", result.reasons(bool(args.show))), ("How it was compared:", result.notes), ("Not compared:", left_out)):
        if items:
            out += ["", title, *(f"  - {t}" for t in items)]
    for line in out:
        _say(show_line(line))
    return code


def show_line(line: str) -> str:
    """A line as the terminal may have it: the names of a file's columns are not ours."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape", "backslashreplace").decode("ascii") for c in line)


def main(args: argparse.Namespace) -> int:
    log = logging.getLogger(logs.LOGGER)
    quiet = logging.NullHandler()  # else Python writes a failed run's record to stderr, beside the line below
    log.addHandler(quiet)
    trail = Trail(args.report, args.view)
    try:
        audit.start(args.audit)  # not writable: nothing runs
        try:
            return _run(args, trail)
        except Failed as e:
            if e.code == REFUSED:
                trail.stopped("refused", "reader_values" if ":reader_" in str(e) else "rights")
            else:
                trail.stopped("failed", "configuration")
            raise
        except DB_ERRORS as e:
            trail.stopped("failed", "database", getattr(e, "run_id", None))
            raise
        except (ArgumentError, NoSuchModuleError, ImportError, ValueError, OSError):
            trail.stopped("failed", "configuration")
            raise
        except audit.AuditError:
            raise
        except Exception:
            trail.stopped("failed", "error")
            raise
    except audit.AuditError as e:
        said = f"{e}: nothing is shown"
    except CompareError as e:
        said = e.said(bool(args.show))
    except Failed as e:
        said = str(e)
    except DB_ERRORS as e:
        said = f"the database failed: {error_text(e)}" if args.show else f"the database failed ({type(e).__name__}); --show 1 prints its message"
    except (ArgumentError, NoSuchModuleError, ImportError, ValueError, OSError) as e:  # a bad URL, a missing driver or ${VAR}, a field not allowed
        # Once rows are read, the text of an error may hold one of their values
        said = str(e) if args.show or not trail.wrote else f"stopped by {type(e).__name__}; --show 1 prints its message"
    except Exception as e:  # noqa: BLE001 — Python would exit with 1, which means "different" here
        said = f"unexpected {type(e).__name__}" + (f": {e}" if args.show else "; --show 1 prints its message")
    finally:
        log.removeHandler(quiet)
    _say(show_line(f"yamlboard compare: {said}"), sys.stderr)
    return NOT_COMPARED
