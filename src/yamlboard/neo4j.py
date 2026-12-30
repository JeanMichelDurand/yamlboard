"""Neo4j as an API source: what a ``cypher`` request sends to its Query API, and its answer as rows (``rest`` calls it).

The Query API (Neo4j 5.19 and later, and Aura) takes one statement and answers with its whole result. Its typed JSON is
used both ways: a parameter goes as the Cypher type it is (a date compared with a text is null in Cypher: no row, and no
word of it), and in the answer a date is told from a text and an integer keeps its digits. ``accessMode: READ`` is always
sent: the server then refuses what writes. Looked at on Neo4j 5.26 and 2026.11, 2026-12-30.

Imports nothing of yamlboard. Its errors are ``ValueError``, and quote nothing of the answer.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

NAME = "Neo4j"
PARAMS = "parameters"  # where the body holds the values
MEDIA = "application/vnd.neo4j.query"  # the typed JSON
DATABASE = "neo4j"  # the name a server gives its first database
_NOT_CODE = re.compile(r"""(?P<text>'(?:[^'\\]|\\.)*' | "(?:[^"\\]|\\.)*") | `(?P<name>(?:[^`]|``)*)` | //[^\n\r]* | /\*.*?\*/""",
                       re.DOTALL | re.VERBOSE)
_PARAMETER = re.compile(r"\$\s*([^\W\d]\w*)")
# What has the server fetch an address or read a file, and what takes a query as a text: read access lets both through.
# `right` when the address, or the query, is one text of the query (a number between quotes: ``_code``).
_LOAD_CSV = re.compile(r"\bLOAD\s+CSV\b(?P<right>(?:\s+WITH\s+HEADERS)?\s+FROM\s*(?:'\d+'|\(\s*'\d+'\s*\))\s*AS\b)?", re.IGNORECASE)
# apoc.load.jdbc takes the SQL second: it is no value either.
_APOC = re.compile(r"""\bapoc\s*\.\s*(?P<which>load|cypher)\b (?:\s*\.\s*(?P<sql>jdbc)?\w*)*
                       (?P<right>\s*\(\s*'\d+'\s* (?(sql),\s*'\d+'\s*) [,)])?""", re.IGNORECASE | re.VERBOSE)
_LONGITUDE_LATITUDE = (4326, 4979)  # WGS 84, without and with a height
_POINT = re.compile(r"SRID=([0-9]+);\s*POINT(?: Z)?\s*\(([^()]*)\)")
_MOMENT = re.compile(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d)(:\d\d)?(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d(?::\d\d)?)?", re.ASCII)
_INTEGERS = range(-(2**63), 2**63)


def path(database: str | None) -> str:
    return f"/db/{database or DATABASE}/query/v2"


def parameters(cypher: str) -> set[str]:
    """The names of the parameters the statement uses, ``$name``: not those in its texts, quoted names and comments.
    ``ValueError`` when it has one and a value could choose the address of a ``LOAD CSV`` or an ``apoc.load``, or the query of
    an ``apoc.cypher``: a value reaches them through a variable or a function too, so each must be one text of the query."""
    _check_fetches(cypher)
    return set(_PARAMETER.findall(_code(cypher)[0]))


def _spelt(cypher: str, before: str) -> str:
    return re.sub(before + r"\\u+([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), cypher)


def _code(cypher: str) -> tuple[str, list[str]]:
    """The statement without its comments, its quoted names bare, and in place of each text its number in the list."""
    texts: list[str] = []

    def plain(m: re.Match[str]) -> str:  # `\\u` stays: a text that is run as a query is read again
        return " " if m[1] in "ntrbf" else m[0] if m[1] == "u" else m[1]

    def bare(m: re.Match[str]) -> str:
        if m["text"] is not None:
            texts.append(re.sub(r"\\(.)", plain, m["text"][1:-1], flags=re.DOTALL))
            return f"'{len(texts) - 1}'"
        if m["name"] is not None:
            return m["name"] if re.fullmatch(r"\w+", m["name"]) else "_"
        return " "

    return _NOT_CODE.sub(bare, cypher), texts


def _check_fetches(cypher: str, values: bool = False) -> None:
    """``values``: the statement is given some, even if it does not name them."""
    # 5.26 and 2026.11 read `\u0061poc` as `apoc`, and `\u0027` as the end of a text. As written too, for a version that does not.
    for said in {cypher, _spelt(cypher, r""), _spelt(cypher, r"(?<!\\)")}:
        code, texts = _code(said)
        if not values and "$" not in code:
            continue
        if any(m["right"] is None for m in _LOAD_CSV.finditer(code)):
            raise ValueError(_ADDRESS)
        for m in _APOC.finditer(code):
            if m["right"] is None:
                raise ValueError(_ADDRESS if m["which"].lower() == "load" else
                                 "cypher: write the query given to apoc.cypher as one text, since this one has parameters: a value "
                                 "must not be read as Cypher")
        if re.search(r"\bapoc\b", code, re.IGNORECASE):  # it can run a text as a query, with the values: apoc.cypher.run, apoc.when
            for text in texts:
                _check_fetches(text, True)


_ADDRESS = ("cypher: write the address of LOAD CSV or apoc.load as one text, since the query has parameters: a value must not choose "
            "what the server fetches")


# --- what is sent -----------------------------------------------------------------------------------------------


def body(cypher: str, params: Mapping[str, Any], seconds: float) -> dict[str, Any]:
    """The request's JSON. ``params`` are Python values. ``maxExecutionTime`` has the server stop by itself: it goes on
    with the statement of a client that left. 5.26 takes the key and does nothing of it."""
    return {"statement": cypher, PARAMS: {name: _sent(name, value) for name, value in params.items()},
            "accessMode": "READ", "maxExecutionTime": math.ceil(seconds)}


def _sent(name: str, value: Any) -> dict[str, Any]:
    """A value as the Cypher type it is."""
    def typed(kind: str, value: Any) -> dict[str, Any]:
        return {"$type": kind, "_value": value}

    if value is None:
        return typed("Null", None)
    if isinstance(value, Mapping):
        return typed("Map", {k: _sent(name, v) for k, v in value.items()})
    if isinstance(value, list | tuple):
        return typed("List", [_sent(name, v) for v in value])
    if isinstance(value, bool):
        return typed("Boolean", value)
    if isinstance(value, int):
        if value not in _INTEGERS:
            raise ValueError(f"params: {name!r} is past the 64 bits of a Cypher integer")
        return typed("Integer", str(value))
    if isinstance(value, float | Decimal):
        return typed("Float", repr(float(value)))
    if isinstance(value, datetime):  # naive is UTC, as everywhere (times.py)
        utc = value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
        return typed("OffsetDateTime", utc.isoformat() + "Z")
    if isinstance(value, date):
        return typed("Date", value.isoformat())
    return typed("String", str(value))


# --- what comes back --------------------------------------------------------------------------------------------


class Moment(str):
    """A date or a date and time of the answer: its ISO text, and ``value``."""

    __slots__ = ("day",)
    day: bool  # a date, without a time

    @classmethod
    def of(cls, text: str, day: bool) -> Moment:
        out = cls(text.partition("[")[0])  # `...+01:00[Europe/Paris]`: the offset says it all
        out.day = day
        return out

    def instant(self) -> datetime:
        """In UTC, naive; a local date and time is taken as UTC. ValueError outside the years 1 to 9999."""
        if self.day:
            return datetime.fromisoformat(f"{self}T00:00:00")
        if not (m := _MOMENT.fullmatch(self)):
            raise ValueError
        day, minutes, seconds, fraction, zone = m.groups()
        zone = "+00:00" if zone in (None, "Z") else zone
        at = datetime.fromisoformat(f"{day}T{minutes}{seconds or ':00'}.{(fraction or '0')[:6]:0<6}{zone}")
        try:
            return at.astimezone(timezone.utc).replace(tzinfo=None)
        except OverflowError:
            raise ValueError from None

    @property
    def value(self) -> date:
        at = self.instant()
        return at.date() if self.day else at


def rows(content: Any) -> list[dict[str, Any]]:
    """The answer's rows by column. A node is ``{id, labels, properties}``, a relationship ``{id, type, start, end,
    properties}``, a path ``{length, nodes, relationships}``, a point ``{srid, longitude, latitude}`` or ``{srid, x, y}``."""
    if isinstance(content, dict) and "queryPlan" in content:
        raise ValueError("EXPLAIN gives a plan and no row: take it out of the query")
    data = content.get("data") if isinstance(content, dict) else None
    names, values = (data.get("fields"), data.get("values")) if isinstance(data, dict) else (None, None)
    if not isinstance(names, list) or not isinstance(values, list):
        raise ValueError("the answer is not that of Neo4j's Query API: no `data` with `fields` and `values`")  # noqa: TRY004
    if not names:
        raise ValueError("the query has no column: end it with RETURN")
    out = []
    for i, row in enumerate(values):
        if not isinstance(row, list) or len(row) != len(names):
            raise ValueError(f"row {i + 1} of the answer does not have a value for each column")
        values[i] = None  # its typed form takes several times the memory of its values
        try:
            out.append({name: _value(v) for name, v in zip(names, row, strict=True)})
        except _Unreadable as e:
            raise ValueError(f"row {i + 1}: {e}") from None
        except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation):
            raise ValueError(f"row {i + 1} of the answer is not in the typed form of Neo4j's Query API") from None
    return out


def warnings(content: Any) -> Iterator[str]:
    """What the server says of a statement it ran all the same: a label, a type or a property that does not exist."""
    said = content.get("notifications") if isinstance(content, dict) else None
    for one in said if isinstance(said, list) else ():
        if isinstance(one, dict) and one.get("severity") == "WARNING" and isinstance(one.get("description"), str):
            yield one["description"]


class _Unreadable(ValueError):
    """A value no column can hold: the message says what to return in its place."""


def _value(given: dict[str, Any]) -> Any:
    kind, value = given["$type"], given["_value"]
    if kind in ("String", "Boolean", "Null"):
        return value
    if kind == "Integer":
        return int(value)
    if kind == "Float":
        number = Decimal(value)
        if not number.is_finite():
            raise _Unreadable("a number is NaN or Infinity, which is not a value")
        return number
    if kind == "Date":
        return Moment.of(value, True)
    if kind in ("OffsetDateTime", "ZonedDateTime", "LocalDateTime"):
        return Moment.of(value, False)
    if kind in ("Time", "LocalTime", "Duration", "Base64"):  # months have no fixed length: a duration stays a text
        return str(value)
    if kind == "List":
        return [_value(v) for v in value]
    if kind == "Map":
        return _map(value)
    if kind == "Node":
        return {"id": value["_element_id"], "labels": value["_labels"], "properties": _map(value["_properties"])}
    if kind == "Relationship":
        return {"id": value["_element_id"], "type": value["_type"], "start": value["_start_node_element_id"],
                "end": value["_end_node_element_id"], "properties": _map(value["_properties"])}
    if kind == "Path":  # a node, a relationship, a node...
        steps = [_value(v) for v in value]
        return {"length": len(steps) // 2, "nodes": steps[::2], "relationships": steps[1::2]}
    if kind == "Point":
        return _point(value)
    raise _Unreadable("a value is of a type yamlboard does not read: return its properties, or a text")


def _map(given: dict[str, Any]) -> dict[str, Any]:
    return {k: _value(v) for k, v in given.items()}


def _point(text: str) -> dict[str, Any]:
    m = _POINT.fullmatch(text)
    srid, places = int(m[1]), [Decimal(p) for p in m[2].split()]  # type: ignore[index]
    if not all(p.is_finite() for p in places):
        raise _Unreadable("a point's coordinate is NaN or Infinity, which is not a value")
    names = ("longitude", "latitude", "height") if srid in _LONGITUDE_LATITUDE else ("x", "y", "z")
    return {"srid": srid, **dict(zip(names, places))}  # noqa: B905 — two coordinates or three
