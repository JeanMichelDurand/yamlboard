"""What *Save* in the dev app does to ``datasources.yml``: the connection the report was written on gets a line there,
so ``yamlboard run`` finds it.

An entry is never changed, only added at the end, and a password typed in the connection is never written: ``${VAR}``
stands for it. Pure but for ``add``, which writes the file: no Streamlit.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import duckdb
import yaml
from sqlalchemy import make_url

from yamlboard import refs, yaml_text
from yamlboard.discover import _UNQUOTES_DATABASE, _sqlite_url
from yamlboard.engine import (
    _ENV,
    SECRET_KEY,
    SECRET_VALUE,
    _misread_password,
    _placeholders,
    _restore,
    error_text,
    expand_env,
    read_datasources,
)
from yamlboard.schema import DATASOURCES_FILE

MEMORY = "duckdb:///:memory:"
MAX_ENTRIES, MAX_READ = 5000, 300  # the files and folders looked at for other reports, the YAML files read
# One ``key=value;`` of an ODBC string: a value in braces can hold a ``;``.
_PAIR = re.compile(r"(\s*([^;={}]+?)\s*=\s*)(\{(?:[^}]|\}\})*\}|[^;]*?)(\s*(?:;|\Z))|(\s*;)")
# What is written of it: any other key's value becomes a variable, as drivers have many names for a secret.
_HARMLESS = frozenset(("driver", "server", "servername", "failover_partner", "address", "addr",
                       "network address", "data source", "dsn", "filedsn",
                       "database", "initial catalog", "uid", "user id", "user", "port", "encrypt", "authentication",
                       "trustservercertificate", "trusted_connection", "integrated security", "applicationintent",
                       "multisubnetfailover", "app", "application name", "wsid", "connection timeout", "login timeout",
                       "logintimeout", "timeout", "mars_connection", "tds_version", "hostnameincertificate",
                       "columnencryption", "language", "charset", "clientcharset"))
_DATASOURCE = re.compile(r"""^datasource:[ \t]*("[^"\n]*"|'[^'\n]*'|[^\s#]+)""", re.MULTILINE)
_ID = re.compile(r"^id:[^\n]*(?:\n|\Z)", re.MULTILINE)


@dataclass(frozen=True)
class Change:
    """What to write. ``name``: the entry that holds the connection. ``line``: what to add for it, None when it is
    there. ``variables``: the ``${VAR}`` put in place of the secrets typed in, with their values as the URL takes them (percent-encoded)."""

    path: Path
    name: str
    line: str | None = None
    variables: tuple[tuple[str, str], ...] = ()


def nearest(report: Path) -> Path | None:
    """The first ``datasources.yml`` in the report's folder or above it."""
    return next((f for d in report.parents if (f := d / DATASOURCES_FILE).is_file()), None)


def file_for(report: Path, given: str | None) -> Path:
    """The file for a report saved at ``report``: ``given`` (``yamlboard dev --datasources``), else the nearest, else a
    new one beside it."""
    return Path(given) if given else nearest(report) or report.with_name(DATASOURCES_FILE)


def _others_on_default(folder: Path, report: Path) -> bool:
    """Whether another report of ``folder`` reads the datasource ``default``. Yes when the folder is too large to tell."""
    seen = read = 0
    for where, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith((".", "node_modules"))]
        seen += len(dirs) + len(files)
        if seen > MAX_ENTRIES:
            return True
        for f in (Path(where) / n for n in files if n.endswith((".yml", ".yaml"))):
            if f == report:
                continue
            if (read := read + 1) > MAX_READ:
                return True
            try:
                data = yaml.safe_load(f.read_text(encoding="utf-8"))
            except (OSError, ValueError, yaml.YAMLError):
                continue
            if isinstance(data, dict) and "sql" in data and not data.get("sources") and (
                    data.get("datasource", "default") == "default"):
                return True
    return False


def _values(value: Any) -> list[str]:
    """A query parameter's values: SQLAlchemy gives a tuple for one given twice."""
    return [value] if isinstance(value, str) else [str(v) for v in value]


def _is_secret(key: str, value: Any) -> bool:
    return key != "odbc_connect" and bool(SECRET_KEY.search(key) or any(map(SECRET_VALUE.search, _values(value))))


def _pairs(odbc: str) -> list[re.Match[str]] | None:
    """An ODBC string's settings; None when it is not made of ``key=value;`` alone."""
    found, at = [], 0
    while at < len(odbc):
        if not (m := _PAIR.match(odbc, at)):
            return None
        found.append(m)
        at = m.end()
    return found


def _harmless(odbc: str) -> Any:
    """What tells an ODBC string from another: the settings that are written as they are."""
    pairs = _pairs(odbc)
    return odbc if pairs is None else tuple((k, m[3]) for m in pairs if m[2] and (k := m[2].lower()) in _HARMLESS)


def absolute(url: str) -> str:
    """``url`` with the whole path of the database file it names: a relative one is read from the directory yamlboard
    is started in, so elsewhere it is missing, or another file of the same name. Kept as written: ``~``, a path that
    starts with a ``${VAR}``, no file of this machine (in memory, MotherDuck, ``s3://``)."""
    m = re.match(r"((?:duckdb|sqlite|excel)(?:\+\w+)?:///)(file:)?([^?]*)", url)
    if not m or not m[3] or m[3].startswith((":", "/", "~", "$")) or os.path.isabs(m[3]) or (
            re.match(r"[A-Za-z][\w+.-]+:", m[3])):
        return url
    name = re.sub(r"^(\./+)+", "", m[3])  # a ``..`` stays: what it follows may be a link
    if m[2]:
        here = _sqlite_url(os.getcwd()).removeprefix("sqlite:///file:").partition("?")[0]
        path = f"{here.rstrip('/')}/{name}"
    else:
        here = os.getcwd()
        path = os.path.join(quote(here, safe="/:\\") if _UNQUOTES_DATABASE else here, name)
    return url if "?" in path else f"{m[1]}{m[2] or ''}{path}{url[m.end():]}"


def _parts(url: str) -> tuple[Any, dict[str, str]]:
    """What tells one connection from another, without its passwords nor how DuckDB opens the file; and its MotherDuck
    token when its value is known, as it says whose account it is."""
    full = refs.expand(absolute(url), value=lambda name: refs.get(name, "ybvar" + re.sub(r"\W", "_", name)))
    try:
        u = make_url(full)
    except Exception:  # noqa: BLE001 — unparsable (a ${PORT} that is not set): compared as written
        return url, {}
    database = u.database
    if database and u.get_backend_name() in ("duckdb", "sqlite", "excel") and not database.startswith((":", "file:", "md:")):
        # The file it opens. The system follows a link before the ``..`` after it, where SQLAlchemy, for a plain SQLite
        # path, and DuckDB 2 take ``lnk/..`` out as text.
        kind = u.get_backend_name()
        if kind == "sqlite" or (kind == "duckdb" and int(duckdb.__version__.split(".")[0]) >= 2):
            database = os.path.abspath(database)
        if kind != "sqlite":
            database = os.path.realpath(database)
    query, tokens = [], {}
    for key, value in sorted(u.query.items()):
        if key.lower() == "motherduck_token":
            if "ybvar" not in (v := " ".join(_values(value))):
                tokens[key] = v
        elif key != "access_mode" and not _is_secret(key, value):
            query.append((key, tuple(_harmless(v) if key == "odbc_connect" else v for v in _values(value))))
    return (u.drivername, u.username, u.host, u.port, database, tuple(query)), tokens


def _same(a: str, b: str) -> bool:
    (one, known), (two, other) = _parts(a), _parts(b)
    return one == two and all(known[k] == other[k] for k in known.keys() & other.keys())


def without_secrets(url: str, name: str, used: Collection[str] = ()) -> tuple[str, tuple[tuple[str, str], ...]]:
    """``url`` with ``${VAR}`` in place of each secret typed in it, and those variables, none of ``used``.
    ``ValueError``: it cannot be read, so what it holds is unknown."""
    tokens, back = _placeholders(url)
    if _misread_password(tokens):
        raise ValueError("its URL has an '@' or a '/' that may belong to its password: write them %40 and %2F")
    try:
        u = make_url(tokens)
    except Exception:  # noqa: BLE001 — the message must not quote the URL
        raise ValueError("its URL cannot be read, so it may hold a password") from None
    prefix = re.sub(r"\W+", "_", name, flags=re.ASCII).strip("_").upper() or "DB"
    if prefix[0].isdigit():
        prefix = f"DB_{prefix}"
    found: dict[str, str] = {}

    def variable(suffix: str, value: str) -> str:
        base = f"{prefix}_{re.sub(r'[^A-Z0-9]+', '_', suffix.upper())}"
        var = _free(base, {*used, *found})
        found[var] = quote(_restore(value, back), safe="${}")  # a URL takes the value as it is
        token = f"ybvar{len(back)}x{var}"
        back[token] = f"${{{var}}}"
        return token

    def typed(value: str) -> bool:
        written = _restore(value, back)
        return bool(value) and not _ENV.fullmatch(written) and not _ENV.fullmatch(written[1:-1])  # {${VAR}}, in ODBC

    def odbc(value: str) -> str:
        """Its secrets out, its server left to be read; all of it out when it cannot be."""
        if (pairs := _pairs(value)) is None:
            return variable("odbc_connect", value)
        return "".join(m[0] if not m[2] or m[2].lower() in _HARMLESS or not typed(m[3]) else
                       m[1] + variable("password" if m[2].lower() in ("pwd", "password") else m[2], m[3]) + m[4]
                       for m in pairs)

    if typed(password := str(u.password or "")):
        u = u.set(password=variable("password", password))
    for key, value in u.query.items():
        if key == "odbc_connect":
            new = [odbc(v) for v in _values(value)]
        elif _is_secret(key, value):
            new = [variable(key, v) if typed(v) else v for v in _values(value)]
        else:
            continue
        if new != _values(value):
            u = u.update_query_dict({key: new})
    if not found:
        return url, ()
    return _restore(u.render_as_string(hide_password=False), back), tuple(found.items())


def works(change: Change, url: str) -> bool:
    """Whether the line written connects as ``url`` does, with the variables this process has."""
    try:
        written = yaml.safe_load(change.line or "")[change.name]
        return make_url(expand_env(written)) == make_url(expand_env(absolute(url)))
    except Exception:  # noqa: BLE001 — a variable not set, or whose value breaks the URL
        return False


def _free(base: str, taken: Collection[str]) -> str:
    return next(n for i in range(1, len(taken) + 2) if (n := base if i == 1 else f"{base}_{i}") not in taken)


def _key(name: str) -> str:
    try:
        plain = re.fullmatch(r"[\w.-]+", name) and yaml.safe_load(f"{name}: x") == {name: "x"}
    except yaml.YAMLError:
        plain = False
    return name if plain else json.dumps(name, ensure_ascii=False)


def plan(path: Path, name: str, url: str, report: Path | None = None) -> Change:
    """What ``path`` needs for a report that names ``name`` and runs on ``url``. The connection may be there under
    another name; a ``name`` that is another connection is left as it is, and a free one is taken. With no file, a
    report that names none runs on an in-memory DuckDB: a new file keeps that for the other reports than ``report``.
    ``ValueError``: the file cannot be read, or ``url`` must not be written."""
    if path.exists():
        entries = read_datasources(path)[0]
    else:
        entries = {"default": MEMORY} if _others_on_default(path.parent, report or path) else {}
    there = [n for n, u in entries.items() if isinstance(u, str) and _same(u, url)]  # an API has no URL
    if there and path.exists():
        return Change(path, name if name in there else there[0])
    if name in entries:
        name = _free(re.split(r"[+:]", url, maxsplit=1)[0], entries)
    written, variables = without_secrets(absolute(url), name, _ENV.findall(path.read_text(encoding="utf-8")) if path.exists() else ())
    line = f"{_key(name)}: {json.dumps(written, ensure_ascii=False)}\n"
    if entries and not path.exists():
        line = f'default: "{MEMORY}"\n{line}'
    return Change(path, name, line, variables)


def unreadable(error: Exception) -> str:
    """Why ``plan`` or ``add`` refused, to show: of a YAML error, the reason and the line (``yaml_text``), never PyYAML's own,
    which quotes the file and so a password."""
    why = error.__cause__
    if isinstance(why, yaml.YAMLError):
        return f"it is not valid YAML: {why}" if isinstance(why, yaml_text.BadYaml) else "it is not valid YAML"
    return error_text(error)


def appended(old: str, line: str) -> str:
    """What to add at the end of the file that holds ``old`` for it to have ``line``. ``ValueError``: the file is written
    in a way that takes no such line (``{a: b}`` on one line)."""
    newline = "\r\n" if "\r\n" in old else "\n"
    text = (newline if old and not old.endswith("\n") else "") + line.replace("\n", newline)
    try:
        before, after = yaml.safe_load(old) or {}, yaml.safe_load(old + text)
    except yaml.YAMLError:
        before = after = None
    if not isinstance(after, dict) or after != before | yaml.safe_load(line):
        raise ValueError("a line cannot be added at its end")
    return text


def add(change: Change) -> None:
    """Write the line at the end of the file, the rest of it untouched. ``ValueError``: see ``appended``."""
    if change.line is None:
        return
    old = change.path.read_bytes().decode("utf-8") if change.path.exists() else ""
    text = appended(old, change.line)
    with change.path.open("ab") as f:
        f.write(text.encode("utf-8"))


def renamed(report: str, name: str) -> str | None:
    """The report's YAML reading the datasource ``name``, its comments kept; None when that cannot be done safely."""
    value = _key(name)
    new, done = _DATASOURCE.subn(lambda _: f"datasource: {value}", report, count=1)
    if not done:
        new, done = _ID.subn(lambda m: f"{m.group().rstrip()}\ndatasource: {value}\n", report, count=1)
    try:
        return new if done and yaml.safe_load(new) == yaml.safe_load(report) | {"datasource": name} else None
    except yaml.YAMLError:
        return None
