"""The list a reader picks a parameter's or a filter's value from, searched in the database (``schema.ChoicesDef``,
docs/design/search-and-request.md).

A list with a ``sql`` of its own is read as a small report (``listing``), whose fields are the columns shown and those that narrow
it. So its statements are the query builder's: every value bound, the reader's among them, the columns matched ignoring case, and
one that fails said the same way. A field's list without a ``sql`` is the report's own rows.

Pure: no Streamlit, no database.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from functools import lru_cache
from typing import Any

from yamlboard import one_statement
from yamlboard import query as q
from yamlboard.dialects import Dialect
from yamlboard.i18n import tr
from yamlboard.schema import ChoicesDef, FieldDef, FieldType, Match, Parameter, Report

Item = Parameter | FieldDef  # what has the choices


def kind(item: Item) -> str:
    return "field" if isinstance(item, FieldDef) else "parameter"


def where(item: Item) -> str:
    """What a message calls its choices."""
    return f"choices of the {kind(item)} {item.name!r}"


def datasource(report: Report, item: Item) -> str | None:
    """Where the list is read; None: with the report's own rows."""
    c = item.choices
    return None if c is None or c.sql is None else c.datasource or report.datasource


def apart(report: Report, item: Item) -> bool:
    """Whether the list is read elsewhere than the report's rows: on a datasource that is not the report's, or beside its ``sources``."""
    name = datasource(report, item)
    return name is not None and (bool(report.sources) or name != report.datasource)


def chosen(fields: Mapping[str, FieldDef], filters: Iterable[q.Filter]) -> dict[str, list[Any]]:
    """The values filtered on, by field, of the fields whose list has their labels (``by_value``): a page that has such filters asks for them."""
    out: dict[str, list[Any]] = {}
    for f in filters:
        if f.op in ("in", "not_in") and (c := fields[f.field].choices) and c.sql:
            out[f.field] = list(dict.fromkeys([*out.get(f.field, ()), *(v for v in f.values if v is not None)]))
    return {name: values for name, values in out.items() if values}


def picked(report: Report, params: Mapping[str, Any]) -> dict[str, tuple[Any, ...]]:
    """The same for the parameters that have a list: what ``params`` holds of each, for the page to ask for its labels."""
    held = ((p.name, params.get(p.name)) for p in report.parameters if p.choices)
    return {name: value if isinstance(value, tuple) else (value,) for name, value in held if value not in (None, "")}


@lru_cache(maxsize=256)
def _listing(text: str) -> Report:
    return Report.model_validate_json(text)


def listing(report: Report, item: Item) -> Report:
    """The list of ``item``, one that has a ``sql``, as a report: its fields are what is shown, then what narrows it."""
    c = item.choices
    targets = report.field_map if isinstance(item, FieldDef) else report.param_map
    columns: dict[str, dict[str, Any]] = {name: {"name": name, "type": FieldType.STRING} for name in c.shown}
    for column, name in c.narrowed_by.items():
        columns[column] = {"name": column, "type": targets[name].type, "local_time": targets[name].local_time}
    columns[c.value] = {"name": c.value, "type": item.type}
    return _listing(Report.model_construct(
        id=report.id, title=report.title, datasource=datasource(report, item), sql=c.sql, first_day=report.first_day, time_zone=report.time_zone, cache=report.cache,
        fields=tuple(FieldDef(**col, filterable=True) for col in columns.values())).model_dump_json(
            include={"id", "title", "datasource", "sql", "first_day", "time_zone", "cache", "fields"}))


@lru_cache(maxsize=256)
def _unsafe(sql: str, database: str) -> bool:
    return (why := one_statement.problem(sql, database)) is not None and why.certain


def check(listed: Report, dialect: Dialect) -> None:
    """``query.NotAllowed`` for a list whose SQL is certain not to be one query: a page never sends it, validated or not."""
    if _unsafe(listed.sql, dialect.name):
        raise q.NotAllowed(tr("This list is not read: its SQL is not one query."))


def bound(listed: Report, reader: Mapping[str, Sequence[Any]] | None) -> dict[str, Any]:
    """What binds the list's reader values, and only those; ``query.NotAllowed`` when one is not given."""
    return q.coerce_parameters(listed, {}, {n: v for n, v in (reader or {}).items() if n in listed.reader_values})


def narrowing(item: Item, params: Mapping[str, Any], filters: Iterable[q.Filter] = ()) -> list[q.Filter]:
    """What is chosen already, as filters on the list's columns: a parameter's value, a field's filters. What is not chosen
    narrows nothing, nor does a filter on a part of a text or on a range: the column need not be shown, and it would be learnt
    letter by letter."""
    out = []
    for column, name in item.choices.narrowed_by.items():
        if isinstance(item, FieldDef):
            out += [replace(f, field=column) for f in filters if f.field == name and f.op == "in"]
        elif (value := params.get(name)) not in (None, "", ()):
            out.append(q.Filter(column, "in", value if isinstance(value, tuple) else (value,)))
    return out


def ready(c: ChoicesDef, text: str) -> bool:
    """Whether ``text`` is long enough to be searched."""
    return len(text) >= c.min_length


def search(report: Report, item: Item, dialect: Dialect, text: str, params: Mapping[str, Any] | None = None, filters: Sequence[q.Filter] = (),
           reader: Mapping[str, Sequence[Any]] | None = None, columns_map: Mapping[str, str] | None = None) -> q.Statement:
    """The choices that have ``text``, one more than the limit: it says that there are others. ``params``: the report's, typed.
    ``filters``: the report's, those of other fields. ``columns_map``: the list's, or the report's when the list is its own rows."""
    c = item.choices
    if not ready(c, text):
        raise q.NotAllowed(f"{where(item)}: a search starts at {c.min_length} characters")
    if c.sql is None:
        others = [f for f in filters if f.field != item.name]
        return q.search_values(report, dialect, params or {}, item.name, c.search.get(item.name, Match.ANYWHERE), text, others, c.limit + 1, columns_map)
    listed = listing(report, item)
    return q.search_choices(listed, dialect, bound(listed, reader), c.search, text, c.shown, narrowing(item, params or {}, filters), c.limit + 1, columns_map)


def by_value(report: Report, item: Item, dialect: Dialect, values: Sequence[Any], reader: Mapping[str, Sequence[Any]] | None = None,
             columns_map: Mapping[str, str] | None = None, params: Mapping[str, Any] | None = None, filters: Sequence[q.Filter] = ()) -> q.Statement:
    """The rows of the list for ``values``, chosen already: their labels. ``params`` and ``filters``: what narrows the list now. One
    that is not among the rows may not exist, be out of the list as it is narrowed, or not be the reader's to see: nothing tells which."""
    listed, c = listing(report, item), item.choices
    return q.search_choices(listed, dialect, bound(listed, reader), {}, "", c.shown,
                            [q.Filter(c.value, "in", tuple(values)), *narrowing(item, params or {}, filters)], len(values) + 1, columns_map)


def exact(report: Report, item: Item, dialect: Dialect, text: str, params: Mapping[str, Any], filters: Sequence[q.Filter],
          reader: Mapping[str, Sequence[Any]] | None, columns_map: Mapping[str, str] | None) -> q.Statement | None:
    """The row whose value is what is typed, for a search that found more than it lists: it may be past them. None: the text is no
    value of its type, or the value is not searched."""
    c = item.choices
    if not text or c.sql is not None and c.value not in c.search:
        return None
    try:
        value = q.coerce(item.type, text)
    except (TypeError, ValueError):
        return None
    if c.sql is not None:
        stmt = by_value(report, item, dialect, [value], reader, columns_map, params, filters)
    else:
        others = [f for f in filters if f.field != item.name]
        stmt = q.distinct_values(report, dialect, params, item.name, [*others, q.Filter(item.name, "in", (value,))], 1, columns_map)
    return q.searched_for(stmt, value, text)


def probe(report: Report, item: Item, dialect: Dialect, reader: Mapping[str, Sequence[Any]] | None = None) -> q.Statement:
    """No rows: the columns of the list, for ``columns``."""
    listed = listing(report, item)
    return q.probe(listed, dialect, bound(listed, reader))


def sample(item: Item) -> Any:
    """A value of its type, to try ``by_value`` with."""
    return 0 if item.type.numeric else "yamlboard"
