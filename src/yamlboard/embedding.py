"""A session of the board inside another application's page: who its reader is, and until when (docs/design/embedding.md).

A session is of one kind from its first run to its last. A frame's (``FRAME``) knows its reader by the application's token
alone, never by the sign-in cookie, which reaches it when both sites share a parent domain; every other session never takes
a token. Neither falls back to the other, nor to a board without sign-in.

The token itself is not kept: ``hand`` checks it, and the identity it gives lasts as long as it did.
"""

from __future__ import annotations

import logging
import os
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import streamlit as st

from yamlboard.access import Access
from yamlboard.embed_token import Identity, Refused, verify

log = logging.getLogger("yamlboard")

FRAME = "yb:embed"  # True in a frame's session, False in any other; absent: `gate` has not run
_IDENTITY = "yb:embed_identity"
_NONCE = "yb:embed_nonce"
_LAST = "yb:embed_last"  # (issuer, subject) of the last reader, whose choices the session holds
_TRIES = "yb:embed_tries"  # tokens refused in a row
VAR = "YAMLBOARD_EMBED"  # set by `yamlboard run` when `access.yml` has `embed`: only then are there pages for a frame
_KEY = "yb:embed_broker"
MAX_TRIES = 3  # then the session takes no other: signatures are not checked without end


# The report alone: Streamlit's header, its menu and the empty sidebar are the board's own.
BARE = """<style>
header[data-testid="stHeader"], section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
[data-testid="stExpandSidebarButton"] { display: none !important; }
[data-testid="stMainBlockContainer"] { max-width: none; padding: 1rem 1.5rem; }
</style>"""
# Asks the page around the frame for a token, halfway through the time of the one before. A message goes to a listed
# application or to nobody (``targetOrigin``), and one is heard only from the parent window, on a listed site.
JS = """
const stops = new WeakMap()  // Streamlit calls the function again on new data, and its cleanup only on unmount
export default function (component) {
  const { data, parentElement, setTriggerValue } = component
  const timers = []
  const stop = () => { window.removeEventListener("message", heard); timers.forEach(clearTimeout) }
  let wait = 1000
  function ask() {
    for (const origin of data.origins)
      window.parent.postMessage({ type: "yamlboard:token-request", nonce: data.nonce }, origin)
    timers.push(setTimeout(ask, wait))  // the application may still be loading, or out of reach
    wait = Math.min(wait * 2, 30000)
  }
  function heard(e) {
    if (e.source !== window.parent || !data.origins.includes(e.origin)) return
    const m = e.data ?? {}
    // Not when nobody is here: each answer would run the page, which asks again
    if (m.type === "yamlboard:end" && data.lapse_in !== null) setTriggerValue("ended", true)
    if (m.type !== "yamlboard:token" || m.nonce !== data.nonce || typeof m.token !== "string") return
    stop()
    setTriggerValue("token", m.token)
  }
  stops.get(parentElement)?.()
  stops.set(parentElement, stop)
  if (window.parent === window) return stop  // opened on its own: nobody to ask
  window.addEventListener("message", heard)
  if (data.ask) timers.push(setTimeout(ask, data.renew_in * 1000))
  if (data.lapse_in !== null) timers.push(setTimeout(() => setTriggerValue("lapsed", true), data.lapse_in * 1000 + 200))
  return stop
}
"""


def offered() -> bool:
    """Whether this board has pages for other applications."""
    return os.environ.get(VAR) == "1"


def broker(origins: list[str], on_token: Callable[[object], None]) -> None:
    """The component that asks the application for tokens and hands them to ``on_token``. Shows nothing."""
    who, state = identity(), st.session_state
    left = who.ends - time.time() if who else None

    def taken() -> None:
        on_token(state[_KEY].token)

    st.components.v2.component("yamlboard_embed", js=JS)(
        key=_KEY, on_token_change=taken, on_ended_change=end, on_lapsed_change=lambda: None,
        data={"nonce": nonce(), "origins": origins, "ask": not closed(), "renew_in": left / 2 if left else 0,
              "lapse_in": left})


def while_here(build: Callable[[], Any], session: Any) -> Callable[[], Any]:
    """``build`` for as long as the reader of now is there. For what runs outside the page, where ``st.session_state`` is
    empty: ``session`` is the session's own state."""
    who = identity()

    def checked() -> Any:
        now = session.filtered_state.get(_IDENTITY)
        if who is None or now is None or now.key != who.key or time.time() >= now.ends:
            raise PermissionError("the reader's session has ended")
        return build()

    return checked


def framed() -> bool:
    return st.session_state.get(FRAME) is True


def is_kind(frame: bool) -> bool:
    """Whether this session is of that kind; the first call decides which one it is."""
    return st.session_state.setdefault(FRAME, frame) is frame


def identity() -> Identity | None:
    """The reader of this frame; None: none yet, or their time is over."""
    held = st.session_state.get(_IDENTITY) if framed() else None
    return held if held is not None and time.time() < held.ends else None


def closed() -> bool:
    """Too many tokens were refused: the application is not asked again."""
    return st.session_state.get(_TRIES, 0) >= MAX_TRIES


def nonce() -> str:
    """What the next token must answer: this session's own, and good once."""
    return st.session_state.setdefault(_NONCE, secrets.token_urlsafe(32))


def hand(token: object, rules: Access | None, folder: Path) -> bool:
    """The application gave ``token``: whether it names the reader. A bad one gives nothing and takes nothing away: the
    reader there keeps the time they had."""
    state = st.session_state
    if not framed() or closed() or rules is None:
        return False
    asked = state.pop(_NONCE, None)  # good once, whatever the answer
    try:
        if asked is None:
            raise Refused("nonce")
        who = verify(token, rules.embed, folder, asked)
    except Refused as e:
        state[_TRIES] = state.get(_TRIES, 0) + 1
        log.warning("embed token refused: %s%s", e, "; no other is taken in this session" if closed() else "")
        return False
    if state.get(_LAST, who.key[:2]) != who.key[:2]:
        forget_reader()
    state[_IDENTITY], state[_LAST], state[_TRIES] = who, who.key[:2], 0
    log.info("embed token accepted: application %s, reader %r, %s", who.issuer, who.subject, who.email)
    return True


def end() -> None:
    """The application says that its reader left."""
    st.session_state.pop(_IDENTITY, None)


def forget_reader() -> None:
    """Another reader comes: nothing of the one before stays, neither rights nor choices."""
    for key in [k for k in st.session_state if k not in (FRAME, _TRIES)]:
        del st.session_state[key]
