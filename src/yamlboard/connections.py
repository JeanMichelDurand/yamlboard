"""A datasource described by its fields: which ones each database has, and the URL they make. The screen that asks for
them is ``datasource_form``; ``dev_datasources`` writes the line.

No password goes in: the author names the variable, or the file, that holds it. What looks like a login typed in another
field is refused, and never quoted. No Streamlit.
"""

from __future__ import annotations

import contextlib
import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.util import find_spec
from typing import Any

from sqlalchemy import URL, make_url

from yamlboard import discover, refs
from yamlboard.dev_datasources import absolute, without_secrets
from yamlboard.engine import SECRET_VALUE
from yamlboard.i18n import known, mark, tr

VARIABLE, FILE, NONE = "variable", "file", "none"  # where the password is


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    default: str = ""
    example: str = ""
    required: bool = False
    help: str = ""
    options: tuple[str, ...] = ()  # to choose from; none: typed


@dataclass(frozen=True)
class Kind:
    """A database: its fields, and the driver it needs."""

    name: str
    scheme: str
    fields: tuple[Field, ...]
    modules: tuple[str, ...] = ()  # what must be importable
    extra: str = ""  # of yamlboard, which brings them
    secret: str = mark("Password")  # "": this one has none
    login: str = ""  # the user's name when it is always the same one


HOST = Field("host", mark("Host"), example="db.example.com", required=True, help=mark("The server's name or address, alone"))
USER = Field("user", mark("User"), example="reporting", required=True,
             help=mark("An account that can only read is enough, and safer"))


def _port(default: str) -> Field:
    return Field("port", mark("Port"), default)


def _database(label: str = mark("Database"), example: str = "warehouse", **more: Any) -> Field:
    return Field("database", label, example=example, **more)


def _path(example: str) -> Field:
    return Field("path", mark("File"), example=example, required=True, help=mark("Its path on the machine that runs the board"))


KINDS: tuple[Kind, ...] = (
    Kind("PostgreSQL", "postgresql+psycopg", (HOST, _port("5432"), _database(required=True), USER, Field(
        "sslmode", mark("Encryption"), options=("", "require", "verify-full"),
        help=mark("Empty: the driver's own choice, which uses it when the server offers it"))), ("psycopg",), "postgres"),
    Kind("MySQL", "mysql+pymysql", (HOST, _port("3306"), _database(required=True), USER), ("pymysql",), "mariadb"),
    Kind("MariaDB", "mariadb+pymysql", (HOST, _port("3306"), _database(required=True), USER), ("pymysql",), "mariadb"),
    Kind("SQL Server", "mssql+pyodbc", (HOST, _port("1433"), _database(required=True), USER, Field(
        "driver", mark("ODBC driver"), "ODBC Driver 18 for SQL Server", required=True,
        help=mark("Microsoft's driver, installed on the machine that runs the board"))), ("pyodbc",), "mssql"),
    Kind("Oracle", "oracle+oracledb", (HOST, _port("1521"), Field("service_name", mark("Service name"), example="ORCLPDB1",
                                                                 required=True), USER), ("oracledb",), "oracle"),
    Kind("Snowflake", "snowflake", (
        Field("host", mark("Account"), example="myorg-myaccount", required=True), _database(example="SALES"),
        Field("schema", mark("Schema"), example="PUBLIC"), Field("warehouse", mark("Warehouse"), example="REPORTING_WH"),
        Field("role", mark("Role"), example="REPORTER"), USER), ("snowflake.sqlalchemy",), "snowflake"),
    Kind("Databricks", "databricks", (
        Field("host", mark("Host"), example="adb-1234567890123456.7.azuredatabricks.net", required=True, help=HOST.help),
        Field("http_path", mark("HTTP path"), example="/sql/1.0/warehouses/abcdef1234567890", required=True,
              help=mark("In the SQL warehouse's connection details")),
        Field("catalog", mark("Catalog"), example="sales"), Field("schema", mark("Schema"), example="reporting")),
        ("databricks.sqlalchemy",), "databricks", mark("Access token"), "token"),
    Kind("BigQuery", "bigquery", (
        Field("host", mark("Project"), example="my-project", required=True), _database(mark("Dataset"), "sales"),
        Field("credentials_path", mark("Service account's key file"), example="/secrets/reporting-sa.json",
              help=mark("Its path on the machine that runs the board. Empty: that machine's own Google sign-in"))),
        ("sqlalchemy_bigquery",), "bigquery", ""),
    Kind("Amazon Redshift", "redshift+redshift_connector", (HOST, _port("5439"), _database(example="dev", required=True), USER),
         ("redshift_connector", "sqlalchemy_redshift"), "redshift"),
    Kind("ClickHouse", "clickhousedb", (HOST, _port("8123"), _database(example="sales"), USER, Field(
        "secure", mark("Encryption"), options=("", "true"), help=mark("ClickHouse Cloud: true, on port 8443"))),
        ("clickhouse_connect",), "clickhouse"),
    Kind("Trino", "trino", (HOST, _port("443"), Field("database", mark("Catalog"), example="hive", required=True),
                            Field("schema", mark("Schema"), example="sales"), USER), ("trino",), "trino"),
    Kind("DuckDB", "duckdb", (_path("/data/warehouse.duckdb"),), secret=""),
    Kind("SQLite", "sqlite", (_path("/data/app.sqlite"),), secret=""),
    Kind("Excel", "excel", (_path("/data/sales.xlsx"),), secret=""),
)
BY_NAME = {k.name: k for k in KINDS}
_OPTIONS = ("sslmode", "driver", "service_name", "warehouse", "role", "http_path", "catalog", "credentials_path", "secure")
_VARIABLE = re.compile(r"[A-Z_][A-Z0-9_]*")  # in capitals: a password typed there by mistake is mostly refused
_NOT_A_HOST = re.compile(r"[\s/@?#:\\\[\]]")


def _bare(host: str) -> str:
    """A whole ``[IPv6]`` without its brackets, which the URL puts back; anything else as it is."""
    if host.startswith("[") and host.endswith("]") and "%" not in host:
        with contextlib.suppress(ValueError):
            return str(ipaddress.IPv6Address(host[1:-1]))
    return host


class Wrong(ValueError):
    """A field to correct: the message names it, and never quotes what was typed, which may be a password."""


def missing_driver(kind: Kind) -> str | None:
    """How to install what this database needs and Python does not find; None: it is there."""
    def there(module: str) -> bool:
        try:
            return find_spec(module) is not None
        except ModuleNotFoundError:  # its parent package
            return False

    return None if all(map(there, kind.modules)) else f"pip install 'yamlboard[{kind.extra}]'"


def variable_for(name: str, kind: Kind) -> str:
    """The variable proposed for the secret of the datasource ``name``."""
    base = re.sub(r"\W+", "_", name, flags=re.ASCII).strip("_").upper() or "DB"
    return (f"DB_{base}" if base[0].isdigit() else base) + ("_TOKEN" if kind.login == "token" else "_PASSWORD")


def reference(where: str, what: str) -> str:
    """``${VAR}`` or ``${file:/path}``, for the secret ``where`` it is; empty without one."""
    what = what.strip()
    if where == NONE:
        return ""
    if where == VARIABLE:
        if not _VARIABLE.fullmatch(what):
            raise Wrong(tr("The variable's name has capital letters, digits and `_` only, and does not start with a digit. Write its "
                           "name, not the password."))
        return f"${{{what}}}"
    if not os.path.isabs(what) or not refs.REF.fullmatch(f"${{file:{what}}}"):
        raise Wrong(tr("Write the whole path of the secret's file."))
    return f"${{file:{what}}}"


def is_set(reference_: str) -> bool:
    """Whether the variable or the file has a value here; the value goes no further."""
    try:
        return bool(refs.read(reference_[2:-1]))
    except ValueError:
        return False


def _checked(kind: Kind, values: Mapping[str, str]) -> dict[str, str]:
    out = {}
    for f in kind.fields:
        value = (values.get(f.key) or "").strip()
        label = known(f.label)
        if f.required and not value:
            raise Wrong(tr("{field}: to fill in.", field=label))
        plain = refs.REF.sub("x", value)
        if f is HOST and (bare := _bare(value)) != value:
            out[f.key] = bare
            continue
        if f.key == "host" and _NOT_A_HOST.search(plain):
            raise Wrong(tr("{field}: the name alone, without an address around it, a user or a password. An IPv6 address takes brackets: `[::1]`.", field=label))
        if f.key == "port" and value and not re.fullmatch(r"\d{1,5}", value):  # nor a variable: SQLAlchemy reads a number
            raise Wrong(tr("{field}: a number.", field=label))
        if (f.key == "user" and ":" in plain) or (f.key != "path" and SECRET_VALUE.search(plain)):
            raise Wrong(tr("{field}: it looks like it holds a password. Only the variable or the file does.", field=label))
        if any(ord(c) < 32 for c in value):
            raise Wrong(tr("{field}: one line of text.", field=label))
        out[f.key] = value
    return out


def url_of(kind: Kind, values: Mapping[str, str], secret: str = "") -> str:
    """The SQLAlchemy URL the fields make, each one encoded as a URL needs; ``secret``: a ``reference``. ``Wrong``: a
    field to correct."""
    given = _checked(kind, values)
    if "path" in given:
        return _file_url(kind, given["path"])
    if not kind.secret:
        secret = ""
    masked: dict[str, str] = {}
    back: dict[str, str] = {}
    for key, value in {**given, "secret": secret}.items():  # a ``${VAR}`` is kept as written in any field
        text, found = refs.mask(value)
        for token, ref in found.items():
            unique = f"{token}x{len(back)}"
            text, back[unique] = text.replace(token, unique), ref
        masked[key] = text
    port = masked.get("port")
    database = "/".join(v for v in (masked.get("database"), masked.get("schema") if kind.name != "Databricks" else "") if v)
    query = {k: masked[k] for k in (*_OPTIONS, *(("schema",) if kind.name == "Databricks" else ())) if masked.get(k)}
    url = URL.create(kind.scheme, kind.login or masked.get("user") or None, masked["secret"] or None, masked["host"],
                     int(port) if port else None, database or None, query)
    text = url.render_as_string(hide_password=False)
    if make_url(text) != url:
        raise Wrong(tr("These fields do not make an address: write this datasource in the file."))
    text = refs.restore(text, back)
    if without_secrets(text, "x")[1]:  # whatever the fields let through
        raise Wrong(tr("One of the fields holds a password. Only the variable or the file does."))
    return text


def _file_url(kind: Kind, path: str) -> str:
    path = os.path.expanduser(path)
    if "://" in path or (kind.name != "SQLite" and re.search(r"[?#%]", refs.REF.sub("x", path))):
        raise Wrong(tr("{field}: a path, not an address.", field=known(mark("File"))))
    if kind.name == "SQLite":
        return discover._sqlite_url(os.path.abspath(path))
    return absolute(f"duckdb:///{path}?access_mode=read_only" if kind.name == "DuckDB" else f"excel:///{path}")


def kind_of(url: str) -> str:
    """The database of a datasource written in the file, by the name the form gives it; else its scheme."""
    scheme = re.split(r"[+:]", url, maxsplit=1)[0]
    return next((k.name for k in KINDS if re.split(r"\+", k.scheme)[0] == scheme), scheme)
