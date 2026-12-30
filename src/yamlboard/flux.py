"""InfluxDB 2's side of ``rest.py``: a Flux query's parameters as literals, and its answer, annotated CSV, as records.

A value never goes in the query's text. InfluxDB 2 takes, next to the query, an ``extern``: a piece of Flux already
parsed, where ``option params = {...}`` is written here as a tree. A text is a text node, whatever it holds. (InfluxDB
Cloud has a ``params`` key too; InfluxDB OSS ignores it, and it takes neither a list, a boolean nor a time.)

Imports nothing of yamlboard, as ``rest``.
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Iterator, Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# `params["x"]` and `params.x`, then what is not code: a text, a comment, a regular expression.
# A text's `${...}` is code, which may hold a text of its own: `"${params["x"]}"`.
_TOKEN = re.compile(r"""(?<![\w.])params\s*(?:\[\s*"([^"\\]*)"\s*\]|\.\s*([A-Za-z_]\w*)|(=)(?![=~]))"""
                    r"""|("(?:[^"\\$]|\\.|\$\{[^}]*\}|\$(?!\{))*")|//[^\n]*|[=!]~\s*/(?:[^/\\\n]|\\.)+/""", re.DOTALL)
_INSIDE = re.compile(r"\\.|\$\{([^}]*)", re.DOTALL)  # an escaped character, or a text's code
# What InfluxDB can keep, nanoseconds since 1970 in 64 bits, to the second: past it, a time may turn into another one.
_FIRST, _LAST = datetime(1677, 9, 21, 0, 12, 44), datetime(2262, 4, 11, 23, 47, 16)
_NO_TIME = f"a time InfluxDB cannot keep: it goes from {_FIRST:%Y-%m-%d} to {_LAST:%Y-%m-%d}"
# A cell may be a long text; the module's own limit is 131,072 characters. The answer's size has its limit in ``rest``.
csv.field_size_limit(max(csv.field_size_limit(), 2**31 - 1))


class FluxError(ValueError):
    """What is wrong, without a value of the answer or of a parameter."""


class ServerError(FluxError):
    """An error InfluxDB reports inside its answer; ``said`` is its text."""

    def __init__(self, said: str):
        super().__init__("InfluxDB reports an error")
        self.said = said


class InstantText(str):
    """A text the API says is an instant: a timestamp unless ``fields`` has it another type."""

    __slots__ = ()


def parameters(query: str) -> set[str]:
    """The names a query reads in ``params``, those in a text's ``${...}`` included."""
    out = set()
    for m in _TOKEN.finditer(query):
        if m.group(3):
            raise FluxError("`params` is the values' name: call yours another")
        if m.group(4):
            for code in _INSIDE.findall(m.group(4)):
                out |= parameters(code)
        elif name := m.group(1) or m.group(2):
            out.add(name)
    return out


def _time(utc: datetime) -> dict[str, Any]:
    if not _FIRST <= utc <= _LAST:
        raise FluxError(_NO_TIME)
    return {"type": "DateTimeLiteral", "value": utc.isoformat() + "Z"}


def literal(value: Any) -> dict[str, Any]:
    """A value as a node of Flux's syntax tree. Only these types: anything else is refused, never written as a text."""
    if isinstance(value, bool):
        return {"type": "BooleanLiteral", "value": value}
    if isinstance(value, int):
        if not -2**63 <= value < 2**63:
            raise FluxError("a whole number over 64 bits")
        return {"type": "IntegerLiteral", "value": str(value)}
    if isinstance(value, float | Decimal):
        if not math.isfinite(number := float(value)):
            raise FluxError("not a finite number")
        return {"type": "FloatLiteral", "value": number}
    if isinstance(value, str):
        return {"type": "StringLiteral", "value": str(value)}
    if isinstance(value, datetime):  # naive is UTC, as everywhere
        try:
            utc = value if value.tzinfo is None else value.astimezone(timezone.utc).replace(tzinfo=None)
        except OverflowError:
            raise FluxError(_NO_TIME) from None
        return _time(utc)
    if isinstance(value, date):  # Flux has no day: its first instant
        return _time(datetime(value.year, value.month, value.day))
    if isinstance(value, list):
        return {"type": "ArrayExpression", "elements": [literal(v) for v in value]}
    raise FluxError(f"a {type(value).__name__} cannot be sent")


def extern(params: Mapping[str, Any]) -> dict[str, Any]:
    """``option params = {...}`` as a parsed Flux file, the form `/api/v2/query` takes in ``extern``."""
    fields = []
    for name, value in params.items():
        if not NAME.fullmatch(name):
            raise FluxError(f"params: {name!r} is not a name")
        try:
            fields.append({"type": "Property", "key": {"type": "Identifier", "name": name}, "value": literal(value)})
        except FluxError as e:
            raise FluxError(f"params: {name!r}: {e}") from None
    return {"type": "File", "package": None, "imports": [], "body": [{
        "type": "OptionStatement", "assignment": {
            "type": "VariableAssignment", "id": {"type": "Identifier", "name": "params"},
            "init": {"type": "ObjectExpression", "properties": fields}}}]}


def _number(text: str) -> Decimal:
    number = Decimal(text)
    if not number.is_finite():
        raise FluxError("the answer holds NaN or an infinite number, which is not a value: filter it out in the query")
    return number


_READ = {"long": int, "unsignedLong": int, "double": _number,
         "boolean": {"true": True, "false": False}.__getitem__}


def _text(text: str) -> str:
    return text.replace("\r\n", "\n")  # InfluxDB writes a line feed inside a text as it ends a row


def _reader(kind: str) -> Any:
    """What reads a column's texts, from its ``#datatype``; a duration, a binary or an unknown type stays a text."""
    return InstantText if kind.startswith("dateTime") else _READ.get(kind, _text)


def records(text: str, max_rows: int) -> Iterator[dict[str, Any]]:
    """The rows of every table of an annotated CSV answer, one after the other, each with the columns of its table. An
    empty cell is its column's default, or no value. InfluxDB's own error, wherever it is, is raised."""
    if not text.strip():
        return
    if not text.endswith("\n"):
        raise FluxError("the answer is cut before the end of a line")
    notes: dict[str, list[str]] = {}
    columns: list[tuple[str, Any, Any]] | None = None
    failed = False
    rows = 0
    try:
        for cells in csv.reader(io.StringIO(text, newline=""), strict=True):
            if not cells:  # the end of a table: the next one has its own annotations and names
                if failed:
                    raise ServerError("")
                notes, columns = {}, None
            elif cells[0].startswith("#") and columns is None:
                notes[cells[0]] = cells[1:]
            elif columns is None and not failed:
                names = cells if cells[0] else cells[1:]
                if failed := names == ["error", "reference"]:
                    skip = len(cells) - 2
                    continue
                columns = _columns(names if not cells[0] else [], notes)
            elif failed:
                raise ServerError(cells[skip] if len(cells) > skip else "")
            else:
                if len(cells) != len(columns) + 1:
                    raise FluxError("a row of the answer has not its table's number of columns")
                rows += 1
                if rows > max_rows:
                    return
                yield {name: default if cell == "" else read(cell)
                       for cell, (name, read, default) in zip(cells[1:], columns, strict=False)}
    except csv.Error as e:
        raise FluxError(f"the answer is not valid CSV ({e})") from None
    except FluxError:
        raise
    except (ValueError, KeyError, ArithmeticError):
        raise FluxError("a value of the answer is not of its column's type") from None
    if failed:
        raise ServerError("")


def _columns(names: list[str], notes: dict[str, list[str]]) -> list[tuple[str, Any, Any]]:
    kinds = notes.get("#datatype", [])
    if not names or len(kinds) != len(names):
        raise FluxError("the answer is not annotated CSV")
    if len(set(names)) < len(names):
        raise FluxError("a table of the answer has two columns of the same name")
    defaults = notes.get("#default") or [""] * len(names)
    if len(defaults) != len(names):
        raise FluxError("the answer is not annotated CSV")
    out = []
    for name, kind, default in zip(names, kinds, defaults, strict=False):
        read = _reader(kind)
        out.append((name, read, None if default == "" else read(default)))
    return out
