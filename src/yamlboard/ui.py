"""What every yamlboard app shows the same way: the logo, and what Streamlit leaves out of a theme."""

from __future__ import annotations

import streamlit as st

from yamlboard import theme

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


def logo(path: str) -> None:
    st.logo(path, size="large", icon_image=path)
    st.html(LOGO_CSS)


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


def follow_theme(look: theme.Theme) -> None:
    """Keep the page readable in the theme's colours, and drawn in those of the side the reader picks."""
    mode = theme.mode()
    ink = theme.on_primary(look.page(mode)["primary"])
    if ink != "#ffffff":
        st.html(INK_CSS.format(ink=ink))
    if len(look.sides) > 1:
        with st.sidebar:  # out of the page's own flow
            st.components.v2.component("yamlboard_theme", html='<div class="watch"></div>', css=WATCH_CSS, js=WATCH_JS)(
                key="yb:theme", height=0, on_changed_change=lambda: None)
