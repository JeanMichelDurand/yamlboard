"""Who waits for which result, so that a statement nobody waits for any more can be stopped (docs/design/search-and-request.md).

A ``_Question`` is a result being made: the same one for all who ask for it at once, as the board's cache makes it once. Each
counts from before the cached call (``asking``), so that one reader's cancel never takes it from another. Its statements are
stopped when the last one leaves. Who comes after that is a new question, and the cache, which keeps no failure, runs it again.

A slot is one place on one reader's page, which shows one result at a time: asking there for another one, or ``cancel``, leaves
the one before. What is asked outside a slot, a result prepared ahead or a command's, is never stopped by a click.

A page that is rerun, or whose tab is closed, says nothing to the thread that waits in it. ``watched`` asks for it: one thread of this
process looks at what is being waited for, and leaves the slots whose page is gone. It sends the stops too, again until they are heeded.

Pure: the engine registers its statements here (``engine._cancellable``) and knows how each database stops one.
"""

from __future__ import annotations

import hashlib
import heapq
import itertools
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

log = logging.getLogger("yamlboard")

AGAIN = (0.1, 0.5, 2, 5, 15)  # the seconds before a stop is sent again: six in about 23 s, then the time limit remains
EVERY = 0.05  # seconds between two looks at the pages, while a statement runs or a stop waits: a reader who types on waits for it
IDLE = 60  # seconds without anything to watch, after which the thread ends
SENDERS = 2  # stops sent at once to one datasource, whatever the number of statements: PostgreSQL's opens a connection, for 5 s at most
_LOCK = threading.Lock()  # of all that is below, and of the questions' sets; never held while a database is called
_OPEN: dict[bytes, _Question] = {}
_SLOTS: dict[Hashable, _Asker] = {}
_SLOT: ContextVar[Hashable] = ContextVar("yamlboard_slot", default=None)
_QUESTION: ContextVar[_Question | None] = ContextVar("yamlboard_question", default=None)


class Handle:
    """A statement that is running, and how to stop it. ``stop`` and ``end`` exclude each other: once a statement has ended, its
    connection is someone else's, and no stop reaches it. So one that ends while its stop is on the way is held until that is sent: 5 s at most
    on PostgreSQL."""

    def __init__(self, stop: Callable[[], Any], where: Hashable = None) -> None:
        """``where``: the datasource and its account, whose stops wait for one another."""
        self._stop, self._lock, self._ended, self.sent = stop, threading.Lock(), threading.Event(), False
        self.where = where
        self.queued = False  # a stop waits to be sent, or is on its way
        self.times = 0  # it was sent again

    def stop(self) -> None:
        with self._lock:
            if self._ended.is_set():
                return
            self.sent = True  # before: one that failed half way may have reached the database
            try:
                self._stop()
            except Exception as e:  # noqa: BLE001 — a driver's own; its text can quote the address
                log.info("a statement could not be cancelled: %s", type(e).__name__)

    @property
    def ended(self) -> bool:
        return self._ended.is_set()

    def end(self) -> bool:
        """The statement has ended: whether it was sent a stop, after which its connection must not be used again."""
        with self._lock:
            self._ended.set()
            return self.sent


class _Asker:
    """One who waits for a result."""

    question: _Question


class _Question:
    def __init__(self, key: bytes | None) -> None:
        self.key, self.dead = key, False
        self.askers: set[object] = set()  # ``_Asker``, or the questions that wait for this one (``part``)
        self.parts: set[_Question] = set()
        self.running: set[Handle] = set()


def _join(key: bytes | None, asker: object) -> _Question:
    question = _OPEN.get(key) if key is not None else None
    if question is None:
        question = _Question(key)
        if key is not None:
            _OPEN[key] = question
    question.askers.add(asker)
    return question


def _leave(asker: object, question: _Question) -> list[Handle]:
    """``asker`` waits no more: the statements to stop, if it was the last one. Under ``_LOCK``."""
    question.askers.discard(asker)
    if question.askers or question.dead:
        return []
    question.dead = True
    if question.key is not None and _OPEN.get(question.key) is question:
        del _OPEN[question.key]
    return [*question.running, *(h for p in question.parts for h in _leave(question, p))]


# --- the thread that looks, and sends ----------------------------------------------------------------------------------------

_WAKE = threading.Condition()  # of what is below; never held while a database, a page or ``_LOCK`` is asked
_WATCHED: dict[Hashable, _Watch] = {}
_AGAIN: list[tuple[float, int, Handle]] = []  # a heap: when a stop is sent again. A statement has a line for each time it was asked to stop, ``len(AGAIN)`` at most
_COUNT = itertools.count()
_LANES: dict[Hashable, _Lane] = {}  # of each datasource that has stops to send
_looking = False  # whether the thread is there


class _Lane:
    def __init__(self) -> None:
        self.waiting: deque[Handle] = deque()
        self.threads = 0


class _Watch:
    def __init__(self, left: Callable[[], float | None]) -> None:
        self.left, self.told = left, False
        self.since: float | None = None

    def over(self, now: float) -> bool:
        """Whether its page is gone, for the seconds that ``left`` says."""
        try:
            grace = self.left()
        except Exception as e:  # noqa: BLE001 — a page that cannot be asked keeps its statement
            if not self.told:  # not at each look
                self.told = True
                log.info("a page could not be asked whether it waits: %s", type(e).__name__)
            return False
        if grace is None:
            self.since = None
            return False
        self.since = now if self.since is None else self.since
        return now - self.since >= grace


def _send(handle: Handle) -> None:
    """Queue a stop of ``handle``, unless one is queued or on its way. Each datasource has a queue and threads of its own, which end with
    it: one that does not answer holds its own stops, and no other's."""
    with _WAKE:
        if handle.queued or handle.ended:
            return
        lane = _LANES.setdefault(handle.where, _Lane())
        if lane.threads < SENDERS:
            try:
                threading.Thread(target=_send_all, args=(handle.where, lane), name="yamlboard-cancel", daemon=True).start()
                lane.threads += 1
            except RuntimeError:  # the machine gives no more threads
                if not lane.threads:
                    del _LANES[handle.where]
                    log.warning("a statement could not be cancelled: no thread to send it")
                    return
        handle.queued = True
        lane.waiting.append(handle)


def _send_all(where: Hashable, lane: _Lane) -> None:
    while True:
        with _WAKE:
            if not lane.waiting:
                lane.threads -= 1
                if not lane.threads:
                    _LANES.pop(where, None)
                return
            handle = lane.waiting.popleft()
        handle.stop()
        with _WAKE:
            handle.queued = False
            if not handle.ended and handle.times < len(AGAIN):
                heapq.heappush(_AGAIN, (time.monotonic() + AGAIN[handle.times], next(_COUNT), handle))
                handle.times += 1
                _look()


def _stop(handles: list[Handle]) -> None:
    """Not in this thread: a page waits for nobody. Sent again until each ends: what comes just before the database begins is lost (DuckDB
    1.5: the query then goes on)."""
    for h in handles:
        _send(h)


def _look() -> None:
    """The thread is there, and awake. Under ``_WAKE``."""
    global _looking
    if not _looking:
        threading.Thread(target=_keep_looking, name="yamlboard-watch", daemon=True).start()
        _looking = True
    _WAKE.notify()


def _keep_looking() -> None:
    global _looking
    while True:
        try:
            if not _look_once():
                return
        except Exception as e:  # noqa: BLE001 — whatever one page or one stop raises, the others are still looked at
            log.warning("the pages that are left could not be looked at: %s", type(e).__name__)
        except BaseException:
            with _WAKE:
                _looking = False  # the next one who waits starts another
            raise
        time.sleep(EVERY)


def _look_once() -> bool:
    """False: there has been nothing to look at for a while, and the thread ends."""
    global _looking
    with _WAKE:
        if not _WAKE.wait_for(lambda: _WATCHED or _AGAIN, IDLE):
            _looking = False
            return False
        now, due = time.monotonic(), []
        while _AGAIN and _AGAIN[0][0] <= now:
            due.append(heapq.heappop(_AGAIN)[-1])
        watches = list(_WATCHED.items())
    for h in due:
        _send(h)
    for name, watch in watches:
        if watch.over(now):
            cancel(name)
    return True


@contextmanager
def watched(name: Hashable, left: Callable[[], float | None]) -> Iterator[None]:
    """``slot(name)``, left once its page is gone: ``left`` gives the seconds to wait before, None while the page is there. It is called by
    another thread, twenty times a second, and must never wait: no other page is looked at meanwhile."""
    with slot(name):
        with _WAKE:
            _WATCHED[name] = _Watch(left)
            _look()
        try:
            yield
        finally:
            with _WAKE:
                _WATCHED.pop(name, None)


# --- who waits ------------------------------------------------------------------------------------------------------------


def _digest(key: object) -> bytes:
    return hashlib.sha256(repr(key).encode("utf-8", "surrogatepass")).digest()


@contextmanager
def slot(name: Hashable) -> Iterator[None]:
    """What is asked for in the block is for ``name``, a place on a reader's page: their session's id and the place's name."""
    token = _SLOT.set(name)
    try:
        yield
    finally:
        _SLOT.reset(token)


@contextmanager
def asking(key: object) -> Iterator[None]:
    """Around a call that the cache may share: ``key`` is equal for the same result, None when it is not shared."""
    if _QUESTION.get() is not None:  # a result made for another one: who waits for that one is known
        yield
        return
    name = _SLOT.get()
    with _LOCK:
        asker = _Asker()
        question = asker.question = _join(None if key is None else _digest(key), asker)
        before = _SLOTS.get(name) if name is not None else None
        if name is not None:
            _SLOTS[name] = asker
        left = _leave(before, before.question) if before else []
    _stop(left)
    token = _QUESTION.set(question)
    try:
        yield
    finally:
        _QUESTION.reset(token)
        with _LOCK:
            if name is not None and _SLOTS.get(name) is asker:
                del _SLOTS[name]
            left = _leave(asker, question)
        _stop(left)


def cancel(name: Hashable) -> bool:
    """Who waits in the slot ``name`` waits no more: whether someone did."""
    with _LOCK:
        asker = _SLOTS.pop(name, None)
        left = _leave(asker, asker.question) if asker else []
    _stop(left)
    return asker is not None


def cancel_all(which: Callable[[Hashable], bool]) -> None:
    """``cancel`` of each slot of ``watched`` that ``which`` says."""
    with _WAKE:
        names = [n for n in _WATCHED if which(n)]
    for name in names:
        cancel(name)


def part() -> _Question | None:
    """A question of its own for rows that several results are made from, and that outlive the one that first asked. None when
    nobody is known to wait. ``wait_for`` adds who waits; ``making`` is around what makes it."""
    return _Question(None) if _QUESTION.get() is not None else None


def wait_for(shared: _Question | None) -> bool:
    """This thread's question waits for ``shared`` too, until it ends. False: everyone had left it, so it was stopped."""
    mine = _QUESTION.get()
    if shared is None:
        return True
    left: list[Handle] = []
    with _LOCK:
        if shared.dead:
            return False
        shared.askers.add(mine if mine is not None else object())  # one that nobody can cancel stays for good
        if mine is not None:
            mine.parts.add(shared)
            if mine.dead:  # cancelled just before: it leaves at once, as `_leave` did not know of this one
                left = _leave(mine, shared)
    _stop(left)
    return True


@contextmanager
def making(shared: _Question | None) -> Iterator[None]:
    token = _QUESTION.set(shared)
    try:
        yield
    finally:
        _QUESTION.reset(token)


def unwanted() -> bool:
    """Whether nobody waits any more for what this thread makes."""
    question = _QUESTION.get()
    return question is not None and question.dead


def wanted() -> bool:
    """Whether this thread makes something that can be cancelled."""
    return _QUESTION.get() is not None


@contextmanager
def registered(handle: Handle) -> Iterator[bool]:
    """``handle`` is this thread's statement for the block. False: nobody waits for it any more, so it must not start."""
    question = _QUESTION.get()
    if question is None:
        yield True
        return
    with _LOCK:
        if alive := not question.dead:
            question.running.add(handle)
    try:
        yield alive
    finally:
        with _LOCK:
            question.running.discard(handle)
