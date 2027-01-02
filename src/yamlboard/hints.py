"""``yamlboard run --hints``: a small server where the job that publishes data says "look now" (docs/design/fresh-data.md, docs/how-to/cache.md).

One request exists: ``POST /look`` with a token. It carries nothing but the token: no version, no name, no data. So whoever holds the
token can have the versions in use looked at sooner, and nothing else. A call that is lost costs the wait for the next look.

Off by default, on a port of its own, on this machine unless the address says otherwise: the sign-in of the pages does not cover a
path beside them. Written on a bare socket, as the limits are on the whole request: its time and its size, not each read's.
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import socket
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from socketserver import BaseRequestHandler, ThreadingTCPServer

from yamlboard import logs, refs

VAR = "YAMLBOARD_HINTS"  # [HOST:]PORT; empty or absent: off
TOKEN_VAR = "YAMLBOARD_HINT_TOKEN"
PATH = "/look"
MIN_TOKEN = 32  # characters
MAX_TOKENS = 2  # the one in use and the next one
MAX_HEAD = 8192  # bytes of a request's first line and headers
SECONDS = 5.0  # for all of them to come
AT_ONCE = 16  # requests: the others are closed without an answer
LOGGED = 1.0  # seconds between two lines of the log on accepted calls
log = logging.getLogger(logs.LOGGER)

ACCEPTED, REFUSED, INVALID = OUTCOMES = ("accepted", "refused", "invalid")  # the token was wrong; it was no such request
_SAID = {204: "No Content", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found", 405: "Method Not Allowed", 408: "Request Timeout",
         431: "Request Header Fields Too Large"}
_BEARER = re.compile(rb"bearer +(\S+)", re.IGNORECASE)


class TokenError(ValueError):
    """The token cannot be used: why, without it."""


def tokens() -> tuple[str, ...]:
    """Those accepted now, read each time: a file mounted anew counts from the next call."""
    text = os.environ.get(TOKEN_VAR, "").strip()
    if not text:
        raise TokenError(f"set {TOKEN_VAR} to a token of {MIN_TOKEN} characters or more, or to ${{file:/path/to/it}}")
    try:
        found = tuple(t for t in (t.strip() for t in refs.expand(text).split(",")) if t)
    except ValueError as e:
        raise TokenError(f"{TOKEN_VAR}: {e}") from None
    if not 1 <= len(found) <= MAX_TOKENS:
        raise TokenError(f"{TOKEN_VAR}: one token, or two with a comma between them while you change it")
    if any(len(t) < MIN_TOKEN for t in found):
        raise TokenError(f"{TOKEN_VAR}: {MIN_TOKEN} characters at least")
    if any(not t.isascii() or re.search(r"\s", t) for t in found):
        raise TokenError(f"{TOKEN_VAR}: letters, digits and signs of ASCII, without a space")
    return found


def _keep_out(found: tuple[str, ...]) -> None:
    """Out of every message, as the datasources' secrets. The engine is loaded with the first page: nothing is imported here, as a
    thread that does while the board starts could crash it."""
    if (engine := sys.modules.get("yamlboard.engine")) is not None and hasattr(engine, "remember_secret"):
        for t in found:
            engine.remember_secret(t, TOKEN_VAR)


def _look() -> None:
    known = getattr(sys.modules.get("yamlboard.versions"), "known", lambda: None)()
    if known is not None:  # None: no page was opened yet, so there is no version to look at
        known.called()


class _Calls:
    """What came, by how it ended, and the log of it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock, self._clock = threading.Lock(), clock
        self.counts = dict.fromkeys(OUTCOMES, 0)
        self._said: float | None = None
        self._unsaid = 0
        self._broken = ""

    def count(self, outcome: str) -> None:
        with self._lock:
            self.counts[outcome] += 1

    def accepted(self, caller: str) -> None:
        with self._lock:
            now = self._clock()
            if self._said is not None and now - self._said < LOGGED:
                self._unsaid += 1
                return
            more, self._said, self._unsaid = self._unsaid, now, 0
        log.info("hint from %s: looking at the versions in use%s", caller, f" ({more} more calls since the last line)" if more else "")

    def unreadable(self, why: str) -> None:
        with self._lock:
            new, self._broken = why != self._broken, why
        if new and why:
            log.error("hints: every call is refused: %s", why)


_serving: _Calls | None = None


def counts() -> dict[str, int] | None:
    """For ``metrics``; None: no server."""
    return dict(_serving.counts) if _serving else None


def answer(head: bytes, calls: _Calls, caller: str) -> int:
    """The status for a request's first line and headers, and what it asks for, done."""
    first, *lines = head.split(b"\r\n")
    parts = first.split(b" ")
    if len(parts) != 3 or not parts[2].startswith(b"HTTP/1."):
        calls.count(INVALID)
        return 400
    if parts[1] != PATH.encode():
        calls.count(INVALID)
        return 404
    if parts[0] != b"POST":
        calls.count(INVALID)
        return 405
    given = [v.strip() for k, _, v in (line.partition(b":") for line in lines) if k.lower() == b"authorization"]
    try:
        known = tokens()
    except TokenError as e:
        calls.unreadable(str(e))
        calls.count(REFUSED)
        return 401
    calls.unreadable("")
    _keep_out(known)
    sent = m[1] if len(given) == 1 and (m := _BEARER.fullmatch(given[0])) else b""
    right = False
    for t in known:  # each is compared, whatever the one before says
        right |= hmac.compare_digest(sent, t.encode())
    if not right:
        calls.count(REFUSED)
        return 401
    calls.count(ACCEPTED)
    _look()
    calls.accepted(caller)
    return 204


def _head(sock: socket.socket) -> bytes | int:
    """The request up to its empty line, or the status that says why not; 0: the caller went away."""
    until, got = time.monotonic() + SECONDS, b""
    while (end := got.find(b"\r\n\r\n")) < 0:
        if len(got) >= MAX_HEAD:
            return 431
        left = until - time.monotonic()
        if left <= 0:
            return 408
        sock.settimeout(left)
        try:
            more = sock.recv(MAX_HEAD - len(got))
        except TimeoutError:
            return 408
        if not more:
            return 0
        got += more
    return got[:end]


def serve(host: str, port: int) -> Callable[[], None]:
    """Answer on ``host`` and ``port`` from a thread; what stops it. ``OSError``: the address cannot be listened on. ``TokenError``."""
    tokens()
    calls, room = _Calls(), threading.BoundedSemaphore(AT_ONCE)

    class Handler(BaseRequestHandler):
        def handle(self) -> None:
            sock = self.request
            status = head if isinstance(head := _head(sock), int) else answer(head, calls, str(self.client_address[0]))
            if not status:
                return
            if status in (408, 431):
                calls.count(INVALID)
            extra = {401: "WWW-Authenticate: Bearer\r\n", 405: "Allow: POST\r\n"}.get(status, "")
            length = "" if status == 204 else "Content-Length: 0\r\n"
            sock.settimeout(SECONDS)
            sock.sendall(f"HTTP/1.1 {status} {_SAID[status]}\r\n{extra}{length}Connection: close\r\n\r\n".encode())
            # A body that was sent all the same is thrown away, a little of it: closed on it, the socket would take the answer back.
            with suppress(OSError):
                sock.shutdown(socket.SHUT_WR)
                sock.settimeout(1)
                for _ in range(8):
                    if not sock.recv(MAX_HEAD):
                        break

    class Server(ThreadingTCPServer):
        address_family = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][0]
        allow_reuse_address = os.name != "nt"  # on Windows it would share a port in use
        daemon_threads = True

        def process_request(self, request: socket.socket, client_address: object) -> None:  # type: ignore[override]
            if room.acquire(blocking=False):
                try:
                    super().process_request(request, client_address)  # type: ignore[arg-type]
                except BaseException:  # no thread could start
                    room.release()
                    raise
            else:
                calls.count(INVALID)
                self.shutdown_request(request)

        def process_request_thread(self, request: socket.socket, client_address: object) -> None:  # type: ignore[override]
            try:
                super().process_request_thread(request, client_address)  # type: ignore[arg-type]
            finally:
                room.release()

        def handle_error(self, *_args: object) -> None:
            """A client that went away: not a traceback on stderr."""

    global _serving
    server = Server((host, port), Handler)
    _serving = calls
    threading.Thread(target=server.serve_forever, name="yamlboard-hints", daemon=True).start()

    def stop() -> None:
        global _serving
        _serving = None
        server.shutdown()
        server.server_close()

    return stop
