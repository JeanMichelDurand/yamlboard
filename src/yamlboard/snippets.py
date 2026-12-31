"""Reusable SQL: ``{{ snippet('name', arg=...) }}`` in a report's query, replaced by the snippet's text when the
report loads (``schema.parse_report``), so everything after it (binds, checks, the query builder) reads plain SQL.

A snippet comes from the report's ``snippets:`` or from ``snippets/<name>.sql`` in the reports folder; the report's
own wins. In its text ``{{ arg }}`` is an argument, and it may call other snippets. Arguments are SQL written by the
report's author, never a reader's input: a reader's values stay binds (``:name``), in a snippet as in the query.

Pure: no Streamlit, no database.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from yamlboard import region

FOLDER = "snippets"  # in the reports folder: one <name>.sql per shared snippet
SOURCES = f"{FOLDER}/sources.yml"  # in the reports folder: what a report's ``sources: shared`` reads

# What the scan stops at, leftmost first: a comment (left as it is), quoted text, a call, an argument.
_TOKEN = re.compile(r"""(?P<comment>--[^\n]*|/\*.*?\*/)
                      | (?P<quoted>'(?:[^']|'')*'|"(?:[^"]|"")*")
                      | (?P<call>\{\{\s*snippet\s*\()
                      | \{\{\s*(?P<arg>[A-Za-z_]\w*)\s*\}\}""", re.DOTALL | re.VERBOSE)
_CALL = re.compile(r"\{\{\s*snippet\s*\(")
_ARG = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")
_STRING = r"""'(?:[^']|'')*'|"(?:[^"]|"")*\""""
_NAME = re.compile(rf"\s*({_STRING})\s*", re.DOTALL)
_KEYWORD = re.compile(rf",\s*([A-Za-z_]\w*)\s*=\s*({_STRING}|-?\d+(?:\.\d+)?|[A-Za-z_]\w*)\s*", re.DOTALL)
# Calls, and characters each time a snippet's text goes in another, in one query: thirty snippets that each call the one before twice make a billion
MOST_CALLS, MOST_TEXT = 10_000, 10_000_000
_DEEP = 50  # snippets that call one another
_END = re.compile(r"(?:,\s*)?\)\s*\}\}")


class SnippetError(ValueError):
    """A call that cannot be expanded. ``line``: where, from 1, in the text given to ``expand``."""

    def __init__(self, problem: str, line: int):
        super().__init__(problem)
        self.line = line


@dataclass(frozen=True)
class Snippet:
    """A snippet's SQL, or the file that holds it (read when a report calls it); ``where`` names it in errors."""

    where: str
    text: str | None = None
    path: Path | None = None

    def read(self) -> str:
        text = self.path.read_text(encoding="utf-8-sig") if self.path else self.text or ""
        return _without_semicolon(text.rstrip())


class Shared(dict[str, Snippet]):
    """What the reports of a folder share: its snippets, by name, ``sources``, the file of their sources, which may
    not be there, and the board's ``first_day``, ``time_zone`` and ``formats`` (``region``)."""

    def __init__(self, reports: Path):
        super().__init__({p.stem: Snippet(f"{FOLDER}/{p.name}", path=p) for p in sorted((reports / FOLDER).glob("*.sql"))})
        self.sources = reports / SOURCES
        board = region.load(reports)
        self.first_day, self.time_zone, self.formats = board.week, board.zone, board.formats
        self.most: int | None = None  # characters of snippets in one report, all its queries together (``Budget``); None: in each query
        self.read: dict[str, object] | None = None  # what it holds, once a report asked (``schema.shared_sources``)


def shared(reports: Path) -> Shared:
    """The snippets every report of the folder may call, by name, and where its shared sources are."""
    return Shared(reports)


@dataclass
class Budget:
    """What may still be inserted: one for each query, or one for a whole report."""

    text: int = MOST_TEXT
    calls: int = 0
    used: int = 0


def expand(sql: str, snippets: Mapping[str, Snippet], budget: Budget | None = None) -> str:
    """``sql`` with each call replaced; any other ``{{ ... }}`` stays. Raises ``SnippetError``."""
    return _expand(sql, snippets, None, set(), (), budget or Budget())


def scanned(text: str) -> str:
    """``text`` to look for comments and quotes in, each character at its place: a ``/*`` that no ``*/`` follows opens no comment, and
    does not look like one. A pattern would look for the end of each, up to the end of the text: 12 s for 30,000 of them."""
    end = text.rfind("*/") + 2 if "*/" in text else 0
    return text[:end] + text[end:].replace("/*", "/\0")


def _unquote(text: str) -> str:
    return text[1:-1].replace(text[0] * 2, text[0])


def _without_semicolon(text: str) -> str:
    """``text`` without its final ``;``, a comment after it kept."""
    code = _TOKEN.sub(lambda m: (" " if m["comment"] else "x") * len(m[0]), scanned(text))  # same length: same positions
    end = len(code.rstrip("; \t\r\n"))
    return text[:end] + "".join(c for c, seen in zip(text[end:], code[end:], strict=True) if seen != ";")


def _closed(text: str) -> str:
    """``text``, with a line break after a final ``--`` comment: it would swallow what follows the call."""
    open_comment = any(m.end() == len(text) and m[0].startswith("--") for m in _TOKEN.finditer(scanned(text)))
    return text + "\n" if open_comment else text


def _expand(text: str, snippets: Mapping[str, Snippet], args: Mapping[str, str] | None, used: set[str],
            stack: tuple[str, ...], spent: Budget) -> str:
    """``args``: the snippet's arguments, None in the report's own query; those read are added to ``used``. ``spent``: the calls and
    the characters so far, in the whole query."""
    out: list[str] = []
    pos, seen = 0, scanned(text)

    def value(name: str, at: int) -> str:
        if args is None or name not in args:
            raise SnippetError(f"argument {name!r} is not given", _line(text, at))
        used.add(name)
        return args[name]

    while m := _TOKEN.search(seen, pos):
        found = text[m.start():m.end()]
        out.append(text[pos:m.start()])
        pos = m.end()
        if m["call"]:
            name, given, pos = _call(text, m, value if args is not None else None)
            try:
                out.append(_insert(name, given, snippets, stack, spent))
            except SnippetError as e:
                raise SnippetError(str(e), _line(text, m.start())) from e
        elif args is not None and m["arg"]:
            out.append(_closed(value(m["arg"], m.start())))
        elif m["quoted"] and _CALL.search(found):  # MySQL's \' ends the text here, not there: never pass it on silently
            raise SnippetError("a snippet call inside quotes is not expanded (a quote escaped as \\' before it? "
                               "write it doubled, '')", _line(text, m.start()))
        elif args is not None and m["quoted"]:  # an argument inside quotes stays inside them
            quote, start = found[0], m.start()
            out.append(_ARG.sub(lambda a: value(a[1], start + a.start()).replace(quote, quote * 2), found))  # noqa: B023
        else:
            out.append(found)
    return "".join(out) + text[pos:]


def _line(text: str, at: int) -> int:
    return text.count("\n", 0, at) + 1


def _call(text: str, start: re.Match[str], value) -> tuple[str, dict[str, str], int]:
    """The call opening at ``start``: the snippet's name, its arguments, where the call ends. ``value`` reads an
    argument of the snippet the call is in, None in a report's query."""
    line = _line(text, start.start())
    name = _NAME.match(text, start.end())
    if not name:
        raise SnippetError("expected a quoted name: {{ snippet('name') }}", line)
    pos, given = name.end(), {}
    while m := _KEYWORD.match(text, pos):
        key, raw = m[1], m[2]
        if key in given:
            raise SnippetError(f"argument {key!r} is given twice", line)
        if raw[0] in "'\"":
            given[key] = _unquote(raw)
            if "{{" in given[key]:
                raise SnippetError(f"argument {key!r}: no {{{{ }}}} inside an argument"
                                   " (pass an argument on by its name: arg=arg)", line)
        elif raw[0] == "-" or raw[0].isdigit():
            given[key] = raw
        elif value is None:
            raise SnippetError(f"argument {key!r}: quote its value: {key}='{raw}'", line)
        else:
            given[key] = value(raw, m.start(2))
        pos = m.end()
    end = _END.match(text, pos)
    if not end:
        raise SnippetError(f"cannot read the call of {_unquote(name[1])!r}: expected "
                           "{{ snippet('name', arg='text', other=1) }}", line)
    return _unquote(name[1]), given, end.end()


def _insert(name: str, given: Mapping[str, str], snippets: Mapping[str, Snippet], stack: tuple[str, ...], spent: Budget) -> str:
    """The text of one call. Its errors' lines are replaced by the call's own (``_expand``)."""
    if name in stack:
        raise SnippetError(f"snippets call each other in a cycle: {' -> '.join((*stack[stack.index(name):], name))}", 1)
    if name not in snippets:
        raise SnippetError(f"no snippet {name!r} (known: {', '.join(sorted(snippets)) or 'none'})", 1)
    spent.calls += 1
    if spent.calls > MOST_CALLS or len(stack) >= _DEEP:
        raise SnippetError(f"too many snippet calls in one query (over {MOST_CALLS:,}, or {_DEEP} one inside another)", 1)
    snippet, used = snippets[name], set()
    try:
        body = snippet.read()
    except (OSError, UnicodeDecodeError) as e:
        raise SnippetError(f"{snippet.where} cannot be read: {e}", 1) from e
    try:
        text = _expand(body, snippets, given, used, (*stack, name), spent)
    except SnippetError as e:
        raise SnippetError(f"{snippet.where} line {e.line}: {e}", 1) from e
    spent.used += len(text)
    if spent.used > spent.text:
        raise SnippetError(f"the snippets make over {spent.text:,} characters of SQL", 1)
    if unknown := sorted(set(given) - used):
        raise SnippetError(f"snippet {name!r} has no argument {', '.join(map(repr, unknown))}", 1)
    return _closed(text)
