"""The results kept under a version of the data (``versions``, docs/design/fresh-data.md), and those of the reports that run on request.

Not Streamlit's cache, which the other reports use: it keeps a number of results whatever their size, and cannot drop those of one
version. Here they are kept written down, within a limit in bytes, and the old version's go once a new one is known.

The key is the content of what was asked, the reader's values included: nobody gets a result without asking the same thing. A
statement asked by several at once runs once, for all of them: ``running`` knows who waits for it, and it is stopped when the last one is gone.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import logging
import pickle
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from datetime import time as day_time
from decimal import Decimal
from typing import Any

from yamlboard import logs, running
from yamlboard.engine import Cancelled, SourceError, TimeLimit, abandoned_when

log = logging.getLogger(logs.LOGGER)
Numbers = Mapping[Any, int]  # of each version a result depends on
ROOM, OLD = "room", "old"  # why a result is not there (``Results.lost``)
_PUSHED = 10_000  # keys


@dataclass
class _Kept:
    data: bytes
    numbers: Numbers
    began: float  # on the monotonic clock: its age
    asked: int  # in ns since the epoch: against a reader's refresh


@dataclass
class _Run:
    asked: int
    number: int = field(default_factory=itertools.count().__next__)
    done: threading.Event = field(default_factory=threading.Event)
    data: bytes | None = None
    error: Exception | None = None


class _Unknown(TypeError):
    """A value of a type that cannot be written whole."""


def _whole(v: Any) -> str:
    """``v`` with its type, whole: ``repr`` cuts the middle of some types, and two questions would then have one key."""
    if v is None or isinstance(v, bool):
        return repr(v)
    for kind in (str, int, float, bytes):
        if isinstance(v, kind):
            return f"{kind.__name__}{kind.__repr__(v)}"
    if isinstance(v, Decimal):
        return f"Decimal{v}"
    if isinstance(v, date | day_time):
        return f"{type(v).__name__}{v.isoformat()}"
    if isinstance(v, Mapping):
        return "{" + ",".join(sorted(f"{_whole(k)}:{_whole(x)}" for k, x in v.items())) + "}"
    if isinstance(v, list | tuple):
        return "[" + ",".join(map(_whole, v)) + "]"
    raise _Unknown(type(v).__name__)


def key(*parts: Any) -> str | None:
    """What was asked, by its exact text and types: 1 is not True, and two equal days are one. A list and a tuple of the same values share
    a key: no database is asked another thing by one than by the other. None: it holds a value of another type, and its result is not kept."""
    try:
        return hashlib.sha256(_whole(parts).encode("utf-8", "surrogatepass")).hexdigest()
    except _Unknown as e:
        log.debug("a result is not kept: a value of the type %s has no exact text", e)
        return None


class Results:
    """``size``: the bytes they may take together. Past it, the least recently used go."""

    def __init__(self, size: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._size, self._clock = size, clock
        self._kept: OrderedDict[str, _Kept] = OrderedDict()
        self._runs: dict[tuple[str, tuple[int, ...]], _Run] = {}
        self._pushed: OrderedDict[str, None] = OrderedDict()  # the keys of those that had no room, the last ones
        self._latest: dict[Any, int] = {}  # the last number known of each version
        self._used = 0
        self._lock = threading.Lock()

    def get(self, key: str, numbers: Numbers, seconds: float, after: int, make: Callable[[], Any], wait: int | None = None,
            age: Callable[[Any], float] = lambda made: 0, from_end: bool = False) -> Any:
        """What ``make`` gives: kept, if it was asked under these ``numbers``, in the last ``seconds`` and since ``after`` (ns since
        the epoch, the reader's last refresh); else made now. Each caller gets a copy of their own, or an error of their own.
        ``numbers`` must have been read before this call: what is made now may be newer than they say, never older. ``wait``: the most
        seconds for a result that another one is making, the datasource's ``timeout``; past it, ``TimeLimit``. None: until it is there.
        ``age``: how old, in seconds, what was just made is already, as it was made from rows that were kept.
        ``from_end``: ``seconds`` count from when it is made, not asked, for a query that can last longer than they do."""
        name, interrupted = (key, tuple(numbers.values())), False
        while True:
            with self._lock:
                self._moved(numbers)
                if (found := self._kept.get(key)) and found.numbers == numbers and found.asked >= after and self._clock() - found.began < seconds:
                    self._kept.move_to_end(key)
                    data = found.data
                else:
                    data, run = None, self._runs.get(name)
                    if mine := run is None or run.asked < after:
                        run = self._runs[name] = _Run(time.time_ns())
            if data is not None:
                return pickle.loads(data)
            # Who waits for this run, and not for the same result: one who refreshed waits for another, and this one stops without them.
            with running.asking((name, run.number)):
                if mine:
                    return self._made(name, run, numbers, make, age, from_end)
                # A second more: the query began before this wait, and its own time limit, which names its run, comes first.
                if not run.done.wait(None if wait is None else wait + 1):
                    raise TimeLimit(wait)
                if run.data is not None:
                    return pickle.loads(run.data)
                error = _own(run.error)
                if isinstance(error, Cancelled) and not running.unwanted():
                    continue  # all who waited had left, just before this one came: made again
                if isinstance(error, _Interrupted) and not interrupted:  # the thread that made it was stopped, not its query: once more
                    interrupted = True
                    continue
                raise error

    def _made(self, name: tuple[str, tuple[int, ...]], run: _Run, numbers: Numbers, make: Callable[[], Any], age: Callable[[Any], float],
              from_end: bool) -> Any:
        began = self._clock()
        try:
            with abandoned_when(threading.Event()):  # others may wait for it: ``running`` says when nobody does, not this page
                made = make()
            earlier = max(0.0, age(made) - (self._clock() - began))  # before this was asked: rows read while it ran are of this run
            began = (self._clock() if from_end else began) - earlier
            run.data = pickle.dumps(made, protocol=5)
        except BaseException as e:
            run.error = _own(e)  # not ``e``, which leads to this page's frames
            raise
        finally:
            with self._lock:
                if self._runs.get(name) is run:
                    del self._runs[name]
                if run.data is not None:
                    self._keep(name[0], _Kept(run.data, dict(numbers), began, run.asked))
            run.done.set()
        return made

    def held(self, key: str, seconds: float) -> Any:
        """A copy of what is kept under no version, without making it; None: nothing is."""
        with self._lock:
            if not (found := self._kept.get(key)) or found.numbers or self._clock() - found.began >= seconds:
                return None
            self._kept.move_to_end(key)
        return pickle.loads(found.data)

    def being_made(self, key: str, numbers: Numbers) -> bool:
        """Whether a query for this result runs now, which ``get`` would wait for."""
        with self._lock:
            return (key, tuple(numbers.values())) in self._runs

    def _moved(self, numbers: Numbers) -> None:
        """Drop what was kept under an older number of these versions."""
        if newer := {v for v, n in numbers.items() if n > self._latest.get(v, 0)}:
            self._latest.update({v: numbers[v] for v in newer})
            for k in [k for k, x in self._kept.items() if not newer.isdisjoint(x.numbers)]:
                self._drop(k)

    def _keep(self, key: str, new: _Kept) -> None:
        if any(n < self._latest.get(v, 0) for v, n in new.numbers.items()):
            return  # its version was dropped while it ran
        if len(new.data) > self._size:  # it would push out all the others
            self._push(key)
            return
        if (old := self._kept.get(key)) and old.asked > new.asked:
            return
        self._drop(key)
        self._pushed.pop(key, None)
        self._kept[key] = new
        self._used += len(new.data)
        while self._used > self._size:
            self._push(next(iter(self._kept)))

    def _push(self, key: str) -> None:
        self._drop(key)
        self._pushed[key] = None
        if len(self._pushed) > _PUSHED:
            self._pushed.popitem(last=False)

    def _drop(self, key: str) -> None:
        if old := self._kept.pop(key, None):
            self._used -= len(old.data)

    def lost(self, key: str, numbers: Numbers, seconds: float) -> str:
        """Why ``get`` would not find this result now: ``""``, it would; ``ROOM``, there was none for it; ``OLD``, its time or its version
        is over, or nobody made it."""
        with self._lock:
            found = self._kept.get(key)
            if found and found.numbers == numbers and self._clock() - found.began < seconds:
                return ""
            return ROOM if not found and key in self._pushed else OLD

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()
            self._pushed.clear()
            self._latest.clear()
            self._used = 0


class _Interrupted(SourceError):
    """The thread that ran the query was stopped."""


def _own(e: BaseException | None) -> Exception:
    """The failure for one of those who waited: a raise changes an exception, so each has one, with its run's id."""
    if not isinstance(e, Exception):
        return _Interrupted("the query was interrupted")
    try:
        return copy.copy(e).with_traceback(None)
    except Exception:  # noqa: BLE001 — a driver's that is not made from its arguments
        return SourceError(str(e))
