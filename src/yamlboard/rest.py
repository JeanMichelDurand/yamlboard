"""REST and GraphQL APIs as a source: a report's request → rows (``fetch``).

The author writes the address (``ApiSource``, an entry of ``datasources.yml``) and the request (``Request``, in the
report). A report parameter only fills a value: it is encoded where the author wrote ``:name``, and never changes the
host, the path's structure, a header or the sign-in. Whatever would give a reader more rows than asked for, or fewer
without a word, is refused: a parameter with no value, a page that is missing, an answer over a limit.

The standard library's HTTP client does the calls (``urllib``, which also follows the machine's proxy settings): no
HTTP package is a dependency of yamlboard, and one connection a page is enough here. Imports nothing of yamlboard, so
that ``schema`` and ``engine`` can import it.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Iterator, Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from functools import lru_cache
from http.client import HTTPException
from typing import Annotated, Any, Literal, NamedTuple
from urllib.parse import quote, quote_plus, urlencode, urljoin, urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError, field_validator, model_validator
from pydantic import Field as F

log = logging.getLogger("yamlboard")

# Budgets chosen, not measured: nobody has run this on a real API yet.
RETRIES = 3  # more tries after a 429 or a 503
MAX_WAIT = 30  # seconds: a Retry-After over it is an error, not a page that seems stuck
MAX_REDIRECTS = 5
MAX_COLUMNS = 1000  # an object keyed by id would flatten into a column per id
_ERROR_BYTES = 65_536  # of a refused request's answer, read for its reason
_TOKEN_BYTES = 1_048_576
_TOKEN_LIFE = 300  # seconds a token is kept when its answer has no expires_in
_REASON_MAX = 200  # characters of an API's own message in an error

_sleep = time.sleep  # replaced by the tests

_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")  # as engine._ENV
_BIND = re.compile(r"\\:|:([A-Za-z_]\w*)")  # `:name`, or `\:` for a colon
_HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")
_OWN_HEADERS = {"host", "content-length", "content-type", "transfer-encoding", "connection", "accept-encoding"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_PATH_SAFE = "!$&'()*+,;=:@-._~"  # what RFC 3986 lets stand in a segment
_READER = "reader_"  # schema.READER_PREFIX: the signed-in reader's values


class RestError(ValueError):
    """An API that could not be read, or a request that is refused. The message holds no secret."""


class _Missing:
    """No value: a path that leads nowhere in an answer, or an optional parameter left empty."""


MISSING = _Missing()


# --- what the author writes -------------------------------------------------------------------------------------


class _Model(BaseModel):
    # hide_input_in_errors: a refused setting may be a secret, and pydantic quotes it
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


def _is_local(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _address(url: str, allow_http: bool) -> str:
    """``url`` when a request may carry credentials to it. No message quotes it: it may hold a secret."""
    if _CONTROL.search(url) or " " in url or "\\" in url:
        raise ValueError("holds a space, a backslash or a control character")
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise ValueError("is not a valid address") from None
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError("must be an https:// address")
    if parts.username is not None or parts.password is not None:
        raise ValueError("must not hold a login: use `auth`")
    if parts.query or parts.fragment:
        raise ValueError("must not hold a `?` or a `#`")
    if parts.scheme == "http" and not allow_http and not _is_local(host):
        raise ValueError("must be an https:// address (`allow_http: true` sends everything unencrypted)")
    return url


class Bearer(_Model):
    """A token sent as ``Authorization: Bearer``."""

    type: Literal["bearer"] = F(description="`bearer`")
    token: SecretStr = F(description="The token; `${VAR}` reads it from the environment")


class ApiKey(_Model):
    """A key sent in a header."""

    type: Literal["api_key"] = F(description="`api_key`")
    header: str = F(description="The header that carries the key, such as `X-Api-Key`")
    key: SecretStr = F(description="The key; `${VAR}` reads it from the environment")

    @field_validator("header")
    @classmethod
    def _header(cls, v: str) -> str:
        return _header_name(v)


class Basic(_Model):
    """A user and a password (HTTP Basic)."""

    type: Literal["basic"] = F(description="`basic`")
    user: str = F(description="The user name")
    password: SecretStr = F(description="The password; `${VAR}` reads it from the environment")


class OAuth2(_Model):
    """OAuth 2.0 client credentials: a token for the application, asked for again when it expires."""

    type: Literal["oauth2"] = F(description="`oauth2`")
    token_url: str = F(description="Where the token is asked for; https, as the API's address")
    client_id: str = F(description="The application's id")
    client_secret: SecretStr = F(description="The application's secret; `${VAR}` reads it from the environment")
    scope: str | None = F(None, description="The scopes asked for, separated by spaces")
    credentials: Literal["body", "header"] = F("body", description=(
        "Where the id and the secret go in the token request: its `body`, or a Basic `header`"))


Auth = Annotated[Bearer | ApiKey | Basic | OAuth2, F(discriminator="type")]


def _header_name(name: str) -> str:
    if not _HEADER_NAME.fullmatch(name):
        raise ValueError("not a header name")
    if name.lower() in _OWN_HEADERS:
        raise ValueError(f"{name} is set by yamlboard")
    return name


class ApiSource(_Model):
    """An API datasource: an entry of ``datasources.yml`` with ``api:``. Texts keep their ``${VAR}`` until a request is
    sent, so ``validate`` needs no secret."""

    api: str = F(description="The API's address, https; every request stays on this host. May end with a path the "
                             "requests' paths are added to")
    auth: Auth | None = F(None, description="The sign-in: `type: bearer`, `api_key`, `basic` or `oauth2` (client "
                                            "credentials); without it, none")
    headers: dict[str, SecretStr] = F({}, description="Headers sent with every request")
    timeout: float = F(30, gt=0, le=600, description="Seconds one request may take")
    total_timeout: float = F(300, gt=0, le=3600, description="Seconds all the pages may take, waits included")
    allow_http: bool = F(False, description="Accept an http:// address on another machine: the data and the "
                                            "credentials then travel unencrypted")

    @field_validator("headers")
    @classmethod
    def _headers(cls, v: dict[str, SecretStr]) -> dict[str, SecretStr]:
        for name in v:
            _header_name(name)
        if len({n.lower() for n in v}) < len(v):
            raise ValueError("a header is given twice")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> ApiSource:
        for name, url in (("api", self.api), ("token_url", getattr(self.auth, "token_url", None))):
            if url is not None and not _ENV.search(url):  # with a ${VAR}, checked when it is sent
                try:
                    _address(url, self.allow_http)
                except ValueError as e:
                    raise ValueError(f"{name} {e}") from None
        taken = self.auth.header if isinstance(self.auth, ApiKey) else "Authorization" if self.auth else ""
        if taken.lower() in {h.lower() for h in self.headers}:
            raise ValueError(f"{taken} is in both `headers` and `auth`")
        return self

    @classmethod
    def parse(cls, name: str, entry: Any) -> ApiSource:
        """The datasource ``name`` from its YAML; a RestError names what is wrong without quoting any value."""
        try:
            return cls.model_validate(entry)
        except ValidationError as e:
            raise RestError(f"datasource {name!r}: " + "; ".join(
                f"{'.'.join(map(str, x['loc']))}: {x['msg']}" if x["loc"] else x["msg"] for x in e.errors())) from None


class _Paging(_Model):
    max_pages: int = F(200, ge=1, le=10_000, description="More pages than this is an error")


class _Counted(_Paging):
    into: Literal["query", "body"] = F("query", description="Where the paging values go; a GraphQL request always "
                                                            "puts them in its variables")
    total: str | None = F(None, description="Path in the answer to the number of rows of all the pages: the last page is "
                                            "then known. Without it, pages are read until an empty one")
    total_header: str | None = F(None, description="The same number, from a header such as `X-Total-Count`")
    hidden_rows: bool = F(False, description=(
        "The total counts rows the account may not read, which the pages leave out (ServiceNow does): fewer rows than "
        "the total is then a warning in the log. Without it, an error"))

    @model_validator(mode="after")
    def _one_total(self) -> _Counted:
        if self.total is not None and self.total_header is not None:
            raise ValueError("`total` or `total_header`, not both")
        if self.hidden_rows and self.total is None and self.total_header is None:
            raise ValueError("`hidden_rows` needs `total` or `total_header`")
        return self


class OffsetPaging(_Counted):
    """Each page asks for ``size`` rows from a row number."""

    type: Literal["offset"] = F(description="`offset`")
    offset: str = F("offset", description="The value that takes the number of rows to skip")
    limit: str = F("limit", description="The value that takes the number of rows of a page")
    size: int = F(100, ge=1, description="Rows asked for per page, no more than the API allows")

    @property
    def names(self) -> tuple[str, ...]:
        return self.offset, self.limit


class PagePaging(_Counted):
    """Each page is asked for by its number."""

    type: Literal["page"] = F(description="`page`")
    page: str = F("page", description="The value that takes the page's number")
    first: int = F(1, ge=0, description="The first page's number")
    size_param: str | None = F(None, description="The value that takes the number of rows of a page")
    size: int | None = F(None, ge=1, description="Rows of a page; needed with `size_param` and with a total")

    @model_validator(mode="after")
    def _size(self) -> PagePaging:
        if self.size is None and (self.size_param or self.total is not None or self.total_header is not None):
            raise ValueError("`size` is needed with `size_param`, `total` or `total_header`")
        return self

    @property
    def names(self) -> tuple[str, ...]:
        return (self.page, *([self.size_param] if self.size_param else []))


class NextLinkPaging(_Paging):
    """The answer holds the address of the next page."""

    type: Literal["next_link"] = F(description="`next_link`")
    path: str = F(description="Path in the answer to the next page's address; the last page has none")


class LinkHeaderPaging(_Paging):
    """The ``Link`` header holds the address of the next page (``rel="next"``)."""

    type: Literal["link_header"] = F(description="`link_header`")


class CursorPaging(_Paging):
    """The answer holds a cursor to send back for the next page."""

    type: Literal["cursor"] = F(description="`cursor`")
    cursor: str = F(description="Path in the answer to the next page's cursor")
    param: str = F("cursor", description="The value that takes the cursor (a GraphQL request: its variable)")
    more: str | None = F(None, description="Path in the answer to whether there is a next page, such as "
                                           "`data.issues.pageInfo.hasNextPage`. Without it, no cursor means the end")
    into: Literal["query", "body"] = F("query", description="Where the cursor goes; a GraphQL request always puts it "
                                                            "in its variables")

    @property
    def names(self) -> tuple[str, ...]:
        return (self.param,)


Paging = Annotated[OffsetPaging | PagePaging | NextLinkPaging | LinkHeaderPaging | CursorPaging,
                   F(discriminator="type")]
ColumnType = Literal["string", "integer", "number", "boolean", "date", "timestamp"]


class Column(_Model):
    """A column read from each row of the answer."""

    path: str = F(min_length=1, description="Path to the value in the row: `assignee.name`, `labels.0`")
    type: ColumnType | None = F(None, description=(
        "What the value is converted to: string, integer, number, boolean, date or timestamp (UTC when it gives no "
        "zone); an empty text is then NULL, except for a string. Without it, the value as the answer has it"))


class Request(_Model):
    """What a source asks of an API datasource. ``:name`` in ``path``, ``query``, ``body`` and ``variables`` is a report
    parameter's value, encoded; ``\\:`` is a colon."""

    path: str = F("", description="Added to the datasource's address: `/api/now/table/incident`. A parameter fills "
                                  "a segment, never adds one")
    method: Literal["GET", "POST"] | None = F(None, description="`GET`, or `POST` with a `body` or a `graphql` query")
    query: dict[str, Any] = F({}, description="The values after the `?`, by name; a list repeats the name")
    body: Any = F(None, description="The JSON sent by a POST")
    graphql: str | None = F(None, description="A GraphQL query, sent by POST; parameters go in `variables`, never in "
                                              "its text")
    variables: dict[str, Any] = F({}, description="The GraphQL query's variables")
    optional: tuple[str, ...] = F((), description=(
        "Parameters whose value is left out of the request when the reader gives none. Any other parameter without a "
        "value stops the request: left out, it would bring every row"))
    allow_in_text: str = F("", description=(
        "A text parameter written inside a longer text, as in `state=:state`, may hold letters, digits and `_-.@` "
        "only, so that it cannot add a condition. These characters are allowed too, a space for example: only those "
        "that mean nothing in the API's query language"))
    timestamps: Literal["iso", "space", "epoch", "epoch_ms"] = F("iso", description=(
        "How a timestamp parameter is written, always UTC: `iso` 2026-12-29T08:00:00Z, `space` 2026-12-29 08:00:00, "
        "`epoch` seconds, `epoch_ms` milliseconds"))
    records: str = F("", description="Path in the answer to its rows: `result`, `data.issues.nodes`. Without it, the "
                                     "answer itself")
    error: str | None = F(None, description="Path in the answer to an error an API reports with a 200: a value there "
                                            "stops the request")
    fields: dict[str, Column] | None = F(None, description=(
        "The columns to keep: a list of names, or `column: path`, or `column: {path: ..., type: ...}`. Without it, "
        "every value, an object's as `object_key`, a list as JSON text"))
    paging: Paging | None = F(None, description="How the next pages are asked for: `type: offset`, `page`, "
                                                "`next_link`, `link_header` or `cursor`. Without it, one request")

    @field_validator("fields", mode="before")
    @classmethod
    def _fields(cls, v: Any) -> Any:
        if isinstance(v, list):
            if len(set(map(str, v))) < len(v):
                raise ValueError("a column is listed twice")
            v = {str(n): str(n) for n in v}
        if isinstance(v, dict):
            v = {k: {"path": p} if isinstance(p, str) else p for k, p in v.items()}
        return v

    @model_validator(mode="after")
    def _consistent(self) -> Request:
        if self.path and not self.path.startswith("/"):
            raise ValueError("path: starts with `/`")
        if re.search(r"[?#\\\s]", self.path.replace("\\:", ":")):
            raise ValueError("path: no `?`, `#`, backslash or space; what follows a `?` goes in `query`")
        if any(s.lower().replace("%2e", ".") in (".", "..") for s in self.path.split("/")):
            raise ValueError("path: no `.` or `..` segment")
        posts = self.graphql is not None or self.body is not None
        if self.graphql is not None and self.body is not None:
            raise ValueError("`graphql` or `body`, not both")
        if self.variables and self.graphql is None:
            raise ValueError("`variables` go with `graphql`")
        if posts and self.method == "GET":
            raise ValueError("a `body` or a `graphql` query needs `method: POST`")
        if self.fields is not None:
            if not self.fields:
                raise ValueError("fields: at least one column")
            if twice := _same_name(self.fields):
                raise ValueError(f"fields: two columns named {twice!r}, ignoring case")
        self._check_values()
        self._check_paging()
        whole, inside = self._uses()
        for name in self.optional:
            if name.lower().startswith(_READER):
                raise ValueError(f"optional: {name!r} is the signed-in reader's value: without it the request would "
                                 "bring everyone's rows")
            if name in inside or name not in whole:
                raise ValueError(f"optional: {name!r} must be a whole value, `key: :{name}`, to be left out")
        return self

    def _check_values(self) -> None:
        for key, value in self.query.items():
            if any(isinstance(v, dict | list) for v in (value if isinstance(value, list) else [value])):
                raise ValueError(f"query: {key!r} is a value or a list of values")
        for what, value in (("query", self.query), ("body", self.body), ("variables", self.variables)):
            for leaf in _leaves(value):
                if leaf is None and what == "query":
                    raise ValueError("query: a name without a value")
                if not isinstance(leaf, str | int | float | date | None):
                    raise ValueError(f"{what}: {type(leaf).__name__} is not a JSON value")  # noqa: TRY004

    def _check_paging(self) -> None:
        paging = self.paging
        if paging is None:
            return
        if isinstance(paging, NextLinkPaging | LinkHeaderPaging):
            if self.sends == "POST":
                raise ValueError(f"paging: {paging.type} needs a GET")
            return
        if self.graphql is None and paging.into == "body" and not isinstance(self.body, dict):
            raise ValueError("paging: `into: body` needs a `body` with names")
        target = self.variables if self.graphql is not None else self.query if paging.into == "query" else self.body
        if both := [n for n in paging.names if n in target]:
            raise ValueError(f"paging sets {both[0]!r}: take it out of the request")
        if len(set(paging.names)) < len(paging.names):
            raise ValueError("paging: two values of the same name")

    def _uses(self) -> tuple[set[str], set[str]]:
        """The parameters used as a whole value, and those used inside a text or the path."""
        whole, inside = set(), set(_names(self.path))
        for text in (x for part in (self.query, self.body, self.variables) for x in _leaves(part)
                     if isinstance(x, str)):
            m = _BIND.fullmatch(text)
            (whole if m and m.group(1) else inside).update(_names(text))
        return whole, inside

    @property
    def sends(self) -> str:
        """GET or POST."""
        return self.method or ("POST" if self.graphql is not None or self.body is not None else "GET")

    @property
    def parameters(self) -> frozenset[str]:
        """The names of the parameters the request uses."""
        whole, inside = self._uses()
        return frozenset(whole | inside)

    @property
    def columns(self) -> dict[str, str | None] | None:
        """Each column's declared type, known before any row comes; None when the answer decides the columns."""
        return None if self.fields is None else {name: c.type for name, c in self.fields.items()}


def _names(text: str) -> list[str]:
    return [n for n in _BIND.findall(text) if n]


def _leaves(value: Any) -> Iterator[Any]:
    if isinstance(value, dict | list):
        for v in value.values() if isinstance(value, dict) else value:
            yield from _leaves(v)
    else:
        yield value


def _same_name(names: Any) -> str | None:
    """A name two of ``names`` share ignoring case, as DuckDB's columns would."""
    seen: set[str] = set()
    for name in names:
        if name.lower() in seen:
            return name
        seen.add(name.lower())
    return None


# --- a parameter's value in a request ---------------------------------------------------------------------------


class _Values:
    """The report's parameters, written into one request."""

    def __init__(self, request: Request, params: Mapping[str, Any]):
        self.request, self.params = request, params
        self.plain = re.compile(rf"[\w\-.@{re.escape(request.allow_in_text)}]*")

    def value(self, name: str) -> Any:
        """The parameter's value; MISSING for an optional one left empty."""
        if name not in self.params:
            raise RestError(f"the request uses an unknown parameter {name!r}")
        value = self.params[name]
        if isinstance(value, list | tuple | set | frozenset):
            value = [v for v in value if v is not None and v != ""]
        if value is None or value == "" or value == []:
            if name in self.request.optional:
                return MISSING
            raise RestError(f"parameter {name!r} has no value: the request is not sent without it")
        return value

    def text(self, name: str, value: Any) -> str:
        """One value as it is written in an address or in a longer text."""
        if isinstance(value, str):
            return value
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, datetime):  # a pandas Timestamp too; naive is UTC, as everywhere (times.py)
            utc = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
            style = self.request.timestamps
            if style.startswith("epoch"):
                return str(math.floor(utc.timestamp() * (1000 if style == "epoch_ms" else 1)))
            short = utc.replace(tzinfo=None).isoformat("T" if style == "iso" else " ")
            return short + ("Z" if style == "iso" else "")
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, float | Decimal) and not math.isfinite(value):
            raise RestError(f"parameter {name!r} is not a finite number")
        if isinstance(value, int | float | Decimal):
            return str(value)
        raise RestError(f"parameter {name!r}: a {type(value).__name__} cannot be sent")

    def inside(self, name: str) -> str:
        """The value inside a longer text, where a character could mean something to the API: ``^`` starts a
        condition in ServiceNow, ``'`` ends a text in OData. A list is written with commas."""
        value = self.value(name)
        out = []
        for v in value if isinstance(value, list) else [value]:
            text = self.text(name, v)
            if isinstance(v, str) and not self.plain.fullmatch(text):
                raise RestError(f"parameter {name!r} holds a character that is not allowed inside a longer text "
                                "(letters, digits, _-.@ and the request's `allow_in_text`)")
            out.append(text)
        return ",".join(out)

    def fill(self, text: str) -> str:
        return _BIND.sub(lambda m: self.inside(m.group(1)) if m.group(1) else ":", text)

    def query(self) -> list[tuple[str, str]]:
        out = []
        for key, given in self.request.query.items():
            for item in given if isinstance(given, list) else [given]:
                m = _BIND.fullmatch(item) if isinstance(item, str) else None
                if m and m.group(1):
                    value = self.value(m.group(1))
                    if value is not MISSING:
                        out += [(key, self.text(m.group(1), v)) for v in (value if isinstance(value, list) else [value])]
                else:
                    out.append((key, self.fill(item) if isinstance(item, str) else self.text(key, item)))
        return out

    def json(self, given: Any) -> Any:
        """``given`` with its parameters' values: a number stays a number."""
        if isinstance(given, dict):
            filled = {k: self.json(v) for k, v in given.items()}
            return {k: v for k, v in filled.items() if v is not MISSING}
        if isinstance(given, list):
            return [v for v in map(self.json, given) if v is not MISSING]
        if isinstance(given, date):  # YAML reads an unquoted day as one
            return self.text("", given)
        if not isinstance(given, str):
            return given
        m = _BIND.fullmatch(given)
        if not (m and m.group(1)):
            return self.fill(given)
        name = m.group(1)

        def one(v: Any) -> Any:
            text = self.text(name, v)  # refuses what JSON cannot say
            if isinstance(v, datetime) and self.request.timestamps.startswith("epoch"):
                return int(text)
            return v if isinstance(v, bool | int | float) else text

        value = self.value(name)
        return MISSING if value is MISSING else [one(v) for v in value] if isinstance(value, list) else one(value)

    def path(self) -> str:
        """The path, a parameter's value always within its segment."""
        out = []
        for segment in self.request.path.split("/"):
            names = _names(segment)
            for name in names:
                value = self.value(name)
                # Encoded, these would pass a strict server; one that decodes before it splits the path would not
                # see one segment any more.
                if isinstance(value, list) or (isinstance(value, str) and re.search(r"[/\\%\x00-\x1f\x7f]", value)):
                    raise RestError(f"parameter {name!r} cannot be part of a path: one value, without / \\ or %")
            if names and segment == f":{names[0]}":
                segment = quote(self.text(names[0], self.value(names[0])), safe="")
            else:
                segment = quote(self.fill(segment), safe=_PATH_SAFE + "%")
            if names and segment in (".", ".."):
                raise RestError(f"parameter {names[0]!r} cannot be {segment!r} in a path")
            out.append(segment)
        return "/".join(out)


# --- the answer's rows ------------------------------------------------------------------------------------------


def _at(value: Any, path: str) -> Any:
    """The value at a dotted path, MISSING when there is none. A key that holds dots is found too, as ServiceNow's
    ``assigned_to.name``; a number is a place in a list."""
    if path == "":
        return value
    if isinstance(value, dict):
        if path in value:
            return value[path]
        for m in re.finditer(r"\.", path):
            if path[:m.start()] in value:
                found = _at(value[path[:m.start()]], path[m.end():])
                if found is not MISSING:
                    return found
    if isinstance(value, list):
        head, _, rest = path.partition(".")
        if re.fullmatch(r"[0-9]{1,9}", head) and int(head) < len(value):
            return _at(value[int(head)], rest)
    return MISSING


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


_INSTANT = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(:\d{2})?(?:[.,](\d{1,9}))?\s*(Z|[+-]\d{2}:?\d{2})?)?",
                      re.IGNORECASE | re.ASCII)


def _instant(text: str) -> datetime:
    """An ISO-8601 instant, a space or a ``T`` between day and time, as naive UTC; no zone means UTC."""
    m = _INSTANT.fullmatch(text.strip())
    if not m:
        raise ValueError
    day, hm, seconds, fraction, zone = m.groups()
    zone = "+00:00" if not zone or zone in "Zz" else zone if ":" in zone else zone[:3] + ":" + zone[3:]
    at = datetime.fromisoformat(f"{day}T{hm or '00:00'}{seconds or ':00'}.{(fraction or '0')[:6]:0<6}{zone}")
    return at.astimezone(timezone.utc).replace(tzinfo=None)


def _typed(value: Any, kind: str | None) -> Any:
    """``value`` as its column's type; ValueError when it is not one."""
    if value is MISSING or value is None:
        return None
    if isinstance(value, dict | list):
        if kind not in (None, "string"):
            raise ValueError
        return _json_text(value)
    if kind is None:
        return value
    if kind == "string":
        return value if isinstance(value, str) else _json_text(value)
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None
    if kind == "boolean":
        known = {"true": True, "1": True, "false": False, "0": False}
        return known[str(value).lower()]
    if isinstance(value, bool):
        raise ValueError  # noqa: TRY004 — one error for a value that does not fit
    if kind == "integer":
        if isinstance(value, float):
            if not value.is_integer():
                raise ValueError
            return int(value)
        if isinstance(value, str) and not re.fullmatch(r"[+-]?[0-9]{1,40}(\.0*)?", value):
            raise ValueError
        return int(value.partition(".")[0]) if isinstance(value, str) else value
    if kind == "number":
        number = float(value)
        if not math.isfinite(number):
            raise ValueError
        return number
    if not isinstance(value, str):
        raise ValueError  # noqa: TRY004
    at = _instant(value)
    if kind == "timestamp":
        return at
    if at != at.replace(hour=0, minute=0, second=0, microsecond=0):
        raise ValueError  # a time of day would be dropped, or a zone move the day
    return at.date()


def _flat(value: dict, out: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """An object's values as columns: ``{a: {b: 1}}`` is ``a_b``, a list its JSON text."""
    for key, v in value.items():
        name = f"{prefix}{key}"
        if isinstance(v, dict) and v:
            _flat(v, out, f"{name}_")
            continue
        if name in out:
            raise RestError(f"two values of a row are both named {name!r}: choose the columns with `fields`")
        out[name] = _json_text(v) if isinstance(v, list) else None if v == {} else v
    return out


def _rows(answer: Any, request: Request, already: int) -> list[dict[str, Any]]:
    found = _at(answer, request.records)
    where = f"`records: {request.records}`" if request.records else "the answer"
    if found is MISSING or found is None:
        raise RestError(f"{where}: nothing there in the answer")
    if isinstance(found, dict):
        found = [found]
    if not isinstance(found, list):
        raise RestError(f"{where}: neither a list nor an object")
    out = []
    for n, item in enumerate(found, already + 1):
        if not isinstance(item, dict):
            item = {"value": item}
        if request.fields is None:
            out.append(_flat(item, {}))
            continue
        row = {}
        for name, column in request.fields.items():
            try:
                row[name] = _typed(_at(item, column.path), column.type)
            except (ValueError, KeyError, OverflowError):
                raise RestError(f"column {name!r}, row {n}: its value is not of type {column.type}") from None
        out.append(row)
    return out


def _same_columns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every row with every column, in the order they first appear."""
    names = dict.fromkeys(k for row in rows for k in row)
    if len(names) > MAX_COLUMNS:
        raise RestError(f"the answer has more than {MAX_COLUMNS} columns: choose them with `fields`")
    if twice := _same_name(names):
        raise RestError(f"two columns are named {twice!r}, ignoring case: choose the columns with `fields`")
    return [{k: row.get(k) for k in names} for row in rows]


# --- the calls --------------------------------------------------------------------------------------------------


class _Answer(NamedTuple):
    status: int
    headers: Any
    body: bytes
    url: str


class _AsIs(urllib.request.HTTPErrorProcessor):
    """Every answer comes back as it is: urllib would follow a redirect to another host with the credentials."""

    def http_response(self, request, response):
        return response

    https_response = http_response


@lru_cache(maxsize=1)
def _tls() -> Any:
    import ssl  # here: lite's Python has no ssl, and imports this module with the schema

    return ssl.create_default_context()  # verifies; reading the machine's certificates once, not once a page


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or (443 if parts.scheme == "https" else 80)


# Tokens by what they were asked with (hashed: no secret in a key), shared by the process.
_TOKENS: dict[str, tuple[str, float]] = {}
_TOKEN_LOCKS: dict[str, threading.Lock] = {}


class _Client:
    """One ``fetch``'s calls: the datasource with its ``${VAR}`` replaced, its secrets, its deadline."""

    def __init__(self, source: ApiSource, request: Request):
        self.source = source
        self.where = f"{request.sends} {request.path or '/'} on {self._shown(source.api)}"
        self.secrets: set[str] = set()
        self.deadline = time.monotonic() + source.total_timeout
        self.api = self._url("api", source.api).rstrip("/")
        for var in _ENV.findall(source.api.partition("://")[2].partition("/")[2]):  # a token in the path, not the host
            self._hide(os.environ[var].strip())
        self.auth = source.auth
        self.headers = {"Accept": "application/json", "User-Agent": "yamlboard"}
        for name, value in source.headers.items():
            self.headers = {k: v for k, v in self.headers.items() if k.lower() != name.lower()}
            self.headers[name] = self._secret(f"headers.{name}", value.get_secret_value())
        if isinstance(self.auth, Bearer):
            self.headers["Authorization"] = "Bearer " + self._secret("auth.token", self.auth.token.get_secret_value())
        elif isinstance(self.auth, ApiKey):
            self.headers[self.auth.header] = self._secret("auth.key", self.auth.key.get_secret_value())
        elif isinstance(self.auth, Basic):
            user = self._expand("auth.user", self.auth.user)
            if ":" in user:
                raise RestError("auth.user: a user name cannot hold a colon")
            password = self._secret("auth.password", self.auth.password.get_secret_value())
            self.headers["Authorization"] = self._basic(user, password)
        elif isinstance(self.auth, OAuth2):
            self.token_url = self._url("auth.token_url", self.auth.token_url)
            self.client = (self._expand("auth.client_id", self.auth.client_id),
                           self._secret("auth.client_secret", self.auth.client_secret.get_secret_value()))
            self.scope = self._expand("auth.scope", self.auth.scope or "")
            parts = [self.token_url, *self.client, self.scope, self.auth.credentials]
            self.key = hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    # settings and secrets

    @staticmethod
    def _shown(url: str) -> str:
        """The host as written: a path may be a secret, and so may a login the address must not have."""
        return url.partition("://")[2].partition("/")[0].rpartition("@")[2] or "the API"

    def _expand(self, name: str, text: str) -> str:
        def sub(m: re.Match[str]) -> str:
            if m.group(1) not in os.environ:
                raise RestError(f"{name}: environment variable {m.group(1)} is not set")
            return os.environ[m.group(1)]

        out = _ENV.sub(sub, text).strip()  # a secret read from a file often ends with a newline
        if _CONTROL.search(out):
            raise RestError(f"{name}: holds a control character")
        return out

    def _secret(self, name: str, text: str) -> str:
        value = self._expand(name, text)
        if name.startswith("auth.") and not value:
            raise RestError(f"{name}: is empty")
        try:
            value.encode("latin-1" if name != "auth.password" else "utf-8")
        except UnicodeEncodeError:
            raise RestError(f"{name}: holds a character a header cannot carry") from None
        # A header written `X-Version: 2` is no secret: hiding every 2 would garble the message.
        if name.startswith("auth.") or _ENV.search(text) or len(value) >= 6:
            self._hide(value)
            if name.startswith("headers.") and " " in value:
                self._hide(value.split(" ", 1)[1])  # `Token abc`
        return value

    def _hide(self, value: str) -> None:
        self.secrets |= {value, quote(value, safe=""), quote_plus(value), json.dumps(value)[1:-1],
                         base64.b64encode(value.encode()).decode()} - {""}

    def _basic(self, user: str, password: str) -> str:
        value = base64.b64encode(f"{user}:{password}".encode()).decode()
        self._hide(value)
        return f"Basic {value}"

    def _url(self, name: str, text: str) -> str:
        url = self._expand(name, text)
        try:
            return _address(url, self.source.allow_http)
        except ValueError as e:
            raise RestError(f"{name} {e}") from None

    def clean(self, message: str) -> str:
        """``message`` without a secret, longest first: one that holds another goes whole."""
        for value in sorted(self.secrets, key=len, reverse=True):
            message = message.replace(value, "***")
        return message

    def error(self, message: str) -> RestError:
        return RestError(self.clean(f"{self.where}: {message}"))

    # one request

    def _left(self) -> float:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise self.error(f"not finished after {self.source.total_timeout:g} s (`total_timeout`)")
        return left

    def _open(self, method: str, url: str, data: bytes | None, headers: dict[str, str], limit: int) -> _Answer:
        """Send one request and read its whole answer, ``limit`` bytes at most once decompressed."""
        allowed = min(self.source.timeout, self._left())
        until = time.monotonic() + allowed
        request = urllib.request.Request(url, data=data, method=method, headers={**headers, "Accept-Encoding": "gzip"})
        handlers: list[Any] = [_AsIs, urllib.request.HTTPSHandler(context=_tls())]
        if _is_local(urlsplit(url).hostname or ""):
            handlers.append(urllib.request.ProxyHandler({}))  # a proxy has another localhost
        try:
            with urllib.request.build_opener(*handlers).open(request, timeout=allowed) as response:
                body = (self._read(response, limit, until) if response.status < 300 else
                        self._read(response, _ERROR_BYTES, until, cut=True))
                return _Answer(response.status, response.headers, body, url)
        except RestError:
            raise
        except TimeoutError:
            raise self.error(f"no answer within {allowed:.3g} s") from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                raise self.error(f"no answer within {allowed:.3g} s") from None
            raise self.error(f"cannot be reached: {e.reason}") from None
        except (HTTPException, OSError, zlib.error) as e:
            raise self.error(f"the answer broke off or is not valid HTTP ({type(e).__name__})") from None
        except Exception as e:  # noqa: BLE001 — any other reason may quote a header or the address
            raise self.error(f"the request failed ({type(e).__name__})") from None

    def _read(self, response: Any, limit: int, until: float, cut: bool = False) -> bytes:
        """The body, stopped as soon as it is over ``limit``: a small compressed answer can hold gigabytes. ``cut``:
        its start is enough (a refusal's reason)."""
        encoding = (response.headers.get("Content-Encoding") or "identity").strip().lower()
        if encoding not in ("identity", "gzip", "x-gzip"):
            if cut:
                return b""
            raise self.error("the answer is compressed in a way that was not asked for")
        gzip = zlib.decompressobj(31) if encoding != "identity" else None
        out, began = bytearray(), False
        while True:
            if time.monotonic() > until:
                raise TimeoutError
            chunk = response.read1(65_536)  # what has come, so that a slow answer meets the deadline
            if not chunk:
                break
            began = True
            if gzip is None:
                out += chunk
            while gzip is not None and chunk and len(out) <= limit:
                if gzip.eof:  # a gzip file may be several, one after the other
                    gzip = zlib.decompressobj(31)
                out += gzip.decompress(chunk, limit - len(out) + 1)
                chunk = gzip.unused_data if gzip.eof else gzip.unconsumed_tail
            if len(out) > limit:
                if cut:
                    break
                raise self.error("the answer is larger than the source may be: ask for fewer rows or columns")
        if not cut and (response.length or (gzip is not None and began and not gzip.eof)):
            raise self.error("the answer broke off before its end")
        return bytes(out)

    def _retried(self, method: str, url: str, data: bytes | None, headers: dict[str, str], limit: int) -> _Answer:
        for attempt in range(RETRIES + 1):
            answer = self._open(method, url, data, headers, limit)
            if answer.status not in (429, 503):
                return answer
            if attempt == RETRIES:
                break
            wait = _retry_after(answer.headers.get("Retry-After"))
            wait = 2.0 ** attempt if wait is None else wait
            if wait > MAX_WAIT:
                raise self.error(f"answered {answer.status} and asks to wait {wait:.0f} s{self._reason(answer)}")
            if wait >= self._left():
                raise self.error(f"answered {answer.status}; no time left to try again (`total_timeout`)")
            _sleep(wait)
        raise self.error(f"answered {answer.status}, {RETRIES + 1} times{self._reason(answer)}")

    def _reason(self, answer: _Answer) -> str:
        """The API's own message, when the answer is JSON with one; an HTML page says nothing here."""
        try:
            data = json.loads(answer.body)
        except (ValueError, RecursionError):
            return ""
        for path in ("error.message", "error_description", "errors.0.message", "message", "detail", "title", "error"):
            found = _at(data, path)
            if isinstance(found, str) and found.strip():
                text = self.clean(" ".join(found.split()))  # cleaned whole, then cut: a cut secret is not recognised
                return ": " + _CONTROL.sub("", text)[:_REASON_MAX]
        return ""

    # sign-in

    def _token(self, refused: str | None = None) -> str:
        """The current token; a new one when it expired or is the one the API just ``refused``."""
        with _TOKEN_LOCKS.setdefault(self.key, threading.Lock()):  # pages opened together ask for one token
            token, expires = _TOKENS.get(self.key, ("", 0.0))
            if not token or token == refused or time.monotonic() >= expires:
                _TOKENS.pop(self.key, None)
                token, life = self._new_token()
                _TOKENS[self.key] = token, time.monotonic() + life - min(60, life / 10)
        self._hide(token)
        return token

    def _new_token(self) -> tuple[str, float]:
        form = {"grant_type": "client_credentials"} | ({"scope": self.scope} if self.scope else {})
        headers = {"Accept": "application/json", "User-Agent": "yamlboard",
                   "Content-Type": "application/x-www-form-urlencoded"}
        ident, secret = self.client
        if self.auth.credentials == "header":
            headers["Authorization"] = self._basic(quote_plus(ident), quote_plus(secret))  # RFC 6749, 2.3.1
        else:
            form |= {"client_id": ident, "client_secret": secret}
        answer = self._retried("POST", self.token_url, urlencode(form).encode(), headers, _TOKEN_BYTES)
        if answer.status != 200:  # a redirect too: the secret goes to the address written, nowhere else
            raise self.error(f"no token: the sign-in answered {answer.status}{self._reason(answer)}")
        try:
            data = json.loads(answer.body)
            token, kind = data["access_token"], data.get("token_type", "bearer")
            life = float(data.get("expires_in") or _TOKEN_LIFE)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise self.error("no token: the sign-in's answer has no usable access_token") from None
        if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]+", token) or not life > 0:
            raise self.error("no token: the sign-in's answer has no usable access_token")
        if str(kind).lower() != "bearer":
            raise self.error("no token: the sign-in gave a token that is not a bearer token")
        return token, life

    def call(self, method: str, url: str, data: bytes | None, limit: int, page: int) -> _Answer:
        """One page, signed in; a redirect is followed on this host only."""
        headers = self.headers | ({"Content-Type": "application/json"} if data is not None else {})
        renewed = False
        redirects = 0
        at = f" (page {page})" if page > 1 else ""
        while True:
            if isinstance(self.auth, OAuth2):
                headers["Authorization"] = f"Bearer {self._token()}"
            answer = self._retried(method, url, data, headers, limit)
            if answer.status == 401 and isinstance(self.auth, OAuth2) and not renewed:
                renewed = True
                self._token(refused=headers["Authorization"].removeprefix("Bearer "))
                continue
            if answer.status in (301, 302, 303, 307, 308) and answer.headers.get("Location"):
                if method == "POST" and answer.status not in (307, 308):
                    raise self.error(f"answered {answer.status}{at}: a redirect that would drop the request's body")
                redirects += 1
                if redirects > MAX_REDIRECTS:
                    raise self.error(f"more than {MAX_REDIRECTS} redirects{at}")
                url = self.follow(answer.headers["Location"], url, "a redirect")
                continue
            if not 200 <= answer.status < 300:
                raise self.error(f"answered {answer.status}{at}{self._reason(answer)}")
            return answer

    def follow(self, link: str, current: str, what: str) -> str:
        """The address of a ``link`` the API gave, on the datasource's host or refused: it gets the credentials."""
        try:
            link = link.strip()
            if _CONTROL.search(link) or "\\" in link:
                raise ValueError
            parts = urlsplit(urljoin(current, link))
            same = _origin(parts.geturl()) == _origin(self.api) and parts.username is None and parts.password is None
        except ValueError:
            raise self.error(f"{what} is not a valid address") from None
        if not same:
            raise self.error(f"{what} leads to another address than the datasource's: refused")
        # Built again on the datasource's own origin: no second reading of the link decides where the request goes.
        base = urlsplit(self.api)
        query = f"?{quote(parts.query, safe=_PATH_SAFE + '/?%')}" if parts.query else ""
        return f"{base.scheme}://{base.netloc}{quote(parts.path, safe=_PATH_SAFE + '/%')}{query}"


def _retry_after(value: str | None) -> float | None:
    """A Retry-After in seconds, from a number or a date."""
    if value is None:
        return None
    if re.fullmatch(r"[0-9]{1,9}", value.strip()):
        return float(value)
    try:
        at = parsedate_to_datetime(value)
        at = at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at
        return max(0.0, (at - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


_LINK = re.compile(r"<([^>]*)>((?:\s*;\s*[\w!#$&+.^`|~*-]+(?:\s*=\s*(?:\"[^\"]*\"|[^\s\";,]*))?)*)")
_REL = re.compile(r";\s*rel\s*=\s*(?:\"([^\"]*)\"|([^\s\";,]+))", re.IGNORECASE)


def _next_in_header(values: list[str]) -> str | None:
    """The address of ``rel="next"`` in Link headers."""
    for link, params in _LINK.findall(", ".join(values)):
        rel = _REL.search(params)
        if rel and "next" in (rel.group(1) or rel.group(2) or "").lower().split():
            return link
    return None


# --- the pages --------------------------------------------------------------------------------------------------


def fetch(source: ApiSource, request: Request, params: Mapping[str, Any], *, max_rows: int,
          max_bytes: int) -> list[dict[str, Any]]:
    """The rows ``request`` gets from ``source``, every page of them.

    ``params`` are the report's parameters as Python values (a naive datetime is UTC), a signed-in reader's as lists.
    ``max_bytes`` counts all the pages, decompressed. A limit that is reached, a page that fails and a paging that
    does not end raise ``RestError``: what comes back is the whole result.
    """
    client = _Client(source, request)
    values = _Values(request, params)
    try:
        path, query = values.path(), values.query()
        body = ({"query": request.graphql, "variables": values.json(request.variables)}
                if request.graphql is not None else values.json(request.body))
    except RestError as e:
        raise client.error(str(e)) from None
    start = time.monotonic()
    rows: list[dict[str, Any]] = []
    pages, size = 0, 0
    for answer, found in _pages(client, request, path, query, body, max_rows, max_bytes):
        rows += found
        pages += 1
        size += len(answer.body)
    try:
        rows = _same_columns(rows)
    except RestError as e:
        raise client.error(str(e)) from None
    # No value of a parameter: it may be the reader's own (engine.run masks those too).
    log.info("%s: %d rows, %d pages, %d bytes in %.3f s", client.where, len(rows), pages, size, time.monotonic() - start)
    return rows


def _pages(client: _Client, request: Request, path: str, query: list[tuple[str, str]], body: Any, max_rows: int,
           max_bytes: int) -> Iterator[tuple[_Answer, list[dict[str, Any]]]]:
    paging = request.paging
    sent: dict[str, Any] = {}  # the paging values of the page to ask for
    link: str | None = None  # or its whole address
    seen: set[str] = set()
    count = read = 0
    short, before, hint = False, None, ""
    if isinstance(paging, OffsetPaging):
        sent = {paging.offset: 0, paging.limit: paging.size}
    elif isinstance(paging, PagePaging):
        sent = {paging.page: paging.first} | ({paging.size_param: paging.size} if paging.size_param else {})
    page = 0
    while True:
        page += 1
        if paging is not None and page > paging.max_pages:
            raise client.error(f"more than {paging.max_pages} pages (`max_pages`){hint}")
        page_query, page_body = query, body
        if sent and request.graphql is not None:
            page_body = {**body, "variables": {**body["variables"], **sent}}
        elif sent and paging.into == "body":
            page_body = {**body, **sent}
        elif sent:
            page_query = query + [(k, str(v)) for k, v in sent.items()]
        url = link or client.api + path + (f"?{urlencode(page_query, quote_via=quote, safe='')}" if page_query else "")
        data = (json.dumps(page_body, ensure_ascii=False).encode()
                if request.sends == "POST" and page_body is not None else None)
        answer = client.call(request.sends, url, data, max_bytes - read, page)
        read += len(answer.body)
        where = f"page {page}: " if page > 1 else ""
        content = _parsed(client, answer, request, where)
        try:
            found = [] if content is MISSING else _rows(content, request, count)
        except RestError as e:
            raise client.error(f"{where}{e}") from None
        except RecursionError:
            raise client.error(f"{where}the answer is nested too deeply") from None
        count += len(found)
        if count > max_rows:
            raise client.error(f"more than {max_rows} rows: ask for fewer, or have the API add them up{hint}")
        yield answer, found
        if paging is None:
            return
        hint = (f" (pages {page - 1} and {page} hold the same rows: does the API ignore the paging values?)"
                if found and found == before else "")
        before = found

        if isinstance(paging, OffsetPaging | PagePaging):
            if paging.size and len(found) > paging.size:
                raise client.error(f"{where}{len(found)} rows where {paging.size} were asked for: the API ignores the "
                                   "paging values")
            total = _total(client, paging, answer, content)
            if total is not None:
                if page * paging.size >= total:
                    if count < total and not paging.hidden_rows:
                        raise client.error(f"{count} rows where the API counts {total}: lower `size` to what it allows, "
                                           "or set `hidden_rows: true` if the account may not read them all")
                    if count < total:
                        log.warning("%s: %d rows where the API counts %d", client.where, count, total)
                    return
            elif not found:
                return
            elif short:
                raise client.error(f"page {page - 1} had fewer than {paging.size} rows, yet page {page} has some: rows "
                                   "may be missing. Lower `size` to what the API allows, or give `total`")
            short = bool(paging.size) and len(found) < paging.size
            if isinstance(paging, OffsetPaging):
                sent[paging.offset] += paging.size
            else:
                sent[paging.page] += 1
            continue

        if isinstance(paging, CursorPaging):
            more = MISSING if paging.more is None else _at(content, paging.more)
            if paging.more is not None and not isinstance(more, bool):
                raise client.error(f"{where}`more: {paging.more}` is not true or false in the answer")
            if more is False:
                return
            token = _at(content, paging.cursor)
            if token is MISSING or token is None or token == "":
                if more is True:
                    raise client.error(f"{where}more pages, but no cursor at `{paging.cursor}`")
                return
            if not isinstance(token, str | int) or isinstance(token, bool):
                raise client.error(f"{where}`cursor: {paging.cursor}` is not a text or a number")
            sent, key = {paging.param: token}, str(token)
        else:
            if isinstance(paging, LinkHeaderPaging):
                target = _next_in_header(answer.headers.get_all("Link") or [])
            else:
                target = _at(content, paging.path)
            if target is MISSING or target is None or target == "":
                return
            if not isinstance(target, str):
                raise client.error(f"{where}`path: {paging.path}` is not an address")
            link = key = client.follow(target, answer.url, "the next page")
            seen.add(answer.url)
        if key in seen:
            raise client.error(f"page {page} leads back to a page already read: the paging never ends")
        seen.add(key)


def _parsed(client: _Client, answer: _Answer, request: Request, where: str) -> Any:
    """The page's JSON, MISSING for a 204; an error the API reports in it is raised."""
    if answer.status == 204:
        return MISSING
    try:
        content = json.loads(answer.body, parse_constant=lambda _: None)
    except (ValueError, RecursionError):
        kind = (answer.headers.get_content_type() or "").lower()
        raise client.error(f"{where}the answer is not JSON" + (f" ({kind})" if "json" not in kind else "")) from None
    path = request.error or ("errors" if request.graphql is not None else None)
    if path is not None:
        found = _at(content, path)
        if found is not MISSING and found not in (None, "", [], {}, False):
            first = found[0] if isinstance(found, list) else found
            text = _at(first, "message") if isinstance(first, dict) else first
            reason = " ".join(client.clean(text).split())[:_REASON_MAX] if isinstance(text, str) else ""
            raise client.error(f"{where}the API reports an error" + (f": {_CONTROL.sub('', reason)}" if reason else ""))
    return content


def _total(client: _Client, paging: OffsetPaging | PagePaging, answer: _Answer, content: Any) -> int | None:
    if paging.total is None and paging.total_header is None:
        return None
    found = _at(content, paging.total) if paging.total is not None else answer.headers.get(paging.total_header)
    if not isinstance(found, bool) and re.fullmatch(r"[0-9]{1,18}", str(found).strip()):
        return int(found)
    raise client.error(f"no number of rows at `{paging.total or paging.total_header}`: the last page is unknown")
