"""PROTOTYPE of docs/design/embedding.md: yamlboard's own board, its `gate` replaced by the host's signed token.

Run by start.py (`streamlit run serve.py`). It patches `yamlboard.board` from outside, so that src/ stays as it is.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any

import streamlit as st
from embed_token import Host, Refused, verify
from starlette.middleware import Middleware

import yamlboard
from yamlboard import access, board
from yamlboard.query import NotAllowed

SESSION = "yb:embed"  # {"claims", "exp"}: the verified identity, never the token
NONCE = "yb:embed_nonce"
CHANGED = "yb:embed_changed"  # the identity came or went: the whole page runs again
REFUSALS = "yb:embed_refusals"
MAX_REFUSALS = 3  # then the session stops asking: a broken host is not asked for ever
KEY = "yb:embed_broker"
PAGES = Path(yamlboard.__file__).with_name("board_pages")
LOG = logging.getLogger("yamlboard.embed")

_config = json.loads(Path(os.environ["EMBED_CONFIG"]).read_text(encoding="utf-8"))
HOST = Host(_config["issuer"], _config["audience"], tuple(_config["origins"]), Path(_config["keys"]),
            tuple(_config["domains"]))

JS = """
const stops = new WeakMap()  // Streamlit calls the function again on new data, and its cleanup only on unmount
export default function (component) {
  const { data, parentElement, setTriggerValue } = component
  const timers = []
  const stop = () => { window.removeEventListener("message", onMessage); timers.forEach(clearTimeout) }
  let tries = 0
  function ask() {
    // targetOrigin: the browser delivers it only if the parent is an application the board lists
    for (const origin of data.origins)
      window.parent.postMessage({ type: "yamlboard:token-request", nonce: data.nonce }, origin)
    if (++tries < 5) timers.push(setTimeout(ask, 2000))
  }
  function onMessage(e) {
    if (e.source !== window.parent || !data.origins.includes(e.origin)) return
    const m = e.data ?? {}
    if (m.type === "yamlboard:end") setTriggerValue("ended", true)
    if (m.type !== "yamlboard:token" || m.nonce !== data.nonce || typeof m.token !== "string") return
    window.removeEventListener("message", onMessage)
    setTriggerValue("token", m.token)
  }
  stops.get(parentElement)?.()
  stops.set(parentElement, stop)
  if (window.parent === window || !data.ask) return stop  // opened on its own: nobody to ask
  window.addEventListener("message", onMessage)
  timers.push(setTimeout(ask, data.renew_in * 1000))
  if (data.lapse_in !== null) timers.push(setTimeout(() => setTriggerValue("ended", true), data.lapse_in * 1000))
  return stop
}
"""


def _session() -> dict[str, Any] | None:
    held = st.session_state.get(SESSION)
    return held if held and held["exp"] > time.time() else None


def _end() -> None:
    for key in (SESSION, board.RIGHTS, board.READER):
        st.session_state.pop(key, None)
    st.session_state[CHANGED] = True


def _authorize(claims: dict[str, Any]) -> str | None:
    """What `access.yml` gives this reader now, into the session; why it refuses them, and then nothing is left."""
    state, rules = st.session_state, access.load(board.reports_dir())
    who = rules.reader(claims)
    if why := rules.refusal(who):
        state.pop(board.RIGHTS, None)
        state.pop(board.READER, None)
        return why
    state[board.RIGHTS], state[board.READER] = rules.rights_of(who), rules.reader_values(who)
    return None


def _on_token() -> None:
    state = st.session_state
    token, nonce = state[KEY].token, state.get(NONCE)
    if not token:
        return
    state[NONCE] = secrets.token_urlsafe(32)  # used once, whatever the answer
    try:
        claims, exp = verify(token, HOST, nonce)
    except Refused as e:  # a bad token gives nothing and takes nothing: a valid session runs to its own end
        state[REFUSALS] = state.get(REFUSALS, 0) + 1
        LOG.warning("embed token refused: %s", e)
        return
    held = _session()
    if held and held["claims"]["sub"] != claims["sub"]:  # one session, one reader
        LOG.warning("embed token refused: another reader")
        _end()
        return
    state[SESSION], state[REFUSALS] = {"claims": claims, "exp": exp}, 0
    before = (state.get(board.RIGHTS), state.get(board.READER))
    _authorize(claims)  # at each renewal: the email or access.yml may have changed since the last one
    state[CHANGED] = (held or {}).get("claims") != claims or before != (state.get(board.RIGHTS), state.get(board.READER))


@st.fragment
def _broker() -> None:
    """The component that asks the host for tokens. In a fragment: a renewal does not run the page again."""
    state = st.session_state
    state.setdefault(NONCE, secrets.token_urlsafe(32))
    held = _session()
    left = held["exp"] - time.time() if held else None
    st.components.v2.component("yamlboard_embed", js=JS)(
        key=KEY, on_token_change=_on_token, on_ended_change=_end,
        data={"nonce": state[NONCE], "origins": list(HOST.origins), "ask": state.get(REFUSALS, 0) < MAX_REFUSALS,
              "renew_in": left / 2 if held else 0, "lapse_in": left})
    if state.pop(CHANGED, False):
        st.rerun(scope="app")


def gate() -> None:
    state = st.session_state
    if os.environ.get("EMBED_CHECK") and any("eyJ" in repr(state[k]) for k in state):
        LOG.error("CHECK a token is kept in the session")
    # app.py names its pages after `gate`. A first run that stops here without them loses the address: Streamlit opens
    # the default page and drops `?report=` (seen 2026-12-24 on 1.64). The real change is to name them first there.
    st.navigation([st.Page(PAGES / "report.py", default=True), st.Page(PAGES / "dashboard.py")], position="hidden")
    _broker()
    held = _session()
    if held is None:
        state.pop(board.RIGHTS, None)
        state.pop(board.READER, None)
        if state.get(REFUSALS, 0) >= MAX_REFUSALS:
            st.error("The application did not prove who you are. Reload its page, or tell its team.")
        else:
            st.info("This board opens inside its application, which says who you are.")
        st.stop()
    if why := _authorize(held["claims"]):
        st.warning(f"This board does not open: {why}.")
        st.stop()


_logged_reader = board.logged_reader


def logged_reader() -> contextlib.AbstractContextManager[None]:
    """Around every query of the board, a cached one too: a fragment's rerun skips `gate`, not this."""
    if _session() is None:
        raise NotAllowed("Your session in the application has ended.")
    state = st.session_state
    # board.py reads absent rights as "no access control": refused at a renewal, or its answer not yet applied by `gate`
    if board.RIGHTS not in state or board.READER not in state or state.get(CHANGED):
        raise NotAllowed("Your rights have changed: the page is about to reload.")
    return _logged_reader()


class FrameAncestors:
    """Only the listed applications may show the board in a frame."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        async def with_header(message: Any) -> None:
            if message["type"] == "http.response.start":
                policy = "frame-ancestors " + " ".join(HOST.origins)
                if not os.environ.get("EMBED_NO_POLICY"):  # check_browser.py: what is left without the header
                    message["headers"] = [*message.get("headers", []), (b"content-security-policy", policy.encode())]
            await send(message)
        await self.app(scope, receive, with_header if scope["type"] == "http" else send)


board.gate = gate
board.logged_reader = logged_reader
board.claims = lambda: (held := _session()) and held["claims"]
app = st.App(str(Path(yamlboard.__file__).with_name("app.py")), middleware=[Middleware(FrameAncestors)])
