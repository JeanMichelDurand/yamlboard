"""Asking a database which version of the data it has: what ``versions`` is given to ask with, and ``yamlboard check`` runs once."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import Connection, TextClause

from yamlboard import one_statement, running, versions
from yamlboard.engine import LimitedUrl, dialect_of, engine_for, execute
from yamlboard.query import Statement

LIMIT = int(versions.LIMIT)


def plain(value: Any) -> Any:
    """A driver's value as Python's own, which ``versions`` compares: some give numpy's numbers."""
    return value.item() if type(value).__module__ == "numpy" and hasattr(value, "item") else value


def look(url: str, sql: str, begun: Callable[[bool], None]) -> list[list[tuple[str, Any]]]:
    """Ask the version ``sql`` says, as any statement: one query, rolled back, stopped at its limit. Two rows at most, the columns
    of each by pairs. It is not in the run log: one every few seconds would fill it. ``begun``: ``versions.Ask``'s."""
    engine = engine_for(LimitedUrl(url, min(getattr(url, "timeout", None) or LIMIT, LIMIT)))
    dialect = dialect_of(engine)
    if (why := one_statement.problem(sql, dialect.name)) and why.certain:
        raise NotOneQuery(str(why))

    def read(con: Connection, text_: TextClause, binds: dict[str, Any]) -> list[list[tuple[str, Any]]]:
        with con.execute(text_, binds) as result:
            names = list(result.keys())
            return [list(zip(names, map(plain, row), strict=True)) for row in result.fetchmany(2)]

    with running.making(None):  # for all the readers: no one who leaves stops it
        return execute(engine, Statement(f"SELECT * FROM (\n{sql}\n) yb_version {dialect.limit(2)}", {}), read, begun)[0]


class NotOneQuery(ValueError):
    """A version whose SQL is not one query. Its text quotes nothing of it."""


def look_failure(e: Exception) -> str:
    """Why a look failed, for the log: nothing of a row, nor of the SQL."""
    if isinstance(e, NotOneQuery):
        return str(e)
    return getattr(e, "without_data", "").partition(". Its text is left out")[0] or type(e).__name__
