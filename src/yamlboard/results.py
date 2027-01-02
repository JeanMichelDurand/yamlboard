"""The results kept under a version of the data (``versions``, docs/design/fresh-data.md).

Not Streamlit's cache, which the other reports use: it keeps a number of results whatever their size, and cannot drop those of one
version. Here they are kept written down, within a limit in bytes, and the old version's go once a new one is known.

The key is the content of what was asked, the reader's values included: nobody gets a result without asking the same thing. A
statement asked by several at once runs once, for all of them: it is not dropped when the page that asked first is gone.
"""

from __future__ import annotations

import copy
import hashlib
import pickle
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from yamlboard.engine import SourceError, abandoned_when

Numbers = Mapping[Any, int]  # of each version a result depends on


@dataclass
class _Kept:
    data: bytes
    numbers: Numbers
    began: float  # on the monotonic clock: its age
    asked: int  # in ns since the epoch: against a reader's refresh


@dataclass
class _Run:
    asked: int
    done: threading.Event = field(default_factory=threading.Event)
    data: bytes | None = None
    error: Exception | None = None


def key(*parts: Any) -> str:
    """What was asked, by its exact text and types: 1 is not True, and two equal days are one."""
    written = [sorted(p.items()) if isinstance(p, Mapping) else p for p in parts]
    return hashlib.sha256(repr(written).encode("utf-8", "surrogatepass")).hexdigest()


class Results:
    """``size``: the bytes they may take together. Past it, the least recently used go."""

    def __init__(self, size: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._size, self._clock = size, clock
        self._kept: OrderedDict[str, _Kept] = OrderedDict()
        self._runs: dict[tuple[str, tuple[int, ...]], _Run] = {}
        self._latest: dict[Any, int] = {}  # the last number known of each version
        self._used = 0
        self._lock = threading.Lock()

    def get(self, key: str, numbers: Numbers, seconds: float, after: int, make: Callable[[], Any]) -> Any:
        """What ``make`` gives: kept, if it was asked under these ``numbers``, in the last ``seconds`` and since ``after`` (ns since
        the epoch, the reader's last refresh); else made now. Each caller gets a copy of their own, or an error of their own.
        ``numbers`` must have been read before this call: what is made now may be newer than they say, never older."""
        name = key, tuple(numbers.values())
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
        if not mine:
            run.done.wait()
            if run.data is None:
                raise _own(run.error)
            return pickle.loads(run.data)
        began = self._clock()
        try:
            with abandoned_when(threading.Event()):  # others may wait for it: it does not end with this page
                made = make()
            run.data = pickle.dumps(made, protocol=5)
        except BaseException as e:
            run.error = _own(e)  # not ``e``, which leads to this page's frames
            raise
        finally:
            with self._lock:
                if self._runs.get(name) is run:
                    del self._runs[name]
                if run.data is not None:
                    self._keep(key, _Kept(run.data, dict(numbers), began, run.asked))
            run.done.set()
        return made

    def _moved(self, numbers: Numbers) -> None:
        """Drop what was kept under an older number of these versions."""
        if newer := {v for v, n in numbers.items() if n > self._latest.get(v, 0)}:
            self._latest.update({v: numbers[v] for v in newer})
            for k in [k for k, x in self._kept.items() if not newer.isdisjoint(x.numbers)]:
                self._drop(k)

    def _keep(self, key: str, new: _Kept) -> None:
        if any(n < self._latest.get(v, 0) for v, n in new.numbers.items()) or len(new.data) > self._size:
            return  # its version was dropped while it ran, or it would push out all the others
        if (old := self._kept.get(key)) and old.asked > new.asked:
            return
        self._drop(key)
        self._kept[key] = new
        self._used += len(new.data)
        while self._used > self._size:
            self._drop(next(iter(self._kept)))

    def _drop(self, key: str) -> None:
        if old := self._kept.pop(key, None):
            self._used -= len(old.data)

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()
            self._latest.clear()
            self._used = 0


def _own(e: BaseException | None) -> Exception:
    """The failure for one of those who waited: a raise changes an exception, so each has one, with its run's id."""
    if not isinstance(e, Exception):
        return SourceError("the query was interrupted")
    try:
        return copy.copy(e).with_traceback(None)
    except Exception:  # noqa: BLE001 — a driver's that is not made from its arguments
        return SourceError(str(e))
