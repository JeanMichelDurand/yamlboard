"""The few SQL fragments that differ between databases."""

from __future__ import annotations

import re

from yamlboard.schema import Aggregation, Grain

_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
# Reserved words: a plain name that is one of them is quoted. DuckDB's from ``duckdb_keywords()``, PostgreSQL's
# from its SQL keywords appendix.
_DUCKDB_WORDS = """
all analyse analyze and any array as asc asymmetric both case cast check collate column constraint create default
deferrable desc describe distinct do else end except false fetch for foreign from group having in initially
intersect into lambda lateral leading limit not null offset on only or order pivot pivot_longer pivot_wider placing
primary qualify references returning select show some summarize symmetric table then to trailing true union unique
unpivot using variadic when where window with
"""
_POSTGRES_WORDS = """
all analyse analyze and any array as asc asymmetric authorization between binary both case cast check collate column
constraint create cross current_catalog current_date current_role current_schema current_time current_timestamp
current_user default deferrable desc distinct do else end except false fetch for foreign freeze from full grant
group having ilike in initially inner intersect into is isnull join lateral leading left like limit localtime
localtimestamp natural new not notnull null of off offset old on only or order outer over overlaps placing primary
references returning right select session_user similar some symmetric table then to trailing true union unique user
using variadic verbose when where window with
"""


class Dialect:
    name = "ansi"
    # Every SQLAlchemy dialect name it serves (``engine.dialect.name``): MariaDB's class serves MySQL's too.
    names: tuple[str, ...] = ()
    reserved = frozenset(_DUCKDB_WORDS.split()) | frozenset(_POSTGRES_WORDS.split())
    has_median = True
    # Left out of the dev app's table list, compared in lower case.
    system_schemas: tuple[str, ...] = ("information_schema", "pg_catalog", "pg_toast")

    def quote(self, ident: str) -> str:
        return '"' + ident.replace('"', '""') + '"'

    def ref(self, ident: str) -> str:
        """A reference to a column of the report's SQL.

        Plain names stay unquoted so they case-fold like the report's own unquoted aliases
        (``AS dateDebut`` is ``datedebut`` on PostgreSQL). A reserved word is quoted as written: the report's SQL
        had to quote it too.
        """
        return ident if _PLAIN.match(ident) and ident.lower() not in self.reserved else self.quote(ident)

    def trunc(self, grain: Grain, expr: str) -> str:
        return f"date_trunc('{grain.value}', {expr})"

    def aggregate(self, agg: Aggregation, expr: str) -> str:
        if agg is Aggregation.COUNT:
            return f"count({expr})"
        if agg is Aggregation.COUNT_DISTINCT:
            return f"count(DISTINCT {expr})"
        if agg is Aggregation.MEDIAN:
            return self.median(expr)
        return f"{agg.value}({expr})"

    def median(self, expr: str) -> str:
        return f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {expr})"

    def utc_session(self) -> str | None:
        """Run on every new connection: the session computes in UTC (``times``). None: nothing to set."""
        return "SET TimeZone = 'UTC'"

    def contains(self, col: str, pattern: str) -> str:
        """``col`` matches the LIKE ``pattern``, ignoring case; ``\\`` escapes its wildcards."""
        return f"lower(CAST({col} AS VARCHAR)) LIKE lower({pattern}) ESCAPE '\\'"

    def limit(self, limit: int, offset: int = 0) -> str:
        return f"LIMIT {int(limit)}" + (f" OFFSET {int(offset)}" if offset else "")

    def asc(self, expr: str) -> str:
        """Ascending, NULL last: DuckDB's, PostgreSQL's, Oracle's and Snowflake's own order."""
        return expr

    def desc_nulls_last(self, expr: str) -> str:
        return f"{expr} DESC NULLS LAST"

    def integer(self, expr: str) -> str:
        """``expr`` as a 64-bit integer."""
        return f"CAST({expr} AS BIGINT)"

    def tables_sql(self) -> str:
        """The dev app's table list: ``schema``, ``table``, ``type`` (table or view)."""
        q = self.quote
        excluded = ", ".join(f"'{s}'" for s in self.system_schemas)
        return f"""SELECT table_schema AS {q("schema")}, table_name AS {q("table")},
       CASE WHEN table_type = 'VIEW' THEN 'view' ELSE 'table' END AS {q("type")}
FROM information_schema.tables
WHERE lower(table_schema) NOT IN ({excluded})
ORDER BY 1, 2"""

    def columns_sql(self) -> str:
        """A table's columns in order, ``:schema`` and ``:table`` bound: ``column``, ``type``, ``nullable``."""
        q = self.quote
        return f"""SELECT column_name AS {q("column")}, data_type AS {q("type")},
       CASE WHEN is_nullable = 'YES' THEN 1 ELSE 0 END AS {q("nullable")}
FROM information_schema.columns
WHERE table_schema = :schema AND table_name = :table
ORDER BY ordinal_position"""


class DuckDB(Dialect):
    name = "duckdb"
    reserved = frozenset(_DUCKDB_WORDS.split())

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def contains(self, col: str, pattern: str) -> str:
        return f"CAST({col} AS VARCHAR) ILIKE {pattern} ESCAPE '\\'"


class Postgres(Dialect):
    name = "postgresql"
    reserved = frozenset(_POSTGRES_WORDS.split())

    def contains(self, col: str, pattern: str) -> str:
        return f"CAST({col} AS VARCHAR) ILIKE {pattern} ESCAPE '\\'"


class Snowflake(Dialect):
    """Unquoted names fold to upper case; a quoted alias keeps its case. ``\\`` in a string literal is one
    backslash, as in MariaDB. Not run on a Snowflake account: its SQL is checked as text only."""

    name = "snowflake"
    system_schemas = ("information_schema",)

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def utc_session(self) -> str:
        return "ALTER SESSION SET TIMEZONE = 'UTC'"

    def contains(self, col: str, pattern: str) -> str:
        return f"CAST({col} AS VARCHAR) ILIKE {pattern} ESCAPE '\\\\'"


# Oracle's TRUNC formats; IW starts the week on Monday, as date_trunc does.
_ORACLE_GRAINS = {Grain.MINUTE: "MI", Grain.HOUR: "HH24", Grain.DAY: "DD", Grain.WEEK: "IW", Grain.MONTH: "MM",
                  Grain.QUARTER: "Q", Grain.YEAR: "YYYY"}


class Oracle(Dialect):
    """Oracle 12c and later (``FETCH NEXT``, ``oracle_maintained``). Unquoted names fold to upper case."""

    name = "oracle"

    def trunc(self, grain: Grain, expr: str) -> str:
        return f"TRUNC({expr}, '{_ORACLE_GRAINS[grain]}')"

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def utc_session(self) -> str:
        return "ALTER SESSION SET TIME_ZONE = 'UTC'"

    def contains(self, col: str, pattern: str) -> str:
        return f"lower(TO_CHAR({col})) LIKE lower({pattern}) ESCAPE '\\'"

    def limit(self, limit: int, offset: int = 0) -> str:
        return (f"OFFSET {int(offset)} ROWS " if offset else "") + f"FETCH NEXT {int(limit)} ROWS ONLY"

    def integer(self, expr: str) -> str:
        return f"CAST({expr} AS NUMBER(19))"

    def tables_sql(self) -> str:
        system = "SELECT username FROM all_users WHERE oracle_maintained = 'Y'"
        return f"""SELECT owner AS "schema", table_name AS "table", 'table' AS "type"
FROM all_tables WHERE owner NOT IN ({system})
UNION ALL
SELECT owner, view_name, 'view' FROM all_views WHERE owner NOT IN ({system})
ORDER BY 1, 2"""

    def columns_sql(self) -> str:
        return """SELECT column_name AS "column", data_type AS "type", CASE nullable WHEN 'Y' THEN 1 ELSE 0 END AS "nullable"
FROM all_tab_columns
WHERE owner = :schema AND table_name = :table
ORDER BY column_id"""


# MariaDB keeps a date's time of day apart: every grain is rebuilt as a DATETIME.
_MARIADB_GRAINS = {
    Grain.MINUTE: "CAST(DATE_FORMAT({x}, '%Y-%m-%d %H:%i:00') AS DATETIME)",
    Grain.HOUR: "CAST(DATE_FORMAT({x}, '%Y-%m-%d %H:00:00') AS DATETIME)",
    Grain.DAY: "CAST(DATE({x}) AS DATETIME)",
    Grain.WEEK: "CAST(DATE({x}) - INTERVAL WEEKDAY({x}) DAY AS DATETIME)",
    Grain.MONTH: "CAST(DATE_FORMAT({x}, '%Y-%m-01') AS DATETIME)",
    Grain.QUARTER: "CAST(MAKEDATE(YEAR({x}), 1) + INTERVAL QUARTER({x}) - 1 QUARTER AS DATETIME)",
    Grain.YEAR: "CAST(MAKEDATE(YEAR({x}), 1) AS DATETIME)",
}


class MariaDB(Dialect):
    """MariaDB, and MySQL through the same class. Names are quoted with backticks (no ``ANSI_QUOTES`` needed).
    MariaDB's ``MEDIAN`` is a window function only: a report asking for a median is refused."""

    name = "mariadb"
    names = ("mariadb", "mysql")
    has_median = False
    system_schemas = ("information_schema", "mysql", "performance_schema", "sys")

    def quote(self, ident: str) -> str:
        return "`" + ident.replace("`", "``") + "`"

    def trunc(self, grain: Grain, expr: str) -> str:
        return _MARIADB_GRAINS[grain].format(x=expr)

    def median(self, expr: str) -> str:
        raise ValueError("MariaDB has no median aggregate")

    def utc_session(self) -> str:
        return "SET time_zone = '+00:00'"

    def contains(self, col: str, pattern: str) -> str:
        # Backslash is LIKE's own escape here, and '\\' in a string literal would be one backslash.
        return f"lower(CAST({col} AS CHAR)) LIKE lower({pattern})"

    def desc_nulls_last(self, expr: str) -> str:
        return f"{expr} DESC"  # NULL sorts first ascending, so last descending

    def asc(self, expr: str) -> str:
        return f"{expr} IS NULL, {expr}"  # NULL sorts first ascending here

    def integer(self, expr: str) -> str:
        return f"CAST({expr} AS SIGNED)"


# SQLite keeps dates as text: a grain is text too, ``YYYY-MM-DD`` or ``YYYY-MM-DD HH:MM:SS``.
_SQLITE_GRAINS = {
    Grain.MINUTE: "strftime('%Y-%m-%d %H:%M:00', {x})",
    Grain.HOUR: "strftime('%Y-%m-%d %H:00:00', {x})",
    Grain.DAY: "date({x})",
    Grain.WEEK: "date({x}, 'weekday 0', '-6 days')",  # the next Sunday (or that day), back to its Monday
    Grain.MONTH: "date({x}, 'start of month')",
    Grain.QUARTER: "date({x}, 'start of month', printf('-%d months', (CAST(strftime('%m', {x}) AS INTEGER) - 1) % 3))",
    Grain.YEAR: "date({x}, 'start of year')",
}


class SQLite(Dialect):
    """SQLite stores dates as text, compared as text: write them ``YYYY-MM-DD[ HH:MM:SS]``, as values are bound
    (``engine.engine_for``). ``median`` needs SQLite 3.47 built with its percentile functions (Python 3.14's is)."""

    name = "sqlite"
    system_schemas = ()

    def trunc(self, grain: Grain, expr: str) -> str:
        return _SQLITE_GRAINS[grain].format(x=expr)

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def utc_session(self) -> None:
        return None

    def asc(self, expr: str) -> str:
        return f"{expr} NULLS LAST"  # NULL sorts first ascending here; NULLS LAST since SQLite 3.30

    def contains(self, col: str, pattern: str) -> str:
        return f"lower(CAST({col} AS TEXT)) LIKE lower({pattern}) ESCAPE '\\'"

    def tables_sql(self) -> str:
        return """SELECT 'main' AS "schema", name AS "table", type AS "type"
FROM sqlite_master
WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'
ORDER BY 1, 2"""

    def columns_sql(self) -> str:
        return """SELECT name AS "column", type AS "type", CASE WHEN "notnull" = 0 THEN 1 ELSE 0 END AS "nullable"
FROM pragma_table_info(:table, :schema)
ORDER BY cid"""


DIALECTS: dict[str, Dialect] = {n: d for d in (DuckDB(), Postgres(), Snowflake(), Oracle(), MariaDB(), SQLite())
                                for n in (d.names or (d.name,))}


def for_name(name: str) -> Dialect:
    """The dialect for a SQLAlchemy dialect name (``engine.dialect.name``)."""
    try:
        return DIALECTS[name]
    except KeyError:
        raise ValueError(f"unsupported database {name!r}; supported: {', '.join(sorted(DIALECTS))}") from None
