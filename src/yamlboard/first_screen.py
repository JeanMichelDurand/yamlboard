"""A dashboard's charts in the order its reader sees them: those on screen first (docs/design/first-paint.md).

The browser draws what it has received when it gets to it: sent at once, the charts on screen appear with all those below. So the
page makes one screen of charts, lets the browser draw them, and goes on with the next. That is for results that are there. As
soon as one has to be waited for, all the charts left are started, and each is drawn once its rows are there.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, wait
from typing import Any, TypeVar

import streamlit as st

S, T = TypeVar("S"), TypeVar("T")

HEIGHT = 900  # the window's, in pixels, until the browser has said (``follow``): a laptop's
HEIGHTS = (300, 4000)  # what a browser may say: a page is never cut into more screens than that, nor its charts sent at once
ABOVE = 300  # what is over a dashboard's first row: its title, its filters
AROUND = 130  # a card's title, its margins and the gap under it
# Seconds the browser is left to draw a screen. On 10 charts of 5 series, the last one on screen after 332 ms without it, 222 with
# 30 ms, 186 with 80, 191 with 120 (Chromium on the same machine, 4 CPUs, 2027-01-02).
PAUSE = 0.08
READY = 0.03  # seconds to wait for a result: one that is in the cache takes a few milliseconds
WINDOW = "yb:window"  # the session's: the height its browser said
KEY = "yb:window_height"  # the component's

# Once the page has settled, then when the window changes. Inside a fragment: it runs alone, not the page. Streamlit calls this again
# at each run, on the same element, without calling what it returned: the element holds the one timer and what Python knows.
JS = """
export default function (component) {
  const { data, parentElement: here, setStateValue } = component
  here.known = data.known
  if (here.changed) return here.stop
  const tell = () => { if (Math.abs(window.innerHeight - here.known) > 60) setStateValue("height", window.innerHeight) }
  here.changed = () => { clearTimeout(here.later); here.later = setTimeout(tell, 500) }
  here.stop = () => { clearTimeout(here.later); window.removeEventListener("resize", here.changed); here.changed = null }
  here.later = setTimeout(tell, 1000)
  window.addEventListener("resize", here.changed)
  return here.stop
}
"""


def _said(value: Any) -> int:
    """A window's height from what a browser sent, which may be anything."""
    if not isinstance(value, int | float) or isinstance(value, bool) or math.isnan(value):
        return HEIGHT
    return int(min(max(value, HEIGHTS[0]), HEIGHTS[1]))


def height() -> int:
    """This reader's window."""
    return st.session_state.get(WINDOW, HEIGHT)


@st.fragment
def follow() -> None:
    """Ask the browser for the height of its window, for the next dashboard this reader opens."""
    def said() -> None:  # before the fragment runs, which tells the browser what is known
        st.session_state[WINDOW] = _said(st.session_state[KEY].get("height"))

    st.components.v2.component("yamlboard_window", js=JS)(data={"known": height()}, key=KEY, height=0, on_height_change=said)


def screens(rows: Iterable[S], tall: Callable[[S], int], window: int = HEIGHT) -> list[list[S]]:
    """Rows of charts, each ``tall`` pixels, by the screen of a ``window`` they begin on."""
    out: list[list[S]] = []
    top, last = ABOVE, -1
    for row in rows:
        if top // window != last:
            last = top // window
            out.append([])
        out[-1].append(row)
        top += tall(row) + AROUND
    return out


def pause() -> None:
    """Let the browser draw. The page's thread alone waits, and holds nothing: no lock, no connection. Without a browser (a
    test, a figure made for an email) there is nothing to wait for."""
    if st.context.headers:
        time.sleep(PAUSE)


def in_order(parts: Sequence[S], start: Callable[[S], Mapping[Future[Any], T]], pause: Callable[[], None] = pause) -> Iterator[tuple[Future[Any], T]]:
    """Each future that ``start`` gives for the ``parts``, a screen each, once it is done; the first of them when several are.
    A part is started once those of the part before were given, and ``pause`` called; or at once, when one is not ready."""
    left: dict[Future[Any], T] = {}

    def ready(timeout: float | None) -> tuple[Future[Any], T] | None:
        done = wait(left, timeout, FIRST_COMPLETED).done
        future = next((f for f in left if f in done), None)
        return None if future is None else (future, left.pop(future))

    late = False
    for n, part in enumerate(parts):
        left |= start(part)
        if n == len(parts) - 1:
            break
        while left and not late:
            if (one := ready(READY)) is None:
                late = True
            else:
                yield one
        if not late:
            pause()
    while left:
        yield ready(None)  # type: ignore[misc]  # without a limit, there is one
