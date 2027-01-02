"""The server that `yamlboard run` and `dev` start, set up before Streamlit runs it."""

from __future__ import annotations

import contextlib
import functools
import importlib
import inspect
import socket
import sys
import threading
from pathlib import Path
from typing import Any

from yamlboard import compressed

PAGES = ("yamlboard.board", "yamlboard.report_page", "yamlboard.dashboards")
SLOW = 5  # seconds to load one of them before a line says so: it takes 0.7 (4 CPUs, 2027-01-02)


def load() -> None:
    """Import what the pages need before the server answers, pandas and Altair above all: the first reader after a start
    waited 0.7 s for it, and the server now answers that much later (docs/reference/load.md)."""
    for name in PAGES:
        slow = threading.Timer(SLOW, print, [f"yamlboard: still loading {name}; the board answers after that"], {"file": sys.stderr, "flush": True})
        slow.daemon = True
        slow.start()
        try:
            with contextlib.suppress(Exception):  # the page will say why, where its reader sees it
                importlib.import_module(name)
        except SystemExit:
            print(f"yamlboard: not starting: {name}, or a library it loads, asked to stop", file=sys.stderr)
            raise
        finally:
            slow.cancel()


def _files() -> frozenset[str]:
    """The paths of Streamlit's scripts and styles; none where they are not where we know them."""
    try:
        from streamlit import config, file_util

        return compressed.paths(Path(file_util.get_static_dir()), config.get_option("server.baseUrlPath") or "")
    except (ImportError, AttributeError, OSError, RuntimeError, TypeError):  # Streamlit's own, which may change
        return frozenset()


def set_up_server() -> None:
    """Send small answers at once (``TCP_NODELAY``), on every connection of Streamlit's server, and its files compressed.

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
    except (ImportError, AttributeError, TypeError, ValueError):
        fits = False
    if not fits:
        print("yamlboard: this version of Streamlit's server is not known: the first visit may be slower (TCP_NODELAY not set, files not compressed)",
              file=sys.stderr)
        return

    @functools.wraps(startup)
    async def set_up(self: Any, sockets: list[socket.socket] | None = None) -> None:
        for s in sockets or ():  # none: uvicorn opens its own, and names TCP
            if s.family in (socket.AF_INET, socket.AF_INET6):  # else a Unix socket, which has no such option
                with contextlib.suppress(OSError):  # the board serves without it too
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        config = getattr(self, "config", None)
        app, files = getattr(config, "loaded_app", None), _files()  # the first is what each connection is given
        if app and files:
            config.loaded_app = compressed.Compressed(app, files)
        else:
            print("yamlboard: this version of Streamlit's server is not known: its files are not compressed", file=sys.stderr)
        await startup(self, sockets=sockets)

    Server.startup = set_up  # type: ignore[method-assign]
