"""Whether a report's SQL is one query that stays inside the parentheses it is placed in, ``FROM (…) yb_base``.

``select 1) x; copy t to 'f'; select * from (select 1`` leaves them: the database then runs three statements, and what the second
one writes is not rolled back. ``problem`` says so without a database. It reads what each one takes for a string, a comment or a
quoted name, as a ``;`` or a parenthesis inside those is a character like another. Where two versions or settings of a database
read a text differently, it is read in both ways, and refused if either leaves the parentheses.

It does not say that the query only reads: a function called by a ``select`` can write. Pure, standard library only.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing_extensions import Self


class Problem(str):
    """Why a text is not one query. ``certain``: whatever the version and the settings of its database, it leaves the parentheses."""

    certain: bool

    def __new__(cls, text: str, certain: bool = False) -> Self:
        self = super().__new__(cls, text)
        self.certain = certain
        return self


_WORD = re.compile(r"\w+")
_TAG = re.compile(r"\$(?:[^\W\d]\w*)?\$")
# An end of line for some databases and not for others: a comment would end at another place.
_UNCLEAR_LINES = re.compile("\r(?!\n)|[\x00\x85\u2028\u2029]")


class _Open(Exception):
    """What is opened and not closed."""


@dataclass(frozen=True)
class _Reading:
    """How a database reads a text. ``quotes``: each opening character, its closing one, and whether a backslash escapes in it."""

    quotes: tuple[tuple[str, str, bool], ...] = (("'", "'", False), ('"', '"', False))
    line_comments: tuple[str, ...] = ("--",)
    spaced_dashes: bool = False  # `--` starts a comment only before a space (MySQL)
    nested: bool = False  # a comment in a comment
    dollars: str = ""  # "tag": $$…$$ and $tag$…$tag$; "plain": $$…$$ alone
    escapes: bool = False  # E'…', in which a backslash escapes
    q_quotes: bool = False  # Oracle's q'[…]'
    triple: bool = False  # '''…''' and """…"""
    raw: bool = False  # r'…', in which a backslash is a character like another
    code_comments: bool = False  # /*! … */, which MySQL runs


_BACKSLASH = (("'", "'", True), ('"', '"', True), ("`", "`", False))
_POSTGRES = _Reading(nested=True, dollars="tag", escapes=True)
_POSTGRES_OLD = replace(_POSTGRES, quotes=(("'", "'", True), ('"', '"', False)))  # standard_conforming_strings = off
_MARIADB = _Reading(_BACKSLASH, ("--", "#"), spaced_dashes=True, code_comments=True)
_PLAIN, _NAMES = ("'", "'", False), ('"', '"', False)
_BIGQUERY = _Reading((("'", "'", True), ('"', '"', True), ("`", "`", True)), ("--", "#"), triple=True)
_CLICKHOUSE = _Reading((("'", "'", True), ('"', '"', True), ("`", "`", True)), dollars="tag")
_DATABRICKS = _Reading(_BACKSLASH, nested=True)
_SNOWFLAKE = _Reading((("'", "'", True), ('"', '"', False)), ("--", "//"), dollars="plain")
READINGS: dict[str, tuple[_Reading, ...]] = {
    "duckdb": (_POSTGRES,), "postgresql": (_POSTGRES, _POSTGRES_OLD),
    # Not known for certain: whether a backslash escapes in Redshift's plain strings.
    "redshift": (_POSTGRES, _POSTGRES_OLD),
    "snowflake": (_SNOWFLAKE, replace(_SNOWFLAKE, nested=True)),
    "databricks": (_DATABRICKS, replace(_DATABRICKS, nested=False), replace(_DATABRICKS, raw=True), replace(_DATABRICKS, dollars="plain")),
    "bigquery": (_BIGQUERY,),
    "mssql": (_Reading((("'", "'", False), ('"', '"', False), ("[", "]", False)), nested=True),),
    "oracle": (_Reading(q_quotes=True),),
    # Its sql_mode: ANSI_QUOTES makes "…" a name, NO_BACKSLASH_ESCAPES a backslash a character like another.
    "mariadb": (_MARIADB, replace(_MARIADB, quotes=(_BACKSLASH[0], _NAMES, _BACKSLASH[2])),
                replace(_MARIADB, quotes=(_PLAIN, _NAMES, _BACKSLASH[2]))),
    "sqlite": (_Reading((("'", "'", False), ('"', '"', False), ("`", "`", False), ("[", "]", False))),),
    # `#` starts a comment before a space or a `!` only.
    "clickhousedb": (_CLICKHOUSE, replace(_CLICKHOUSE, line_comments=("--", "# ", "#!")), replace(_CLICKHOUSE, nested=True)),
    "trino": (_Reading(),),
}
READINGS["mysql"] = READINGS["mariadb"]
_Q_ENDS = {"[": "]", "(": ")", "{": "}", "<": ">"}


def problem(sql: str, dialect: str | None) -> Problem | None:
    """Why ``sql`` is not one query for the database ``dialect``, placed in parentheses; None: it is."""
    text = sql.strip().rstrip(";").rstrip()  # as ``query`` places it
    if dialect not in READINGS:
        return Problem("it cannot be told whether this is one query: its database is not known")
    if _UNCLEAR_LINES.search(text):
        return Problem("it cannot be told whether this is one query: it has an end of line that databases do not all read as one")
    found = [_problem(text, reading) for reading in READINGS[dialect]]
    if not any(found):
        return None
    if found[0] is None or not all(found):
        return Problem("it cannot be told whether this is one query: its quotes, comments or `$` are read in several ways, by the settings or "
                       "the version of the database. A quote in a text is written twice (`''`), not after a backslash, and "
                       "a text does not end with a single backslash")
    return Problem(found[0], all(p is not None and p.certain for p in found))


def _problem(text: str, reading: _Reading) -> Problem | None:
    depth, ended = 0, False
    try:
        for char in _code(text, reading):
            if ended and not char.isspace() and char != ";":
                return Problem("this is more than one statement: a report is one query, without a `;` in it", True)
            ended = ended or char == ";"
            depth += (char == "(") - (char == ")")
            if depth < 0:
                return Problem("a parenthesis is closed that is not opened: a report is one query, which is placed in parentheses", True)
    except _Open as e:
        return Problem(f"{e} is not closed")
    if ended:
        return Problem("a `;` has only a comment after it: take the `;` out")
    return Problem("a parenthesis is not closed") if depth else None


def _code(text: str, reading: _Reading) -> Iterator[str]:
    """The characters of ``text`` outside its strings, its quoted names and its comments; one letter for each word, string or name."""
    quotes = {start: (end, escaped) for start, end, escaped in reading.quotes}
    at, word = 0, ""  # ``word``: the one just before, with nothing between
    while at < len(text):
        char = text[at]
        if m := _WORD.match(text, at):
            at, word = m.end(), m[0]
            yield "a"
            continue
        before, word = word, ""
        if text.startswith("/*", at):
            if reading.code_comments and re.match(r"/\*M?!", text[at:at + 4]):
                raise _Open("a comment that the database runs (`/*!`), which")
            at = _comment_end(text, at, reading.nested)
        elif start := next((c for c in reading.line_comments if text.startswith(c, at)), None):
            if start == "--" and reading.spaced_dashes and text[at + 2:at + 3].strip():
                at += 1  # two minus signs
                yield char
                continue
            end = text.find("\n", at)
            at = len(text) if end < 0 else end
        elif char == "$" and reading.dollars and (m := _TAG.match(text, at)) and (reading.dollars == "tag" or m[0] == "$$"):
            if before or text[at - 1:at] == "$":  # a name with a $ in it, or a parameter: versions differ
                raise _Open("a `$` next to a name, which can start a string,")
            end = text.find(m[0], m.end())
            if end < 0:
                raise _Open(f"a string that starts with {m[0]}")
            at = end + len(m[0])
            yield "a"
        elif char in quotes:
            at = _quoted_end(text, at, *quotes[char], before.lower(), reading)
            yield "a"
        else:
            yield char
            at += 1


def _comment_end(text: str, at: int, nested: bool) -> int:
    depth, at = 1, at + 2
    while depth:
        end = text.find("*/", at)
        if end < 0:
            raise _Open("a comment")
        inside = text.find("/*", at, end) if nested else -1
        depth, at = (depth + 1, inside + 2) if inside >= 0 else (depth - 1, end + 2)
    return at


def _quoted_end(text: str, at: int, end: str, escaped: bool, before: str, reading: _Reading) -> int:
    """Where the string or the name that starts at ``at`` ends. ``before``: the word it follows, as ``e`` in ``e'…'``."""
    start, close = at, end
    if end == "'":
        if reading.q_quotes and before in ("q", "nq"):
            closing = _Q_ENDS.get(text[at + 1:at + 2], text[at + 1:at + 2]) + "'"
            stop = text.find(closing, at + 2) if len(closing) == 2 else -1
            if stop < 0:
                raise _Open("a string")
            return stop + 2
        escaped = escaped or reading.escapes and before == "e"
    if reading.raw and before == "r":
        escaped = False  # BigQuery's differ: there, a backslash still keeps the quote after it from being the end
    if reading.triple and text.startswith(end * 3, at):
        close = end * 3
    at += len(close)
    while at < len(text):
        if escaped and text[at] == "\\":
            at += 2
        elif text.startswith(close, at):
            if len(close) == 1 and text.startswith(close * 2, at) and not (reading.triple and end != "`"):
                at += 2  # doubled: the character itself
                continue
            return at + len(close)
        else:
            at += 1
    raise _Open("a quoted name" if text[start] in "`[" else "a text in quotes")
