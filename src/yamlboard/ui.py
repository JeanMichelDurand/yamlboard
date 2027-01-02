"""What every yamlboard app shows the same way: the logo, and what Streamlit leaves out of a theme."""

from __future__ import annotations

import weakref
from collections.abc import Callable
from typing import Any, NamedTuple

import streamlit as st

from yamlboard import plain_text, theme
from yamlboard.i18n import ENGLISH, language

# st.logo's "large" is 2rem high, too small for an icon that is the brand: a third more, in the sidebar and in
# the header (where it goes when the sidebar is collapsed).
LOGO_CSS = """<style>
[data-testid="stSidebarLogo"], [data-testid="stHeaderLogo"] { height: 2.67rem; max-width: 100%; }
</style>"""
# st.dataframe's own CSV button writes the file in the browser, past export.py: a text could run as a formula, and the
# report's `formats` are not asked. Streamlit has no option to leave it out.
NO_CSV_BUTTON = """<style>
[data-testid="stElementToolbarButton"]:has(button[aria-label="Download as CSV"]) { display: none; }
</style>"""


# Beside our own *Full screen*, which leaves the title and the downloads around the chart.
NO_FULL_SCREEN = """<style>
[data-testid="stElementToolbarButton"]:has(button[aria-label="Fullscreen"]),
.modebar-btn[data-title="Fullscreen"] { display: none !important; }
</style>"""


# A button that shows an icon alone still has a name: Streamlit reads out the icon's own ("filter_alt icon", 1.64.0) and
# a tooltip is no name. ``icon`` writes the name after it in italics, which no other button uses, and this hides it from
# the eye only; without the rule, the name shows.
# Streamlit's own table of a Vega-Lite chart, and its CSV, have the columns the chart is drawn with (``__measure``): ours is behind
# the *Table* icon. Its other buttons stay: the PNG, the specification, and the full screen of a dashboard's chart.
NAME_CSS = """<style>
[data-testid="stElementToolbarButton"]:has(button[aria-label="Show data"]) { display: none; }
button [data-testid="stMarkdownContainer"] p > em { position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip-path: inset(50%); white-space: nowrap; }
.yb-table { max-height: 24rem; overflow: auto; }
.yb-table table { border-collapse: collapse; font-size: 0.875rem; }
.yb-table caption { text-align: left; font-weight: 600; padding-bottom: 0.25rem; }
.yb-table th, .yb-table td { padding: 0.25rem 0.5rem; border-bottom: 1px solid rgb(128 128 128 / 0.35); white-space: nowrap; }
</style>"""


def icon(name: str, label: str, count: int = 0) -> str:
    """The label of a button that shows the Material icon ``name`` and, when there is one, a ``count``: ``label`` is
    what a screen reader calls it."""
    return f":material/{name}:{f' {count}' if count else ''} *{label}*"


def warned(text: str) -> str:
    """A caption that must be seen: above what it is about, with a sign."""
    return f":material/warning: **{plain_text.as_text(text)}**"


FILES = "yb:files"  # in the session: a page's report or dashboard, and what builds each of its downloads (``_File``), last run first


class _File:
    """What builds a download, owned by the reader's session. Streamlit 1.64 keeps the function of a deferred download
    once its reader has left, and one that holds the session keeps it for ever (through its file watcher): given
    ``on_click``, it keeps neither the session nor the result's rows."""

    build: Callable[[], Any]
    failed: str = ""  # why its last click gave no file
    note: str = ""  # or what to know of the one it gave

    def on_click(self) -> Callable[[], Any]:
        held = weakref.ref(self)

        def content() -> Any:
            if (file := held()) is None:
                raise RuntimeError("this download's session has ended")
            file.failed = file.note = ""
            try:
                made = file.build()
                if isinstance(made, Noted):
                    made, file.note = made.content, made.note
                file.failed = ""  # a second click's, refused meanwhile
                return made
            except NoFile as e:
                file.failed = str(e)
                raise

        return content


class NoFile(Exception):
    """A download that cannot be built, and why, for its reader. Streamlit (1.61 to 1.69) shows ``Failed to generate file for
    download`` under the button for 5 s, whatever is raised: the page says the reason when it is drawn again (``failure``)."""


class Noted(NamedTuple):
    """A download's file, and what its reader is to know of it: said as ``NoFile``'s reason is."""

    content: Any
    note: str


def last_click(shown: str, name: str) -> tuple[str, str]:
    """Why the last click on the download ``name`` of ``shown`` gave no file, and what to know of the one it gave; empty: nothing."""
    of, files = st.session_state.get(FILES, ("", {}))
    said = [(f.failed, f.note) for f in files.get(name, ()) if f.failed or f.note]
    return said[0] if said and of == shown else ("", "")


def on_click(shown: str, name: str, build: Callable[[], Any]) -> Callable[[], Any]:
    """What to give Streamlit for a download built on a click. ``shown``: the report or the dashboard of the page, whose
    ``name`` tells this download from its others."""
    if st.session_state.get(FILES, ("",))[0] != shown:  # another one's results are let go
        st.session_state[FILES] = (shown, {})
    file, files = _File(), st.session_state[FILES][1]
    file.build = build
    files[name] = (file, *files.get(name, ())[:1])  # and the run before's: its button may be clicked until this one shows
    return file.on_click()


def logo(image: str) -> None:
    """``image``: a path, or the text of an SVG."""
    st.logo(image, size="large", icon_image=image)
    st.html(LOGO_CSS)
    st.html(NAME_CSS)


# Streamlit writes a main button, and a value picked in a list, in white whatever the primary colour (1.64.0): not
# readable on a light one.
INK_CSS = """<style>
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"],
[data-testid="stMultiSelect"] [data-tag], [data-testid="stMultiSelect"] [data-tag] * {{ color: {ink}; }}
</style>"""
# Streamlit's menu changes the theme in the browser only, until the next click: the charts, drawn here, would keep the
# other side's colours, and the logo. A colour of the page that changes starts this element's transition.
WATCH_CSS = """
.watch { height: 0; background-color: var(--st-background-color); transition: background-color 1ms; }
"""
WATCH_JS = """
export default function (component) {
  const { parentElement, setTriggerValue } = component
  const watch = parentElement.querySelector(".watch")
  const told = () => setTriggerValue("changed", true)
  watch.addEventListener("transitionend", told)
  return () => watch.removeEventListener("transitionend", told)
}
"""


# Streamlit draws an open popover at the end of the page: from its button, the keyboard went through all that follows (26 times
# Tab on a report's filters, 1.64.0). Escape brings the focus back to the button by itself. Opened with a mouse, nothing moves.
ENTER_JS = """
export default function (component) {
  const opened = document.activeElement
  const root = component.parentElement.getRootNode()
  const body = (root.host ?? component.parentElement).closest('[data-testid="stPopoverBody"]')
  if (body && opened?.matches('[data-testid="stPopoverButton"]:focus-visible'))
    body.querySelector('input:not([disabled]), button:not([disabled]), textarea:not([disabled])')?.focus()
}
"""


def enter_by_keyboard(key: str) -> None:
    """In a popover: bring the focus into it when it was opened with the keyboard."""
    st.components.v2.component("yamlboard_enter", js=ENTER_JS)(key=key, height=0)


SPEAK_JS = """
export default function (component) { document.documentElement.lang = component.data.language }
"""


def speak() -> None:
    """Tell the browser the page's language, for a screen reader to read it with that voice: Streamlit's page says English."""
    if (lang := language()) != ENGLISH:
        st.components.v2.component("yamlboard_language", js=SPEAK_JS)(data={"language": lang}, key="yb:language", height=0)


def follow_theme(look: theme.Theme) -> None:
    """Keep the page readable in the theme's colours, and drawn in those of the side the reader picks."""
    if css := theme.font_css(look):  # Streamlit keeps so large a message in the browser: a rerun does not send it again
        st.html(f"<style>{css}</style>")
    ink = theme.on_primary(theme.primary())
    if ink != "#ffffff":
        st.html(INK_CSS.format(ink=ink))
    if len(look.sides) > 1:
        with st.sidebar:  # out of the page's own flow
            st.components.v2.component("yamlboard_theme", html='<div class="watch"></div>', css=WATCH_CSS, js=WATCH_JS)(
                key="yb:theme", height=0, on_changed_change=lambda: None)
