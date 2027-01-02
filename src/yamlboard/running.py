"""Who waits for which result, so that a statement nobody waits for any more can be stopped (docs/design/search-and-request.md).

A ``_Question`` is a result being made: the same one for all who ask for it at once, as the board's cache makes it once. Each
counts from before the cached call (``asking``), so that one reader's cancel never takes it from another. Its statements are
stopped when the last one leaves. Who comes after that is a new question, and the cache, which keeps no failure, runs it again.

A slot is one place on one reader's page, which shows one result at a time: asking there for another one, or ``cancel``, leaves
the one before. What is asked outside a slot, a result prepared ahead or a command's, is never stopped by a click.

Pure: the engine registers its statements here (``engine._cancellable``) and knows how each database stops one.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

log = logging.getLogger("yamlboard")

AGAIN = (0.1, 0.2, 0.5, 1, 2, 5, 5, 5, 5)  # the seconds before a stop is sent again: about 24 in all, then the time limit remains
_LOCK = threading.Lock()  # of all that is below, and of the questions' sets; never held while a database is called
_OPEN: dict[bytes, _Question] = {}
_SLOTS: dict[Hashable, _Asker] = {}
_SLOT: ContextVar[Hashable] = ContextVar("yamlboard_slot", default=None)
_QUESTION: ContextVar[_Question | None] = ContextVar("yamlboard_question", default=None)


class Handle:
    """A statement that is running, and how to stop it. ``stop`` and ``end`` exclude each other: once a statement has ended, its
    connection is someone else's, and no stop reaches it."""

    def __init__(self, stop: Callable[[], Any]) -> None:
        self._stop, self._lock, self._ended, self.sent = stop, threading.Lock(), threading.Event(), False

    def stop(self) -> None:
        """Until it ends: what is sent just before the database begins is lost (DuckDB 1.5: the query then goes on)."""
        self._send()
        for seconds in AGAIN:
            if self._ended.wait(seconds):
                return
            self._send()

    def _send(self) -> None:
        with self._lock:
            if self._ended.is_set():
                return
            self.sent = True  # before: one that failed half way may have reached the database
            try:
                self._stop()
            except Exception as e:  # noqa: BLE001 — a driver's own; its text can quote the address
                log.info("a statement could not be cancelled: %s", type(e).__name__)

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


def _stop(handles: list[Handle]) -> None:
    """In a thread each: PostgreSQL's driver opens a connection to send it, and a page waits for nobody."""
    for h in handles:
        threading.Thread(target=h.stop, name="yamlboard-cancel", daemon=True).start()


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
