"""One HTML file of ready figures, that opens with no board and no network, and prints.

``render(Page)`` knows no database: whoever computed the figures, with their reader's rights, hands over what may be seen,
and the file holds nothing else. A page has one card per chart.

What keeps the file safe to open: every text goes through ``_esc``, and the data of the scripts through ``_json``; its
policy (``_policy``) lets no script run but its own, by hash, and lets it ask nothing of any host; its only link is the
look's own (``_help``). The charts are Vega-Lite's, whose expressions run in Vega's interpreter: no ``eval``. Pure: no
Streamlit.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Any

from yamlboard import theme
from yamlboard.i18n import ENGLISH, LANGUAGES, language, number, tr

PACKAGE = Path(__file__).resolve().parent
LIBRARY = ("vega.min.js", "vega-lite.min.js", "vega-interpreter.js")  # in this order (vega/library.json); 0.8 MB of the file
SHORT = 20  # characters: a column of texts this short stays on one line, a date is not cut at its hyphens


@dataclass(frozen=True)
class Number:
    """A figure on its own (a KPI card)."""

    label: str
    value: str
    change: str = ""
    good: bool | None = None  # whether the change is welcome; None: neither
    note: str = ""


@dataclass(frozen=True)
class Table:
    """Cells as they are read. ``total``: the rows there were, when the table holds fewer."""

    columns: Sequence[tuple[str, bool]]  # (title, whether it is of numbers)
    rows: Sequence[Sequence[str]]
    total: int = 0


@dataclass(frozen=True)
class Card:
    heading: str
    about: str = ""  # what it shows, its period, its filters, when it was read
    chart: dict[str, Any] | None = None  # a Vega-Lite specification that holds its data
    alternative: str = ""  # what the chart shows, in words
    numbers: Sequence[Number] = ()
    table: Table | None = None
    notes: Sequence[str] = ()


@dataclass(frozen=True)
class Page:
    title: str
    cards: Sequence[Card]
    description: str = ""
    read: str = ""  # when the figures were read
    context: Sequence[tuple[str, str]] = ()  # the period and the filters applied: (what, its value)


# --- the look -----------------------------------------------------------------


@dataclass(frozen=True)
class File:
    data: bytes = field(repr=False)
    type: str  # MIME

    @property
    def address(self) -> str:
        return f"data:{self.type};base64,{base64.b64encode(self.data).decode('ascii')}"


@dataclass(frozen=True)
class FontFile:
    data: bytes = field(repr=False)
    type: str  # MIME
    family: str = ""
    weight: str = "400"
    style: str = "normal"


@dataclass(frozen=True)
class Fonts:
    """CSS lists of fonts."""

    text: str = 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif'
    headings: str = text
    code: str = "ui-monospace, Consolas, monospace"


@dataclass(frozen=True)
class States:
    good: str = "#0a7a3b"
    warning: str = "#8a5a00"
    bad: str = "#b3261e"


@dataclass(frozen=True)
class Look:
    """What the file is drawn with; its colours are ``#rrggbb``. It has the names of the board's theme, which takes this
    class's place."""

    primary: str = "#174D98"
    on_primary: str = "#FFFFFF"
    background: str = "#FFFFFF"
    panels: str = "#EEF3F8"
    text: str = "#0B0B0B"
    soft: str = "#4A5563"  # a text that matters less
    borders: str = "#D5DBE3"
    link: str = "#174D98"
    states: States = States()
    series: tuple[str, ...] = ()  # the colours of series, when a chart names none; empty: the chart library's
    scale: tuple[str, str] | None = None  # from the least to the most, the same way
    title: str = "yamlboard"
    mode: str = "light"  # or dark
    radius: int = 8
    logo: File | None = None
    fonts: Fonts = Fonts()
    font_css: str = ""  # the @font-face rules, their files inside
    font_files: tuple[FontFile, ...] = ()  # the same files, for what is no web page
    footer: str | None = None
    help: tuple[str, str] | None = None  # (text, address)


def look(of: theme.Theme | None = None, mode: str | None = None) -> Look:
    """The look of the board's theme: the one place an HTML export takes its colours and logo from. ``mode``: the light side
    when there is one, as a page is printed; the charts take the same (``theme.mode``, where there is no session)."""
    of = of or theme.current()
    mode = mode or (theme.LIGHT if theme.LIGHT in of.sides else theme.DARK)
    page, light = of.page(mode), mode == theme.LIGHT
    logo = of.logo_of(mode)
    if logo is None or logo.lstrip().startswith("<"):  # the theme's logos are the text of an SVG, or a path
        file = File(logo.encode() if logo else (PACKAGE / "assets" / "yamlboard.svg").read_bytes(), "image/svg+xml")
    else:
        file = File(Path(logo).read_bytes(), mimetypes.guess_type(logo)[0] or "image/png")
    return Look(**page, on_primary=theme.on_primary(page["primary"]), soft=theme.SOFT[mode], link=theme.LINKS[mode],
                borders="#D5DBE3" if light else "#3A4352", states=States() if light else States("#5FD38D", "#F2C14E", "#FF9A9A"),
                series=tuple(of.series(mode)), title=of.title, mode=mode, logo=file)


def _css(to: Look) -> str:
    colors = {n: getattr(to, n) for n in ("primary", "background", "panels", "text", "soft", "borders", "link")}
    colors |= {n: getattr(to.states, n) for n in ("good", "bad")}
    if to.mode not in ("light", "dark"):
        raise ValueError(f"not a mode: {to.mode!r}")
    for color in (*colors.values(), *to.series, *(to.scale or ())):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError(f"not a colour: {color!r}")
    for font in (to.fonts.text, to.fonts.headings):
        if re.search(r"[<>{};\\@]|/\*", font):
            raise ValueError(f"not a list of fonts: {font!r}")
    if "<" in to.font_css:
        raise ValueError("not a style sheet: it would end the file's own")
    names = " ".join(f"--{n}: {c};" for n, c in colors.items())
    return f"""{to.font_css}
:root {{ color-scheme: {to.mode}; {names} --radius: {int(to.radius)}px; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0 auto; padding: 24px; max-width: 1000px; background: var(--background); color: var(--text);
  font: 14px/1.45 {to.fonts.text}; }}
h1, h2 {{ font-family: {to.fonts.headings}; }}
a {{ color: var(--link); }}
header {{ display: flex; gap: 14px; align-items: flex-start; border-bottom: 3px solid var(--primary); padding-bottom: 12px; }}
header img {{ height: 40px; max-width: 160px; }}
h1 {{ font-size: 24px; line-height: 1.25; margin: 0; overflow-wrap: anywhere; }}
h2 {{ font-size: 16px; margin: 24px 0 8px; overflow-wrap: anywhere; }}
.read, .about {{ margin: 2px 0 0; color: var(--soft); overflow-wrap: anywhere; }}
.about {{ margin: -4px 0 8px; font-size: 13px; }}
dl {{ display: grid; grid-template-columns: max-content 1fr; gap: 2px 14px; margin: 14px 0 0; }}
dt {{ color: var(--soft); }}
dd {{ margin: 0; overflow-wrap: anywhere; }}
.chart svg {{ display: block; max-width: 100%; height: auto; }}
.numbers {{ display: flex; flex-wrap: wrap; gap: 12px; }}
.number {{ border: 1px solid var(--borders); border-radius: var(--radius); padding: 10px 14px; min-width: 170px; }}
.number b {{ display: block; font-size: 26px; font-weight: 600; }}
.number small {{ display: block; color: var(--soft); }}
.good {{ color: var(--good); }}
.bad {{ color: var(--bad); }}
.note, .cut {{ margin: 6px 0; }}
.note {{ color: var(--soft); }}
.cut {{ font-weight: 600; }}
footer {{ margin-top: 24px; padding-top: 8px; border-top: 1px solid var(--borders); color: var(--soft); }}
.wide {{ overflow-x: auto; }}
table {{ border-collapse: collapse; margin-top: 12px; font-size: 13px; }}
th, td {{ border-bottom: 1px solid var(--borders); padding: 4px 10px; text-align: left; vertical-align: top; white-space: pre-wrap; }}
th {{ background: var(--panels); overflow-wrap: anywhere; min-width: 5em; }}
.n {{ text-align: right; font-variant-numeric: tabular-nums; }}
td.n, .short {{ white-space: nowrap; }}
#tip {{ position: fixed; z-index: 1; pointer-events: none; padding: 6px 10px; border: 1px solid var(--borders); border-radius: var(--radius);
  background: var(--background); box-shadow: 0 2px 8px #0003; font-size: 12px; max-width: 360px; }}
#tip div {{ overflow-wrap: anywhere; }}
@page {{ margin: 14mm; }}
@media print {{
  body {{ padding: 0; max-width: none; print-color-adjust: exact; -webkit-print-color-adjust: exact; }}
  .chart, .numbers, .number, tr {{ break-inside: avoid; }}
  h2, .about {{ break-after: avoid; }}
  thead {{ display: table-header-group; }}
  .wide {{ overflow: visible; }}
  table {{ font-size: 11px; width: 100%; }}
  th {{ min-width: 0; }}
  #tip {{ display: none; }}
}}
"""


def _config(to: Look) -> dict[str, Any]:
    """What a chart takes from the look."""
    ranges = {"category": list(to.series)} if to.series else {}
    if to.scale:
        ranges |= {"ramp": list(to.scale), "heatmap": list(to.scale)}
    return {**({"range": ranges} if ranges else {}), "background": to.background, "font": to.fonts.text, "view": {"stroke": None},
            "axis": {"labelColor": to.soft, "titleColor": to.soft, "labelFontSize": 12, "titleFontSize": 12,
                     "titleFontWeight": "normal", "gridColor": to.borders, "gridOpacity": 0.6, "domainColor": to.borders,
                     "tickColor": to.borders, "titlePadding": 10},
            "axisQuantitative": {"tickCount": 6}, "axisTemporal": {"labelOverlap": True, "labelSeparation": 10},
            "legend": {"labelColor": to.text, "labelFontSize": 12, "titleColor": to.text}}


# --- the file -----------------------------------------------------------------


# Nothing but text enters the page here (``textContent``): a value cannot become markup. A chart that cannot be drawn
# leaves the words in its place.
_SCRIPT = """
(() => {
"use strict";
const { charts, config } = JSON.parse(document.getElementById("charts").textContent);
const tip = document.getElementById("tip");
const refuse = () => Promise.reject(new Error("this file asks nothing of any host"));
const loader = { load: refuse, sanitize: refuse, http: refuse, file: refuse };
function hover(handler, event, item, value) {
  tip.hidden = value == null || value === "";
  if (tip.hidden) return;
  tip.replaceChildren(...(typeof value === "object" ? Object.entries(value).map(([k, v]) => k + ": " + v) : [String(value)])
    .map(text => { const line = document.createElement("div"); line.textContent = text; return line; }));
  const box = tip.getBoundingClientRect();
  tip.style.left = Math.max(4, Math.min(event.clientX + 14, innerWidth - box.width - 4)) + "px";
  tip.style.top = Math.max(4, Math.min(event.clientY + 14, innerHeight - box.height - 4)) + "px";
}
charts.forEach(async (spec, i) => {
  const at = document.getElementById("chart-" + i), drawn = document.createElement("div");
  try {
    const quiet = { level: () => quiet, warn: () => quiet, info: () => quiet, debug: () => quiet, error: () => quiet };
    const compiled = vegaLite.compile(spec, { config, logger: quiet }).spec;
    const view = new vega.View(vega.parse(compiled, null, { ast: true }),
      { expr: vegaInterpreter, renderer: "svg", loader, logLevel: vega.Error });
    await view.tooltip(hover).initialize(drawn).runAsync();
    at.setAttribute("role", "img");
    at.setAttribute("aria-label", at.textContent.trim());
    at.replaceChildren(drawn);
  } catch (e) { console.error(e); }
});
})();
"""


def _esc(text: object) -> str:
    """``text`` in the page, in an element or a quoted attribute. A control character has no place in HTML."""
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "\ufffd", str(text)), quote=True)


def _json(value: Any) -> str:
    """``value`` inside a script element: ASCII, so U+2028 is an escape, and nothing that ends the element or opens a
    comment."""
    text = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def _hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii") + "'"


def _policy(scripts: Sequence[str], style: str) -> str:
    """Nothing is asked of any host, and nothing runs but this file's own scripts."""
    return "; ".join(("default-src 'none'", f"script-src {' '.join(map(_hash, scripts)) or chr(39) + 'none' + chr(39)}",
                      f"style-src {_hash(style)}", "img-src data:", "font-src data:", "base-uri 'none'", "form-action 'none'"))


@lru_cache(maxsize=1)
def _library() -> tuple[str, ...]:
    return tuple((PACKAGE / "vega" / name).read_text(encoding="utf-8") for name in LIBRARY)


def _help(text: str, address: str) -> str:
    """The look's link; its text alone when it leads elsewhere than to a page or a mailbox."""
    if not re.match(r"(https?://|mailto:)[^\s]+$", address, re.IGNORECASE):
        return _esc(text)
    return f'<a href="{_esc(address)}" rel="noopener noreferrer">{_esc(text)}</a>'


def _number(n: Number) -> str:
    tone = {True: ' class="good"', False: ' class="bad"', None: ""}[n.good]
    return (f'<div class="number">{_esc(n.label)}<b>{_esc(n.value)}</b>'
            + (f"<span{tone}>{_esc(n.change)}</span>" if n.change else "")
            + (f"<small>{_esc(n.note)}</small>" if n.note else "") + "</div>")


def _table(t: Table) -> str:
    kinds = [' class="n"' if numeric else ' class="short"' if all(len(r[i]) <= SHORT for r in t.rows) else ""
             for i, (_, numeric) in enumerate(t.columns)]
    head = "".join(f'<th scope="col" class="{"n" * numeric}{" short" * (len(title) <= SHORT // 2)}">{_esc(title)}</th>'
                   for title, numeric in t.columns)
    body = "\n".join("<tr>" + "".join(f"<td{k}>{_esc(cell)}</td>" for cell, k in zip(row, kinds, strict=True)) + "</tr>"
                     for row in t.rows)
    cut_text = tr("This table is cut: the first {shown} of {n} rows.", shown=number(len(t.rows)), n=number(t.total))
    cut = (f'<p class="cut">{_esc(cut_text)}</p>\n'
           if t.total > len(t.rows) else "")
    return f'{cut}<div class="wide"><table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody></table></div>\n'


def render(page: Page, to: Look | None = None) -> str:
    """The file's text."""
    to = to or look()
    style, charts, body = _css(to), [], []
    for card in page.cards:
        body.append(f"<section>\n<h2>{_esc(card.heading)}</h2>\n")
        if card.about:
            body.append(f'<p class="about">{_esc(card.about)}</p>\n')
        if card.numbers:
            body.append(f'<div class="numbers">{"".join(map(_number, card.numbers))}</div>\n')
        if card.chart is not None:
            body.append(f'<div class="chart" id="chart-{len(charts)}">{_esc(card.alternative)}</div>\n')
            charts.append(card.chart)
        body += [f'<p class="note">{_esc(note)}</p>\n' for note in card.notes]
        if card.table is not None:
            body.append(_table(card.table))
        body.append("</section>\n")
    scripts = [*_library(), _SCRIPT] if charts else []
    logo = f'<img alt="{_esc(to.title)}" src="{_esc(to.logo.address)}">' if to.logo else ""
    foot = " · ".join(x for x in (_esc(to.footer) if to.footer else "", _help(*to.help) if to.help else "") if x)
    context = "".join(f"<dt>{_esc(what)}</dt><dd>{_esc(value)}</dd>" for what, value in page.context)
    licences = (PACKAGE / "vega" / "LICENSES.txt").read_text(encoding="utf-8") if charts else ""
    return "".join((
        '<!doctype html>\n', f'<html lang="{language() if language() in LANGUAGES else ENGLISH}">\n<head>\n<meta charset="utf-8">\n',
        f'<meta http-equiv="Content-Security-Policy" content="{_policy(scripts, style)}">\n',
        '<meta name="referrer" content="no-referrer">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        f"<title>{_esc(page.title)}</title>\n<style>{style}</style>\n</head>\n<body>\n",
        f"<header>{logo}<div><h1>{_esc(page.title)}</h1>",
        *(f'<p class="read">{_esc(x)}</p>' for x in (page.description, page.read) if x), "</div></header>\n<main>\n",
        f"<dl>{context}</dl>\n" if context else "", *body, "</main>\n", f"<footer>{foot}</footer>\n" if foot else "",
        '<div id="tip" hidden></div>\n' if charts else "",
        f'<script type="application/json" id="charts">{_json({"charts": charts, "config": _config(to)})}</script>\n'
        if charts else "",
        *(f"<script>{s}</script>\n" for s in scripts),
        f"<!--\n{licences}-->\n" if licences else "", "</body>\n</html>\n"))
