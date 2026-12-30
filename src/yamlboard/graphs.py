"""The Graph view: a report's rows as edges between nodes, laid out by Graphviz in the browser.

The database groups the rows by pair of nodes (``query.graph_edges``); this module writes the DOT text that
``st.graphviz_chart`` draws. A node's colour is its kind's (the kind field's ``colors``, else the palette in the
order the kinds come); an edge's width grows with its measure, on a log scale, so one heavy edge does not hide the
others, and it reads the measure, or the label of its single row.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from itertools import pairwise
from typing import Any

import pandas as pd

from yamlboard import theme
from yamlboard.query import Measure
from yamlboard.schema import GraphDef, Report

HEIGHT = 560  # pixels: the card's graph, as a map's
CAPTION = 32  # pixels of a dashboard's cell kept for the line under its graph
# For ``wrap: auto``, the drawing's size in inches, as Graphviz lays it out with the attributes below: a node is
# 0.5 high, and as wide as its label (11-point Helvetica, about 0.08 in a character, plus 0.2 a side), 0.75 at
# least; nodes 0.25 apart, steps 0.6. The card, at 96 pixels an inch: about 1,100 pixels wide, HEIGHT high.
NODE_HEIGHT, CHAR_WIDTH, LABEL_MARGIN, MIN_NODE_WIDTH = 0.5, 0.08, 0.4, 0.75
NODE_SEP, RANK_SEP = 0.25, 0.6
LINK_CHAR_WIDTH = 0.065  # a link's label, 9-point Helvetica
READABLE = 0.7  # the smallest scale of a dashboard's graph: its names 10 px high, its links' labels 8
CARD = (1100 / 96, HEIGHT / 96)
NEUTRAL = "#9aa5b1"  # a node with no kind
ONE_LINE = 0  # "steps per line" for no wrapping, in the session and in view files: a selectbox cannot hold None


def _quote(text: Any) -> str:
    """A DOT identifier or label: the text in double quotes, its quotes and backslashes escaped."""
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _number(value: Any, number: Callable[[Any, bool], str] | None) -> str:
    """An edge's measure: by ``number`` (the Detail view's format: separators, decimals), else Python's own."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    v = float(value)
    integer = v.is_integer() and abs(v) < 1e15
    if number:
        return number(int(v) if integer else v, integer)
    return f"{int(v):,}" if integer else f"{v:,.3g}" if abs(v) >= 1 else f"{v:.3g}"


def kind_colors(edges: pd.DataFrame, colors: Mapping[str, str], palette: list[str]) -> dict[str, str]:
    """Each node kind's colour: the field's own, else the next colour of the palette not taken yet."""
    kinds = [k for col in ("yb_source_kind", "yb_target_kind") if col in edges for k in edges[col].dropna().astype(str)]
    taken = {c.lower() for c in colors.values()}
    free = iter([c for c in palette if c.lower() not in taken] or palette)
    out: dict[str, str] = {}
    for k in dict.fromkeys(kinds):
        out[k] = colors.get(k) or next(free, NEUTRAL)
    return out


def legend_html(kinds: Mapping[str, str]) -> str:
    """The kinds and their colours, for a caption that allows HTML. A kind is a value from the data: every character
    but a letter, a digit or a space goes as an entity, so it reads as text, neither HTML nor Markdown."""
    def plain(text: str) -> str:
        return "".join(c if c.isalnum() or c == " " else f"&#{ord(c)};" for c in text)

    return " · ".join(f'<span style="color:{c}">■</span> {plain(k)}' for k, c in kinds.items())


def _steps(edges: pd.DataFrame) -> dict[str, int]:
    """Each node's step along the longest path from a source. The link that closes a cycle does not count, so a cycle
    stops the count where it closes."""
    pairs = [(str(s), str(t)) for s, t in zip(edges["yb_source"], edges["yb_target"], strict=True)]
    step = {n: 0 for pair in pairs for n in pair}
    nexts: dict[str, list[str]] = {n: [] for n in step}
    for s, t in dict.fromkeys(pairs):
        if s != t:
            nexts[s].append(t)
    targets = {t for ts in nexts.values() for t in ts}
    seen: set[str] = set()
    walking: set[str] = set()
    closing: set[tuple[str, str]] = set()
    finished: list[str] = []
    for root in sorted(step, key=lambda n: n in targets):       # the sources first: a cycle closes where it is entered
        if root in seen:
            continue
        seen.add(root)
        walking.add(root)
        path = [(root, iter(nexts[root]))]
        while path:
            node, rest = path[-1]
            for t in rest:
                if t in walking:
                    closing.add((node, t))
                elif t not in seen:
                    seen.add(t)
                    walking.add(t)
                    path.append((t, iter(nexts[t])))
                    break
            else:
                path.pop()
                walking.discard(node)
                finished.append(node)
    for s in reversed(finished):                                # last finished first: a node before those it leads to
        for t in nexts[s]:
            if (s, t) not in closing:
                step[t] = max(step[t], step[s] + 1)
    return step


def auto_wrap(step: Mapping[str, int], direction: str, card: tuple[float, float] = CARD, link_label: int | None = None) -> int | None:
    """The steps a line holds that draw the graph largest in a ``card`` (width, height in inches); None: one line.
    A drawing too big for the card is scaled down to fit it: of the line lengths, the one that scales it down least,
    the longest of equals, so a graph that fits on one line stays on it. ``link_label``: see ``scale``."""
    if not step:
        return None
    length = max(step.values()) + 1
    best = max(range(2, length + 1), key=lambda n: (scale(step, direction, n, card, link_label), n), default=length)
    return best if best < length else None


def scale(step: Mapping[str, int], direction: str, per_line: int | None, card: tuple[float, float],
          link_label: int | None = None) -> float:
    """The scale a drawing of ``per_line`` steps a line (None: one line) takes to fit the ``card``, 1 at most (its own
    size). ``link_label``, in a dashboard's cell: the characters of the longest one, which a link that runs across makes
    room for; and a line then ends on its last name. The Reports page counts one link more: its lines stay as they were."""
    length = max(step.values()) + 1
    per_line = per_line or length
    breadth = max(pd.Series(list(step.values())).value_counts())   # the most nodes at one step
    width = max(MIN_NODE_WIDTH, sum(len(n) for n in step) / len(step) * CHAR_WIDTH + LABEL_MARGIN)
    along, gap, across = (width, RANK_SEP + (link_label or 0) * LINK_CHAR_WIDTH, breadth * (NODE_HEIGHT + NODE_SEP)) \
        if direction == "LR" else (NODE_HEIGHT, RANK_SEP, breadth * (width + NODE_SEP))
    long = per_line * (along + gap) - (0 if link_label is None else gap)
    deep = -(-length // per_line) * across     # a line's length, the lines' depth
    w, h = (long, deep) if direction == "LR" else (deep, long)
    return min(card[0] / w, card[1] / h, 1.0)


def readable(edges: pd.DataFrame, graph: GraphDef, card: tuple[float, float],
             texts: Sequence[str] = ()) -> tuple[pd.DataFrame, GraphDef]:
    """What of ``edges``, the heaviest first, a small ``card`` (width, height in inches) shows with labels one can read,
    and the graph that draws it: the report's lines, else, when they would be drawn too small, those of ``wrap: auto``
    in this card; else fewer links, the heaviest. ``texts``: what each link reads."""
    longest = [max(map(len, texts[:n]), default=0) for n in range(len(edges) + 1)] if texts else [0] * (len(edges) + 1)

    def fits(n: int) -> int | None:
        """The steps a line holds (0: one line) that draw the first ``n`` links large enough; None: none does."""
        step = _steps(edges.head(n))
        auto = auto_wrap(step, graph.direction, card, longest[n])
        for wrap in dict.fromkeys((auto if graph.wrap == "auto" else graph.wrap, auto)):
            if scale(step, graph.direction, wrap, card, longest[n]) >= READABLE:
                return wrap or ONE_LINE
        return None

    kept = len(edges)
    if kept > 1 and fits(kept) is None:  # about halved each time: a try reads every link
        low, high = 1, kept
        while high - low > 1:
            middle = (low + high) // 2
            low, high = (middle, high) if fits(middle) is not None else (low, middle)
        kept = low
    wrap = fits(kept) if kept else None
    return edges.head(kept), graph.model_copy(update={"wrap": wrap or None})


def link_texts(edges: pd.DataFrame, show_weight: bool, number: Callable[[Any, bool], str] | None = None) -> list[str]:
    """What each link reads: the label of its one row, else its measure if shown."""
    out = []
    for e in edges.to_dict("records"):
        label = e.get("yb_label") if int(e["yb_n"]) == 1 else None
        out.append(str(label) if label is not None and not pd.isna(label) else _number(e["yb_m"], number) if show_weight else "")
    return out


def weighted(edges: pd.DataFrame, measure: Measure) -> bool:
    """Whether the links read their measure: a row count of one each says nothing."""
    return not (measure.field == "*" and (pd.to_numeric(edges["yb_n"]) == 1).all())


def report_kinds(edges: pd.DataFrame, report: Report, colors: Mapping[str, Mapping[str, str]] | None = None) -> dict[str, str]:
    """``kind_colors`` with the colours of the report's kind fields, under ``colors``'s (by field)."""
    out: dict[str, str] = {}
    for name in (report.graph.target_kind, report.graph.source_kind):
        if name:
            out |= {**report.field_map[name].colors, **(colors or {}).get(name, {})}
    return kind_colors(edges, out, theme.series())


def dot(edges: pd.DataFrame, graph: GraphDef, kinds: Mapping[str, str], show_weight: bool,
        number: Callable[[Any, bool], str] | None = None) -> str:
    """The DOT text of ``edges`` (``graph_edges``' columns). ``show_weight``: edges read their measure, written by
    ``number``."""
    nodes: dict[str, str | None] = {}
    rows = edges.to_dict("records")     # each column's own type: iterrows makes integer ids floats beside a float
    for e in rows:
        for end in ("source", "target"):
            name, kind = str(e[f"yb_{end}"]), e.get(f"yb_{end}_kind")
            if nodes.get(name) is None:
                nodes[name] = None if kind is None or pd.isna(kind) else str(kind)
    step = _steps(edges) if graph.wrap else {}
    wrap = auto_wrap(step, graph.direction) if graph.wrap == "auto" else graph.wrap
    line = {n: k // wrap for n, k in step.items()} if wrap else {}
    if line:                                   # a line's nodes together, in order, so the lines stack in order
        nodes = dict(sorted(nodes.items(), key=lambda kv: line[kv[0]]))
    weights = pd.to_numeric(edges["yb_m"], errors="coerce").abs() if len(edges) else pd.Series(dtype=float)
    top = float(weights.max()) if len(weights) and weights.notna().any() else 0.0
    ink, soft = theme.INK[theme.mode()], theme.SOFT[theme.mode()]
    lines = [
        "digraph {",
        f'  graph [rankdir={graph.direction}, bgcolor="transparent", nodesep=0.25, ranksep=0.6, fontname="Helvetica"];',
        (f'  node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=11, color="{ink}", '
         f'fontcolor="{ink}", penwidth=0.6];'),
        f'  edge [fontname="Helvetica", fontsize=9, color="#7b8794", fontcolor="{soft}", arrowsize=0.6];',
    ]
    for name, kind in nodes.items():
        fill = kinds.get(kind, NEUTRAL) if kind else NEUTRAL
        tip = f"{name} ({kind})" if kind else name
        lines.append(f"  {_quote(name)} [fillcolor={_quote(fill + '33')}, color={_quote(fill)}, tooltip={_quote(tip)}];")
    for e, w, text in zip(rows, weights, link_texts(edges, show_weight, number), strict=True):
        width = 0.8 + (3.2 * math.log1p(w) / math.log1p(top) if top > 0 and pd.notna(w) else 0)
        attrs = [f"penwidth={width:.2f}"]
        if line and line[str(e["yb_source"])] != line[str(e["yb_target"])]:
            attrs.append("constraint=false")   # the link to the next line does not push it along this one
        if text or show_weight:
            attrs.append(f"label={_quote(text)}")
        lines.append(f"  {_quote(e['yb_source'])} -> {_quote(e['yb_target'])} [{', '.join(attrs)}];")
    # The nodes of each line's first column, in one rank, linked unseen: Graphviz keeps a flat link's tail first, so
    # the lines stack in order (left to right, they are rows; top to bottom, columns), a line's branches together.
    firsts = sorted((k, n) for n, k in step.items() if k % wrap == 0) if line else []
    firsts = [n for _, n in firsts]
    if len(firsts) > 1:
        lines.append("  { rank=same; " + " ".join(_quote(n) + ";" for n in firsts) + " }")
        lines.extend(f"  {_quote(a)} -> {_quote(b)} [style=invis];" for a, b in pairwise(firsts))
    lines.append("}")
    return "\n".join(lines)
