"""Change values in a JSON text and leave the rest as its author wrote it: a chart on one line stays on one line.

``rewrite(text, doc)`` gives a text that loads as ``doc``: what is equal keeps its own characters, what is new is written as its
neighbours are, on one line or on several. Pure: standard library only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

_SPACE = re.compile(r"[ \t\r\n]*")
_DECODER = json.JSONDecoder()


@dataclass(frozen=True)
class _Node:
    """A value, and its characters in the text. ``items``: those of a list or a mapping, whose ``keys`` they have."""

    value: Any
    start: int
    end: int
    items: tuple[_Node, ...] = ()
    keys: tuple[str, ...] = ()
    heads: tuple[int, ...] = ()  # where each item starts, its key included


def rewrite(text: str, doc: Mapping[str, Any]) -> str:
    """``text``, a JSON mapping, changed to load as ``doc``."""
    out = text
    try:
        node = _read(text, _SPACE.match(text).end())
        out = text[:node.start] + _write(text, node, dict(doc)) + text[node.end:]
        if _same(json.loads(out), dict(doc)):
            return out
    except (ValueError, IndexError):
        pass
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"  # a shape not foreseen: whole, and right


def _same(a: Any, b: Any) -> bool:
    """Equal, and written alike: 1 is not true, nor 1.0."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _read(text: str, at: int) -> _Node:
    value, end = _DECODER.raw_decode(text, at)
    if not isinstance(value, dict | list) or not value:
        return _Node(value, at, end)
    items, keys, heads = [], [], []
    pos = at + 1
    while pos < end - 1:
        pos = _SPACE.match(text, pos).end()
        heads.append(pos)
        if isinstance(value, dict):
            key, pos = _DECODER.raw_decode(text, pos)
            keys.append(key)
            pos = _SPACE.match(text, _SPACE.match(text, pos).end() + 1).end()  # past the colon
        items.append(_read(text, pos))
        pos = _SPACE.match(text, items[-1].end).end()
        if text[pos] != ",":
            break
        pos += 1
    if len(set(keys)) < len(keys):
        raise ValueError("a key written twice")
    return _Node(value, at, end, tuple(items), tuple(keys), tuple(heads))


def _write(text: str, old: _Node, new: Any) -> str:
    if _same(old.value, new):
        return text[old.start:old.end]
    if not old.items or not new or type(old.value) is not type(new):
        return _fresh(text, old.start, new, "\n" in text[old.start:old.end])
    held = [text[h:i.end] for h, i in zip(old.heads, old.items, strict=True)]
    lines = "\n" in text[old.start:old.heads[0]]
    if isinstance(new, dict):
        places = {k: n for n, k in enumerate(old.keys)}
        order = [k for k in old.keys if k in new] + [k for k in new if k not in places]
        parts = [text[old.heads[n]:old.items[n].start] + _write(text, old.items[n], new[k]) if (n := places.get(k)) is not None else
                 f"{json.dumps(k, ensure_ascii=False)}: " + _fresh(text, old.heads[0], new[k], lines) for k in order]
    else:
        was, now = ([json.dumps(v, sort_keys=True) for v in values] for values in (old.value, new))
        parts = []
        for how, a, b, c, d in SequenceMatcher(None, was, now, autojunk=False).get_opcodes():
            if how == "equal":
                parts += held[a:b]
            elif how == "replace" and b - a == d - c:  # changed where they are
                parts += [_write(text, old.items[a + i], new[c + i]) for i in range(d - c)]
            else:
                parts += [held[was.index(now[n])] if now[n] in was else _fresh(text, old.heads[0], new[n], False) for n in range(c, d)]
    opening, closing = text[old.start:old.heads[0]], text[old.items[-1].end:old.end]
    between = text[old.items[0].end:old.heads[1]] if len(old.items) > 1 else "," + (opening[1:] if lines else " ")
    return opening + between.join(parts) + closing


def _fresh(text: str, at: int, value: Any, lines: bool) -> str:
    """``value`` where the text is at ``at``: on several ``lines``, under the indent of its line, or on one."""
    if not lines or not isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False)
    line = text[text.rfind("\n", 0, at) + 1:at]
    indent = line[:len(line) - len(line.lstrip())]
    return json.dumps(value, indent=2, ensure_ascii=False).replace("\n", "\n" + indent)
