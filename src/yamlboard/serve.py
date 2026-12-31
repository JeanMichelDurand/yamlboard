"""The board served to other applications too: what ``yamlboard run`` starts in place of ``app.py`` when ``access.yml`` has
``embed`` (docs/design/embedding.md). The same board, with one header: which sites may show a page of it in a frame.

Without ``embed`` nothing of this runs, and the board sends the headers Streamlit does.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import streamlit as st
from starlette.middleware import Middleware

from yamlboard import access, deployed

FRAMES = ("embed", "embed-dashboard")  # the pages for other applications (app.py), the last part of their address
_FRESH = 5  # seconds access.yml is not read again: a page is some twenty answers


class FrameAncestors:
    """``Content-Security-Policy: frame-ancestors`` on every answer: the applications' sites on the pages made for them,
    this site alone on the others. While ``access.yml`` does not load, nobody."""

    def __init__(self, app: Any, folder: str) -> None:
        self.app, self.folder = app, folder
        self.read, self.sites = 0.0, "'none'"

    def allowed(self, sent: bytes | None) -> str:
        """The sites that may frame the address ``sent``, its path as the browser wrote it. Not the decoded one: Streamlit's page
        picks what it shows from the address as written, and shows the ordinary board for ``/x%2Fembed``."""
        base = st.get_option("server.baseUrlPath").strip("/")
        root = f"/{base}/" if base else "/"
        if sent is None or b"%" in sent or sent not in {(root + page).encode() for page in FRAMES}:
            return "'self'"
        if time.monotonic() - self.read > _FRESH or not self.read:
            try:
                rules = access.load(copy.current().folder if (copy := deployed.known()) else self.folder)  # none yet: no page was drawn
                origins = dict.fromkeys(o for host in rules.embed for o in host.origins) if rules else ()
            except (access.AccessError, deployed.Closed):
                origins = ()
            self.sites, self.read = " ".join(origins) or "'none'", time.monotonic()
        return self.sites

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        policy = f"frame-ancestors {self.allowed(scope.get('raw_path'))}".encode()

        async def with_policy(message: Any) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), (b"content-security-policy", policy)]}
            await send(message)

        await self.app(scope, receive, with_policy)


app = st.App(Path(__file__).with_name("app.py"),
             middleware=[Middleware(FrameAncestors, folder=os.environ.get("YAMLBOARD_REPORTS", ""))])
