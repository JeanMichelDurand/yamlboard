"""Where a report's statements run: its datasource, or for a report with ``sources``, an in-memory DuckDB that holds
the rows of each one, a database's or an API's (docs/design/sources.md).

``engine_at`` gives the engine of either, from what ``query.place`` made. A joined report's rows are loaded once and
reused while they are fresh: one load per set of source statements and values, a signed-in reader's values included,
each in a DuckDB database of its own. The rest of yamlboard runs its statements on it as on any DuckDB.
"""

from __future__ import annotations

import copy
import gc
import hashlib
import json
import logging
import os
import re
import threading
import time
import typing
import weakref
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock
from decimal import Decimal
from typing import Any
from uuid import UUID

import duckdb
import pyarrow as pa  # not in lite, which leaves this module out
import pyarrow.compute as pc
from duckdb_engine import ConnectionWrapper
from sqlalchemy import Connection, Engine, TextClause, create_engine
from sqlalchemy.pool import QueuePool

from yamlboard import metrics, rest, running
from yamlboard.dialects import Dialect, for_name
from yamlboard.engine import (
    Cancelled,
    SourceError,
    SourceSetupError,
    _remember_secrets,
    abandoned_when,
    call,
    check_wanted,
    deadline,
    describe,
    dialect_of,
    engine_for,
    error_text,
    execute,
    expand_env,
    limit_statements,
    read_at,
    redact,
)
from yamlboard.query import READER_BIND, ApiQuery, Joined, Place, SourceQuery, Statement
from yamlboard.said import Said, found_in, hushed, under
from yamlboard.schema import READER_PREFIX, FieldType
from yamlboard.times import parse_date, parse_timestamp

log = logging.getLogger("yamlboard")

# A source's limits are the most it loads: past one, the report fails. Measured 2026-12-29 from a PostgreSQL on the same
# machine (Python 3.10, DuckDB 1.5.6), a load and what the process grew by: 200,000 rows (`schema.SOURCE_ROWS`) of 4
# columns, 9 MB, 0.8 s and 62 MB; of 12 columns, 50 MB, 1.2 s and 204 MB; of 24, 113 MB, 2.2 s and 369 MB. A group-by
# on any of them took under 30 ms. Bytes are what Arrow counts.
MAX_BYTES = 100_000_000
_SHOWN, _NEAR_CUT = 1_000, 3_000  # characters of a value of an API's that an error is made from, and those it drops
REPORT_BYTES = 300_000_000  # of one report's sources together: it may declare any number of them
KEPT_BYTES = 300_000_000  # of every load kept, whoever asked: past it, the least recently used are let go
SERVES = 10  # seconds a load serves at least once it is there: the statements of one page, or of one command. One there
#              or asked for within them is never let go for its size: pages in turn would load again at each statement
_BATCH_ROWS = 10_000
_FETCH_ROWS = 1_000  # at a time from a driver, which hands over a whole batch before its size is known
_BATCH_BYTES = 4_000_000


# --- the engine of a place ---------------------------------------------------


def dialect_at(place: Place) -> Dialect:
    """The dialect of the statements that run there. Loads nothing."""
    return for_name("duckdb") if isinstance(place, Joined) else dialect_of(engine_for(place))


def engine_at(place: Place) -> Engine:
    """The engine to run a report's statements on. For a joined report, its sources are loaded first, unless a load
    of the same statements and values is still fresh: until its cache's slot ends, and for ``SERVES`` seconds at least,
    or a load slower than what is left of the slot would be made again for each statement of a page. Past its slot it
    serves only if nobody refreshed since it began: they have seen newer rows. Threads that ask for the same one wait
    for a single load, and share its failure (``SourceError``). ``place.under``: the versions of the data, in place of the slot; the
    loads of an older one are let go."""
    if isinstance(place, str):
        return engine_for(place)
    check_wanted("a load of sources")
    under = place.under
    seconds, slot, refreshed = (under.seconds, 0, 0) if under else place.slot or (0, 0, 0)
    key = (seconds, refreshed, *named(place), under and (under.numbers, under.from_ready, under.day))
    with _LOCK:
        now = time.time()
        late = under is not None and _moved(dict(under.numbers), now)
        load = _LOADS.pop(key, None)
        # One that is being made has one more who waits for it, unless all had left: it is being stopped, and is made again.
        left = load is not None and not load.done.is_set() and not running.wait_for(load.question)
        stale = load is not None and (left or (load.engine is not None and load.until <= now)
                                      or (load.slot < slot and load.began < _refreshed) or (under and load.began < under.after / 1e9))
        mine = load is None or stale
        if mine:
            load = _Load(slot, now, question=running.part(), numbers=dict(under.numbers) if under else {})
            running.wait_for(load.question)
        load.asked = now
        _LOADS[key] = load  # the last asked for is the last evicted
        freed = _drop() or stale
    if freed:
        gc.collect()  # an engine is in reference cycles: its database would keep its memory until a later pass
    if not mine:
        load.done.wait()
        if load.engine is None:
            raise _again(load.error)
        return load.engine
    try:
        # Not dropped half way when the page is gone: a rerun of the page asks for the same rows.
        with abandoned_when(threading.Event()), running.making(load.question):
            engine, load.size = _load(place)
        load.asked = time.time()
        read_at(engine, load.began, load.asked)
        ends = (slot + 1) * seconds if under is None else 0 if late else (load.asked if under.from_ready else load.began) + seconds
        load.until = max(ends, load.asked + SERVES)
        load.engine = engine
        return engine
    except Exception as e:
        load.error = _again(e)  # not `e`: it leads to its frames, they to this load, and all to the rows read so far
        raise
    finally:
        with _LOCK:
            if load.engine is None and _LOADS.get(key) is load:
                del _LOADS[key]
            freed = _drop()
        load.done.set()
        if freed:
            gc.collect()


def named(place: Joined) -> tuple[Any, ...]:
    """What tells its rows from any others: every statement with its values, and where each is asked. An API's ``identity``, in the first,
    counts its variables already."""
    return *place.key, *(_address(s.url) for s in place.sources if isinstance(s, SourceQuery))


def _moved(numbers: dict[Any, int], now: float) -> bool:
    """Newer ``numbers`` are known: the loads under an older one serve the pages that use them, and no longer. Whether these are older
    themselves. Under ``_LOCK``."""
    for v, n in numbers.items():
        if n > _latest.get(v, 0):
            _latest[v] = n
            for load in _LOADS.values():
                if load.numbers.get(v, n) < n and load.engine is not None:
                    load.until = min(load.until, max(now, load.asked + SERVES))
    return any(n < _latest[v] for v, n in numbers.items())


def _again(error: Exception | None) -> Exception:
    """The failure of a load for another thread that waited for it: an exception of its own, as a raise changes one,
    without its traceback."""
    if error is None:
        return SourceError("the sources' load was interrupted")
    try:
        return copy.copy(error)  # with its run_id
    except Exception:  # noqa: BLE001 — a driver's that is not made from its arguments
        return SourceError(str(error))


def refreshed_at(when: int) -> None:
    """A reader asked for new rows, at this time (ns, ``board.refresh``)."""
    global _refreshed
    with _LOCK:
        _refreshed = max(_refreshed, when / 1e9)


_SALT = os.urandom(32)


def _address(url: str) -> bytes:
    """What tells the database a URL leads to from that of the same URL when a ``${VAR}`` had another value: a keyed
    hash, so that no password is kept or shown. And its ``timeout``."""
    try:
        full = expand_env(url)
    except ValueError:  # no value: the load says so
        return b""
    full += f"\0{getattr(url, 'timeout', None)}"
    return hashlib.blake2b(full.encode(), key=_SALT, digest_size=32).digest()


def address_of(url: str) -> bytes:
    """One datasource's, for who keeps what it said: the same for the same database, whatever its ``timeout``."""
    return _address(str(url))


def forget() -> None:
    """Drop every load, and the last refresh. For tests."""
    global _refreshed
    with _LOCK:
        _LOADS.clear()
        _latest.clear()
        _refreshed = 0.0
    gc.collect()


@dataclass
class _Load:
    slot: int  # of whoever started it
    began: float
    asked: float = 0.0  # when it was last asked for, or became ready
    done: threading.Event = field(default_factory=threading.Event)
    engine: Engine | None = None  # None: loading, or failed
    error: Exception | None = None
    size: int = 0  # bytes, as Arrow counts them
    until: float = 0.0
    question: Any = None  # who waits for it while it is made (``running.part``)
    numbers: dict[Any, int] = field(default_factory=dict)  # ``query.Under``'s


_LOADS: dict[tuple[Any, ...], _Load] = {}  # by exact value, never by hash alone; the oldest asked for first
_LOCK = threading.Lock()
_latest: dict[Any, int] = {}  # the last number known of each version (``query.Under``)
_refreshed = 0.0  # when any reader last asked for new rows
_sweep: threading.Timer | None = None


def _drop() -> bool:
    """Forget the loads that are no longer fresh, then the least recently used past ``KEPT_BYTES``, but none in use in
    the last ``SERVES`` seconds: over the limit, look again after them. Whether any was; a statement still running
    on one keeps it alive. Under ``_LOCK``."""
    global _sweep
    now, before = time.time(), len(_LOADS)
    total = sum(v.size for v in _LOADS.values() if v.engine is not None)
    for k in list(_LOADS):
        v = _LOADS[k]
        if v.engine is not None and (v.until <= now or (total > KEPT_BYTES and now - v.asked >= SERVES)):
            del _LOADS[k]
            total -= v.size
    if total > KEPT_BYTES and _sweep is None:
        _sweep = threading.Timer(SERVES, _look_again)
        _sweep.daemon = True
        _sweep.start()
    return len(_LOADS) < before


def _look_again() -> None:
    global _sweep
    with _LOCK:
        _sweep = None
        freed = _drop()
    if freed:
        gc.collect()


def notes_of(engine: Engine) -> list[str]:
    """What the author of a joined report should look at though its rows are loaded: an API's paging that may be
    wrong, a column no row has."""
    return _NOTES.get(engine, [])


_NOTES: weakref.WeakKeyDictionary[Engine, list[str]] = weakref.WeakKeyDictionary()


# --- loading -----------------------------------------------------------------


def _load(place: Joined) -> tuple[Engine, int]:
    """A DuckDB engine on the rows of every source, and their size."""
    root = duckdb.connect(":memory:")
    size, runs, notes = 0, [], []
    for s in place.sources:
        if running.unwanted():
            raise Cancelled
        table, run_id = _load_source(s, notes)
        size += table.nbytes
        if size > REPORT_BYTES:
            raise SourceError(f"the sources hold more than {REPORT_BYTES // 1_000_000:,} MB together at source "
                              f"{s.name!r}, the limit of a report: select fewer columns, aggregate or filter in each source")
        runs.append(f"{s.name} (run {run_id})")
        root.register("yb_rows", table)
        root.execute(f'CREATE TABLE "{s.name}" AS SELECT * FROM yb_rows')
        root.unregister("yb_rows")
    # From here the report's SQL runs: it reads the tables above and nothing else. No Python variable, file, extension
    # or network, and nothing written: too large a sort fails rather than spill a reader's rows to the disk.
    for setting in ("TimeZone = 'UTC'", "python_enable_replacements = false", "temp_directory = ''",
                    "enable_external_access = false", "lock_configuration = true"):
        root.execute(f"SET GLOBAL {setting}")
    opening = threading.Lock()

    def connection() -> ConnectionWrapper:
        with opening:
            return ConnectionWrapper(root.cursor())  # a connection of its own to the same database

    # As many connections as threads, as for any in-memory DuckDB (``engine._engine``).
    engine = create_engine("duckdb:///:memory:", hide_parameters=True, creator=connection, poolclass=QueuePool, max_overflow=-1)
    describe(engine, f"duckdb joining {', '.join(runs)}",
             any(k.startswith((READER_BIND, READER_PREFIX)) for s in place.sources for k in dict(s.binds)))
    # The join is no datasource: the longest limit of those it reads, if one has any.
    if limit := max((getattr(s.url, "timeout", None) or 0 for s in place.sources if isinstance(s, SourceQuery)), default=0):
        limit_statements(engine, limit)
    _NOTES[engine] = notes
    return engine, size


def _load_source(s: SourceQuery | ApiQuery, notes: list[str]) -> tuple[pa.Table, str]:
    """One source's rows, and its run's id. ``SourceError``, which names the source, whatever fails. ``notes`` takes
    what its author should look at."""
    def fail(message: str, e: Exception | None = None, kind: type[SourceError] = SourceError) -> SourceError:
        where = f"source {s.name!r} (datasource {s.datasource!r}): "
        error = kind(where + message)
        if run_id := getattr(e, "run_id", None):
            error.run_id = run_id  # type: ignore[attr-defined]
            error.for_log = where + getattr(e, "for_log", message)  # type: ignore[attr-defined]
        if isinstance(e, BadRows):
            bare = said.bare if (said := found_in(e)) else message
        else:
            bare = getattr(e, "without_data", None) or hushed(message)
            if isinstance(e, rest.RestError) and not isinstance(e, rest.SetupError):
                bare = _without_numbers(hushed(bare))
        error.without_data = where + bare  # type: ignore[attr-defined]
        error.source = s.name  # type: ignore[attr-defined]
        return error

    def read(con: Connection, sql: TextClause, binds: dict[str, Any]) -> pa.Table:
        in_time = deadline(con.engine)
        with con.execution_options(stream_results=True).execute(sql, binds) as result:
            description = result.cursor.description or ()
            _refuse_lost_zones(con.engine.dialect.name, description)
            described = _described(con.engine.dialect.name, description)
            rows = Rows(list(result.keys()), dict(s.types), described, s.max_rows)
            size, widest = 1, 1  # from one row up: how wide the rows are is known only once some are read
            while batch := result.fetchmany(size):
                before = rows.nbytes
                rows.add(batch)
                in_time()
                widest = max(widest, (rows.nbytes - before) // len(batch))
                size = max(1, min(size * 10, _FETCH_ROWS, _BATCH_BYTES // widest))
            return rows.table()

    if isinstance(s, ApiQuery):
        try:
            return _ask_api(s, notes)
        except Exception as e:  # noqa: BLE001 — as below: whatever it is, it is this source's error
            text = redact(str(e)) if isinstance(e, BadRows | rest.RestError) else error_text(e)
            raise fail(text, e, SourceSetupError if isinstance(e, rest.SetupError) else SourceError) from None
    try:
        engine = engine_for(s.url)
    except Exception as e:  # noqa: BLE001 — nothing was connected to: what is written is wrong, or a driver is missing
        raise fail(error_text(e), kind=SourceSetupError) from None
    try:
        # One row past the limit tells a source at its limit from one that goes past it.
        limit = dialect_of(engine).limit(s.max_rows + 1)
        with metrics.source(s.datasource):
            return execute(engine, Statement(f"SELECT * FROM (\n{s.sql}\n) yb_src {limit}", dict(s.binds)), read)
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001 — a driver raises its own: all reach the reader as this source's error
        text = str(e) if isinstance(e, BadRows) else error_text(e)
        raise fail(text, e) from None


def _without_numbers(said: str) -> str:
    """A message on an API's answer for an answer in JSON: a count or a total can be any number of the answer. The status stays."""
    return re.sub(r"(?<!answered )(?<![\w`.])\d[\d,.]*(?!\w)", "…", said)


def _ask_api(s: ApiQuery, notes: list[str]) -> tuple[pa.Table, str]:
    """The rows of an API's answer, and the run's id."""
    _remember_secrets(s.source)
    declared = s.request.columns or {}
    binds, said = dict(s.binds), []
    # A reader without a value sees no row, as with SQL's `IN (NULL)`: the request, which would then lack its
    # condition, is not sent.
    nobody = any(k.startswith(READER_PREFIX) and all(v is None or v == "" for v in values)
                 for k, values in binds.items())

    def read() -> pa.Table:
        rows = [] if nobody else rest.fetch(s.source, s.request, binds, max_rows=s.max_rows, max_bytes=MAX_BYTES,
                                            notes=said)
        if not rows and not s.types and not declared:
            raise BadRows("no row, so no column: name the columns in the request's `fields`")
        if rows and (absent := [n for n, _ in s.types if n not in rows[0]]):
            said.append(Said(f"no row has {', '.join(absent)}, named in `types`: empty", bare="no row has a column that `types` names: empty"))
        return from_dicts(rows, dict(s.types), s.max_rows, known=declared, shown=shown)

    def shown(text: str) -> str:
        # Only the start is looked at: every secret of every API is looked for, in seconds when the text is long. A
        # secret that the cut halves is not recognised, so what comes out near the cut is left out: it can be that half.
        margin = max(_NEAR_CUT, 4 * max(map(len, (*readers, *secrets, *rest.held())), default=0))
        cut = len(text) > margin + _SHOWN
        out = rest.quoted(redact(rest.hide(text[:margin + _SHOWN], long)), readers, secrets)
        if out is not None and cut:
            out = out[:max(0, len(out) - margin)]
        return out if out or not text else "<left out>"

    readers = rest.reader_values(binds)
    secrets = {value: label for value, (label, _) in s.source.secrets.items()}  # the short and the common ones too
    long = {v: label for v, label in secrets.items() if len(v) >= rest.SHORT}
    with metrics.source(s.datasource):
        out = call(f"the API {s.datasource}", rest.written(s.request), binds, read)
    notes += [under(f"source {s.name!r}: ", Said(redact(n), bare=_without_numbers(redact(getattr(n, "bare", n))))) for n in said]
    return out


# --- rows to typed columns ---------------------------------------------------


class BadRows(ValueError):
    """Rows that do not make a table: past a limit, or of a type that does not fit. Holds no secret."""


_TEXT, _INT, _FLOAT, _BOOL = pa.string(), pa.int64(), pa.float64(), pa.bool_()
_DAY, _INSTANT, _CLOCK, _SPAN, _BYTES = (pa.date32(), pa.timestamp("us"), pa.time64("us"), pa.duration("us"),
                                         pa.binary())
_DECLARED = {FieldType.STRING: _TEXT, FieldType.INTEGER: _INT, FieldType.NUMBER: _FLOAT, FieldType.BOOLEAN: _BOOL,
             FieldType.DATE: _DAY, FieldType.TIMESTAMP: _INSTANT}


def from_dicts(rows: Sequence[Mapping[str, Any]], types: Mapping[str, FieldType], max_rows: int,
               max_bytes: int | None = None, known: Mapping[str, str | None] | None = None,
               shown: Callable[[str], str] = str) -> pa.Table:
    """Rows as mappings (an API's records): a column per key of any row, NULL where a row lacks it, and per column of
    ``types`` and of ``known``, even with no row. For a source that is not SQL. No number is rounded: one that no column
    type holds as it is written is refused.

    ``known``: the columns whose values already have their type (a request's ``fields``), and that type, for when there
    is no value. ``shown``: a value or a name of the rows as an error may quote it."""
    known = known or {}
    names = list(dict.fromkeys([*known, *types, *(k for row in rows for k in row)]))
    out = Rows(names, types, [_OF_API[t] if (t := known.get(n)) else None for n in names], max_rows, max_bytes, exact=True)
    out.shown = shown
    out.labels = [n if n in known or n in types else shown(n) for n in names]
    for i in range(0, len(rows), _BATCH_ROWS):
        out.add([[row.get(n) for n in names] for row in rows[i:i + _BATCH_ROWS]])
    return out.table()


_OF_API = {t: _DECLARED[FieldType.NUMBER if t == "decimal" else FieldType(t)] for t in typing.get_args(rest.ColumnType)}


class Rows:
    """The rows of one source, added in batches and kept as typed columns (``table``). ``BadRows`` past a limit.

    ``exact``: no decimal is rounded. Without it, one with more digits than a column holds is, to 15 significant ones:
    what a database makes of 1/3. A whole number, or the whole part of one, never is."""

    def __init__(self, names: Sequence[str], types: Mapping[str, FieldType],
                 described: Sequence[pa.DataType | None], max_rows: int, max_bytes: int | None = None,
                 exact: bool = False) -> None:
        self.names, self.described = list(names), list(described)
        self.max_rows, self.max_bytes = max_rows, MAX_BYTES if max_bytes is None else max_bytes
        self.exact = exact
        self.labels = self.names  # in the errors, as `shown` gives what the rows hold (from_dicts)
        self.shown: Callable[[str], str] = str
        self.count = self.nbytes = 0
        if not self.names:
            raise BadRows("no column: write `types:` for the columns to have when there is no row")
        lower = [n.lower() for n in self.names]
        if dupes := sorted({n for n in lower if lower.count(n) > 1}):
            raise BadRows(Said(f"two columns named {', '.join(dupes)} (DuckDB ignores case): name each with AS",
                               bare="two columns have one name (DuckDB ignores case): name each with AS"))
        declared = {n.lower(): t for n, t in types.items()}
        if unknown := sorted(set(declared) - set(lower)):
            wrong = f"types: no such column: {', '.join(unknown)}"
            raise BadRows(Said(f"{wrong}; it has {', '.join(self.names)}", bare="types: a column that it names is not in the result"))
        self.declared = [declared.get(n) for n in lower]
        self.chunks: list[list[pa.Array]] = [[] for _ in self.names]
        self.kinds: list[set[str]] = [set() for _ in self.names]  # over every batch: rows in another order fail alike

    def add(self, rows: Sequence[Sequence[Any]]) -> None:
        self.count += len(rows)
        if self.count > self.max_rows:
            raise BadRows(f"more than {self.max_rows:,} rows, its limit: aggregate or filter in the source, "
                          "or raise its `max_rows`")
        for i, values in enumerate(zip(*rows, strict=True)):
            if (declared := self.declared[i]) is not None:
                values = [self._as(declared, v, i) for v in values]
            elif self.described[i] in (_DAY, _INSTANT):  # MySQL's "zero" date, which pymysql hands over as text
                values = [None if isinstance(v, str) and v.startswith("0000-00-00") else v for v in values]
            array = self._array(values, i)
            self.chunks[i].append(array)
            self.nbytes += array.nbytes
        if self.nbytes > self.max_bytes:
            size, what = f"more than {self.max_bytes // 1_000_000:,} MB", "the limit of a source: select fewer columns, aggregate or filter there"
            raise BadRows(Said(f"{size} at row {self.count:,}, {what}", bare=f"{size}, {what}"))

    def table(self) -> pa.Table:
        columns = []
        for i, chunks in enumerate(self.chunks):
            kind = pa.null()
            for t in dict.fromkeys(c.type for c in chunks):
                if (both := _both(kind, t)) is None:
                    raise self._mixed(i, {str(kind), str(t)})
                kind = both
            if pa.types.is_null(kind):
                known = self.declared[i]
                kind = _DECLARED[known] if known is not None else self.described[i] or _TEXT
            columns.append(pa.chunked_array([self._cast(c, kind, i) for c in chunks], type=kind))
        return pa.table(columns, names=self.names)

    def _cast(self, chunk: pa.Array, kind: pa.DataType, column: int) -> pa.Array:
        if chunk.type == kind:
            return chunk
        if kind == _FLOAT and not pa.types.is_null(chunk.type):
            return pa.array([self._float(v, column) for v in chunk.to_pylist()], _FLOAT)
        return pc.cast(chunk, kind)

    def _float(self, value: Any, column: int) -> float | None:
        """A number as a float, for a column whose other values are floats, or that no decimal type holds. ``BadRows``
        when that would change it."""
        if value is None or isinstance(value, float):
            return value
        if isinstance(value, Decimal) and not value.is_finite():
            return float(value)
        try:
            near = float(value)
        except OverflowError:
            near = float("inf")
        if near == value or isinstance(value, Decimal) and (
                Decimal(repr(near)) == value or not self.exact and abs(value) < 2**53):
            return near
        said = "{} would be rounded (more digits than its column holds, or beside floating-point values): cast it in the source, or " \
               "give the column the type string in `types:`"
        raise self._refused(column, said, self.shown(str(value))[:50])

    def _as(self, declared: FieldType, value: Any, column: int) -> Any:
        """``value`` as its declared type; an empty text is NULL but in a text column."""
        if value is None or (value == "" and declared is not FieldType.STRING):
            return None
        try:
            return _CONVERT[declared](value)
        except (ValueError, TypeError, ArithmeticError, LookupError):
            said = f"{{}} is not a {declared.value}" + (" with a time and a zone, or a day" if declared is FieldType.TIMESTAMP else "")
            raise self._refused(column, said, repr(self.shown(str(value))[:50])) from None

    def _refused(self, column: int, said: str, value: str) -> BadRows:
        return BadRows(Said(f"column {self.labels[column]!r}: " + said.format(value), bare=f"{self._plain(column)}: " + said.format("a value")))

    def _plain(self, column: int) -> str:
        """The column for an answer in JSON: its name can come from a cell, but for one that ``types`` names."""
        return f"column {self.names[column]!r}" if self.declared[column] is not None else f"column {column + 1}"

    def _array(self, values: Sequence[Any], column: int) -> pa.Array:
        kinds = {type(v) for v in values} - {type(None)}
        if not kinds:
            return pa.nulls(len(values))
        self.kinds[column] |= {_kind(k) for k in kinds}
        if len(self.kinds[column]) > 1:
            raise self._mixed(column, self.kinds[column])
        if kinds == {int}:
            with suppress(OverflowError, pa.ArrowInvalid):  # past 64 bits: MySQL's unsigned, a sum
                return pa.array(values, _INT)
        if kinds <= _NUMBERS:
            if float not in kinds and all(v is None or not isinstance(v, Decimal) or v.is_finite() for v in values):
                try:
                    array = pa.array([None if v is None else Decimal(v) for v in values])
                    if pa.types.is_decimal128(array.type):
                        return array
                except pa.ArrowInvalid:  # more digits than any decimal type
                    pass
            return pa.array([self._float(v, column) for v in values], _FLOAT)
        if all(issubclass(k, date) for k in kinds):  # a datetime is one
            if any(issubclass(k, datetime) for k in kinds):
                return pa.array([None if v is None else parse_timestamp(v) for v in values], _INSTANT)
            return pa.array(values, _DAY)
        for python, kind in ((bool, _BOOL), (str, _TEXT), (timedelta, _SPAN)):
            if all(issubclass(k, python) for k in kinds):
                return pa.array(values, kind)
        if all(issubclass(k, clock) for k in kinds) and all(v is None or v.tzinfo is None for v in values):
            return pa.array(values, _CLOCK)
        if kinds <= {bytes, bytearray, memoryview}:
            return pa.array([None if v is None else bytes(v) for v in values], _BYTES)
        return pa.array([None if v is None else _text(v) for v in values], _TEXT)

    def _mixed(self, column: int, kinds: Collection[str]) -> BadRows:
        said = f" mixes {' and '.join(sorted(kinds))}: cast it in the source, or give its type in `types:`"
        return BadRows(Said(f"column {self.labels[column]!r}" + said, bare=self._plain(column) + said))


_NUMBERS = {int, float, Decimal}


def _kind(python: type) -> str:
    """What values of a Python type are. A column holds one kind."""
    if python in _NUMBERS:
        return "numbers"
    for types, name in ((bool, "true or false"), (str, "texts"), (date, "dates"), (timedelta, "durations"),
                        (clock, "times"), ((bytes, bytearray, memoryview), "bytes")):
        if issubclass(python, types):  # type: ignore[arg-type]
            return name
    return "other values"  # nested ones, UUIDs


def _both(a: pa.DataType, b: pa.DataType) -> pa.DataType | None:
    """The type that holds the values of both without a loss of kind; None: there is none."""
    if a == b or pa.types.is_null(b):
        return a if not pa.types.is_decimal(a) or a.precision in (18, 38) else _decimal(a.precision - a.scale, a.scale)
    if pa.types.is_null(a):
        return _both(b, b)
    if {a, b} == {_DAY, _INSTANT}:
        return _INSTANT
    numbers = [t for t in (a, b) if t in (_INT, _FLOAT) or pa.types.is_decimal(t)]
    if len(numbers) < 2:
        return None
    if _FLOAT in numbers:
        return _FLOAT
    # an int64 holds 19 digits, and Arrow casts it only to a decimal that has room for them all
    whole = max(19 if t == _INT else t.precision - t.scale for t in numbers)
    return _decimal(whole, max(0 if t == _INT else t.scale for t in numbers))


def _decimal(whole: int, scale: int) -> pa.DataType:
    """One of two widths, so that a column keeps its type from one load to the next; past 38 digits, a float."""
    digits = whole + scale
    return pa.decimal128(18, scale) if digits <= 18 else pa.decimal128(38, scale) if digits <= 38 else _FLOAT


def _text(value: Any) -> str:
    """A value with no column type of its own: JSON for what is nested, else its text."""
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).decode()
    if isinstance(value, datetime):
        return value.isoformat() if value.tzinfo is None else value.astimezone(timezone.utc).isoformat()
    return value.isoformat() if isinstance(value, date | clock) else str(value)


def _number(value: Any) -> Any:
    if isinstance(value, str):
        return Decimal(value.strip())
    if isinstance(value, int | float | Decimal):
        return value
    raise TypeError


def _integer(value: Any) -> int:
    number = _number(value)
    if int(number) != number:
        raise ValueError
    return int(number)


def _boolean(value: Any) -> bool:
    if isinstance(value, str):
        value = {"true": True, "t": True, "1": True, "false": False, "f": False, "0": False}[value.strip().lower()]
    if value not in (0, 1):
        raise ValueError
    return bool(value)


def _day(value: Any) -> date:
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d[T ]00:00(:00(\.0+)?)?", value.strip()):
        value = value.strip()[:10]
    if isinstance(value, datetime) and value.time() != clock():
        raise ValueError
    if not isinstance(value, date | str):
        raise TypeError
    return parse_date(value)


def _instant(value: Any) -> datetime:
    """UTC. A text without a zone is refused, as everywhere in yamlboard, unless it is SQL's own form, with a space:
    what a database without a timestamp type (SQLite) keeps, in UTC."""
    if isinstance(value, str) and (m := re.fullmatch(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d(:\d\d(\.\d{1,6})?)?)", value.strip())):
        value = f"{m[1]}T{m[2]}Z"
    if not isinstance(value, date | str):
        raise TypeError
    return parse_timestamp(value)


_CONVERT: dict[FieldType, Callable[[Any], Any]] = {
    FieldType.STRING: _text, FieldType.INTEGER: _integer, FieldType.NUMBER: _number, FieldType.BOOLEAN: _boolean,
    FieldType.DATE: _day, FieldType.TIMESTAMP: _instant}


# --- the type of a column with no value --------------------------------------

# By the driver's own code. Checked on PostgreSQL, MariaDB, Oracle, ClickHouse, Trino and DuckDB; Snowflake, Databricks, BigQuery
# and SQL Server from their drivers' documentation, not on a server. A code not listed is text.
_POSTGRES = {16: _BOOL, 20: _INT, 21: _INT, 23: _INT, 26: _INT, 700: _FLOAT, 701: _FLOAT, 1700: _FLOAT, 1082: _DAY,
             1114: _INSTANT, 1184: _INSTANT, 1083: _CLOCK, 1186: _SPAN, 17: _BYTES}
_MYSQL = {0: _FLOAT, 246: _FLOAT, 4: _FLOAT, 5: _FLOAT, 1: _INT, 2: _INT, 3: _INT, 8: _INT, 9: _INT, 13: _INT,
          7: _INSTANT, 12: _INSTANT, 10: _DAY, 14: _DAY, 11: _SPAN, 16: _BYTES}
_SNOWFLAKE = {0: _FLOAT, 1: _FLOAT, 3: _DAY, 4: _INSTANT, 6: _INSTANT, 7: _INSTANT, 8: _INSTANT, 11: _BYTES,
              12: _CLOCK, 13: _BOOL}
_NAMES = (  # by the start of the name, in lower case
    (("int", "bigint", "smallint", "tinyint", "hugeint", "uint", "ubigint", "usmallint", "utinyint", "long"), _INT),
    (("float", "double", "real", "decimal", "numeric", "bignumeric", "number", "binary_float", "binary_double"), _FLOAT),
    (("bool",), _BOOL), (("timestamp", "datetime"), _INSTANT), (("date",), _DAY), (("time",), _CLOCK),
    (("binary", "blob", "bytes", "raw", "varbinary"), _BYTES))


def _refuse_lost_zones(dialect: str, description: Iterable[Sequence[Any]]) -> None:
    """Oracle's driver reads a TIMESTAMP WITH TIME ZONE without its zone: hours off, and nothing says so. (WITH LOCAL
    TIME ZONE comes in the session's, UTC.)"""
    if not for_name(dialect).drops_zones:
        return
    if lost := [str(c[0]) for c in description if for_name(dialect).zoned(c[1])]:
        why = "Oracle's driver drops the zone of a TIMESTAMP WITH TIME ZONE. Select it in UTC: sys_extract_utc("
        raise BadRows(Said(f"column {', '.join(map(repr, lost))}: {why}{lost[0]}) as {lost[0]}", bare=f"{why}…) as …"))


def _described(dialect: str, description: Iterable[Sequence[Any]]) -> list[pa.DataType | None]:
    """The type of each column as the driver describes it; None: it does not say (SQLite)."""
    return [_described_one(dialect, c) for c in description]


def _described_one(dialect: str, column: Sequence[Any]) -> pa.DataType | None:
    code = column[1]
    if code is None:
        return None
    if isinstance(code, type):  # pyodbc: the Python class of its values
        return {int: _INT, float: _FLOAT, Decimal: _FLOAT, bool: _BOOL, date: _DAY, datetime: _INSTANT, clock: _CLOCK,
                bytes: _BYTES, bytearray: _BYTES, UUID: _TEXT}.get(code, _TEXT)
    codes = {"postgresql": _POSTGRES, "redshift": _POSTGRES, "mysql": _MYSQL, "mariadb": _MYSQL, "snowflake": _SNOWFLAKE}.get(dialect)
    if codes is not None and isinstance(code, int):
        found = codes.get(code, _TEXT)
        return _INT if dialect == "snowflake" and code == 0 and not column[5] else found
    name = str(getattr(code, "name", code)).lower().removeprefix("db_type_")
    if dialect == "clickhousedb":  # LowCardinality(Nullable(String))
        name = re.sub(r"^(lowcardinality\(|nullable\()+", "", name)
    if name.startswith("interval") or name.endswith("[]"):
        return _SPAN if name in ("interval", "interval_ds") else _TEXT
    if dialect == "oracle":  # its DATE has a time, and SQLAlchemy reads a CLOB as LONG
        if name.startswith("long"):
            return _BYTES if name.endswith("raw") else _TEXT
        if name == "date":
            return _INSTANT
        if name == "number":
            return _INT if column[5] == 0 and column[4] else _FLOAT
    return next((kind for starts, kind in _NAMES if name.startswith(starts)), _TEXT)
