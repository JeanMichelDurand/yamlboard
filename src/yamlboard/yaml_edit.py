"""Change values in a YAML text and leave the rest as its author wrote it: comments, order, quotes, blank lines.

``rewrite(text, doc)`` gives a text that loads as ``doc``. It compares ``doc`` with what the text holds and edits only
the lines of what differs. The result is loaded again and compared: an edit it cannot make in place (an anchor, a
shape PyYAML's marks do not tell) writes the whole top-level section again, its comments with it.
``lost_comments`` says which ones went. Pure: PyYAML gives each value's place in the text, nothing else is needed.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Mapping
from typing import Any

import yaml

from yamlboard import yaml_text
from yamlboard.discover import to_yaml, with_section

Path = tuple[Any, ...]  # the keys and the list positions that lead to a value


class CannotEdit(ValueError):
    """The text cannot be made to hold the change: it is to be edited by hand."""


def same(a: Any, b: Any) -> bool:
    """Equal, and written alike: 1 is not true, nor 1.0."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    return type(a) is type(b) and (a == b or repr(a) == repr(b))  # .nan is .nan


def rewrite(text: str, doc: Mapping[str, Any]) -> str:
    """``text``, the YAML of a mapping, changed to load as ``doc``. ``CannotEdit`` when it cannot be."""
    before, doc = _load(text), dict(doc)
    out = text
    for key in [*before, *(k for k in doc if k not in before)]:
        if key in doc and key in before and same(before[key], doc[key]):
            continue
        target = _load(out)
        if key in doc:
            target[key] = doc[key]
        else:
            target.pop(key)
        edited = _attempt(lambda now=out, k=key: _change(now, (k,), before.get(k, _NONE), doc.get(k, _NONE)), target)
        if edited is None and isinstance(key, str):
            edited = _attempt(lambda now=out, k=key: with_section(now, k, doc.get(k)), target)
        if edited is None:
            raise CannotEdit(f"{key}: this file is written in a way only its YAML can be edited by hand")
        out = edited
    return out


_NONE = object()  # no such key


def _load(text: str) -> dict[Any, Any]:
    doc = yaml_text.load(text)
    if doc is None:
        return {}
    if not isinstance(doc, dict):
        raise CannotEdit("expected a mapping at the top level")
    return doc


def _attempt(edit: Callable[[], str], target: dict[Any, Any]) -> str | None:
    """``edit``'s text if it loads as ``target``."""
    try:
        text = edit()
        return text if same(_load(text), target) else None
    except (CannotEdit, yaml.YAMLError, LookupError, AttributeError, TypeError, ValueError):
        return None


def _change(text: str, path: Path, old: Any, new: Any) -> str:
    """``text`` with the value at ``path``, ``old``, made ``new``."""
    if new is _NONE:
        return _delete(text, path)
    if old is _NONE:
        return _insert(text, path, new)
    if same(old, new):
        return text
    if isinstance(old, dict) and isinstance(new, dict) and old and new:
        for k in [k for k in old if k not in new]:
            text = _delete(text, (*path, k))
        for k, v in new.items():
            text = _change(text, (*path, k), old.get(k, _NONE), v)
        return text
    if (isinstance(old, list) and isinstance(new, list) and new and not isinstance(_node(text, path)[1], str)
            and not _node(text, path)[1].flow_style and all(isinstance(v, dict) for v in (*old, *new))):
        return _change_items(text, path, old, new)
    return _replace(text, path, new)


def _change_items(text: str, path: Path, old: list[Any], new: list[Any]) -> str:
    """A block list of mappings: those gone leave, those still there are changed in place, the new ones go last. An
    item is known by its name, else by its place."""
    names = [_name(v) for v in old], [_name(v) for v in new]
    if None in names[0] or None in names[1] or len(set(names[0])) < len(old) or len(set(names[1])) < len(new):
        names = list(range(len(old))), list(range(len(new)))
    elif len(old) == len(new):  # a renamed item is the one in its place
        names = ([o if o in names[1] else i for i, o in enumerate(names[0])],
                 [n if n in names[0] else i for i, n in enumerate(names[1])])
    kept = [i for i, n in enumerate(names[0]) if n in names[1]]
    if [names[0][i] for i in kept] != names[1][:len(kept)]:  # in another order
        return _replace(text, path, new)
    if not kept:
        return _replace(text, path, new)
    for i in reversed([i for i in range(len(old)) if i not in kept]):
        text = _delete_item(text, path, i)
    for place, i in enumerate(kept):
        text = _change(text, (*path, place), old[i], new[place])
    for v in new[len(kept):]:
        text = _append(text, path, v)
    return text


def _name(item: Mapping[str, Any]) -> Any:
    return next((item[k] for k in ("name", "mapping", "start", "field") if isinstance(item.get(k), str)), None)


# --- places in the text -----------------------------------------------------------------------------------------------

def _node(text: str, path: Path) -> tuple[yaml.Node | None, yaml.Node]:
    """The key's node, None for a list item, and the value's."""
    key, node = None, yaml.compose(text, yaml.SafeLoader)
    for step in path:
        if isinstance(node, yaml.SequenceNode):
            key, node = None, node.value[step]
        else:
            pairs = {_scalar(k): (k, v) for k, v in node.value}
            key, node = pairs[step]
    return key, node


def _scalar(node: yaml.Node) -> Any:
    return yaml.safe_load(yaml.serialize(node))


def _end(text: str, node: yaml.Node) -> int:
    """Where the node's last character ends: PyYAML's mark of a block goes on to the next key, past the comments."""
    if isinstance(node, yaml.CollectionNode) and not node.flow_style:
        if not node.value:
            return node.start_mark.index
        last = node.value[-1]
        return _end(text, last[1] if isinstance(last, tuple) else last)
    start = node.start_mark.index
    return start + len(text[start:node.end_mark.index].rstrip()) if isinstance(node, yaml.ScalarNode) else node.end_mark.index


def _line_start(text: str, i: int) -> int:
    return text.rfind("\n", 0, i) + 1


def _line_end(text: str, i: int) -> int:
    """After the line's own end; the text's, on its last line."""
    end = text.find("\n", i)
    return len(text) if end < 0 else end + 1


def _is_block(node: yaml.Node) -> bool:
    return (isinstance(node, yaml.CollectionNode) and not node.flow_style) or (
        isinstance(node, yaml.ScalarNode) and node.style in ("|", ">"))


# --- values as text ---------------------------------------------------------------------------------------------------

def _inline(value: Any) -> str:
    """``value`` on one line."""
    out = yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, width=float("inf"), sort_keys=False)
    return out.removesuffix("\n").removesuffix("\n...")


def _fits_a_line(value: Any) -> bool:
    if isinstance(value, dict):
        return not value
    if isinstance(value, list):
        return all(not isinstance(v, dict | list) and _fits_a_line(v) for v in value)
    return not (isinstance(value, str) and "\n" in value)


def _literal(value: str) -> str:
    """The lines of a multi-line text under ``|``, not indented yet."""
    chomp = "-" if not value.endswith("\n") else "+" if value.endswith("\n\n") else ""
    indent = "2" if value.startswith((" ", "\n")) else ""  # else read from the first line
    return f"|{indent}{chomp}\n" + "\n".join(
        "  " + line if line else "" for line in value.removesuffix("\n").split("\n"))


def _entry(key: Any, value: Any, indent: int) -> str:
    """``key: value`` in a block at column ``indent``; no indent on the first line, no line end on the last."""
    if isinstance(value, str) and "\n" in value:
        out = f"{_inline(key)}: {_literal(value)}"
    elif _fits_a_line(value):
        out = f"{_inline(key)}: {_inline(value)}"
    else:
        out = to_yaml({key: value}).rstrip("\n")
    return _indented(out, indent)


def _indented(text: str, indent: int) -> str:
    return text.replace("\n", "\n" + " " * indent) if indent else text


# --- edits ------------------------------------------------------------------------------------------------------------

def _replace(text: str, path: Path, value: Any) -> str:
    key, node = _node(text, path)
    start, end = node.start_mark.index, _end(text, node)
    if key is None:
        raise CannotEdit("a list item that is not a mapping")
    if _in_flow(text, path) or (_fits_a_line(value) and not _is_block(node)):
        space = "" if text[start - 1:start].isspace() else " "  # `key:` with nothing after it
        return text[:start] + space + _inline(value) + text[end:]
    at = key.start_mark.index
    return text[:at] + _entry(path[-1], value, key.start_mark.column) + text[max(end, key.end_mark.index + 1):]


def _in_flow(text: str, path: Path) -> bool:
    return any(_node(text, path[:i])[1].flow_style for i in range(len(path)))


def _insert(text: str, path: Path, value: Any) -> str:
    parent = _node(text, path[:-1])[1]
    if _in_flow(text, path):
        last = parent.value[-1][1] if parent.value else None
        at = _end(text, last) if last else parent.start_mark.index + 1
        return text[:at] + (", " if last else "") + _inline({path[-1]: value})[1:-1] + text[at:]
    at = _line_end(text, _end(text, parent))
    indent = parent.start_mark.column
    line = " " * indent + _entry(path[-1], value, indent) + "\n"
    return text[:at] + ("" if text[:at].endswith("\n") else "\n") + line + text[at:]


def _delete(text: str, path: Path) -> str:
    parent, (key, node) = _node(text, path[:-1])[1], _node(text, path)
    keys = [k.start_mark.index for k, _ in parent.value]
    i = keys.index(key.start_mark.index)
    start, end = keys[i], max(_end(text, node), key.end_mark.index + 1)
    if _in_flow(text, path):
        if i + 1 < len(keys):
            return text[:start] + text[keys[i + 1]:]
        return text[:_end(text, parent.value[i - 1][1]) if i else start] + text[end:]
    line = _line_start(text, start)
    if not text[line:start].strip():
        return text[:line] + text[_line_end(text, end):]
    return text[:start] + text[keys[i + 1]:]  # on its item's dash: the next key takes its place


def _dash(text: str, item: yaml.Node) -> int:
    return text.rindex("-", 0, item.start_mark.index)


def _delete_item(text: str, path: Path, i: int) -> str:
    item = _node(text, (*path, i))[1]
    return text[:_line_start(text, _dash(text, item))] + text[_line_end(text, _end(text, item)):]


def _append(text: str, path: Path, value: Any) -> str:
    items = _node(text, path)[1]
    dash = _dash(text, items.value[-1])
    indent = dash - _line_start(text, dash)
    at = _line_end(text, _end(text, items))
    if text[_line_start(text, dash):dash].strip():
        raise CannotEdit("a list in a list")
    line = " " * indent + _indented(to_yaml({"_": [value]}).split("\n", 1)[1].rstrip("\n"), indent) + "\n"
    return text[:at] + ("" if text[:at].endswith("\n") else "\n") + line + text[at:]


# --- comments ---------------------------------------------------------------------------------------------------------

def comments(text: str) -> list[str]:
    """The YAML's own comments, in order: not the ``#`` of a value, nor a comment of the SQL."""
    blank = list(text)
    try:
        for token in yaml.scan(text, yaml.SafeLoader):
            if isinstance(token, yaml.ScalarToken):
                start, end = token.start_mark.index, token.end_mark.index
                if token.style in ("|", ">"):  # the mark's line may end with a comment
                    start = _line_end(text, start)
                for i in range(start, end):
                    if text[i] != "\n":
                        blank[i] = "x"
    except yaml.YAMLError:
        return []
    return [m.group().strip() for m in re.finditer(r"(?:(?<=\s)|^)#[^\n]*", "".join(blank), re.MULTILINE)]


def lost_comments(before: str, after: str) -> list[str]:
    """The comments of ``before`` that ``after`` no longer has."""
    left = Counter(comments(after))
    out = []
    for c in comments(before):
        if left[c]:
            left[c] -= 1
        else:
            out.append(c)
    return out
