"""Streamlit's own scripts and styles, sent compressed: 5.25 MiB of files on a first visit, 1.82 so (docs/reference/load.md).

Streamlit leaves that to a proxy, as doing it at each request would cost the server more than it gains. Here each file is
compressed once, when a browser first asks for it, and kept: there are a few hundred, and their names change with their content.
Nothing else is compressed: no page, no result, no file a reader downloads.

Who asks may not be signed in, and Streamlit serves a file under any spelling of its path (``/static/js/./x.js``). So the paths are known
beforehand, one a file: what is kept cannot pass these files, about 6 MB compressed for Streamlit 1.64, and any other path costs what it did.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
from collections.abc import Awaitable, Callable, Collection
from pathlib import Path
from typing import Any

App = Callable[[Any, Callable[[], Awaitable[Any]], Callable[[Any], Awaitable[None]]], Awaitable[None]]
Packed = tuple[list[tuple[bytes, bytes]], bytes]

FOLDERS = ("static/js", "static/css")
LEAST = 1000  # bytes: a smaller file fits in one packet as it is
LONGEST = 5  # seconds for the server to hand over a file, which takes it milliseconds: after that it is sent as it is
NEVER = (b"range", b"if-none-match", b"if-modified-since")  # the answer may not be the file


def paths(static: Path, base: str) -> frozenset[str]:
    """The one path of each file to compress, of the ``static`` folder that Streamlit serves under ``base`` (``server.baseUrlPath``)."""
    start = f"/{base.strip('/')}" if base.strip("/") else ""
    return frozenset(f"{start}/{folder}/{file.name}" for folder in FOLDERS if (static / folder).is_dir()
                     for file in (static / folder).iterdir() if file.suffix in (".js", ".css") and file.stat().st_size >= LEAST)


def accepts(header: bytes) -> bool:
    """Whether a browser, or the proxy that asks for it, takes gzip."""
    taken = {}
    for one in header.decode("latin-1").lower().split(","):
        name, _, weight = one.partition(";")
        taken[name.strip()] = weight.replace(" ", "") not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return taken.get("gzip", taken.get("*", False))


class Compressed:
    """``app``, its files at ``paths`` compressed for who accepts it. A proxy that compresses leaves them as they come: they
    say that they are (``Content-Encoding``)."""

    def __init__(self, app: App, paths: Collection[str]) -> None:
        self.app, self.paths = app, paths
        self._kept: dict[str, Packed] = {}
        self._making: dict[str, asyncio.Task[Packed | None]] = {}
        self._left: set[str] = set()  # the files that stay as they are

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "GET" or (path := scope["path"]) not in self.paths or scope.get("raw_path", path.encode()) != path.encode():
            await self.app(scope, receive, send)
            return
        asked = [name for name, _ in scope["headers"]]
        if not accepts(b",".join(value for name, value in scope["headers"] if name == b"accept-encoding")) or any(h in asked for h in NEVER):
            await self.app(scope, receive, self._varies(send))
            return
        if (kept := self._kept.get(path) or (None if path in self._left else await self._made(scope, path))) is None:
            await self.app(scope, receive, self._varies(send))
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

    async def _made(self, scope: Any, path: str) -> Packed | None:
        """This file compressed, once for all who ask for it meanwhile, and whoever of them leaves. None: each asks for it as it is."""
        if (making := self._making.get(path)) is None:
            making = self._making[path] = asyncio.create_task(self._make(scope, path))
            making.add_done_callback(lambda _: self._making.pop(path))
        return await asyncio.shield(making)

    async def _make(self, scope: Any, path: str) -> Packed | None:
        with contextlib.suppress(Exception):  # each will have its own, as without this
            start, body = await asyncio.wait_for(self._answer(scope), LONGEST)
            if (made := await self._compress(start, body)) is not None:
                self._kept[path] = made
                return made
            if start.get("status") == 200:  # until the board starts again; any other answer may not be the same the next time
                self._left.add(path)
        return None

    async def _answer(self, scope: Any) -> tuple[Any, bytes]:
        """The file, asked for in nobody's name: many may get it."""
        start: Any = {}
        parts: list[bytes] = []
        whole = asyncio.Event()

        async def keep(message: Any) -> None:
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                parts.append(bytes(message.get("body", b"")))
                if not message.get("more_body"):
                    whole.set()

        body = [{"type": "http.request", "body": b"", "more_body": False}]

        async def receive() -> Any:
            if body:
                return body.pop()
            await whole.wait()  # Streamlit 1.69 listens meanwhile for who leaves: nobody, before the end
            return {"type": "http.disconnect"}

        # ``http.response.pathsend`` would hand over a path, not the bytes.
        plain = {**scope, "headers": [(k, v) for k, v in scope["headers"] if k == b"host"],
                 "extensions": {k: v for k, v in (scope.get("extensions") or {}).items() if k != "http.response.pathsend"}}
        asking, ended = asyncio.ensure_future(self.app(plain, receive, keep)), asyncio.ensure_future(whole.wait())
        try:
            await asyncio.wait({asking, ended}, return_when=asyncio.FIRST_COMPLETED)
            if not whole.is_set():
                await asking  # its error, or an answer cut short
                raise EOFError("an answer without an end")
        finally:  # the whole file is enough: what the server does after it is not waited for
            for task in (asking, ended):
                task.cancel()
            asking.add_done_callback(lambda task: task.cancelled() or task.exception())  # seen: not one for the log
        return start, b"".join(parts)

    @staticmethod
    async def _compress(start: Any, body: bytes) -> Packed | None:
        """What to send for this file from now on; None: it stays as it is. Only what Streamlit says never changes, for anybody."""
        headers = [(k.lower(), v) for k, v in start.get("headers", [])]
        said = dict(headers)
        if (start.get("status") != 200 or b"content-encoding" in said or b"set-cookie" in said or b"immutable" not in said.get(b"cache-control", b"")
                or not any(kind in said.get(b"content-type", b"") for kind in (b"javascript", b"css"))):
            return None
        packed = await asyncio.to_thread(gzip.compress, body, 6, mtime=0)  # 20 ms for the largest of a visit: not on the loop
        dropped = (b"content-length", b"etag", b"last-modified", b"accept-ranges", b"vary")  # of the file as it is
        return ([(k, v) for k, v in headers if k not in dropped]
                + [(b"content-length", str(len(packed)).encode()), (b"content-encoding", b"gzip"), (b"vary", b"Accept-Encoding")], packed)
