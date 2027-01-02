"""Streamlit's own scripts and styles, sent compressed: 5.25 MiB of files on a first visit, 1.82 so (docs/reference/load.md).

Streamlit leaves that to a proxy, as doing it at each request would cost the server more than it gains. Here each file is
compressed once, when a browser first asks for it, and kept: there are a few hundred, and their names change with their content.
Nothing else is compressed: no page, no result, no file a reader downloads.
"""

from __future__ import annotations

import asyncio
import gzip
from collections.abc import Awaitable, Callable
from typing import Any

App = Callable[[Any, Callable[[], Awaitable[Any]], Callable[[Any], Awaitable[None]]], Awaitable[None]]

FOLDERS = ("/static/js/", "/static/css/")
LEAST = 1000  # bytes: a smaller file fits in one packet as it is
MOST = 16 * 2**20  # bytes kept: all of Streamlit 1.64's take 6
NEVER = (b"range", b"if-none-match", b"if-modified-since")  # the answer may not be the file


def accepts(header: bytes) -> bool:
    """Whether a browser, or the proxy that asks for it, takes gzip."""
    for one in header.decode("latin-1").lower().split(","):
        name, _, weight = one.partition(";")
        if name.strip() in ("gzip", "*"):
            return weight.replace(" ", "") not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return False


class Compressed:
    """``app``, its files under ``FOLDERS`` compressed for who accepts it. A proxy that compresses leaves them as they come: they
    say that they are (``Content-Encoding``)."""

    def __init__(self, app: App) -> None:
        self.app = app
        self._kept: dict[str, tuple[list[tuple[bytes, bytes]], bytes]] = {}
        self._used = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "GET" or not any(f in scope["path"] for f in FOLDERS):
            await self.app(scope, receive, send)
            return
        asked = dict(scope["headers"])
        if not accepts(asked.get(b"accept-encoding", b"")) or any(h in asked for h in NEVER):
            await self.app(scope, receive, self._varies(send))
            return
        if (kept := self._kept.get(scope["path"])) is None:
            start, body = await self._answer(scope, receive)
            kept = await self._compress(scope["path"], start, body)
            if kept is None:
                await send(start)
                await send({"type": "http.response.body", "body": body})
                return
        headers, packed = kept
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": packed})

    @staticmethod
    def _varies(send: Any) -> Any:
        """The same answer, which says that it depends on who asks: a cache on the way keeps one for each."""
        async def told(message: Any) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), (b"vary", b"Accept-Encoding")]}
            await send(message)
        return told

    async def _answer(self, scope: Any, receive: Any) -> tuple[Any, bytes]:
        start: Any = {}
        parts: list[bytes] = []

        async def keep(message: Any) -> None:
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                parts.append(bytes(message.get("body", b"")))

        # ``http.response.pathsend`` would hand over a path, not the bytes.
        plain = {**scope, "extensions": {k: v for k, v in (scope.get("extensions") or {}).items() if k != "http.response.pathsend"}}
        await self.app(plain, receive, keep)
        return start, b"".join(parts)

    async def _compress(self, path: str, start: Any, body: bytes) -> tuple[list[tuple[bytes, bytes]], bytes] | None:
        """What to send for this file from now on; None: it stays as it is. Only what Streamlit says never changes is kept: a name it
        does not know gives its page."""
        headers = [(k.lower(), v) for k, v in start.get("headers", [])]
        said = dict(headers)
        if (start.get("status") != 200 or len(body) < LEAST or b"content-encoding" in said or b"immutable" not in said.get(b"cache-control", b"")
                or not any(kind in said.get(b"content-type", b"") for kind in (b"javascript", b"css"))):
            return None
        packed = await asyncio.to_thread(gzip.compress, body, 6, mtime=0)  # 20 ms for the largest of a visit: not on the loop
        dropped = (b"content-length", b"etag", b"last-modified", b"accept-ranges", b"vary")  # of the file as it is
        out = ([(k, v) for k, v in headers if k not in dropped]
               + [(b"content-length", str(len(packed)).encode()), (b"content-encoding", b"gzip"), (b"vary", b"Accept-Encoding")], packed)
        if path not in self._kept and self._used + len(packed) <= MOST:
            self._kept[path] = out
            self._used += len(packed)
        return out
