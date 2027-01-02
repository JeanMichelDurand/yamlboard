"""The commands of yamlboard: see ``main``, and `yamlboard --help`."""

from __future__ import annotations

import argparse
import contextlib
import csv
import importlib.util
import ipaddress
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

from yamlboard import (
    __version__,
    assistant,
    audit,
    cases,
    chart_engine,
    deployed,
    editing,
    hints,
    i18n,
    logs,
    metrics,
    places,
    store_cmd,
    times,
)
from yamlboard.names import (
    ACCESS_FILE,
    ACCESS_FILES,
    BOARD_FILE,
    BOARD_FILES,
    CHANNELS_FILE,
    DATASOURCES_FILE,
    DIALECT_NAMES,
    EMBED_VAR,
    HISTORY_VAR,
    MAX_ROWS_VAR,
    MOST_ROWS,
    OWN_THEME,
    PREPARE_VAR,
    PROPOSE_VAR,
    RESULTS_VAR,
    RULED_VAR,
    THEME_FILES,
    THEME_VAR,
    RegionError,
    megabytes,
)

# What a command alone needs, it imports itself: `run` and `dev` wait for the app they started, for as long as it runs,
# with all that is imported here (tests/test_light_run.py).
if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from yamlboard import data_tests, region
    from yamlboard import query as q
    from yamlboard.access import Access
    from yamlboard.channels import Channels
    from yamlboard.engine import Workspace
    from yamlboard.said import Said
    from yamlboard.schema import Report, SourceDef

LOG_HELP = ("directory of the run log (run id, SQL, binds, rows, time), rotated; default: logs/ here. "
            "The app does not start if it cannot write there. '-': no file, the log on standard output (containers)")
AUDIT_HELP = ("record who signed in, was refused, read and exported which report, as JSON lines added to FILE (- for "
              "standard output); default: $YAMLBOARD_AUDIT, else no record. Nothing is shown or exported that it "
              "cannot record")
ROWS_HELP = f"the most rows in a file of a report's rows (1 to {MOST_ROWS:,}; default: ${MAX_ROWS_VAR}, else 100,000)"


Problem = tuple[str | None, str]  # (the file it is about, if any; the message, a ``said.Said`` where it knows its place)


class Output:
    """What ``validate``, ``check`` and ``test`` answer: lines as they go, or, with ``--format json``, one document at the end
    (``answers``) and nothing else, on standard error either. ``shown`` False: the document is only kept, in ``document``."""

    def __init__(self, command: str, fmt: str = "text", shown: bool = True):
        self.command, self.format, self.shown = command, fmt, shown
        self.passed: list[dict[str, str | None]] = []
        self.warnings: list[Problem] = []
        self.document: dict[str, Any] = {}
        if fmt == "json":  # else a failed run's log lines, with the database's own words, reach standard error
            logging.getLogger("yamlboard").addHandler(logging.NullHandler())

    def line(self, text: str) -> None:
        if self.format != "json":
            print(text)

    def ok(self, text: str, report: str | None = None, file: str | None = None, key: str | None = None,
           test: str | None = None) -> None:
        self.passed.append({"file": file, "report": report, "key": key, "test": test})
        self.line(f"ok     {text}")

    def warn(self, message: str) -> None:
        """A warning about the command itself, before it starts."""
        if self.format == "json":
            self.warnings.append((None, message))
        else:
            print(f"warn   {message}", file=sys.stderr)

    def close(self, errors: list[Problem], warnings: list[Problem]) -> int:
        """Say what is wrong; the exit code."""
        if self.format != "json":
            return _problems(errors, warnings, self.format)
        from yamlboard import answers

        self.document = answers.document(self.command, errors, [*self.warnings, *warnings], self.passed)
        if self.shown:
            print(answers.dumps(self.document))
        return 1 if errors else 0


def _schema(args: argparse.Namespace) -> int:
    from yamlboard import report_schema

    text = report_schema.dumps()
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.flush()
        sys.stdout.buffer.write(text.encode("utf-8"))  # not the console's encoding: a redirect on Windows is cp1252
        sys.stdout.buffer.flush()
    return 0


def _missing(reports: str, out: Output) -> bool:
    """Say that ``reports`` is not there, if so: no report was found, so none was wrong. (A file in its place is said by
    ``main`` and returns 0, as 1.11.0 does.)"""
    if Path(reports).exists():
        return False
    out.close([(None, f"{reports} is not there: nothing was checked")], [])
    return True


def _open(args: argparse.Namespace, out: Output) -> Workspace | None:
    """The folder of ``validate``, ``check`` and ``test``; None when its datasources file cannot be read, which is said."""
    from yamlboard import said
    from yamlboard.engine import Workspace, redact

    try:
        return Workspace.open(args.reports, args.datasources)
    except (OSError, ValueError) as e:
        file = str(Path(args.reports) / BOARD_FILE) if isinstance(e, RegionError) else (
            args.datasources or str(Path(args.reports) / DATASOURCES_FILE))
        out.close([(file, said.of(e)) if out.format == "json" else (None, redact(str(e)))], [])
        return None


def _validate(args: argparse.Namespace) -> int:
    from yamlboard import access, region, said, theme, yaml_text
    from yamlboard.schema import unused

    out: Output = args.out
    if _missing(args.reports, out):
        return 1
    try:
        weeks = region.load(args.reports)
    except RegionError as e:  # no report loads without it: its week could start on another day
        return out.close([(str(Path(args.reports) / BOARD_FILE), said.of(e))], [])
    ws = _open(args, out)
    if ws is None:
        return 1
    errors: list[Problem] = [(ws.file_of(k), e) for k, e in ws.errors.items()]
    if board_file := region.find(args.reports):
        out.ok(f"{board_file.name}: {weeks.said()}", file=str(board_file))
    access_file = str(Path(args.reports) / ACCESS_FILE)
    broken = False
    try:
        rules = access.load(args.reports)
    except access.AccessError as e:
        rules, broken = None, True
        errors.append((access_file, said.of(e)))
    warnings: list[Problem] = [(access_file, w) for w in rules.warnings()] if rules else []
    for report in ws.reports.values():
        text = Path(report.path).read_text(encoding="utf-8")
        wrong, notes = _report_problems(report, ws.datasources, rules, broken, None if args.strict else text)  # strict refuses it, with the unknown keys
        if any(k in text for k in ("choices", "run", "explore")):
            notes += [said.under(f"report {report.id!r}: ", n) for n in unused(report, yaml_text.load(text))]
        refused, unclear = _not_one_query(report, ws.datasources, lists=True)
        wrong, notes = wrong + refused, notes + unclear
        if not any({"rights", "sql"} & set(p.path) for p in wrong):  # a right nobody holds, a value no reader has: nobody would see it
            out.ok(report.id, report.id, report.path)
        errors += [(report.path, p) for p in wrong]
        warnings += [(report.path, n) for n in notes]
    errors += [(r.path, p) for r in ws.reports.values() for p in _link_problems(r, ws.reports)]
    for found, say in zip(_datasource_versions(ws.datasources), (errors, warnings), strict=True):
        say += [(str(ws.datasources_file), p) for p in found]
    if board_file and weeks.prepared:
        from yamlboard import dashboards, prepare

        for found, say in zip(prepare.problems(weeks.prepare, ws.reports, dashboards.load_dir(Path(args.reports) / "dashboards")[0],
                                               {k: ws.url(r) for k, r in ws.reports.items()}), (errors, warnings), strict=True):
            say += [(str(board_file), p) for p in found]
    _validate_alerts(ws, args, errors, warnings)
    if args.strict:
        from yamlboard import strict

        unloaded = [f for f in map(ws.file_of, ws.errors) if f and f not in {r.path for r in ws.reports.values()}]
        said = dict(errors)  # of a file that does not load, what its own error does not say already
        errors += [(p, x) for p, x in strict.report_problems(dict.fromkeys([*(r.path for r in ws.reports.values()), *unloaded]))
                   if x.removeprefix(f"{p}: ") not in str(said.get(p, ""))]
        warnings += strict.missing_texts(ws.reports.values()) + strict.same_titles(ws.reports.values())
        wrong, notes, fine = strict.dashboard_problems(args.reports, ws.reports, unloaded)
        errors, warnings = errors + wrong, warnings + notes
        for name in fine:
            out.ok(name, file=str(Path(args.reports) / name))
    if look := Path(args.theme) if args.theme else theme.find(args.reports):
        try:
            warnings += [(str(look), f"{look.name}: {w}") for w in theme.warnings(theme.load(look))]
            out.ok(look.name, file=str(look))
        except theme.ThemeError as e:
            errors.append((str(look), said.of(e)))
    if rules:
        from yamlboard import embed_token

        for host in rules.embed:
            try:
                embed_token.public_keys(Path(args.reports) / host.keys)
            except embed_token.KeysError as e:
                errors.append((access_file, f"embed {host.issuer!r}, keys: {e}"))
        if rules.embed and importlib.util.find_spec("joserfc") is None:
            warnings.append((access_file, "embed: the keys are not fully checked without `pip install \"yamlboard[auth]\"`"))
        ways = [f"sign-in with {', '.join(rules.providers)}"] if rules.providers else []
        ways += [f"embedded in {', '.join(h.issuer for h in rules.embed)}"] if rules.embed else []
        out.ok(f"{ACCESS_FILE}: {'; '.join(ways)}", file=access_file)
    return out.close(errors, warnings)


def _report_problems(report: Report, datasources: Mapping[str, Any], rules: Access | None, broken: bool = False,
                     text: str | None = None) -> tuple[list[Said], list[Said]]:
    """What is wrong in a report that loads, given the folder's datasources and ``rules``, and what to say of it. ``broken``: the
    rules do not load. ``text``: the file's, to look for keys that are not a report's."""
    from yamlboard import query as q
    from yamlboard import region, yaml_text
    from yamlboard.said import Said

    whose = f"report {report.id!r}"
    wrong, notes = [], []
    if undefined := rules.undefined(report.rights) if rules else []:
        wrong.append(Said(f"{whose}: rights not defined in {ACCESS_FILE}: {', '.join(undefined)}", ("rights",), rules.rights))
    if note := _weeks_refused(datasources, report):
        wrong.append(Said(f"{whose}: {note}", ("result_columns",)))
    if note := q.view_note(report):
        notes.append(Said(f"{whose}: {note}", ("view", "chart")))
    notes += [Said(f"{whose}: {note}", ("parameters",)) for note in q.clock_notes(report)]
    _version_problems(report, datasources, text, wrong, notes)
    if report.explore:
        if rules and not report.rights:
            notes.append(Said(f"{whose}: explore: everyone who signs in can look for any row of it, in any combination of its columns. Say who may "
                              "with `rights`", ("rights",)))
        if (most := getattr(datasources.get(report.datasource), "timeout", None)) and report.explore.timeout > most:
            notes.append(Said(f"{whose}: explore.timeout: the datasource stops its queries after {most} s, and that is what readers get", ("explore", "timeout")))
    if text is not None:
        notes += [Said(f"{whose}: {note}", (note.partition(" ")[0],)) for note in region.misplaced(yaml_text.load(text), report.path)]
    if report.rights and rules is None and not broken:
        notes.append(Said(f"{whose} names rights but there is no {ACCESS_FILE}: every reader sees it", ("rights",)))
    if report.reader_values and rules is None and not broken:
        wrong.append(Said(f"{whose} binds reader values ({', '.join(report.reader_values)}) but there is no "
                          f"{ACCESS_FILE}: nobody signs in, so the board refuses it", ("sql",)))
    elif report.reader_values and rules and (unknown := rules.undefined_values(report.reader_values)):
        wrong.append(Said(f"{whose}: reader values not defined in {ACCESS_FILE} `reader`: {', '.join(unknown)}", ("sql",)))
    return wrong, notes


def _version_problems(report: Report, datasources: Mapping[str, Any], text: str | None, wrong: list[Said], notes: list[Said]) -> None:
    """What is wrong in the report's ``version``, or to say of its SQL when it has one, its datasource's too."""
    from yamlboard import choices, one_statement, yaml_text
    from yamlboard.engine import in_memory, url_dialect
    from yamlboard.said import Said
    from yamlboard.schema import CACHE_TTL, NO_VERSION, reads_clock, version_of

    whose = f"report {report.id!r}"
    if text is None and Path(report.path).is_file():
        text = Path(report.path).read_text(encoding="utf-8")
    given = yaml_text.load(text) if text else None  # else a draft
    written = given.get("version") if isinstance(given, dict) else None
    if written is not None and version_of(written) is None:
        notes.append(Said(f"{whose}: version: not used: write `sql:` under it, the query that says the version of the data", ("version",)))
    if report.version is NO_VERSION:
        return
    read = [(f"{'.'.join((*at, ''))}", at, s.version, datasources[s.datasource], s.sql) for at, s in (
        [(("sources", name), s) for name, s in report.sources.items()] or [((), report)])]  # each thing read: where it is written, its version, its SQL
    for where, at, own, url, _ in read:
        if not own or own is NO_VERSION:
            continue
        dialect = url_dialect(url)
        if in_memory(url):
            notes.append(Said(f"{whose}: {where}version: {IN_MEMORY}", (*at, "version")))
        if why := one_statement.problem(own.sql, dialect.name if dialect else None):
            (wrong if why.certain else notes).append(Said(f"{whose}: {where}version.sql: {why}", (*at, "version", "sql"), bare=str(why)))
    versioned = [(f"{where}sql", sql, (*at, "sql")) for where, at, own, url, sql in read if own is not NO_VERSION and (own or getattr(url, "version", None))]
    if versioned and report.sources:
        versioned.append(("sql", report.sql, ("sql",)))
        without = [at for _, at, own, url, _ in read if own is NO_VERSION or not (own or getattr(url, "version", None))]
        if without and (report.cache or 0) > CACHE_TTL:
            notes.append(Said(f"{whose}: its source {without[0][1]!r} has no `version`, so its `cache` is not what readers get: all of its rows are kept "
                              "for the board's `--cache-ttl` at most, 10 minutes by default", without[0]))
    if versioned:
        versioned += [(f"the sql of the choices of {f.name!r}", f.choices.sql, (*report.place_of(f), "choices", "sql"))
                      for f in report.fields if f.choices and f.choices.sql and not choices.apart(report, f)]
    notes += [Said(f"{whose}: {what} reads the clock, so its result changes with no new data: a `cache` longer than that is too long", at)
              for what, sql, at in versioned if sql and reads_clock(sql)]


IN_MEMORY = "on a DuckDB in memory it can read files, not tables: each connection is a database of its own"


def _datasource_versions(datasources: Mapping[str, Any]) -> tuple[list[Said], list[Said]]:
    """What is wrong in the ``version`` of each datasource, and what cannot be told."""
    from yamlboard import one_statement
    from yamlboard.engine import in_memory, url_dialect
    from yamlboard.said import Said

    wrong, notes = [], []
    for name, url in datasources.items():
        if (version := getattr(url, "version", None)) is None:
            continue
        dialect = url_dialect(url)
        if in_memory(url):
            notes.append(Said(f"datasource {name!r}: version: {IN_MEMORY}", (name, "version")))
        if why := one_statement.problem(version.sql, dialect.name if dialect else None):
            (wrong if why.certain else notes).append(Said(f"datasource {name!r}: version.sql: {why}", (name, "version", "sql"), bare=str(why)))
    return wrong, notes


def _ask_versions(ws: Workspace, out: Output) -> list[Problem]:
    """Run each version's query once, as the board will: what is wrong with its answer, never the answer."""
    from yamlboard.engine import redact
    from yamlboard.said import Said
    from yamlboard.schema import NO_VERSION
    from yamlboard.version_query import look, look_failure
    from yamlboard.versions import NoVersion, read_row

    asked: dict[tuple[str, str], tuple[str | None, str, tuple[str, ...]]] = {}
    file = str(ws.datasources_file) if ws.datasources_file else None
    for name, url in ws.datasources.items():
        if version := getattr(url, "version", None):
            asked[url, version.sql] = file, f"datasource {name!r}: version", (name, "version", "sql")
    for report in ws.reports.values():
        for at, s in [(("sources", name), s) for name, s in report.sources.items()] or [((), report)]:
            if s.version and NO_VERSION not in (s.version, report.version):
                asked.setdefault((ws.datasources[s.datasource], s.version.sql), (
                    report.path, f"report {report.id!r}: {'.'.join((*at, 'version'))}", (*at, "version", "sql")))
    errors: list[Problem] = []
    for (url, sql), (where, what, at) in asked.items():
        start = time.perf_counter()
        try:
            read_row(look(url, sql, lambda _: None))
        except NoVersion as e:
            errors.append((where, Said(f"{what}: {e}", at)))
        except Exception as e:  # noqa: BLE001 — any failure is this version's
            errors.append((where, _failure(e, f"{what}: {_plain(redact(str(e)))}", *at) if not isinstance(e, ValueError) else Said(f"{what}: {look_failure(e)}", at)))
        else:
            out.ok(f"{what} ({time.perf_counter() - start:.2f} s)", file=where)
    return errors


def _link_problems(report: Report, reports: Mapping[str, Report]) -> list[Said]:
    from yamlboard import links
    from yamlboard.said import under

    return [under(f"report {report.id!r}: ", p) for p in links.problems(report, reports)]


def _weeks_refused(datasources: Mapping[str, Any], report: Report) -> str | None:
    """A field grouped by week on a database that cannot cut the board's weeks: the page would refuse it."""
    from yamlboard import query as q
    from yamlboard.dialects import DIALECTS
    from yamlboard.engine import url_dialect
    from yamlboard.schema import Grain

    dialect = DIALECTS["duckdb"] if report.sources else url_dialect(datasources[report.datasource])
    weekly = [f.name for f in report.fields if Grain.WEEK in f.grains]
    why = q.no_weeks(report, dialect) if dialect and weekly else None
    if why or not dialect:
        return why and f"{', '.join(weekly)}: {why}"
    return next((why for f in report.fields for g in f.grains if (why := q.no_zone(f, dialect, g))), None)


def _channels_file(args: argparse.Namespace) -> Path:
    return Path(args.channels) if args.channels else Path(args.reports) / CHANNELS_FILE


def _validate_alerts(ws: Workspace, args: argparse.Namespace, errors: list[Problem], warnings: list[Problem]) -> None:
    """Refuse an alert its report does not allow, and one naming a channel ``channels.yml`` does not define."""
    from yamlboard import channels, said

    path = _channels_file(args)
    try:
        found = channels.load(path)
    except channels.ChannelError as e:
        errors.append((str(path), said.of(e)))
        return
    errors += [(str(path), f"{CHANNELS_FILE}: {p}") for p in found.problems()]
    for report in ws.reports.values():
        errors += [(report.path, p) for p in _alert_problems(report, found)]
    if found.operations is None and any(r.alerts for r in ws.reports.values()):
        warnings.append((str(path), f"no `operations` channel in {CHANNELS_FILE}: a check that fails sends nothing"))


def _alert_problems(report: Report, found: Channels) -> list[Said]:
    """What is wrong in a report's alerts, given the channels there are."""
    from yamlboard import alerts, said

    whose = f"report {report.id!r}: "
    out = [said.under(whose, p) for p in alerts.problems(report)]
    for i, alert in enumerate(report.alerts):
        at = ("alerts", i, "notify")
        out += [said.Said(f"{whose}alert {alert.name!r}: unknown channel {c!r}", at, found.entries)
                for c in alert.notify if c not in found.entries]
        out += [said.under(whose, p, *at) for p in alerts.channel_problems(alert, found)]
    return out


def _alert(args: argparse.Namespace) -> int:
    """Check every report's alerts and tell their channels what started or ended."""
    from yamlboard import alerts, channels
    from yamlboard.engine import Workspace, redact

    if not Path(args.reports).is_dir():
        print(f"error  {args.reports} is not a folder", file=sys.stderr)
        return alerts.CHECK_FAILED
    # An option left empty, as by a script's variable that is not set, is not the option left out: that would write to
    # everyone in place of a test address, or start from another state file and send everything again.
    for option in ("send_people_to", "state", "channels", "datasources", "select", "store", "audit"):
        given = getattr(args, option)
        if any(not x.strip() for x in ([given] if isinstance(given, str) else given or [])):
            print(f"error  --{option.replace('_', '-')} is empty: nothing was checked or sent", file=sys.stderr)
            return alerts.CHECK_FAILED
    try:
        ws = Workspace.open(args.reports, args.datasources)
        found = channels.load(_channels_file(args))
        if args.send_people_to is not None:
            channels.address(args.send_people_to)
    except (OSError, ValueError) as e:
        print(f"error  {redact(str(e))}", file=sys.stderr)
        return alerts.CHECK_FAILED
    try:
        code = alerts.run_alerts(ws.told(i18n.ENGLISH), found,  # as its own words are (docs/how-to/language.md)
                                 args.state or alerts.STATE_FILE, args.dry_run, args.select,
                                 args.send_people_to)
    except OSError as e:
        print(f"error  the state file: {e}", file=sys.stderr)
        code = alerts.CHECK_FAILED
    return _readers_alerts(args, found, code)


def _readers_alerts(args: argparse.Namespace, found: Channels, code: int) -> int:
    """The alerts people set on the board, when this is given its storage and `people` in channels.yml; the exit code of
    both. ``code``: that of the reports' alerts."""
    from yamlboard import alerts, reader_alerts_run

    url = (args.store or os.environ.get("YAMLBOARD_STORE", "")).strip()
    if not url or found.sends_dashboards() is None:
        if args.store:
            print(f"warn   --store: {CHANNELS_FILE} has no `people`, so readers set no alert", file=sys.stderr)
        return code
    store_cmd._quiet()
    check, delivery = reader_alerts_run.run(args.datasources, found, args.reports, url, args.dry_run, args.select, args.send_people_to,
                                            args.audit)
    check |= code in (alerts.CHECK_FAILED, alerts.BOTH_FAILED)
    delivery |= code in (alerts.DELIVERY_FAILED, alerts.BOTH_FAILED)
    return alerts.BOTH_FAILED if check and delivery else alerts.CHECK_FAILED if check else (
        alerts.DELIVERY_FAILED if delivery else 0)


def _escape(text: str, prop: bool = False) -> str:
    """A GitHub workflow command's escaping: its message, or (``prop``) a property such as ``file=``."""
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text


def _workspace_file(file: str) -> str:
    """``file`` as GitHub attaches an annotation to it: relative to the repository (``GITHUB_WORKSPACE``, else the
    current directory) when it is inside, with forward slashes."""
    path = Path(file)
    base = Path(os.environ.get("GITHUB_WORKSPACE") or Path.cwd()).resolve()
    try:
        path = path.resolve().relative_to(base)
    except ValueError:
        pass
    return path.as_posix()


def _problems(errors: list[Problem], warnings: list[Problem], fmt: str) -> int:
    """Print the warnings and errors on stderr; with ``--format github``, each also as a workflow command on stdout,
    which GitHub Actions shows as an annotation on its file (on the pull request's diff when the file is in it).
    Exit code 1 if any error."""
    for level, items in (("warning", warnings), ("error", errors)):
        for file, message in items:
            print(f"{'warn' if level == 'warning' else level:<6} {message}", file=sys.stderr)
            if fmt == "github":
                where = f" file={_escape(_workspace_file(file), prop=True)}," if file else " "
                print(f"::{level}{where}title={_escape(f'yamlboard {level}', prop=True)}::{_escape(message)}")
    return 1 if errors else 0


def check_params(items: list[str]) -> dict[str | None, dict[str, str]]:
    """``check``'s ``-p``: ``NAME=VALUE`` under ``None`` (every report), ``ID:NAME=VALUE`` under ``ID``."""
    out: dict[str | None, dict[str, str]] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError(f"expected [REPORT_ID:]NAME=VALUE: {item}")
        rid, colon, name = key.rpartition(":")
        out.setdefault(rid if colon else None, {})[name] = value
    return out


def _param_values(report: Report, given: dict[str, str],
                  reader: Mapping[str, tuple[object, ...]] | None = None) -> dict[str, object]:
    """The report's parameters for ``check`` and ``test``, typed, defaults filled in: what the board sends. When a
    required one has no value, the error ends with the ``-p`` options to add, ready to copy: an example value of its
    type (today for a date), which holds for a report that takes any. ``reader``: the reader's values; none given, a
    reader without any."""
    from yamlboard import query as q
    from yamlboard.schema import FieldType

    raw = {k: v for k, v in given.items() if k in report.param_map}
    if report.explore:
        from yamlboard import explore

        raw = explore.params_of(report, raw)  # the period its page opens on
    try:
        # A row-level security report runs as a reader with no values (IN (NULL), no rows): the SQL still
        # compiles and resolves its columns, which is what CI checks.
        return q.coerce_parameters(report, raw, reader if reader is not None else {n: () for n in report.reader_values})
    except q.InvalidParameters as e:
        def example(kind: FieldType) -> str:
            if kind.temporal:
                return times.today(report.time_zone).isoformat()
            return "true" if kind is FieldType.BOOLEAN else "1" if kind.numeric else "VALUE"

        missing = [p for p in report.parameters if p.required and raw.get(p.name, p.default) in (None, "")]
        if not missing:
            raise
        options = " ".join(f"-p {shlex.quote(f'{p.name}={example(p.type)}')}" for p in missing)
        raise q.InvalidParameters([*e.problems, f"add, with your values: {options}"]) from None


def _notes(engine: Engine, report: Report, shared: tuple[str, Mapping[str, SourceDef]]) -> list[Problem]:
    """What the report's sources say of themselves; of the folder's shared ones, as that file's: the same for each report
    that reads them. ``shared``: that file, and what it holds."""
    from yamlboard.said import under
    from yamlboard.snippets import SOURCES
    from yamlboard.sources import notes_of

    path, sources = shared
    if report.sources and report.sources == sources:
        return [(path, under(f"{SOURCES}: ", n)) for n in notes_of(engine)]
    return [(report.path, under(f"report {report.id!r}: ", n, "sources")) for n in notes_of(engine)]


def _aggregation_errors(report: Report, engine, values: dict, cmap: dict, rows: bool) -> list[str]:
    """What is wrong with each of the report's own ``aggregations``, run once each: a missing one, or one the login may
    not run, would else show only when a reader picks it."""
    from yamlboard import query as q
    from yamlboard.engine import dialect_of, error_text, run
    from yamlboard.said import Said

    out = []
    for name, declared in report.aggregations.items():
        bare = None
        try:
            problem = q.aggregation_problem(report, name, run(engine, q.try_aggregation(
                report, dialect_of(engine), values, name, columns_map=cmap, rows=rows)))
        except Exception as e:  # noqa: BLE001 — the function's failure, reported with the others
            problem, bare = error_text(e), _failure(e, "").bare
        else:
            bare = getattr(problem, "bare", None)
        if problem:
            where = f"aggregations.{name} ({declared.function}): "
            out.append(Said(where + problem, ("aggregations", name), bare=where + (bare or problem)))
    return out


def _clock_notes(engine: Engine, report: Report, values: dict[str, object]) -> list[Said]:
    """What the types of the columns say against the fields' ``local_time``, on a board with a time zone."""
    from yamlboard.engine import clocks
    from yamlboard.said import Said
    from yamlboard.schema import FieldType

    if not any(f.type is FieldType.TIMESTAMP for f in report.fields):
        return []
    out, places = [], {f.name: ("result_columns", i) for i, f in enumerate(report.fields)}
    for name, instants in clocks(engine, report, values).items():
        field = report.field_map[name]
        if instants and field.local_time:
            out.append(Said(f"{name!r} is `local_time`, but its column has a time zone: its values are instants, read hours off. Take the key "
                            "out", (*places[name], "local_time")))
        if instants is False and "local_time" not in field.model_fields_set:
            out.append(Said(f"{name!r}: its column has no time zone, and is read as UTC. Write `local_time: true` if it holds the time of "
                            f"{report.time_zone}, `local_time: false` if it is UTC", places[name], ("true", "false")))
    return out


def _check(args: argparse.Namespace, params: dict[str | None, dict[str, str]], only: str | None = None) -> int:
    """Run every report on its datasource: the probe (its SQL in ``WHERE 1 = 0``: no row, but the SQL must compile
    there and each field must be a column of its result), then the default view unless ``--probe-only``. ``only``: this
    report alone, for an assistant that may have written it. It runs only what is one query for certain, and then says one thing at
    most that the rows decide: several at once would be as many answers on them."""
    from yamlboard import query as q
    from yamlboard.engine import columns_for, dialect_of, redact, run, shared_sources_of
    from yamlboard.said import Said, found_in, under
    from yamlboard.snippets import SOURCES
    from yamlboard.sources import engine_at

    out: Output = args.out
    if _missing(args.reports, out):
        return 1
    ws = _open(args, out)
    if ws is None:
        return 1
    errors: list[Problem] = [(ws.file_of(k), e) for k, e in ws.errors.items()]
    if only is not None:
        errors = []
    warnings: list[Problem] = []
    steady: list[Problem] = []  # those of them that the rows do not decide
    asked = False
    shared = str(Path(args.reports) / SOURCES), shared_sources_of(args.reports)
    unknown = set(params) - set(ws.reports) - set(ws.errors) - {None}
    errors += [(None, f"-p {rid}:...: no report {rid!r}") for rid in sorted(unknown)]
    if only is None:
        errors += _ask_versions(ws, out)
    for report in ws.reports.values() if only is None else [ws.reports[only]]:
        if stray := set(params.get(report.id, {})) - set(report.param_map):  # a typo would test the default
            errors.append((report.path, Said(f"report {report.id!r}: no parameter {', '.join(sorted(stray))}", ("parameters",),
                                             report.param_map)))
            continue
        wrong, unclear = _not_one_query(report, ws.datasources)
        if only is not None:
            wrong, unclear = wrong + unclear, []
        warnings += [(report.path, p) for p in unclear]
        if wrong:
            errors += [(report.path, p) for p in wrong]
            continue
        asked = True
        given = {**params.get(None, {}), **params.get(report.id, {})}
        start = time.perf_counter()
        try:
            values = _param_values(report, given)
            engine = engine_at(q.place(report, ws.url(report), values))
            warnings += [n for n in _notes(engine, report, shared) if n not in warnings]
            cmap = columns_for(engine, report, values)  # the probe; raises when a field is no column
            if report.time_zone and not report.sources:
                clocks = [(report.path, under(f"report {report.id!r}: ", n)) for n in _clock_notes(engine, report, values)]
                steady, warnings = steady + clocks, warnings + clocks
            shown = None if args.probe_only else run(
                engine, q.default_view(report, dialect_of(engine), values, columns_map=cmap))
            failed = _aggregation_errors(report, engine, values, cmap, rows=not args.probe_only)
            if shown is not None and not failed:
                plan = q.default_plan(report, values)
                q.numbers(report, shown, plan.measures)
                for g in [*plan.rows, *plan.columns]:  # the pivot shows them, most charts do not
                    try:
                        q.ordered(report, shown, g.field)
                    except q.ColumnMismatch as e:
                        warnings.append((report.path, found_in(e) or str(e)))
        except Exception as e:  # noqa: BLE001 — any failure is the report's, reported with the others
            if only is not None and (unnamed := getattr(e, "unnamed", None)):
                errors.append((report.path, unnamed))
                continue
            message, prefix = _plain(redact(str(e))), f"report {report.id!r}: "  # no secret of the URL in a CI log
            errors.append((report.path, _failure(e, message if message.startswith(prefix) else prefix + message)))
            continue
        failed += _choices_errors(report, ws, values, probe_only=args.probe_only)
        if report.explore and not args.probe_only:
            try:
                wrong, unclear = _explore_errors(report, ws, values, cmap)
            except Exception as e:  # noqa: BLE001 — the page's own failure, reported with the others
                wrong, unclear = [Said(f"explore: {(said := _failure(e, _plain(redact(str(e))), 'explore'))}", ("explore",), bare=f"explore: {said.bare}")], []
            failed += wrong
            warnings += [(report.path, under(f"report {report.id!r}: ", n)) for n in unclear]
        if failed:
            errors += [(report.path, under(f"report {report.id!r}: ", e)) for e in failed]
            continue
        out.ok(f"{report.id} ({time.perf_counter() - start:.1f} s)", report.id, report.path)
    if only is not None and asked:
        by_rows = [] if errors else [w for w in warnings if w not in steady]
        errors, warnings = errors[:1], steady + by_rows[-1:]
    return out.close(errors, warnings)


def _database(datasources: Mapping[str, Any]) -> Callable[[str], str | None]:
    """The kind of database of a datasource, by its name; None: not known."""
    from yamlboard.engine import url_dialect

    def database(name: str) -> str | None:
        url = datasources.get(name)
        found = url_dialect(url) if isinstance(url, str) else None
        return found.name if found else None

    return database


def _lists(report: Report, database: Callable[[str], str | None]) -> list[tuple[tuple[Any, ...], str, str | None]]:
    """The SQL of the lists people choose from: where it is, and the database it is for."""
    return [((*report.place_of(x), "choices", "sql"), x.choices.sql, database(x.choices.datasource or report.datasource))
            for x in report.searched if x.choices.sql]


def _choices_errors(report: Report, ws: Workspace, values: dict, who: data_tests.Seen | None = None, probe_only: bool = False) -> list[Said]:
    """What is wrong with the lists people choose from, each asked as the board asks it: its columns, a search, a value. Nothing of
    what it holds is said."""
    from yamlboard import choices
    from yamlboard import query as q
    from yamlboard.engine import columns_for, dialect_of, engine_for, run
    from yamlboard.said import Said
    from yamlboard.sources import engine_at

    out, reader = [], who.values if who else {}
    for item in report.searched:
        at = (*report.place_of(item), "choices", "sql")
        try:
            text = "yamlboard"[:max(item.choices.min_length, 1)].ljust(item.choices.min_length, "_")
            if (name := choices.datasource(report, item)) is None:
                if probe_only:
                    continue
                engine = engine_at(q.place(report, ws.url(report), values))
                run(engine, choices.search(report, item, dialect_of(engine), text, values, columns_map=columns_for(engine, report, values)))
                continue
            listed = choices.listing(report, item)
            engine = engine_for(ws.datasources[name])
            columns = columns_for(engine, listed, q.coerce_parameters(listed, {}, {n: reader.get(n, ()) for n in listed.reader_values}))
            if probe_only:
                continue
            chosen = {p: choices.sample(report.param_map[p]) for p in item.choices.narrowed_by.values() if p in report.param_map and values.get(p) is None
                      and not report.param_map[p].type.temporal and report.param_map[p].type.value != "boolean"}
            known = {n: reader.get(n, ()) for n in listed.reader_values}
            for narrowed in ({}, {**values, **chosen}) if item.choices.narrowed_by else ({},):  # apart: nothing to narrow to is no row to read
                run(engine, choices.search(report, item, dialect_of(engine), text, narrowed, reader=known, columns_map=columns))
            run(engine, choices.by_value(report, item, dialect_of(engine), [choices.sample(item)], known, columns))
        except q.ColumnMismatch as e:
            out.append(Said(f"{choices.where(item)}: {_columns_said(e)}", at, bare=(
                f"{choices.where(item)}: a column is not in its `sql`, or matches several of its columns")))
        except Exception as e:  # noqa: BLE001 — the list's failure, reported with the others
            failed = _failure(e, _said(e, who), *at)
            out.append(Said(f"{choices.where(item)}: {failed}", at, bare=f"{choices.where(item)}: {failed.bare}"))
    return out


def _explore_errors(report: Report, ws: Workspace, values: dict, cmap: dict) -> tuple[list[Said], list[Said]]:
    """What is wrong in a report with ``explore``, found by running its queries as its page does, in the time they may take; then what could
    not be proved. Nothing of the rows is said."""
    from yamlboard import explore
    from yamlboard.engine import LimitedUrl, TimeLimit, dialect_of, engine_for, run
    from yamlboard.said import Said

    engine = engine_for(LimitedUrl.within(ws.url(report), report.explore.timeout))
    wrong, unclear, dialect = [], [], dialect_of(engine)
    period, look = explore.period_of(report), explore.Look(report, dialect, values, columns_map=cmap)

    def found(statement: q.Statement, what: str) -> int:
        """How many rows it gives; -1: it was stopped."""
        try:
            return len(run(engine, statement))
        except TimeLimit as e:
            unclear.append(Said(f"explore: {what} took more than {e.seconds} s and was stopped: an index on {report.explore.time!r} and "
                                f"{report.explore.key!r}, or a shorter period, may make it faster", ("explore",)))
            return -1

    for at, when, missing in ((explore.BEFORE, "before", f"{report.explore.time} < :{period.end}"), (explore.AFTER, "after", f"{report.explore.time} >= :{period.start}")):
        if found(explore.outside(report, dialect, values, at), f"looking for rows {when} any period") > 0:
            wrong.append(Said(f"explore: the `sql` does not limit its rows to the period: asked for one hour of {at.year}, it gives rows. Every page would "
                              f"read the whole table. Write `{missing}` in it, on the column itself", ("sql",)))
    found(explore.bars(look).statement, "counting the rows in time")
    shown = found(explore.rows(look, limit=1), "reading the newest rows")
    if found(explore.not_told_apart(look), "looking for a key written twice") > 0:
        wrong.append(Said(f"explore.key: {report.explore.key!r} does not tell rows apart: one has none, or two of the same instant have the same. "
                          "A page could miss rows", ("explore", "key")))
    if report.reader_values:
        unclear.append(Said("explore: not proved that the `sql` limits its rows to the period: `check` runs as a reader without values, who has no row", ("sql",)))
    elif not shown:
        unclear.append(Said("explore: not proved that the `sql` limits its rows to the period, nor that the key tells rows apart: there is no row in the "
                            f"period. Choose another: `-p {period.start}=… -p {period.end}=…`", ("sql",)))
    return wrong, unclear


def _columns_said(e: Exception) -> str:
    """A list's columns that are not in its SQL, in its own words: it is read as a report, whose message says fields."""
    return str(e).partition(": ")[2].replace("fields not in the SQL result", "columns not in its `sql`").replace(
        "fields matching several columns", "columns written twice in its `sql`")


def _not_one_query(report: Report, datasources: Mapping[str, Any], tests: bool = False,
                   lists: bool = False) -> tuple[list[Said], list[Said]]:
    """What is wrong in the report's SQL that leaves the parentheses it is placed in (``one_statement``): what it runs then is not
    this one query, and may write. First what is certain, then what cannot be told. ``tests``: in the expressions of its data
    tests too. ``lists``: in that of the lists people choose from, alone."""
    from yamlboard import one_statement
    from yamlboard.said import Said

    database = _database(datasources)
    own = "duckdb" if report.sources else database(report.datasource)
    texts = [(("sql",), report.sql, own)]
    texts += [(("sources", n, "sql"), s.sql, database(s.datasource)) for n, s in report.sources.items() if s.sql]
    texts = _lists(report, database) if lists else texts + _lists(report, database)
    texts += [(("tests", i, "expression"), t.expression, own) for i, t in enumerate(report.tests) if tests and not lists and t.expression]
    out: tuple[list[Said], list[Said]] = [], []
    for at, sql, name in texts:
        if why := one_statement.problem(sql, name):
            out[not why.certain].append(Said(f"report {report.id!r}: {'.'.join(map(str, at))}: {why}", at, bare=str(why)))
    return out


def _failure(e: Exception, text: str, *at: Any) -> Said:
    """``text``, what the usual output says of a run that failed, with the key that ``e`` is about, and what of it an answer in
    JSON holds: no text of a database that can quote a value. ``at``: the key when ``e`` does not know it."""
    from yamlboard import query as q
    from yamlboard.engine import DB_ERRORS, redact
    from yamlboard.said import Said, found_in, hushed

    if (known := found_in(e)) is not None:
        return Said(text, known.path, known.allowed, known.line, known.parts, known.bare)
    source = getattr(e, "source", None)
    path = at or (("sources", source) if source else ("parameters",) if isinstance(e, q.InvalidParameters) else
                  ("view", "filters") if isinstance(e, q.NotAllowed) else ("sql",))
    if (told := getattr(e, "without_data", None)) is None:
        ours = isinstance(e, (*DB_ERRORS, ImportError)) or type(e).__module__.partition(".")[0] == "yamlboard" or type(e) is ValueError
        told = hushed(redact(str(e))) if ours else f"{type(e).__name__}. Its text is left out: it can quote the data"
    return Said(text, path, bare=told)


_MORE = re.compile(r"\n\(Background on this error at: https://sqlalche\.me/\S*\)\s*\Z")


def _plain(message: str) -> str:
    """A database's error without SQLAlchemy's link to its own manual."""
    return _MORE.sub("", message)


@contextlib.contextmanager
def _told_once() -> Iterator[None]:
    """A failed run is the command's to say, with the report: not the run log's too, which nothing keeps here."""
    log, other = logging.getLogger("yamlboard"), lambda r: not str(r.msg).startswith("run %s failed")
    log.addFilter(other)
    try:
        yield
    finally:
        log.removeFilter(other)


def _said(e: Exception, who: data_tests.Seen | None) -> str:
    """An error for a CI log: no secret of the URL, and no reader value that the database quotes."""
    from yamlboard import query as q
    from yamlboard.engine import redact, without_reader_values

    values = [v for given in (who.values.values() if who else ()) for v in given]
    if values and (said := getattr(e, "for_log", None)):
        return said
    return without_reader_values(_plain(redact(str(e))), {f"{q.READER_BIND}{i}": v for i, v in enumerate(values)})


def _refused(engine: Engine, report: Report, check: data_tests.Check, who: data_tests.Seen) -> tuple[bool, str]:
    """The verdict of a test whose reader the board refuses. The SQL runs when the report binds reader values."""
    from yamlboard import data_tests
    from yamlboard.engine import run

    if not data_tests.shows_nothing(check):
        return False, f"the board does not show them this report: {who.refused}"
    return data_tests.refused_verdict(who, int(run(engine, check.statement).iloc[0, 0]) if report.reader_values else 0)


def _test(args: argparse.Namespace, params: dict[str | None, dict[str, str]]) -> int:
    """Run every report's data tests: each as one query on its datasource that counts the rows breaking it."""
    from yamlboard import access, data_tests
    from yamlboard import query as q
    from yamlboard.engine import dialect_of, run, shared_sources_of
    from yamlboard.said import Said, under
    from yamlboard.snippets import SOURCES
    from yamlboard.sources import engine_at

    out: Output = args.out
    if _missing(args.reports, out):
        return 1
    ws = _open(args, out)
    if ws is None:
        return 1
    errors: list[Problem] = [(ws.file_of(k), e) for k, e in ws.errors.items()]
    errors += [(None, f"--select {rid!r}: no such report") for rid in args.select if rid not in ws.reports]
    warnings: list[Problem] = []
    shared = str(Path(args.reports) / SOURCES), shared_sources_of(args.reports)
    ran = 0
    for report in ws.reports.values():
        if not report.tests or (args.select and report.id not in args.select):
            continue
        wrong, unclear = _not_one_query(report, ws.datasources, tests=True)
        warnings += [(report.path, p) for p in unclear]
        if wrong:
            errors += [(report.path, p) for p in wrong]
            continue
        given = {**params.get(None, {}), **params.get(report.id, {})}
        for reader, tests in data_tests.by_reader(report.tests):
            if reader is None and report.reader_values:  # no reader, no rows: all but row_count would pass on nothing
                out.line(f"SKIP   {report.id}  {len(tests)} tests not run: it binds reader values (row-level security)")
                warnings.append((report.path, Said(f"report {report.id!r}: data tests skipped, the report binds reader values",
                                                   ("tests",))))
                continue
            who = None
            try:
                # access.yml is read only for a test that names an account; a broken one fails that test, with its reason
                who = data_tests.seen(reader, report, None if reader.values else access.load(args.reports)) if reader else None
                values = _param_values(report, given, who.values if who else None)
                engine = engine_at(q.place(report, ws.url(report), values))
                warnings += [n for n in _notes(engine, report, shared) if n not in warnings]  # once, not per reader
                checks = data_tests.build(report, dialect_of(engine), values, tests)
                if lists := [] if who and who.refused else _choices_errors(report, ws, values, who):
                    whose = f"as {reader.label}: " if reader else ""
                    errors += [(report.path, under(f"report {report.id!r}: {whose}", e)) for e in lists]
                empty = (who is not None and who.refused is None and any(c.needs_rows for c in checks)
                         and not int(run(engine, data_tests.rows(report, dialect_of(engine), values)).iloc[0, 0]))
            except Exception as e:  # noqa: BLE001 — the report's failure, reported with the others
                whose = f"tests as {reader.label}: " if reader else ""
                if reader:
                    out.line(f"FAIL   {report.id}  {whose}not run")
                place = next(i for i, t in enumerate(report.tests) if t is tests[0])
                at = ("tests", place, "reader") if reader else ()
                errors.append((report.path, _failure(e, f"report {report.id!r}: {whose}{_said(e, who)}", *at)))
                continue
            for c in checks:
                ran += 1
                quiet = None
                try:
                    if who and who.refused:
                        ok, detail = _refused(engine, report, c, who)
                    elif empty and c.needs_rows:
                        ok, detail = False, data_tests.NO_ROWS
                    else:
                        ok, detail = data_tests.verdict(c, int(run(engine, c.statement).iloc[0, 0]))
                except Exception as e:  # noqa: BLE001 — a query that fails is a failed test, with its reason
                    ok, detail, quiet = False, f"error: {_said(e, who)}", f"error: {_failure(e, '').bare}"
                out.line(f"{'PASS' if ok else 'FAIL'}   {report.id}  {c.label}  ({detail})")
                at = ("tests", c.at)
                if ok:
                    out.passed.append({"file": report.path, "report": report.id, "key": f"tests.{c.at}", "test": c.plain})
                else:
                    errors.append((report.path, Said(f"report {report.id!r}: test {c.label}: {detail}", at,
                                                     bare=f"test {c.plain}: {quiet or detail}")))
    if not ran and not errors:
        out.line("no data tests declared")
    return out.close(errors, warnings)


def _mcp(args: argparse.Namespace) -> int:
    """Serve the folder's files to an AI assistant, over standard input and output."""
    if not Path(args.reports).is_dir():
        print(f"error  {args.reports} is not a folder", file=sys.stderr)
        return 1
    if importlib.util.find_spec("mcp") is None:
        print("error  the MCP server needs its library: pip install \"yamlboard[mcp]\"", file=sys.stderr)
        return 1
    from yamlboard import mcp_server

    log = logging.getLogger("yamlboard")  # its own words of a failed run would reach the assistant's log
    log.addHandler(logging.NullHandler())
    log.propagate = False
    return mcp_server.serve(args.reports, args.datasources, args.database)


def _dbt(args: argparse.Namespace) -> int:
    """Write a report file per model of a dbt manifest; a file or a report already there is kept."""
    from yamlboard import dbt, discover
    from yamlboard.schema import load_reports

    try:
        drafted = dbt.draft(dbt.load(args.manifest), args.datasource, args.select)
    except dbt.ManifestError as e:
        print(f"yamlboard: {e}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    there = load_reports(out)[0]
    for report_id, report in drafted.reports.items():
        path = out / f"{report_id}.yml"
        if path.exists() or report_id in there:
            print(f"kept   {there[report_id].path if report_id in there else path}  (already there)")
            continue
        path.write_text(discover.to_yaml(report), encoding="utf-8")
        note = f"  (no data_type, drafted as string: {', '.join(u)})" if (u := drafted.untyped.get(report_id)) else ""
        print(f"wrote  {path}{note}")
    for model, why in drafted.skipped.items():
        print(f"skip   {model}  ({why})")
    if not drafted.reports:
        print("yamlboard: no model to draft a report from", file=sys.stderr)
        return 1
    return 0


def _sql(args: argparse.Namespace) -> int:
    """Print the SQL of a report's default view: what the app sends before any user choice."""
    from yamlboard import query as q
    from yamlboard import rest
    from yamlboard.dialects import DIALECTS
    from yamlboard.schema import ReportError, load_report

    try:
        report = load_report(args.report)
    except ReportError as e:
        print(e, file=sys.stderr)
        return 1
    for option, given in (("-p", args.param), ("-r", args.reader)):
        if wrong := next((g for g in given if "=" not in g), None):
            print(f"{option} {wrong!r}: expected NAME=VALUE", file=sys.stderr)
            return 1
    params: dict[str, object] = dict(p.split("=", 1) for p in args.param)
    # A reader's values, as the board would bind them for one signed-in reader: name=v1,v2 (name= for none).
    reader = {name: tuple(v for v in values.split(",") if v)
              for name, values in (r.split("=", 1) for r in args.reader)}
    params.update(q.reader_params(reader))
    if report.sources and args.dialect != "duckdb":
        print(f"report {report.id!r} joins its sources in DuckDB: --dialect {args.dialect} does not apply",
              file=sys.stderr)
        return 1
    try:
        place = q.place(report, dict.fromkeys(report.sources, "") if report.sources else "", params)
        stmt = q.default_view(report, DIALECTS[args.dialect], params)
    except (q.InvalidParameters, q.NotAllowed) as e:
        print(e, file=sys.stderr)
        return 1
    for s in place.sources if isinstance(place, q.Joined) else ():
        try:
            asked = rest.preview(s.request, dict(s.binds)) if isinstance(s, q.ApiQuery) else s.sql
        except rest.RestError as e:
            print(f"source {s.name!r}: {e}", file=sys.stderr)
            return 1
        print(f"-- source {s.name}, on the datasource {s.datasource}\n{asked}\n-- binds: {dict(s.binds)}\n")
    if report.sources:
        print("-- the report, on the sources' rows (DuckDB)")
    print(stmt.sql)
    print(f"-- binds: {stmt.binds}")
    return 0


def _call(cmd: list[str], env: dict[str, str]) -> int:
    """Run ``cmd`` until it exits. Ctrl+C reaches it directly (same process group), so this process ignores
    it rather than dying with a traceback; ``kill -15`` reaches only this process, so it is passed on.
    Streamlit stops cleanly on either."""
    proc = subprocess.Popen(cmd, env=env)
    previous = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, lambda *_: proc.terminate())
    try:
        code = proc.wait()
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)
    return 128 - code if code < 0 else code  # killed by signal N: the shell's 128 + N


# yamlboard runs Streamlit in a process of its own, which is yamlboard too, called with the hidden first argument STREAMLIT
# and the variable SERVES (main): it sets up the server first. A standalone executable (PyInstaller, packaging/yamlboard.spec)
# is yamlboard itself, with no ``-m``.
FROZEN = getattr(sys, "frozen", False)
STREAMLIT = "streamlit"
SERVES = "YAMLBOARD_SERVES"


def _streamlit_cmd() -> list[str]:
    return [sys.executable, *([] if FROZEN else ["-m", "yamlboard"]), STREAMLIT]


def _run_streamlit(argv: list[str]) -> int:
    try:
        from streamlit.web import cli as stcli

        from yamlboard import listening

        listening.set_up_server()
        listening.load()
    except KeyboardInterrupt:  # before Streamlit, which stops cleanly on it
        return 130
    return stcli.main(args=argv, prog_name="streamlit")


def _streamlit(app: str, env: dict[str, str], extra: list[str], log_dir: str | None, log_name: str) -> int:
    """Start ``app`` once its log directory is writable; exit code 2 without starting it otherwise."""
    script = Path(__file__).with_name(app)
    try:
        d: Path | str
        if logs.to_stdout(log_dir):
            logs.check_stdout()
            d = logs.STDOUT
        else:
            d = logs.check_dir(log_dir, log_name)
    except logs.LogDirError as e:
        print(f"yamlboard: {e}: not starting", file=sys.stderr)
        return 2
    env["YAMLBOARD_LOG_DIR"] = str(d)
    given = _theme_given(env, extra)
    env.pop("YAMLBOARD_THEME_SIDE", None)
    if given or env.get(THEME_VAR):
        from yamlboard import theme

        # Their own background says the rest is theirs too: such a board keeps the colours it has.
        if not env.get(THEME_VAR) and "STREAMLIT_THEME_BACKGROUND_COLOR" not in given and _theme_base(env, extra) == theme.DARK:
            env[theme.SIDE] = theme.DARK  # all of yamlboard's colours on that side, the charts' too
            given.discard("STREAMLIT_THEME_BASE")
        env.update(theme.variables(theme.current(env), given))
    else:
        env.update(OWN_THEME)
    # No usage statistics sent to Streamlit unless asked for, as in the Docker image: a variable or an option wins.
    env.setdefault("STREAMLIT_BROWSER_GATHER_USAGE_STATS", "false")
    # Streamlit collects garbage after every run of the page, and every other reader waits, about 80 ms a click
    # (4 CPUs, Streamlit 1.64, 2026-12-30). Python still collects by itself.
    if not _in_config_file("runner.postScriptGC"):  # which the variable would win over; a --runner.postScriptGC wins over it
        env.setdefault("STREAMLIT_RUNNER_POST_SCRIPT_GC", "false")
    # Streamlit rewrites each page to show its bare expressions, and compiles it again once the last reader has left: 56 ms for the
    # dashboards' (same machine, Streamlit 1.64, 2027-01-02). No page of ours has one (tests/test_listening.py).
    if not _in_config_file("runner.magicEnabled"):
        env.setdefault("STREAMLIT_RUNNER_MAGIC_ENABLED", "false")
    if FROZEN:
        # Streamlit takes a package outside site-packages for a source checkout and serves its frontend
        # from a dev server on port 3000 instead of its bundled files.
        env.setdefault("STREAMLIT_GLOBAL_DEVELOPMENT_MODE", "false")
    env[SERVES] = "1"
    return _call([*_streamlit_cmd(), "run", str(script), *extra], env=env)


def _metrics(env: dict[str, str], given: str | None) -> int:
    """``--metrics``, else ``$YAMLBOARD_METRICS``, into the board's environment. 2: not an address."""
    text = env.pop(metrics.VAR, "").strip() if given is None else given
    if given is None and not text:
        return 0
    try:
        host, port = metrics.address(text)
    except ValueError as e:
        print(f"yamlboard run --metrics: {e}", file=sys.stderr)
        return 2
    env[metrics.VAR] = text
    print(f"yamlboard: metrics on {metrics.url(host, port)}" + ("" if _is_loopback(host) else (
        ", without sign-in: whoever reaches it reads the names of the reports and datasources, and how much they are "
        "used")), file=sys.stderr)
    return 0


def _hints(env: dict[str, str], given: str | None) -> int:
    """``--hints``, else ``$YAMLBOARD_HINTS``, into the board's environment. 2: not an address, or no token."""
    text = env.pop(hints.VAR, "").strip() if given is None else given
    if given is None and not text:
        return 0
    try:
        host, port = metrics.address(text)
        hints.tokens()
    except ValueError as e:
        print(f"yamlboard run --hints: {e}", file=sys.stderr)
        return 2
    env[hints.VAR] = text
    print(f"yamlboard: hints on {metrics.url(host, port, hints.PATH)}" + ("" if _is_loopback(host) else (
        ", in plain HTTP: its token can be read on the way, so keep it on a private network")), file=sys.stderr)
    return 0


def _prepare_pages() -> int:
    """Read the pages of ``board.yml`` as soon as the board listens, before anybody opens one. What they need is loaded here, in the main
    thread: loaded beside it, two threads would import the same modules."""
    if not os.environ.get(PREPARE_VAR):
        return 0
    from streamlit import runtime

    from yamlboard import board

    def start() -> None:
        while not runtime.exists():  # a board that cannot listen reads nothing
            time.sleep(0.2)
        try:
            logs.setup("yamlboard.log")
        except logs.LogDirError:  # no log, no query: the pages say so
            return
        if board.cache_ttl():
            board.start_preparing()

    threading.Thread(target=start, name="yamlboard-prepare-start", daemon=True).start()
    return 0


def _serve_hints() -> int:
    """As ``_serve_metrics``."""
    if not (text := os.environ.get(hints.VAR)):
        return 0
    host, port = metrics.address(text)
    try:
        hints.serve(host, port)
    except (OSError, hints.TokenError) as e:
        print(f"yamlboard run --hints: {metrics.url(host, port, hints.PATH)}: {getattr(e, 'strerror', None) or e}: not starting", file=sys.stderr)
        return 2
    return 0


def _serve_metrics() -> int:
    """In the board's process, before Streamlit starts. 2: the address cannot be listened on."""
    if not (text := os.environ.get(metrics.VAR)):
        return 0
    host, port = metrics.address(text)
    try:
        metrics.serve(host, port)
    except OSError as e:
        print(f"yamlboard run --metrics: {metrics.url(host, port)}: {e.strerror or e}: not starting", file=sys.stderr)
        return 2
    return 0


def _theme_base(env: dict[str, str], extra: list[str]) -> str | None:
    """``--theme.base``, the last one, else its variable."""
    base = env.get("STREAMLIT_THEME_BASE")
    for a, after in zip(extra, [*extra[1:], ""], strict=False):
        if a.partition("=")[0] == "--theme.base":
            base = a.partition("=")[2] if "=" in a else after
    return base


def _theme_given(env: dict[str, str], extra: list[str]) -> set[str]:
    """The theme options the operator sets, as the names of their variables: a STREAMLIT_THEME_* variable, a --theme.*
    option, and those of Streamlit's config.toml but for the five that yamlboard has always set over that file."""
    def variable(option: str) -> str:
        return "STREAMLIT_" + re.sub(r"([a-z])([A-Z])", r"\1_\2", option).replace(".", "_").upper()

    given = {k for k in env if k.startswith("STREAMLIT_THEME_")}
    given |= {variable(a[2:].partition("=")[0]) for a in extra if a.startswith("--theme.")}
    if not any(os.path.exists(folder / ".streamlit" / "config.toml") for folder in (Path.cwd(), Path.home())):  # as Streamlit asks
        return given  # no file, nothing more to read: Streamlit, 45 MB, is not loaded to say so

    from streamlit import config

    always = {f"STREAMLIT_THEME_{k}" for k in ("BASE", "PRIMARY_COLOR", "BACKGROUND_COLOR", "SECONDARY_BACKGROUND_COLOR", "TEXT_COLOR")}
    filed = {variable(k) for k, o in config.get_config_options(force_reparse=True).items()
             if k.startswith("theme.") and o.value is not None and variable(k) not in env}
    return given | (filed - always)


def _clock_and_cache(env: dict[str, str], args: argparse.Namespace) -> None:
    if args.cache_ttl is not None:
        env["YAMLBOARD_CACHE_TTL"] = str(args.cache_ttl)
    if (size := env.get(RESULTS_VAR, "").strip()) and megabytes(size) is None:
        raise SystemExit(f"yamlboard: {RESULTS_VAR}={size!r}: a number of megabytes, from 1")
    if args.max_rows is not None:
        env[MAX_ROWS_VAR] = str(args.max_rows)
    if args.today is not None:
        env[times.TODAY_VAR] = args.today


def _option_value_back(argv: list[str], args: argparse.Namespace, extra: list[str]) -> None:
    """``run --server.port 8600``: argparse knows no Streamlit option, so it takes 8600 for the optional folder. A
    "folder" right after such an option is its value: given back to it, and no folder is named."""
    if args.reports is None:
        return
    i = argv.index(args.reports)
    before = argv[i - 1] if i else ""
    if before.startswith("--") and "=" not in before and before in extra:
        extra.insert(extra.index(before) + 1, args.reports)
        args.reports = None


def _chart_engine(env: dict[str, str], args: argparse.Namespace) -> None:
    """``--charts``, else ``$YAMLBOARD_CHARTS``, into the app's environment; a name or a Plotly install that is
    missing stops here, not on the first chart."""
    name = args.charts or env.get(chart_engine.VAR) or chart_engine.VEGA
    if name not in chart_engine.ENGINES:
        raise SystemExit(f"yamlboard: {chart_engine.VAR}={name!r}: one of {', '.join(chart_engine.ENGINES)}")
    if name == chart_engine.PLOTLY and importlib.util.find_spec("plotly") is None:
        raise SystemExit("yamlboard: the plotly chart engine needs Plotly: pip install 'yamlboard[plotly]'")
    env[chart_engine.VAR] = name


def _theme(env: dict[str, str], args: argparse.Namespace) -> None:
    """``--theme``, else ``$YAMLBOARD_THEME``, else the reports' folder's, checked, into the app's environment. A theme
    that does not load stops here; a contrast that is too low is only said."""
    named = args.theme or env.pop(THEME_VAR, None)
    if not named and not (args.reports and any((Path(args.reports) / name).is_file() for name in THEME_FILES)):
        return

    from yamlboard import theme

    path = Path(named) if named else theme.find(args.reports) if args.reports else None
    if path is None:
        return
    try:
        found = theme.load(path)
    except theme.ThemeError as e:
        raise SystemExit(f"yamlboard: {e}") from e
    for w in theme.warnings(found):
        print(f"yamlboard: warning: {path}: {w}", file=sys.stderr)
    env[theme.VAR] = str(path.absolute())  # links not followed: its images are looked for beside this one


def _language(env: dict[str, str], args: argparse.Namespace) -> None:
    """``--language``, else ``$YAMLBOARD_LANGUAGE``, else English, into the app's environment."""
    name = args.language or env.get(i18n.VAR) or i18n.ENGLISH
    if name not in i18n.CHOICES:
        raise SystemExit(f"yamlboard: {i18n.VAR}={name!r}: one of {', '.join(i18n.CHOICES)}")
    env[i18n.VAR] = name


def _region(folder: str | Path) -> region.Board:
    """The folder's regional settings, or the command stops: a wrong file is never a Monday week."""
    from yamlboard import region

    try:
        return region.load(folder)
    except RegionError as e:
        raise SystemExit(f"yamlboard: {e}") from None


def _no_edit(reports: str | None) -> str | None:
    """Why the board cannot edit ``reports``; None: it can."""
    if not reports:
        return "name the folder of reports to edit"
    if not Path(reports).is_dir():
        return f"{reports} is not a folder"
    if editing.has_access_rules(Path(reports)):
        return (f"{reports} has access rules ({ACCESS_FILE}), which do not say who may edit. Edit a copy of the "
                "folder without them, or the files themselves")
    return None


def _embeds(env: dict[str, str]) -> bool:
    """Whether other applications may show the board: ``access.yml`` has ``embed``. The board then starts another way
    (``serve.py``), so turning it on takes a restart. A file that does not load is said on the board, as before.
    It also tells the board that there are rules, should they go away before the first visit."""
    env.pop(EMBED_VAR, None)
    env.pop(RULED_VAR, None)
    folder = env.get("YAMLBOARD_REPORTS")
    if not folder or not any(os.path.lexists(Path(folder) / name) for name in ACCESS_FILES):
        return False
    env[RULED_VAR] = "1"  # broken ones too
    from yamlboard import access

    try:
        rules = access.load(folder)
    except access.AccessError:
        return False
    if not (rules and rules.embed):
        return False
    env[EMBED_VAR] = "1"
    return True


def _changes(args: argparse.Namespace) -> int:
    import traceback

    from yamlboard import changes

    failed = None
    try:
        text = changes.text(args.reports, args.since)
    except changes.ChangesError as e:
        failed = str(e)
    except Exception as e:  # noqa: BLE001 — any other may quote the files: its kind and its place only
        at = traceback.extract_tb(e.__traceback__)[-1]
        failed = f"the reports could not be compared ({type(e).__name__}, {Path(at.filename).name} line {at.lineno})"
    if failed is not None:
        print(f"yamlboard changes: {failed}", file=sys.stderr)
        text = changes.FAILED  # over the comment of an earlier push, which no longer says what this one changes
    else:
        print(text or f"Nothing changes in the reports of {changes.code(args.reports)}.")
    if args.post:
        from yamlboard import comment, forge

        try:
            print(f"yamlboard changes: {comment.post(text)}", file=sys.stderr)
        except forge.ForgeError as e:  # a request from a fork has a token that only reads: its job passes
            print(f"yamlboard changes: warning: no comment on the request: {e}", file=sys.stderr)
    return 0 if failed is None else 2


def _proposals(args: argparse.Namespace) -> str | None:
    """Where the board proposes changes, for its environment; None: nowhere. ``ValueError`` says why it cannot."""
    if not args.propose:
        if args.propose_branch or args.propose_folder or args.propose_service:
            raise ValueError("name the repository: --propose https://github.com/acme/reports")
        return None

    from yamlboard import forge

    if args.edit:
        raise ValueError("a board either writes its files (--edit) or proposes changes to them")
    if not args.reports or not Path(args.reports).is_dir():
        raise ValueError("name the folder of the reports")
    if not editing.has_access_rules(Path(args.reports)) and audit.target(args.audit):
        raise ValueError(f"the audit trail is on and the folder has no {ACCESS_FILE}: testing a query would show rows it does not record")
    target = forge.target(args.propose, args.propose_branch, args.propose_folder, args.propose_service)
    try:
        forge.token()
    except forge.ForgeError as e:
        raise ValueError(str(e)) from None
    if said := forge.warning(target):
        print(f"yamlboard: warning: {said}", file=sys.stderr)
    return target.dumps()


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        """Its message quotes what was typed: an address may hold a password, and a space."""
        super().error(re.sub(r"\S*(://|:\S.*@).*", "***", message, flags=re.DOTALL))


def _wrong_address(args: argparse.Namespace) -> str | None:
    """Why an argument is no folder or file but an address this command does not read. A board must not start on it: it would be
    empty, and open to all."""
    for option in ("datasources", "channels", "theme"):
        if places.typed_as_one(given := getattr(args, option, None) or "") and not Path(given).exists():
            return f"--{option} {places.shown(given)}: expected a file, not an address"
    for given in [getattr(args, name, None) or "" for name in ("report", "old")] if args.command in ("sql", "export", "compare") else []:
        if places.typed_as_one(given) and not Path(given).exists():
            return f"{places.shown(given)}: expected a report or a file, not an address"
    given = getattr(args, "reports", None) or ""
    if not places.typed_as_one(given) or Path(given).exists() or (places.is_address(given) and args.command in ("run", "alert", "export", "send")):
        return None
    return f"{places.shown(given)}: expected " + (
        f"a folder, or the address of a deployed copy: {places.expected()}" if args.command in ("run", "alert", "export", "send")
        else f"a folder: `yamlboard {args.command}` does not read an address")


@contextlib.contextmanager
def _copied(args: argparse.Namespace) -> Iterator[int]:
    """``args.reports`` as a folder, when it is the address of a deployed copy: unpacked for as long as the block runs, and
    all its files from one commit. 0, or an exit code: the copy cannot be used, which is said."""
    if not places.is_address(args.reports):
        yield 0
        return
    with deployed.private_folder() as root:
        try:
            version = deployed.fetch(args.reports, root, args.datasources)
        except deployed.CopyError as e:
            print(f"error  the deployed copy: {e}", file=sys.stderr)
            yield 1
            return
        print(f"yamlboard: the deployed copy: commit {version.commit[:12]}", file=sys.stderr)
        address, args.reports = args.reports, str(version.folder)
        if args.command == "run":
            args.copy = deployed.variables(address, version, args.copy_outage)
        yield 0


def _run_copy(args: argparse.Namespace, extra: list[str]) -> int:
    """``yamlboard run`` on an address."""
    if args.edit:
        print("yamlboard run --edit: a deployed copy is not edited: change the reports in Git", file=sys.stderr)
        return 2
    if args.copy_outage is None:
        try:
            args.copy_outage = deployed.seconds(os.environ.get(deployed.OUTAGE_VAR, "").strip() or str(deployed.OUTAGE))
        except ValueError as e:
            print(f"yamlboard run: {deployed.OUTAGE_VAR}={e}", file=sys.stderr)
            return 2
    with _copied(args) as failed:
        return failed or _run(args, extra)


def _run(args: argparse.Namespace, extra: list[str]) -> int:
    if places.is_address(args.reports):
        return _run_copy(args, extra)
    if args.edit and (why := _no_edit(args.reports)):
        print(f"yamlboard run --edit: {why}", file=sys.stderr)
        return 2
    if args.edit and audit.target(args.audit):
        print("yamlboard run --edit: the audit trail is on (--audit or YAMLBOARD_AUDIT), and editing shows rows it does not "
              "record: a query's test run, a new report's preview. Start one board to edit, and another with the trail for "
              "the readers", file=sys.stderr)
        return 2
    try:
        proposals = _proposals(args)
    except ValueError as e:
        print(f"yamlboard run --propose: {e}", file=sys.stderr)
        return 2
    env = dict(os.environ)
    try:
        if trail := audit.check(args.audit):
            env[audit.VAR] = trail
    except audit.AuditError as e:
        print(f"yamlboard: {e}: not starting", file=sys.stderr)
        return 2
    for name in ("YAMLBOARD_REPORTS", IMPORT_VAR, editing.EDIT_VAR, HISTORY_VAR, PROPOSE_VAR, PREPARE_VAR, deployed.ADDRESS_VAR):  # set from the arguments only, whatever the shell says
        env.pop(name, None)
    if args.history:
        env[HISTORY_VAR] = "1"
    if proposals:
        env[PROPOSE_VAR] = proposals
    if args.reports:
        if not Path(args.reports).is_dir():  # said, not refused: a volume may come after the board
            print(f"warn   {args.reports} is not a folder: the board shows no report until it is", file=sys.stderr)
        env["YAMLBOARD_REPORTS"] = str(Path(args.reports).resolve())
        env.update(getattr(args, "copy", {}))
        # Without the file, nothing that reads it is loaded: this process waits as long as the board runs.
        if any((Path(args.reports) / name).is_file() for name in BOARD_FILES):
            if (weeks := _region(args.reports)).week:
                print(f"yamlboard: {weeks.said()}", file=sys.stderr)
            if weeks.prepared:
                env[PREPARE_VAR] = "1"
        if args.edit:
            env[editing.EDIT_VAR] = "1"
        if (args.edit or proposals and not editing.has_access_rules(Path(args.reports))) and (why := _loopback_only(env, extra)):
            print(f"yamlboard run --{'edit' if args.edit else 'propose'}: {why}", file=sys.stderr)
            return 2
    else:
        # No folder named: the board starts empty and imports one. An imported folder's reports run their SQL here
        # and its datasources.yml reads this machine's files and ${VAR}: on this machine only, as `dev`.
        env[IMPORT_VAR] = "1"
        _loopback_or_warn(env, extra, "the board started without a folder")
    if args.reports and not args.edit:
        _open_to_all(args.reports, extra)
    _clock_and_cache(env, args)
    _chart_engine(env, args)
    _theme(env, args)
    if code := _metrics(env, args.metrics) or _hints(env, args.hints):
        return code
    _language(env, args)
    if code := store_cmd.at_start(args, env):
        return code
    if args.datasources:
        env["YAMLBOARD_DATASOURCES"] = str(Path(args.datasources).resolve())
    # The board is for readers: no Deploy button, no developer menu. A variable or a --client.toolbarMode wins.
    env.setdefault("STREAMLIT_CLIENT_TOOLBAR_MODE", "viewer")
    return _streamlit("serve.py" if _embeds(env) else "app.py", env, extra, args.log_dir, "yamlboard.log")


def _day(text: str) -> str:
    if not times.is_day(text):
        raise argparse.ArgumentTypeError("a day, YYYY-MM-DD")
    return times.parse_date(text).isoformat()


def _seconds(text: str) -> int:
    value = int(text)
    if not 0 <= value <= 86400:
        raise argparse.ArgumentTypeError("from 0 (no cache) to 86400 seconds")
    return value


def _rows(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MOST_ROWS:
        raise argparse.ArgumentTypeError(f"from 1 to {MOST_ROWS}")
    return value


def _most_rows(args: argparse.Namespace) -> int:
    """``--max-rows``, else its variable, which is refused as the option is; the exit code."""
    if args.max_rows is None and (given := os.environ.get(MAX_ROWS_VAR, "").strip()):
        try:
            args.max_rows = _rows(given)
        except (ValueError, argparse.ArgumentTypeError):
            print(f"yamlboard {args.command}: {MAX_ROWS_VAR}: a whole number from 1 to {MOST_ROWS} is expected, not {given!r}", file=sys.stderr)
            return 2
    return 0


IMPORT_VAR = "YAMLBOARD_IMPORT"  # set: the board offers to import a folder (board.import_folder)


def _tolerance(text: str) -> float:
    value = float(text)
    if not 0 <= value < float("inf"):
        raise argparse.ArgumentTypeError("a number, 0 or more")
    return value


def _count(text: str) -> int:
    if (value := int(text)) < 0:
        raise argparse.ArgumentTypeError("0 or more")
    return value


def _address(extra: list[str]) -> str | None:
    """The address Streamlit is told to listen on, as its own command line reads it: the last ``--server.address``
    option, else its variable, else none."""
    if not any("address" in a.lower() for a in (*extra, *(k for k in os.environ if k.upper().startswith("STREAMLIT")))):
        return None  # nothing names one, however it is read: Streamlit, 45 MB, is not loaded to say so

    import click
    from streamlit.web import cli as stcli

    top = click.Context(stcli.main, info_name="streamlit", **stcli.main.context_settings)
    # resilient: a mistake in the other options is Streamlit's to tell, when it starts
    run = stcli.main_run.make_context("run", ["app.py", *extra], parent=top, resilient_parsing=True)
    return run.params.get("server_address")


def _in_config_file(option: str) -> bool:
    """Whether a config.toml that Streamlit reads sets ``option``."""
    if not any(os.path.exists(folder / ".streamlit" / "config.toml") for folder in (Path.cwd(), Path.home())):
        return False  # without loading Streamlit, which this process would keep for as long as it waits for the board

    from streamlit import config

    config.get_config_options(force_reparse=True)
    return config.is_manually_set(option)


def _is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return address.lower() == "localhost"


def _loopback_only(env: dict[str, str], extra: list[str]) -> str | None:
    """Listen on this machine only; else why it cannot: an option, a variable or Streamlit's config file says so."""
    from streamlit import config

    address = _address(extra)
    if address is None:
        address = config.get_config_options(force_reparse=True)["server.address"].value or "localhost"
        env["STREAMLIT_SERVER_ADDRESS"] = str(address)
    if _is_loopback(str(address)):
        return None
    return (f"the board would listen on {address or 'every address'}, and whoever reaches it could write the reports and "
            "run SQL. Editing is for this machine only: take out server.address (the --server.address option, "
            "STREAMLIT_SERVER_ADDRESS or Streamlit's config.toml), or set it to localhost")


def _named_address(extra: list[str]) -> str | None:
    """``_address`` for a line to print, read without Streamlit: the board's container always names one, and this process
    would keep Streamlit's 45 MB for as long as it waits. What must not be wrong asks ``_address``."""
    given = None
    for i, arg in enumerate(extra):
        if arg == "--":  # what follows is the app's, for Streamlit too
            break
        name, has_value, value = arg.partition("=")
        if name == "--server.address":
            given = value if has_value else next(iter(extra[i + 1:]), None)
    return given if given is not None else os.environ.get("STREAMLIT_SERVER_ADDRESS") or None


def _in_container() -> bool:
    return any(map(os.path.exists, ("/.dockerenv", "/run/.containerenv"))) or "KUBERNETES_SERVICE_HOST" in os.environ


def _open_to_all(reports: str, extra: list[str]) -> None:
    """Say it when nobody has to sign in and the board does not listen on this machine only."""
    if any(os.path.lexists(Path(reports) / name) for name in ACCESS_FILES):
        return
    address = _named_address(extra)
    if address is None and _in_config_file("server.address"):
        from streamlit import config

        address = config.get_option("server.address")
    host = str(address or "").strip("[]").rstrip(".").lower()
    if _is_loopback(host) or host in ("ip6-localhost", "ip6-loopback"):  # Debian's names of ::1
        return
    # In a container, its own localhost is out of everyone's reach: the published port is what to limit.
    who, only = (("this container's port", "publish the port on it alone, as in docker run -p 127.0.0.1:8501:8501") if _in_container() else
                 ("this machine", "add --server.address localhost"))
    print(f"yamlboard: anyone who can reach {who} can open this board. For this machine only, {only}. "
          "To ask for a sign-in, write access.yml: https://jeanmicheldurand.github.io/yamlboard/docs/concepts/sign-in/", file=sys.stderr)


def _loopback_or_warn(env: dict[str, str], extra: list[str], what: str) -> None:
    """Listen on this machine only, unless told otherwise; then warn: whoever reaches it runs SQL."""
    address = _address(extra)
    if address is None:
        env["STREAMLIT_SERVER_ADDRESS"] = "localhost"
    elif not _is_loopback(address):
        print(f"yamlboard: warning: {what} listens on {address}. Whoever reaches it runs SQL, reads this "
              "machine's files and its environment variables (${VAR}): keep it on localhost.", file=sys.stderr)


def _dev(args: argparse.Namespace, extra: list[str]) -> int:
    """The dev app runs any SQL typed in, opens any file of this machine and reads ``${VAR}`` in a typed URL: it
    listens on this machine only, unless told otherwise."""
    if args.yaml:
        from yamlboard.schema import ReportError, read_report

        try:
            read_report(Path(args.yaml))  # a draft may be wrong: the app says how
        except ReportError as e:
            print(f"yamlboard dev --yaml: {e}: not starting", file=sys.stderr)
            return 2
    env = dict(os.environ)
    env.pop(metrics.VAR, None)  # the board's only
    env.pop(hints.VAR, None)
    _loopback_or_warn(env, extra, "the dev app")
    _clock_and_cache(env, args)
    _chart_engine(env, args)
    env.pop(THEME_VAR, None)  # the board's: the dev app keeps yamlboard's colours
    env.pop(i18n.VAR, None)  # and its English
    if args.url:
        env["YAMLBOARD_DEV_URL"] = args.url
    if args.file:
        env["YAMLBOARD_DEV_FILE"] = str(Path(args.file).expanduser().absolute())
    if args.yaml:
        env["YAMLBOARD_DEV_YAML"] = str(Path(args.yaml).resolve())
    # Where the `datasource` of each of a report's `sources` is: the nearest file above the report, as `run` reads the
    # one of its folder.
    env.pop("YAMLBOARD_DEV_DATASOURCES", None)
    env.pop("YAMLBOARD_DEV_DATASOURCES_GIVEN", None)
    if args.datasources:  # *Save* adds a connection there, wherever the report goes
        env["YAMLBOARD_DEV_DATASOURCES_GIVEN"] = "1"
    above = [folder / DATASOURCES_FILE for folder in Path(args.yaml).resolve().parents] if args.yaml else []
    if found := args.datasources or next((f for f in above if f.is_file()), None):
        env["YAMLBOARD_DEV_DATASOURCES"] = str(Path(found).expanduser().resolve())
    env.setdefault("STREAMLIT_CLIENT_TOOLBAR_MODE", "viewer")  # no Deploy button: it would publish the page, and its connection
    return _streamlit("dev.py", env, extra, args.log_dir, "yamlboard-dev.log")


def _theme_check(args: argparse.Namespace, extra: list[str]) -> int:
    """A page of every component in the theme, on made-up data: it opens no database, and this machine alone reaches it
    unless told otherwise."""
    if not Path(args.reports).is_dir():  # not our own colours, which a mistyped path would show in place of the theme's
        print(f"error  {args.reports} is not a folder: name the one of {THEME_FILES[0]}, and another file with --theme", file=sys.stderr)
        return 1
    env = dict(os.environ)
    if _address(extra) is None:
        env["STREAMLIT_SERVER_ADDRESS"] = "localhost"
    _theme(env, args)
    env.pop(i18n.VAR, None)  # the board's: this page is in English
    if THEME_VAR not in env:
        print(f"yamlboard: no {THEME_FILES[0]} in {args.reports}: these are yamlboard's own colours", file=sys.stderr)
    env[chart_engine.VAR] = chart_engine.VEGA  # the page draws Plotly's beside
    env.setdefault("STREAMLIT_CLIENT_TOOLBAR_MODE", "viewer")
    return _streamlit("theme_check.py", env, extra, logs.STDOUT, "")


def _default_gallery() -> str | None:
    """``examples/gallery`` of the folder yamlboard runs in (the repository's, when it builds the site), if any."""
    return "examples/gallery" if (Path("examples/gallery") / "index.json").is_file() else None


def _lite(args: argparse.Namespace) -> int:
    from yamlboard.lite.build import build

    index = build(args.out, args.url, args.gallery, args.charts or chart_engine.VEGA)
    print(f"wrote {index}; serve its directory (python -m http.server -d {args.out}) or publish it on GitHub Pages")
    return 0


def _export(args: argparse.Namespace) -> int:
    from yamlboard import export_cmd

    if args.log_dir:
        os.environ["YAMLBOARD_LOG_DIR"] = args.log_dir
    if args.max_rows is not None:
        os.environ[MAX_ROWS_VAR] = str(args.max_rows)
    try:
        return export_cmd.main(args)
    except logs.LogDirError as e:
        print(f"yamlboard export: {e}", file=sys.stderr)
        return export_cmd.USAGE


def _fetch(args: argparse.Namespace) -> int:
    from getpass import getpass

    from yamlboard import fetch as f

    if bool(args.hosts) == args.local:
        print("yamlboard fetch: give the hosts to pull from, or --local for a folder of this machine", file=sys.stderr)
        return 2
    if not (args.start or args.last or args.all):
        print("yamlboard fetch: give a window (--from, --last), or --all to read every file", file=sys.stderr)
        return 2
    if args.follow and args.end:
        print("yamlboard fetch: --follow reads up to now: no --to with it", file=sys.stderr)
        return 2
    try:
        window = f.Window(args.start, args.end, f.duration(args.last) if args.last else None)
        max_bytes = f.size(args.max_bytes) if args.max_bytes else None
        timeout = f.duration(args.timeout) if args.timeout else None
        interval = f.duration(args.follow) if args.follow else None
        ttl = timedelta(seconds=f.duration(args.ttl))
    except ValueError as e:
        print(f"yamlboard fetch: {e}", file=sys.stderr)
        return 2
    source = f.Source(args.path, args.pattern, args.grep, args.time_format)
    runners: dict[str, f.Runner] = {}
    try:
        if args.local:
            runners["local"] = f.LocalRunner()
        else:
            folders = [cases.check_host_dir(h) for h in args.hosts]
            twice = sorted({d for d in folders if folders.count(d) > 1})
            if twice:  # a case keeps one folder, and one resume state, per host name
                print(f"yamlboard fetch: one host name, several hosts ({', '.join(twice)}): one case per host",
                      file=sys.stderr)
                return 2
            password = getpass("SSH password: ") if args.password else None  # typed in, never stored or on a command line
            for h in args.hosts:
                runners[h] = f.SSHRunner(f.SSHTarget(h, args.user, args.port, args.key, password, args.known_hosts,
                                                     args.python))
        if args.dry_run:
            for host, runner in runners.items():
                f.print_plan(print, host, f.plan(runner, source, window))
            return 0
        stamp = datetime.now()  # noqa: DTZ005 — a name read by the person who pulled it: their clock
        name = args.case or f"{stamp:%Y%m%d-%H%M}-{cases.check_host_dir(next(iter(runners)))}"
        case_dir = cases.create(name, ttl, {
            "source": {"path": args.path, "pattern": args.pattern, "grep": args.grep, "time_format": args.time_format},
            "window": {"from": args.start, "to": args.end, "last": args.last},
            "limits": {"max_bytes": max_bytes, "timeout": timeout, "follow": interval}})
        print(f"case {case_dir} (expires in {ttl.total_seconds() / 3600:g} h)")
        failed = False
        for host, runner in runners.items():
            left = None if max_bytes is None else max_bytes - f.total_bytes(cases.load(case_dir))
            if left is not None and left <= 0:
                print(f"{f.human(max_bytes)} received in all: {host} and the hosts after it not pulled")
                break
            r = f.pull(case_dir, host, runner, source, window, left, timeout)
            f.report(print, host, r)
            failed |= r.error is not None
        print(f"open it: yamlboard dev --file '{case_dir}/*/*.log.gz'")
        if interval:
            print(f"following every {args.follow}: Ctrl+C to stop")
            f.follow(case_dir, runners, source, interval, max_bytes, timeout)
        return 1 if failed else 0
    except (f.FetchError, cases.CaseError) as e:
        print(f"yamlboard fetch: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return 130
    finally:
        for runner in runners.values():
            runner.close()


def _cases(args: argparse.Namespace) -> int:
    if args.delete:
        d = cases.root() / cases.check_name(args.delete)
        if not (d / cases.MANIFEST).exists():
            print(f"yamlboard cases: no case {args.delete!r} in {cases.root()}", file=sys.stderr)
            return 1
        shutil.rmtree(d)
        print(f"deleted {d}")
        return 0
    found = cases.cases()
    if not found:
        print(f"no case in {cases.root()}")
    for d, m in found:
        if m is None:
            print(f"{d.name:<32} (no manifest: not a case, left alone)")
            continue
        left = cases.expires_at(m) - cases.now()
        hosts = ", ".join(m.get("hosts", {})) or "-"
        print(f"{d.name:<32} {cases.size(d) / 2**20:>9.1f} MB  expires in {left.total_seconds() / 3600:4.1f} h  {hosts}")
    return 0


LOG_COLUMNS = ("time", "reader", "tid", "report", "view", "dashboard", "outcome", "rows", "seconds", "run_id")


def _since(text: str) -> datetime:
    """``2h``, ``7d`` back from now, or a day or a time (``2026-12-01``, ``2026-12-01 14:00``): in UTC, unless it
    carries an offset (``+02:00``, ``Z``). Returned in UTC."""
    from yamlboard.fetch import duration

    text = text.strip()
    if text[-1:].lower() in ("s", "m", "h", "d"):  # a bare number is not taken as seconds: 20261201 is a day
        try:
            return datetime.now(timezone.utc) - timedelta(seconds=duration(text))
        except ValueError:
            pass
    m = _SINCE.fullmatch(text)
    try:
        if m is None:
            raise ValueError(text)
        zone = timezone.utc
        if m["zone"] and m["zone"] != "Z":
            sign = -1 if m["zone"][0] == "-" else 1
            zone = timezone(sign * timedelta(hours=int(m["zh"]), minutes=int(m["zm"] or 0)))
        at = datetime(int(m["y"]), int(m["mo"]), int(m["d"]), int(m["h"] or 0), int(m["mi"] or 0), int(m["s"] or 0),
                      int((m["f"] or "0")[:6].ljust(6, "0")), tzinfo=zone)  # no zone: UTC
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a duration or a time: {text!r} (write 2h, 7d, 2026-12-01 or "
                                         "2026-12-01 14:00)") from None
    return at.astimezone(timezone.utc)


# ISO 8601 parsed here, not by datetime.fromisoformat: Python 3.10's refuses 20261201, a Z and a fraction of other
# than 3 or 6 digits, which 3.11 reads. Extended or basic form, T or a space, a zone only after a time.
# An hour needs no minutes; a fraction past 6 digits is cut to microseconds.
_SINCE = re.compile(r"(?P<y>\d{4})(-?)(?P<mo>\d{2})\2(?P<d>\d{2})"
                    r"(?:[T ](?P<h>\d{2})(?:(:?)(?P<mi>\d{2})(?:\6(?P<s>\d{2})(?:[.,](?P<f>\d+))?)?)?"
                    r"(?P<zone>Z|[+-](?P<zh>\d{2})(?::?(?P<zm>\d{2}))?)?)?")


def _log(args: argparse.Namespace) -> int:
    """Who ran what, when: the runs of the board's log, oldest first, filtered by start, reader and report."""
    if logs.to_stdout(args.log_dir):  # written to standard output by the board, read from standard input here
        if sys.stdin is None or sys.stdin.isatty():
            print("yamlboard log: the log directory is '-', standard input: pipe a log in (docker logs, kubectl logs), or "
                  "name a directory with --log-dir", file=sys.stderr)
            return 1
        if hasattr(sys.stdin, "reconfigure"):  # as the files are read, whatever another program wrote in between
            sys.stdin.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        runs = logs.read_stream(sys.stdin)
        if not runs:
            print("yamlboard log: no run in what standard input gave. Each line must be as the board wrote it: no "
                  "--prefix, no --timestamps", file=sys.stderr)
    else:
        d = logs.log_dir(args.log_dir)
        files = logs.log_files(d, args.file)
        if not files:
            print(f"yamlboard log: no {args.file} in {d}", file=sys.stderr)
            return 1
        runs = logs.read(files)
    reader = args.reader.strip().lower() if args.reader else None
    rows = [
        r for r in runs
        if (args.since is None or r.time >= args.since)
        and (reader is None or reader in (r.fields.get("email", ""), r.fields.get("sub", "").lower()))
        and (args.report is None or r.fields.get("report") == args.report)
    ]
    table = [[r.time.isoformat(timespec="seconds"), r.reader, r.fields.get("tid", ""),
              r.fields.get("report", ""), r.fields.get("view", ""), r.fields.get("dashboard", ""), r.outcome,
              "" if r.rows is None else str(r.rows), "" if r.seconds is None else f"{r.seconds:.3f}", r.run_id]
             for r in rows]
    if args.format == "csv":
        from yamlboard import export

        out = csv.writer(sys.stdout, lineterminator="\n")
        out.writerow(LOG_COLUMNS)
        out.writerows([[export.csv_text(v) for v in line] for line in table])
        return 0
    widths = [max([len(c)] + [len(t[i]) for t in table]) for i, c in enumerate(LOG_COLUMNS)]
    for line in [list(LOG_COLUMNS), *table]:
        print("  ".join(v.ljust(w) for v, w in zip(line, widths, strict=True)).rstrip())
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == [STREAMLIT] and (os.environ.pop(SERVES, None) or FROZEN):  # yamlboard calling itself (_streamlit)
        return _serve_metrics() or _serve_hints() or _prepare_pages() or _run_streamlit(argv[1:])
    with i18n.spoken(i18n.ENGLISH):  # what a command prints; the emails of `send` and `alert` have theirs (i18n.mailed)
        try:
            return _main(argv)
        except RegionError as e:
            print(f"error  {e}", file=sys.stderr)
            return 1


def _main(argv: list[str]) -> int:
    if FROZEN and not argv:  # double-clicked: the board, empty, in the browser; a folder is imported from it
        argv = ["run"]
    parser = _Parser(prog="yamlboard", description="Serve SQL reports written in YAML. `yamlboard COMMAND --help` tells the options of a command.")
    parser.add_argument("--version", action="version", version=f"yamlboard {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="write a ready project: a report on sample data, datasources, sign-in example, "
                       "CI and Docker files")
    p.add_argument("folder", nargs="?", default=".", help="where to write it (default: here); no file is overwritten")
    p.add_argument("--for", dest="tools", action="append", default=[], choices=list(assistant.TOOLS), metavar="TOOL",
                   help=f"also write the instructions of an AI assistant, as `yamlboard assistant` does: {', '.join(assistant.TOOLS)}; "
                   "repeat it")

    p = sub.add_parser("assistant", help="write the instructions that teach an AI assistant to install yamlboard, write reports "
                       "and dashboards, and move them from another tool")
    p.add_argument("folder", nargs="?", default=".", help="the project's folder, where the assistant is started (default: here)")
    p.add_argument("--for", dest="tools", action="append", required=True, choices=list(assistant.TOOLS), metavar="TOOL",
                   help=f"the assistant: {', '.join(assistant.TOOLS)}; repeat it. A file you changed is kept")

    p = sub.add_parser("validate", help="load every report of a directory and report errors")
    p.add_argument("reports", help="directory of report YAML files")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("--format", choices=["text", "github", "json"], default="text",
                   help="github: also each error as a GitHub Actions annotation on its file (the yamlboard action); json: one JSON "
                   "document instead, with the file, the line, the key and what it takes")
    p.add_argument("--channels", help="channels file of the alerts (default: <reports>/channels.yml)")
    p.add_argument("--theme", metavar="FILE", help="the board's theme file (default: <reports>/theme.yml, if any)")
    p.add_argument("--strict", action="store_true", help="also refuse the report keys yamlboard does not know, which it "
                   "otherwise ignores, and the dashboards whose charts would leave something out")

    p = sub.add_parser("deploy", help="check a reports folder as it is in the last commit, then copy it whole where a board reads "
                       "it: exit 1 if it was not deployed, 3 if what is deployed is newer or of another branch")
    p.add_argument("reports", help="directory of report YAML files, in a Git repository with its whole history")
    p.add_argument("to", help="where to: s3://BUCKET/NAME, azure://ACCOUNT/CONTAINER/NAME, gs://BUCKET/NAME, or a database's "
                   "SQLAlchemy address, with ${VAR} for its password")
    p.add_argument("--replace", action="store_true", help="deploy over a newer commit, to go back, or over a copy that cannot be read")
    p.add_argument("--no-sign-in", action="store_true", help="the folder has no access.yml: whoever reaches the board sees every report")
    p.add_argument("--dry-run", action="store_true", help="check and compare, and write nothing")
    p.add_argument("--datasources", help="datasources file to check the reports with (default: <reports>/datasources.yml). It is not "
                   "copied: give it to the board too")
    p.add_argument("--strict", action="store_true", help="as for validate")
    p.add_argument("--format", choices=["text", "github"], default="text",
                   help="github: also each error as a GitHub Actions annotation on its file (the yamlboard action)")

    p = sub.add_parser("alert", help="check the reports' alerts and tell their channels what started or ended; exit "
                       "1 if a check failed, 3 if a delivery failed, 4 if both")
    p.add_argument("reports", help="directory of report YAML files")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("--channels", help="channels file (default: <reports>/channels.yml)")
    p.add_argument("--state", metavar="FILE", help="what each channel was last told (default: alerts-state.json "
                   "here); keep it between runs")
    p.add_argument("--select", action="append", default=[], metavar="REPORT_ID",
                   help="only this report's alerts; repeat it")
    p.add_argument("--store", metavar="URL", help="the board's storage, to check the alerts that people set on the board too "
                   "(default: $YAMLBOARD_STORE; needs `people` in the channels file)")
    p.add_argument("--audit", metavar="FILE", help="record who is sent which report by the alerts of the storage, as JSON lines "
                   "added to FILE (- for standard output); default: $YAMLBOARD_AUDIT, else no record. None of them is sent "
                   "that it cannot record")
    p.add_argument("--dry-run", action="store_true",
                   help="run the checks and show what would be sent: send nothing, keep the state as it is")
    p.add_argument("--send-people-to", metavar="ADDRESS",
                   help="a test: check only the alerts with `send_to`, send every person's message to this address, and "
                   "keep the state as it is")

    p = sub.add_parser("check", help="run every report of a directory on its database: its SQL with no rows, then "
                       "its default view; exit 1 if any fails (a CI check on a staging database)")
    p.add_argument("reports", help="directory of report YAML files")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("-p", "--param", action="append", default=[], metavar="[REPORT_ID:]NAME=VALUE",
                   help="a parameter value for every report that declares NAME, or for REPORT_ID only (wins); "
                        "repeat it. A parameter given neither keeps its default")
    p.add_argument("--probe-only", action="store_true",
                   help="only the SQL with no rows: skip the default view's aggregate")
    p.add_argument("--format", choices=["text", "github", "json"], default="text",
                   help="github: also each error as a GitHub Actions annotation on its file (the yamlboard action); json: one JSON "
                   "document instead, with the file, the line, the key and what it takes")

    p = sub.add_parser("changes", help="say in Markdown what a branch changes in the reports: who may read them, what they read, "
                       "their fields and their SQL. Reads Git only, no database")
    p.add_argument("reports", help="directory of report YAML files, in a Git repository")
    p.add_argument("--from", dest="since", required=True, metavar="REF", help="the branch to compare with, such as origin/main: from where "
                   "this one left it. What is not committed is not read")
    p.add_argument("--post", action="store_true", help="in a CI job of GitHub or GitLab: also put the text in one comment of the pull or merge "
                   "request, with $YAMLBOARD_COMMENT_TOKEN, or $GITHUB_TOKEN on GitHub. One that cannot be posted is a warning")

    p = sub.add_parser("test", help="run the data tests of the reports (their `tests:` lists) on their databases: one "
                       "line per test, PASS or FAIL with the failing rows; exit 1 if any fails")
    p.add_argument("reports", help="directory of report YAML files")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("--select", action="append", default=[], metavar="REPORT_ID",
                   help="only this report's tests; repeat it")
    p.add_argument("-p", "--param", action="append", default=[], metavar="[REPORT_ID:]NAME=VALUE",
                   help="a parameter value for every report that declares NAME, or for REPORT_ID only (wins); "
                        "repeat it. A parameter given neither keeps its default")
    p.add_argument("--format", choices=["text", "github", "json"], default="text",
                   help="github: also each failure as a GitHub Actions annotation on its file (the yamlboard action); json: one JSON "
                   "document instead, with the file, the line and the test")

    p = sub.add_parser("mcp", help="serve a folder's reports to the AI assistant of whoever writes them (MCP, over standard input and "
                       "output): list them, read the keys of a file, check a draft. It returns no rows, and uses no database without --database")
    p.add_argument("reports", help="directory of report YAML files")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("--database", action="store_true", help="let it run a saved report on its database, as `yamlboard check` does: it then "
                   "learns whether any query it writes runs. Give it a read-only account (default: no database is asked)")

    p = sub.add_parser("dbt", help="draft a report file per model of a dbt manifest.json (dbt is not needed)")
    p.add_argument("manifest", help="the manifest.json dbt writes in target/")
    p.add_argument("out", help="directory to write the report files into; none is overwritten")
    p.add_argument("--datasource", default="default", help="the datasources.yml name the reports read (default: default)")
    p.add_argument("--select", action="append", default=[], metavar="MODEL", help="only this model; repeat it")

    p = sub.add_parser("import", help="draft report files from Metabase's or Redash's saved SQL questions")
    p.add_argument("source", choices=("metabase", "redash"))
    p.add_argument("files", nargs="+", help="JSON files of the tool's API, or Metabase's serialization folder")
    p.add_argument("--out", default=".", help="the reports folder to write into (default: here); none is "
                                              "overwritten")
    p.add_argument("--datasource", default="default", help="the datasources.yml name the reports read")
    p.add_argument("--database", action="append", default=[], metavar="ID=NAME",
                   help="the datasource of the queries of one of the tool's databases; repeat it")
    p.add_argument("--run", action="store_true",
                   help="run each query on its database, to type its columns (datasources.yml of --out)")

    p = sub.add_parser("sql", help="print the SQL of a report's default view")
    p.add_argument("report", help="report YAML file")
    p.add_argument("-p", "--param", action="append", default=[], metavar="NAME=VALUE")
    p.add_argument("--dialect", choices=DIALECT_NAMES, default="duckdb")
    p.add_argument("-r", "--reader", action="append", default=[], metavar="NAME=V1,V2",
                   help="a signed-in reader's value, for a report binding :reader_NAME (NAME= for none)")

    p = sub.add_parser("schema", help="print the JSON Schema of a report file, for an editor (completion, errors)")
    p.add_argument("-o", "--out", help="write it to this file instead of printing it")

    p = sub.add_parser("export", help="run a report's view with no browser and write a CSV, Excel or HTML file "
                       "(exit codes in yamlboard.export_cmd)")
    p.add_argument("report", nargs="?", help="a report id of the reports folder, or a report file in it")
    p.add_argument("--dashboard", metavar="NAME", help="a dashboard of the folder's dashboards/ in place of a report, by its "
                   "name or its file; with --format html")
    p.add_argument("--reports", required=True, metavar="DIR", help="directory of report YAML files, with its "
                   "datasources.yml and access.yml")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("--view", default="aggregate", metavar="NAME", help="aggregate (default: the report's opening "
                   "view) or detail (its rows, --max-rows at most)")
    p.add_argument("--max-rows", type=_rows, metavar="N", help=ROWS_HELP)
    p.add_argument("-p", "--param", action="append", default=[], metavar="NAME=VALUE")
    p.add_argument("--format", required=True, choices=["csv", "xlsx", "html"],
                   help="html: one file with the chart and its numbers, that opens offline and prints")
    p.add_argument("-o", "--output", required=True, metavar="PATH")
    p.add_argument("--rights", action="append", default=[], metavar="NAME[,NAME]",
                   help="export as a holder of these access.yml rights, needed for a report that names rights; the command line is the only proof asked, whoever can run it can name any right")
    p.add_argument("--log-dir", help=LOG_HELP)
    p.add_argument("--audit", metavar="FILE", help=AUDIT_HELP)

    p = sub.add_parser("compare", help="compare a report with the one it replaces: the old tool's CSV or Excel export, a SQL "
                       "query or another report (exit 0: the same, 1: different, 2: not compared, 3: not proved)")
    p.add_argument("report", help="a report id of the reports folder, or a report file in it")
    p.add_argument("old", metavar="OLD", help="what it replaces: a .csv, .tsv or .xlsx file; a .sql file, run on the report's "
                   "datasource with its parameters; or a .yml report file of the same folder")
    p.add_argument("--reports", required=True, metavar="DIR", help="directory of report YAML files, with its datasources.yml and access.yml")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("-p", "--param", action="append", default=[], metavar="NAME=VALUE")
    p.add_argument("--rights", action="append", default=[], metavar="NAME[,NAME]", help="as in export")
    g = p.add_argument_group("what the report shows")
    g.add_argument("--view", default="aggregate", choices=["aggregate", "detail"],
                   help="aggregate (default: the report's opening view) or detail (its rows, 200,000 at most)")
    g.add_argument("--by", action="append", default=[], metavar="FIELD[:GRAIN]", help="group by this field in place of the opening "
                   "view's, as order_date:month; repeat it. none: no group")
    g.add_argument("--measure", action="append", default=[], metavar="FIELD:AGG", help="this measure in place of the opening view's, "
                   "as amount:sum, or count; repeat it")
    g.add_argument("--filter", action="append", default=[], metavar="FIELD=VALUE", help="only the rows with this value, as a reader "
                   "would filter them; repeat it for several values or fields")
    g = p.add_argument_group("what is compared")
    g.add_argument("--key", action="append", default=[], metavar="COLUMN", help="a column that names a row; repeat it (default: the "
                   "groups; in detail, whole rows are paired)")
    g.add_argument("--column", action="append", default=[], metavar="OLD=NEW", help="the old column OLD is the report's NEW")
    g.add_argument("--ignore", action="append", default=[], metavar="COLUMN", help="leave out a column of either side")
    g.add_argument("--tolerance", type=_tolerance, default=0.0, metavar="N", help="numbers this far apart are the same: 0.005 for "
                   "figures the old tool rounds to two decimals")
    g.add_argument("--old-complete", action="store_true", help="the old side is whole, though its number of rows "
                   "looks like a limit, or the limit of its SQL is meant")
    g.add_argument("--report-complete", action="store_true", help="the row limit of the report's SQL is meant: a top 10, say")
    g = p.add_argument_group("how the old file is written")
    g.add_argument("--decimal", choices=[".", ","], help="its decimal mark (default: found from its numbers, or asked)")
    g.add_argument("--date-format", metavar="FORMAT", help="its dates, as Python writes them: '%%d/%%m/%%Y' (default: ISO, 2026-03-31)")
    g.add_argument("--timezone", metavar="ZONE", help="the zone of the old file's times that name none, as Europe/Paris (default: UTC). The report's are the board's (board.yml)")
    g.add_argument("--empty", action="append", default=[], metavar="TEXT", help="this text means no value, as N/A; repeat it")
    g.add_argument("--sheet", metavar="NAME", help="the sheet of an Excel file (default: the first)")
    p.add_argument("--show", type=_count, default=20, metavar="N", help="how many differences to list (default 20). 0: print no value "
                   "of either side, for a CI log")
    p.add_argument("--audit", metavar="FILE", help=AUDIT_HELP)

    p = sub.add_parser("run", help="open the reports in the Streamlit app (extra args go to streamlit)")
    p.add_argument("reports", nargs="?", help="directory of report YAML files, or the address of a copy that `yamlboard deploy` "
                   "made (none: start empty and import a folder from the sidebar)")
    p.add_argument("--copy-outage", type=_seconds, metavar="SECONDS", help="on a deployed copy: how long the board goes on with the "
                   f"version it has when the storage does not answer (default: ${deployed.OUTAGE_VAR}, else {deployed.OUTAGE}; 0: not at "
                   "all). A right taken away meanwhile does not count until then")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("--log-dir", help=LOG_HELP)
    p.add_argument("--audit", metavar="FILE", help=AUDIT_HELP)
    p.add_argument("--cache-ttl", type=_seconds, metavar="SECONDS",
                   help="how long a query result is reused (default 600; 0: never)")
    p.add_argument("--max-rows", type=_rows, metavar="N", help=ROWS_HELP)
    p.add_argument("--today", type=_day, metavar="DAY",
                   help="set the clock to DAY (YYYY-MM-DD): every period ends on it, for data that stops then (an export)")
    p.add_argument("--charts", choices=chart_engine.ENGINES, help="the engine that draws the charts (default: "
                   "$YAMLBOARD_CHARTS, else vega)")
    p.add_argument("--theme", metavar="FILE", help="the logo and the colours of the pages and the charts (default: "
                   "$YAMLBOARD_THEME, else <reports>/theme.yml, if any)")
    p.add_argument("--language", choices=i18n.CHOICES, help="the board's own words: en, fr, or auto, the language of the "
                   "reader's browser, else English (default: $YAMLBOARD_LANGUAGE, else en). The reports are shown as they are written")
    store_cmd.add_options(p)
    p.add_argument("--metrics", metavar="[HOST:]PORT", help="serve Prometheus metrics on this port, apart from the "
                   "board's and without sign-in: on this machine only, unless HOST says otherwise (0.0.0.0: every "
                   f"address). Default: ${metrics.VAR}, else none")
    p.add_argument("--hints", metavar="[HOST:]PORT", help="let the job that publishes data ask for a look at its version now "
                   f"(POST {hints.PATH}), on this port, apart from the board's: on this machine only, unless HOST says otherwise. Needs a "
                   f"token in ${hints.TOKEN_VAR}. Default: ${hints.VAR}, else none")
    p.add_argument("--edit", action="store_true", help="edit the reports and dashboards from their pages. Whoever "
                   "opens the board then writes these files and runs SQL: it listens on this machine only")
    p.add_argument("--propose", metavar="URL", help="let people change a report and send it for review: the address of the GitHub or "
                   "GitLab repository that holds DIR, where the board opens a pull or merge request with the token of "
                   "$YAMLBOARD_PROPOSE_TOKEN. With access.yml, for editors and admins; without, on this machine only")
    p.add_argument("--propose-branch", metavar="BRANCH", help="the branch to ask to change (default: the repository's own)")
    p.add_argument("--propose-folder", metavar="FOLDER", help="where the reports are in the repository (default: its top)")
    p.add_argument("--propose-service", choices=("github", "gitlab"), help="what a server of your own runs")
    p.add_argument("--history", action="store_true", help="show readers who changed each report, when and why, from the "
                   "folder's Git history: the names and the messages of its commits. With --edit it is always shown")

    p = sub.add_parser("dev", help="open the dev app: browse a database or a file, test a query, draft a report YAML")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--url", help="connection: SQLAlchemy URL, JDBC URL or DuckDB file (default: in-memory DuckDB)")
    source.add_argument("--file", help="a CSV, JSON, Parquet or log file to open instead (a glob reads several)")
    p.add_argument("--yaml", help="report YAML file to open on the Report page")
    p.add_argument("--datasources", metavar="FILE", help="the datasources.yml a report with `sources` names its "
                   "connections in (default: the nearest one above --yaml)")
    p.add_argument("--log-dir", help=LOG_HELP)
    p.add_argument("--cache-ttl", type=_seconds, metavar="SECONDS",
                   help="how long a query result is reused (default: 600 for reports, 60 for a file; 0: never)")
    p.add_argument("--max-rows", type=_rows, metavar="N", help=ROWS_HELP)
    p.add_argument("--today", type=_day, metavar="DAY",
                   help="set the clock to DAY (YYYY-MM-DD): every period ends on it, for data that stops then (an export)")
    p.add_argument("--charts", choices=chart_engine.ENGINES, help="the engine that draws the charts (default: "
                   "$YAMLBOARD_CHARTS, else vega)")

    p = sub.add_parser("theme", help="open a page of every component and chart in a folder's theme, with its contrasts, on "
                       "made-up data (extra args go to streamlit)")
    p.add_argument("reports", metavar="folder", help="the folder of the theme.yml")
    p.add_argument("--theme", metavar="FILE", help="another theme file (default: $YAMLBOARD_THEME, else the folder's)")

    p = sub.add_parser("lite", help="write yamlboard lite, the dev app's file side as a static site run in the browser")
    p.add_argument("out", help="directory to write the site into (its app/ is replaced)")
    p.add_argument("--url", help="where the site is published (https://host/path/): adds a canonical link, sitemap.xml "
                                 "and llms.txt for search engines and AI assistants")
    p.add_argument("--gallery", metavar="DIR", default=_default_gallery(),
                   help="the example packs to offer on the start page (default: examples/gallery, when it exists "
                        "here; none: --gallery '')")
    p.add_argument("--charts", choices=chart_engine.ENGINES, help="the engine that draws the charts (default: "
                   "vega)")

    p = sub.add_parser("fetch", help="pull a time window of a rotated log set from VMs over SSH into a case (24 h max)")
    p.add_argument("hosts", nargs="*", metavar="HOST", help="[user@]host[:port], or an alias of ~/.ssh/config")
    p.add_argument("--local", action="store_true", help="a folder of this machine instead of hosts")
    p.add_argument("--path", required=True, help="the log folder on the VM")
    p.add_argument("--pattern", default="*", help="file name pattern, e.g. 'app.log*' (default: every file)")
    p.add_argument("--from", dest="start", metavar="TIME", help="window start: 2026-10-08 14:00, +02:00 or Z for an "
                   "offset (none: the VM's local time)")
    p.add_argument("--to", dest="end", metavar="TIME", help="window end (default: now)")
    p.add_argument("--last", metavar="DURATION", help="the window is the last 2h, 30m, 1d (on the VM's clock)")
    p.add_argument("--all", action="store_true", help="no window: every file matching the pattern")
    p.add_argument("--grep", metavar="REGEX", help="keep only the entries whose first line matches")
    p.add_argument("--time-format", metavar="STRPTIME", help="the timestamp's format when it is not recognised")
    p.add_argument("--case", metavar="NAME", help="case name (default: date-time and first host)")
    p.add_argument("--ttl", default="24h", help="how long the case is kept, 24h at most (default)")
    p.add_argument("--max-bytes", metavar="SIZE", help="stop once this much has been received in all, e.g. 2GB")
    p.add_argument("--timeout", metavar="DURATION", help="stop a pull that takes longer, e.g. 30m")
    p.add_argument("--follow", metavar="INTERVAL", help="then pull what is added every INTERVAL (e.g. 60s) until "
                   "Ctrl+C or the case expires")
    p.add_argument("--dry-run", action="store_true", help="list the files a pull would read, and pull nothing")
    p.add_argument("--user", help="SSH user (default: from the host, ~/.ssh/config, or yours)")
    p.add_argument("--port", type=int, help="SSH port (default: from the host, ~/.ssh/config, or 22)")
    p.add_argument("--key", help="private key file (default: the agent and ~/.ssh's keys)")
    p.add_argument("--password", action="store_true", help="log in with a password, typed in at the prompt")
    p.add_argument("--known-hosts", help="known_hosts file (default: ~/.ssh/known_hosts); unknown hosts are refused")
    p.add_argument("--python", default="python3", help="the VM's Python (default: python3)")

    p = sub.add_parser("cases", help="list the cases fetch made; expired ones are deleted by every command")
    p.add_argument("--delete", metavar="NAME", help="delete a case now")

    p = sub.add_parser("log", help="who ran what, when: the runs of the board's log (reader, report, view, rows)")
    p.add_argument("--log-dir", help="the log directory (default: $YAMLBOARD_LOG_DIR, else logs/ here); '-' "
                   "reads standard input")
    p.add_argument("--file", default="yamlboard.log",
                   help="the log file, read with its rotated copies (default: yamlboard.log, the board's; "
                        "yamlboard-dev.log is the dev app's)")
    p.add_argument("--since", type=_since, metavar="WHEN",
                   help="runs started since: 2h, 7d, 2026-12-01, 2026-12-01 14:00 (UTC unless an offset is given)")
    p.add_argument("--reader", help="a reader's email or subject id (sub), case ignored")
    p.add_argument("--report", help="a report's id")
    p.add_argument("--format", choices=["table", "csv"], default="table", help="output format (default: table)")
    store_cmd.add_parser(sub)

    p = sub.add_parser("send", help="send the dashboards people asked for on the board, by email, each with the rights of "
                       "who receives it, or their link to Slack and Teams; exit 1 if a query failed, 3 if someone was not written to, 4 if both")
    p.add_argument("reports", help="directory of report YAML files, with its access.yml")
    p.add_argument("--store", metavar="URL", help="the board's storage (default: $YAMLBOARD_STORE)")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("--channels", help="channels file (default: <reports>/channels.yml)")
    p.add_argument("--log-dir", help="directory of the run log, yamlboard-send.log (default: $YAMLBOARD_LOG_DIR, else logs/ here); "
                   "'-': standard output")
    p.add_argument("--audit", metavar="FILE", help="record who is sent which report, as JSON lines added to FILE (- for standard "
                   "output); default: $YAMLBOARD_AUDIT, else no record. Nothing is sent that it cannot record")
    p.add_argument("--dry-run", action="store_true", help="run the queries of what is due and show what would be sent: send "
                   "nothing, note nothing")
    p.add_argument("--send-people-to", metavar="ADDRESS", help="a test: send every message, due or not, to this address, "
                   "and note nothing")

    args, extra = parser.parse_known_args(argv)
    for name in cases.purge():
        print(f"yamlboard: deleted the expired case {name}", file=sys.stderr)
    if hasattr(args, "max_rows") and (code := _most_rows(args)):
        return code
    if args.command == "run":
        _option_value_back(argv, args, extra)
    if why := _wrong_address(args):
        Output(args.command, getattr(args, "format", "")).close([(None, why)], [])
        return 2
    if args.command == "run":
        return _run(args, extra)
    if args.command == "dev":
        return _dev(args, extra)
    if args.command == "theme":
        return _theme_check(args, extra)
    if extra:
        # an address with a space in its password, without quotes: the end of the password is one of them
        parser.error("unrecognized arguments" + (": quote an address that has a space" if any("://" in a for a in argv) else f": {' '.join(extra)}"))
    if args.command in ("validate", "check", "test"):
        args.out = Output(args.command, args.format)
        if Path(args.reports).is_file():
            args.out.warn(f"{args.reports} is a file, not a folder of reports: nothing was checked. Give its folder")
    if args.command == "changes":
        return _changes(args)
    if args.command == "init":
        from yamlboard import init_cmd

        return init_cmd.init(args.folder, args.tools)
    if args.command == "assistant":
        return assistant.main(args.folder, args.tools)
    if args.command == "lite":
        return _lite(args)
    if args.command == "deploy":
        from yamlboard import deploy

        return deploy.main(args)
    if args.command == "alert":
        with _copied(args) as failed:
            return failed or _alert(args)
    if args.command == "test":
        try:
            params = check_params(args.param)
        except ValueError as e:
            parser.error(str(e))
        with _told_once():
            return _test(args, params)
    if args.command == "schema":
        return _schema(args)
    if args.command == "mcp":
        return _mcp(args)
    if args.command == "dbt":
        return _dbt(args)
    if args.command == "import":
        from yamlboard import import_cmd

        return import_cmd.command(args)
    if args.command == "export":
        with _copied(args) as failed:
            return failed or _export(args)
    if args.command == "compare":
        from yamlboard import compare_cmd

        return compare_cmd.main(args)
    if args.command == "fetch":
        return _fetch(args)
    if args.command == "cases":
        return _cases(args)
    if args.command == "log":
        return _log(args)
    if args.command == "send":
        from yamlboard import send_cmd

        with _copied(args) as failed:
            return failed or send_cmd.main(args)
    if args.command == "store":
        return store_cmd.main(args)
    if args.command == "check":
        try:
            params = check_params(args.param)
        except ValueError as e:
            parser.error(str(e))
        with _told_once():
            return _check(args, params)
    return _validate(args) if args.command == "validate" else _sql(args)


if __name__ == "__main__":
    sys.exit(main())
