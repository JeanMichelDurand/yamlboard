"""REST and GraphQL APIs as a source: a report's request → rows (``fetch``).

The author writes the address (``ApiSource``, an entry of ``datasources.yml``) and the request (``Request``, in the
report). A report parameter only fills a value: it is encoded where the author wrote ``:name``, and never changes the
host, the path's structure, a header or the sign-in. Whatever would give a reader more rows than asked for, or fewer
without a word, is refused: a parameter with no value, a page that is missing, an answer over a limit.

The standard library's HTTP client does the calls (``urllib``, which also follows the machine's proxy settings): no
HTTP package is a dependency of yamlboard, and one connection a page is enough here. Imports nothing of yamlboard but
``refs``, ``flux``, InfluxDB 2's language, and ``neo4j`` and ``arangodb`` (what a ``cypher`` or an ``aql`` request sends
and gets), so that ``schema`` and ``engine`` can import it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import math
import re
import secrets
import socket
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable, Container, Iterable, Iterator, Mapping
from contextlib import suppress
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from functools import lru_cache, partial
from html.entities import codepoint2name
from http.client import HTTPConnection, HTTPException, HTTPResponse
from itertools import islice
from types import ModuleType
from typing import Annotated, Any, Literal, NamedTuple, TypeVar
from urllib.parse import quote, quote_plus, unquote, unquote_plus, urlencode, urljoin, urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError, field_validator, model_validator
from pydantic import Field as F

from yamlboard import arangodb, flux, neo4j, refs, times, yaml_text
from yamlboard.said import Said

log = logging.getLogger("yamlboard")

# Budgets chosen, not measured: nobody has run this on a real API yet.
RETRIES = 3  # more tries after a 429 or a 503
MAX_WAIT = 30  # seconds: a Retry-After over it is an error, not a page that seems stuck
MAX_REDIRECTS = 5
MAX_COLUMNS = 1000  # an object keyed by id would flatten into a column per id
MAX_NAME = 1000  # characters of a column's name: a long key is copied into each column under it
# Rows x columns, the empty ones too: rows that each have other keys are small in JSON and not in memory. Measured
# 2026-12-29 (Python 3.10): at the limit, 10,000 rows x 500 columns took 0.18 GB and 200,000 x 25 0.27 GB.
MAX_CELLS = 5_000_000
# Of one answer, before it is parsed (``_check_marks``): its `,`, `{` and `[`, which its values cannot outnumber, and the
# different names in its objects, each a text of its own in memory. Those marks inside a text count too: they would have
# to be one character in twelve of the 100 MB a source may load. Measured 2026-12-29 (Python 3.10), once parsed: 200,000
# rows x 24 columns are 5 million marks and take 350 MB; the worst shapes found at the limits, objects of one number with
# a point and an object of a million names, take 1.5 GB. One object of 8 million names took 2.2 to 2.4. The answer's
# own text comes on top: 100 MB at most, four times that when it holds an emoji.
MAX_MARKS = 8_000_000
MAX_KEYS = 1_000_000
_LINK_MAX = 16_384  # characters of the Link headers of an answer
_ERROR_BYTES = 65_536  # of a refused request's answer, read for its reason
_TOKEN_BYTES = 1_048_576
_TOKEN_LIFE = 300  # seconds a token is kept when its answer has no expires_in
_REASON_MAX = 200  # characters of an API's own message in an error
_WARNINGS = 5  # of a server's own on one statement, noted
_FAREWELL = 5  # seconds to let go of what the server holds for a request, even after its own time is over

_T = TypeVar("_T")
_sleep = time.sleep  # replaced by the tests

_ENV = refs.REF
# What in a SQL text is not code, and a `$name` in what is. A `'` in an `E'...'` text may be written `\\'`.
_SQL_PARAM = re.compile(r"""(?<!\w)[eE]'(?:[^'\\]|\\.|'')*'|'[^']*'|"[^"]*"|`[^`]*`|\$\$.*?\$\$|--[^\n]*|/\*.*?\*/"""
                        r"""|\$([A-Za-z_][A-Za-z0-9_]*)""", re.DOTALL)
RELATIVE = r"today([+-][0-9]{1,4}d)?( 00:00)?"  # a day of ``Request.dates``, or its first instant
_DATABASE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}")
_BIND = re.compile(r"\\:|:([A-Za-z_]\w*)")  # `:name`, or `\:` for a colon
_HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")
_OWN_HEADERS = {"host", "content-length", "content-type", "transfer-encoding", "connection", "accept-encoding"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_IN_PATH = re.compile(r"[/\\%\x00-\x1f\x7f]")
_SURROGATE = re.compile("[\ud800-\udfff]")  # half of a character: no encoding can carry it
_PATH_SAFE = "!$&'()*+,;=:@-._~"  # what RFC 3986 lets stand in a segment
_SIGN_IN = re.compile("auth|key|token|secret|cookie|credential|passw|signature|session", re.IGNORECASE)  # a header's name
_READER = "reader_"  # schema.READER_PREFIX: the signed-in reader's values
# What a log says in place of a text that can quote a reader's values, for the author of the report.
LEFT_OUT = ("{} left out: {} can quote the reader's values. The reader's page shows it; "
            "`yamlboard sql REPORT -r NAME=VALUE` prints the query, to run by hand")
_READER_SHOWN = "<reader value>"  # as in the run log (engine.call)
SHORT = 4  # characters: replacing a shorter reader's value would garble the text around it
_KNOWN = 6  # characters: a shorter secret is hidden in its own load's messages, not in every other
_QUOTED_MAX = 20_000  # characters of a text of the API's that are looked at: 200 at most are shown
_SEGMENT = 8  # characters: a shorter part of a secret path (`v2`, `api`) is hidden only with the whole path
_IDENTITY = secrets.token_bytes(32)  # of this process alone: an identity says nothing of the secrets behind it


class RestError(ValueError):
    """An API that could not be read, or a request that is refused. The message holds no secret."""


_THEIRS = re.compile("\x02.*?\x03", re.DOTALL)  # the API's own words in a message, until ``_Client.error``


def _theirs(words: str) -> str:
    """The API's words, marked: a log leaves them out when a reader's values were sent (``_Client.error``)."""
    return f"\x02{_CONTROL.sub('', words)}\x03" if words else ""


class SetupError(RestError):
    """Settings that cannot be used as they are, a ``${VAR}`` without a value for instance: nothing was sent."""


class _Quoting(RestError):
    """An error that names something of the answer: ``{}`` in its text, filled where the secrets are known."""

    def __init__(self, text: str, quoted: str):
        super().__init__(text)
        self.quoted = quoted


class _Missing:
    """No value: a path that leads nowhere in an answer, or an optional parameter left empty."""


MISSING = _Missing()


# --- what the author writes -------------------------------------------------------------------------------------


class _Model(BaseModel):
    # hide_input_in_errors: a refused setting may be a secret, and pydantic quotes it
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


@lru_cache(maxsize=2048)
def _pattern(value: str) -> re.Pattern[str]:
    """``value`` however a message may quote it, whatever its case: respaced, encoded for an address (twice too), for
    HTML or JSON, its quotes doubled as in SQL or escaped, in base64."""

    def one(c: str, lead: str) -> str:
        if c.isascii() and c.isalnum():
            return c
        n, name = ord(c), codepoint2name.get(ord(c))
        units = c.encode("utf-16-be", "surrogatepass")
        ways = ["".join(f"%(?:25){{0,3}}{b:02x}" for b in c.encode("utf-8", "surrogatepass")),
                f"&(?:amp;){{0,3}}(?:#0{{0,4}}{n}|#x0{{0,4}}{n:x}{f'|{name}' if name else ''}{'|apos' if c == chr(39) else ''});",
                lead + r"\\{1,4}".join(f"u{units[k:k + 2].hex()}" for k in range(0, len(units), 2)), re.escape(c)]
        return f"(?:{'|'.join(ways)})"

    def loose(run: str, whole: bool) -> str:
        """Spaces, quotes and backslashes in a row, which a message may double, escape or merge: one unit, any of them in
        any number. A repeat for each would be tried in every combination, which never ends. Each text is read in one
        way only, for the same reason: here a backslash is always one, and so it is just after (``lead``). The bare
        one is tried last: it may begin a longer form."""
        kinds = {c for c in run if not c.isspace() and c != "+"} | ({"\\"} if re.search(r"['\"`\\]", run) else set())
        ways, lead = [one(c, r"\\") for c in sorted(kinds, key="\\".__eq__)], r"\\" if kinds else r"\\{1,4}"
        if len(run) > len(re.sub(r"[\s+]", "", run)):
            ways.insert(0, r"\s|\+|%(?:25){0,3}2[0b]|&(?:amp;){0,3}(?:nbsp|plus|#0{0,4}(?:160|32|43)|#x0{0,4}(?:a0|20|2b));"
                           rf"|{lead}u00(?:a0|20|2b)")
        return f"(?:{'|'.join(ways)}){{{len(run) if whole else 1},{min(8 * len(run) + 8, len(run) + 200)}}}"

    def way(text: str) -> str:
        out, before = [], ""
        for part in re.findall(r"[\s+'\"`\\]+|[^\s+'\"`\\]", re.sub(r"\s+", " ", text)):
            if re.match(r"[\s+'\"`\\]", part):
                out.append(loose(part, part == text))
            else:
                after = re.search(r"['\"`\\]", before)  # the unit before has taken the backslashes, but this one's own
                out.append(("" if after or part != "/" else r"(?:\\{1,4}(?=[/%&]))?") + one(part, r"\\" if after else r"\\{1,4}"))
            before = part
        return "".join(out)

    texts = {value, unquote(value), unquote_plus(value)}  # it may be written encoded
    texts |= {unicodedata.normalize(form, t) for t in texts for form in ("NFC", "NFD")}
    ways = [way(t) for t in texts if t]
    raw = value.encode("utf-8", "surrogatepass")
    for before in (0, 1, 2) if len(raw) >= _SEGMENT else (0,):  # in base64, what comes first moves it: `Bearer abc`
        said = base64.b64encode(bytes(before) + raw).decode().rstrip("=")
        said = said[(0, 2, 3)[before]:(before + len(raw)) * 8 // 6 if len(raw) >= _SEGMENT else None]
        ways.append("".join("[+-]" if c == "+" else "[/_]" if c == "/" else c for c in said)
                    + ("[0-9A-Za-z+/_-]?" if (before + len(raw)) % 3 else "") + "={0,2}")
    return re.compile("|".join(sorted(ways, key=len, reverse=True)), re.IGNORECASE)


def hide(text: str, secrets: Mapping[str, str]) -> str:
    """``text`` with each secret replaced by its label, longest first: one that holds another goes whole."""
    for value in sorted(secrets, key=len, reverse=True):
        text = _pattern(value).sub(lambda _, label=secrets[value]: label, text)  # type: ignore[misc]
    return text


# What the last loads signed in with, their tokens included, and what to show in its place: ``engine.redact`` takes it
# out of whatever is said after the load too, by any datasource. So it holds no short or common word (``ApiSource.
# secrets``). The oldest go first.
_HELD: dict[str, str] = {}
_HELD_MAX = 500
_HELD_LOCK = threading.Lock()


def _hold(value: str, label: str) -> None:
    with _HELD_LOCK:
        _HELD.pop(value, None)
        _HELD[value] = label
        while len(_HELD) > _HELD_MAX:
            del _HELD[next(iter(_HELD))]


def held() -> dict[str, str]:
    """The secrets of the last loads, and the label of each."""
    with _HELD_LOCK:
        return dict(_HELD)


def reader_values(params: Mapping[str, Any]) -> list[str]:
    """The signed-in reader's values among ``params``, longest first."""
    values = [v for k, given in params.items() if k.lower().startswith(_READER)
              for v in (given if isinstance(given, list | tuple | set | frozenset) else [given]) if v not in (None, "")]
    return sorted({str(v) for v in values}, key=len, reverse=True)


def quoted(text: str, readers: list[str], short: Iterable[str] = ()) -> str | None:
    """A text of the API's without the ``reader_values``. None when it holds one, or a ``short`` secret, that cannot be
    told from the text around it: it is then not quoted at all."""
    text = text[:_QUOTED_MAX]
    parts = [text]
    for r in readers:
        if len(r) >= SHORT:
            parts = [p for part in parts for p in _pattern(r).split(part)]
    if any(_pattern(v).search(part) for v in (*readers, *short) if v.strip() and len(v) < SHORT for part in parts):
        return None
    return _READER_SHOWN.join(parts)


def _telling(value: str, alone: bool = False) -> bool:
    """Whether a part of an address or a header's value looks like a secret, not like a word another message may hold:
    ``customers``, ``incident_table``, ``v2``. ``alone``: a variable holds nothing else, so two words may be one."""
    def words(part: str) -> bool:
        found = re.split(r"[-_., ]", part)
        return all(re.fullmatch(r"[A-Za-z]?[a-z]{0,15}|[A-Z]{1,16}|[a-z]?[0-9]{1,4}", w) for w in found) and (
            len(found) == 1 or not alone)

    return any(len(part) >= _SEGMENT and not words(part) for part in re.split(r"[/?#&=\\:;]", value))


def _split(url: str) -> tuple[str, str]:
    """An address as written: its host, with a ``${VAR}`` that may hold more, and what follows the first ``/``."""
    url, back = refs.mask(url)  # a ${file:/path} has a / of its own
    host, _, path = (url.partition("://")[2] if "://" in url else url).partition("/")
    return refs.restore(host, back), refs.restore(path, back)


def _past_host(host: str) -> list[str]:
    """The secrets a ``host`` of ``_split`` brings when its ``${VAR}`` holds a longer address: what follows the real host,
    its longer parts alone, and a login."""
    names = _ENV.findall(host)
    if not names:
        return []
    full = _ENV.sub(lambda m: refs.get(m.group(1), "").strip(), host)
    full = full.partition("://")[2] if "://" in full else full
    where = re.split(r"[/?#\\]", full, maxsplit=1)[0]
    after, login = full[len(where):].rstrip("/"), where.rpartition("@")[0]
    parts = [after[1:], *re.split(r"[/?#&=\\]", after)]
    return [v for v in (after if len(after) > 1 else "", login, login.partition(":")[2]) if v] + [
        p for p in parts if len(p) >= _SEGMENT]


def _is_local(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _ascii_host(url: str) -> str:
    """``url`` with its host in ASCII (punycode), as a proxy and a certificate need it."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host.isascii():
        return url
    # Python's codec is the older IDNA: it would send these to another name than a browser does.
    if re.search("[\u00df\u03c2\u200c\u200d]", host):
        raise ValueError("has a host name to write in its xn-- form")
    port = f":{parts.port}" if parts.port is not None else ""
    return parts._replace(netloc=host.encode("idna").decode() + port).geturl()


def _address(url: str, allow_http: bool) -> str:
    """``url``, its host in ASCII, when a request may carry credentials to it. No message quotes it: it may hold a
    secret."""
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
    try:
        url = _ascii_host(url)
    except UnicodeError:
        raise ValueError("is not a valid address") from None
    host = urlsplit(url).hostname or ""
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

    def _texts(self) -> tuple[list[str], list[str]]:
        """The settings that hold a ``${VAR}``: those that name the API, and those that are secret."""
        auth = self.auth.model_dump() if self.auth else {}
        hidden = [v.get_secret_value() for v in (*auth.values(), *self.headers.values()) if isinstance(v, SecretStr)]
        plain = [v for v in (*auth.values(), *self.headers) if isinstance(v, str)]
        for url in (self.api, auth.pop("token_url", "")):  # a token in the path, not the host
            host, path = _split(url)
            plain.append(url)
            hidden += [path, host.rpartition("@")[0]]
        return plain, hidden

    @property
    def secrets(self) -> dict[str, tuple[str, bool]]:
        """Each secret value of the settings: what to show in its place, and whether to hide it in every later message.
        Not when it is short or a common word, which other datasources' errors may hold: it is then hidden in what this
        API says alone."""
        out: dict[str, tuple[str, bool]] = {}

        def add(value: str, label: str, everywhere: bool) -> None:
            if value := value.strip():
                before = out.get(value, (label, False))
                out[value] = before[0], before[1] or everywhere

        def read(text: str) -> list[tuple[str, str]]:
            """The values of a text's variables, and the text's own."""
            found = [(refs.get(name, ""), f"${{{name}}}") for name in _ENV.findall(text)]
            return [*found, (_ENV.sub(lambda m: refs.get(m.group(1), ""), text), "***")]

        auth = self.auth.model_dump() if self.auth else {}
        for given in (v.get_secret_value() for v in auth.values() if isinstance(v, SecretStr)):
            for value, label in read(given):
                add(value, label, len(value) >= _KNOWN)
        for name, given in ((n, v.get_secret_value()) for n, v in self.headers.items()):
            for value, label in read(given):
                # A header written `X-Version: 2` is no secret.
                if _ENV.search(given) or len(value) >= _KNOWN:
                    sure = _SIGN_IN.search(name) is not None
                    for part in {value, value.strip().partition(" ")[2]}:  # `Token abc`
                        add(part, label, len(part) >= _KNOWN if sure else _telling(part, alone=True))
        for url in (self.api, auth.get("token_url", "")):  # a token in the path, not the host
            host, path = _split(url)
            for value, label in read(path)[:-1]:
                add(value, label, _telling(value, alone=True))
            for value in _past_host(host):  # `${URL}` may hold a whole address, its path as secret
                add(value, f"${{{_ENV.findall(host)[0]}}}", _telling(value))
        return out

    def remember(self) -> None:
        """Have ``engine.redact`` take the secrets out of every message to come."""
        for value, (label, everywhere) in self.secrets.items():
            if everywhere:
                _hold(value, label)

    @property
    def identity(self) -> str:
        """Equal for the same settings with the same values of their ``${VAR}``, secrets included: what a cache keys on,
        since the settings' own ``repr`` hides the secrets. It gives none away, and lasts as long as the process."""
        plain, hidden = self._texts()
        values = {name: refs.get(name) for name in sorted(set(_ENV.findall("\n".join(plain + hidden))))}
        said = json.dumps([self.model_dump_json(exclude={"auth", "headers"}), type(self.auth).__name__, plain, hidden, values])
        return hmac.new(_IDENTITY, said.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()

    @classmethod
    def parse(cls, name: str, entry: Any) -> ApiSource:
        """The datasource ``name`` from its YAML; a RestError names what is wrong without quoting any value."""
        try:
            return cls.model_validate(entry)
        except ValidationError as e:
            raise RestError(f"datasource {name!r}: " + "; ".join(
                ": ".join(y for y in (yaml_text.where(x["loc"]), x["msg"].removeprefix("Value error, ")) if y) for x in e.errors())) from None


class _Paging(_Model):
    max_pages: int = F(200, strict=True, ge=1, le=10_000, description="More pages than this is an error")


class _Counted(_Paging):
    into: Literal["query", "body"] = F("query", description="Where the paging values go; a GraphQL request always "
                                                            "puts them in its variables")
    total: str | None = F(None, description="Path in the answer to the number of rows of all the pages: the last page is "
                                            "then known. Without it, pages are read until an empty one")
    total_header: str | None = F(None, description="The same number, from a header such as `X-Total-Count`")

    @model_validator(mode="after")
    def _one_total(self) -> _Counted:
        if self.total is not None and self.total_header is not None:
            raise ValueError("`total` or `total_header`, not both")
        return self


class OffsetPaging(_Counted):
    """Each page asks for ``size`` rows from a row number."""

    type: Literal["offset"] = F(description="`offset`")
    offset: str = F("offset", description="The value that takes the number of rows to skip")
    limit: str = F("limit", description="The value that takes the number of rows of a page")
    size: int = F(100, strict=True, ge=1, description="Rows asked for per page, no more than the API allows")
    hidden_rows: bool = F(False, description=(
        "The total counts rows the account may not read, which the pages leave out (ServiceNow does): fewer rows than "
        "the total is then a warning. Without it, an error"))

    @model_validator(mode="after")
    def _hidden(self) -> OffsetPaging:
        if self.hidden_rows and self.total is None and self.total_header is None:
            raise ValueError("`hidden_rows` needs `total` or `total_header`")
        return self

    @property
    def names(self) -> tuple[str, ...]:
        return self.offset, self.limit


class PagePaging(_Counted):
    """Each page is asked for by its number."""

    type: Literal["page"] = F(description="`page`")
    page: str = F("page", description="The value that takes the page's number")
    first: int = F(1, strict=True, ge=0, description="The first page's number")
    size_param: str | None = F(None, description="The value that takes the number of rows of a page")
    size: int | None = F(None, strict=True, ge=1, description="Rows of a page; needed with `size_param` and with a total")

    @model_validator(mode="after")
    def _size(self) -> PagePaging:
        if self.size is None and (self.size_param or self.total is not None or self.total_header is not None):
            raise ValueError("`size` is needed with `size_param`, `total` or `total_header`")
        return self

    @property
    def names(self) -> tuple[str, ...]:
        return (self.page, *([self.size_param] if self.size_param else []))


class _Linked(_Paging):
    size: int | None = F(None, strict=True, ge=1, description=(
        "Rows the request asks for per page, when it does (it is not sent): a first page this full that says nothing "
        "of a next one is an error, not a warning"))


class NextLinkPaging(_Linked):
    """The answer holds the address of the next page."""

    type: Literal["next_link"] = F(description="`next_link`")
    path: str = F(description="Path in the answer to the next page's address; the last page has none")


class LinkHeaderPaging(_Linked):
    """The ``Link`` header holds the address of the next page (``rel="next"``)."""

    type: Literal["link_header"] = F(description="`link_header`")


class CursorPaging(_Linked):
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
ColumnType = Literal["string", "integer", "number", "decimal", "boolean", "date", "timestamp"]


class Column(_Model):
    """A column read from each row of the answer."""

    path: str = F(min_length=1, description="Path to the value in the row: `assignee.name`, `labels.0`")
    type: ColumnType | None = F(None, description=(
        "What the value is converted to: string, integer, number, decimal, boolean, date or timestamp (UTC when it "
        "gives no zone); an empty text is then NULL, except for a string. `decimal`, `integer` and `string` keep every "
        "digit, `number` about 16. Without it, the value as the answer has it, a number with a point as `number`"))


class Request(_Model):
    """What a source asks of an API datasource. ``:name`` in ``path``, ``query``, ``body``, ``variables`` and ``params``
    is a report parameter's value, encoded; ``\\:`` is a colon."""

    path: str = F("", description="Added to the datasource's address: `/api/now/table/incident`. A parameter fills "
                                  "a segment, never adds one")
    method: Literal["GET", "POST"] | None = F(None, description="`GET`, or `POST` with a `body`, a `graphql` query or "
                                                                  "an InfluxDB one")
    query: dict[str, Any] = F({}, description="The values after the `?`, by name; a list repeats the name")
    body: Any = F(None, description="The JSON sent by a POST")
    graphql: str | None = F(None, description="A GraphQL query, sent by POST; parameters go in `variables`, never in "
                                              "its text")
    variables: dict[str, Any] = F({}, description="The GraphQL query's variables")
    influx_sql: str | None = F(None, description="A query in InfluxDB 3's SQL. Parameters go in `params`, never in its "
                                                 "text, which names them `$name`; the address, the rows' path and the "
                                                 "paging are yamlboard's to set")
    flux: str | None = F(None, description="A query in Flux, for InfluxDB 2. Parameters go in `params`, never in its "
                                           "text, which names them `params.name`; the address and the reading of the "
                                           "answer are yamlboard's to set")
    org: str | None = F(None, description="The InfluxDB 2 organization `flux` runs in")
    cypher: str | None = F(None, min_length=1, description=(
        "A Cypher query, sent to Neo4j's Query API, read-only. Parameters go in `params`, never in its text"))
    aql: str | None = F(None, min_length=1, description=(
        "An AQL query, sent to ArangoDB, read-only. Parameters go in `params`, never in its text"))
    database: str | None = F(None, description="The database read: `influx_sql` needs it; without it, `cypher` reads "
                                                       "`neo4j` and `aql` reads `_system`")
    params: dict[str, Any] = F({}, description=(
        "The values the query names, each used in it, and no other: `site: \":site\"` for `$site` in `influx_sql` and "
        "`cypher`, for `@site` in `aql`, for `params.site` in `flux`. A list goes in `in ($site)` in `influx_sql`, and is a list in the others. A "
        "parameter in `optional` is sent as NULL when the reader gives none; `flux` takes none"))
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
    dates: dict[str, str] = F({}, description=(
        "Days counted from today, in UTC or in the board's `time_zone`, used as parameters are: `{since: today-180d}`, then "
        "`:since`. With ` 00:00`, `today-180d 00:00`, the timestamp of its first instant there, written as `timestamps` says"))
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
            if not all(isinstance(n, str) for n in v):
                raise ValueError("a list of names, each a text")
            if len(set(v)) < len(v):
                raise ValueError("a column is listed twice")
            v = {n: n for n in v}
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
        self._check_statement()
        self._check_paging()
        self._check_influx()
        whole, inside = self._uses()
        for name, day in self.dates.items():
            if not re.fullmatch(r"[A-Za-z_]\w*", name) or name.lower().startswith(_READER):
                raise ValueError(f"dates: {name!r} is not a name (letters, digits and _, a letter first, not {_READER}...)")
            if not re.fullmatch(RELATIVE, day):
                raise ValueError(f"dates: {name!r} is `today`, `today-180d` or `today-180d 00:00`")
        if unused := sorted(set(self.dates) - whole - inside):
            raise ValueError(f"dates: {unused[0]!r} is not used: write :{unused[0]} where it goes")
        for name in self.optional:
            if name.lower().startswith(_READER):
                raise ValueError(f"optional: {name!r} is the signed-in reader's value: without it the request would "
                                 "bring everyone's rows")
            if name in inside or name not in whole:
                raise ValueError(f"optional: {name!r} must be a whole value, `key: :{name}`, to be left out")
        if self.fields is None and (own := sorted(n for n in whole | inside if n.lower().startswith(_READER))):
            raise ValueError(f"fields: required with :{own[0]}. A reader without a value sends no request, and `fields` "
                             "then gives the columns of the empty table")
        return self

    def _check_statement(self) -> None:
        if (server := self.server) is None:
            return
        key, sign = ("cypher", "$") if server is neo4j else ("aql", "@")
        for name in ("path", "method", "query", "body", "graphql", "variables", "influx_sql", "flux", "org", "aql",
                     "records", "error", "paging"):
            if name != key and getattr(self, name):
                raise ValueError(f"`{name}` does not go with `{key}`: yamlboard knows how to ask {server.NAME}")
        if self.database is not None and not _DATABASE.fullmatch(self.database):
            raise ValueError(f"database: {self.database!r} is not a name: letters, digits, `_`, `.` and `-`")
        used = server.parameters(self.statement)
        if idle := sorted(set(self.params) - used):  # Neo4j says nothing of it: the filter it stands for is missing
            raise ValueError(f"params: the query does not use {sign}{idle[0]}")
        if unset := sorted(used - set(self.params)):
            raise ValueError(f"params: no value for {sign}{unset[0]}, which the query uses")

    def _check_values(self) -> None:
        for key, value in self.query.items():
            if any(isinstance(v, dict | list) for v in (value if isinstance(value, list) else [value])):
                raise ValueError(f"query: {key!r} is a value or a list of values")
        for name, value in self.params.items() if self.influx else ():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or "__" in name:
                raise ValueError(f"params: {name!r} is not a name: letters, digits and single _")
            if isinstance(value, dict | list):
                raise ValueError(f"params: {name!r} is one value, or `:name`")  # noqa: TRY004
        for what, value in (("query", self.query), ("body", self.body), ("variables", self.variables),
                            ("params", self.params)):
            for leaf in _leaves(value):
                if leaf is None and what == "query":
                    raise ValueError("query: a name without a value")
                if not isinstance(leaf, str | int | float | date | None):
                    raise ValueError(f"{what}: {type(leaf).__name__} is not a JSON value")  # noqa: TRY004
                if isinstance(leaf, float) and not math.isfinite(leaf):
                    raise ValueError(f"{what}: {leaf} is not a JSON value")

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

    @property
    def influx(self) -> str | None:
        """The key of its InfluxDB query, if it has one."""
        return "influx_sql" if self.influx_sql is not None else "flux" if self.flux is not None else None

    def _check_influx(self) -> None:
        if self.server is not None:
            return
        for key, given, query in (("database", self.database, self.influx_sql), ("org", self.org, self.flux)):
            kind = "flux" if key == "org" else "influx_sql"
            if given is not None and query is None:
                raise ValueError(f"`{key}` goes with `{kind}`" + (", `cypher` or `aql`" if key == "database" else ""))
            if query is not None and not given:
                raise ValueError(f"`{kind}` needs {'an `org`' if key == 'org' else 'a `database`'}")
        kind = self.influx
        if kind is None:
            if self.params:
                raise ValueError("`params` goes with `influx_sql`, `flux`, `cypher` or `aql`")
            return
        if self.influx_sql is not None and self.flux is not None:
            raise ValueError("`flux` does not go with `influx_sql`")
        if not getattr(self, kind).strip():
            raise ValueError(f"{kind}: a query")
        for key in ("path", "query", "body", "graphql", "variables", "records", "error", "paging"):
            if key in self.model_fields_set:
                raise ValueError(f"`{key}` does not go with `{kind}`")
        if self.method == "GET":
            raise ValueError(f"`{kind}` is sent by POST")
        if kind == "flux":
            self._check_flux()
            return
        uses = self.influx_uses
        # InfluxDB runs a query without the condition its author forgot to write, and says nothing of the value left.
        if unused := sorted(set(self.params) - set(uses)):
            raise ValueError(f"params: ${unused[0]} is not in the query")
        if unknown := sorted(set(uses) - set(self.params)):
            raise ValueError(f"influx_sql: ${unknown[0]} is not in `params`")
        for name, value in self.params.items():
            if not (isinstance(value, str) and any(n.lower().startswith(_READER) for n in _names(value))):
                continue
            if not _BIND.fullmatch(value):
                raise ValueError(f"params: {name!r} mixes the signed-in reader's values with a text: they are a list")
            if "list" not in uses[name] or "value" in uses[name]:
                raise ValueError(f"influx_sql: ${name} is a list, the signed-in reader's values: write `in (${name})`")

    def _check_flux(self) -> None:
        if self.timestamps != "iso":
            raise ValueError("`timestamps` does not go with `flux`: a time is sent as a Flux time")
        if self.optional:
            raise ValueError("`optional` does not go with `flux`, which has no empty value: give the parameter a default")
        try:
            uses = flux.parameters(self.flux or "")
        except flux.FluxError as e:
            raise ValueError(f"flux: {e}") from None
        if unused := sorted(set(self.params) - uses):
            raise ValueError(f"params: params.{unused[0]} is not in the query")
        if unknown := sorted(uses - set(self.params)):
            raise ValueError(f"flux: params.{unknown[0]} is not in `params`")
        for name, value in self.params.items():
            if value is None:
                raise ValueError(f"params: {name!r} is empty, and Flux has no empty value")
            if isinstance(value, str) and not _BIND.fullmatch(value) and any(
                    n.lower().startswith(_READER) for n in _names(value)):
                raise ValueError(f"params: {name!r} mixes the signed-in reader's values with a text: they are a list")

    @property
    def influx_uses(self) -> dict[str, set[str]]:
        """The parameters ``influx_sql`` names, and how: ``list`` in ``in ($name)``, ``null`` in ``$name is null``,
        else ``value``."""
        out: dict[str, set[str]] = {}
        text = self.influx_sql or ""
        for m in _SQL_PARAM.finditer(text):
            if m.group(1):
                out.setdefault(m.group(1), set()).add(_sql_use(text, m))
        return out

    def _uses(self) -> tuple[set[str], set[str]]:
        """The parameters used as a whole value, and those used inside a text or the path."""
        whole, inside = set(), set(_names(self.path))
        for text in (x for part in (self.query, self.body, self.variables, self.params) for x in _leaves(part)
                     if isinstance(x, str)):
            m = _BIND.fullmatch(text)
            (whole if m and m.group(1) else inside).update(_names(text))
        return whole, inside

    @property
    def sends(self) -> str:
        """GET or POST."""
        posts = any(given is not None for given in (self.graphql, self.body, self.influx, self.server))
        return self.method or ("POST" if posts else "GET")

    @property
    def server(self) -> ModuleType | None:
        """What knows the database that ``cypher`` or ``aql`` is for; None for any other API."""
        return neo4j if self.cypher is not None else arangodb if self.aql is not None else None

    @property
    def statement(self) -> str:
        return self.cypher or self.aql or ""

    @property
    def goes_to(self) -> str:
        """The path it is sent to, before any value is put in it."""
        if self.server is not None:
            return self.server.path(self.database)
        return {None: self.path, "influx_sql": "/api/v3/query_sql", "flux": "/api/v2/query"}[self.influx]

    @property
    def parameters(self) -> frozenset[str]:
        """The names of the parameters the request uses, ``dates`` left out."""
        whole, inside = self._uses()
        return frozenset(whole | inside) - set(self.dates)

    def days(self, today: date, zone: str | None = None) -> dict[str, date]:
        """The values of ``dates`` on this day of ``zone``, the board's (None: UTC): a day, or its first instant there."""
        out = {}
        for name, given in self.dates.items():
            shift = re.search(r"[+-][0-9]+", given)
            day = today + timedelta(days=int(shift[0]) if shift else 0)
            out[name] = times.day_start(day, zone) if given.endswith("00:00") else day
        return out

    @property
    def in_path(self) -> frozenset[str]:
        """The names of the parameters its path uses."""
        return frozenset(_names(self.path))

    @property
    def columns(self) -> dict[str, str | None] | None:
        """Each column's declared type, known before any row comes; None when the answer decides the columns."""
        return None if self.fields is None else {name: c.type for name, c in self.fields.items()}


def _sql_use(sql: str, m: re.Match[str]) -> str:
    """How the query uses the parameter at ``m`` (``Request.influx_uses``)."""
    if re.search(r"(?<!\w)in\s*\(\s*$", sql[max(0, m.start() - 100):m.start()], re.IGNORECASE) and re.match(
            r"\s*\)", sql[m.end():]):
        return "list"
    return "null" if re.match(r"\s+is\s+(?:not\s+)?null\b", sql[m.end():], re.IGNORECASE) else "value"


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


def _compatible(text: str) -> str:
    """``text`` as a server that folds look-alikes reads it: ``\uff07`` is then a ``'``, and ``\u2474`` is ``(1)``."""
    return unicodedata.normalize("NFKC", text)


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
            if _SURROGATE.search(value):
                raise RestError(f"parameter {name!r} holds half a character: it is not valid text")
            return value
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, datetime):  # a pandas Timestamp too; naive is UTC, as everywhere (times.py)
            utc = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
            style = self.request.timestamps
            if style.startswith("epoch"):
                unit = timedelta(milliseconds=1) if style == "epoch_ms" else timedelta(seconds=1)
                return str((utc - datetime(1970, 1, 1, tzinfo=timezone.utc)) // unit)  # a double loses a millisecond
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
            if isinstance(v, str) and not self.plain.fullmatch(_compatible(text)):
                raise RestError(f"parameter {name!r} holds a character that is not allowed inside a longer text "
                                "(letters, digits, _-.@ and the request's `allow_in_text`)")
            out.append(text)
        return ",".join(out)

    def fill(self, text: str) -> str:
        return _BIND.sub(lambda m: self.inside(m.group(1)) if m.group(1) else ":", text)

    def query(self) -> list[tuple[str, str]]:
        if self.request.org is not None:
            return [("org", self.request.org)]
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

    def json(self, given: Any, dates: bool = False) -> Any:
        """``given`` with its parameters' values: a number stays a number. ``dates``: a date stays one too."""
        if isinstance(given, dict):
            filled = {k: self.json(v, dates) for k, v in given.items()}
            return {k: v for k, v in filled.items() if v is not MISSING}
        if isinstance(given, list):
            return [v for v in (self.json(v, dates) for v in given) if v is not MISSING]
        if isinstance(given, date):  # YAML reads an unquoted day as one
            return given if dates else self.text("", given)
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
            if dates and isinstance(v, date) and (self.request.timestamps == "iso" or not isinstance(v, datetime)):
                return v
            return v if isinstance(v, bool | int | float | Decimal) else text

        value = self.value(name)
        return MISSING if value is MISSING else [one(v) for v in value] if isinstance(value, list) else one(value)

    def influx(self) -> tuple[str, dict[str, Any]]:
        """The InfluxDB 3 query and its parameters. They take no list: `in ($site)` becomes `in ($site__1, $site__2)`,
        so what changes in the text is the author's own name, never a value."""
        sql, params, lists = self.request.influx_sql or "", {}, {}
        for name, given in self.request.params.items():
            value = self.json(given)
            if isinstance(value, list):
                lists[name] = value
                params |= {f"{name}__{n}": v for n, v in enumerate(value, 1)}
            else:
                params[name] = None if value is MISSING else value

        def named(m: re.Match[str]) -> str:
            if (values := lists.get(m.group(1))) is None:
                return m.group(0)
            use = _sql_use(sql, m)
            if use == "value":
                raise RestError(f"${m.group(1)} has several values: write `in (${m.group(1)})` in the query")
            return ", ".join(f"${m.group(1)}__{n}" for n in range(1, len(values) + 1 if use == "list" else 2))

        return _SQL_PARAM.sub(named, sql), params

    def flux(self) -> dict[str, Any]:
        """The Flux query's parameters, as Python values (``flux.literal``)."""
        out = {}
        for name, given in self.request.params.items():
            m = _BIND.fullmatch(given) if isinstance(given, str) else None
            value = self.value(m.group(1)) if m and m.group(1) else self.fill(given) if isinstance(given, str) else given
            for v in value if isinstance(value, list) else [value]:
                self.text(name, v)  # refuses half a character, a number that is not finite, another type
            out[name] = value
        return out

    def body(self, seconds: float = 0) -> Any:
        """What a POST sends, as JSON. ``seconds``: how long the answer is waited for."""
        request = self.request
        if request.graphql is not None:
            return {"query": request.graphql, "variables": self.json(request.variables)}
        if request.influx_sql is not None:
            sql, params = self.influx()
            return {"db": request.database, "q": sql, "params": params, "format": "json"}
        if request.flux is not None:
            try:
                extern = {"extern": flux.extern(self.flux())} if request.params else {}
            except flux.FluxError as e:
                raise RestError(str(e)) from None
            return {"query": request.flux, "type": "flux", **extern,
                    "dialect": {"header": True, "annotations": ["datatype", "group", "default"]}}
        if request.server is not None:
            return self.statement(seconds)
        return self.json(request.body)

    def statement(self, seconds: float) -> dict[str, Any]:
        """The body of a ``cypher`` or ``aql`` request. An optional parameter left empty is null: the query names it all
        the same."""
        params = {name: self.json(v, dates=self.request.cypher is not None) for name, v in self.request.params.items()}
        try:
            return self.request.server.body(  # type: ignore[union-attr]
                self.request.statement, {k: None if v is MISSING else v for k, v in params.items()}, seconds)
        except ValueError as e:
            raise RestError(str(e)) from None

    def path(self) -> str:
        """The path, a parameter's value always within its segment."""
        if self.request.server is not None:
            return self.request.goes_to
        out = []
        for segment in self.request.goes_to.split("/"):
            names = _names(segment)
            for name in names:
                value = self.value(name)
                # Encoded, these would pass a strict server; one that decodes before it splits the path would not
                # see one segment any more.
                if isinstance(value, list) or (isinstance(value, str) and _IN_PATH.search(_compatible(value))):
                    raise RestError(f"parameter {name!r} cannot be part of a path: one value, without / \\ or %")
            if names and segment == f":{names[0]}":
                segment = quote(self.text(names[0], self.value(names[0])), safe="")
            else:
                segment = quote(self.fill(segment), safe=_PATH_SAFE + "%")
            if names and _compatible(unquote(segment)) in (".", ".."):
                raise RestError(f"parameter {names[0]!r} cannot be {unquote(segment)!r} in a path")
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
    """``value`` as JSON, a Decimal as a number with its digits (``json`` cannot write one)."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(str(k), ensure_ascii=False)}: {_json_text(v)}"
                               for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(_json_text, value)) + "]"
    return str(value) if isinstance(value, Decimal) else json.dumps(value, ensure_ascii=False)


_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]{1,6})?")


def _double(value: Any) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError
    return number


def _influx_times(records: list[Any]) -> list[Any]:
    """InfluxDB 3's JSON has no types. ``time`` is the name of its own column of times, always there and in UTC."""
    for row in records:
        if isinstance(row, dict) and isinstance(at := row.get("time"), str) and _INSTANT.fullmatch(at):
            row["time"] = flux.InstantText(at)
    return records


def _plain(value: Any) -> Any:
    """A value whose column has no type: a number with a point as a double, a list as its JSON text."""
    if isinstance(value, flux.InstantText):
        try:
            return _instant(value)
        except (ValueError, OverflowError):
            raise RestError("a time of the answer is no date of the years 1 to 9999") from None
    if isinstance(value, neo4j.Moment):
        try:
            return value.value
        except ValueError:
            raise RestError("a date is outside the years 1 to 9999: give its column the type `string`") from None
    if isinstance(value, Decimal):
        try:
            return _double(value)
        except ValueError:
            raise RestError("a number is too large for a double: give its column a type, `decimal` or `string`") from None
    return _json_text(value) if isinstance(value, dict | list) else value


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
    if kind is None:
        return _plain(value)
    if isinstance(value, dict | list) and kind != "string":
        raise ValueError
    if kind == "string":
        return str(value) if isinstance(value, str) else _json_text(value)
    if isinstance(value, str) and not isinstance(value, neo4j.Moment):
        value = value.strip()
        if value == "":
            return None
    if kind == "boolean":
        known = {"true": True, "1": True, "false": False, "0": False}
        return known[str(value).lower()]
    if isinstance(value, bool):
        raise ValueError  # noqa: TRY004 — one error for a value that does not fit
    if kind in ("integer", "number", "decimal"):
        if isinstance(value, str) and not _NUMBER.fullmatch(value):
            raise ValueError
        if kind == "number":
            return _double(value)
        exact = Decimal(value)
        if exact and not -40 <= exact.as_tuple().exponent <= exact.adjusted() + 40 <= 80:
            raise ValueError  # `1e999999` would be a million digits
        if kind == "decimal":
            return exact
        if int(exact) != exact:
            raise ValueError
        return int(exact)
    if not isinstance(value, str):
        raise ValueError  # noqa: TRY004
    at = value.instant() if isinstance(value, neo4j.Moment) else _instant(value)
    if kind == "timestamp":
        return at
    if at != at.replace(hour=0, minute=0, second=0, microsecond=0):
        raise ValueError  # a time of day would be dropped, or a zone move the day
    return at.date()


_TOO_WIDE = f"the answer has more than {MAX_COLUMNS} columns: choose them with `fields`"


def _flat(value: dict, out: dict[str, Any], names: dict[str, str], prefix: str = "") -> dict[str, Any]:
    """An object's values as columns: ``{a: {b: 1}}`` is ``a_b``, a list its JSON text. ``names`` keeps one text of each
    name for all the rows."""
    for key, v in value.items():
        if len(prefix) + len(key) > MAX_NAME:
            raise RestError(f"a column's name is over {MAX_NAME:,} characters: choose the columns with `fields`")
        name = f"{prefix}{key}"
        if isinstance(v, dict) and v:
            _flat(v, out, names, f"{name}_")
            continue
        name = names.setdefault(name, name)
        if len(out) >= MAX_COLUMNS:
            raise RestError(_TOO_WIDE)
        if name in out:
            raise _Quoting("two values of a row are both named {}: choose the columns with `fields`", name)
        out[name] = None if v == {} else _plain(v)
    return out


def _records(answer: Any, request: Request) -> list[Any]:
    """The answer's rows as the API gives them."""
    found = _at(answer, request.records)
    where = f"`records: {request.records}`" if request.records else "the answer"
    if found is MISSING or found is None:
        raise RestError(f"{where}: nothing there in the answer")
    if isinstance(found, dict):
        found = [found]
    if not isinstance(found, list):
        raise RestError(f"{where}: neither a list nor an object")
    return found


def _rows(records: list[Any], request: Request, already: int, met: set[str],
          names: dict[str, str]) -> list[dict[str, Any]]:
    """The records as rows of the report's columns; ``met`` gathers the columns some record has a value for, ``names``
    those of a request without ``fields``."""
    if (already + len(records)) * len(request.fields or ()) > MAX_CELLS:
        raise RestError(f"more than {MAX_CELLS} values: ask for fewer rows or columns")
    out = []
    for n, item in enumerate(records, already + 1):
        if not isinstance(item, dict):
            item = {"value": item}
        if request.fields is None:
            out.append(_flat(item, {}, names))
            continue
        row = {}
        for name, column in request.fields.items():
            value = _at(item, column.path)
            if value is not MISSING:
                met.add(name)
            try:
                row[name] = _typed(value, column.type)
            except RestError as e:
                raise RestError(f"column {name!r}, row {n}: {e}") from None
            except (ValueError, KeyError, ArithmeticError):
                raise RestError(f"column {name!r}, row {n}: its value is not of type {column.type}") from None
        out.append(row)
    return out


def _same_columns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every row with every column, in the order they first appear."""
    names = dict.fromkeys(k for row in rows for k in row)
    if len(names) > MAX_COLUMNS:
        raise RestError(_TOO_WIDE)
    if len(names) * len(rows) > MAX_CELLS:
        raise RestError(f"more than {MAX_CELLS} values, rows by columns: ask for fewer rows, or choose the columns with "
                        "`fields`")
    if twice := _same_name(names):
        raise _Quoting("two columns are named {}, ignoring case: choose the columns with `fields`", twice)
    return [{k: row.get(k) for k in names} for row in rows]


# --- the calls --------------------------------------------------------------------------------------------------


class _Answer(NamedTuple):
    status: int
    headers: Any
    body: bytes
    url: str


class _Timed(io.RawIOBase):
    """A socket's bytes until a moment, whatever the server sends: a socket's own timeout starts again at each byte."""

    def __init__(self, sock: Any, until: float):
        self.sock, self.until = sock, until
        self.raw = sock.makefile("rb", buffering=0)  # keeps the socket open when urllib lets go of it

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int | None:
        self.sock.settimeout(_until(self.until))
        return self.raw.readinto(buffer)

    def close(self) -> None:
        self.raw.close()
        super().close()


def _until(moment: float) -> float:
    left = moment - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return left


class _Response(HTTPResponse):
    """An answer whose every line has the same end: the status, the headers, a chunk's size, what a proxy says."""

    def __init__(self, until: float, sock: Any, *args: Any, **kwargs: Any):
        super().__init__(sock, *args, **kwargs)
        timed = io.BufferedReader(_Timed(sock, until))
        self.fp.close()
        self.fp = timed


class _Limited:
    """A connection that is over at ``until``: opened, asked and read by then. Only the look-up of the host's name is
    left to the system's own limit."""

    def __init__(self, *args: Any, until: float, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.until = until
        self.response_class = partial(_Response, until)
        self._create_connection = self._dial

    def _dial(self, address: tuple[str, int], timeout: Any = None, source_address: Any = None) -> Any:
        failure: OSError | None = None
        for family, kind, proto, _, where in socket.getaddrinfo(*address, 0, socket.SOCK_STREAM):
            sock = None
            try:
                sock = socket.socket(family, kind, proto)
                sock.settimeout(_until(self.until))
                sock.connect(where)
                sock.settimeout(_until(self.until))  # the TLS handshake's, which counts it as a whole
                return sock
            except OSError as e:
                failure = e
                if sock is not None:
                    sock.close()
        raise failure or OSError("no address")

    def send(self, data: Any) -> None:
        if self.sock is None:
            self.connect()
        for start in range(0, len(data), 16_384):  # over TLS, each of these has the socket's whole timeout
            self.sock.settimeout(_until(self.until))
            super().send(data[start:start + 16_384])


class _Http(_Limited, HTTPConnection):
    pass


def _handlers(until: float) -> list[Any]:
    """urllib's two ways to open an address, on the connections above."""

    class Http(urllib.request.HTTPHandler):
        def http_open(self, request: Any) -> Any:
            return self.do_open(partial(_Http, until=until), request)

    context = _tls()
    from http.client import HTTPSConnection  # absent with ssl, see _tls

    class Https(_Limited, HTTPSConnection):
        def _tunnel(self) -> None:
            super()._tunnel()
            self.sock.settimeout(_until(self.until))  # the TLS handshake's, which follows

    class HttpsHandler(urllib.request.HTTPSHandler):
        def https_open(self, request: Any) -> Any:
            return self.do_open(partial(Https, until=until, context=context), request)

    return [Http, HttpsHandler(context=context)]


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
    parts = urlsplit(_ascii_host(url))
    return parts.scheme, (parts.hostname or "").lower(), parts.port or (443 if parts.scheme == "https" else 80)


# Tokens by what they were asked with (hashed: no secret in a key), shared by the process.
_TOKENS: dict[str, tuple[str, float]] = {}
_TOKEN_LOCKS: dict[str, threading.Lock] = {}


class _Client:
    """One ``fetch``'s calls: the datasource with its ``${VAR}`` replaced, its secrets, its deadline."""

    def __init__(self, source: ApiSource, request: Request, notes: list[str] | None = None):
        self.source, self.notes = source, notes
        self.where = f"{request.sends} {request.goes_to or '/'} on {self._shown(source.api)}"
        self.texts = request.influx_sql is not None  # InfluxDB 3 gives most reasons as a bare text
        source.remember()
        self.secrets = {value: "***" for value in source.secrets}
        self.readers: list[str] = []  # reader_values, when they are known
        self.deadline = time.monotonic() + source.total_timeout
        self.api = self._url("api", source.api).rstrip("/")
        self.auth = source.auth
        # Neo4j answers 202 with the whole result; from any other API, a 202 has nothing yet.
        self.media, self.whole = (("application/json", (200, 201, 203, 204)) if request.cypher is None else
                                  (neo4j.MEDIA, (200, 202)))
        self.headers = {"Accept": self.media if request.flux is None else "application/csv", "User-Agent": "yamlboard"}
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
        return _split(url)[0].rpartition("@")[2] or "the API"

    def _expand(self, name: str, text: str) -> str:
        def sub(m: re.Match[str]) -> str:
            try:
                value = refs.read(m.group(1))
            except ValueError as e:
                raise RestError(f"{name}: {e}") from None
            if m.group(1).startswith(refs.FILE) and value.strip():  # it may have changed since ``source.remember``
                self.secrets.setdefault(value.strip(), "***")
            return value

        out = _ENV.sub(sub, text).strip()  # a secret read from a file often ends with a newline
        if _CONTROL.search(out) or _SURROGATE.search(out):
            raise RestError(f"{name}: holds a control character, or is not valid text")
        return out

    def _secret(self, name: str, text: str) -> str:
        value = self._expand(name, text)
        if value and refs.FILE in text:
            self._hide(value)
        if name.startswith("auth.") and not value:
            raise RestError(f"{name}: is empty")
        try:
            value.encode("latin-1" if name != "auth.password" else "utf-8")
        except UnicodeEncodeError:
            raise RestError(f"{name}: holds a character a header cannot carry") from None
        return value

    def _hide(self, value: str) -> None:
        """A secret the settings do not hold: a token, a Basic header."""
        self.secrets[value] = "***"
        if len(value) >= _KNOWN:
            _hold(value, "***")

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
        """``message`` without a secret; a short one is looked for in the API's words alone (``words``)."""
        return hide(message, {v: label for v, label in self.secrets.items() if len(v) >= SHORT})

    def error(self, message: str) -> RestError:
        """An error as the reader's page shows it, and in ``for_log`` as the log keeps it: the API's words can quote a
        reader's value cut short or changed, which no search finds."""
        message = self.clean(f"{self.where}: {message}")
        error = RestError(message.replace("\x02", "").replace("\x03", ""))
        error.told = True  # type: ignore[attr-defined]
        kept, left = _THEIRS.subn("…", message)
        error.without_data = kept  # type: ignore[attr-defined] — for an answer in JSON (``answers``)
        if self.readers:
            error.for_log = kept + (". " + LEFT_OUT.format("The API's words are", "they") if left else "")  # type: ignore[attr-defined]
        return error

    def words(self, text: str) -> str | None:
        """Something of the answer, to be quoted: no secret, no reader's value; None when it cannot be told."""
        return quoted(self.clean(text[:_QUOTED_MAX]), self.readers, self.secrets)

    def said(self, text: Any) -> str:
        """`: ` and the API's own words, on one line and short, or why they are not given; nothing when it is no text."""
        if not isinstance(text, str) or not text.strip():
            return ""
        text = _CONTROL.sub("", " ".join(text.split()))
        if (words := self.words(text)) is None:
            whose = "setting" if quoted(self.clean(text[:_QUOTED_MAX]), self.readers) is not None else "value of the reader's"
            return f" (its reason holds a short {whose}: left out)"
        return ": " + _theirs(words[:_REASON_MAX]) if words else ""  # cut last: half a secret is not recognised

    def note(self, message: str) -> None:
        """Something the author should look at, in a result that is given all the same. For the log and for ``yamlboard check``:
        the API's own words are left out, as in ``error``, when a reader's values were sent."""
        text = self.clean(f"{self.where}: {message}")
        bare = _THEIRS.sub("…", text)
        if self.readers:
            text, left = _THEIRS.subn("…", text)
            text += ". Its words are left out: they can quote the reader's values" if left else ""
        text = text.replace("\x02", "").replace("\x03", "")
        log.warning("%s", text)
        if self.notes is not None:
            self.notes.append(Said(text, bare=bare))

    def warned(self, server: str, warnings: Iterator[str]) -> None:
        for text in islice(warnings, _WARNINGS):
            self.note(f"{server} warns{self.said(text)}")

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
        handlers: list[Any] = [_AsIs, *_handlers(until)]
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
            _until(until)  # a fast answer that never ends is not waited for either
            chunk = response.read1(65_536)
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
        """The API's own message, when the answer is JSON with one, or a text for an API that says it so; an HTML page
        says nothing here."""
        try:
            data = json.loads(answer.body)
        except (ValueError, RecursionError):
            text = answer.body.decode("utf-8", "replace") if self.texts else ""
            return "" if text.lstrip().startswith("<") else self.said(text)
        for path in ("error.message", "error_description", "errors.0.message", "errorMessage", "message", "detail", "title", "error"):
            if said := self.said(_at(data, path)):
                return said
        return ""

    # sign-in

    def _token(self, refused: str | None = None) -> str:
        """The current token; a new one when it expired or is the one the API just ``refused``."""
        lock = _TOKEN_LOCKS.setdefault(self.key, threading.Lock())  # requests sent together ask for one token
        if not lock.acquire(timeout=self._left()):
            self._left()
            raise self.error("no token: another request is still waiting for the sign-in")
        try:
            token, expires = _TOKENS.get(self.key, ("", 0.0))
            if not token or token == refused or time.monotonic() >= expires:
                _TOKENS.pop(self.key, None)
                token, life = self._new_token()
                _TOKENS[self.key] = token, time.monotonic() + life - min(60, life / 10)
        finally:
            lock.release()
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

    def call(self, method: str, url: str, data: bytes | None, limit: int, page: int,
             ends: Container[int] = ()) -> _Answer:
        """One page, signed in; a redirect is followed on this host only. ``ends``: the statuses that say there is no
        such page, which then comes back without a body."""
        headers = self.headers | ({"Content-Type": self.media} if data is not None else {})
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
            if answer.status in ends:
                return answer._replace(body=b"")
            if answer.status == 206:
                raise self.error(f"answered 206{at}: a part of the answer, which was not asked for")
            if answer.status not in self.whole:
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
    if value is None or len(value) > 100:
        return None
    if re.fullmatch(r"[0-9]{1,9}", value.strip()):
        return float(value)
    try:
        at = parsedate_to_datetime(value)
        at = at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at
        return max(0.0, (at - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


_PARAM = r"\s*;\s*([\w!#$&+.^`|~*-]+)(?:\s*=\s*(?:\"([^\"]*)\"|([^\s\";,]*)))?"
_LINK = re.compile(rf"<([^<>]*)>((?:{re.sub(r'[(](?![?])', '(?:', _PARAM)})*)")
_LINK_PARAM = re.compile(_PARAM)


def _next_in_header(values: list[str]) -> str | None:
    """The address of ``rel="next"`` in Link headers."""
    text = ", ".join(values)
    if len(text) > _LINK_MAX:
        raise RestError(f"its Link header is over {_LINK_MAX} characters")
    for link, params in _LINK.findall(text):
        rels = [quoted or bare for name, quoted, bare in _LINK_PARAM.findall(params) if name.lower() == "rel"]
        if rels and "next" in rels[0].lower().split():  # RFC 8288: the first counts
            return link
    return None


# --- the pages --------------------------------------------------------------------------------------------------


def fetch(source: ApiSource, request: Request, params: Mapping[str, Any], *, max_rows: int, max_bytes: int,
          notes: list[str] | None = None) -> list[dict[str, Any]]:
    """The rows ``request`` gets from ``source``, every page of them.

    ``params`` are the report's parameters as Python values (a naive datetime is UTC), a signed-in reader's as lists.
    ``max_bytes`` counts all the pages, decompressed. A limit that is reached, a page that fails and a paging that
    does not end raise ``RestError``: what comes back is the whole result.

    ``notes`` receives what the author should look at though the rows are given, such as a paging that may be wrong; the
    log has it too, as a warning.
    """
    try:
        client = _Client(source, request, notes)
    except RestError as e:
        raise SetupError(str(e)) from None
    client.readers = reader_values(params)
    try:
        return _fetch(client, request, params, max_rows, max_bytes)
    except _Quoting as e:
        name = client.words(e.quoted)
        raise client.error(str(e).replace("{}", "alike" if name is None else _theirs(repr(name)))) from None
    except RestError as e:
        raise (e if getattr(e, "told", False) else client.error(str(e))) from None
    except Exception as e:  # noqa: BLE001 — a caller handles one error, and this one's text may hold a secret
        raise client.error(f"the answer could not be read ({type(e).__name__})") from None


def written(request: Request) -> str:
    """The request as its author wrote it, for the log: ``:name`` where a value goes."""
    lines = [f"{request.sends} {request.goes_to or '/'}"]
    lines += [f"{key} = {json.dumps(value, ensure_ascii=False, default=str)}" for key, value in request.query.items()]
    if request.graphql is not None:
        lines += [request.graphql.strip(), json.dumps(request.variables, ensure_ascii=False, default=str)]
    elif request.influx_sql is not None:
        lines += [f"database = {request.database}", request.influx_sql.strip(),
                  json.dumps(request.params, ensure_ascii=False, default=str)]
    elif request.flux is not None:
        lines += [f"org = {request.org}", request.flux.strip(),
                  f"params = {json.dumps(request.params, ensure_ascii=False, default=str)}"]
    elif request.server is not None:
        lines += [request.statement.strip(), json.dumps(request.params, ensure_ascii=False, default=str)]
    elif request.body is not None:
        lines.append(json.dumps(request.body, ensure_ascii=False, default=str))
    return "\n".join(lines)


def preview(request: Request, params: Mapping[str, Any]) -> str:
    """The first page's request with its values, as it would be sent but for the paging's own; nothing is sent."""
    values = _Values(request, params)
    query = values.query()
    lines = [f"{request.sends} {values.path() or '/'}" + (f"?{_encoded(query)}" if query else "")]
    if request.graphql is not None:
        lines += [request.graphql.strip(), _json_text(values.json(request.variables))]
    elif request.influx_sql is not None:
        sql, params = values.influx()
        lines += [f"database = {request.database}", sql.strip(), _json_text(params)]
    elif request.flux is not None:
        lines += [request.flux.strip(), f"params = {json.dumps(values.flux(), ensure_ascii=False, default=str)}"]
    elif request.server is not None:
        lines += [request.statement.strip(), _json_text(values.statement(0)[request.server.PARAMS])]
    elif request.body is not None:
        lines.append(_json_text(values.json(request.body)))
    return "\n".join(lines)


def _encoded(query: list[tuple[str, str]]) -> str:
    return urlencode(query, quote_via=quote, safe="")


def _fetch(client: _Client, request: Request, params: Mapping[str, Any], max_rows: int,
           max_bytes: int) -> list[dict[str, Any]]:
    start = time.monotonic()
    pages = _Pages(client, request, _Values(request, params), max_rows, max_bytes)
    rows: list[dict[str, Any]] = []
    met: set[str] = set()
    names: dict[str, str] = {}
    for records in pages.read():
        try:
            rows += _rows(records, request, len(rows), met, names)
        except RecursionError:
            raise RestError("the answer is nested too deeply") from None
    rows = _same_columns(rows)
    if rows and (never := [n for n in request.fields or () if n not in met]):
        client.note(f"no row has a value for {', '.join(map(repr, never))}: check the paths in `fields`")
    # No value of a parameter: it may be the reader's own (engine.run masks those too).
    log.info("%s: %d rows, %d requests, %d bytes in %.3f s", client.where, len(rows), pages.requests, pages.bytes,
             time.monotonic() - start)
    return rows


def _keys(records: list[Any]) -> set[str]:
    return {_json_text(r) for r in records}


# A client error for a page after the last: there is none. Not one about the account, the time or the number of requests.
_NO_SUCH_PAGE = frozenset(range(400, 500)) - {401, 403, 408, 429}


class _Pages:
    """The pages of one request, in order, checked against each other: the whole list, or an error."""

    def __init__(self, client: _Client, request: Request, values: _Values, max_rows: int, max_bytes: int):
        self.client, self.request, self.paging = client, request, request.paging
        self.max_rows, self.max_bytes = max_rows, max_bytes
        self.path, self.query = values.path(), values.query()
        self.body = values.body(client.source.timeout)
        self.requests = self.bytes = 0
        self.page = self.count = 0

    def read(self) -> Iterator[list[Any]]:
        if self.request.aql is not None:
            yield from self._batches()
        elif self.paging is None:
            answer, _, records = self._next({})
            yield records
            if _next_in_header(answer.headers.get_all("Link") or []):
                self.client.note("the answer has a next page (its Link header says so), and `paging` is not set: only the "
                                 "first page is read")
        elif isinstance(self.paging, OffsetPaging | PagePaging):
            yield from self._counted(self.paging)
        else:
            yield from self._linked(self.paging)

    # one page

    def _ask(self, sent: dict[str, Any], link: str | None = None, ends: Container[int] = (),
             after: int = 0) -> tuple[_Answer, Any]:
        """The answer to the request with the paging values ``sent``, or at the address ``link``."""
        query, body, request = self.query, self.body, self.request
        if sent and request.graphql is not None:
            body = {**body, "variables": {**body["variables"], **sent}}
        elif sent and self.paging.into == "body":
            body = {**body, **sent}
        elif sent:
            query = query + [(k, str(v)) for k, v in sent.items()]
        url = link or self.client.api + self.path + (
            f"?{_encoded(query)}" if query else "")
        data = _json_text(body).encode() if request.sends == "POST" and body is not None else None
        answer = self.client.call(request.sends, url, data, self.max_bytes - self.bytes, self.page + after, ends)
        self.requests += 1
        self.bytes += len(answer.body)
        if request.flux is not None:
            return answer, _tables(self.client, answer, self.max_rows)
        return answer, _parsed(self.client, answer, request)

    def _next(self, sent: dict[str, Any], link: str | None = None, before: list[Any] | None = None,
              ends: Container[int] = ()) -> tuple[_Answer, Any, list[Any]]:
        """The next page: its answer, its content and its rows as the API gives them."""
        self.page += 1
        if self.paging is not None and self.page > self.paging.max_pages:
            raise RestError(f"more than {self.paging.max_pages} pages (`max_pages`)")
        answer, content = self._ask(sent, link, ends)
        try:
            records = [] if content is MISSING else _records(content, self.request)
        except RestError as e:
            raise RestError(f"{self._where()}{e}") from None
        if self.request.influx_sql is not None:
            if isinstance(content, dict):  # its rows are always a list: this is a message, not a row
                raise RestError(f"{self._where()}the answer is an object, not a list of rows")
            records = _influx_times(records)
        if records and records == before:
            raise RestError(f"pages {self.page - 1} and {self.page} hold the same rows: the API ignores the paging values, "
                            "or gives its last page again (`total` then says where to stop). If they are different "
                            "rows, ask for a column that tells them apart")
        self.count += len(records)
        self._check_rows(self.count)
        return answer, content, records

    def _check_rows(self, count: int) -> None:
        if count > self.max_rows:
            raise RestError(f"more than {self.max_rows:,} rows: ask for fewer, have the API add them up, or raise the "
                            "source's `max_rows`")

    def _where(self) -> str:
        return f"page {self.page}: " if self.page > 1 else ""

    # an ArangoDB query's batches

    def _batches(self) -> Iterator[list[Any]]:
        """In a transaction that can only read (``arangodb``), ended whatever happens."""
        client, database = self.client, self.request.database
        cursor: str | None = None
        transaction = _read(arangodb.begun, self._exchange("POST", arangodb.transaction(database), arangodb.READ_ONLY))
        client.headers = client.headers | {arangodb.IN_TRANSACTION: transaction}
        try:
            content = self._exchange("POST", self.path, self.body)
            while True:
                self.page += 1
                if self.page == 1:
                    client.warned(arangodb.NAME, arangodb.warnings(content))
                got = _read(arangodb.batch, content)
                cursor = got.cursor
                self._check_rows(got.total)
                self.count += len(got.rows)
                yield got.rows
                if cursor is None:
                    break
                content = self._exchange("POST", f"{self.path}/{got.next}")
            if self.count != got.total:
                raise RestError(f"{self.count} rows where the server counts {got.total}")
        finally:
            # The cursor first: the server waits seconds for it before it says that the transaction is in use.
            for path in (f"{self.path}/{cursor}" if cursor else None, arangodb.transaction(database, transaction)):
                with suppress(RestError):  # the server lets go of both by itself, within a minute
                    if path is not None:
                        client.deadline = time.monotonic() + _FAREWELL  # each its own: a slow one must not cost the other
                        client.call("DELETE", client.api + path, None, _ERROR_BYTES, 1)

    def _exchange(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else _json_text(body).encode()
        answer = self.client.call(method, self.client.api + path, data, self.max_bytes - self.bytes, self.page + 1)
        self.requests += 1
        self.bytes += len(answer.body)
        return _parsed(self.client, answer, self.request)

    # pages asked for by a number

    def _counted(self, paging: OffsetPaging | PagePaging) -> Iterator[list[Any]]:
        known = paging.total is not None or paging.total_header is not None
        yield from self._to_total(paging) if known else self._to_empty(paging)

    def _sent(self, paging: OffsetPaging | PagePaging, offset: int) -> dict[str, Any]:
        if isinstance(paging, OffsetPaging):
            return {paging.offset: offset, paging.limit: paging.size}
        size = {paging.size_param: paging.size} if paging.size_param else {}
        return {paging.page: paging.first + self.page} | size

    def _check_size(self, paging: OffsetPaging | PagePaging, records: list[Any]) -> None:
        if paging.size and len(records) > paging.size:
            raise RestError(f"{self._where()}{len(records)} rows where {paging.size} were asked for: the API ignores the "
                            "paging values")

    def _to_empty(self, paging: OffsetPaging | PagePaging) -> Iterator[list[Any]]:
        """No total: until a page is empty. A page shorter than asked for is the last, or the API caps its pages: the
        next offset follows the rows received, which reads both whole."""
        offset, cap, before = 0, paging.size, None
        capped = full = False
        while True:
            # Some APIs answer that a page after the last is not found.
            answer, _, records = self._next(self._sent(paging, offset), before=before,
                                            ends=(404, 416) if before else ())
            self._check_size(paging, records)
            if not records:
                if answer.status >= 400 and not full:
                    self.client.note(f"page {self.page} is not found (it answered {answer.status}): the {self.count} rows "
                                     "before it are read as the whole list. Check `paging`")
                return
            full = full or not paging.size or len(records) >= paging.size
            if before is not None and cap and len(before) < cap:  # rows after a short page
                if capped or isinstance(paging, PagePaging):
                    raise RestError(f"page {self.page - 1} had fewer than {cap} rows, yet page {self.page} has some: rows "
                                    "may be missing. Lower `size` to what the API allows, or give `total`")
                capped, cap = True, len(before)
            # Not a cap but rows left out of the pages: the offsets then overlap, or the lengths differ.
            if capped and (len(records) > cap or _keys(records) & _keys(before)):
                raise RestError(f"{self._where()}the pages' lengths vary: the API leaves rows out of them. Give `total` "
                                "with `hidden_rows: true`")
            yield records
            before = records
            offset += len(records)

    def _to_total(self, paging: OffsetPaging | PagePaging) -> Iterator[list[Any]]:
        """Until the total is read, and no further."""
        size = paging.size or 0  # the schema asks for it with a total
        hidden = isinstance(paging, OffsetPaging) and paging.hidden_rows
        before: list[Any] | None = None
        total: int | None = None
        probe: tuple[int, set[str]] | None = None
        probed = False  # a probe has found rows, and they were in the pages
        while True:
            offset = self.page * size
            answer, content, records = self._next(self._sent(paging, offset), before=before)
            self._check_size(paging, records)
            now = self._total(paging, answer, content)
            if total is not None and now < total:
                raise RestError(f"{self._where()}the total went from {total} to {now}: rows were deleted while they were "
                                "read, and others may have been missed. Try again")
            if total is not None and now > total:
                self.client.note(f"the total went from {total} to {now} while the pages were read: a row may be missing "
                                 "or there twice")
            total = now
            if self.count > total:
                raise RestError(f"{self.count} rows where the API counts {total}: that is not the number of rows of all the "
                                "pages, or the API ignores the paging values")
            yield records
            if probe is not None and probe[1]:
                self._check_probe(probe, before or [], records)
                probed = True
            probe = None
            if hidden and not probed and 0 < len(records) < min(size, total - offset):
                # Rows the account may not read, or a page the API cuts shorter than asked for? What follows the
                # rows received is then in no page: asked for, at each short page until an answer has rows to compare.
                _, content = self._ask(self._sent(paging, offset + len(records)))
                found = [] if content is MISSING else _records(content, self.request)
                probe = len(records), _keys(found) - _keys(records)
            before = records
            if self.page * size < total:
                continue
            if probe is not None and probe[1]:
                self._check_probe(probe, [], [])
            if self.count < total:
                message = f"{self.count} rows where the API counts {total}"
                if not hidden:
                    raise RestError(f"{message}: lower `size` to what it allows" + (
                        ", or set `hidden_rows: true` if the account may not read them all"
                        if isinstance(paging, OffsetPaging) else ""))
                self.client.note(message)
            if records and (len(records) == size or (self.page == 1 and self.count == total)):
                self._check_end(paging, records, offset + len(records), total)
            return

    def _check_end(self, paging: OffsetPaging | PagePaging, last: list[Any], offset: int, total: int) -> None:
        """Ask for what follows the last page. A total that is the page's own count, or a ceiling, looks like any other:
        only a next page can tell."""
        answer, content = self._ask(self._sent(paging, offset), ends=_NO_SUCH_PAGE, after=1)
        try:
            more = [] if content is MISSING else _records(content, self.request)
        except RestError:
            more = []  # an answer without the list: some say so that there is no such page
        if more and more == last:
            # A full page: an API that ignores the paging values looks the same, but for a total that agrees.
            if len(last) == paging.size and self.count != total:
                raise RestError(f"pages {self.page} and {self.page + 1} hold the same {len(more)} rows: the API ignores the "
                                "paging values, or gives its last page again. In the second case, take another `size`, "
                                "one that does not divide the number of rows")
            self.client.note(f"the API gives the same {len(more)} rows again for the page after the last: they are read "
                             "once" + (". Check that there are no other rows: an API that ignores the paging values looks "
                                       "the same" if len(last) == paging.size else ""))
        elif more:
            raise RestError(f"the API counts {total} rows, yet there are more after them: that is not the number of rows of "
                            "all the pages")
        elif answer.status >= 400 and answer.status not in (404, 416):
            self.client.note(f"the page after the last answered {answer.status}: the list is read as ending at {total} rows, "
                             "as the API counts them. Check that it does not stop counting there")

    @staticmethod
    def _check_probe(probe: tuple[int, set[str]], *pages: list[Any]) -> None:
        if probe[1] - _keys([r for page in pages for r in page]):
            raise RestError(f"the API gives at most {probe[0]} rows a page, or a row changed while the pages were read: try "
                            "again, and lower `size` if the error stays, or rows are missing")

    def _total(self, paging: OffsetPaging | PagePaging, answer: _Answer, content: Any) -> int:
        found = _at(content, paging.total) if paging.total is not None else answer.headers.get(paging.total_header)
        if not isinstance(found, bool) and re.fullmatch(r"[0-9]{1,18}", str(found).strip()):
            return int(found)
        raise RestError(f"{self._where()}no number of rows at `{paging.total or paging.total_header}`: the last page is "
                        "unknown")

    # pages the API leads to

    def _linked(self, paging: NextLinkPaging | LinkHeaderPaging | CursorPaging) -> Iterator[list[Any]]:
        sent: dict[str, Any] = {}
        link: str | None = None
        before: list[Any] | None = None
        seen: set[str] = set()
        while True:
            answer, content, before = self._next(sent, link, before)
            yield before
            if isinstance(paging, CursorPaging):
                target = self._cursor(paging, content)
            else:
                target = (self._link(answer) if isinstance(paging, LinkHeaderPaging) else _at(content, paging.path))
            if target is MISSING and self.page == 1 and before:
                self._no_trace(paging, len(before))
            if target is MISSING or target is None or target == "":
                return
            if isinstance(paging, CursorPaging):
                sent, key = {paging.param: target}, str(target)
            else:
                if not isinstance(target, str):
                    raise RestError(f"{self._where()}`path: {paging.path}` is not an address")
                link = key = self.client.follow(target, answer.url, "the next page")
                seen.add(answer.url)
            if key in seen:
                raise RestError(f"page {self.page} leads back to a page already read: the paging never ends")
            seen.add(key)

    def _link(self, answer: _Answer) -> Any:
        """The next page's address, None when the header names none, MISSING without a header."""
        headers = answer.headers.get_all("Link")
        return _next_in_header(headers) if headers else MISSING

    def _cursor(self, paging: CursorPaging, content: Any) -> Any:
        more = None if paging.more is None else _at(content, paging.more)
        if paging.more is not None and not isinstance(more, bool):
            raise RestError(f"{self._where()}`more: {paging.more}` is not true or false in the answer")
        if more is False:
            return None
        token = _at(content, paging.cursor)
        if more is True and (token is MISSING or token is None or token == ""):
            raise RestError(f"{self._where()}more pages, but no cursor at `{paging.cursor}`")
        if isinstance(token, bool | dict | list):
            raise RestError(f"{self._where()}`cursor: {paging.cursor}` is not a text or a number")
        return token

    def _no_trace(self, paging: NextLinkPaging | LinkHeaderPaging | CursorPaging, rows: int) -> None:
        """The first page says nothing of a next one, not even that there is none: a wrong path looks like this."""
        what = ("no Link header" if isinstance(paging, LinkHeaderPaging) else
                f"nothing at `{paging.path if isinstance(paging, NextLinkPaging) else paging.cursor}`")
        if paging.size and rows >= paging.size:
            raise RestError(f"the first page is full ({rows} rows) and has {what}: whether there are others is unknown. "
                            "Check `paging`")
        self.client.note(f"the first page has {what}: it is read as the only one. Check `paging`"
                         + ("" if paging.size else ", and give its `size` so that a full page is an error"))


class _NotFinite(ValueError):
    """NaN or Infinity, which some writers put in JSON."""


def _not_finite(_: str) -> None:
    raise _NotFinite


def _whole_text(value: Any) -> Any:
    """``value`` with each half character replaced (U+FFFD): an API that cut a text in the middle of an emoji leaves one,
    and no database takes it."""
    if isinstance(value, dict):
        return {_whole_text(k): _whole_text(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_whole_text(v) for v in value]
    return _SURROGATE.sub("\ufffd", value) if isinstance(value, str) else value


def _check_marks(text: str) -> None:
    """Refuse an answer that would fill the memory once parsed, before it is."""
    if sum(map(text.count, ",{[")) > MAX_MARKS:
        raise RestError(f"the answer holds more than {MAX_MARKS:,} values: ask for fewer rows or columns, or for smaller "
                        "pages")
    if text.count(":") <= MAX_KEYS:
        return
    names: set[str] = set()
    for start in range(0, len(text), 1_000_000):  # one cut in two between pieces counts as another
        piece = text[start:start + 1_000_000]
        names.update(_NAME.findall(piece.replace("\\\\", "").replace('\\"', "") if "\\" in piece else piece))
        if len(names) > MAX_KEYS:
            raise RestError(f"the answer's objects have more than {MAX_KEYS:,} different names: ask for a list of rows, or "
                            "for smaller pages")


_NAME = re.compile(r'"([^"]*)"\s*:')


def _parsed(client: _Client, answer: _Answer, request: Request) -> Any:
    """The page's JSON, numbers with their digits, MISSING for a 204; an error the API reports in it is raised."""
    if answer.status == 204 or answer.status >= 400:  # one of `ends`: no such page
        return MISSING
    try:
        # As json.loads does with bytes, which lets half characters through, written as they are or as `\\ud800`.
        text = answer.body.decode(json.detect_encoding(answer.body), "surrogatepass")
        _check_marks(text)
        content = json.loads(text, parse_float=Decimal, parse_constant=_not_finite)
        if _SURROGATE.search(text) or re.search(r"\\u[dD][89a-fA-F]", text):
            content = _whole_text(content)
    except RestError:
        raise
    except _NotFinite:
        raise RestError("the answer holds NaN or Infinity, which is not a value") from None
    except (ValueError, ArithmeticError, RecursionError):
        kind = client.words((answer.headers.get_content_type() or "").lower()) or "of another type"
        raise RestError("the answer is not JSON" + (f" ({_theirs(kind)})" if "json" not in kind else "")) from None
    path = request.error or ("errors" if request.graphql is not None or request.cypher is not None else None)
    if path is not None:
        found = _at(content, path)
        if found is not MISSING and found not in (None, "", [], {}, False):
            first = found[0] if isinstance(found, list) else found
            text = _at(first, "message") if isinstance(first, dict) else first
            raise RestError(f"the API reports an error{client.said(text)}")
    if request.cypher is not None:
        client.warned(neo4j.NAME, neo4j.warnings(content))
        return _read(neo4j.rows, content)
    return content


def _tables(client: _Client, answer: _Answer, max_rows: int) -> list[dict[str, Any]]:
    """The rows of a Flux answer; one more than allowed is enough to refuse them."""
    try:
        text = answer.body.decode("utf-8")
        if text.count(",") > MAX_MARKS:
            raise RestError(f"the answer holds more than {MAX_MARKS:,} values: ask for fewer rows or columns")
        return list(flux.records(text, max_rows + 1))
    except flux.ServerError as e:
        raise RestError(f"{e}{client.said(e.said)}") from None
    except UnicodeDecodeError:
        raise RestError("the answer is not UTF-8 text") from None
    except flux.FluxError as e:
        kind = client.words((answer.headers.get_content_type() or "").lower())
        raise RestError(str(e) + (f" ({_theirs(kind)})" if kind and "csv" not in kind else "")) from None


def _read(what: Callable[[Any], _T], content: Any) -> _T:
    """``what`` a database's module makes of an answer; its errors quote nothing of it."""
    try:
        return what(content)
    except RecursionError:
        raise RestError("the answer is nested too deeply") from None
    except ValueError as e:
        raise RestError(str(e)) from None
