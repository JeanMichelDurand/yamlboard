"""The ``yamlboard`` logger: one record per statement run, with its run id and its SQL (see ``engine.run``).

Logging is compulsory for the apps. ``setup()`` writes a rotating file in the log directory: ``logs/`` under
the working directory, or ``YAMLBOARD_LOG_DIR`` (``yamlboard run|dev --log-dir``). The board writes
``yamlboard.log``, the dev app ``yamlboard-dev.log``: two processes never rotate the same file. Records go to
stderr too. The directory ``-`` (``STDOUT``) means no file: the records go to standard output alone, for a container
whose platform collects it, and for replicas, which cannot share a rotating file. ``YAMLBOARD_LOG_LEVEL`` sets the
level (default ``INFO``; ``WARNING`` keeps only the failed runs). An app whose log directory is not writable, or
whose standard output is closed when the log goes there, does not start: ``check_dir`` and ``check_stdout`` raise
``LogDirError``.

A record logged inside ``context(...)`` carries its fields between the logger's name and the message, as
``[key=value ...]``, values percent-encoded (``FIELDS`` sets the order): who reads (the ID token's ``sub``, ``tid``
on Microsoft Entra ID, the email only when the provider vouches for it), which report and which view. A record
logged outside any context carries none, as before 1.3. ``read`` parses the files back: ``yamlboard log``.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
import traceback
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

LOGGER = "yamlboard"
FORMAT = "%(asctime)s %(levelname)s %(name)s%(context)s %(message)s"
FIELDS = ("sub", "tid", "email", "report", "view", "dashboard")  # a record's context, in this order
DEFAULT_DIR = "logs"
STDOUT = "-"  # the log directory that means standard output, no file
# Held for a whole record there, and for a whole line of the audit trail (audit.write). Re-entrant, as the lock of
# logging's own handlers: formatting a record can log another.
STDOUT_LOCK = threading.RLock()
MAX_BYTES = 10 * 1024 * 1024
BACKUPS = 5


_LINE_END = re.compile(r"\r\n?|\n")
_DATED = re.compile(r"^\d{4}-\d{2}-\d{2}")
_CONTEXT: ContextVar[Mapping[str, str] | None] = ContextVar("yamlboard_log_context", default=None)
_RUNS: ContextVar[list[str] | None] = ContextVar("yamlboard_log_runs", default=None)


@contextmanager
def context(**fields: Any) -> Iterator[None]:
    """The records logged in the block, in this thread, carry ``fields`` over the enclosing context's. A None or
    empty value leaves the enclosing one. A thread pool does not copy the context: a worker opens its own."""
    token = _CONTEXT.set({**(_CONTEXT.get() or {}), **{k: str(v) for k, v in fields.items() if v not in (None, "")}})
    try:
        yield
    finally:
        _CONTEXT.reset(token)


def current() -> dict[str, str]:
    """The fields of the current context, as ``context`` was given them."""
    return dict(_CONTEXT.get() or {})


def reader_fields(claims: Mapping[str, Any] | None, email: str | None = None) -> dict[str, str]:
    """What the log keeps of a signed-in reader's ID-token ``claims``: the subject (``sub``, stable per provider
    and app), the Entra ID tenant (``tid``), and ``email``, the one ``access.reader`` trusts (verified by the
    provider), never the claims' own. None: nobody is signed in, nothing."""
    if not claims:
        return {}
    out = {"sub": str(claims["sub"])} if claims.get("sub") else {}
    if claims.get("tid"):
        out["tid"] = str(claims["tid"])
    if email:
        out["email"] = email
    return out


def ran(run_id: str) -> None:
    """``engine.run`` ran ``run_id`` on the database (``watch_runs``)."""
    if (runs := _RUNS.get()) is not None:
        runs.append(run_id)


@contextmanager
def watch_runs() -> Iterator[list[str]]:
    """The ids of the runs started on the database in the block: a result whose run is not among them came from
    the cache (``served``)."""
    runs: list[str] = []
    token = _RUNS.set(runs)
    try:
        yield runs
    finally:
        _RUNS.reset(token)


def served(run_id: str | None, fresh: list[str]) -> bool:
    """Whether the cache served the result of run ``run_id``, not the database: logged then, with the reader."""
    if not run_id or run_id in fresh:
        return False
    logging.getLogger(LOGGER).info("run %s served from the cache", run_id)
    return True


def _encode(fields: Mapping[str, str]) -> str:
    keys = [k for k in FIELDS if k in fields] + sorted(set(fields) - set(FIELDS))
    return " [" + " ".join(f"{k}={quote(fields[k], safe='@:._-/+')}" for k in keys) + "]" if keys else ""


class _Context(logging.Filter):
    """Puts the record's context in ``%(context)s``."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.context = _encode(_CONTEXT.get() or {})
        return True


class LogDirError(RuntimeError):
    """The log directory cannot be created or written to."""


def to_stdout(path: str | os.PathLike[str] | None = None) -> bool:
    """Whether the log directory (``path``, else ``YAMLBOARD_LOG_DIR``) is ``-``: standard output, no file."""
    return str(path or os.environ.get("YAMLBOARD_LOG_DIR") or DEFAULT_DIR) == STDOUT


def check_stdout() -> None:
    """Standard output is open: without it the records would go to stderr, or nowhere."""
    if sys.stdout is None:
        raise LogDirError("the log goes to standard output ('-'), which is closed")


def log_dir(path: str | os.PathLike[str] | None = None) -> Path:
    """``path``, else ``YAMLBOARD_LOG_DIR``, else ``logs/`` in the working directory; absolute."""
    return Path(path or os.environ.get("YAMLBOARD_LOG_DIR") or DEFAULT_DIR).expanduser().resolve()


def check_dir(path: str | os.PathLike[str] | None = None, filename: str = "yamlboard.log") -> Path:
    """The log directory, created if missing, once a log file in it is known to be writable.

    Checks the permissions, then opens the file for appending, writing nothing: ``os.access`` alone can be
    wrong (a read-only mount, ACLs), opening the file cannot.
    """
    d = log_dir(path)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise LogDirError(f"cannot create the log directory {d}: {e.strerror or e}") from e
    if not d.is_dir():
        raise LogDirError(f"the log directory {d} is not a directory")
    if not os.access(d, os.W_OK | os.X_OK):
        raise LogDirError(f"no write permission on the log directory {d}")
    try:
        with (d / filename).open("a", encoding="utf-8"):
            pass
    except OSError as e:
        raise LogDirError(f"cannot write {d / filename}: {e.strerror or e}") from e
    return d


class _Formatter(logging.Formatter):
    """yamlboard's format, its time in UTC with its offset (``2026-12-23T11:21:04.123+00:00``). A line after a
    record's first that starts like a record (a date) is indented: text a reader controls (a database error quoting a
    value) cannot pass for a run of someone else's in ``read``. A carriage return ends a line too, as for whatever
    reads the log with universal newlines."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds")

    def format(self, record: logging.LogRecord) -> str:
        first, *rest = _LINE_END.split(super().format(record))
        return "\n".join([first, *("  " + line if _DATED.match(line) else line for line in rest)])


class _Stdout(logging.StreamHandler):
    """Records on standard output, each written whole and flushed before the audit trail writes there too."""

    def emit(self, record: logging.LogRecord) -> None:
        with STDOUT_LOCK:
            super().emit(record)


def prepare(handler: logging.Handler) -> logging.Handler:
    """``handler`` writing yamlboard's format, each record's context included."""
    handler.setFormatter(_Formatter(FORMAT))
    handler.addFilter(_Context())
    return handler


# Who runs the pages and may log an error of theirs: Streamlit, its server, and asyncio under both.
_PAGES_RUNNERS = ("streamlit", "uvicorn", "asyncio")
# Settings and sign-in: the text of their errors is what an administrator needs, and holds no cell. Of a secrets file that
# does not parse, Streamlit logs tomllib's error (1.68 on; nothing before): it can quote the name of a key or of a table,
# never a value.
_NO_CELL = ("streamlit.config", "streamlit.web.bootstrap", "streamlit.auth_util", "streamlit.runtime.secrets",
            "streamlit.web.server.starlette.starlette_auth_routes")


def _named(e: BaseException) -> str:
    return f"{type(e).__name__} (its text is left out: it can quote the data)"


def _trace(e: BaseException) -> str:
    """``e`` and what led to it, in the order ``traceback`` prints them: of each, its class and the lines of code it went
    through, never its text nor its notes."""
    parts: list[str] = []
    seen: set[int] = set()
    at: BaseException | None = e
    while at is not None and id(at) not in seen:  # a chain can come back on itself
        seen.add(id(at))
        parts += [_named(at) + "\n", *reversed(traceback.format_tb(at.__traceback__)), "Traceback (most recent call last):\n"]
        if at.__cause__ is not None:
            at, link = at.__cause__, "The above exception was the direct cause of the following exception:"
        elif not at.__suppress_context__:
            at, link = at.__context__, "During handling of the above exception, another exception occurred:"
        else:
            at = None
        if at is not None and id(at) not in seen:
            parts.append(f"\n{link}\n\n")
    return "".join(reversed(parts)).rstrip("\n")


def without_data() -> None:
    """From now on the records of ``_PAGES_RUNNERS`` hold no text of an exception, only its class and the lines of code
    it went through: pandas and Arrow quote a cell in theirs, and Streamlit logs them on standard error, at INFO too.

    Done where records are made, not by a filter: a logger's filter serves that logger alone, Streamlit has one per
    module, made as the module loads, and it changes their handlers when its settings do.

    Not covered: what Python prints itself, with its text, past the loggers: an error nobody caught in a thread, and
    ``warnings.warn``. Of our threads whose errors nobody reads, only the storage's purge runs SQL (``store_pg``), and none
    of a report; the others are timers, which stop a statement or a connection and free loaded sources."""
    make = logging.getLogRecordFactory()
    if getattr(make, "without_data", False):
        return

    def record(name: str, *args: Any, **kwargs: Any) -> logging.LogRecord:
        out = make(name, *args, **kwargs)
        # No name: ``logging.makeLogRecord``, whatever program calls it.
        if str(name or "").partition(".")[0] not in _PAGES_RUNNERS or name in _NO_CELL:
            return out
        if isinstance(out.msg, BaseException):
            out.msg, out.args = "%s", (out.msg,)
        if isinstance(out.args, tuple):
            out.args = tuple(_named(a) if isinstance(a, BaseException) else a for a in out.args)
        if out.exc_info and (e := out.exc_info[1]) is not None:
            if name == "asyncio":  # its message shows the task, and the task its error
                out.msg, out.args = "An asyncio task or callback failed", ()
            out.exc_text = _trace(e)
            out.exc_info = None
        return out

    record.without_data = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(record)


def setup(filename: str = "yamlboard.log", stderr: bool = True) -> logging.Logger:
    """Configure the logger once per process: Streamlit reruns the app script, which calls this every time.
    ``stderr`` False: the file only (``yamlboard export``, whose scheduler mails what reaches stderr). With the log on
    standard output (``to_stdout``), neither a file nor stderr."""
    without_data()
    log = logging.getLogger(LOGGER)
    if getattr(log, "_yamlboard_setup", False):
        return log
    where: Path | str
    handlers: list[logging.Handler]
    if to_stdout():
        check_stdout()
        where = "standard output"
        if hasattr(sys.stdout, "reconfigure"):  # as stderr: a character the terminal lacks does not lose the record
            sys.stdout.reconfigure(errors="backslashreplace")
        handlers = [_Stdout(sys.stdout)]
    else:
        where = check_dir(filename=filename) / filename
        handlers = [
            RotatingFileHandler(where, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8"),
            *([logging.StreamHandler(sys.stderr)] if stderr else []),
        ]
    log.setLevel(os.environ.get("YAMLBOARD_LOG_LEVEL", "INFO").upper())
    log.propagate = False  # not twice through Streamlit's own root handler
    for h in handlers:
        log.addHandler(prepare(h))
    log._yamlboard_setup = True  # type: ignore[attr-defined]
    log.info("logging to %s", where)
    return log


# --- reading the log back: ``yamlboard log`` -------------------------------------------------------------------

# A record's head: its time in UTC with an offset (1.3 on), or asctime's local time (``2026-12-01 09:00:01,000``).
_HEAD = re.compile(r"^(?P<time>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}[.,]\d{3}(?:Z|[+-]\d{2}:\d{2})?) (?P<level>[A-Z]+) "
                   + re.escape(LOGGER) + r"(?: \[(?P<context>[^\]]*)\])? (?P<message>.*)$")
_RUN = re.compile(r"^run (?P<id>[0-9a-f-]{36})(?P<rest>.*)$")
_DONE = re.compile(r"^: (?P<rows>\d+) rows in (?P<seconds>[\d.]+) s$")
_CANCELLED = re.compile(r"^ cancelled after (?P<seconds>[\d.]+) s$")
_FAILED = re.compile(r"^ failed after (?P<seconds>[\d.]+) s: (?P<error>.*)$")


@dataclass
class Run:
    """One run of a statement as the log tells it, or one result the cache served (``outcome`` ``cached``)."""

    time: datetime  # when it started, in UTC
    run_id: str
    fields: dict[str, str] = field(default_factory=dict)
    outcome: str = "unfinished"  # ok, failed, cancelled, dropped, cached; unfinished: no end in the files read
    rows: int | None = None
    seconds: float | None = None
    error: str = ""

    @property
    def reader(self) -> str:
        """Who read it; ``(prepared)``: nobody, the board read it ahead (``prepare``)."""
        return self.fields.get("email") or self.fields.get("sub") or ("(prepared)" if self.fields.get("prepared") else "")


def _when(text: str) -> datetime:
    """A record's time in UTC. One without an offset is asctime's, before 1.3: the local time of the machine that
    wrote it, taken as this machine's."""
    at = datetime.fromisoformat(text.replace(",", ".").replace("Z", "+00:00"))
    return (at if at.tzinfo else at.astimezone()).astimezone(timezone.utc)


def _decode(text: str | None) -> dict[str, str]:
    out = {}
    for pair in (text or "").split():
        key, _, value = pair.partition("=")
        out[key] = unquote(value)
    return out


def log_files(directory: str | os.PathLike[str], filename: str = "yamlboard.log") -> list[Path]:
    """The rotated set of ``filename`` in ``directory``, oldest first: ``.5`` … ``.1``, then the live file."""
    d = Path(directory)
    rotated = sorted(d.glob(f"{filename}.*"), key=lambda p: -int(p.suffix[1:]) if p.suffix[1:].isdigit() else 0)
    return [p for p in rotated if p.suffix[1:].isdigit()] + ([d / filename] if (d / filename).is_file() else [])


def read(files: list[Path]) -> list[Run]:
    """The runs the log ``files`` record, in the order they started: one per ``run <id> on``, its end (rows,
    failure, drop) joined by id, plus one per result the cache served. Lines that are not record heads (the SQL,
    the binds) and records about anything else are skipped."""

    def lines() -> Iterator[str]:
        for path in files:
            # A lone \r is not a line end: in a log written before 1.10 it can come from a reader's value.
            with path.open(encoding="utf-8", errors="replace", newline="\n") as f:
                yield from f

    return _read_lines(lines())


def _read_lines(lines: Iterable[str]) -> list[Run]:
    runs: dict[str, Run] = {}
    out: list[Run] = []
    for line in lines:
        head = _HEAD.match(line.rstrip("\r\n"))
        if not head or not (run := _RUN.match(head["message"])):
            continue
        at = _when(head["time"])
        rid, rest = run["id"], run["rest"]
        if rest.startswith(" on "):
            runs[rid] = Run(at, rid, _decode(head["context"]))
            out.append(runs[rid])
        elif rest == " served from the cache":
            out.append(Run(at, rid, _decode(head["context"]), outcome="cached"))
        elif failed := _FAILED.match(rest):  # its start may be missing: YAMLBOARD_LOG_LEVEL=WARNING, or rotated out
            if (r := runs.get(rid)) is None:
                r = runs[rid] = Run(at, rid, _decode(head["context"]))
                out.append(r)
            r.outcome, r.seconds, r.error = "failed", float(failed["seconds"]), failed["error"]
        elif (r := runs.get(rid)) is None:
            continue  # its start is in an older file than those read
        elif done := _DONE.match(rest):
            r.outcome, r.rows, r.seconds = "ok", int(done["rows"]), float(done["seconds"])
        elif cancelled := _CANCELLED.match(rest):
            r.outcome, r.seconds = "cancelled", float(cancelled["seconds"])
        elif rest.startswith(" dropped"):
            r.outcome = "dropped"
    return out


def read_stream(lines: Iterable[str]) -> list[Run]:
    """``read`` on lines already collected (standard input: ``kubectl logs … | yamlboard log --log-dir -``), in the
    order the runs started even when several replicas' logs come one after the other."""
    return sorted(_read_lines(lines), key=lambda r: r.time)


def read_text(text: str) -> list[Run]:
    """``read`` on log text rather than files."""
    return _read_lines(text.split("\n"))
