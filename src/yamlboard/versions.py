"""The version of the data: what a small query of the author answers, looked at every few seconds (docs/design/fresh-data.md).

``Versions`` keeps one ``Version`` for each query, and one thread a datasource that looks at those somebody uses. A page takes the
version's ``number`` **before** it runs its own query and keeps the result under it: if the data changes in between, newer rows are
kept under the older number, never the other way. A number is given only while a recent look confirmed it; else None, and the
result is kept by time, as without a version.

One ``Versions`` a process: a second one, as a reloaded module would make, leaves the threads of the first looking. A thread ends when
nobody has used its versions for ``IDLE``, so never while a prepared page keeps one (``keep``).

No Streamlit and no database here: a version is given the function that asks. Durations are counted on a monotonic clock; the
machine's own gives only the times that a page shows.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from datetime import time as day_time
from decimal import Decimal
from uuid import UUID

from yamlboard import logs

log = logging.getLogger(logs.LOGGER)

EVERY = 10.0  # seconds between two looks, when the author says nothing
LIMIT = 5.0  # seconds a look may take, and a page waits for one
IDLE = 600.0  # seconds after its last use that a version is still looked at
REST = 10  # times what a look took, before the next one: a slow query is not asked all the time
MOST_REST = 180.0  # seconds of it at most: a look that hung for long must not stop the next ones
GAP = 1.0  # seconds between two looks, however many calls come
AGAIN = (5.0, 30.0)  # seconds after a call, the other looks: the job can call before others see what it committed
CONFIRMED = 60.0  # seconds a number holds after the look that gave it began, at least
LATE = 2 * LIMIT  # seconds a look may be late, its own time included: the number holds for that past the next one
HELD = 600.0  # seconds that "now" stands still on a page, from the first look at new data (``stands_at``)
CALLED = LIMIT + GAP  # seconds a call may wait for its look before the number, which may be old, is not used any more
FORGOTTEN = 86400.0  # seconds after its last use that a version leaves the memory: the longest a result is kept
_REASONS = 20  # logged for one version until it is known again
_PAST = 16  # numbers of before, still known for the results a page is drawing
DATA_AT = "data_at"  # the column that says how old the data is

Row = Sequence[tuple[str, object]]  # its columns by pairs: `max(a), max(b)` gives two of one name
Ask = Callable[[Callable[[bool], None]], list[Row]]  # told False when it waits for its turn, True once it sends its query
_numbers = itertools.count(1)  # one for the process: a version forgotten and met again never has a number of before


def stands_at(known: Iterable[Known], now: float, wall: float) -> datetime | None:
    """The minute, naive UTC, that stands for now on a page with these versions: that of the last change, then a step of ``HELD`` on
    each time it is over. Counted on the monotonic clock (``now``). None: the machine's own (``wall``) was set since, and this would not be now."""
    last = max(known, key=lambda k: k.first, default=None)
    if last is None:
        return None
    at = last.first_at // 60 * 60 + (now - last.first) // HELD * HELD
    if not -60 <= wall - at <= HELD + 120:  # a minute for the one it is cut to, one for two clocks that do not agree
        return None
    return datetime.fromtimestamp(at, timezone.utc).replace(tzinfo=None)


class NoVersion(ValueError):
    """An answer that says no version. Its text names no value."""


@dataclass(frozen=True)
class Known:
    """A version in use. ``number`` is part of the key of every result made from now on."""

    number: int
    since: float  # when the last look that gave it began, in seconds since the epoch
    first: float  # when the first one did, on the monotonic clock
    data_at: date | datetime | None = None
    first_at: float = 0.0  # the same in seconds since the epoch


@dataclass(frozen=True)
class Standing:
    """What is known of a result's own number when it is drawn."""

    at: float  # when the last look that gave this number began, in seconds since the epoch
    newer: bool  # another number came after it
    data_at: date | datetime | None = None


def _text(name: str, value: object) -> str:
    """A value with its type: 1, 1.0 and '1' are three versions."""
    if isinstance(value, memoryview | bytearray):
        value = bytes(value)
    if value is not None and not isinstance(value, str | int | float | Decimal | date | day_time | timedelta | UUID | bytes):
        raise NoVersion(f"its column {name!r} has a type that cannot be compared: write it as a text, a number or a time")
    return f"{type(value).__name__}:{value!r}"


def read_row(rows: list[Row]) -> tuple[tuple[tuple[str, str], ...], date | datetime | None]:
    """What tells this version from another, and the age of the data it says."""
    if len(rows) != 1:
        raise NoVersion("it gave no row" if not rows else "it gave several rows: a version is one")
    row = rows[0]
    if all(v is None for _, v in row):
        raise NoVersion("it gave only empty values")
    said = next((v for k, v in row if k.lower() == DATA_AT), None)
    return tuple((k, _text(k, v)) for k, v in row), said if isinstance(said, date) else None


class Version:
    """One query and what its looks found. Every attribute is read and written under its thread's condition."""

    def __init__(self, name: str, ask: Ask, every: float, now: float) -> None:
        self.name, self.ask, self.every = name, ask, every
        self.used, self.kept = now, False  # kept: looked at though nobody uses it (a prepared page)
        self.looks = self.failures = 0
        self.known: Known | None = None
        self.past: dict[int, Known] = {}  # the numbers of before
        self.failed = False  # the last look
        self.began: float | None = None  # a look is running
        self.queued = False  # it waits for its turn on the database: no failure, however long
        self.confirmed: float | None = None  # when the look that gave ``known`` began; None: to look again before it is used
        self._wall, self._row = 0.0, None
        self._told: set[str] = set()  # the reasons logged since it was last known: each once, though they alternate
        self.next = now  # the next look, by ``every``
        self.calls: tuple[float, ...] = ()  # those a call asked for
        self.called: float | None = None  # the first call that no look has followed yet
        self._answered: float | None = None  # the one that the running look follows
        self.soonest = now  # not before, whoever asks
        self.wait = every  # between the last look and the next

    def __repr__(self) -> str:
        return f"Version({self.name!r}, number={self.known.number if self.known else None})"  # never its row

    def live(self, now: float) -> bool:
        return self.kept or now - self.used <= IDLE

    def due(self) -> float:
        return max(min((self.next, *self.calls)), self.soonest)

    def use(self, now: float) -> None:
        if not self.live(now):  # its looks had stopped: what they found is of then
            self.confirmed, self.failed = None, False
            self.next = min(self.next, now)
        self.used = now

    def usable(self, now: float) -> Known | None:
        if self.known is None or self.failed or self.confirmed is None or self._hangs(now):
            return None
        if self.called is not None and now - self.called > CALLED:
            return None
        return self.known if now - self.confirmed <= max(CONFIRMED, self.wait + LATE) else None

    def wanted(self, now: float) -> bool:
        """Whether a page should wait for a look: there is no number, and no failure that says why."""
        return self.usable(now) is None and not self.failed and not self._hangs(now)

    def _hangs(self, now: float) -> bool:
        return self.began is not None and not self.queued and now - self.began > LIMIT

    def call(self, now: float, again: bool) -> None:
        """``again`` False, a reader who wants new rows: nothing says that there are some, so the number holds meanwhile."""
        self.calls = (now, *(now + s for s in AGAIN)) if again else (now, *self.calls)
        if again and self.called is None:
            self.called = now

    def begin(self, now: float, wall: float) -> None:
        self.began, self._wall, self._answered, self.called = now, wall, self.called, None
        self.calls = tuple(c for c in self.calls if c > now)
        self.looks += 1

    def sent(self, yes: bool, now: float, wall: float) -> None:
        """Its turn came, or has not yet: a look begins when its query is sent."""
        self.queued, self.began, self._wall = not yes, now, wall
        self.called = None if yes else self.called or self._answered  # a call is followed by a look once it is sent

    def end(self, now: float, found: tuple[tuple[tuple[str, str], ...], date | datetime | None] | None, why: str) -> None:
        began, self.began, self.queued = self.began if self.began is not None else now, None, False
        took = now - began
        if took > LIMIT:
            found, why = None, f"no answer within {LIMIT:g} s"  # a late one is of a time nobody knows
        rest = min(REST * took, MOST_REST)
        self.soonest = now + max(GAP, rest)
        self.wait = took + max(self.every, rest)
        self.next = began + self.wait
        if found is None:
            self.failures += 1
            self.failed = True
            if why not in self._told and len(self._told) < _REASONS:
                log.warning("version of %s: not known, its reports are cached by time: %s", self.name, why)
                self._told.add(why)
            return
        row, data_at = found
        if self.known is None or row != self._row:
            if self.known:
                self.past[self.known.number] = self.known
                while len(self.past) > _PAST:
                    del self.past[next(iter(self.past))]
            self.known = Known(next(_numbers), self._wall, began, data_at, self._wall)
            log.info("version of %s: number %s", self.name, self.known.number)
        else:
            self.known = Known(self.known.number, self._wall, self.known.first, data_at, self.known.first_at)
            if self._told:
                log.info("version of %s: known again, number %s", self.name, self.known.number)
        self._told.clear()
        self._row, self.failed, self.confirmed = row, False, began


class _Looker:
    """The versions of one datasource and the thread that looks at them, one at a time."""

    def __init__(self, threads: bool, clock: Callable[[], float], wall: Callable[[], float], why: Callable[[Exception], str]) -> None:
        self.changed = threading.Condition()
        self.versions: dict[Hashable, Version] = {}
        self._threads, self._clock, self._wall, self._why = threads, clock, wall, why
        self._running = False
        self.busy: float | None = None  # when the look that is running was started, its wait for a turn on the database included

    def start(self) -> None:
        """Under ``changed``."""
        if self._threads and not self._running:
            threading.Thread(target=self._loop, name="yamlboard-versions", daemon=True).start()
            self._running = True

    def _loop(self) -> None:
        while True:
            with self.changed:
                wait = self._next()
                if wait is None:
                    self._running = False  # with the lock: whoever comes now starts another
                    return
                if wait > 0:
                    self.changed.wait(wait)
                    continue
            try:
                self.turn()
            except BaseException:
                with self.changed:
                    self._running = False  # the next page that asks starts another
                raise

    def _next(self) -> float | None:
        now = self._clock()
        return min((v.due() - now for v in self.versions.values() if v.live(now)), default=None)

    def turn(self) -> bool:
        """Look at the version that has waited most, if one is due. Whether one was."""
        with self.changed:
            now = self._clock()
            due = [v for v in self.versions.values() if v.live(now) and v.began is None and v.due() <= now]
            if not due:
                return False
            one = min(due, key=Version.due)
            ask = one.ask
            one.begin(now, self._wall())
            self.busy = now
            self.changed.notify_all()  # who waits now knows until when

        def begun(yes: bool) -> None:
            with self.changed:
                one.sent(yes, self._clock(), self._wall())

        found, why = None, "stopped"
        try:
            found = read_row(ask(begun))
        except NoVersion as e:
            why = str(e)
        except Exception as e:  # noqa: BLE001 — whatever it is, the version is not known
            why = self._said(e)
        finally:
            with self.changed:
                one.end(self._clock(), found, why)
                self.busy = None
                self.changed.notify_all()
        return True

    def _said(self, e: Exception) -> str:
        try:
            return self._why(e)
        except Exception:  # noqa: BLE001 — the thread goes on
            return type(e).__name__


class Versions:
    """Every version of the process. ``why``: a failure in words that hold nothing of the data; its type's name when not given.
    ``threads`` False: nothing looks by itself (``turn``), for tests."""

    def __init__(self, why: Callable[[Exception], str] = lambda e: type(e).__name__, threads: bool = True,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time) -> None:
        self._lookers: dict[Hashable, _Looker] = {}
        self._lock = threading.Lock()
        self._why, self._threads, self._clock, self._wall = why, threads, clock, wall

    def _looker(self, datasource: Hashable) -> _Looker:
        with self._lock:
            if datasource not in self._lookers:
                self._lookers[datasource] = _Looker(self._threads, self._clock, self._wall, self._why)
            return self._lookers[datasource]

    def _all(self) -> list[_Looker]:
        with self._lock:
            return list(self._lookers.values())

    def now(self, datasource: Hashable, name: str, query: Hashable, ask: Ask, every: float = EVERY,
            wait: float = LIMIT) -> Known | None:
        """The version to keep a result under; **ask before the result's own query**. None: not known, keep it by time.
        ``datasource``: what its connection is, not its name, which ``name`` is, for the log. ``wait``: the most seconds for a
        look, when no number can be used and the last look did not fail. Nobody waits for a look that cannot come in time: the thread
        is held by another one for longer than ``LIMIT``, or this version rests."""
        looker = self._looker(datasource)
        with looker.changed:
            now = self._clock()
            for k in [k for k, v in looker.versions.items() if now - v.used > FORGOTTEN and not v.kept and v.began is None]:
                del looker.versions[k]
            one = looker.versions.get(query)
            if one is None:
                one = looker.versions[query] = Version(name, ask, every, now)
            one.use(now)
            one.name, one.ask = name, ask
            if every != one.every:
                one.next, one.every = min(one.next, now + every), every
            looker.start()
            looker.changed.notify_all()
            end = now + wait
            while (found := one.usable(now)) is None and one.wanted(now) and self._threads:
                until = end if looker.busy is None else min(end, looker.busy + LIMIT)
                if now >= until or (looker.busy is None and one.due() > end):
                    break
                looker.changed.wait(until - now)
                now = self._clock()
            return found

    def stands_at(self, known: Iterable[Known]) -> datetime | None:
        """``stands_at``, now."""
        return stands_at(known, self._clock(), self._wall())

    def keep(self, wanted: Mapping[Hashable, set[Hashable]]) -> None:
        """Look at these queries of each datasource though nobody uses them, and at no other: the prepared pages'. Only those that
        ``now`` was asked for once, which gives the function that asks."""
        for datasource in [*wanted]:
            self._looker(datasource)
        with self._lock:
            lookers = list(self._lookers.items())
        for datasource, looker in lookers:
            with looker.changed:
                now = self._clock()
                for query, one in looker.versions.items():
                    kept = query in wanted.get(datasource, ())
                    if kept and not one.live(now):
                        one.use(now)
                    elif one.kept and not kept:
                        one.used = now  # its time starts when it is let go
                    one.kept = kept
                looker.start()
                looker.changed.notify_all()

    def standing(self, number: int) -> Standing | None:
        """What a page may say of a result kept under ``number``: until when it was the last version, and whether it still is.
        None: not known any more."""
        for looker in self._all():
            with looker.changed:
                for one in looker.versions.values():
                    if one.known and one.known.number == number:
                        return Standing(one.known.since, False, one.known.data_at) if one.usable(self._clock()) else None
                    if old := one.past.get(number):
                        return Standing(old.since, True, old.data_at)
        return None

    def figures(self) -> dict[str, tuple[int, int, bool]]:
        """Of each version, by name: its looks, those that failed, and whether it is known now."""
        out: dict[str, tuple[int, int, bool]] = {}
        for looker in self._all():
            with looker.changed:
                for one in looker.versions.values():
                    looks, failures, known = out.get(one.name, (0, 0, True))
                    out[one.name] = (looks + one.looks, failures + one.failures, known and one.usable(self._clock()) is not None)
        return out

    def called(self, again: bool = True) -> None:
        """The data may have changed: look at what is in use now, and ``again`` a little later."""
        for looker in self._all():
            with looker.changed:
                now = self._clock()
                for one in looker.versions.values():
                    if one.live(now):
                        one.call(now, again)
                looker.changed.notify_all()

    def turn(self) -> int:
        """Every look that is due, now and in this thread; how many. Only without threads."""
        return sum(_turns(looker) for looker in self._all())


def _turns(looker: _Looker) -> int:
    n = 0
    while looker.turn():
        n += 1
    return n


_shared: Versions | None = None


def shared(why: Callable[[Exception], str]) -> Versions:
    """The board's own."""
    global _shared
    _shared = _shared or Versions(why)
    return _shared


def known() -> Versions | None:
    """The board's, if a page made it (``metrics``)."""
    return _shared
