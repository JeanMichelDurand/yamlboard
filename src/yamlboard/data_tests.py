"""Data tests: assertions on a report's SQL result, each run as one query on the datasource.

A test counts the rows that break it, so no data comes into Python. ``not_null`` and ``accepted_values`` are one test
per column; ``unique`` is one test for its columns together. Columns are written as the report's SQL names them
(``Dialect.ref``: the case folds as it does in the report). The expression is the report author's own SQL, like the
report's, and is the only text not bound or quoted.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from yamlboard import query as q
from yamlboard.dialects import Dialect
from yamlboard.schema import DataTest, Report


@dataclass(frozen=True)
class Check:
    """One runnable assertion: ``label`` names it, ``statement`` returns one number, ``verdict`` judges it."""

    label: str
    statement: q.Statement
    bounds: tuple[int | None, int | None] | None = None  # row_count: the number is the rows, not the failures


def verdict(check: Check, n: int) -> tuple[bool, str]:
    """Whether the check passed, and what to say of the number ``n`` its query returned."""
    if check.bounds is not None:
        low, high = check.bounds
        wanted = " and ".join(p for p in (f"min {low}" if low is not None else "", f"max {high}" if high is not None else "") if p)
        ok = (low is None or n >= low) and (high is None or n <= high)
        return ok, f"{n} rows, wanted {wanted}"
    return n == 0, f"{n} failing rows"


def build(report: Report, dialect: Dialect, params: Mapping[str, Any]) -> list[Check]:
    """The checks of every test of the report."""
    out: list[Check] = []
    source, binds = q.base_query(report, dialect, params)
    for test in report.tests:
        out += _checks(test, dialect, source, binds)
    return out


def _stmt(select: str, source: str, binds: dict[str, Any], where: str = "") -> q.Statement:
    return q.Statement("\n".join(p for p in (f"SELECT {select} AS n", source, where) if p), dict(binds))


def _label(test: DataTest, default: str) -> str:
    return f"{test.name}: {default}" if test.name else default


def _checks(test: DataTest, d: Dialect, source: str, binds: dict[str, Any]) -> list[Check]:
    kind = test.kind
    if kind == "not_null":
        return [Check(_label(test, f"not_null({c})"), _stmt("count(*)", source, binds, f"WHERE {d.ref(c)} IS NULL"))
                for c in test.not_null]
    if kind == "unique":
        cols = ", ".join(d.ref(c) for c in test.unique)
        nulls = " AND ".join(f"{d.ref(c)} IS NOT NULL" for c in test.unique)
        inner = f"SELECT 1 AS yb_one\n{source}\nWHERE {nulls}\nGROUP BY {cols}\nHAVING count(*) > 1"
        return [Check(_label(test, f"unique({', '.join(test.unique)})"),
                      q.Statement(f"SELECT count(*) AS n\nFROM (\n{inner}\n) yb_dupes", dict(binds)))]
    if kind == "accepted_values":
        out = []
        for col, values in test.accepted_values.items():
            b = dict(binds)
            names = []
            for i, v in enumerate(values):
                b[f"yb_t{i}"] = v
                names.append(f":yb_t{i}")
            where = f"WHERE {d.ref(col)} IS NOT NULL AND {d.ref(col)} NOT IN ({', '.join(names)})"
            out.append(Check(_label(test, f"accepted_values({col})"), q.Statement(
                f"SELECT count(*) AS n\n{source}\n{where}", b)))
        return out
    if kind == "row_count":
        rc = test.row_count
        return [Check(_label(test, "row_count"), _stmt("count(*)", source, binds), (rc.min, rc.max))]
    expr = (test.expression or "").strip().rstrip(";")
    return [Check(_label(test, f"expression({' '.join(expr.split())[:60]})"),
                  _stmt(f"coalesce(sum(CASE WHEN ({expr}\n) THEN 0 ELSE 1 END), 0)", source, binds))]
