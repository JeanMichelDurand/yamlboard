"""YAML read from a file that people write, and what may be said of one that is wrong: the reason and the line.

PyYAML's own errors show the line they stopped at, and quote a character, an alias or a tag of it. That line can hold a
password, and the error goes to a CI's log, to the board's page and to its log. What ``load`` raises holds only texts of this
module: nothing is copied from the file, and no other exception is chained to it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

import yaml

# How PyYAML's reasons start, up to where one could quote the file, and what is said. Any other: ``_OTHER``.
_REASONS = {
    **{text: text for text in (
        "mapping values are not allowed here", "mapping keys are not allowed here", "sequence entries are not allowed here",
        "could not find expected ':'", "found unexpected end of stream", "found unexpected document separator",
        "found unhashable key", "expected <block end>", "expected ',' or ']'",
        "expected ',' or '}'", "expected the node content")},
    "but found another document": "expected a single document: remove the second ---",
    "expected '<document start>'": "found a text after the end of what the file holds: quote the whole text",
    "found undefined alias": "found an alias (*name) that nothing defines: quote a text that starts with *",
    "found duplicate anchor": "found an anchor (&name) twice: quote a text that starts with &",
    "expected alphabetic or numeric character": "a name is missing after * or &: quote a text that starts with one",
    "could not determine a constructor for the tag": "found a tag (!name) that means nothing here: quote a text that starts with !",
    "found undefined tag handle": "found a tag (!name) that means nothing here: quote a text that starts with !",
    "found character '\\t'": "found a tab: indent with spaces",
    "found character": "found a character that cannot start a text: quote the text",
    "found unknown escape character": "found an unknown escape in a text in double quotes: write \\\\ for a backslash, or use single quotes",
    "expected chomping or indentation indicators": "after | or >, only an indentation or a - or + is expected: quote a text that starts with one",
}
_OTHER = "it cannot be read"
_VALUE = "a value does not fit its type, such as a day that does not exist"


class BadYaml(yaml.YAMLError):
    """A text that is not YAML. ``line``: where, from 1, when it is known."""

    def __init__(self, reason: str, line: int | None = None, start: int | None = None):
        where = f", line {line}" if line else ""
        super().__init__(reason + where + (f" (in what starts at line {start})" if start and start != line else ""))
        self.reason, self.line = reason, line


def load(text: str) -> Any:
    """What the YAML ``text`` holds. ``BadYaml``, whatever is wrong with it."""
    try:
        return yaml.safe_load(text)
    except yaml.MarkedYAMLError as e:
        problem = e.problem or ""
        reason = next((said for start, said in _REASONS.items() if problem.startswith(start)), _OTHER)
        at, start = e.problem_mark or e.context_mark, e.context_mark
        bad = BadYaml(reason, at.line + 1 if at else None, start.line + 1 if start else None)
    except yaml.reader.ReaderError as e:
        bad = BadYaml("found a character that YAML does not allow", text.count("\n", 0, e.position) + 1)
    except RecursionError:
        bad = BadYaml("too many levels")
    except (yaml.YAMLError, ValueError, TypeError, LookupError, AttributeError, ArithmeticError):  # `!!int abc`, `2026-02-30`
        bad = BadYaml(_VALUE)
    raise bad  # out of the except: it keeps no __context__, whose text would quote the file


def unread(e: OSError | UnicodeDecodeError) -> str:
    """Why a file cannot be read; not the bytes, which Python quotes."""
    return "not UTF-8 text" if isinstance(e, UnicodeDecodeError) else str(e)


def key(name: Any) -> str:
    """A key as an error may show it: what comes before a colon or an equals sign. In ``{type: slack, webhook:https://...}`` YAML takes the last one whole,
    address included, for a key."""
    text = str(name)
    word = re.split("[:=]", text, maxsplit=1)[0]
    return text if word == text else f"{word}… (a space is missing after a colon?)"


def where(loc: Iterable[Any]) -> str:
    """The place of a pydantic error, its keys as ``key`` shows them."""
    return ".".join(map(key, loc))


def refused(e: Any) -> str:
    """The reasons of a pydantic ``ValidationError``, each with its key: its own text quotes the values."""
    return "; ".join(": ".join(x for x in (where(err["loc"]), err["msg"].removeprefix("Value error, ")) if x)
                     for err in e.errors(include_input=False, include_url=False))
