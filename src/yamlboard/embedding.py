"""A session of the board inside another application's page: who its reader is, and until when (docs/design/embedding.md).

A session is of one kind from its first run to its last. A frame's (``FRAME``) knows its reader by the application's token
alone, never by the sign-in cookie, which reaches it when both sites share a parent domain; every other session never takes
a token. Neither falls back to the other, nor to a board without sign-in.

The token itself is not kept: ``hand`` checks it, and the identity it gives lasts as long as it did.
"""

from __future__ import annotations

import logging
import secrets
import time
from pathlib import Path

import streamlit as st

from yamlboard.access import Access
from yamlboard.embed_token import Identity, Refused, verify

log = logging.getLogger("yamlboard")

FRAME = "yb:embed"  # True in a frame's session, False in any other; absent: `gate` has not run
_IDENTITY = "yb:embed_identity"
_NONCE = "yb:embed_nonce"
_LAST = "yb:embed_last"  # (issuer, subject) of the last reader, whose choices the session holds
_TRIES = "yb:embed_tries"  # tokens refused in a row
MAX_TRIES = 3  # then the session takes no other: signatures are not checked without end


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
