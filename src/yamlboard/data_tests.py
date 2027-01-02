"""Data tests: assertions on a report's SQL result, each run as one query on the datasource.

A test counts the rows that break it, so no data comes into Python. ``not_null`` and ``accepted_values`` are one test
per column; ``unique`` is one test for its columns together. Columns are written as the report's SQL names them
(``Dialect.ref``: the case folds as it does in the report). The expression is the report author's own SQL, like the
report's, and is the only text not bound or quoted.

A test with a ``reader`` runs as that signed-in reader (``seen``): the rows are those the board would return them. It
fails where it would prove nothing: a reader the board refuses, or one who gets no row.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from yamlboard import query as q
from yamlboard.access import ACCESS_FILE, Access, Reader, can_see
from yamlboard.dialects import Dialect
from yamlboard.said import hushed
from yamlboard.schema import AsReader, DataTest, Report


@dataclass(frozen=True)
class Check:
    """One runnable assertion: ``label`` names it, ``statement`` returns one number, ``verdict`` judges it."""

    label: str
    statement: q.Statement
    bounds: tuple[int | None, int | None] | None = None  # row_count: the number is the rows, not the failures
    listed: int | None = None  # sees: the number is how many of the listed values have a row
    needs_rows: bool = True  # with no row at all it would pass on nothing
    at: int | None = None  # the test's place in the report's ``tests``
    plain: str = ""  # the label without its reader, who can be a person, and without a text of its expression


@dataclass(frozen=True)
class Seen:
    """What a test's reader gets: the ``values`` bound, and why the board shows them no report at all (``refused``)."""

    values: Mapping[str, tuple[Any, ...]]
    refused: str | None = None


NO_ROWS = "no rows for this reader: the test proves nothing"


def by_reader(tests: Iterable[DataTest]) -> list[tuple[AsReader | None, list[DataTest]]]:
    """The tests of each reader (None: of nobody), in the order the file first names them."""
    out: list[tuple[AsReader | None, list[DataTest]]] = []
    for test in tests:
        for reader, theirs in out:
            if reader == test.reader:
                theirs.append(test)
                break
        else:
            out.append((test.reader, [test]))
    return out


def seen(reader: AsReader, report: Report, rules: Access | None) -> Seen:
    """What the board gives ``reader`` of ``report``: through ``rules`` (``access.yml``) for an account, or the
    ``values`` written. ``ValueError``: the test cannot run as this reader."""
    if reader.values:
        if stray := sorted(set(reader.values) - set(report.reader_values)):
            raise ValueError(f"the report binds no {', '.join(':reader_' + n for n in stray)}")
        if missing := sorted(set(report.reader_values) - set(reader.values)):
            raise ValueError(f"the report also binds {', '.join(':reader_' + n for n in missing)}: give its values, "
                             "[] for none")
        return Seen(reader.values)
    if rules is None:
        raise ValueError(f"the test names an account but the folder has no {ACCESS_FILE}")
    if unknown := rules.undefined_values(report.reader_values):
        raise ValueError(f"reader values not defined in {ACCESS_FILE} `reader`: {', '.join(unknown)}")
    who = Reader(email=reader.email, domain=reader.domain or (reader.email.rpartition("@")[2] if reader.email else None),
                 groups=frozenset(reader.groups), roles=frozenset(reader.roles))
    refused = rules.refusal(who)
    if refused is None and not can_see(report.rights, rules.rights_of(who)):
        refused = f"it needs one of the rights {', '.join(report.rights)}"
    given = rules.reader_values(who)
    return Seen({n: given[n] for n in report.reader_values}, refused)


def shows_nothing(check: Check) -> bool:
    """``row_count: {max: 0}``: the one test a reader the board refuses can pass."""
    return check.bounds is not None and check.bounds[1] == 0


def refused_verdict(who: Seen, n: int) -> tuple[bool, str]:
    """The verdict of ``shows_nothing`` for a reader the board refuses, whose SQL returned ``n`` rows. Rows their own
    values give stay hidden by the refusal; rows without any value are the SQL's mistake."""
    if n and who.values and not any(who.values.values()):
        return False, f"{n} rows for a reader without values"
    return True, f"the board does not show them this report: {who.refused}"


def rows(report: Report, dialect: Dialect, params: Mapping[str, Any]) -> q.Statement:
    """How many rows the report has."""
    source, binds = q.base_query(report, dialect, params)
    return _stmt("count(*)", source, binds)


def verdict(check: Check, n: int) -> tuple[bool, str]:
    """Whether the check passed, and what to say of the number ``n`` its query returned."""
    if check.bounds is not None:
        low, high = check.bounds
        wanted = " and ".join(p for p in (f"min {low}" if low is not None else "", f"max {high}" if high is not None else "") if p)
        ok = (low is None or n >= low) and (high is None or n <= high)
        return ok, f"{n} rows, wanted {wanted}"
    if check.listed is not None:
        return n == check.listed, f"values listed without a row: {check.listed - n} of {check.listed}"
    return n == 0, f"{n} failing rows"


def build(report: Report, dialect: Dialect, params: Mapping[str, Any],
          tests: Iterable[DataTest] | None = None) -> list[Check]:
    """The checks of every test of the report, or of ``tests``."""
    out: list[Check] = []
    source, binds = q.base_query(report, dialect, params)
    for test in report.tests if tests is None else tests:
        place = next((i for i, t in enumerate(report.tests) if t is test), None)
        whose = f"as {test.reader.label}: " if test.reader else ""
        out += [replace(c, at=place, plain=hushed(c.label.removeprefix(whose), quotes="'"))
                for c in _checks(test, dialect, source, binds)]
    if lists := {k: v for k, v in q.coerce_parameters(report, params).items() if isinstance(v, tuple) and k in report.param_map}:  # in a test's own SQL
        out = [replace(c, statement=q.Statement(*q.expanded(c.statement.sql, {**c.statement.binds, **lists}))) for c in out]
    return out


def _stmt(select: str, source: str, binds: dict[str, Any], where: str = "") -> q.Statement:
    return q.Statement("\n".join(p for p in (f"SELECT {select} AS yb_n", source, where) if p), dict(binds))


def _label(test: DataTest, default: str) -> str:
    named = f"{test.name}: {default}" if test.name else default
    return f"as {test.reader.label}: {named}" if test.reader else named


def _in(d: Dialect, col: str, values: Iterable[Any], binds: dict[str, Any]) -> str:
    """``col IN (...)``, each value bound in ``binds``."""
    names = []
    for i, v in enumerate(values):
        binds[f"yb_t{i}"] = v
        names.append(f":yb_t{i}")
    return f"{d.column(d.ref(col))} IN ({', '.join(names)})"


def _sees(test: DataTest, d: Dialect, source: str, binds: dict[str, Any]) -> list[Check]:
    """Two checks per column: no row holds another value, and each value listed has a row."""
    out = []
    for col, listed in test.sees.items():
        ref, b = d.column(d.ref(col)), dict(binds)
        values = list(dict.fromkeys(v for v in listed if v is not None))
        null = None in listed
        among = _in(d, col, values, b) if values else "1 = 0"
        other = f"({ref} IS NOT NULL AND NOT ({among}))" + ("" if null else f" OR {ref} IS NULL")
        found = f"count(DISTINCT CASE WHEN {among} THEN {ref} END)" if values else "0"
        if null:
            found += f" + coalesce(max(CASE WHEN {ref} IS NULL THEN 1 ELSE 0 END), 0)"
        out.append(Check(_label(test, f"sees({col})"), _stmt("count(*)", source, b, f"WHERE {other}"), needs_rows=False))
        out.append(Check(_label(test, f"sees({col}), every value"), _stmt(found, source, b),
                         listed=len(values) + null, needs_rows=False))
    return out


def _checks(test: DataTest, d: Dialect, source: str, binds: dict[str, Any]) -> list[Check]:
    kind = test.kind
    if kind == "not_null":
        return [Check(_label(test, f"not_null({c})"), _stmt("count(*)", source, binds, f"WHERE {d.column(d.ref(c))} IS NULL"))
                for c in test.not_null]
    if kind == "unique":
        cols = ", ".join(d.column(d.ref(c)) for c in test.unique)
        nulls = " AND ".join(f"{d.column(d.ref(c))} IS NOT NULL" for c in test.unique)
        inner = f"SELECT 1 AS yb_one\n{source}\nWHERE {nulls}\nGROUP BY {cols}\nHAVING count(*) > 1"
        return [Check(_label(test, f"unique({', '.join(test.unique)})"),
                      q.Statement(f"SELECT count(*) AS yb_n\nFROM (\n{inner}\n) yb_dupes", dict(binds)))]
    if kind == "accepted_values":
        out = []
        for col, values in test.accepted_values.items():
            b = dict(binds)
            where = f"WHERE {d.column(d.ref(col))} IS NOT NULL AND NOT ({_in(d, col, values, b)})"
            out.append(Check(_label(test, f"accepted_values({col})"), q.Statement(
                f"SELECT count(*) AS yb_n\n{source}\n{where}", b)))
        return out
    if kind == "sees":
        return _sees(test, d, source, binds)
    if kind == "row_count":
        rc = test.row_count
        return [Check(_label(test, "row_count"), _stmt("count(*)", source, binds), (rc.min, rc.max), needs_rows=False)]
    expr = (test.expression or "").strip().rstrip(";")
    return [Check(_label(test, f"expression({' '.join(expr.split())[:60]})"),
                  _stmt(f"coalesce(sum(CASE WHEN ({expr}\n) THEN 0 ELSE 1 END), 0)", source, binds))]
