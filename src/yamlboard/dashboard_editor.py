"""The dashboard editor: the reports and the worklist on the left, the dashboard's grid on the right, and cards moved
between them with a mouse, a finger or the keyboard (docs/concepts/dashboards.md, "Make a dashboard").

It moves cards; what a card's chart shows is the page's business, and the page draws the real charts below. The
browser holds the layout while it is edited, and sends a numbered copy after each change: an answer older than the
last copy it sent is ignored, so that quick edits on a slow page are not undone. What it sends is read again here
(``read``) against what the page gave: only the order, the sizes and what was added or removed are the browser's.

A custom component (Streamlit's v2), inline, no JavaScript library. Pointer events, not HTML5 drag and drop: the same
code serves a mouse and a finger. Every change can be made without dragging, from the keyboard and from buttons.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

import streamlit as st

from yamlboard import charts
from yamlboard.dashboards import DEFAULT_HEIGHT, HEIGHTS
from yamlboard.i18n import SPEAK_JS, words
from yamlboard.schema import ChartType


@dataclass(frozen=True)
class Card:
    """A chart on the grid, or an entry of one of the two lists."""

    key: str  # names it among the cards given to ``edit``, whatever its place: the page's for those it gives
    title: str  # plain text
    kind: str = ""  # of chart, for its icon: a ``ChartType``'s value; empty: the report's own
    width: int = 1  # grid columns, 1 to ``Layout.columns``
    height: int | None = None  # pixels, within ``dashboards.HEIGHTS``; None: the grid's
    source: str = ""  # of a card dropped or added in the editor: the ``key`` of the list entry it came from
    note: str = ""  # on a second line: what tells two of the same title apart


@dataclass(frozen=True)
class Layout:
    columns: int  # 1 to ``dashboards.MAX_COLUMNS``
    cards: tuple[Card, ...] = ()  # in reading order: they fill the grid row by row
    height: int = DEFAULT_HEIGHT  # of a card that sets none
    selected: str | None = None  # the ``key`` of the card whose settings the page shows


# --- the layout the browser sends ------------------------------------------------------------------------------

NEW = "new-"  # a card added in the browser is named so, then a number of its own
_NEW_KEY = re.compile(re.escape(NEW) + r"[0-9a-z-]{1,40}")
MAX_CARDS = 200  # on a grid, to add to: what a browser sends is not trusted to stop


def _whole(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _sized(card: Card, width: Any, height: Any, columns: int) -> Card:
    """``card`` with a width the grid has and a height it allows, whatever was asked."""
    w, h = _whole(width), _whole(height)
    return replace(card, width=min(max(1 if w is None else w, 1), columns),
                   height=None if h is None else min(max(h, HEIGHTS[0]), HEIGHTS[1]))


def read(sent: Any, layout: Layout, reports: Sequence[Card], worklist: Sequence[Card] = (),
         selected: Any = None) -> Layout:
    """The layout whose cards the browser ``sent``, in its order, and the one of them it ``selected``.

    A card is one of ``layout``'s, or comes from an entry of the lists: its title, its kind and its source are taken
    from there, never from what was sent. Any other is dropped, and so is one sent twice, or a worklist entry's
    second card. No more are added to ``MAX_CARDS``; a dashboard that has more keeps them.
    """
    known = {c.key: c for c in layout.cards}
    entries = {c.key: c for c in [*reports, *worklist]}
    once = {c.key for c in worklist}
    cards: list[Card] = []
    seen: set[str] = set()
    sent = sent if isinstance(sent, list | tuple) else ()
    room = MAX_CARDS - len(known.keys() & {k for c in sent if isinstance(c, Mapping) and isinstance(k := c.get("key"), str)})
    for raw in sent:
        if not isinstance(raw, Mapping) or not isinstance(key := raw.get("key"), str) or key in seen:
            continue
        card = known.get(key)
        if card is None and _NEW_KEY.fullmatch(key) and isinstance(source := raw.get("source"), str):
            entry = entries.get(source)
            card = entry and replace(entry, key=key, source=source)
        new = key not in known
        if card is None or (card.source in once and card.source in seen):
            continue
        if new and (room := room - 1) < 0:
            continue
        seen |= {key, card.source} - {""}
        cards.append(_sized(card, raw.get("width"), raw.get("height"), layout.columns))
    return replace(layout, cards=tuple(cards),
                   selected=selected if any(c.key == selected for c in cards) else None)


# --- the component ---------------------------------------------------------------------------------------------

HTML = """
<div class="editor">
  <div class="lists">
    <section><h2 id="reports"></h2><input class="find" type="search" hidden><ul class="reports" aria-labelledby="reports"></ul></section>
    <section class="worklist"><h2 id="worklist"></h2><ul aria-labelledby="worklist"></ul></section>
  </div>
  <div class="board">
    <div class="tools" role="toolbar"></div>
    <div class="area"><div class="grid" role="list"></div>
      <div class="marker" hidden></div><p class="none"></p></div>
    <p class="help" id="help"></p>
    <p class="help full" hidden></p>
  </div>
  <div class="live" role="status" aria-live="polite"></div>
</div>
"""

CSS = """
.editor { display: flex; gap: 16px; align-items: flex-start; font-family: var(--st-font); font-size: 14px;
          color: var(--st-text-color); container-type: inline-size; flex-wrap: wrap; position: relative; }
.lists { flex: 1 1 200px; max-width: 280px; min-width: 0; }
.board { flex: 4 1 380px; min-width: 0; }
@container (max-width: 595px) { .lists { max-width: none; } ul { max-height: 180px !important; } }
h2 { font-size: 13px; font-weight: 600; margin: 0 0 6px; }
section + section { margin-top: 16px; }
ul { list-style: none; margin: 0; padding: 0; max-height: 300px; overflow-y: auto; }
[hidden] { display: none !important; }
.find { width: 100%; box-sizing: border-box; font: inherit; padding: 4px 8px; margin-bottom: 6px;
        color: var(--st-text-color); background: var(--st-background-color);
        border: 1px solid var(--st-border-color); border-radius: var(--st-base-radius, 8px); }
.item, .card { display: flex; align-items: center; gap: 6px; box-sizing: border-box; cursor: grab; user-select: none;
        -webkit-user-select: none; border: 1px solid var(--st-border-color);
        border-radius: var(--st-base-radius, 8px); background: var(--st-background-color); }
.item { padding: 2px 2px 2px 4px; margin: 0 2px 6px; min-height: 32px; }
.item:hover, .card:hover { border-color: var(--st-primary-color); }
.title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.names { flex: 1; min-width: 0; }
.note { font-size: 12px; opacity: 0.75; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.empty { opacity: 0.75; font-size: 13px; margin: 0 2px; }
svg { flex: none; display: block; }
.grip { touch-action: none; cursor: grab; opacity: 0.6; padding: 6px 2px; }
button { font: inherit; color: inherit; background: none; border: 1px solid transparent; cursor: pointer;
         border-radius: var(--st-base-radius, 8px); min-width: 28px; min-height: 28px; padding: 2px 6px; }
button:hover:not(:disabled) { color: var(--st-primary-color); }
button:disabled { opacity: 0.4; cursor: default; }
:focus-visible { outline: 2px solid var(--st-primary-color); outline-offset: 1px; }
.tools { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; margin-bottom: 8px; }
.tools button { font-size: 13px; border-color: var(--st-border-color); }
.tools .name { flex: 1 0 100%; min-height: 1.5em; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.area { position: relative; min-height: 180px; border: 1px dashed var(--st-border-color); padding: 8px;
        border-radius: var(--st-base-radius, 8px); background: var(--st-secondary-background-color); }
.area.over { border-color: var(--st-primary-color); }
.grid { display: grid; gap: 8px; align-items: start; min-height: 162px; }
.card { position: relative; padding: 6px 8px; align-items: flex-start; align-content: flex-start; min-width: 0;
        flex-wrap: wrap; row-gap: 2px; }
.card.on { border-color: var(--st-primary-color); box-shadow: 0 0 0 1px var(--st-primary-color); }
.card.moving, .item.moving { opacity: 0.4; }
.card .title { font-weight: 600; }
.card .size { flex: 1 0 100%; box-sizing: border-box; padding-right: 14px; font-size: 12px; opacity: 0.75; }
.card .icon { padding-top: 3px; }
.corner { position: absolute; right: 0; bottom: 0; width: 22px; height: 22px; cursor: nwse-resize;
          touch-action: none; opacity: 0.6; }
.corner::after { content: ""; position: absolute; right: 5px; bottom: 5px; width: 8px; height: 8px;
          border-right: 2px solid currentColor; border-bottom: 2px solid currentColor; }
.marker { position: absolute; width: 4px; border-radius: 2px; background: var(--st-primary-color);
          pointer-events: none; }
.none { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; margin: 0;
        padding: 16px; text-align: center; pointer-events: none; opacity: 0.8; }
.help { font-size: 12px; opacity: 0.75; margin: 6px 0 0; }
.ghost { position: fixed; z-index: 1000; pointer-events: none; padding: 6px 10px; max-width: 240px; overflow: hidden;
         text-overflow: ellipsis; white-space: nowrap; background: var(--st-background-color);
         border: 1px solid var(--st-primary-color); border-radius: var(--st-base-radius, 8px);
         box-shadow: 0 4px 12px rgb(0 0 0 / 0.25); }
.live { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
"""

JS = SPEAK_JS + r"""
// The only markup set as HTML: constants, never data.
const ICONS = {
  grip: '<circle cx="6" cy="4" r="1.3"/><circle cx="10" cy="4" r="1.3"/><circle cx="6" cy="8" r="1.3"/>' +
    '<circle cx="10" cy="8" r="1.3"/><circle cx="6" cy="12" r="1.3"/><circle cx="10" cy="12" r="1.3"/>',
  column: '<path d="M2 8h3v6H2zM6.5 3h3v11h-3zM11 6h3v8h-3z"/>',
  bar: '<path d="M2 2h6v3H2zM2 6.5h12v3H2zM2 11h9v3H2z"/>',
  line: '<path d="M2 12l4-5 3 3 5-7" fill="none" stroke="currentColor" stroke-width="1.8"/>',
  area: '<path d="M2 14V10l4-4 3 3 5-6v11z"/>',
  pie: '<path d="M7 3a6 6 0 1 0 6 6H7z"/><path d="M9 1.5V7h5.5A6 6 0 0 0 9 1.5z" opacity=".6"/>',
  kpi: '<path d="M2 3h12v10H2z" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5 10l2-2 1.5 1.5L11 6.5" fill="none" stroke="currentColor" stroke-width="1.4"/>',
  report: '<path d="M3 2h10v12H3zM5 5h6M5 8h6M5 11h4" fill="none" stroke="currentColor" stroke-width="1.4"/>',
}
const SCALE = 0.3       // a card's height for a chart's: 320 pixels show as 96
const STEP = 50         // pixels of chart height, for a key, a button and the corner
const START = 5         // pixels a pointer moves before it drags: a shorter move is a click
const EDGE = 48         // pixels from the window's edge where a drag scrolls the page

const editors = new WeakMap()  // the state of each editor on the page, by its element: it outlives a rerun

function svg(name) {
  const span = document.createElement("span")
  span.className = "icon"
  span.setAttribute("aria-hidden", "true")
  span.innerHTML = '<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor">' + ICONS[name] + "</svg>"
  return span
}

function icon(kind) {
  const family = { donut: "pie" }[kind] || kind.split("-")[0]
  return svg(Object.hasOwn(ICONS, family) ? family : "report")
}

function text(tag, cls, words) {
  const el = document.createElement(tag)
  el.className = cls
  el.textContent = words
  return el
}

function button(label, glyph, onclick) {
  const b = text("button", "", glyph)
  b.type = "button"
  b.setAttribute("aria-label", label)
  b.title = label
  b.onclick = onclick
  return b
}

const between = (v, low, high) => Math.min(Math.max(v, low), high)

function makeEditor(root) {
  const $ = (q) => root.querySelector(q)
  const grid = $(".grid"), area = $(".area"), marker = $(".marker"), live = $(".live"), find = $(".find")
  const ed = { n: 0, cards: [], data: null, selected: null, drag: null, waiting: false }
  let send = () => {}, spoken = null

  const at = (key) => ed.cards.findIndex((c) => c.key === key)
  const heightOf = (c) => c.height ?? ed.data.height
  const widthOf = (c) => between(c.width, 1, ed.data.columns)
  const named = (c) => c.title + (c.note ? ", " + c.note : "")
  const size = (c) => widthOf(c) === 1 ? t("1 column wide, {h} pixels high", { h: heightOf(c) })
    : t("{n} columns wide, {h} pixels high", { n: widthOf(c), h: heightOf(c) })
  const box = (w, h) => t("{w} of {columns}", { w, columns: ed.data.columns }) + " \u00b7 " + h + " px"

  // --- the changes: each one redraws, is sent, and is said to a screen reader
  function change(cards, selected, said, focus) {
    ed.cards = cards
    ed.selected = selected
    draw()
    live.textContent = said
    if (focus) (selected ? card(selected) : grid.querySelector(".card") || $(".item button"))?.focus()
    tell()
  }
  function tell() {
    ed.n += 1
    send("layout", { n: ed.n, selected: ed.selected, cards: ed.cards.map((c) => (
      { key: c.key, source: c.source, width: c.width, height: c.height })) })
  }
  const card = (key) => [...grid.children].find((el) => el.dataset.key === key)

  function add(entry, index, focus) {
    if (ed.cards.length >= ed.data.max) { live.textContent = $(".full").textContent; return }
    const id = Date.now().toString(36) + "-" + Math.floor(Math.random() * 1e9).toString(36)
    const c = { ...entry, key: ed.data.prefix + id, source: entry.key }
    const cards = [...ed.cards]
    cards.splice(index, 0, c)
    change(cards, c.key, t("{chart} added, chart {i} of {n}", { chart: c.title, i: index + 1, n: cards.length }), focus)
  }
  function move(key, index, focus) {  // index: its place once taken out
    const from = at(key)
    const cards = [...ed.cards]
    const [c] = cards.splice(from, 1)
    index = between(index, 0, cards.length)
    if (index === from) return
    cards.splice(index, 0, c)
    change(cards, key, t("{chart} moved, chart {i} of {n}", { chart: c.title, i: index + 1, n: cards.length }), focus)
  }
  function resize(key, width, height, focus) {
    const c = ed.cards[at(key)]
    const w = between(width, 1, ed.data.columns), h = between(height, ...ed.data.heights)
    if (w === widthOf(c) && h === heightOf(c)) return
    const next = { ...c, width: w, height: h === heightOf(c) ? c.height : h }
    change(ed.cards.map((x) => (x === c ? next : x)), key, c.title + ", " + size(next), focus)
  }
  function remove(key, focus) {
    const i = at(key), c = ed.cards[i]
    const cards = ed.cards.filter((x) => x !== c)
    change(cards, (cards[i] || cards[i - 1])?.key ?? null, t("{chart} removed", { chart: c.title }), focus)
  }

  // --- drawing
  // A part is replaced only when it changed: a rerun between a press and its release would take the button away, and
  // the click with it.
  let drawn = {}
  function changed(part, ...shown) {
    const now = JSON.stringify(shown)
    if (drawn[part] === now) return false
    drawn[part] = now
    return true
  }
  function draw() {
    if (ed.drag) { ed.waiting = true; return }  // a drag outlives a rerun: drawn when it ends
    ed.waiting = false
    const active = root.getRootNode().activeElement
    const held = active && root.contains(active) && {
      card: active.closest(".card")?.dataset.key, item: active.closest(".item")?.dataset.key,
      tool: active.closest(".tools") && active.getAttribute("aria-label") }
    if (at(ed.selected) < 0) ed.selected = null
    drawList($(".reports"), ed.data.reports.filter((r) =>
      named(r).toLowerCase().includes(find.value.trim().toLowerCase())), t("No report."))
    const used = new Set(ed.cards.map((c) => c.source))
    drawList($(".worklist ul"), ed.data.worklist.filter((w) => !used.has(w.key)),
      t("All on the dashboard."))
    $(".worklist").hidden = !ed.data.worklist.length
    find.hidden = ed.data.reports.length <= 8
    grid.style.gridTemplateColumns = "repeat(" + ed.data.columns + ", minmax(0, 1fr))"
    if (changed("grid", ed.cards.map((c) => [c.key, c.title, c.note, c.kind, widthOf(c), heightOf(c)]), ed.data.columns)) {
      grid.replaceChildren(...ed.cards.map(drawCard))
    }
    for (const el of grid.children) el.classList.toggle("on", el.dataset.key === ed.selected)
    $(".none").textContent = ed.cards.length ? "" : t("Drag a report here, or press + beside it.")
    $(".full").textContent = t("A dashboard has {n} charts at most: remove one to add another.", { n: ed.data.max })
    $(".full").hidden = ed.cards.length < ed.data.max
    drawTools()
    if (held) {
      const same = held.card ? card(held.card)
        : held.item ? [...root.querySelectorAll(".item")].find((el) => el.dataset.key === held.item)
            ?.querySelector("button")
        : held.tool && [...$(".tools").querySelectorAll("button")].find((b) =>
            b.getAttribute("aria-label") === held.tool && !b.disabled)
      const next = same || card(ed.selected)  // a button now disabled, an entry now placed: its chart
      next?.focus({ preventScroll: true })
    }
  }

  function drawList(ul, entries, none) {
    if (!changed(none, entries)) return
    ul.replaceChildren(...entries.map((entry) => {
      const li = document.createElement("li")
      li.className = "item"
      li.dataset.key = entry.key
      const grip = svg("grip")
      grip.classList.add("grip")
      li.append(grip, icon(entry.kind), names(entry),
        button(t("Add {report}", { report: named(entry) }), "+", () => add(entry, ed.cards.length, false)))
      li.onpointerdown = (e) => press(e, { entry, el: li, title: entry.title })
      return li
    }))
    if (!entries.length) ul.append(text("li", "empty", none))
  }

  function names(c) {
    const words = document.createElement("div")
    words.className = "names"
    words.title = named(c)
    words.append(text("div", "title", c.title))
    if (c.note) words.append(text("div", "note", c.note))
    return words
  }

  function drawCard(c, i) {
    const el = document.createElement("div")
    el.className = "card"
    el.dataset.key = c.key
    el.tabIndex = 0
    el.setAttribute("role", "listitem")
    el.setAttribute("aria-describedby", "help")
    const kind = ed.data.kinds[c.kind] || t("The report's chart")
    el.setAttribute("aria-label", named(c) + ", " + kind + ", " + size(c) + ", " +
      t("chart {i} of {n}", { i: i + 1, n: ed.cards.length }))
    el.style.gridColumn = "span " + widthOf(c)
    el.style.minHeight = heightOf(c) * SCALE + "px"  // more when its words need it
    const grip = svg("grip")
    grip.classList.add("grip")
    const corner = text("span", "corner", "")
    corner.title = t("Drag to resize")
    corner.onpointerdown = (e) => { e.stopPropagation(); press(e, { key: c.key, el, corner: true }) }
    el.append(grip, icon(c.kind), names(c), text("div", "size", kind + " \u00b7 " + box(widthOf(c), heightOf(c))), corner)
    el.onpointerdown = (e) => press(e, { key: c.key, el, title: c.title })
    el.onfocus = () => select(c.key)
    el.onkeydown = (e) => keys(e, c.key)
    return el
  }

  function select(key) {
    if (ed.selected === key) return
    ed.selected = key
    for (const el of grid.children) el.classList.toggle("on", el.dataset.key === key)
    drawTools()
    tell()  // the page shows its settings
  }

  // The same changes without a drag and without a keyboard, on the selected chart.
  function drawTools() {
    const i = at(ed.selected), c = ed.cards[i], key = ed.selected
    if (!changed("tools", key, i, ed.cards.length, c && [named(c), widthOf(c), heightOf(c)], ed.data.columns)) return
    const tool = (label, glyph, off, act) => {
      const b = button(label, glyph, act)
      b.disabled = !c || off()
      return b
    }
    $(".tools").replaceChildren(text("span", "name", c ? named(c) : ed.cards.length ? t("Select a chart") : ""),
      tool(t("Move earlier"), "\u2190", () => i === 0, () => move(key, i - 1)),
      tool(t("Move later"), "\u2192", () => i === ed.cards.length - 1, () => move(key, i + 1)),
      tool(t("Narrower"), t("Narrower"), () => widthOf(c) === 1, () => resize(key, widthOf(c) - 1, heightOf(c))),
      tool(t("Wider"), t("Wider"), () => widthOf(c) === ed.data.columns, () => resize(key, widthOf(c) + 1, heightOf(c))),
      tool(t("Shorter"), t("Shorter"), () => heightOf(c) === ed.data.heights[0], () => step(key, 0, -1)),
      tool(t("Taller"), t("Taller"), () => heightOf(c) === ed.data.heights[1], () => step(key, 0, 1)),
      tool(t("Remove"), t("Remove"), () => false, () => remove(key)))
  }

  // --- the keyboard
  function step(key, wide, high, focus) {
    const c = ed.cards[at(key)]
    const from = heightOf(c) / STEP  // to the next multiple of STEP: 320, 350, 400
    const h = high > 0 ? Math.floor(from + 1) * STEP : high < 0 ? Math.ceil(from - 1) * STEP : heightOf(c)
    resize(key, widthOf(c) + wide, h, focus)
  }
  function keys(e, key) {
    if (e.ctrlKey || e.metaKey || e.altKey) return
    const i = at(key)
    const act = {
      ArrowLeft: () => (e.shiftKey ? step(key, -1, 0, true) : move(key, i - 1, true)),
      ArrowRight: () => (e.shiftKey ? step(key, 1, 0, true) : move(key, i + 1, true)),
      ArrowUp: () => (e.shiftKey ? step(key, 0, -1, true) : move(key, i - rowStep(i, -1), true)),
      ArrowDown: () => (e.shiftKey ? step(key, 0, 1, true) : move(key, i + rowStep(i, 1), true)),
      Delete: () => remove(key, true),
      Backspace: () => remove(key, true),
    }[e.key]
    if (!act) return
    e.preventDefault()  // the page does not scroll
    e.stopPropagation()
    act()
  }
  // How many places to the chart above (way -1) or below (1): the nearest across, in the next row that way.
  function rowStep(i, way) {
    let row = 0, col = 0
    const places = ed.cards.map((c) => {
      const w = widthOf(c)
      if (col + w > ed.data.columns) { row += 1; col = 0 }
      col += w
      return [row, col - w]
    })
    const near = places.map(([r, c], j) => [Math.abs(c - places[i][1]), j, r])
      .filter(([, , r]) => r === places[i][0] + way).sort((a, b) => a[0] - b[0] || a[1] - b[1])[0]
    return near ? Math.abs(near[1] - i) : 0
  }

  // --- the pointer: a mouse, a pen or a finger
  function press(e, what) {
    if (e.button || !e.isPrimary || ed.drag || e.target.closest("button")) return
    // A finger drags from the grip or the corner: elsewhere it scrolls.
    if (e.pointerType === "touch" && !e.target.closest(".grip, .corner")) return
    const c = what.key && ed.cards[at(what.key)]
    const box = what.el.getBoundingClientRect()
    ed.drag = { ...what, id: e.pointerId, x: e.clientX, y: e.clientY, sx: e.clientX, sy: e.clientY, on: false, box,
                was: c && [widthOf(c), heightOf(c)], index: null, away: listeners() }
  }
  function listeners() {
    const on = [["pointermove", moved], ["pointerup", dropped], ["pointercancel", cancel], ["blur", cancel],
      ["keydown", (e) => {
        if (e.key === "Escape" && ed.drag?.on) { e.preventDefault(); e.stopPropagation(); cancel() }
      }]]
    for (const [name, f] of on) window.addEventListener(name, f, true)
    return () => { for (const [name, f] of on) window.removeEventListener(name, f, true) }
  }
  function moved(e) {
    const d = ed.drag
    if (!d || e.pointerId !== d.id) return
    if (!root.isConnected) return cancel()  // the page moved on
    d.x = e.clientX; d.y = e.clientY
    if (!d.on) {
      if (Math.hypot(d.x - d.sx, d.y - d.sy) < START) return
      d.on = true
      if (!d.corner) {
        d.el.classList.add("moving")
        d.ghost = text("div", "ghost", d.title)
        $(".editor").append(d.ghost)
        scroll(d)
      }
    }
    e.preventDefault()
    if (d.corner) stretch(d)
    else aim(d)
  }
  function stretch(d) {
    const gap = 8, one = (grid.clientWidth - gap * (ed.data.columns - 1)) / ed.data.columns + gap
    const w = between(Math.round((d.box.width + gap + d.x - d.sx) / one), 1, ed.data.columns)
    const asked = d.was[1] + (d.y - d.sy) / SCALE
    const h = Math.abs(asked - d.was[1]) < STEP / 2 ? d.was[1]
      : between(Math.round(asked / STEP) * STEP, ...ed.data.heights)
    d.size = [w, h]
    d.el.style.gridColumn = "span " + w
    d.el.style.minHeight = h * SCALE + "px"
    d.el.querySelector(".size").textContent = box(w, h)
  }
  // Where the card would go: in the row the pointer is in, before the first chart it is left of the middle of. The
  // charts stay still meanwhile, and a line shows the place.
  function aim(d) {
    d.ghost.style.left = d.x + 12 + "px"
    d.ghost.style.top = d.y + 12 + "px"
    const zone = area.getBoundingClientRect()
    const inside = d.x >= zone.left && d.x <= zone.right && d.y >= zone.top && d.y <= zone.bottom
    area.classList.toggle("over", inside)
    marker.hidden = !inside || !ed.cards.length
    d.index = null
    if (!inside) return
    const boxes = [...grid.children].map((el) => el.getBoundingClientRect())
    if (!boxes.length) { d.index = 0; return }
    const rows = []  // each row's first chart, how many it has, and its bottom: they differ in height
    boxes.forEach((b, j) => {
      if (!j || b.top > boxes[j - 1].top + 1) rows.push({ first: j, count: 0, bottom: 0 })
      const r = rows[rows.length - 1]
      r.count += 1
      r.bottom = Math.max(r.bottom, b.bottom)
    })
    const row = rows.find((r) => d.y <= r.bottom)
    const end = row ? row.first + row.count : boxes.length
    const left = row ? boxes.slice(row.first, end).findIndex((b) => d.x < b.left + b.width / 2) : -1
    const after = left < 0
    d.index = after ? end : row.first + left
    const b = boxes[after ? end - 1 : d.index]
    marker.style.left = (after ? b.right + 2 : b.left - 6) - zone.left - area.clientLeft + "px"
    marker.style.top = b.top - zone.top - area.clientTop + "px"
    marker.style.height = b.height + "px"
  }
  // Near the window's top or bottom, the page scrolls under the pointer.
  function scroll(d) {
    let box = root.getRootNode().host || root
    while (box && !(box.scrollHeight > box.clientHeight && /auto|scroll/.test(getComputedStyle(box).overflowY))) {
      box = box.parentElement
    }
    const tick = () => {
      if (ed.drag !== d) return
      const by = d.y < EDGE ? d.y - EDGE : d.y > innerHeight - EDGE ? d.y - innerHeight + EDGE : 0
      if (by && box) { box.scrollBy(0, between(by, -EDGE, EDGE) / 4); aim(d) }
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  }
  function end() {
    const d = ed.drag
    ed.drag = null
    if (d.on) drawn = {}  // what a drag left on the cards is drawn over
    d.away()
    d.ghost?.remove()
    d.el.classList.remove("moving")
    area.classList.remove("over")
    marker.hidden = true
    return d
  }
  function cancel(e) {
    if (!ed.drag || (e?.pointerId !== undefined && e.pointerId !== ed.drag.id)) return
    if (e?.type === "blur" && e.target !== window) return  // an element's, not the window's
    const d = end()
    if (d.on || ed.waiting) draw()
    if (d.on) live.textContent = t("Cancelled")
  }
  function dropped(e) {
    if (!ed.drag || e.pointerId !== ed.drag.id) return
    const d = end()
    const gone = d.key && at(d.key) < 0  // the page took it away meanwhile
    if (d.on && !gone && d.corner && d.size) { draw(); return resize(d.key, ...d.size) }
    if (d.on && !gone && !d.corner && d.index !== null) {
      draw()
      if (d.entry) {
        const once = ed.data.worklist.some((w) => w.key === d.entry.key)
        if (once && ed.cards.some((c) => c.source === d.entry.key)) return
        return add(d.entry, between(d.index, 0, ed.cards.length), false)
      }
      return move(d.key, d.index > at(d.key) ? d.index - 1 : d.index)
    }
    if (d.on || ed.waiting) draw()
    if (d.on) live.textContent = t("Cancelled")
  }

  find.oninput = () => draw()

  ed.update = (data, set) => {
    send = set
    const first = ed.data === null
    ed.data = data
    if (JSON.stringify(words) !== spoken) {
      spoken = JSON.stringify(words)
      drawn = {}
      $("#reports").textContent = t("Reports")
      $("#worklist").textContent = t("Your worklist")
      find.placeholder = t("Find a report")
      find.setAttribute("aria-label", t("Find a report"))
      $(".tools").setAttribute("aria-label", t("The selected chart"))
      grid.setAttribute("aria-label", t("The dashboard's charts"))
      $("#help").textContent = t("Drag, or use the keyboard: arrows move the selected chart, Shift and arrows resize it, Delete removes it.")
    }
    // An answer to an older copy than the last one sent: the lists count, not its cards.
    if (first || data.n >= ed.n) { ed.n = data.n; ed.cards = data.cards; ed.selected = data.selected }
    draw()
  }
  return ed
}

export default function (component) {
  const { data, parentElement, setStateValue } = component
  if (!data || !parentElement.querySelector(".editor")) return
  words = data.words
  if (!editors.has(parentElement)) editors.set(parentElement, makeEditor(parentElement))
  editors.get(parentElement).update(data, setStateValue)
}
"""


def _kinds() -> dict[str, str]:
    """The charts' names, as the dashboards page writes them."""
    return {c.value: charts.chart_name(c) for c in ChartType}


def edit(layout: Layout, reports: Sequence[Card], worklist: Sequence[Card], key: str) -> Layout | None:
    """Draw the editor on ``layout``; the layout as the reader changed it since the last run, None: they did not.
    Selecting a card is a change too (``Layout.selected``): the page shows its settings.

    ``key`` names the component's state: another key starts over. The keys of ``reports`` and of ``worklist`` are
    distinct, across both. A card added from a list gets a new ``key`` and that entry's as its ``source``, and keeps
    both: the page gives it back so until the dashboard is saved. A report can be added several times, a worklist entry
    once: it is not offered while a card has it as its ``source``. A card no longer in the layout was removed.

    The page keeps what is returned and gives it at the next run; giving another one (*Reset*) replaces what the
    browser shows. Each change reruns the page, or the fragment ``edit`` is called in.
    """
    state = st.session_state
    seen = f"{key}:seen"  # the number of the last copy returned
    sent = state[key].get("layout") if key in state else None
    n = _whole(sent.get("n")) if isinstance(sent, Mapping) else None
    changed = None
    if n is not None and n > state.get(seen, 0):
        state[seen] = n
        changed = layout = read(sent.get("cards"), layout, reports, worklist, sent.get("selected"))
    editor = st.components.v2.component("yamlboard_dashboard_editor", html=HTML, css=CSS, js=JS)  # as sort_table
    editor(key=key, on_layout_change=lambda: None, data={
        "n": state.get(seen, 0), "columns": layout.columns, "height": layout.height, "heights": list(HEIGHTS),
        "selected": layout.selected,
        "cards": [asdict(c) for c in layout.cards], "reports": [asdict(c) for c in reports],
        "worklist": [asdict(c) for c in worklist], "prefix": NEW, "max": MAX_CARDS, "kinds": _kinds(), "words": words(JS)})
    return changed
