"""The server that `yamlboard run` and `dev` start, set up before Streamlit runs it."""

from __future__ import annotations

import contextlib
import functools
import importlib
import inspect
import socket
import sys
from typing import Any

PAGES = ("yamlboard.board", "yamlboard.report_page", "yamlboard.dashboards")


def load() -> None:
    """Import what the pages need before the server answers, pandas and Altair above all: the first reader after a start
    waited 0.7 s for it, and the server now answers that much later (docs/reference/load.md)."""
    for name in PAGES:
        with contextlib.suppress(Exception):  # the page will say why, where its reader sees it
            importlib.import_module(name)


def no_delay() -> None:
    """Send small answers at once (``TCP_NODELAY``), on every connection of Streamlit's server.

    Streamlit 1.61 to 1.69 makes its listening socket without naming TCP, and asyncio then leaves the option off: the system
    holds back the end of each answer until the browser has acknowledged its start. A file of a few bytes took 44 ms in
    place of 0.6, and a first visit asks for 145 files (Linux, local connection, 2027-01-02: docs/reference/load.md).

    Set on the listening socket, from which accepted ones take it: seen on Linux; Windows documents it; not known on
    macOS. A connection made while the server still starts does not have it. Streamlit hands that socket to uvicorn's
    ``Server.startup``: if that changes, nothing is set, and one line says so.
    """
    try:
        from uvicorn import Server

        startup: Any = Server.startup
        fits = inspect.iscoroutinefunction(startup) and "sockets" in inspect.signature(startup).parameters
    except (ImportError, AttributeError):
        fits = False
    if not fits:
        print("yamlboard: this version of Streamlit's server is not known: the first visit may be slower (TCP_NODELAY not set)",
              file=sys.stderr)
        return

    @functools.wraps(startup)
    async def with_no_delay(self: Any, sockets: list[socket.socket] | None = None) -> None:
        for s in sockets or ():  # none: uvicorn opens its own, and names TCP
            if s.family in (socket.AF_INET, socket.AF_INET6):  # else a Unix socket, which has no such option
                with contextlib.suppress(OSError):  # the board serves without it too
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        await startup(self, sockets=sockets)

    Server.startup = with_no_delay  # type: ignore[method-assign]
