"""What is wrong in a file, as a sentence that knows its place: the key it is about, and what that key takes.

A ``Said`` is a text like any other for whoever shows it. ``answers`` reads the rest for ``--format json``: the path of the
key, from the top of the file, what is ``allowed`` there, and the mistakes one text joins (``parts``).

Imports nothing heavy: the schema imports it, and yamlboard lite with it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from typing_extensions import Self


class Said(str):
    """``path``: the keys and the list positions that lead to what is wrong. ``line``: its line, where it is known already.
    ``bare``: the sentence for an answer that says the file and the report apart, and that quotes no data."""

    path: tuple[Any, ...]
    allowed: tuple[str, ...] | None
    line: int | None
    parts: tuple[Said, ...]
    bare: str

    def __new__(cls, text: str, path: Iterable[Any] = (), allowed: Iterable[Any] | None = None, line: int | None = None,
                parts: Sequence[str] = (), bare: str | None = None) -> Self:
        self = super().__new__(cls, text)
        self.path, self.line = tuple(path), line
        self.allowed = None if allowed is None else tuple(map(str, allowed))
        self.parts = tuple(p if isinstance(p, Said) else Said(p) for p in parts)
        self.bare = str(text) if bare is None else bare
        return self

    def __reduce__(self) -> tuple[Any, ...]:
        return type(self), (str(self), self.path, self.allowed, self.line, self.parts, self.bare)


def under(prefix: str, said: str, *path: Any) -> Said:
    """``said`` after ``prefix``, its path below ``path``."""
    if not isinstance(said, Said):
        return Said(prefix + said, path, bare=said)
    return Said(prefix + said, (*path, *said.path), said.allowed, said.line, [under("", p, *path) for p in said.parts], said.bare)


def joined(problems: Sequence[str], prefix: str = "") -> Said:
    """The problems as one text."""
    return Said(prefix + "; ".join(problems), parts=problems)


def found_in(e: BaseException) -> Said | None:
    """The ``Said`` that ``e`` was raised with."""
    return e.args[0] if e.args and isinstance(e.args[0], Said) else None


def of(e: BaseException) -> Said:
    """What ``e`` says, with the places it knows: the line of a text that is not YAML, the keys that pydantic refused."""
    from pydantic import ValidationError

    from yamlboard.yaml_text import BadYaml

    if (said := found_in(e)) is not None:
        return said
    bad = e if isinstance(e, BadYaml) else e.__cause__
    if isinstance(bad, BadYaml):
        return Said(str(e), line=bad.line, bare=f"invalid YAML: {bad.reason}")
    if isinstance(bad, ValidationError):
        return Said(str(e), parts=refused(bad))
    return Said(str(e))


def reasons(e: Any) -> Said:
    """What a pydantic ``ValidationError`` says without the values, each reason with its key: to be raised in its place."""
    from yamlboard import yaml_text

    return Said(yaml_text.refused(e), parts=refused(e))


def refused(e: Any) -> list[Said]:
    """Each mistake of a pydantic ``ValidationError``."""
    out = []
    for err in e.errors(include_input=False, include_url=False):
        own = found_in(cause) if (cause := err.get("ctx", {}).get("error")) is not None else None
        for part in (own.parts or (own,)) if own is not None else (None,):
            if part is not None:
                out.append(under("", part, *err["loc"]))
                continue
            allowed = None
            if err["type"] in ("enum", "literal_error"):
                allowed = re.findall(r"'([^']*)'", str(err["ctx"].get("expected", "")))
            elif err["type"].startswith("bool"):
                allowed = ("true", "false")
            out.append(Said(err["msg"].removeprefix("Value error, "), err["loc"], allowed))
    return out


def hushed(text: str, keep: Iterable[str] = (), quotes: str = "'\"") -> str:
    """``text`` without what it quotes, which can be a value, but for the words of ``keep``. A quote whose other end is not
    clear takes the text around it along: that may be the rest of a value."""
    known, out, at = set(keep), [], 0
    for m in re.finditer(rf"(?<!\w)([{quotes}]).*?\1(?!\w)", text, re.DOTALL):
        between = text[at:m.start()]
        out.append("…" if out and re.search(rf"[\w.][{quotes}](?!\w)", between) else between)
        out.append(m[0] if m[0][1:-1] in known else f"{m[1]}…{m[1]}")
        at = m.end()
    rest = text[at:]
    if out and re.search(rf"[{quotes}](?!\w)", rest):
        rest = "…"
    elif opened := re.search(rf"(?<!\w)[{quotes}](?=\w)", rest):
        rest = rest[:opened.start()] + "…"
    return "".join(out) + rest
