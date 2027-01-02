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
from collections.abc import Callable, Hashable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

log = logging.getLogger("yamlboard")

AGAIN = (0.1, 0.5, 2, 5, 15)  # the seconds before a stop is sent again: six in about 23 s, then the time limit remains
EVERY = 0.05  # seconds between two looks at the pages, while a statement runs or a stop waits: a reader who types on waits for it
IDLE = 60  # seconds without anything to watch, after which the thread ends
SENDERS = 4  # stops sent at once, whatever the number of statements: PostgreSQL's opens a connection, for 5 s at most
_LOCK = threading.Lock()  # of all that is below, and of the questions' sets; never held while a database is called
_OPEN: dict[bytes, _Question] = {}
_SLOTS: dict[Hashable, _Asker] = {}
_SLOT: ContextVar[Hashable] = ContextVar("yamlboard_slot", default=None)
_QUESTION: ContextVar[_Question | None] = ContextVar("yamlboard_question", default=None)


class Handle:
    """A statement that is running, and how to stop it. ``stop`` and ``end`` exclude each other: once a statement has ended, its
    connection is someone else's, and no stop reaches it. So one that ends while its stop is on the way is held until that is sent: 5 s at most
    on PostgreSQL."""

    def __init__(self, stop: Callable[[], Any]) -> None:
        self._stop, self._lock, self._ended, self.sent = stop, threading.Lock(), threading.Event(), False
        self.queued = False  # a stop waits for a sender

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
_AGAIN: list[tuple[float, int, Handle, int]] = []  # a heap: when a stop is sent again, and how many times it was
_COUNT = itertools.count()
_senders: ThreadPoolExecutor | None = None
_looking = False  # whether the thread is there


class _Watch:
    def __init__(self, left: Callable[[], float | None]) -> None:
        self.left = left
        self.since: float | None = None

    def over(self, now: float) -> bool:
        """Whether its page is gone, for the seconds that ``left`` says."""
        try:
            grace = self.left()
        except Exception as e:  # noqa: BLE001 — a page that cannot be asked keeps its statement
            log.info("a page could not be asked whether it waits: %s", type(e).__name__)
            return False
        if grace is None:
            self.since = None
            return False
        self.since = now if self.since is None else self.since
        return now - self.since >= grace


def _send(handle: Handle) -> None:
    global _senders
    with _WAKE:
        if handle.queued:  # the database takes its time: one more would only wait behind
            return
        handle.queued = True
        if _senders is None:
            _senders = ThreadPoolExecutor(SENDERS, thread_name_prefix="yamlboard-cancel")
    _senders.submit(_sent, handle)


def _sent(handle: Handle) -> None:
    try:
        handle.stop()
    finally:
        handle.queued = False


def _stop(handles: list[Handle]) -> None:
    """Not in this thread: a page waits for nobody. Sent again until each ends: what comes just before the database begins is lost (DuckDB
    1.5: the query then goes on)."""
    for h in handles:
        _send(h)
    if handles:
        with _WAKE:
            for h in handles:
                heapq.heappush(_AGAIN, (time.monotonic() + AGAIN[0], next(_COUNT), h, 0))
            _look()


def _look() -> None:
    """The thread is there, and awake. Under ``_WAKE``."""
    global _looking
    if not _looking:
        _looking = True
        threading.Thread(target=_keep_looking, name="yamlboard-watch", daemon=True).start()
    _WAKE.notify()


def _keep_looking() -> None:
    global _looking
    while True:
        with _WAKE:
            if not _WAKE.wait_for(lambda: _WATCHED or _AGAIN, IDLE):
                _looking = False
                return
            now, due = time.monotonic(), []
            while _AGAIN and _AGAIN[0][0] <= now:
                due.append(heapq.heappop(_AGAIN))
            due = [(h, n) for _, _, h, n in due if not h.ended]
            for h, n in due:
                if n + 1 < len(AGAIN):
                    heapq.heappush(_AGAIN, (now + AGAIN[n + 1], next(_COUNT), h, n + 1))
            watches = list(_WATCHED.items())
        for h, _ in due:
            _send(h)
        for name, watch in watches:
            if watch.over(now):
                cancel(name)
        time.sleep(EVERY)


@contextmanager
def watched(name: Hashable, left: Callable[[], float | None]) -> Iterator[None]:
    """``slot(name)``, left once its page is gone: ``left`` gives the seconds to wait before, None while the page is there. It is called by
    another thread, several times a second."""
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
