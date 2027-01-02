"""Datasources, and running statements on them."""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
import time
import uuid
import weakref
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from typing import Any, NamedTuple, TypeVar
from urllib.parse import quote, quote_plus, unquote, unquote_plus

import pandas as pd
import yaml
from pydantic import ValidationError
from sqlalchemy import Connection, Engine, TextClause, create_engine, event, make_url, text
from sqlalchemy.exc import ArgumentError, InterfaceError, NoSuchModuleError, OperationalError, SQLAlchemyError
from sqlalchemy.pool import NullPool, QueuePool

from yamlboard import logs, metrics, refs, running, snippets, times, xlsx, yaml_text
from yamlboard.dialects import DIALECTS, Dialect, TimescaleDB, as_offered, for_name
from yamlboard.i18n import tr
from yamlboard.names import DRIVER_ALIASES, DRIVERS
from yamlboard.query import (
    READER_BIND,
    SEARCH_BIND,
    EveryRow,
    Joined,
    Place,
    SourceQuery,
    Statement,
    ZonedColumn,
    probe,
    resolve_columns,
)
from yamlboard.rest import LEFT_OUT, ApiSource, SetupError, held, hide
from yamlboard.said import Said, found_in, hushed, reasons, under
from yamlboard.schema import (
    _BIND,
    _LITERALS,
    CACHE_TTL,
    DATASOURCES_FILE,
    MAX_CACHE,
    NO_VERSION,
    QUANTILES,
    READER_PREFIX,
    FieldType,
    Report,
    ReportError,
    SourceDef,
    VersionDef,
    cache_seconds,
    load_reports,
    shared_sources,
    timeout_seconds,
    version_of,
)

log = logging.getLogger("yamlboard")


class SourceError(Exception):
    """A source of a joined report that cannot be loaded (``sources``). Its message names the source, and holds no
    secret."""


class SourceSetupError(SourceError):
    """A source whose connection cannot be made as written: a ``${VAR}`` with no value, a bad URL, a missing driver."""


_WHERE_SET = f" (`timeout` in {DATASOURCES_FILE})"  # for whoever writes the report, not for its readers


class TimeLimit(SQLAlchemyError):
    """A statement stopped at its datasource's ``timeout``."""

    def __init__(self, seconds: int) -> None:
        super().__init__(f"stopped after {seconds} s, the longest a query may take here{_WHERE_SET}: a shorter period "
                         "or more filters may make it faster")
        self.seconds = seconds

    def __reduce__(self) -> tuple[Any, ...]:
        return type(self), (self.seconds,), self.__dict__  # copied for the threads that share a load (sources._again)


class VersionQuery(NamedTuple):
    """A query that says the version of the data (``versions``), and what the log and the metrics call it."""

    name: str
    sql: str
    every: int


class Cancelled(SQLAlchemyError):
    """A statement stopped, or not started, as nobody waits for its result any more (``running``)."""

    def __init__(self) -> None:
        super().__init__("cancelled: nobody waits for it any more")

    def __reduce__(self) -> tuple[Any, ...]:
        return type(self), (), self.__dict__  # copied for those who waited for the same result (``results``, ``sources``)


class LimitedUrl(str):
    """A datasource's URL, and its ``timeout`` in seconds: it goes wherever a URL goes, down to ``engine_for``. ``version``: the
    datasource's. ``watched``: every version that a report's results depend on (``Workspace.url``), and ``zone``, its board's. ``brief``: of
    a list with no version whose report has one. The report's ``cache`` may be long for that reason, and is not for the list."""

    timeout: int | None
    version: VersionQuery | None
    watched: tuple[VersionQuery, ...]
    zone: str | None
    brief: bool

    def __new__(cls, url: str, timeout: int | None = None, version: VersionQuery | None = None,
                watched: tuple[VersionQuery, ...] = (), zone: str | None = None, brief: bool = False):
        self = super().__new__(cls, url)
        self.timeout, self.version, self.watched, self.zone, self.brief = timeout, version, watched, zone, brief
        return self

    @classmethod
    def within(cls, url: str, seconds: int) -> LimitedUrl:
        """``url``, and all it carries, for a statement that takes ``seconds`` at most, or its ``timeout`` when that is shorter."""
        held = vars(url) if isinstance(url, cls) else {}
        return cls(url, **held | {"timeout": min(held.get("timeout") or seconds, seconds)})


# What a failed run raises: SQLAlchemy's errors on connect, pandas' DatabaseError around a failed statement, a source.
DB_ERRORS = (SQLAlchemyError, pd.errors.DatabaseError, SourceError)
T = TypeVar("T")
_ENV, _placeholders, _restore = refs.REF, refs.mask, refs.restore
# A URL's password (``scheme://user:PW@``) and query string (``?Q``): where its secrets go.
_SECRET_PARTS = re.compile(r"^[^:/]+://(?:[^:@/]*:(?P<pw>[^@/]*)@)?[^?]*(?:\?(?P<q>.*))?$", re.DOTALL)
# A query parameter that holds a secret, by its name, or by its value: an ODBC string's password, or the login of a URL
# (a proxy's, ``http://user:PW@host``), also one cut by a ``&`` of its password (after the ``:``, what is no port).
SECRET_KEY = re.compile(r"pass(word|wd|phrase|code)?$|pwd$|token$|secret$|"
                        r"(api|access|private|account|encryption|subscription)[-_]?key$|credentials_(base64|info)$|"
                        r"extra_credential$|http_headers$", re.IGNORECASE)
SECRET_VALUE = re.compile(r"(pwd|password)\s*[=:]|:(?!//)[^@:]*@|//(?!\[)[^/@:]*:(?!\d*([/?#,]|$))", re.IGNORECASE)
_OPTION = re.compile(r"([?&])([^=&]*)=([^&]*)")
# A URL with a login that has a password, and one more ``@`` after what SQLAlchemy reads as its end, the first one; or
# a login with a ``/``, which SQLAlchemy reads as the end of the host; or a login after a third ``/``, read as a database.
_MISREAD = re.compile(r"[^:/]+://(?:[^:/]*:[^@]*@[^@]*@|[^:/@]+/[^@?]*:[^@]*@)"
                      r"|(?!sqlite|duckdb|excel)[^:/]+:///[^:/@?]*:[^@?]*@")
_NOT_ENCODED = ("the datasource's URL has an '@' or a '/' that may belong to its login, so a part of the password may be "
                "read as the host. Percent-encode the user and the password (@ is %40, : is %3A, / is %2F, ? is %3F, "
                "% is %25); if they are, check them and the host. The driver's own message is left out, as it could "
                "quote the password")
_NOT_A_URL = ("the datasource's URL cannot be read: write `scheme://user:password@host:port/database`, the user and the password "
              "percent-encoded. It is not shown here, as it could hold the password")
# What SQLAlchemy's text() reads as a bind (``TextClause._bind_params_regex``), and its escape ``\:name``.
_TEXT_BIND = re.compile(r"(?<![:\w\\]):(\w+)(?!:)")
# A DuckDB file's statements, one at a time: the connections one process opens to a file share one database,
# so one memory_limit, and four heavy statements at once ran it out of memory where each alone spills to disk.
# Keyed by the file, not the URL: two spellings of one file (relative, absolute) share its lock.
_ONE_AT_A_TIME: weakref.WeakKeyDictionary[Engine, threading.Lock] = weakref.WeakKeyDictionary()
_FILE_LOCKS: dict[str, threading.Lock] = {}
# Each engine's URL as datasources.yml writes it, password hidden: what a log line shows, never the expanded one.
_SHOWN: weakref.WeakKeyDictionary[Engine, str] = weakref.WeakKeyDictionary()
_HOLDS_READER: weakref.WeakSet[Engine] = weakref.WeakSet()  # whose rows were chosen by reader values (``describe``)
# The seconds a statement may take on an engine (``timeout``), of those that have a limit.
_LIMITS: weakref.WeakKeyDictionary[Engine, int] = weakref.WeakKeyDictionary()
# Every value a ``${VAR}`` or a ``${file:}`` expanded to, and its name: ``redact`` takes them out of a message.
_SECRETS: dict[str, str] = {}
_WANTED = threading.local()
# An Excel datasource's sheets as ``xlsx.open_steps`` found them, for the file as it was (path, mtime, size): checking
# a sheet reads it through, once, not at each connection.
# A workbook that failed is kept too, as its error: a broken file is not read through again at each connection.
_BOOKS: dict[tuple[str, int, int], xlsx.Workbook | xlsx.XlsxError] = {}
_BOOK_LOCKS: dict[str, threading.Lock] = {}  # one a file: reading one workbook does not hold up another's datasource
EXCEL_SCHEME = "excel"
# Servers whose connections wait open in the pool, where a restart, a firewall or an idle timeout cuts them: each is
# checked before a statement, and opened again if need be. Otherwise the next statement of each one failed ("terminating
# connection"). It costs a round trip: 0.21 to 0.28 ms a ``SELECT 1`` on a local PostgreSQL 16, 32 to 43 ms on one 10 ms
# away (2026-12-30). A statement cut while it runs still fails: nothing runs it again. Not the warehouses reached by HTTP
# (Snowflake, Databricks, BigQuery), where a check is a query of its own.
_PINGED = ("postgresql", "mysql", "mariadb", "oracle", "mssql", "redshift")


# When the rows of an engine were read, for one that holds a copy of them (``sources``): seconds since the epoch.
_READ_AT: weakref.WeakKeyDictionary[Engine, tuple[float, float]] = weakref.WeakKeyDictionary()


class Abandoned(Exception):
    """The page that asked for a statement is gone (a rerun): it is dropped before it starts."""


@contextmanager
def abandoned_when(gone: threading.Event) -> Iterator[None]:
    """The statements this thread runs in the block are dropped, before they start, once ``gone`` is set: a
    dashboard's cells queued behind a DuckDB file's lock do not run for a page that was rerun."""
    previous = getattr(_WANTED, "gone", None)
    _WANTED.gone = gone
    try:
        yield
    finally:
        _WANTED.gone = previous


def sql_text(sql: str) -> TextClause:
    """``sql`` as SQLAlchemy runs it, its ``:name`` binds read as ``schema.sql_binds`` reads them.

    ``text()`` takes ``':a'`` in a string literal or a comment for a bind, and ``[:2]`` (a DuckDB slice) anywhere,
    and fails for want of a value, where the report's checks (and the lite's ``inline``) leave them alone: escaped
    here, they reach the database as written.
    """

    def code(part: str) -> str:
        binds = {m.start(): m.group(1) for m in _BIND.finditer(part)}
        return _TEXT_BIND.sub(lambda m: m.group() if binds.get(m.start()) == m.group(1) else "\\" + m.group(), part)

    out, last = [], 0
    for lit in _LITERALS.finditer(sql):
        out += [code(sql[last:lit.start()]), _TEXT_BIND.sub(r"\\:\1", lit.group())]
        last = lit.end()
    return text("".join([*out, code(sql[last:])]))


def expand_env(url: str, seen: dict[str, str] | None = None) -> str:
    """Replace ``${VAR}`` and ``${file:/path}`` with their values (``refs``), so credentials stay out of the file.
    ``seen`` gets each value."""
    return refs.expand(url, seen)


def redact(message: str) -> str:
    """``message`` with every secret a ``${VAR}`` of a datasource URL expanded to put back as ``${VAR}``.

    A driver's or SQLAlchemy's error can quote what it was given: a password, a token in a query parameter.
    An API's sign-in token, which no variable holds, becomes ``***``.
    Longest values first, so one that contains another goes whole.
    """
    api, urls = held(), dict(_SECRETS)
    for value in sorted({*api, *urls}, key=len, reverse=True):
        if value in urls:
            message = message.replace(value, f"${{{urls[value]}}}")
        if value in api:
            message = hide(message, {value: api[value]})
    return message


def _misread_password(url: str) -> bool:
    """Whether the login of ``url`` may hold an ``@`` or a ``/`` that is not percent-encoded: SQLAlchemy then takes what
    follows it for the host, the port and the database, which a driver's error quotes. A database or an option with an
    ``@`` of its own looks the same: such a URL still connects, only its connection errors lose their detail."""
    return _MISREAD.match(url) is not None


def _is_url(url: str) -> bool:
    try:
        make_url(url)
    except (ArgumentError, ValueError):
        return False
    return True


def shown_url(url: str) -> str:
    """``url`` as written (``${VAR}`` kept), its password and the secrets of its options hidden, for a log line or a
    caption."""
    tokens, back = _placeholders(url)

    def option(m: re.Match[str]) -> str:
        value = unquote_plus(m[3])
        secret = value not in back and (SECRET_KEY.search(unquote_plus(m[2])) or SECRET_VALUE.search(value))
        return f"{m[1]}{m[2]}=***" if secret else m[0]

    try:
        if _misread_password(tokens):
            raise ValueError  # what reads as the host may be the password's end
        shown = make_url(tokens).render_as_string(hide_password=True)
    except Exception:  # noqa: BLE001 — unparsable: keep only what follows the login
        scheme, is_url, rest = tokens.partition("://")
        if not is_url or not re.fullmatch(r"[\w+.-]+", scheme):  # that ``://`` may be an option's
            return "***"
        before, at, after = rest.rpartition("@")
        if not at or "?" in before:  # no login to tell from the rest, or that ``@`` may be in a secret option
            return f"{scheme}://***"
        shown = f"{scheme}://***@{after}"
    return _restore(_OPTION.sub(option, shown), back)


def _version_query(name: str, value: Any) -> VersionQuery | None:
    """A datasource's ``version``. ``ValueError``."""
    if value is None or (found := version_of(value)) is NO_VERSION:
        return None
    if found is None:
        raise ValueError("version: write `sql:` under it, the query that says the version")
    try:
        made = VersionDef.model_validate(found)
    except ValidationError as e:
        raise ValueError(f"version: {reasons(e)}") from None
    return VersionQuery(name, made.sql, made.every)


def in_memory(url: str) -> bool:
    """Whether it is a DuckDB with no file, each connection of which is a database of its own. A ``${VAR}`` may hide one."""
    try:
        parsed = make_url(_ENV.sub("x", url))
    except Exception:  # noqa: BLE001 — as ``url_dialect``
        return False
    return parsed.get_backend_name() == "duckdb" and parsed.database in (None, "", ":memory:")


def _watched(report: Report, url: str, source: str | None = None) -> str:
    """``url`` with the versions that the rows read there depend on: its datasource's, and the report's own or its ``source``'s. The same
    ``url`` when there is none."""
    s = report.sources[source] if source else report
    if NO_VERSION in (own := s.version, report.version):
        return url
    found = [v for v in (getattr(url, "version", None),
                         own and VersionQuery("/".join(filter(None, (s.datasource, report.id, source))), own.sql, own.every)) if v]
    return LimitedUrl(url, getattr(url, "timeout", None), watched=tuple(found), zone=report.time_zone) if found else url


def urls_of(where: Place | Mapping[str, str | ApiSource]) -> tuple[str | ApiSource | None, ...]:
    """Each thing read there: a report's datasource (``Workspace.url``, ``query.place``), or those of its ``sources``."""
    if isinstance(where, str):
        return (where,)
    if isinstance(where, Joined):
        return tuple(s.url if isinstance(s, SourceQuery) else s.source for s in where.sources)
    return tuple(where.values())


def watched_by(where: Place | Mapping[str, str | ApiSource]) -> tuple[tuple[str, VersionQuery], ...]:
    """Every version that what is read there depends on, each with where it is asked."""
    return tuple(dict.fromkeys((url, v) for url in urls_of(where) for v in getattr(url, "watched", ())))


def all_watched(where: Place | Mapping[str, str | ApiSource]) -> bool:
    """Whether everything read there has a version: one that changes unseen goes by time, and the whole with it."""
    return all(getattr(url, "watched", ()) for url in urls_of(where))


def load_datasources(path: str | Path) -> dict[str, str | ApiSource]:
    """Each datasource by name, its SQLAlchemy URL or its API; ``${VAR}`` is expanded when it is used."""
    return read_datasources(path)[0]


def read_datasources(path: str | Path) -> tuple[dict[str, str | ApiSource], dict[str, int]]:
    """Each datasource's URL or API, and the ``cache`` of those that set one (seconds). An entry is ``name: url``,
    ``name: {url: ..., cache: 10m, timeout: 30s}`` (the cache its reports use unless they set their own; the time a
    statement may take, which makes the URL a ``LimitedUrl``), or, with ``api`` in place of ``url``, an ``ApiSource``."""
    path = Path(path)
    if not path.exists():
        return {"default": "duckdb:///:memory:"}, {}
    try:
        data = yaml_text.load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"{path}: cannot be read: {yaml_text.unread(e)}") from None
    except yaml.YAMLError as e:
        raise ValueError(f"{path}: invalid YAML (quote URLs that contain ':'): {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected 'name: url' pairs")  # noqa: TRY004 — a bad file, reported as ValueError
    urls: dict[str, str | ApiSource] = {}
    caches: dict[str, int] = {}
    for name, entry in data.items():
        api = isinstance(entry, dict) and "api" in entry
        if api or (isinstance(entry, dict) and isinstance(entry.get("url"), str)
                       and set(entry) <= {"url", "cache", "timeout", "version"}):
            try:
                if (seconds := cache_seconds(entry.get("cache"))) is not None:
                    caches[str(name)] = seconds
                limit = None if api else timeout_seconds(entry.get("timeout"))
                version = None if api else _version_query(str(name), entry.get("version"))
            except ValueError as e:
                raise ValueError(f"{path}: datasource {name!r}: {e}") from None
            if api:
                try:
                    urls[str(name)] = ApiSource.parse(str(name), {k: v for k, v in entry.items() if k != "cache"})
                except ValueError as e:
                    raise ValueError(f"{path}: {e}") from None
                continue
            entry = LimitedUrl(entry["url"], limit, version) if limit or version else entry["url"]
        if not isinstance(entry, str):
            raise ValueError(f"{path}: expected 'name: url' pairs, or 'name:' with 'url:', 'cache:' and "  # noqa: TRY004
                             "'timeout:', or with 'api:'")
        urls[str(name)] = entry
    return urls, caches


def _secret_names(url: str) -> set[str]:
    """The ``${VAR}`` names in the URL's password or query string: a host, a port or a path is no secret, and
    redacting those would rewrite unrelated text (a port 1 in "LINE 1"). Read from the text, as a ``${VAR}``
    port would not parse."""
    masked, back = _placeholders(url)  # a file's path has a / and a : of its own
    m = _SECRET_PARTS.match(masked)
    parts = (m.group("pw") or "") + "?" + (m.group("q") or "") if m else masked
    return {ref[2:-1] for token, ref in back.items() if token in parts}


def remember_secret(value: str, name: str) -> None:
    """Take ``value`` out of every message from now on (``redact``): a secret that no datasource holds."""
    _SECRETS[value] = name


def _remember_secrets(url: str | ApiSource, values: Mapping[str, str] | None = None) -> None:
    """Each secret's value, as written and in the forms a driver may quote it: URL-decoded, and re-encoded. One that is
    a whole URL: its password too. ``values``: what the URL was expanded with; none, they are read."""
    if isinstance(url, ApiSource):
        url.remember()
        return
    for name in _secret_names(url):
        if not (value := refs.get(name) if values is None else values.get(name)):
            continue
        found = {value}
        if "://" in value:
            with suppress(Exception):  # not a URL after all
                found.add(str(make_url(value).password or value))
        for text_ in found:
            for form in {text_, unquote(text_), unquote_plus(text_), quote(text_, safe=""), quote_plus(text_)}:
                _SECRETS[form] = name


def _no_driver(url: str) -> str | None:
    """What to do when ``url``'s driver is not found, by the scheme alone; None: no extra of yamlboard has it."""
    scheme = url.partition("://")[0]
    base = scheme.partition("+")[0].lower()
    if (known := DRIVERS.get(DRIVER_ALIASES.get(base, base))) is None:
        return None
    name, extra, written, module = known
    try:
        there = find_spec(module) is not None
    except ModuleNotFoundError:  # its parent package
        there = False
    todo = [] if there else [
        f"this executable does not have it, use yamlboard's Python package with its extra `{extra}`" if getattr(sys, "frozen", False) else
        f"install it with `pip install \"yamlboard[{extra}]\"`"]
    # ``clickhousedb+connect`` is ``clickhousedb`` with its driver named: right too.
    if scheme != written and ("+" in written or scheme.partition("+")[0] != written):
        todo.append(f"start the address with {written}://")
    return f"the driver of {name} is not there: {', and '.join(todo)}" if todo else None


def engine_for(url: str, once: bool = False) -> Engine:
    """An engine whose every connection runs in UTC, one per URL once ``${VAR}`` is expanded, and per ``timeout``
    (``LimitedUrl``).

    Cached on the expanded URL: a variable or a file changed since the last call builds a new engine. An error while
    building it quotes no secret (``redact``) and chains no exception that did; its type stays. Nor does an error
    while connecting quote a part of a password that is not percent-encoded (``_misread_password``). ``once``: an engine
    of its own, not kept (``check_connection``).
    """
    make = _engine.__wrapped__ if once else _engine
    values: dict[str, str] = {}
    full = expand_env(url, values)
    _remember_secrets(url, values)  # the values used: a file may change before it is read again
    try:
        engine = make(full, limit) if (limit := getattr(url, "timeout", None)) else make(full)
    except Exception as e:  # noqa: BLE001 — any cause: re-raised as itself, its secrets taken out
        # Not every ``ImportError``: a driver that is there may miss a library of the system, and says which.
        missing = isinstance(e, ModuleNotFoundError | NoSuchModuleError) or (isinstance(e, ImportError) and str(e).startswith("No module named"))
        if missing and (why := _no_driver(full)):
            e.args = (why,)
        elif _misread_password(full) and not isinstance(e, ImportError | NoSuchModuleError):  # a missing driver says so
            e.args = (_NOT_ENCODED,)
        elif not _is_url(full):  # SQLAlchemy quotes it whole, or, with no host, the password as a port that is no number
            e.args = (_NOT_A_URL,)
        e.args = tuple(redact(a) if isinstance(a, str) else a for a in e.args)
        if isinstance(e, ImportError) and e.args:
            e.msg = e.args[0]  # what its text is, not ``args``
        raise e.with_traceback(None) from None
    _SHOWN.setdefault(engine, shown_url(url))
    return engine


CHECK_SECONDS = 10  # a server that drops what it is sent never answers: the page does not wait for the driver to give up
_CHECKS = threading.BoundedSemaphore(4)  # running at once, those the page no longer waits for included


def check_connection(url: str, seconds: float = CHECK_SECONDS) -> str | None:
    """Connect to ``url`` once and run its database's ``ping_sql``, nothing else; None: it answered, else why not, its
    secrets taken out (``error_text``). Only for whoever may write the datasources: the answer tells what is on the
    network. The connection is closed after."""
    if not _CHECKS.acquire(blocking=False):
        return tr("Earlier tests are still waiting for an answer. Try again in a moment.")
    said: list[str | None] = []

    def ask() -> None:
        engine = None
        try:
            engine = engine_for(url, once=True)
            with engine.connect() as con:
                con.execute(text(dialect_of(engine).ping_sql())).fetchall()
                con.rollback()
            said.append(None)
        except Exception as e:  # noqa: BLE001 — any driver, any cause: shown to the author
            said.append(error_text(e))
        finally:
            if engine is not None:
                with suppress(Exception):
                    engine.dispose()
            _CHECKS.release()

    asking = threading.Thread(target=ask, name="yamlboard-check", daemon=True)
    asking.start()
    asking.join(seconds)
    return said[0] if said else tr("No answer in {seconds} s: check the host, the port, and that this machine may reach them.",
                                   seconds=f"{seconds:g}")


@lru_cache(maxsize=32)  # two a datasource that has a version: its looks have their own limit
def _engine(full: str, limit: int | None = None) -> Engine:
    """``engine_for``'s engine for an expanded URL; ``limit``: the seconds a statement may take.

    A DuckDB file is opened per statement and closed after it (no pool): an open connection locks the file
    against every other process, so a pooled one would block a writer for as long as the app runs. Its
    statements run one at a time (``_ONE_AT_A_TIME``).

    An in-memory DuckDB takes a ``QueuePool``, each connection lent to one thread at a time, as many as there are
    threads (no overflow limit: a cell never waits out the pool's timeout). duckdb-engine's default,
    ``SingletonThreadPool``, keeps one connection a thread and five threads' at most: it closed the oldest while
    they ran, and dashboard cells run in threads. Each connection is a database of its own, as before: nothing
    is kept in one between statements. Measured 2026-12-23, 16 threads × 30 statements: 74 failures and 0.95 s
    with the default, none and 0.42 s with a queue (none and 1.02 s with no pool, 8.4 ms a ``SELECT 1``, not 0.8).
    """
    parsed = make_url(full)
    excel = parsed.get_backend_name() == EXCEL_SCHEME
    duck = excel or parsed.get_backend_name() == "duckdb"
    on_file = duck and not excel and parsed.database not in (None, "", ":memory:")
    # An Excel file's sheets are views on a connection's own memory database: one a statement (no pool), so that a
    # file saved again shows at once, its views made in about 10 ms (``_workbook`` keeps what took a pass over the cells).
    pool = ({"poolclass": NullPool} if on_file or excel else {"poolclass": QueuePool, "max_overflow": -1}
            if duck else {"pool_pre_ping": True} if parsed.get_backend_name() in _PINGED else {})
    if known := DIALECTS.get(parsed.get_backend_name()):
        pool["connect_args"] = known.connect_args(parsed)
    engine = create_engine("duckdb:///:memory:" if excel else full, hide_parameters=True, **pool)  # as ``execute`` logs them
    if excel:
        _excel_sheets(engine, parsed.database)
    if on_file:
        _ONE_AT_A_TIME[engine] = _FILE_LOCKS.setdefault(str(Path(parsed.database).expanduser().resolve()),
                                                        threading.Lock())
    if _misread_password(full):
        _hide_connect_errors(engine)
    # Oracle's and Snowflake's SQLAlchemy dialects turn an all upper-case result name into lower case: a field
    # named KIND, quoted as its alias, would come back as kind. Names are kept as the database gives them.
    engine.dialect.requires_name_normalize = False
    if engine.dialect.name == "sqlite":
        _sqlite_dates()
    dialect = for_name(engine.dialect.name)
    if limit:
        limit_statements(engine, limit)

        @event.listens_for(engine, "connect")
        def _limit(dbapi_connection, _record) -> None:
            dialect.limit_connection(dbapi_connection, limit)  # rolled back or not, a session's setting stays

    @event.listens_for(engine, "connect")
    def _open(dbapi_connection, _record) -> None:
        dialect.open_connection(dbapi_connection)

    if dialect.writes_placeholders:
        @event.listens_for(engine, "before_cursor_execute", retval=True)
        def _placeholders(_con, _cursor, sql, binds, _context, many):
            return (sql, binds) if many else dialect.placeholders(sql, binds)

    utc = dialect.utc_session()
    if utc is None:
        return engine

    @event.listens_for(engine, "connect")
    def _utc(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(utc)
        finally:
            cursor.close()
        dbapi_connection.commit()  # else run()'s rollback would undo the SET on PostgreSQL
        if engine.dialect.name == "postgresql":
            _find_timescale(engine, dbapi_connection)

    return engine


def _hide_connect_errors(engine: Engine) -> None:
    """Replace what the driver says when it cannot connect (``_misread_password``)."""

    @event.listens_for(engine, "do_connect")
    def _connect(dialect, _record, cargs, cparams):
        try:
            return dialect.connect(*cargs, **cparams)
        except Exception as e:  # noqa: BLE001 — whatever the driver raises may quote the host it was given
            kind = type(e).__name__
        raise SQLAlchemyError(f"cannot connect ({kind}): {_NOT_ENCODED}")  # out of the except: it keeps no __context__


# The timescaledb extension's (schema, version) per PostgreSQL engine that has connected, None without it.
_TIMESCALE: weakref.WeakKeyDictionary[Engine, tuple[str, str] | None] = weakref.WeakKeyDictionary()


def _find_timescale(engine: Engine, dbapi_connection) -> None:
    """Note in ``_TIMESCALE`` whether this PostgreSQL database has the timescaledb extension, where and which version."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SELECT n.nspname, e.extversion FROM pg_catalog.pg_extension e JOIN pg_catalog.pg_namespace n "
                       "ON n.oid = e.extnamespace WHERE e.extname = 'timescaledb'")
        found = cursor.fetchone()
    except Exception:  # noqa: BLE001 — a server speaking PostgreSQL's protocol without pg_extension: date_trunc
        found = None
    finally:
        cursor.close()
        dbapi_connection.rollback()
    _TIMESCALE[engine] = (found[0], found[1]) if found else None


def _workbook(path: str, cursor) -> xlsx.Workbook:
    """The workbook's sheets (``xlsx.open_steps``, run on ``cursor``), found again when the file changed."""
    stat = Path(path).stat()
    key = (path, stat.st_mtime_ns, stat.st_size)

    def run(sql: str) -> dict:
        cursor.execute(sql)
        row = cursor.fetchone()
        return dict(zip([d[0] for d in cursor.description], row, strict=True)) if row and cursor.description else {}

    with _BOOK_LOCKS.setdefault(path, threading.Lock()):
        if key not in _BOOKS:
            if len(_BOOKS) >= 16:  # a file changed, or many workbooks: forget the oldest
                _BOOKS.pop(next(iter(_BOOKS)), None)
            try:
                _BOOKS[key] = xlsx.drive(xlsx.open_steps(path, xlsx.sheet_names(path)), run)
            except xlsx.XlsxError as e:
                _BOOKS[key] = e
            else:
                for note in _BOOKS[key].notes:
                    log.warning("excel %s: %s", path, note)
        book = _BOOKS[key]
    if isinstance(book, xlsx.XlsxError):
        raise book
    return book


def _excel_sheets(engine: Engine, database: str | None) -> None:
    """Each connection of an ``excel:///path/book.xlsx`` engine, an in-memory DuckDB, starts with a view per sheet
    (``xlsx.view_statements``). A file that is missing, not a workbook, or whose extension DuckDB cannot download
    fails the connection, as a refused login would: ``error_text`` gives the reason."""
    if not database:
        raise ValueError("an excel datasource names a file: excel:///path/to/book.xlsx")
    path = str(Path(database).expanduser().absolute())

    @event.listens_for(engine, "connect")
    def _open(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            book = _workbook(path, cursor)
            cursor.execute("LOAD excel")
            for sql in xlsx.view_statements(path, book):
                cursor.execute(sql)
        except Exception as e:  # noqa: BLE001 — whatever stops it is the datasource failing
            first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
            reason = e if isinstance(e, xlsx.XlsxError | FileNotFoundError) else RuntimeError(
                first + (" (DuckDB downloads its excel extension on first use: it needs the network once)"
                         if "xtension" in first else ""))
            raise OperationalError(f"excel {path}", None, reason) from None
        finally:
            cursor.close()
        dbapi_connection.commit()


def _sqlite_dates() -> None:
    """Dates and timestamps bound to SQLite as ``YYYY-MM-DD`` and ``YYYY-MM-DD HH:MM:SS[.ffffff]`` text, the form
    SQLite's date functions write. Python's own adapters wrote the same, and are deprecated since 3.12."""
    import sqlite3
    from datetime import date, datetime

    sqlite3.register_adapter(date, date.isoformat)
    for kind in (datetime, pd.Timestamp):
        sqlite3.register_adapter(kind, lambda v: v.isoformat(" "))


def error_text(e: BaseException) -> str:
    """The driver's own message: pandas and SQLAlchemy wrap it in theirs, which quote the whole SQL."""
    while (inner := getattr(e, "orig", None) or e.__cause__) is not None:
        e = inner
    fields = e.args[0] if e.args and isinstance(e.args[0], dict) else {}  # Redshift's driver: PostgreSQL's, by letter
    text_ = redact(str(fields.get("M") or e)).strip()
    return text_.splitlines()[0] if text_ else type(e).__name__


def reader_text(e: BaseException) -> str:
    """``error_text`` as the board shows it: a time limit without where it is set."""
    if isinstance(e, Cancelled):
        return tr("cancelled")
    if isinstance(e, TimeLimit):
        return tr("stopped after {seconds} s, the longest a query may take here: a shorter period or more filters may make it "
                  "faster", seconds=e.seconds)
    return error_text(e).replace(_WHERE_SET, "")


def url_dialect(url: str) -> Dialect | None:
    """The dialect of a datasource, read from its URL (nothing connects)."""
    try:
        return for_name(make_url(_ENV.sub("x", url)).get_backend_name())
    except Exception:  # noqa: BLE001 — an unreadable URL or an unknown database fails, with its message, on first run
        return None


def _offered(report: Report, url: str) -> Report:
    dialect = url_dialect(url)
    return as_offered(report, dialect) if dialect else report


def _unsupported(report: Report, url: str) -> str | None:
    """What the report asks of its datasource's database that it lacks."""
    if not (dialect := url_dialect(url)):
        return None
    if report.aggregations and not dialect.has_functions:
        return Said(f"aggregations: a report's own aggregations are not available on {dialect.name}, only on PostgreSQL, "
                    "Oracle and DuckDB", ("aggregations",))
    for f in report.fields if dialect.name_bytes else ():
        for agg in f.measures:
            if agg in report.aggregations and len(f"{agg.value}_{f.name}".encode()) > dialect.name_bytes:
                return Said(f"aggregations.{agg.value}: with the field {f.name!r}, its column would have a name longer than the "
                            f"{dialect.name_bytes} bytes of {dialect.name}: shorten the aggregation's name or the field's",
                            ("aggregations", agg.value))
    if dialect.has_median:
        return None
    for agg in QUANTILES:
        listed = [f.name for f in report.fields if "measures" in f.model_fields_set and agg in f.measures]
        asked = [m.field for m in (*report.view.measures, *(a.measure for a in report.alerts)) if m.aggregation is agg]
        if names := list(dict.fromkeys(listed + asked)):
            return f"{agg.value} is not available on {dialect.name} (fields {', '.join(names)})"
    return None


def dialect_of(engine: Engine) -> Dialect:
    """The engine's dialect. A PostgreSQL engine not yet connected connects, to see whether it is TimescaleDB; a server
    out of reach gives PostgreSQL's, and fails at the statement, where the pages report it."""
    if engine.dialect.name == "postgresql" and engine not in _TIMESCALE:
        with suppress(SQLAlchemyError):
            engine.connect().close()
    found = _TIMESCALE.get(engine)
    return TimescaleDB(*found) if found else for_name(engine.dialect.name)


def check_wanted(what: str) -> None:
    """Raise ``Abandoned`` when the page this thread runs statements for is gone (``abandoned_when``)."""
    if (gone := getattr(_WANTED, "gone", None)) is not None and gone.is_set():
        log.info("%s dropped: the page that asked for it was rerun", what)
        raise Abandoned(what)


def limit_statements(engine: Engine, seconds: int) -> None:
    """``execute`` stops a statement on ``engine`` past ``seconds``."""
    _LIMITS[engine] = seconds


_AT_MOST: ContextVar[int | None] = ContextVar("yamlboard_at_most", default=None)


@contextmanager
def at_most(seconds: int) -> Iterator[None]:
    """The statements of the block are stopped past ``seconds``, or their engine's limit if it is shorter. For an engine that others use, and
    whose database takes a limit for each statement: for one told when it connects, ``LimitedUrl``."""
    token = _AT_MOST.set(seconds)
    try:
        yield
    finally:
        _AT_MOST.reset(token)


@contextmanager
def _limited(con: Connection, dialect: Dialect, binds: Mapping[str, Any]) -> Iterator[None]:
    """The statements of the block, stopped at the engine's limit, if it has one: ``TimeLimit``. The time is the
    block's: not the wait for another statement (``_ONE_AT_A_TIME``), nor the connection's opening.

    A connection that was stopped is closed, not pooled: it may be unusable, and an interrupt that came just after its
    statement ended would stop its next one."""
    if not (seconds := min(filter(None, (_LIMITS.get(con.engine), _AT_MOST.get())), default=None)):
        yield
        return
    timer, stopped = None, threading.Event()
    start = time.perf_counter()  # before the timer's: what it stops has always lasted `seconds`
    if dialect.interrupts:
        interrupt = con.connection.dbapi_connection.interrupt  # type: ignore[union-attr]

        def stop() -> None:
            stopped.set()
            interrupt()

        timer = threading.Timer(seconds, stop)
        timer.daemon = True
        timer.start()
    try:
        if sql := dialect.limit_transaction(seconds):
            con.exec_driver_sql(sql).close()
        yield
    except TimeLimit:
        raise
    except Exception as e:
        cause = getattr(e, "orig", None) or e.__cause__ or e
        while (inner := getattr(cause, "orig", None) or cause.__cause__) is not None:
            cause = inner
        said = f"{cause} {cause.args} {getattr(cause, 'sqlstate', '')}"
        if time.perf_counter() - start < seconds or (
                dialect.timeout_codes and not any(c in said for c in dialect.timeout_codes)):
            raise
        log.info("the database said: %s", _for_log(cause, con.engine, binds))
        stopped.set()
        raise TimeLimit(seconds) from None
    finally:
        if timer:
            timer.cancel()
            timer.join()  # one that is interrupting
        if stopped.is_set():
            con.invalidate()


@contextmanager
def _cancellable(con: Connection, dialect: Dialect) -> Iterator[None]:
    """The statement of the block, stopped once nobody waits for it: ``Cancelled``. As one that reached its limit, a connection
    that was sent a cancel is closed, not pooled, even when the statement ended first: PostgreSQL acts on it a little after. A cancel
    sent at the very moment of the limit may be told as the limit, ``TimeLimit``: the statement is stopped all the same."""
    stop = dialect.canceller(con.connection.dbapi_connection) if running.wanted() else None
    if stop is None:
        yield
        return
    u = con.engine.url
    handle = running.Handle(stop, (u.drivername, u.username, u.host, u.port, u.database))  # the same whatever its time limit
    with running.registered(handle) as alive:
        if not alive:
            raise Cancelled
        try:
            yield
        except Exception:
            if handle.end():
                raise Cancelled from None
            raise
        finally:
            if handle.end():
                con.invalidate()


def deadline(engine: Engine) -> Callable[[], None]:
    """To call between the batches of a result read as it comes, which some databases time one by one: ``TimeLimit``
    once they took the engine's limit together."""
    seconds, start = _LIMITS.get(engine), time.perf_counter()

    def check() -> None:
        if seconds and time.perf_counter() - start >= seconds:
            raise TimeLimit(seconds)

    return check


_TRYING: ContextVar[bool] = ContextVar("yamlboard_trying", default=False)  # a refusal is an answer, not a failure (``every_row``)


def _failed(run_id: str, start: float, e: Exception, said: str) -> None:
    """Log and count a run that raised ``e``, which carries from now on its id and ``said``: its text without the reader's data."""
    seconds = time.perf_counter() - start
    log.warning("run %s failed after %.3f s: %s", run_id, seconds, said)
    metrics.ran(seconds, metrics.TIMEOUT if isinstance(e, TimeLimit) else metrics.ERROR)
    e.for_log = said  # type: ignore[attr-defined] — for `yamlboard test` as a reader
    e.run_id = run_id  # type: ignore[attr-defined] — the log entry to show next to the error


def _done(run_id: str, start: float, rows: int) -> None:
    seconds = time.perf_counter() - start
    log.info("run %s: %d rows in %.3f s", run_id, rows, seconds)
    metrics.ran(seconds)


def describe(engine: Engine, text_: str, holds_reader: bool = False) -> None:
    """What the run log calls ``engine``, in place of its URL. ``holds_reader``: reader values chose its rows."""
    _SHOWN[engine] = text_
    if holds_reader:
        _HOLDS_READER.add(engine)


def call(where: str, asked: str, binds: Mapping[str, Any], read: Callable[[], T]) -> tuple[T, str]:
    """``execute`` for what is not SQL: what ``read()`` makes of ``asked``, its text for the log, and the run's id."""
    run_id = str(uuid.uuid4())
    shown = {k: "<reader value>" if k.startswith(READER_PREFIX) else v for k, v in binds.items()}
    log.info("run %s on %s\n%s\n-- binds: %s", run_id, where, asked, shown)
    check_wanted(f"run {run_id}")
    start = time.perf_counter()
    logs.ran(run_id)
    try:
        result = read()
    except Exception as e:
        said = redact(getattr(e, "for_log", None) or str(e))
        if any(k.startswith(READER_PREFIX) and v for k, v in binds.items()) and not isinstance(e, SetupError):  # that one sent nothing
            said = said if hasattr(e, "for_log") else f"{type(e).__name__}. {LEFT_OUT.format('Its text is', 'it')}"
        _failed(run_id, start, e, said)
        raise
    _done(run_id, start, len(result))  # type: ignore[arg-type]
    return result, run_id


def without_reader_values(said: str, binds: Mapping[str, Any]) -> str:
    """A message without the reader values it quotes whole: for one that ``_for_log`` has not seen, as an API's."""
    values = sorted({str(v) for k, v in binds.items() if k.startswith(READER_BIND) and str(v).strip()}, key=len, reverse=True)
    if not values:
        return said
    return re.sub(rf"(?<!\w)(?:{'|'.join(map(re.escape, values))})(?!\w)", "<reader value>", said)


def _for_log(e: BaseException, engine: Engine, binds: Mapping[str, Any]) -> str:
    """A failure as the log may keep it. The database's text can quote a reader value whole, cut short or escaped, so
    no search finds them all: with one in the query, or in the rows it reads, only the error's class and code are kept."""
    if isinstance(e, TimeLimit) or not (engine in _HOLDS_READER or any(k.startswith(READER_BIND) for k in binds)):
        return redact(str(e))
    return f"{_codes(e, engine)}. {LEFT_OUT.format('Its text is', 'it')}"


# What an answer in JSON says of an error about the statement itself: one of these sentences, by the codes of the databases that have
# one for it, by how the text starts for the others. Nothing of the text is shown, not even a word that is also in the report's SQL: an
# error names what the database looked for, and that name can come from a cell (a pivot's column, a cast to ``regclass``).
_KINDS = [(sentence, re.compile(codes), re.compile(starts, re.DOTALL)) for sentence, codes, starts in (
    ("a column that the SQL names does not exist",
     r"42703|42S22|ORA-00904|mysql 1054|clickhouse 47|COLUMN_NOT_FOUND",
     (r"Binder Error: (Referenced column |(Table|Values list) .* does not have a column)|no such column|\[UNRESOLVED_COLUMN|"
      r"(.*?: |\d+ )*Unrecognized name")),
    ("a table or a schema that the SQL names does not exist",
     r"42P01|42S02|3F000|ORA-00942|mysql 1146|clickhouse 60|(TABLE|SCHEMA|CATALOG)_NOT_FOUND",
     r"Catalog Error: Table with name |no such table|\[TABLE_OR_VIEW_NOT_FOUND|(.*?: |\d+ )*Not found: (Table|Dataset)"),
    ("a function that the SQL calls does not exist, or not for these types",
     r"42883|mysql (1305|1582)|clickhouse 46|FUNCTION_NOT_FOUND",
     (r"Catalog Error: \w+ (Function|Macro) with name |Binder Error: No function matches|no such function|wrong number of arg|misuse of|"
      r"\[UNRESOLVED_ROUTINE|(.*?: |\d+ )*(No matching signature|Not found: Function)")),
    ("a column that the SQL names is in several tables: write the table before it",
     r"42702|ORA-00918|mysql 1052", r"Binder Error: Ambiguous reference |ambiguous column"),
    ("a column is neither in the GROUP BY nor in an aggregate",
     r"42803|ORA-00979|ORA-00937|mysql 1055|clickhouse 215|EXPRESSION_NOT_AGGREGATE", r"Binder Error: column .* must appear in the GROUP BY"),
    ("the account may not read this", r"42501|ORA-01031|mysql (1044|1142)", r"(?!)"),
    ("the SQL has a syntax error",
     r"42601|ORA-009\d\d|mysql 1064|clickhouse 62|SYNTAX_ERROR",
     r"Parser Error: |near |incomplete input|\[PARSE_SYNTAX_ERROR|(.*?: |\d+ )*Syntax error"),
    ("the database refuses the SQL as it is written", r"42[0-9A-Z]{3}", r"(Binder|Catalog|Syntax) Error: |\[UNRESOLVED_"),
)]


def _kind_of(e: BaseException, engine: Engine) -> str | None:
    """The sentence of ``_KINDS`` for the error of a statement that is refused as it is written; None for another error."""
    name = engine.dialect.name
    first = e.args[0] if e.args else None
    codes = [getattr(e, a, None) for a in ("sqlstate", "error_name")] + [getattr(first, "full_code", None)]
    codes += for_name(name).error_codes(e)
    if name in ("mysql", "mariadb"):
        codes.append(f"mysql {first}")
    elif name == "mssql":
        codes.append(first)
    elif found := re.search(r"\bcode: (\d+)", str(e), re.IGNORECASE) if name.startswith("clickhouse") else None:
        codes.append(f"clickhouse {found[1]}")
    codes = [c for c in codes if isinstance(c, str)]
    text = str(e) if name in ("duckdb", "sqlite", "databricks", "bigquery") else None
    return next((sentence for sentence, known, starts in _KINDS
                 if any(known.fullmatch(c) for c in codes) or text is not None and starts.match(text)), None)


def _without_data(e: BaseException, engine: Engine, opened: bool) -> str:
    """A failure as an answer in JSON may hold it (``answers``): its class, its codes and, when the statement is refused as it is
    written, a sentence of ours. A database quotes a cell in an error about a value, each in its own way."""
    if isinstance(e, TimeLimit):
        return str(e)
    if not opened and str(getattr(e, "statement", "")).startswith("excel "):  # it reads the cells as it opens
        missing = isinstance(getattr(e, "orig", None), FileNotFoundError)
        return "the workbook is not there" if missing else "the workbook cannot be read. `yamlboard check` without `--format json` says why"
    codes = _codes(e, engine)
    while (inner := getattr(e, "orig", None) or e.__cause__) is not None:
        e = inner
    if not opened:
        return hushed(error_text(e))
    kind = _kind_of(e, engine)
    return (f"{codes}{f': {kind}' if kind else ''}. Its text is left out: it can quote the data. The same command without `--format json` "
            "shows it")


def _codes(e: BaseException, engine: Engine) -> str:
    """The class and the codes of a database's error, which hold nothing of a value."""
    at: BaseException | None = e
    codes, driver, names, of = [], None, [], for_name(engine.dialect.name)
    while at is not None:
        first = at.args[0] if at.args else None
        codes += [first if len(at.args) > 1 else None, getattr(first, "full_code", None),  # MySQL's and ODBC's; Oracle's
                  *(getattr(at, a, None) for a in ("sqlstate", "errno", "code", "sqlite_errorname"))]
        names += of.error_codes(at)
        driver, said = driver or getattr(at, "orig", None), type(at).__name__
        at = getattr(at, "orig", None) or at.__cause__
    codes = [str(int(c)) if isinstance(c, int) else c for c in codes if isinstance(c, int | str)]
    known = [c for c in codes if re.fullmatch(r"\d+|SQLITE_[A-Z_]+|(?=.*\d)[0-9A-Z]{5}|[A-Z]{3}-\d+", c)]
    return " ".join([engine.dialect.name, "error", type(driver).__name__ if driver else said, *dict.fromkeys(known + names)])


def execute(engine: Engine, statement: Statement,
            read: Callable[[Connection, TextClause, dict[str, Any]], T], begun: Callable[[bool], None] | None = None) -> tuple[T, str]:
    """What ``read(connection, SQL, binds)`` makes of a statement's rows, and the run's id. The statement is rolled
    back: yamlboard never writes to the source.

    Each run gets a UUID, logged with its SQL, binds, row count (the ``len`` of what ``read`` returns) and time; a
    failure carries it as its ``run_id`` attribute. ``begun``: for ``look``, whose runs are neither logged nor counted; it is told
    when the statement waits for another one (False) and when it is sent (True).
    """
    run_id = str(uuid.uuid4())
    # A reader value (row-level security) is the reader's email or entitlement: not written to the log, which
    # `yamlboard fetch` copies elsewhere. Their number and the SQL show which rows were asked for.
    shown = {k: "<reader value>" if k.startswith(READER_BIND) else f"<searched: {k.split('_')[2]} characters>" if k.startswith(SEARCH_BIND) else v
             for k, v in statement.binds.items()}
    if begun is None:
        log.info("run %s on %s\n%s\n-- binds: %s", run_id, _SHOWN.get(engine) or shown_url(str(engine.url)),
                 statement.sql, shown)
    elif engine in _ONE_AT_A_TIME:
        begun(False)
    with _ONE_AT_A_TIME.get(engine, nullcontext()):
        check_wanted(f"run {run_id}")
        if running.unwanted():  # while it waited for the file's other statements
            log.info("run %s dropped: nobody waits for it any more", run_id)
            raise Cancelled
        start = time.perf_counter()
        if begun is None:
            logs.ran(run_id)
        else:
            begun(True)
        sent: Mapping[str, Any] = {}
        opened = False
        d = for_name(engine.dialect.name)
        try:  # opening the connection can fail too: a missing file, a lock, a refused login
            with engine.connect() as con:
                sent, opened = statement.binds, True
                try:
                    binds = {k: d.bind_value(v) for k, v in statement.binds.items()}
                    with _cancellable(con, d), _limited(con, d, sent):
                        result = read(con, sql_text(statement.sql), binds)
                finally:
                    con.rollback()
        except Cancelled as e:
            seconds = time.perf_counter() - start
            log.info("run %s cancelled after %.3f s", run_id, seconds)
            metrics.ran(seconds, metrics.CANCELLED)
            e.run_id = run_id  # type: ignore[attr-defined]
            raise
        except Exception as e:
            failure = OperationalError("", None, e) if isinstance(e, d.other_errors()) else e
            failure.without_data = _without_data(e, engine, opened)  # type: ignore[attr-defined]
            if begun is not None:
                pass  # said by who looks, once (``versions``)
            elif _TRYING.get() and isinstance(failure, DB_ERRORS) and not _lost(failure):
                log.info("run %s was a try: the database cannot sort by all of its fields", run_id)
                _done(run_id, start, 0)
            else:
                _failed(run_id, start, failure, _for_log(e, engine, sent))
            if failure is not e:
                raise failure from None
            raise
    if begun is None:
        _done(run_id, start, len(result))  # type: ignore[arg-type]
    return result, run_id


def read_at(engine: Engine, when: float, ready: float) -> None:
    """The rows ``engine`` holds were asked of their databases at ``when``, and all there at ``ready``: what ``run`` says of its results."""
    _READ_AT[engine] = when, ready


def run(engine: Engine, statement: Statement) -> pd.DataFrame:
    """Run a statement (``execute``). Timestamps come back in UTC, and the run's id in the result's
    ``attrs["run_id"]``, so that a run on screen can be found in the log. ``attrs["read_at"]``: when the
    database was asked, in seconds since the epoch, which a result kept in a cache keeps. ``attrs["ready_at"]``:
    when the rows it was made from were all there, if they were loaded before."""
    asked = 0.0

    def read(con: Connection, sql: TextClause, binds: dict[str, Any]) -> pd.DataFrame:
        nonlocal asked
        asked = time.time()  # not before: a statement may wait for another one
        return times.to_utc(pd.read_sql(sql, con, params=binds))

    df, run_id = execute(engine, statement, read)
    df.attrs["run_id"] = run_id
    if loaded := _READ_AT.get(engine):
        df.attrs["read_at"], df.attrs["ready_at"] = loaded
    else:
        df.attrs["read_at"] = asked
    return df


_UNSORTABLE: dict[tuple[str, str], tuple[str, ...]] = {}  # by datasource and SQL, what ``every_row`` found; for the process's life


def every_row(ask: Callable[[Statement], pd.DataFrame], rows: EveryRow, where: str) -> tuple[pd.DataFrame, list[str]]:
    """The rows of a file, asked with ``ask`` on ``where``, and the fields left out of the sort that settles them, as the database
    cannot sort them: PostgreSQL's json or point, Oracle's CLOB, SQL Server's xml. No error code says so for every database: a
    sort of no row at all is tried first, by every field, then by halves when it fails. What it finds is kept, by ``where``
    and the report's SQL, until the rows fail with it: a column's type may have changed, so the sort is tried again, and the rows
    are asked once more if it says otherwise. A time limit or a lost connection is a failure as any other. ``where``: empty for the DuckDB that joins
    several sources, which sorts every type."""
    if not (added := rows.added()) or not where:
        return ask(rows.statement()), []

    def unsortable(fields: Sequence[str]) -> tuple[str, ...]:
        token = _TRYING.set(True)
        try:
            ask(rows.sorting(fields))
            return ()
        except DB_ERRORS as e:
            if _lost(e):
                raise
        finally:
            _TRYING.reset(token)
        half = len(fields) // 2
        return unsortable(fields[:half]) + unsortable(fields[half:]) if half else tuple(fields)

    every = list(rows.report.field_map)
    key = where, rows.sorting(every).sql

    def read(found: tuple[str, ...]) -> tuple[pd.DataFrame, list[str]]:
        left_out = [f for f in added if f in found]
        return ask(rows.statement(left_out)), left_out

    kept = _UNSORTABLE.get(key)
    found = unsortable(every) if kept is None else kept
    try:
        df, left_out = read(found)
    except DB_ERRORS as e:
        if kept is None or _lost(e):
            raise
        _UNSORTABLE.pop(key, None)
        if (found := unsortable(every)) == kept:
            raise
        df, left_out = read(found)
    if len(_UNSORTABLE) >= 1000:
        _UNSORTABLE.clear()
    _UNSORTABLE[key] = found  # not before: SQL that fails whatever the sort says nothing of it
    return df, left_out


def _lost(e: BaseException | None) -> bool:
    """Whether a statement failed for the time it took or for its connection, not for what it asks."""
    while e is not None:
        if isinstance(e, TimeLimit | Cancelled | OperationalError | InterfaceError) or getattr(e, "connection_invalidated", False):
            return True
        e = e.__cause__
    return False


def columns_for(engine: Engine, report: Report, params: dict) -> dict[str, str]:
    """Each field's real column name in the report's SQL result (a query that returns no rows); a ``ZonedColumn`` for
    one that is read in UTC (``Dialect.zoned``)."""
    dialect, names = dialect_of(engine), []

    def read(con: Connection, sql: TextClause, binds: dict[str, Any]) -> list[Any]:
        with con.execute(sql, binds) as result:
            zoned = [dialect.zoned(c[1]) for c in result.cursor.description]
            names.extend(ZonedColumn(n) if z else n for n, z in zip(result.keys(), zoned, strict=True))
        return []

    execute(engine, probe(report, dialect, params), read)
    return resolve_columns(report, names)


def clocks(engine: Engine, report: Report, params: dict) -> dict[str, bool | None]:
    """Whether each timestamp field's column holds instants (``Dialect.instants``), by the field's name."""
    dialect, types = dialect_of(engine), {}

    def read(con: Connection, sql: TextClause, binds: dict[str, Any]) -> list[Any]:
        with con.execute(sql, binds) as result:
            types.update({str(n).lower(): c[1] for n, c in zip(result.keys(), result.cursor.description, strict=True)})
        return []

    execute(engine, probe(report, dialect, params), read)
    return {f.name: dialect.instants(types.get(f.name.lower())) for f in report.field_map.values() if f.type is FieldType.TIMESTAMP}


def source_urls(report: Report, datasources: Mapping[str, str | ApiSource]) -> dict[str, str | ApiSource]:
    """The URL, or the API, of each of the report's ``sources``, by table name. ``ValueError``: one names an unknown
    datasource, or asks an API for SQL or a database for a ``request``."""
    if unknown := {name: f"{s.datasource!r} (source {name!r})" for name, s in report.sources.items()
                   if s.datasource not in datasources}:
        raise ValueError(Said(f"unknown datasource {', '.join(unknown.values())}", parts=[
            Said(f"unknown datasource {said}", ("sources", name, "datasource"), datasources) for name, said in unknown.items()]))
    for name, s in report.sources.items():
        if (s.request is None) == isinstance(datasources[s.datasource], ApiSource):
            raise ValueError(Said(f"source {name!r}: the datasource {s.datasource!r} is " + (
                "an API: write a `request`, not `sql`" if s.request is None else "a database: write `sql`, not a `request`"),
                ("sources", name)))
    urls = {name: datasources[s.datasource] for name, s in report.sources.items()}
    return {name: _watched(report, url, name) if isinstance(url, str) else url for name, url in urls.items()}


def refusal(report: Report, datasources: Mapping[str, str | ApiSource]) -> str | None:
    """Why a report that loads cannot run on these datasources; None: it can."""
    try:
        url = source_urls(report, datasources) if report.sources else datasources[report.datasource]
    except KeyError as e:
        return Said(f"unknown datasource {e.args[0]!r}", ("datasource",), datasources)
    except ValueError as e:
        return found_in(e) or str(e)
    if isinstance(url, ApiSource):
        return Said(f"the datasource {report.datasource!r} is an API: read it with `sources` and a `request`", ("datasource",))
    for item in report.searched:  # the list of a parameter's or a field's values
        if (name := item.choices.datasource) is None:
            continue
        at = (*report.place_of(item), "choices", "datasource")
        if name not in datasources:
            return Said(f"choices of {item.name!r}: unknown datasource {name!r}", at, datasources)
        if isinstance(datasources[name], ApiSource):
            return Said(f"choices of {item.name!r}: the datasource {name!r} is an API, which cannot be searched: name a database", at)
    return None if report.sources else _unsupported(report, url)  # DuckDB, which joins, lacks nothing


def _cache_of(report: Report, caches: dict[str, int]) -> int | None:
    """The ``cache`` a report that sets none takes from its datasource; from several, the shortest, the board's own
    counting for each that sets none: no source's rows are kept longer than its datasource allows."""
    if not report.sources:
        return caches.get(report.datasource)
    names = {s.datasource for s in report.sources.values()}
    given = [caches[n] for n in names if n in caches]
    if given and len(given) < len(names):
        given.append(min(int(os.environ.get("YAMLBOARD_CACHE_TTL") or CACHE_TTL), MAX_CACHE))
    return min(given, default=None)


def shared_sources_of(reports_dir: str | Path) -> dict[str, SourceDef]:
    """What ``sources: shared`` stands for in this folder; nothing when there is none, or when it does not load, which is said already."""
    try:
        return shared_sources(snippets.shared(Path(reports_dir)))
    except ReportError:
        return {}


@dataclass
class Workspace:
    """A directory of report files and the datasources they read."""

    reports: dict[str, Report]
    errors: dict[str, str]
    datasources: dict[str, str | ApiSource] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)  # every loaded report's file by id, refused ones included
    datasources_file: Path | None = None
    _told: dict[str, Workspace] = field(default_factory=dict, repr=False, compare=False)  # by language: ``told``'s

    @classmethod
    def open(cls, reports_dir: str | Path, datasources_file: str | Path | None = None) -> Workspace:
        reports, errors = load_reports(reports_dir)
        datasources_file = Path(datasources_file or Path(reports_dir) / DATASOURCES_FILE)
        datasources, caches = read_datasources(datasources_file)
        # A report without its own cache takes its datasource's: the board then reads `report.cache` alone.
        reports = {k: r.model_copy(update={"cache": _cache_of(r, caches)}) if r.cache is None else r
                   for k, r in reports.items()}
        refused, unshared, shared = set(), [], None
        for report in reports.values():
            if not (problem := refusal(report, datasources)):
                continue
            refused.add(report.id)
            shared = shared_sources_of(reports_dir) if shared is None else shared
            if report.sources and report.sources == shared:  # the same for each of them: said once, of their file
                file, unshared = str(Path(reports_dir) / snippets.SOURCES), [*unshared, report.id]
                left = f" (not loaded without it: {', '.join(unshared)})"
                own = [Said(p + left, p.path[1:], p.allowed) for p in getattr(problem, "parts", ()) or (under("", problem),)]
                errors[file] = Said(f"{file}: {problem}{left}", parts=own)
            else:
                errors[report.id] = under(f"report {report.id!r}: ", problem)
        return cls({k: r if r.sources else _offered(r, datasources[r.datasource]) for k, r in reports.items()
                    if k not in refused}, errors, datasources, {k: r.path for k, r in reports.items()}, datasources_file)

    def told(self, lang: str) -> Workspace:
        """The same reports, their texts in ``lang`` (``Report.told``). Another workspace, made once a language: this one,
        which readers of every language share, does not change."""
        if not any(r.translations for r in self.reports.values()):
            return self
        if lang not in self._told:
            self._told[lang] = Workspace({k: r.told(lang) for k, r in self.reports.items()}, self.errors, self.datasources, self.files,
                                          self.datasources_file)
        return self._told[lang]

    def file_of(self, key: str | None) -> str | None:
        """The file behind an error key: a report id, a file that did not load, or None."""
        if key is None:
            return None
        return self.files.get(key) or (key if Path(key).suffix in (".yml", ".yaml") else None)

    def url(self, report: Report) -> str | dict[str, str | ApiSource]:
        """The report's datasource, with the versions of the data its results depend on; with ``sources``, each one's, by its table
        name. For ``query.place``."""
        return source_urls(report, self.datasources) if report.sources else _watched(report, self.datasources[report.datasource])

    def list_url(self, report: Report, name: str) -> str | None:
        """Where a list of ``report`` on the datasource ``name``, not the report's, is read: with that datasource's version, as the report's
        says nothing of it. None: it is no database, or not there."""
        url = self.datasources.get(name)
        if not isinstance(url, str) or report.version is NO_VERSION:
            return url if isinstance(url, str) else None
        own, limit = getattr(url, "version", None), getattr(url, "timeout", None)
        if own:
            return LimitedUrl(url, limit, watched=(own,), zone=report.time_zone)
        return LimitedUrl(url, limit, brief=True) if watched_by(self.url(report)) else url
