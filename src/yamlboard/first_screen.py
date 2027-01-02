"""A dashboard's charts in the order its reader sees them: those on screen first (docs/design/first-paint.md).

The browser draws what it has received when it gets to it: sent at once, the charts on screen appear with all those below. So the
page makes one screen of charts, lets the browser draw them, and goes on with the next. That is for results that are there. As
soon as one has to be waited for, all the charts left are started, and each is drawn once its rows are there.

Only when a dashboard opens, at its top. On one that is open, its reader may be anywhere on the page: a click or a change draws the
charts all together, as what is below would otherwise come after what nobody looks at.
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
NARROW = 640  # pixels: on a window up to that wide, Streamlit puts columns under each other
WINDOW = "yb:window"  # the session's: the height and the width its browser said
OPEN = "yb:open_dashboard"  # the session's: the dashboard whose first screen it has been sent
KEY = "yb:window_height"  # the component's

# Once the page has settled, then when the window changes. Inside a fragment: it runs alone, not the page. Streamlit calls this again
# at each run, on the same element, without calling what it returned: the element holds the one timer and what Python knows.
JS = """
export default function (component) {
  const { data, parentElement: here, setStateValue } = component
  here.known = data
  if (here.changed) return here.stop
  const tell = () => {
    const { innerHeight: height, innerWidth: width } = window, { known, narrow, limit } = here.known
    if (Math.abs(height - known) > 60 || (width <= limit) !== narrow) setStateValue("size", [height, width])
  }
  here.changed = () => { clearTimeout(here.later); here.later = setTimeout(tell, 500) }
  here.stop = () => { clearTimeout(here.later); window.removeEventListener("resize", here.changed); here.changed = null }
  here.later = setTimeout(tell, 1000)
  window.addEventListener("resize", here.changed)
  return here.stop
}
"""


def _said(value: Any) -> tuple[int, bool]:
    """A window's height, and whether it is narrow, from what a browser sent, which may be anything."""
    def number(one: Any) -> bool:
        return isinstance(one, int | float) and not isinstance(one, bool) and not math.isnan(one)

    if not isinstance(value, list | tuple) or len(value) != 2 or not all(map(number, value)):
        return HEIGHT, False
    return int(min(max(value[0], HEIGHTS[0]), HEIGHTS[1])), 0 < value[1] <= NARROW


@st.fragment
def follow() -> None:
    """Ask the browser for the size of its window, for the next dashboard this reader opens."""
    def said() -> None:  # before the fragment runs, which tells the browser what is known
        if (told := st.session_state.get(KEY)) is not None:  # None: its reader had changed page meanwhile
            st.session_state[WINDOW] = _said(told.get("size"))

    height, narrow = st.session_state.get(WINDOW, (HEIGHT, False))
    st.components.v2.component("yamlboard_window", js=JS)(data={"known": height, "narrow": narrow, "limit": NARROW}, key=KEY, height=0,
                                                          on_size_change=said)


def parts(dashboard: str, rows: Sequence[Sequence[S]], tall: Callable[[S], int]) -> list[list[Sequence[S]]]:
    """The rows of charts of a ``dashboard``, each chart ``tall`` pixels, by what is drawn together: a screen of this reader's window,
    or all of them when it is open already."""
    if st.session_state.get(OPEN) == dashboard:
        return [[*rows]]
    left()  # the one before, also where this one holds on a screen
    height, narrow = st.session_state.get(WINDOW, (HEIGHT, False))
    return screens(rows, lambda row: sum(tall(one) + AROUND for one in row) - AROUND if narrow else max(map(tall, row)), height)


def opened(dashboard: str) -> None:
    """Its first screen was sent."""
    st.session_state[OPEN] = dashboard


def left() -> None:
    """Something else is shown: the dashboard its reader comes back to opens again, at its top."""
    st.session_state.pop(OPEN, None)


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


def in_order(parts: Sequence[S], start: Callable[[S], Mapping[Future[Any], T]], pause: Callable[[], None] = pause,
             left: dict[Future[Any], T] | None = None) -> Iterator[tuple[Future[Any], T]]:
    """Each future that ``start`` gives for the ``parts``, a screen each, once it is done; the first of them when several are.
    A part is started once those of the part before were given, and ``pause`` called; or at once, when one is not ready.
    ``left`` holds those not given yet: what the caller puts in it is given too."""
    left = {} if left is None else left

    def ready(timeout: float | None) -> tuple[Future[Any], T] | None:
        done = wait(left, timeout, FIRST_COMPLETED).done
        future = next((f for f in left if f in done), None)
        return None if future is None else (future, left.pop(future))

    late = False
    for n, part in enumerate(parts):
        left.update(start(part))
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
