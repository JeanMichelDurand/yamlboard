"""The detail's table: a header click sorts every row in the database, not only the page shown; a search filters.

``st.dataframe`` sorts in the browser, on the rows it holds, and tells Python nothing: with the rows fetched one
page at a time, its header sort orders one page and reads as if it ordered them all. This table draws the page
it is given, and a header click calls back Python, which reruns the query sorted. Each header has two arrows,
ascending and descending; a click on one sorts by that column alone, a Shift+click adds the column to the sort (see
``next_order``). A click on the title goes ascending, descending, unsorted.
A search typed under a header (Enter) calls back Python too, which adds a filter on that column.
The title and the search icon are buttons, for the keyboard: the title goes through every sort, so its arrows, for the
mouse, are no stops of their own.
A custom component (Streamlit's v2), inline, no JavaScript library.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pandas as pd
import streamlit as st

from yamlboard.formats import NO_SIGN, NUMBER_STYLES, PLAIN, Formats, Sign, signed
from yamlboard.i18n import SPEAK_JS, words

HTML = """
<div class="wrap" tabindex="0" role="region"><table><thead></thead><tbody></tbody></table></div>
"""

CSS = """
.wrap { max-height: 560px; overflow: auto; border: 1px solid var(--st-border-color-light);
        border-radius: var(--st-base-radius, 0.5rem); font-family: var(--st-font); font-size: 14px;
        color: var(--st-text-color); }
table { border-collapse: collapse; width: 100%; }
th, td { padding: 4px 8px; border-bottom: 1px solid var(--st-border-color-light); white-space: nowrap;
         text-align: left; }
th { position: sticky; top: 0; background: var(--st-secondary-background-color); font-weight: 600;
     cursor: pointer; user-select: none; }
th:hover { color: var(--st-primary-color); }
th button { font: inherit; color: inherit; background: none; border: 0; padding: 0; margin: 0; cursor: pointer; }
:focus-visible { outline: 2px solid var(--st-primary-color); outline-offset: 1px; }
th .arrows { margin-left: 4px; white-space: nowrap; }
th .arrows span { padding: 0 1px; opacity: 0.55; cursor: pointer; }
th .arrows span:hover { opacity: 0.8; color: var(--st-primary-color); }
th .arrows span.on { opacity: 1; color: var(--st-primary-color); }
th .rank { font-size: 0.7em; vertical-align: super; color: var(--st-primary-color); }
th .search { margin: -5px 0 -5px 2px; padding: 5px; opacity: 0.6; vertical-align: -7px; }
th .search:hover, th .search.open { opacity: 1; color: var(--st-primary-color); }
th input { display: block; margin-top: 4px; width: 100%; min-width: 120px; box-sizing: border-box;
           font: inherit; font-weight: 400; padding: 2px 6px; color: var(--st-text-color);
           background: var(--st-background-color); border: 1px solid var(--st-widget-border-color, #ccc);
           border-radius: 4px; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
td a { color: var(--st-link-color, var(--st-primary-color)); text-decoration: underline; }  /* not told by its colour alone */
td.empty { color: var(--st-gray-color, #999); }
"""

JS = SPEAK_JS + """
const ICON = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-width="2.5"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>'

export default function (component) {
  const { data, parentElement, setTriggerValue } = component

  // The search icon of a header: it opens a text box under the title; Enter filters, Escape closes it.
  function searchIcon(th, col) {
    const icon = document.createElement("button")
    icon.type = "button"
    icon.setAttribute("aria-expanded", "false")
    icon.className = "search"
    icon.innerHTML = ICON  // a constant, never data
    icon.title = t("Filter every row on {column}", { column: col.title })
    icon.setAttribute("aria-label", icon.title)
    const close = () => { th.querySelector("input").remove(); icon.classList.remove("open"); icon.setAttribute("aria-expanded", "false") }
    icon.onclick = (e) => {
      e.stopPropagation()  // not a sort
      if (th.querySelector("input")) { close(); return }
      const input = document.createElement("input")
      input.placeholder = col.search
      input.setAttribute("aria-label", icon.title)
      input.onclick = (ev) => ev.stopPropagation()
      input.onkeydown = (ev) => {
        if (ev.key === "Enter" && input.value.trim()) {
          setTriggerValue("search", { field: col.name, text: input.value.trim() })
        } else if (ev.key === "Escape") {
          close(); icon.focus()
        }
      }
      th.appendChild(input)
      icon.classList.add("open")
      icon.setAttribute("aria-expanded", "true")
      input.focus()
    }
    return icon
  }
  const head = parentElement.querySelector("thead")
  const body = parentElement.querySelector("tbody")
  if (!head || !body || !data) return

  words = data.words
  parentElement.querySelector(".wrap").setAttribute("aria-label", t("The rows"))
  parentElement.querySelector(".wrap").style.maxHeight = data.height
  // A click sorts by this column alone; with Shift (or Ctrl, Cmd) it adds the column to the sort.
  const sort = (e, name, desc) => {
    e.stopPropagation()
    if (data.sorts) setTriggerValue("clicked", { field: name, desc: desc, add: e.shiftKey || e.ctrlKey || e.metaKey })
  }
  // A sort draws the headers again: the keyboard stays on the one it was on.
  const held = [...head.querySelectorAll("button")].indexOf(parentElement.querySelector("thead button:focus"))
  const row = document.createElement("tr")
  for (const col of data.columns) {
    const th = document.createElement("th")
    th.scope = "col"
    if (!data.sorts) {  // rows in an order of their own
      th.textContent = col.title
      th.style.cursor = "default"
      if (col.numeric) th.className = "num"
      row.appendChild(th)
      continue
    }
    const name = document.createElement("button")
    name.type = "button"
    name.className = "name"
    name.textContent = col.title
    th.appendChild(name)
    th.title = t("Sort every row by {column} (Shift+click: add it to the sort)", { column: col.title })
    if (col.numeric) th.className = "num"
    const at = data.order.findIndex(([name]) => name === col.name)
    const arrows = document.createElement("span")
    arrows.className = "arrows"
    arrows.setAttribute("aria-hidden", "true")  // the title says it: aria-sort
    if (at >= 0) th.setAttribute("aria-sort", data.order[at][1] ? "descending" : "ascending")
    for (const [desc, glyph, does] of [
      [false, "\\u2191", t("Sort ascending (Shift+click: add it to the sort)")],
      [true, "\\u2193", t("Sort descending (Shift+click: add it to the sort)")]]) {
      const arrow = document.createElement("span")
      arrow.textContent = glyph
      arrow.title = does
      if (at >= 0 && data.order[at][1] === desc) arrow.className = "on"
      arrow.onclick = (e) => sort(e, col.name, desc)
      arrows.appendChild(arrow)
    }
    th.appendChild(arrows)
    if (at >= 0 && data.order.length > 1) {  // its place in the sort
      const rank = document.createElement("span")
      rank.className = "rank"
      rank.textContent = String(at + 1)
      rank.setAttribute("aria-hidden", "true")
      name.setAttribute("aria-label", t("{column}, number {n} of the sort", { column: col.title, n: at + 1 }))
      th.appendChild(rank)
    }
    th.onclick = (e) => sort(e, col.name, null)
    if (col.search) th.appendChild(searchIcon(th, col))
    row.appendChild(th)
  }
  head.replaceChildren(row)
  if (held >= 0) head.querySelectorAll("button")[held]?.focus()

  const rows = data.rows.map((values, r) => {
    const tr = document.createElement("tr")
    values.forEach((v, i) => {
      const td = document.createElement("td")
      const link = data.links[i]
      if (link && link.hrefs[r]) {  // an address of this board, never one from the data
        const a = document.createElement("a")
        a.href = link.hrefs[r]
        a.title = link.title
        a.textContent = v
        td.appendChild(a)
      } else {
        td.textContent = v ?? ""
      }
      td.className = (data.columns[i].numeric ? "num" : "") + (v === null ? " empty" : "")
      tr.appendChild(td)
    })
    return tr
  })
  body.replaceChildren(...rows)
}
"""

Order = list[tuple[str, bool]]  # (field, descending) pairs, the first one first


def next_order(order: Order, field: str, desc: bool | None, add: bool = False) -> Order:
    """The sort after a click on ``field``'s header: on an arrow (``desc`` its direction), or on the title (``desc``
    None: ascending, then descending, then unsorted).

    A click sorts by ``field`` alone; clicked again, the arrow of that sort unsorts. With ``add`` (Shift+click),
    ``field`` joins ``order``, last, or changes its direction where it is, or leaves it if it had that direction.
    """
    current = dict(order)
    if desc is None:
        was = current.get(field) if add or order == [(field, current.get(field))] else None
        desc = False if was is None else True if was is False else None
    elif (current.get(field) is desc) and (add or order == [(field, desc)]):
        desc = None
    if not add:
        return [] if desc is None else [(field, desc)]
    if desc is None:
        return [(f, d) for f, d in order if f != field]
    if field in current:
        return [(f, desc if f == field else d) for f, d in order]
    return [*order, (field, desc)]




@dataclass(frozen=True)
class NumberFormat:
    """A number with ``decimals`` decimals (none on an integer column) and the separators of ``style``."""
    decimals: int = 2
    style: str = "1 234.56"

    def __call__(self, v: Any, integer: bool) -> str:
        thousands, point = NUMBER_STYLES[self.style]
        text = f"{v:,.{0 if integer else self.decimals}f}"  # Python's own: ``,`` thousands, ``.`` point
        return text.replace(",", "\0").replace(".", point).replace("\0", thousands)


UTC = {f"{etc}{name}" for etc in ("", "Etc/") for name in ("UTC", "UCT", "Universal", "Zulu")}  # its names in the IANA list


def _cell(v: Any, number: NumberFormat | None, integer: bool, fm: Formats = PLAIN) -> str | None:
    """A value as the table shows it: text, ``None`` for an empty one. ``number``: the format of a number column; ``fm``: how a
    day is written."""
    if v is None or (pd.api.types.is_scalar(v) and pd.isna(v)):
        return None
    if isinstance(v, datetime):  # to the second, a file has the rest; no offset where all is in UTC
        offset = "" if v.tzinfo is None or str(v.tzinfo) in UTC else re.sub(r"^.*T[\d:.]+", "", v.isoformat())
        return fm.say(v.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds") + offset)
    if isinstance(v, date):
        return fm.say(str(v))
    v = v.item() if hasattr(v, "item") else v
    if number and isinstance(v, int | float | Decimal) and not isinstance(v, bool):
        return number(v, integer)
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else str(round(v, 6))
    return str(v)


def is_number(values: pd.Series) -> bool:
    """A column of numbers: a number type, or (a DECIMAL, read as Python objects) only numbers. Not booleans."""
    if pd.api.types.is_bool_dtype(values):
        return False
    if pd.api.types.is_numeric_dtype(values):
        return True
    present = values.dropna()
    return not present.empty and bool(present.map(lambda v: isinstance(v, int | float | Decimal)  # not np.bool_:
                                                  and not isinstance(v, bool)).all())         # data goes to JSON


def cells(df: pd.DataFrame, number: NumberFormat | None = None,
          integers: Collection[str] = (), fm: Formats = PLAIN,
          signs: Mapping[str, Sign] | None = None) -> list[list[str | None]]:
    """The rows as text. ``number`` formats the number columns, with no decimals on an integer column: one of an
    integer type, or one of ``integers`` (an integer field with an empty value is read as floats)."""
    numeric = [is_number(df[c]) for c in df.columns]
    whole = [c in integers or pd.api.types.is_integer_dtype(df[c]) for c in df.columns]
    marks = [(signs or {}).get(c, NO_SIGN) if numeric[i] else NO_SIGN for i, c in enumerate(df.columns)]

    def shown(v: Any, i: int) -> str | None:
        text = _cell(v, number if numeric[i] else None, whole[i], fm)
        return text if text is None or marks[i] == NO_SIGN else signed(text, marks[i])

    return [[shown(v, i) for i, v in enumerate(r)]
            for r in df.itertuples(index=False, name=None)]


DEFAULT_NUMBER = NumberFormat()  # frozen: one shared default is safe


def sort_table(df: pd.DataFrame, titles: Mapping[str, str], order: Order, *, key: str,
               on_sort: Callable[[Order], None] | None, number: NumberFormat = DEFAULT_NUMBER,
               integers: Collection[str] = (), searches: Mapping[str, str] | None = None,
               on_search: Callable[[str, str], None] | None = None, height: str = "560px",
               links: Mapping[str, tuple[str, Sequence[str | None]]] | None = None, fm: Formats = PLAIN,
               signs: Mapping[str, Sign] | None = None) -> None:
    """``df`` with its columns titled by ``titles`` (else their name), the arrows of ``order`` lit, its numbers
    as ``number`` writes them (see ``cells``); at most ``height`` high (a CSS length), then it scrolls.

    A header click calls ``on_sort(order)`` with the next sort (see ``next_order``), before the rerun.
    None: the rows have an order of their own, and no header sorts them.
    ``searches``: the columns with a search icon, each with the hint of its text box; Enter there calls
    ``on_search(field, text)``. ``links``: the columns whose values are links, each with what they say when pointed at
    and the address of each row (None: that value is no link). ``signs``: the columns that are amounts of a currency.
    """
    searches = searches or {}

    def clicked() -> None:
        said = st.session_state.get(key)  # None: its reader had changed page meanwhile
        if said and on_sort and (click := said.clicked):
            on_sort(next_order(list(order), click["field"], click["desc"], bool(click.get("add"))))

    def searched() -> None:
        said = st.session_state.get(key)
        if said and (typed := said.search) and on_search:
            on_search(typed["field"], typed["text"])

    columns = [{"name": c, "title": titles.get(c, c), "numeric": is_number(df[c]), "search": searches.get(c)}
               for c in df.columns]
    # Registered on each call, not at import: the registry is the runtime's, and a module imported once outlives a
    # runtime (each AppTest has its own). The same definition again is a no-op, with no warning.
    table = st.components.v2.component("yamlboard_sort_table", html=HTML, css=CSS, js=JS)
    linked = [{"title": links[c][0], "hrefs": list(links[c][1])} if links and c in links else None for c in df.columns]
    table(data={"columns": columns, "links": linked, "rows": cells(df, number, integers, fm, signs), "order": [list(o) for o in order],
                "height": height, "sorts": on_sort is not None, "words": words(JS)}, key=key,
           on_clicked_change=clicked, on_search_change=searched)
