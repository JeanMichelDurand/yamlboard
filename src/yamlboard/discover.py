"""Discover a database and draft a report: its tables and columns, a test query, then the report YAML.

The dev app (``yamlboard dev``) is built on it; it is usable as a library too. Every statement goes
through ``engine.run``, which rolls back (ClickHouse and Trino commit each one), and those written here only read. The drafted report is a
starting point: its permissions follow the column types (see ``draft_field``), not what users of the
report should be allowed to do, so review them before publishing the file.
"""

from __future__ import annotations

import datetime as dt
import os
import re
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode

import pandas as pd
import yaml
from sqlalchemy import Engine, make_url

from yamlboard import refs, times
from yamlboard.charts import PALETTE
from yamlboard.dialects import Dialect
from yamlboard.engine import dialect_of, run
from yamlboard.query import Statement, expanded
from yamlboard.schema import Aggregation, AggregationDef, FieldDef, FieldType, custom_measures, sql_binds

PREVIEW_ROWS = 100
MAX_PREVIEW_ROWS = 10_000
SYSTEM_SCHEMAS = Dialect.system_schemas  # DuckDB's and PostgreSQL's; each dialect has its own


# --- connection -------------------------------------------------------------


def to_url(conn: str) -> str:
    """A SQLAlchemy URL from what a user types: a SQLAlchemy URL, a JDBC URL or a DuckDB file path.

    ``jdbc:postgresql://host:5432/db?user=u&password=p`` -> ``postgresql+psycopg://u:p@host:5432/db``;
    ``jdbc:duckdb:/data/w.duckdb`` -> ``duckdb:////data/w.duckdb?access_mode=read_only`` (``jdbc:duckdb:``
    alone is in memory); ``data/w.duckdb`` -> ``duckdb:///data/w.duckdb?access_mode=read_only``. A ``.db``,
    ``.sqlite`` or ``.sqlite3`` file that starts with SQLite's header is SQLite:
    ``app.db`` -> ``sqlite:///file:app.db?mode=ro&uri=true``. A workbook is Excel:
    ``book.xlsx`` -> ``excel:///book.xlsx``, ``/data/book.xlsx`` -> ``excel:////data/book.xlsx``. A file given this way opens read-only; a
    SQLAlchemy URL is kept as written. ``${VAR}`` is kept for ``engine.expand_env``.
    """
    conn = conn.strip()
    if not conn:
        raise ValueError("empty connection")
    lower = conn.lower()
    if lower.startswith("jdbc:duckdb:"):
        return _duckdb_file(conn[len("jdbc:duckdb:"):])
    if lower.startswith(("jdbc:postgresql:", "jdbc:postgres:")):
        return _jdbc_postgres(conn)
    if lower.startswith("jdbc:"):
        raise ValueError(f"unsupported JDBC URL {re.match(r'jdbc:[a-z0-9]*', lower)[0]!r}: use jdbc:postgresql or jdbc:duckdb, "
                         "or a SQLAlchemy URL")
    if "://" in conn:
        return conn
    if lower.endswith((".xlsx", ".xlsm")):
        return f"excel:///{conn}"  # a workbook: a table per sheet (``engine``)
    if conn.endswith((".db", ".sqlite", ".sqlite3")) and _is_sqlite(os.path.expanduser(conn)):
        return _sqlite_url(os.path.expanduser(conn))
    if conn.endswith((".duckdb", ".db", ".ddb")) or conn == ":memory:":
        return _duckdb_file(conn)
    raise ValueError("not a connection: write `scheme://user:password@host:port/database`, or the path of a DuckDB, SQLite or "
                     "Excel file. What was given is not shown here, as it could hold a password")


SQLITE_HEADER = b"SQLite format 3\x00"  # the first 16 bytes of every SQLite database file


def _is_sqlite(path: str) -> bool:
    """The file starts with SQLite's header. A missing or unreadable file is not SQLite: DuckDB reports it."""
    try:
        with open(path, "rb") as f:
            return f.read(len(SQLITE_HEADER)) == SQLITE_HEADER
    except OSError:
        return False


def _sqlite_url(path: str) -> str:
    """A read-only SQLAlchemy URL for the SQLite file at ``path``. SQLite reads the name as a URI (``uri=true``):
    ``?``, ``#`` and ``%`` are quoted, a Windows path becomes ``/C:/dir/a.db`` (``//server/share/a.db`` for a share).
    Quoted twice where SQLAlchemy unquotes the URL's database part before SQLite sees it (2.1), once where it
    does not (2.0, the newest on Python 3.10)."""
    if os.sep == "\\" or re.match(r"[A-Za-z]:\\", path) or path.startswith("\\\\"):  # else a name's own \\
        path = path.replace("\\", "/")
    if re.match(r"[A-Za-z]:/", path):
        path = "/" + path
    elif path.startswith("//"):  # \\server\share: SQLite reads file://server as a host name it refuses
        path = "//" + path
    quoted = quote(path, safe="/:")
    if _UNQUOTES_DATABASE:
        quoted = quote(quoted, safe="/:")
    return f"sqlite:///file:{quoted}?mode=ro&uri=true"


_UNQUOTES_DATABASE = make_url("sqlite:///%41").database == "A"  # SQLAlchemy 2.1 does, 2.0 does not


def _duckdb_file(path: str) -> str:
    if path in ("", ":memory:"):
        return "duckdb:///:memory:"
    return f"duckdb:///{path}?access_mode=read_only"


def _jdbc_postgres(conn: str) -> str:
    rest = conn.split(":", 2)[2]                       # //host:port/db?query
    if not rest.startswith("//"):
        raise ValueError("a PostgreSQL JDBC URL is jdbc:postgresql://host[:port]/database")
    location, _, query = rest[2:].partition("?")
    options = dict(parse_qsl(query, keep_blank_values=True))
    user, password = options.pop("user", ""), options.pop("password", "")
    safe = "${}"                                       # keep ${VAR} readable for expand_env
    (user, a), (password, b) = refs.mask(user), refs.mask(password)
    auth = refs.restore(quote(user, safe=safe), a) + (":" + refs.restore(quote(password, safe=safe), b) if password else "")
    url = f"postgresql+psycopg://{auth + '@' if auth else ''}{location}"
    return url + ("?" + urlencode(options) if options else "")


# --- schema -----------------------------------------------------------------


def tables(engine: Engine) -> pd.DataFrame:
    """Every table and view the connection can see: ``schema``, ``table``, ``type`` (table or view)."""
    return run(engine, Statement(dialect_of(engine).tables_sql(), {}))


def columns(engine: Engine, schema: str, table: str) -> pd.DataFrame:
    """A table's columns in order: ``column``, ``type`` (the database's own name), ``nullable``."""
    df = run(engine, Statement(dialect_of(engine).columns_sql(), {"schema": schema, "table": table}))
    return df.assign(nullable=df["nullable"].astype(bool))


def select_all(engine: Engine, schema: str, table: str) -> str:
    """A starting query on a table."""
    d = dialect_of(engine)
    return f"SELECT *\nFROM {d.quote(schema)}.{d.quote(table)}"


# --- test a query -----------------------------------------------------------


def preview(engine: Engine, sql: str, params: Mapping[str, Any] | None = None,
            limit: int = PREVIEW_ROWS) -> pd.DataFrame:
    """The first ``limit`` rows of ``sql``, its ``:name`` binds taken from ``params``. From SQLite, which keeps dates
    as text, ``attrs["text_dates"]`` is set: ``infer_type`` then looks for them in its text columns."""
    params = dict(params or {})
    missing = sql_binds(sql) - set(params)
    if missing:
        raise ValueError(f"no value for :{', :'.join(sorted(missing))}")
    if not 0 < limit <= MAX_PREVIEW_ROWS:
        raise ValueError(f"limit must be between 1 and {MAX_PREVIEW_ROWS}")
    stmt = Statement(*expanded(preview_sql(sql, limit, engine), {k: v for k, v in params.items() if k in sql_binds(sql)}))
    df = run(engine, stmt)
    if dialect_of(engine).name == "sqlite":
        df = df.copy(deep=False)  # pandas 2 keeps the columns already read, without what attrs gets later
        df.attrs[_TEXT_DATES] = True
    return df


def preview_sql(sql: str, limit: int, engine: Engine) -> str:
    """``sql`` wrapped to return its first ``limit`` rows."""
    base = sql.strip().rstrip(";").rstrip()
    return f"SELECT *\nFROM (\n{base}\n) yb_preview\n{dialect_of(engine).limit(limit)}"


_TEXT_DATES = "text_dates"
# The forms SQLite's own functions write and yamlboard binds: another one (a ``T``, a zone, no seconds) would not compare
# with a filter's bounds, as text.
_TEXT_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TEXT_TIME = re.compile(r"(\d{4}-\d{2}-\d{2}) (?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?")


def _text_date(values: pd.Series) -> FieldType | None:
    """``DATE`` when every value but NULL is a day written ``YYYY-MM-DD``, ``TIMESTAMP`` when every one is written
    ``YYYY-MM-DD HH:MM:SS``, else None: an empty text too, as a filter on "no date" looks for NULL."""
    texts = list(values)
    if not all(isinstance(v, str) for v in texts):
        return None
    for ftype, form in ((FieldType.DATE, _TEXT_DAY), (FieldType.TIMESTAMP, _TEXT_TIME)):
        if all(form.fullmatch(v) for v in texts):
            try:
                for v in texts:
                    times.parse_date(v[:10])
            except ValueError:  # 2026-02-30
                return None
            return ftype
    return None


def infer_type(values: pd.Series) -> FieldType:
    """The field type of a result column, from its dtype, else from its first non-empty value; for a text column of a
    SQLite ``preview``, from all of them (``_text_date``).

    A column with no value at all (an empty preview) is a string: run the query on rows first.
    """
    if pd.api.types.is_bool_dtype(values):
        return FieldType.BOOLEAN
    if pd.api.types.is_integer_dtype(values):
        return FieldType.INTEGER
    if pd.api.types.is_float_dtype(values):
        return FieldType.NUMBER
    if pd.api.types.is_datetime64_any_dtype(values):
        return FieldType.TIMESTAMP
    sample = values.dropna()
    if sample.empty:
        return FieldType.STRING
    if values.attrs.get(_TEXT_DATES) and (found := _text_date(sample)):
        return found
    v = sample.iloc[0]
    if isinstance(v, bool):
        return FieldType.BOOLEAN
    if isinstance(v, int):
        return FieldType.INTEGER
    if isinstance(v, float | Decimal):
        return FieldType.NUMBER
    if isinstance(v, dt.datetime):                     # before date: a datetime is a date too
        return FieldType.TIMESTAMP
    if isinstance(v, dt.date):
        return FieldType.DATE
    return FieldType.STRING


# --- draft a report ---------------------------------------------------------

DATE_GRAINS = ["day", "week", "month", "quarter", "year"]
TIMESTAMP_GRAINS = ["minute", "hour", "day", "week", "month", "quarter", "year"]
# A number named by one of these words is an identifier: ``id``, ``customer_id``, ``customerId``, ``Identifiant``.
_ID_WORDS = {"id", "identifiant", "identifier", "uuid", "guid"}


def _is_identifier(name: str) -> bool:
    words = re.split(r"[^0-9A-Za-z]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name))
    return any(w.lower() in _ID_WORDS for w in words)


def _label(name: str) -> str:
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", name).replace("_", " ").strip()
    return words[:1].upper() + words[1:].lower()


def draft_field(name: str, ftype: FieldType) -> dict[str, Any]:
    """What a field of this type usually allows.

    Text and booleans filter and group; dates filter and group by grain; numbers filter. No ``measures`` are
    listed, so a field offers all its type allows (``schema.default_measures``), except one:
    a number named as an identifier (``id``, ``customer_id``, ``customerId``, ``Identifiant``, ``uuid``…) filters
    and counts distinct, never sums.
    """
    field: dict[str, Any] = {"name": name, "type": ftype.value, "label": _label(name), "filterable": True}
    if ftype is FieldType.DATE:
        field |= {"groupable_rows": True, "grains": DATE_GRAINS}
    elif ftype is FieldType.TIMESTAMP:
        field |= {"groupable_rows": True, "grains": TIMESTAMP_GRAINS}
    elif ftype.numeric and _is_identifier(name):
        field["measures"] = ["count_distinct"]
    elif not ftype.numeric:
        field["groupable"] = True
    return field


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "report"


def draft_report(
    sql: str,
    result: pd.DataFrame,
    title: str,
    params: Mapping[str, FieldType] | None = None,
    datasource: str = "default",
    report_id: str | None = None,
    has_median: bool = True,
) -> dict[str, Any]:
    """A report definition for ``sql``, one field per column of its ``result`` (a preview). ``has_median``: unused,
    kept for 1.7's callers (a database without a median offers none: ``dialects.as_offered``).

    Every ``:name`` of the SQL becomes a required parameter, typed by ``params`` (string otherwise).
    The view opens on the first date over time, split by the first text field with at most one value per
    palette colour in the preview (none fits: no split), else on the first text field, measured by the sum of
    the first number, else a row count. Columns named as a latitude and a longitude make a ``map`` (see ``draft_map``).
    """
    params = dict(params or {})
    fields = [draft_field(str(c), infer_type(result[c])) for c in result.columns]
    report: dict[str, Any] = {
        "id": report_id or _slug(title),
        "title": title,
        "description": "",
        "datasource": datasource,
    }
    binds = sorted(sql_binds(sql))
    if binds:
        report["parameters"] = [
            {"name": b, "type": FieldType(params.get(b, FieldType.STRING)).value, "label": _label(b),
             "required": True}
            for b in binds
        ]
    report["sql"] = sql.strip().rstrip(";").rstrip() + "\n"
    report["result_columns"] = fields

    columns = {str(c): result[c] for c in result.columns}
    return with_opening(report, lambda name: 0 < columns[name].dropna().astype(str).nunique() <= len(PALETTE))  # as text: a list cell is unhashable


def with_opening(report: dict[str, Any], splits: Callable[[str], bool] = lambda name: False) -> dict[str, Any]:
    """``report`` with the ``view`` (and ``map``) its drafted ``result_columns`` open on (see ``draft_report``).
    ``splits``: whether a text field has few enough values to split by; never, with no rows to tell."""
    fields = report["result_columns"]
    temporal = next((f for f in fields if "grains" in f), None)
    text = next((f for f in fields if f.get("groupable")), None)
    place = draft_map(fields)
    coordinates = {place["lat"], place["lon"]} if place else set()  # never the measure: a sum of latitudes
    number = next((f for f in fields if FieldType(f["type"]).numeric and "measures" not in f and f["name"] not in coordinates), None)
    view: dict[str, Any] = {}
    if temporal:
        view |= {"rows": [temporal["name"]], "grains": {temporal["name"]: "month"}}
        split = next((f for f in fields if f.get("groupable") and splits(f["name"])), None)
        if split:
            view["columns"] = [split["name"]]
    elif text:
        view["rows"] = [text["name"]]
    view["measures"] = [{"field": number["name"], "aggregation": "sum"} if number else {"field": "*"}]
    view["chart"] = "line" if temporal else "column"
    report["view"] = view
    if place:
        report["map"] = place
    return report


_LAT = re.compile(r"(?:^|_)(lat|latitude)$", re.IGNORECASE)
_LON = re.compile(r"(?:^|_)(lon|lng|long|longitude)$", re.IGNORECASE)


def draft_map(fields: list[Mapping[str, Any]]) -> dict[str, str] | None:
    """The ``map`` section of drafted ``fields``: number fields named as a latitude and a longitude (``lat``,
    ``site_latitude``, ``lng``…) and the first text field as the label; None without both."""
    numbers = [f["name"] for f in fields if FieldType(f.get("type", "string")).numeric]
    lat = next((n for n in numbers if _LAT.search(n)), None)
    lon = next((n for n in numbers if _LON.search(n)), None)
    if not (lat and lon):
        return None
    label = next((f["name"] for f in fields if f.get("type", "string") == "string"), None)
    return {"lat": lat, "lon": lon} | ({"label": label} if label else {})


class _Dumper(yaml.SafeDumper):
    """Block style for multi-line text (the SQL), flow style for short lists (``[day, week]``), and every value
    written out: fields drafted alike share one list, which would come out as ``&id001`` and ``*id001``."""

    def ignore_aliases(self, data: Any) -> bool:
        return True


def _str(dumper: yaml.SafeDumper, value: str) -> yaml.Node:
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if "\n" in value else None)


def _list(dumper: yaml.SafeDumper, value: list) -> yaml.Node:
    flat = all(not isinstance(v, dict | list) for v in value)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", value, flow_style=flat)


_Dumper.add_representer(str, _str)
_Dumper.add_representer(list, _list)


def to_yaml(report: Mapping[str, Any]) -> str:
    return yaml.dump(dict(report), Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=120)


def with_section(text: str, key: str, value: Any) -> str:
    """The report YAML ``text`` with ``value`` as its top-level ``key:`` section, the rest as written; ``value``
    None takes the section out.

    Only the section's own lines change, its comments with it; with no such section, it goes at the end.
    The comments and blank lines after the section stay, for they open the key below.
    """
    lines = text.splitlines(keepends=True)
    block = "" if value is None else to_yaml({key: value})
    start = next((i for i, line in enumerate(lines) if re.match(rf"{re.escape(key)}\s*:", line)), None)
    if start is None:
        return text + ("" if not text or text.endswith("\n") or not block else "\n") + block
    end = start + 1
    for i in range(start + 1, len(lines)):
        item = lines[i].startswith("-") and not lines[i].startswith("---")  # a list item as to_yaml writes it
        if lines[i][:1] not in ("", " ", "\t", "\n", "\r", "#") and not item:  # the next key, or a document end
            break
        if lines[i].strip() and not lines[i].lstrip().startswith("#"):
            end = i + 1  # an indented line of the section
    return "".join(lines[:start]) + block + "".join(lines[end:])


def with_view(text: str, view: Mapping[str, Any]) -> str:
    """``text`` with ``view`` as its ``view:`` section (see ``with_section``)."""
    return with_section(text, "view", dict(view))


# What a field's permissions are written as, and the legacy or shortcut keys they replace.
_FIELD_KEYS = {"type": (), "visible": ("affichageDefaut",), "filterable": ("filtrage",),
               "groupable_rows": ("agregationLigne", "groupable"),
               "groupable_columns": ("agregationColone", "agregationColonne", "groupable"),
               "grains": ("availableGroupingDateType",), "measures": ()}


def _field_entry(item: Mapping[str, Any], edit: Mapping[str, Any],
                 declared: Mapping[str, AggregationDef]) -> dict[str, Any]:
    """A ``result_columns`` entry with ``edit``'s permissions, in canonical keys; its other keys as they were.

    Defaults are left out: a string type, visible, not filterable, no grain… ``groupable`` when both are true.
    """
    replaced = set(_FIELD_KEYS) | {k for alias in _FIELD_KEYS.values() for k in alias}
    out = {k: v for k, v in item.items() if k in ("name", "mapping", "label")}
    if "label" in edit:
        out.pop("label", None)
        out |= {"label": edit["label"]} if edit["label"] else {}
    if edit["type"] != FieldType.STRING.value:
        out["type"] = edit["type"]
    if not edit["visible"]:
        out["visible"] = False
    if edit["filterable"]:
        out["filterable"] = True
    if edit["groupable_rows"] and edit["groupable_columns"]:
        out["groupable"] = True
    else:
        out |= {k: True for k in ("groupable_rows", "groupable_columns") if edit[k]}
    if edit["grains"]:
        out["grains"] = list(edit["grains"])
    if "measures" in item or not _follows_default(item, edit, declared):
        out["measures"] = list(edit["measures"])
    return out | {k: v for k, v in item.items() if k not in out and k not in replaced and k != "label"}


def _follows_default(item: Mapping[str, Any], edit: Mapping[str, Any],
                     declared: Mapping[str, AggregationDef]) -> bool:
    """Whether the edit leaves a field that lists no ``measures`` with what it had, or with its new type's default:
    then none are written. A median may be missing from both, where the database has none."""
    had = FieldDef.model_validate(dict(item))
    now = FieldDef.model_validate({"name": had.name, "type": edit["type"], "visible": edit["visible"]})
    picked = set(edit["measures"]) - {Aggregation.MEDIAN.value}
    return any(picked == {a.value for a in (*f.measures, *custom_measures(declared, f))} - {Aggregation.MEDIAN.value}
               for f in (had, now))


def declared_aggregations(doc: Mapping[str, Any]) -> dict[str, AggregationDef]:
    """The ``aggregations`` section of a report's YAML."""
    return {k: AggregationDef.model_validate(d) for k, d in (doc.get("aggregations") or {}).items()}


def with_fields(text: str, edits: Mapping[str, Mapping[str, Any]]) -> str:
    """``text`` with each field named in ``edits`` given those permissions (``_FIELD_KEYS``): the ``result_columns``
    section (``fields`` in an older file) is written again, the rest as written."""
    doc = yaml.safe_load(text)
    key = "result_columns" if "result_columns" in doc else "fields"
    declared = declared_aggregations(doc)
    items = [_field_entry(i, edits[name], declared) if isinstance(i, dict) and (name := i.get("name", i.get("mapping"))) in edits
             else i for i in doc.get(key) or []]
    return with_section(text, key, items)
