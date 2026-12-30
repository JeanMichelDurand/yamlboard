"""ArangoDB as an API source: what an ``aql`` request sends to its HTTP API, and how its answers read (``rest`` calls it).

AQL can write, and the cursor API has no read mode. So the query runs in a stream transaction that declares no collection
to write to, and lets it read any: the server then refuses what writes. ``rest`` begins the transaction, asks, reads the
batches, and always aborts it. The query is not streamed: the first answer comes once the server has the whole result, with
the number of its rows, which the batches must add up to. Looked at on ArangoDB 3.11 and 3.12, 2026-12-30.

Imports nothing of yamlboard. Its errors are ``ValueError``, and quote nothing of the answer.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any, NamedTuple

NAME = "ArangoDB"
PARAMS = "bindVars"  # where the body holds the values
DATABASE = "_system"
BATCH = 10_000  # rows an answer holds at most: each batch is a request
READ_ONLY = {"collections": {"read": []}, "allowImplicit": True}  # implicit is for reading alone
IN_TRANSACTION = "x-arango-trx-id"
_TOKEN = re.compile(r"""(?P<space>\s+ | //[^\n\r]* | /\*.*?\*/) | (?P<text>'(?:[^'\\]|\\.)*' | "(?:[^"\\]|\\.)*")
                        | (?P<quoted>`(?:[^`\\]|\\.)*` | ´(?:[^´\\]|\\.)*´) | (?P<value>@@?\w+)
                        | (?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?) | (?P<word>\w+) | (?P<sign>\.\.|.)""", re.DOTALL | re.VERBOSE | re.ASCII)
_DIRECTIONS = {"OUTBOUND", "INBOUND", "ANY"}
_BETWEEN = {"SHORTEST_PATH", "K_SHORTEST_PATHS", "ALL_SHORTEST_PATHS", "K_PATHS", "TO"}  # inside the start of a traversal
_KEYWORDS = _DIRECTIONS | _BETWEEN | {
    "AGGREGATE", "ALL", "AND", "ASC", "COLLECT", "DESC", "DISTINCT", "FILTER", "FOR", "GRAPH", "IN", "INSERT", "INTO", "KEEP", "LET",
    "LIKE", "LIMIT", "NONE", "NOT", "OPTIONS", "OR", "PRUNE", "REMOVE", "REPLACE", "RETURN", "SEARCH", "SORT", "UPDATE", "UPSERT",
    "WINDOW", "WITH"}
_INTEGERS = range(-(2**63), 2**63)  # past them the server reads a JSON number as a float, and rounds it (3.11, 3.12)
_ID = re.compile(r"[0-9]{1,30}")


def path(database: str | None) -> str:
    return f"/_db/{database or DATABASE}/_api/cursor"


def transaction(database: str | None, which: str = "begin") -> str:
    return f"/_db/{database or DATABASE}/_api/transaction/{which}"


def parameters(aql: str) -> set[str]:
    """The names of the parameters the query uses, ``@name``: not those in its texts, quoted names and comments.
    ``ValueError`` for one in the place of a collection or a graph: ``@@name``, ``GRAPH @name``, ``OUTBOUND start @name``."""
    found: set[str] = set()
    # Where the token is: "start", the start of a traversal; "edge", where one of its collections is due; "edges", after one.
    where, ended, graph = "", False, False  # `ended`: the token before ends a value, so another one now is a collection
    outer: list[str] = []
    before = ""  # the token before, comments left out: after a `.`, a keyword is an attribute
    for m in _TOKEN.finditer(aql):
        kind, token = m.lastgroup, m[0]
        if kind == "space":
            continue
        word = token.upper() if kind == "word" and before != "." else ""
        before = token
        if kind == "value":
            if token.startswith("@@") or graph or where == "edge" or (where == "start" and ended):
                raise ValueError(f"aql: write the name of the collection or of the graph in the query, not {token}: a value must not "
                                 "choose what is read")
            found.add(token[1:])
        graph = word == "GRAPH"
        if word in _DIRECTIONS:
            where, ended = "start" if not where or (where == "start" and not ended) else "edge", False
        elif word in _KEYWORDS:
            where, ended = where if word in _BETWEEN else "", False
        elif kind != "sign":
            if where == "edge" or (where == "start" and ended):
                where = "edges"
            ended = True
        elif token in "([{":
            outer.append(where)
            where, ended = "", False
        elif token in ")]}":
            where, ended = outer.pop() if outer else "", True
        else:
            where, ended = "edge" if token == "," and where == "edges" else where, False
    return found


def body(aql: str, params: Mapping[str, Any], seconds: float) -> dict[str, Any]:
    """The request's JSON. ``maxRuntime`` has the server stop by itself: it goes on with the query of a client that left."""
    for name, value in params.items():
        _check(name, value)
    return {"query": aql, PARAMS: dict(params), "count": True, "batchSize": BATCH, "options": {"maxRuntime": seconds}}


def _check(name: str, value: Any) -> None:
    if isinstance(value, Mapping | list | tuple):
        for one in value.values() if isinstance(value, Mapping) else value:
            _check(name, one)
    elif isinstance(value, int) and value not in _INTEGERS:
        raise ValueError(f"params: {name!r} is past the 64 bits of an ArangoDB integer")


def begun(content: Any) -> str:
    """The transaction's id."""
    result = content.get("result") if isinstance(content, dict) else None
    return _id(result.get("id") if isinstance(result, dict) else None)


class Batch(NamedTuple):
    rows: list[Any]
    total: int  # rows of all the batches
    cursor: str | None  # the server's, to let go of; None: it has nothing more
    next: str  # what to add to the path for the next batch


def batch(content: Any) -> Batch:
    if not isinstance(content, dict) or not isinstance(content.get("result"), list) or not isinstance(
            content.get("hasMore"), bool) or type(content.get("count")) is not int:
        raise ValueError("the answer is not that of ArangoDB's cursor API: no `result`, `hasMore` or `count`")
    if not content["hasMore"]:
        return Batch(content["result"], content["count"], None, "")
    cursor = _id(content.get("id"))
    # By its number: asked for twice, a batch is an error, where the next one would come and a batch be missing.
    return Batch(content["result"], content["count"], cursor, f"{cursor}/{_id(content.get('nextBatchId'))}")


def _id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("the answer is not that of ArangoDB: an id is missing (3.11 or later is needed)")
    return value


def warnings(content: Any) -> Iterator[str]:
    """What the server says of a query it ran all the same, such as a division by zero, which gives null."""
    extra = content.get("extra") if isinstance(content, dict) else None
    said = extra.get("warnings") if isinstance(extra, dict) else None
    for one in said if isinstance(said, list) else ():
        if isinstance(one, dict) and isinstance(one.get("message"), str):
            yield one["message"]
