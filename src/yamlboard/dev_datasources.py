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

import yaml
from sqlalchemy import make_url

from yamlboard.engine import _ENV, _placeholders, _restore, read_datasources
from yamlboard.schema import DATASOURCES_FILE

MEMORY = "duckdb:///:memory:"
# A query parameter that holds a secret, by its name, or by an ODBC string's password in its value.
_SECRET_KEY = re.compile(r"pass(word|wd|phrase|code)?$|pwd$|token$|secret$|(api|access|private|account)_?key$|"
                         r"credentials_(base64|info)$", re.IGNORECASE)
_SECRET_VALUE = re.compile(r"(pwd|password)\s*=", re.IGNORECASE)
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


def file_for(report: Path, given: str | None, opened: str | None) -> Path:
    """The file for a report saved at ``report``: ``yamlboard dev --datasources``'s, else the nearest, else a new one
    beside it. ``given`` is what ``cli._dev`` passes on, which is the nearest to ``opened`` (its ``--yaml``) without
    the option: a report saved in another folder has its own."""
    if given and not (opened and nearest(Path(opened)) == Path(given)):
        return Path(given)
    return nearest(report) or report.with_name(DATASOURCES_FILE)


def _is_secret(key: str, value: str) -> bool:
    return bool(_SECRET_KEY.search(key) or _SECRET_VALUE.search(value))


def _same(url: str) -> Any:
    """What tells one connection from another: not its password, nor how DuckDB opens the file."""
    full = _ENV.sub(lambda m: os.environ.get(m.group(1), f"ybvar{m.group(1)}"), url)
    try:
        u = make_url(full)
    except Exception:  # noqa: BLE001 — unparsable (a ${PORT} that is not set): compared as written
        return url
    database = u.database
    if database and u.get_backend_name() in ("duckdb", "sqlite", "excel") and not database.startswith((":", "file:")):
        database = os.path.abspath(database)
    query = {k: v for k, v in u.query.items() if k != "access_mode" and not _is_secret(k, str(v))}
    return u.drivername, u.username, u.host, u.port, database, tuple(sorted(query.items()))


def without_secrets(url: str, name: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    """``url`` with ``${VAR}`` in place of each secret typed in it, and those variables. ``ValueError``: it cannot be
    read, so what it holds is unknown."""
    tokens, back = _placeholders(url)
    try:
        u = make_url(tokens)
    except Exception:  # noqa: BLE001 — the message must not quote the URL
        raise ValueError("its URL cannot be read, so it may hold a password") from None
    prefix = re.sub(r"\W+", "_", name, flags=re.ASCII).strip("_").upper() or "DB"
    if prefix[0].isdigit():
        prefix = f"DB_{prefix}"
    found: dict[str, str] = {}

    def variable(suffix: str, value: str) -> str:
        var = f"{prefix}_{re.sub(r'[^A-Z0-9]+', '_', suffix.upper())}"
        found[var] = quote(_restore(value, back), safe="${}")  # a URL takes the value as it is
        token = f"ybvar{len(back)}x{var}"
        back[token] = f"${{{var}}}"
        return token

    def typed(value: str) -> bool:
        return bool(value) and not _ENV.fullmatch(_restore(value, back))

    if typed(password := str(u.password or "")):
        u = u.set(password=variable("password", password))
    for key, value in u.query.items():
        if isinstance(value, str) and _is_secret(key, value) and typed(value):
            u = u.update_query_dict({key: variable(key, value)})
    if not found:
        return url, ()
    return _restore(u.render_as_string(hide_password=False), back), tuple(found.items())


def _free(url: str, taken: Collection[str]) -> str:
    base = re.split(r"[+:]", url, maxsplit=1)[0]
    return next(n for i in range(1, len(taken) + 2) if (n := base if i == 1 else f"{base}_{i}") not in taken)


def _key(name: str) -> str:
    try:
        plain = re.fullmatch(r"[\w.-]+", name) and yaml.safe_load(f"{name}: x") == {name: "x"}
    except yaml.YAMLError:
        plain = False
    return name if plain else json.dumps(name, ensure_ascii=False)


def plan(path: Path, name: str, url: str) -> Change:
    """What ``path`` needs for a report that names ``name`` and runs on ``url``. The connection may be there under
    another name; a ``name`` that is another connection is left as it is, and a free one is taken.
    ``ValueError``: the file cannot be read, or ``url`` must not be written."""
    entries = read_datasources(path)[0] if path.exists() else {}
    wanted = _same(url)
    there = [n for n, u in entries.items() if _same(u) == wanted]
    if there:
        return Change(path, name if name in there else there[0])
    if name in entries:
        name = _free(url, entries)
    written, variables = without_secrets(url, name)
    line = f"{_key(name)}: {json.dumps(written, ensure_ascii=False)}\n"
    if not path.exists() and name != "default":  # without a file, a report that names none runs on this
        line = f'default: "{MEMORY}"\n{line}'
    return Change(path, name, line, variables)


def add(change: Change) -> None:
    """Write the line at the end of the file, the rest of it untouched. ``ValueError``: the file is written in a way
    that takes no such line (``{a: b}`` on one line)."""
    if change.line is None:
        return
    old = change.path.read_bytes().decode("utf-8") if change.path.exists() else ""
    newline = "\r\n" if "\r\n" in old else "\n"
    text = (newline if old and not old.endswith("\n") else "") + change.line.replace("\n", newline)
    try:
        before, after = yaml.safe_load(old) or {}, yaml.safe_load(old + text)
    except yaml.YAMLError:
        before = after = None
    if not isinstance(after, dict) or after != before | yaml.safe_load(change.line):
        raise ValueError("a line cannot be added at its end")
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
