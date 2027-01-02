"""The few SQL fragments that differ between databases."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import cached_property
from typing import Any

from yamlboard.schema import QUANTILES, Aggregation, FieldType, Grain, Report, function_parts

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
_BIGQUERY_WORDS = """
all and any array as asc assert_rows_modified at between by case cast collate contains create cross cube current
default define desc distinct else end enum escape except exclude exists extract false fetch following for from full
group grouping groups hash having if ignore in inner intersect interval into is join lateral left like limit lookup
merge natural new no not null nulls of on or order outer over partition preceding proto qualify range recursive
respect right rollup rows select set some struct tablesample then to treat true unbounded union unnest using when
where window with within
"""
# SQL Server's reserved keywords (Transact-SQL), from its documentation's list.
_TSQL_WORDS = """
add all alter and any as asc authorization backup begin between break browse bulk by cascade case check checkpoint
close clustered coalesce collate column commit compute constraint contains containstable continue convert create
cross current current_date current_time current_timestamp current_user cursor database dbcc deallocate declare
default delete deny desc disk distinct distributed double drop dump else end errlvl escape except exec execute exists
exit external fetch file fillfactor for foreign freetext freetexttable from full function goto grant group having
holdlock identity identity_insert identitycol if in index inner insert intersect into is join key kill left like
lineno load merge national nocheck nonclustered not null nullif of off offsets on open opendatasource openquery
openrowset openxml option or order outer over percent pivot plan precision primary print proc procedure public
raiserror read readtext reconfigure references replication restore restrict return revert revoke right rollback
rowcount rowguidcol rule save schema securityaudit select semantickeyphrasetable semanticsimilaritydetailstable
semanticsimilaritytable session_user set setuser shutdown some statistics system_user table tablesample textsize then
to top tran transaction trigger truncate try_convert tsequal union unique unpivot update updatetext use user values
varying view waitfor when where while with within writetext
"""


def _run(connection: Any, sql: str) -> Any:
    """Run ``sql`` on a driver's connection; its first row, if it has any."""
    cursor = connection.cursor()
    try:
        cursor.execute(sql)
        return cursor.fetchone() if cursor.description else None
    finally:
        cursor.close()


class Dialect:
    name = "ansi"
    # Every SQLAlchemy dialect name it serves (``engine.dialect.name``): MariaDB's class serves MySQL's too.
    names: tuple[str, ...] = ()
    reserved = frozenset(_DUCKDB_WORDS.split()) | frozenset(_POSTGRES_WORDS.split())
    has_median = True
    has_functions = False  # whether a report's own ``aggregations`` run here
    name_bytes: int | None = None  # the longest name of a result's column, where the database has a limit
    # Whether a week can start on another day than Monday (``bucket``): only where ``moved`` was run on the database
    # (tests/test_region.py). Another refuses it: a Monday week under a Sunday's name would be a wrong total.
    first_days = False
    # Whether it can count days in a board's time zone: only where ``bucket`` was run on the database in each of
    # tests/test_time_zone.py's zones. Another refuses it.
    zones = False
    timed_dates = False  # whether a DATE column can hold a time of day
    binds_seconds = False  # whether a datetime loses its fractions of a second on its way to the database

    # How far an instant of the database can be from the one its driver hands over: a column finer than Python's microsecond is cut to it. Zero:
    # the same. ``explore.rows`` reads on from an instant, and asks the database for its own within that distance.
    blur = timedelta(0)

    def instant(self, value: datetime) -> tuple[str, Any]:
        """An instant as it is compared to its last fraction: the expression around its bind, as ``{}``, and the value to bind."""
        return "{}", value

    @property
    def default_median(self) -> bool:
        """Whether a field that lists no ``measures`` is offered a median (``as_offered``)."""
        return self.has_median

    # Left out of the dev app's table list, compared in lower case.
    system_schemas: tuple[str, ...] = ("information_schema", "pg_catalog", "pg_toast")
    # The characters a LIKE pattern treats as special, escaped with a backslash in a ``contains`` filter.
    like_specials = "\\%_"

    def quote(self, ident: str) -> str:
        return '"' + ident.replace('"', '""') + '"'

    def ref(self, ident: str) -> str:
        """A reference to a column of the report's SQL.

        Plain names stay unquoted so they case-fold like the report's own unquoted aliases
        (``AS dateDebut`` is ``datedebut`` on PostgreSQL). A reserved word is quoted as written: the report's SQL
        had to quote it too.
        """
        return ident if _PLAIN.match(ident) and ident.lower() not in self.reserved else self.quote(ident)

    def fold(self, ident: str) -> str:
        """An unquoted name as the database stores it: quoted, it still names the same thing."""
        return ident

    def custom_aggregate(self, function: str, expr: str) -> str:
        """A report's own aggregation: ``function``, a name or schema.name, every part of it quoted."""
        if not self.has_functions:
            raise ValueError(f"a report's own aggregations are not available on {self.name}")
        name = ".".join(self.quote(p if exact else self.fold(p)) for p, exact in function_parts(function))
        return f"{name}({expr})"

    def column(self, ref: str) -> str:
        """A column of the report's rows in a statement over them: ``ref``, as ``ref()`` or ``quote()`` wrote it."""
        return ref

    def zoned(self, driver_type: Any) -> bool:
        """Whether a column of this type (its code in ``cursor.description``) is read through ``in_utc``: its driver drops
        the time zone (``drops_zones``), or the database counts its periods in the zone of each value."""
        return False

    # Whether the driver hands over a ``zoned`` column without its zone, hours off and with no error.
    drops_zones = False

    def instants(self, driver_type: Any) -> bool | None:
        """Whether a column of this type (``cursor.description``) holds instants, as one with a time zone does; False: a date
        and a time, whose zone nothing says; None: not known, or not a timestamp. What ``yamlboard check`` warns on."""
        return None

    def in_utc(self, expr: str) -> str:
        """A timestamp that has a zone, as one without, in UTC."""
        return expr

    def trunc(self, grain: Grain, expr: str) -> str:
        return f"date_trunc('{grain.value}', {expr})"

    def moved(self, expr: str, days: int) -> str:
        """A date or a timestamp, ``days`` later (before, when negative)."""
        return f"({expr} {'-' if days < 0 else '+'} INTERVAL '{abs(days)}' DAY)"

    def later(self, expr: str, seconds: int) -> str:
        """A timestamp, ``seconds`` later (before, when negative)."""
        return f"({expr} {'-' if seconds < 0 else '+'} INTERVAL '{abs(seconds)}' SECOND)"

    def since(self, expr: str, at: datetime) -> str:
        """Whether a timestamp is ``at`` (UTC) or later."""
        return f"{expr} >= TIMESTAMP '{at}'"

    def bucket(self, grain: Grain, expr: str, ftype: FieldType, first_day: int = 0,
               shifts: Sequence[tuple[datetime, int]] = ()) -> str:
        """The start of ``expr``'s ``grain`` period, for a group of a field of type ``ftype``. ``first_day``: the week's,
        0 (Monday) to 6. The databases cut weeks on Monday: a Sunday week is the Monday one of six days before, moved forward
        (and not of the day after, moved back: 9999-12-31 has none).
        ``shifts``: a zone's (``times.shifts``), newest first. They are written in the SQL, not bound: a database compares the
        text of a SELECT with its GROUP BY's, and they are instants and numbers of Python's list, nothing a reader gave."""
        if shifts and not self.zones:
            raise ValueError(f"a board's time zone is not available on {self.name}")
        column = expr
        if shifts:
            def one(seconds: int) -> str:
                there = self.later(expr, seconds) if seconds else expr
                if grain not in (Grain.MINUTE, Grain.HOUR):
                    return there
                start = self._bucket(grain, there, ftype)
                return self.later(start, -seconds) if seconds else start

            whens = " ".join(f"WHEN {self.since(expr, at)} THEN {one(s)}" for at, s in shifts[:-1])
            moved = f"CASE {whens} ELSE {one(shifts[-1][1])} END" if whens else one(shifts[-1][1])
            if grain in (Grain.MINUTE, Grain.HOUR):
                return moved
            expr = moved
        if grain is not Grain.WEEK or not first_day:
            return self._bucket(grain, expr, ftype)
        if not self.first_days:
            raise ValueError(f"weeks that start on another day than Monday are not available on {self.name}")
        week = self.moved(self._bucket(grain, self.moved(expr, -first_day), ftype), first_day)
        # The days before the first such week of the year 1 are in one that starts in no year of Python's, nor of most drivers:
        # 0001-01-01, which is a Monday, stands for its start.
        return f"CASE WHEN {self.since(column, datetime(1, 1, 1 + first_day))} THEN {week} ELSE {self._bucket(grain, column, ftype)} END"

    def _bucket(self, grain: Grain, expr: str, ftype: FieldType) -> str:
        return self.trunc(grain, expr)

    def aggregate(self, agg: Aggregation, expr: str, integer: bool = False) -> str:
        """``integer``: ``expr`` is an integer field, whose sum some databases keep in its own type."""
        if agg is Aggregation.COUNT:
            return f"count({expr})"
        if agg is Aggregation.COUNT_DISTINCT:
            return f"count(DISTINCT {expr})"
        if agg is Aggregation.MEDIAN:
            return self.median(expr)
        if agg in QUANTILES:
            if not self.has_median:
                raise ValueError(f"{self.name} has no exact percentile aggregate")
            return self.percentile(QUANTILES[agg], expr)
        return f"{agg.value}({expr})"

    def median(self, expr: str) -> str:
        return self.percentile(0.5, expr)

    def percentile(self, share: float, expr: str) -> str:
        """The value ``share`` of the rows are at or below, in proportion between two of them; NULL left out."""
        return f"percentile_cont({share}) WITHIN GROUP (ORDER BY {expr})"

    def bind_value(self, value: Any) -> Any:
        """A bind value as this database's driver should receive it (``engine.run``)."""
        return value

    def error_codes(self, error: BaseException) -> list[str]:
        """The server's codes for ``error``, one of the driver's or of SQLAlchemy's, where ``engine._for_log`` does not find
        them by itself. The log keeps them, never the error's text: nothing in them may come from a value."""
        return []

    def connect_args(self, url: Any) -> dict[str, Any]:
        """What to give the driver besides what its SQLAlchemy dialect reads in ``url``."""
        return {}

    def other_errors(self) -> tuple[type[Exception], ...]:
        """What the driver raises besides its DB-API ``Error``, the only one SQLAlchemy takes for a database's."""
        return ()

    # Whether ``placeholders`` rewrites each statement (``engine._engine``): a driver that would otherwise write the
    # values into the SQL itself.
    writes_placeholders = False

    def placeholders(self, sql: str, binds: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """The statement as SQLAlchemy compiled it (``%(name)s``, ``%%``), with the server's own placeholders."""
        return sql, binds

    def open_connection(self, connection: Any) -> None:
        """What a new driver connection needs besides ``utc_session``."""

    def utc_session(self) -> str | None:
        """Run on every new connection: the session computes in UTC (``times``). None: nothing to set."""
        return "SET TimeZone = 'UTC'"

    # How a datasource's ``timeout`` stops a statement (``engine.execute``): the connection is told once
    # (``limit_connection``), or each transaction (``limit_transaction``), or, with ``interrupts``, a timer calls the
    # connection's ``interrupt()``.
    interrupts = False
    stops = False  # whether ``canceller`` knows how to stop a statement
    # What the error of a statement so stopped holds: one of these codes. Empty: not known, the time it took tells.
    timeout_codes: tuple[str, ...] = ()

    def canceller(self, connection: Any) -> Callable[[], Any] | None:
        """What stops the statement that runs on a driver connection, called from another thread; None: not known for this
        database or this driver, and the statement goes on."""
        return connection.interrupt if self.interrupts else None

    def limit_connection(self, connection: Any, seconds: int) -> None:
        """Limit every statement of a new driver connection to ``seconds``."""

    def limit_transaction(self, seconds: int) -> str | None:
        """The SQL that limits the statements of the transaction it starts."""
        return None

    def ping_sql(self) -> str:
        """The dev app's connection check: one row, no table read."""
        return "SELECT 1"

    def contains(self, col: str, pattern: str) -> str:
        """``col`` matches the LIKE ``pattern``, ignoring case; ``\\`` escapes its wildcards."""
        return f"lower(CAST({col} AS VARCHAR)) LIKE lower({pattern}) ESCAPE '\\'"

    def starts(self, col: str, pattern: str) -> str:
        """The same for a pattern that holds the start of a value: written so that an index on that start can serve."""
        return self.contains(col, pattern)

    def limit(self, limit: int, offset: int = 0, ordered: bool = False) -> str:
        """The row limit closing a statement; ``ordered``: the statement has its ORDER BY (SQL Server needs one)."""
        return f"LIMIT {int(limit)}" + (f" OFFSET {int(offset)}" if offset else "")

    def asc(self, expr: str) -> str:
        """Ascending, NULL last: DuckDB's, PostgreSQL's, Oracle's and Snowflake's own order."""
        return expr

    def asc_group(self, key: str) -> str:
        """``asc`` of one of the statement's own ``GROUP BY`` keys."""
        return self.asc(key)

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
    blur = timedelta(microseconds=1)  # TIMESTAMP_NS
    first_days = True
    zones = True
    has_functions = True  # an aggregate macro; names ignore case, quoted or not
    interrupts = stops = True
    reserved = frozenset(_DUCKDB_WORDS.split())

    def instants(self, driver_type: Any) -> bool | None:
        return {"TIMESTAMP WITH TIME ZONE": True, "TIMESTAMP": False}.get(str(driver_type))

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def percentile(self, share: float, expr: str) -> str:
        return f"quantile_cont(CAST({expr} AS DOUBLE), {share})"  # of a DECIMAL, the result is cut to its decimals

    def contains(self, col: str, pattern: str) -> str:
        return f"CAST({col} AS VARCHAR) ILIKE {pattern} ESCAPE '\\'"


class Postgres(Dialect):
    name = "postgresql"
    stops = True
    first_days = True
    zones = True
    has_functions = True
    name_bytes = 63  # a longer one is cut, with a notice nobody sees
    timeout_codes = ("57014",)
    reserved = frozenset(_POSTGRES_WORDS.split())
    # TimescaleDB's own schemas, its chunks among them, are left out too: 50 relations beside a one-hypertable,
    # one-aggregate database (TimescaleDB 2.32.3, 2026-12-24).
    system_schemas = (*Dialect.system_schemas, "_timescaledb_cache", "_timescaledb_catalog", "_timescaledb_config",
                      "_timescaledb_internal", "timescaledb_experimental", "timescaledb_information")

    def fold(self, ident: str) -> str:
        return ident.lower()

    def instants(self, driver_type: Any) -> bool | None:
        return {1184: True, 1114: False}.get(driver_type)  # timestamptz, timestamp

    def connect_args(self, url: Any) -> dict[str, Any]:
        # psycopg prepares a statement after five runs, and PostgreSQL may then plan it without looking at its values: a search
        # of 1 ms took 1.4 s from the eleventh run on (2 million rows, PostgreSQL 16, 2027-01-02). psycopg forgets what it
        # prepared at each ROLLBACK, and so after each of the board's statements: this says it, rather than count on that.
        if url.get_driver_name() != "psycopg":  # psycopg2 never prepares, and refuses the option
            return {}
        asked = str(url.query.get("prepare_threshold", "none"))  # the author's wins; the driver would compare a text with a number
        return {"prepare_threshold": int(asked) if asked.isdecimal() else None}

    def canceller(self, connection: Any) -> Callable[[], Any] | None:
        # It opens a connection of its own to send it. psycopg's `cancel_safe` (3.2 on) keeps the address' TLS and gives up in time.
        if safe := getattr(connection, "cancel_safe", None):
            return lambda: safe(timeout=5)
        return getattr(connection, "cancel", None)

    def limit_transaction(self, seconds: int) -> str:
        # Not on the session: behind PgBouncer in transaction mode, it would limit other clients' statements.
        # A lower limit of the account, the database or the URL stays (0: none, which `least` leaves out as NULL).
        # 0.9 ms a statement, 0.07 ms for a plain SET LOCAL (PostgreSQL 17 on the same machine, 2026-12-30).
        return (f"SELECT set_config('statement_timeout', least({seconds * 1000}, nullif(setting::int, 0))::text, true) "
                "FROM pg_catalog.pg_settings WHERE name = 'statement_timeout'")

    def contains(self, col: str, pattern: str) -> str:
        return f"CAST({col} AS VARCHAR) ILIKE {pattern} ESCAPE '\\'"

    def starts(self, col: str, pattern: str) -> str:
        # An index on lower(id) text_pattern_ops serves it, and never an ILIKE: 0.2 ms, and 319 ms (2 million rows, 2027-01-03).
        return f"lower(CAST({col} AS VARCHAR)) LIKE lower({pattern}) ESCAPE '\\'"


# What Redshift's driver sends as it is: a literal, a quoted name, a comment.
_REDSHIFT_VERBATIM = re.compile(r"""'(?:[^']|'')*'|"[^"]*"|--[^\n]*|/\*.*?\*/""", re.DOTALL)


class Redshift(Dialect):
    """Amazon Redshift, through Amazon's own driver (``redshift+redshift_connector://``). It comes from an old PostgreSQL:
    the words are PostgreSQL's, some results are not. Not run on Redshift: from its documentation, checked as text."""

    name = "redshift"
    system_schemas = ("information_schema", "pg_catalog", "pg_internal", "pg_automv", "pg_auto_copy", "pg_s3")
    writes_placeholders = True

    def placeholders(self, sql: str, binds: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        # SQLAlchemy doubles every %, and the driver halves them again, but not in a literal nor in a quoted name:
        # '100%' was read as '100%%'.
        return _REDSHIFT_VERBATIM.sub(lambda m: m[0].replace("%%", "%"), sql), binds

    def ref(self, ident: str) -> str:
        # Quoted, a lower-case name is the same one: no need to know Redshift's many reserved words.
        return self.quote(ident) if ident == ident.lower() else super().ref(ident)

    def aggregate(self, agg: Aggregation, expr: str, integer: bool = False) -> str:
        if agg is Aggregation.AVG:  # of integers it is a BIGINT, of decimals it keeps their scale
            return f"avg(CAST({expr} AS DOUBLE PRECISION))"
        return super().aggregate(agg, expr, integer)

    def percentile(self, share: float, expr: str) -> str:
        return super().percentile(share, f"CAST({expr} AS DOUBLE PRECISION)")

    def error_codes(self, error: BaseException) -> list[str]:
        # The driver's error is a dict of PostgreSQL's fields, by letter: C is the SQLSTATE, M the message.
        fields = error.args[0] if error.args and isinstance(error.args[0], dict) else {}
        return [c] if isinstance(c := fields.get("C"), str) and re.fullmatch(r"[0-9A-Z]{5}", c) else []

    def utc_session(self) -> str:
        return "SET timezone TO 'UTC'"

    def open_connection(self, connection: Any) -> None:
        # Else a quoted alias comes back in lower case, and a field `orderDate` is not found in its own result.
        _run(connection, "SET enable_case_sensitive_identifier TO true")

    def limit_connection(self, connection: Any, seconds: int) -> None:
        # On the session: set_config on pg_settings, as on PostgreSQL, is not documented for Redshift.
        number, unit = re.match(r"(\d*)\s*(\w*)", str(_run(connection, "SHOW statement_timeout")[0])).groups()
        current = int(number or 0) * {"s": 1000, "min": 60_000, "h": 3_600_000, "d": 86_400_000}.get(unit, 1)
        if not 0 < current < seconds * 1000:  # a lower one, of the account, stays; 0: none
            _run(connection, f"SET statement_timeout TO {seconds * 1000}")

    def contains(self, col: str, pattern: str) -> str:
        # A VARCHAR without a length is one of 256 characters. No ESCAPE: a backslash is LIKE's own, and '\\' in a literal
        # would be one backslash.
        return f"CAST({col} AS VARCHAR(65535)) ILIKE {pattern}"

    def tables_sql(self) -> str:
        return super().tables_sql().replace("information_schema.tables", "svv_tables")  # which has the external ones too

    def columns_sql(self) -> str:
        return """SELECT column_name AS "column", data_type AS "type",
       CASE WHEN lower(is_nullable) = 'yes' THEN 1 ELSE 0 END AS "nullable"
FROM svv_columns
WHERE table_schema = :schema AND table_name = :table
ORDER BY ordinal_position"""


# ``time_bucket``'s width for each grain. It returns what ``date_trunc`` does, in less time. Wall clock, median of 7
# runs, 10 million rows over a year in a hypertable, grouped with a sum (TimescaleDB 2.32.3 on PostgreSQL 17,
# 2026-12-24), date_trunc -> time_bucket: hour 1692 -> 1014 ms, day 1808 -> 1012, week 1973 -> 996, month
# 1837 -> 1411, quarter 1813 -> 1389, year 1783 -> 1376; minute, on one month of rows, 185 -> 126. Compressed
# chunks: 14 to 31 % less.
_BUCKETS = {Grain.MINUTE: "1 minute", Grain.HOUR: "1 hour", Grain.DAY: "1 day", Grain.WEEK: "1 week",
            Grain.MONTH: "1 month", Grain.QUARTER: "3 months", Grain.YEAR: "1 year"}


# The first version whose ``time_bucket`` takes a width in months: 2.7.2 refuses '1 month', '3 months' and '1 year'
# ("interval defined in terms of month, year, century etc. not supported"), 2.8.0 takes them (tests/test_timescale.py
# on both images, 2026-12-24).
_MONTHLY_SINCE = (2, 8)
_MONTHLY = (Grain.MONTH, Grain.QUARTER, Grain.YEAR)


class TimescaleDB(Postgres):
    """A PostgreSQL database with the timescaledb extension, installed in ``schema`` (``engine.dialect_of``).
    ``version``: the extension's, as ``pg_extension`` gives it; one that does not read as a number counts as old."""

    def __init__(self, schema: str, version: str) -> None:
        self.time_bucket = f"{self.quote(schema)}.time_bucket"
        number = re.match(r"(\d+)\.(\d+)", version)
        self.monthly = bool(number) and (int(number[1]), int(number[2])) >= _MONTHLY_SINCE

    def _bucket(self, grain: Grain, expr: str, ftype: FieldType) -> str:
        # Timestamp fields only: on a date column time_bucket returns a date, date_trunc a timestamptz. Its default
        # origins start weeks on Monday and quarters in January, April, July and October, as date_trunc does.
        if ftype is FieldType.TIMESTAMP and (self.monthly or grain not in _MONTHLY):
            return f"{self.time_bucket}(INTERVAL '{_BUCKETS[grain]}', {expr})"
        return self.trunc(grain, expr)


class Snowflake(Dialect):
    """Unquoted names fold to upper case; a quoted alias keeps its case. ``\\`` in a string literal is one
    backslash, as in MariaDB. Not run on a Snowflake account: its SQL is checked as text only."""

    name = "snowflake"
    blur = timedelta(microseconds=1)  # nine decimals by default
    timeout_codes = ("000630", "57014")
    system_schemas = ("information_schema",)

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def utc_session(self) -> str:
        return "ALTER SESSION SET TIMEZONE = 'UTC'"

    def limit_connection(self, connection: Any, seconds: int) -> None:
        _run(connection, f"ALTER SESSION SET STATEMENT_TIMEOUT_IN_SECONDS = {seconds}")

    def contains(self, col: str, pattern: str) -> str:
        return f"CAST({col} AS VARCHAR) ILIKE {pattern} ESCAPE '\\\\'"


class Databricks(Dialect):
    """Databricks SQL, on a SQL warehouse or a cluster (Unity Catalog). Names are quoted with backticks and match
    ignoring case. ``\\`` in a string literal is an escape, as in Snowflake. Not run on a workspace: its SQL is
    checked as text and through a mocked connection only."""

    name = "databricks"
    system_schemas = ("information_schema",)

    def quote(self, ident: str) -> str:
        return "`" + ident.replace("`", "``") + "`"

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def percentile(self, share: float, expr: str) -> str:
        return f"percentile({expr}, {share})"  # exact, in proportion; percentile_cont needs a later runtime

    def utc_session(self) -> str:
        return "SET TIME ZONE 'UTC'"

    def limit_connection(self, connection: Any, seconds: int) -> None:
        _run(connection, f"SET STATEMENT_TIMEOUT = {seconds}")

    def contains(self, col: str, pattern: str) -> str:
        return f"CAST({col} AS STRING) ILIKE {pattern} ESCAPE '\\\\'"

    def asc(self, expr: str) -> str:
        return f"{expr} NULLS LAST"  # NULL sorts first ascending here


# BigQuery's TIMESTAMP_TRUNC parts; ISOWEEK starts the week on Monday, as date_trunc does.
_BIGQUERY_GRAINS = {Grain.MINUTE: "MINUTE", Grain.HOUR: "HOUR", Grain.DAY: "DAY", Grain.WEEK: "ISOWEEK",
                    Grain.MONTH: "MONTH", Grain.QUARTER: "QUARTER", Grain.YEAR: "YEAR"}


class BigQuery(Dialect):
    """Google BigQuery (GoogleSQL). Names are quoted with backticks; column names match ignoring case. A grain is a
    TIMESTAMP, truncated in UTC, whatever the column's type; a date-time value is bound as a TIMESTAMP. BigQuery has no exact median aggregate
    (``PERCENTILE_CONT`` is a window function, ``APPROX_QUANTILES`` an estimate): a report asking for one is
    refused. Not run on a project: its SQL is checked as text and through a mocked connection only."""

    name = "bigquery"
    reserved = frozenset(_BIGQUERY_WORDS.split())
    has_median = False
    system_schemas = ("information_schema",)

    def quote(self, ident: str) -> str:
        return "`" + ident.replace("\\", "\\\\").replace("`", "\\`") + "`"

    def trunc(self, grain: Grain, expr: str) -> str:
        return f"TIMESTAMP_TRUNC(CAST({expr} AS TIMESTAMP), {_BIGQUERY_GRAINS[grain]})"

    def median(self, expr: str) -> str:
        raise ValueError("BigQuery has no exact median aggregate")

    def bind_value(self, value: Any) -> Any:
        # The driver sends a naive datetime as DATETIME, which BigQuery does not compare with a TIMESTAMP column:
        # yamlboard's naive datetimes are UTC (``times``), sent as TIMESTAMP.
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    def utc_session(self) -> None:
        return None  # BigQuery computes in UTC unless a statement names a time zone

    def limit_connection(self, connection: Any, seconds: int) -> None:
        # The driver merges the client's default job configuration into each query's.
        connection._client.default_query_job_config.job_timeout_ms = seconds * 1000

    def contains(self, col: str, pattern: str) -> str:
        # LIKE takes no ESCAPE clause: a backslash escapes its wildcards already.
        return f"lower(CAST({col} AS STRING)) LIKE lower({pattern})"

    def asc(self, expr: str) -> str:
        return f"{expr} NULLS LAST"  # NULL sorts first ascending here

    def integer(self, expr: str) -> str:
        return f"CAST({expr} AS INT64)"

    def tables_sql(self) -> str:
        # INFORMATION_SCHEMA of the URL's dataset (the connection's default dataset).
        return """SELECT table_schema AS `schema`, table_name AS `table`,
       CASE WHEN table_type = 'VIEW' THEN 'view' ELSE 'table' END AS `type`
FROM INFORMATION_SCHEMA.TABLES
ORDER BY 1, 2"""

    def columns_sql(self) -> str:
        return """SELECT column_name AS `column`, data_type AS `type`,
       CASE WHEN is_nullable = 'YES' THEN 1 ELSE 0 END AS `nullable`
FROM INFORMATION_SCHEMA.COLUMNS
WHERE table_schema = :schema AND table_name = :table
ORDER BY ordinal_position"""


class SQLServer(Dialect):
    """SQL Server 2022 and later, Azure SQL Database and Azure SQL Managed Instance (``DATETRUNC``). Names are
    quoted with brackets. ``[`` is a LIKE wildcard here too, escaped in a ``contains`` filter. SQL Server has no
    median aggregate (``PERCENTILE_CONT`` is a window function): a report asking for one is refused. An average
    is computed as a float (``avg`` of integers is an integer here), an integer's sum and a count as BIGINT. No session time zone: ``SYSDATETIME()`` is the
    server's time, UTC on Azure SQL. Not run on a server: its SQL is checked as text and through a mocked
    connection only."""

    name = "mssql"
    blur = timedelta(milliseconds=1)  # a `datetime` counts in 1/300 s, and its driver writes .123 for .1233333
    timeout_codes = ("HYT00", "HYT01")
    reserved = frozenset(_TSQL_WORDS.split())
    has_median = False
    system_schemas = ("information_schema", "sys")
    like_specials = "\\%_["

    def quote(self, ident: str) -> str:
        return "[" + ident.replace("]", "]]") + "]"

    def trunc(self, grain: Grain, expr: str) -> str:
        return f"DATETRUNC({'iso_week' if grain is Grain.WEEK else grain.value}, {expr})"

    def aggregate(self, agg: Aggregation, expr: str, integer: bool = False) -> str:
        # An INT's sum and a count are INT here, past 2^31 an overflow error: BIGINT instead.
        if agg is Aggregation.AVG:
            return f"avg(CAST({expr} AS FLOAT))"
        if agg is Aggregation.SUM and integer:
            return f"sum(CAST({expr} AS BIGINT))"
        if agg is Aggregation.COUNT:
            return f"count_big({expr})"
        if agg is Aggregation.COUNT_DISTINCT:
            return f"count_big(DISTINCT {expr})"
        return super().aggregate(agg, expr, integer)

    def median(self, expr: str) -> str:
        raise ValueError("SQL Server has no median aggregate")

    def utc_session(self) -> None:
        return None

    def limit_connection(self, connection: Any, seconds: int) -> None:
        connection.timeout = seconds  # pyodbc: of every statement, not of the connection's opening

    def contains(self, col: str, pattern: str) -> str:
        return f"lower(CAST({col} AS NVARCHAR(MAX))) LIKE lower({pattern}) ESCAPE '\\'"

    def limit(self, limit: int, offset: int = 0, ordered: bool = False) -> str:
        # OFFSET ... FETCH needs an ORDER BY: an unordered statement gets one that keeps the server's order.
        return (("" if ordered else "ORDER BY (SELECT NULL) ")
                + f"OFFSET {int(offset)} ROWS FETCH NEXT {int(limit)} ROWS ONLY")

    def asc(self, expr: str) -> str:
        return f"CASE WHEN {expr} IS NULL THEN 1 ELSE 0 END, {expr}"  # NULL sorts first ascending here

    def desc_nulls_last(self, expr: str) -> str:
        return f"{expr} DESC"  # NULL sorts first ascending, so last descending


# Oracle's TRUNC formats; IW starts the week on Monday, as date_trunc does.
_ORACLE_GRAINS = {Grain.MINUTE: "MI", Grain.HOUR: "HH24", Grain.DAY: "DD", Grain.WEEK: "IW", Grain.MONTH: "MM",
                  Grain.QUARTER: "Q", Grain.YEAR: "YYYY"}


class Oracle(Dialect):
    """Oracle 12c and later (``FETCH NEXT``, ``oracle_maintained``). Unquoted names fold to upper case."""

    name = "oracle"
    first_days = True
    zones = True
    has_functions = True
    name_bytes = 128  # 12.2 and later; a longer one is an error
    # python-oracledb's thin and thick modes; the last when the server did not answer the request to stop in time (seen on
    # 18c): the driver then drops the connection, as DPY-4011, which alone can be any network cut.
    timeout_codes = ("DPY-4024", "DPI-1067", "recovering from previous socket timeout")
    timed_dates = True
    binds_seconds = True
    drops_zones = True

    def fold(self, ident: str) -> str:
        return ident.upper()

    blur = timedelta(microseconds=1)  # TIMESTAMP(9)

    def instant(self, value: datetime) -> tuple[str, Any]:
        # Bound as it is, it loses its fractions (``binds_seconds``). Without any, it stays so: an index on a DATE column serves it.
        if not value.microsecond:
            return "{}", value
        return """TO_TIMESTAMP({}, 'YYYY-MM-DD"T"HH24.MI.SS.FF6')""", value.strftime("%Y-%m-%dT%H.%M.%S.%f")

    def zoned(self, driver_type: Any) -> bool:
        # WITH LOCAL TIME ZONE is not one: it comes in the session's zone, UTC.
        return getattr(driver_type, "name", "") == "DB_TYPE_TIMESTAMP_TZ"

    def instants(self, driver_type: Any) -> bool | None:
        return {"DB_TYPE_TIMESTAMP_TZ": True, "DB_TYPE_TIMESTAMP_LTZ": True, "DB_TYPE_TIMESTAMP": False,
                "DB_TYPE_DATE": False}.get(getattr(driver_type, "name", ""))

    def in_utc(self, expr: str) -> str:
        # Not sys_extract_utc: grouped by its month beside its minimum, over rows made in the query, it fails on
        # Oracle 23.26 (ORA-30175).
        return f"CAST({expr} AT TIME ZONE 'UTC' AS TIMESTAMP(9))"

    def moved(self, expr: str, days: int) -> str:
        return f"({expr} {'-' if days < 0 else '+'} {abs(days)})"  # a number of days, on a DATE and on a TIMESTAMP

    def later(self, expr: str, seconds: int) -> str:
        # An INTERVAL literal has two digits of seconds unless told otherwise (ORA-01873).
        return f"({expr} {'-' if seconds < 0 else '+'} NUMTODSINTERVAL({abs(seconds)}, 'SECOND'))"

    def trunc(self, grain: Grain, expr: str) -> str:
        start = f"TRUNC({expr}, '{_ORACLE_GRAINS[grain]}')"
        # 0001-01-01 is a Saturday in Oracle's calendar, Julian before 1582: its week starts in a year before 1, which the
        # driver cannot read.
        return f"GREATEST({start}, DATE '0001-01-01')" if grain is Grain.WEEK else start

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def utc_session(self) -> str:
        return "ALTER SESSION SET TIME_ZONE = 'UTC'"

    def limit_connection(self, connection: Any, seconds: int) -> None:
        connection.call_timeout = seconds * 1000  # of each round trip

    def ping_sql(self) -> str:
        return "SELECT 1 FROM dual"  # before 23ai, a SELECT needs its FROM (ORA-00923)

    def contains(self, col: str, pattern: str) -> str:
        return f"lower(TO_CHAR({col})) LIKE lower({pattern}) ESCAPE '\\'"

    def limit(self, limit: int, offset: int = 0, ordered: bool = False) -> str:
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
    first_days = True
    zones = True
    names = ("mariadb", "mysql")
    timeout_codes = ("1969", "3024")  # MariaDB's, MySQL's
    has_median = False
    system_schemas = ("information_schema", "mysql", "performance_schema", "sys")

    def quote(self, ident: str) -> str:
        return "`" + ident.replace("`", "``") + "`"

    def ref(self, ident: str) -> str:
        return self.quote(ident)  # a column's name ignores case here, and MySQL reserves more words (rank, groups)

    def instants(self, driver_type: Any) -> bool | None:
        return {7: True, 12: False}.get(driver_type)  # TIMESTAMP, read in the session's zone, UTC; DATETIME

    def moved(self, expr: str, days: int) -> str:
        return f"({expr} {'-' if days < 0 else '+'} INTERVAL {abs(days)} DAY)"

    def trunc(self, grain: Grain, expr: str) -> str:
        return _MARIADB_GRAINS[grain].format(x=expr)

    def median(self, expr: str) -> str:
        raise ValueError("MariaDB has no median aggregate")

    def utc_session(self) -> str:
        return "SET time_zone = '+00:00'"

    def limit_connection(self, connection: Any, seconds: int) -> None:
        version = str(_run(connection, "SELECT version()"))
        name, limit = (("max_statement_time", seconds) if "mariadb" in version.lower()
                       else ("max_execution_time", seconds * 1000))
        current = _run(connection, f"SELECT @@{name}")[0]
        if not 0 < current < limit:  # a lower one, of the account, the server or the URL, stays; 0: none
            _run(connection, f"SET SESSION {name} = {limit}")

    def contains(self, col: str, pattern: str) -> str:
        # Backslash is LIKE's own escape here, and '\\' in a string literal would be one backslash.
        return f"lower(CAST({col} AS CHAR)) LIKE lower({pattern})"

    def desc_nulls_last(self, expr: str) -> str:
        return f"{expr} DESC"  # NULL sorts first ascending, so last descending

    def asc(self, expr: str) -> str:
        return f"{expr} IS NULL, {expr}"  # NULL sorts first ascending here

    def asc_group(self, key: str) -> str:
        # MySQL's default sql_mode (ONLY_FULL_GROUP_BY) does not see that `key IS NULL` is a grouped value when the key
        # is an expression, as a grain is (error 1055). A group's rows all have the same key: min() is that key.
        return f"min({key}) IS NULL, {key}"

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
    first_days = True
    zones = True
    interrupts = stops = True
    system_schemas = ()

    blur = timedelta(microseconds=1)

    def instant(self, value: datetime) -> tuple[str, Any]:
        # One instant can be written 05:00:00 and 05:00:00.000000: the shortest is not after the others.
        return "{}", str(value).rstrip("0").rstrip(".") if value.microsecond else str(value)

    def other_errors(self) -> tuple[type[Exception], ...]:
        return (OverflowError,)  # a whole number of more than 64 bits, refused by Python's own driver

    def moved(self, expr: str, days: int) -> str:
        return f"date({expr}, '{days:+d} days')"  # its time of day goes: a week's start has none

    def later(self, expr: str, seconds: int) -> str:
        return f"datetime({expr}, '{seconds:+d} seconds')"

    def since(self, expr: str, at: datetime) -> str:
        return f"datetime({expr}) >= '{at}'"  # its texts may be written with a T, or an offset

    def trunc(self, grain: Grain, expr: str) -> str:
        return _SQLITE_GRAINS[grain].format(x=expr)

    def median(self, expr: str) -> str:
        return f"median({expr})"

    def percentile(self, share: float, expr: str) -> str:
        return f"percentile_cont({expr}, {share})"  # SQLite's own order of arguments, in the build that has median

    @cached_property
    def default_median(self) -> bool:
        """Asked of this Python's SQLite, which may lack the function: a listed median is left to fail there."""
        import sqlite3

        with closing(sqlite3.connect(":memory:")) as connection:
            try:
                connection.execute("SELECT median(1)")
            except sqlite3.OperationalError:
                return False
        return True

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


# ``%%`` and ``%(name)s`` in a statement SQLAlchemy compiled for a ``pyformat`` driver.
_PYFORMAT = re.compile(r"%%|%\((\w+)\)s")


# The names of the errors a report meets (``errorCodeToName``, 26.8 and 25.8): the log has the number alone of another.
_CLICKHOUSE_ERRORS = {
    6: "CANNOT_PARSE_TEXT", 38: "CANNOT_PARSE_DATE", 41: "CANNOT_PARSE_DATETIME", 43: "ILLEGAL_TYPE_OF_ARGUMENT",
    46: "UNKNOWN_FUNCTION", 47: "UNKNOWN_IDENTIFIER", 53: "TYPE_MISMATCH", 60: "UNKNOWN_TABLE", 62: "SYNTAX_ERROR",
    81: "UNKNOWN_DATABASE", 153: "ILLEGAL_DIVISION", 159: "TIMEOUT_EXCEEDED", 164: "READONLY", 241: "MEMORY_LIMIT_EXCEEDED",
    386: "NO_COMMON_TYPE", 395: "FUNCTION_THROW_IF_VALUE_IS_NON_ZERO", 457: "BAD_QUERY_PARAMETER", 497: "ACCESS_DENIED",
    516: "AUTHENTICATION_FAILED"}


class ClickHouse(Dialect):
    """ClickHouse through its own driver, ``clickhouse-connect`` (``clickhousedb://``, HTTP). Names are case-sensitive.
    There are no transactions: a read-only account is what keeps the board from writing."""

    name = "clickhousedb"
    blur = timedelta(microseconds=1)  # DateTime64(9)
    timeout_codes = ("TIMEOUT_EXCEEDED",)
    system_schemas = ("information_schema", "system")
    writes_placeholders = True

    def quote(self, ident: str) -> str:
        return "`" + ident.replace("\\", "\\\\").replace("`", "\\`") + "`"

    def column(self, ref: str) -> str:
        # An alias of the SELECT hides the column of the same name in the whole statement, WHERE included: `month(d) AS d
        # ... WHERE d >= x` would filter the months. A qualified name is always the column.
        return f"yb_base.{ref}"

    def placeholders(self, sql: str, binds: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        # The driver writes the value of a %(name)s into the SQL text; a {name:Type}, the server binds.
        def one(m: re.Match[str]) -> str:
            return "%" if m[1] is None else f"{{{m[1]}:{_clickhouse_type(binds[m[1]])}}}"

        return (_PYFORMAT.sub(one, sql), binds) if binds else (sql, binds)

    def bind_value(self, value: Any) -> Any:
        # With its zone: the driver has two readings of a naive datetime, by one of its settings.
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    def trunc(self, grain: Grain, expr: str) -> str:
        # Through a UTC DateTime64: date_trunc alone counts in the column's own zone, refuses the hour of a Date, and on
        # 25.8 gives 2104 for a month of 1925 in a Date32. 40 million rows by month: 139 -> 193 ms on a Date, 144 -> 161 on
        # a DateTime (26.8, 4 cores, 2026-12-30).
        return f"date_trunc('{grain.value}', toDateTime64({expr}, 6, 'UTC'))"

    def aggregate(self, agg: Aggregation, expr: str, integer: bool = False) -> str:
        # Over no row, a sum, a minimum or an average is 0, 1970-01-01 or nan here, unless asked for a NULL.
        if agg in (Aggregation.SUM, Aggregation.AVG, Aggregation.MIN, Aggregation.MAX):
            return f"{agg.value}OrNull({expr})"
        return super().aggregate(agg, expr, integer)

    def percentile(self, share: float, expr: str) -> str:
        # median() and quantile() are estimates past 8,192 rows. This one is percentile_cont; it takes no Decimal.
        return f"quantileExactInclusiveOrNull({share})(toFloat64({expr}))"

    def error_codes(self, error: BaseException) -> list[str]:
        # The driver keeps the server's answer as text only: "Code: 38. DB::Exception: … (CANNOT_PARSE_DATE) (version …".
        # Its name comes from the number: the one in the text is after the message, where a value could pass for it.
        if not (code := re.search(r"Code: (\d+)\. DB::Exception", str(error))):
            return []
        return [code[1], *([name] if (name := _CLICKHOUSE_ERRORS.get(int(code[1]))) else [])]

    def utc_session(self) -> None:
        return None  # by the settings of ``open_connection``: a SET lasts as long as the HTTP session, a minute

    def open_connection(self, connection: Any) -> None:
        client = connection.client
        # The values in the request's body, not its address: that one ends up in a proxy's log, and in the driver's error
        # when the server is out of reach.
        client.form_encode_query_params = True
        # With transform_null_in, `tenant IN (NULL)` is true for the rows without a tenant: a reader without values
        # (row-level security) must see none.
        in_utc = ("UTC", "Etc/UTC", *([""] if str(client.server_tz) in ("UTC", "Etc/UTC") else []))
        for name, value, fine in (("session_timezone", "UTC", in_utc), ("transform_null_in", "0", ("0", ""))):
            if _clickhouse_setting(client, name) not in fine:
                _set_clickhouse(client, name, value)

    def limit_connection(self, connection: Any, seconds: int) -> None:
        client = connection.client
        if not 0 < float(_clickhouse_setting(client, "max_execution_time") or 0) < seconds:
            _set_clickhouse(client, "max_execution_time", str(seconds))  # a lower one, of the account or the URL, stays
        if _clickhouse_setting(client, "timeout_overflow_mode") == "break":  # which gives the rows read so far as the result
            _set_clickhouse(client, "timeout_overflow_mode", "throw")

    def contains(self, col: str, pattern: str) -> str:
        return f"toString({col}) ILIKE {pattern}"  # LIKE takes no ESCAPE clause: a backslash escapes already

    def integer(self, expr: str) -> str:
        return f"toInt64({expr})"  # CAST(NULL AS BIGINT) is an error

    def tables_sql(self) -> str:
        excluded = ", ".join(f"'{s}'" for s in self.system_schemas)
        return f"""SELECT database AS `schema`, name AS `table`, if(engine LIKE '%View', 'view', 'table') AS `type`
FROM system.tables
WHERE lower(database) NOT IN ({excluded}) AND NOT is_temporary AND name NOT LIKE '.inner%'
ORDER BY 1, 2"""

    def columns_sql(self) -> str:
        return """SELECT name AS `column`, type AS `type`, type LIKE '%Nullable(%' AS `nullable`
FROM system.columns
WHERE database = :schema AND table = :table
ORDER BY position"""


def _clickhouse_type(value: Any) -> str:
    """The type a value is bound as."""
    if value is None:
        return "Nullable(Nothing)"
    if isinstance(value, bool):
        return "Bool"
    if isinstance(value, int):
        return "Int64" if -2**63 <= value < 2**63 else "Int256"
    if isinstance(value, float):
        return "Float64"
    if isinstance(value, Decimal):
        _, digits, exponent = value.as_tuple()
        scale = max(-exponent, 0) if isinstance(exponent, int) else 0
        return f"Decimal({min(max(len(digits) + max(exponent, 0), scale, 1), 76)}, {min(scale, 76)})"
    if isinstance(value, datetime):
        return "DateTime64(6, 'UTC')"
    return "Date32" if isinstance(value, date) else "String"


def _clickhouse_setting(client: Any, name: str) -> str:
    """A setting as the connection has it: the URL's, else the account's."""
    if (given := client.get_client_setting(name)) is not None:
        return str(given)
    known = client.server_settings.get(name)
    return str(known.value) if known else ""


def _set_clickhouse(client: Any, name: str, value: str) -> None:
    """Send a setting with each query of the connection. ``readonly = 1`` forbids it: said, not left out."""
    known = client.server_settings.get(name)
    if known and known.readonly:
        from sqlalchemy.exc import SQLAlchemyError

        raise SQLAlchemyError(f"this ClickHouse account may not change {name}, which yamlboard needs at {value}: set it on "
                              "the account, or give the account readonly = 2 in place of 1")
    client.set_client_setting(name, value)


class Trino(Dialect):
    """Trino, on one catalog. Names match ignoring case, quoted or not. The driver sends the values quoted, after the
    statement (``EXECUTE IMMEDIATE '...' USING``): Trino's query list shows them. Each
    statement is a transaction of its own, committed: a read-only account is what keeps the board from writing."""

    name = "trino"
    blur = timedelta(microseconds=1)  # up to twelve decimals
    timeout_codes = ("EXCEEDED_TIME_LIMIT",)
    system_schemas = ("information_schema",)

    def connect_args(self, url: Any) -> dict[str, Any]:
        # Without it, the driver speaks HTTPS on port 443 only, and no URL can say otherwise.
        return {"http_scheme": url.query["http_scheme"]} if "http_scheme" in url.query else {}

    def other_errors(self) -> tuple[type[Exception], ...]:
        from trino.exceptions import HttpError  # a refused login, a proxy's answer

        return (HttpError,)

    def ref(self, ident: str) -> str:
        return self.quote(ident)

    def zoned(self, driver_type: Any) -> bool:
        return str(driver_type).endswith("with time zone")  # date_trunc counts in each value's own zone

    def in_utc(self, expr: str) -> str:
        return f"CAST({expr} AT TIME ZONE 'UTC' AS timestamp(6))"

    def aggregate(self, agg: Aggregation, expr: str, integer: bool = False) -> str:
        if agg is Aggregation.AVG:  # of a decimal(12, 2), it is rounded to two places too
            return f"avg(CAST({expr} AS DOUBLE))"
        return super().aggregate(agg, expr, integer)

    def median(self, expr: str) -> str:
        # approx_percentile is an estimate. The middle value, or the mean of the two, of the sorted values: 6 million rows in
        # 7 groups, 2.6 s, and 1.2 s for the estimate (484, one node, 4 cores, 2026-12-30).
        return self._of_sorted(expr, "(element_at(a, (cardinality(a) + 1) / 2) + element_at(a, cardinality(a) / 2 + 1)) / 2")

    def percentile(self, share: float, expr: str) -> str:
        # percentile_cont's: the value at (n - 1) * share, counted from 0, in proportion between the two around it.
        at = f"((cardinality(a) - 1) * DOUBLE '{share}')"
        low = f"element_at(a, CAST(floor{at} AS integer) + 1)"
        high = f"element_at(a, CAST(ceiling{at} AS integer) + 1)"
        return self._of_sorted(expr, f"{low} + ({high} - {low}) * ({at} - floor{at})")

    @staticmethod
    def _of_sorted(expr: str, value: str) -> str:
        """``value``, an expression on ``a``, the array of the column's values in order, as DOUBLE, NULL left out."""
        values = f"array_agg(CAST({expr} AS DOUBLE)) FILTER (WHERE {expr} IS NOT NULL)"
        return f"element_at(transform(ARRAY[array_sort({values})], a -> {value}), 1)"

    def error_codes(self, error: BaseException) -> list[str]:
        name = getattr(error, "error_name", None)  # INVALID_CAST_ARGUMENT
        return [name] if isinstance(name, str) and re.fullmatch(r"[A-Z][A-Z0-9_]*", name) else []

    def utc_session(self) -> str:
        return "SET TIME ZONE 'UTC'"  # the driver keeps it, and sends it with each statement; else the machine's

    def limit_connection(self, connection: Any, seconds: int) -> None:
        current = _run(connection, "SHOW SESSION LIKE 'query_max_run_time'")
        if not (current and _trino_seconds(current[1]) < seconds):  # a lower one, of the server or the URL, stays
            _run(connection, f"SET SESSION query_max_run_time = '{seconds}s'")

    def limit(self, limit: int, offset: int = 0, ordered: bool = False) -> str:
        return (f"OFFSET {int(offset)} ROWS " if offset else "") + f"LIMIT {int(limit)}"


def _trino_seconds(duration: str) -> float:
    """A duration as Trino writes it: ``100.00d``."""
    number, unit = re.fullmatch(r"([\d.]+)\s*([a-z]+)", duration).groups()
    return float(number) * {"ns": 1e-9, "us": 1e-6, "ms": 1e-3, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]


DIALECTS: dict[str, Dialect] = {n: d for d in (DuckDB(), Postgres(), Snowflake(), Databricks(), BigQuery(),
                                          SQLServer(), Oracle(), MariaDB(), SQLite(), ClickHouse(), Trino(), Redshift())
                                for n in (d.names or (d.name,))}


def as_offered(report: Report, dialect: Dialect) -> Report:
    """``report`` as ``dialect`` offers it: no median on the fields that list no ``measures`` where the database has
    none. A listed one stays, and is refused (``engine``, ``query``)."""
    if dialect.default_median:
        return report
    fields = tuple(
        f if "measures" in f.model_fields_set or Aggregation.MEDIAN not in f.measures else
        f.model_copy(update={"measures": tuple(a for a in f.measures if a is not Aggregation.MEDIAN)})
        for f in report.fields)
    return report.model_copy(update={"fields": fields})


def for_name(name: str) -> Dialect:
    """The dialect for a SQLAlchemy dialect name (``engine.dialect.name``)."""
    try:
        return DIALECTS[name]
    except KeyError:
        raise ValueError(f"unsupported database {name!r}; supported: {', '.join(sorted(DIALECTS))}") from None
