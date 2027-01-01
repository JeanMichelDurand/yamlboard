"""What took time to make, kept in memory while what it was made from is the same.

The key is made of the content of everything the thing was made from, its rows included: whoever finds it already holds the
rows it shows, so that a reader never gets what was made for another with other rights.
"""

from __future__ import annotations

import hashlib
import pickle
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any


def key(*parts: Any) -> str | None:
    """The content of ``parts``; None when one cannot be written down. Two parts that are equal may have two keys (a 1 and a
    1.0, a text held once or twice): the thing is then made again, never mistaken for another."""
    try:
        return hashlib.sha256(pickle.dumps(parts, protocol=5)).hexdigest()
    except (pickle.PicklingError, TypeError, AttributeError, RecursionError):
        return None


class Keep:
    """The things last used, ``size`` bytes of them at most, each for ``seconds``. They are kept written down: what a caller
    changes in the one it was given stays its own."""

    def __init__(self, size: int, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._size, self._seconds, self._clock = size, seconds, clock
        self._kept: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self._lock = threading.Lock()
        self._used = 0

    def get(self, name: str | None, make: Callable[[], Any]) -> Any:
        """What is kept under ``name`` (``key``), else what ``make`` gives, kept from now on."""
        if name is None:
            return make()
        with self._lock:
            self._forget()
            if found := self._kept.get(name):
                self._kept.move_to_end(name)
        if found:
            return pickle.loads(found[1])
        made = make()  # without the lock: two readers at once may both make it
        data = pickle.dumps(made, protocol=5)
        if len(data) > self._size:  # it would push out all the others, then itself
            return made
        with self._lock:
            if old := self._kept.pop(name, None):
                self._used -= len(old[1])
            self._kept[name] = (self._clock() + self._seconds, data)
            self._used += len(data)
            self._forget()
        return made

    def _forget(self) -> None:
        now = self._clock()
        for name in [n for n, (until, _) in self._kept.items() if until <= now]:
            self._used -= len(self._kept.pop(name)[1])
        while self._used > self._size:
            self._used -= len(self._kept.popitem(last=False)[1][1])

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()
            self._used = 0
