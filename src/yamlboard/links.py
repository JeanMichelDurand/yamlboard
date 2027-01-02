"""Links from a value to another report, filtered on it (a field's ``link``).

A link is an address of the board, as a reader could copy it from the target's own page: the target checks it like any
other (``url_state.read``), binds its values and applies its own rights and reader values. ``href`` gives none when the
target would not filter on exactly the value shown: read back, the address must say the same.

Pure: no Streamlit here; ``problems`` is what ``yamlboard validate`` refuses.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlencode

import pandas as pd

from yamlboard import query as q
from yamlboard import settings, times, url_state
from yamlboard.i18n import ENGLISH, tr
from yamlboard.said import Said, under
from yamlboard.schema import READER_PREFIX, FieldDef, FieldType, LinkDef, Parameter, Report

# A longer address makes no link: nginx refuses a request line past 8 kB as it comes (large_client_header_buffers), and
# the board's own host and path come before this.
MAX_HREF = 4_000
MAX_WHOLE = 2**53 - 1  # the largest a number box of the browser holds exactly

# The types a value goes to unchanged, by its own.
_TO = {
    FieldType.STRING: (FieldType.STRING,),
    FieldType.INTEGER: (FieldType.INTEGER, FieldType.NUMBER, FieldType.STRING),
    FieldType.NUMBER: (FieldType.NUMBER, FieldType.INTEGER),
    FieldType.BOOLEAN: (FieldType.BOOLEAN,),
    FieldType.DATE: (FieldType.DATE, FieldType.TIMESTAMP),
    FieldType.TIMESTAMP: (FieldType.TIMESTAMP,),
}


class _NoLinkError(ValueError):
    """A value the target could not filter on exactly."""


def problems(report: Report, reports: Mapping[str, Report]) -> list[str]:
    """What is wrong in ``report``'s links, given every report of the folder."""
    out = []
    for i, f in enumerate(report.fields):
        if f.link and not f.exclude:
            target = reports.get(f.link.report)
            found = _problems(report, f.link, target)
            if target and not all(_named_alone(target.told(lang), {k: r.told(lang) for k, r in reports.items()})
                                  for lang in {ENGLISH, *target.translations}):
                found.append(f"another report has the title of {target.id!r}: an address names a report by its title")
            out += [under(f"link of field {f.name!r}: ", p, "result_columns", i, "link") for p in found]
    return out


def _named_alone(target: Report, reports: Mapping[str, Report]) -> bool:
    return sum(r.name == target.name for r in reports.values() if r.active) <= 1


def _problems(report: Report, link: LinkDef, target: Report | None) -> list[str]:
    if target is None:
        return [Said(f"no report {link.report!r} (its id), or it does not load", ("report",))]
    out = []
    can = [n for n, f in target.field_map.items() if f.filterable]
    for name, source in link.filters.items():
        field, at = target.field_map.get(name), ("filters", name)
        if field is None:
            out.append(Said(f"{name!r} is not a field of report {target.id!r}", at, can))
        elif not field.filterable:
            out.append(Said(f"{name!r} is not filterable in report {target.id!r}", at, can))
        else:
            out += [Said(p, at) for p in _misfit(report.field_map[source], field.type, name)]
    params = target.param_map
    for name, source in link.parameters.items():
        if name.startswith(READER_PREFIX) or name not in params:
            out.append(Said(f"{name!r} is not a parameter of report {target.id!r}", ("parameters", name), params))
        else:
            out += [Said(p, ("parameters", name)) for p in _misfit(report.field_map[source], params[name].type, name)]
    for r in target.ranges:
        if (r.start in link.parameters) is not (r.end in link.parameters):
            out.append(Said(f"{r.start!r} and {r.end!r} are one range of report {target.id!r}: give both", ("parameters",)))
    return out


def _misfit(source: FieldDef, to: FieldType, name: str) -> list[str]:
    return [] if to in _TO[source.type] else [f"{source.name!r} is {source.type.value}, {name!r} is {to.value}"]


def _own(field: FieldDef, v: Any) -> Any:
    """A result's value as its field's type, exactly: a driver may give 0 for false, a text for a date."""
    if v is None or (pd.api.types.is_scalar(v) and pd.isna(v)):
        raise _NoLinkError
    if isinstance(v, pd.Timestamp) and v.nanosecond:
        raise _NoLinkError
    if isinstance(v, Decimal):
        whole = v == v.to_integral_value()
        n: Any = int(v) if whole else float(v)
        if not whole and Decimal(repr(n)) != v:  # more digits than a number of the address keeps
            raise _NoLinkError
        v = n
    v = v.item() if hasattr(v, "item") and not isinstance(v, date) else v
    if isinstance(v, float) and not math.isfinite(v):
        raise _NoLinkError
    if field.type is FieldType.STRING:
        if isinstance(v, str) or (isinstance(v, int) and not isinstance(v, bool)):
            return str(v)
        raise _NoLinkError
    if field.type is FieldType.BOOLEAN:
        if v in (0, 1):  # True and False too
            return bool(v)
        raise _NoLinkError
    if field.type.temporal:
        at = times.parse_date(v) if times.is_day(v) else times.parse_timestamp(v)
        if field.type is FieldType.DATE and isinstance(at, datetime):
            if at.time() != time():
                raise _NoLinkError
            return at.date()
        return at
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise _NoLinkError
    return int(v) if float(v).is_integer() else v


def _to(ftype: FieldType, v: Any) -> Any:
    """A value of ``_own`` as the target's type, unchanged."""
    if ftype is FieldType.INTEGER and isinstance(v, float):
        raise _NoLinkError
    return str(v) if ftype is FieldType.STRING else v


def _across(source: FieldDef, to: FieldDef | Parameter, v: Any) -> Any:
    """An instant of ``source`` as ``to`` holds its own: one may be a time of the board's clock (``local_time``)."""
    return to.typed(source.instant(v)) if to.type is FieldType.TIMESTAMP else v


def _box(p: Parameter, v: Any) -> Any:
    """What the date box of ``p`` shows of one of its values: a day of the board's clock."""
    return times.wall(v, p.zone) if isinstance(v, datetime) else v


def _one_of(p: Parameter, v: Any) -> Any:
    return (v,) if p.multiple else v


def _filter(field: FieldDef, v: Any) -> q.Filter:
    if field.type is FieldType.TIMESTAMP and times.is_day(v):  # a day: all of it
        return q.Filter(field.name, "between", (v, v))
    return q.Filter(field.name, "in", (_to(field.type, v),))


def _parameter(ftype: FieldType, v: Any) -> Any:
    """A parameter's value, as its box on the page holds it."""
    v = _to(ftype, v)
    if ftype.temporal:  # a date box
        if isinstance(v, datetime) and v.time() != time():
            raise _NoLinkError
        return v if ftype is FieldType.DATE or isinstance(v, datetime) else datetime.combine(v, time())
    if ftype.numeric and abs(v) > MAX_WHOLE:
        raise _NoLinkError
    if ftype is FieldType.STRING and any(c in v for c in "\r\n"):  # a text box holds one line
        raise _NoLinkError
    return float(v) if ftype is FieldType.NUMBER else v


def href(report: Report, link: LinkDef, target: Report, row: Mapping[str, Any], framed: bool = False) -> str | None:
    """The address of ``target`` filtered on ``row``'s values, relative to the Reports page. None: a value is empty, or
    the target would refuse it or filter on another one, or a value the link needs is not in ``row``.

    The target keeps its view's filters on its other fields. What the address says is written whole, even where it is the
    target's default: the browser may hold other settings of that report, and one filter, period or parameter in the
    address keeps all of those out (``local_settings.restored_keys``). ``framed``: an address of the page for other
    applications, which names a report by its id."""
    fields, params = target.field_map, target.param_map
    try:
        mine = [_filter(fields[name], _across(at := report.field_map[source], fields[name], _own(at, row[source])))
                for name, source in link.filters.items()]
        values = {name: _one_of(p := params[name], _parameter(p.type, _box(p, _across(at := report.field_map[source], p, _own(at, row[source])))))
                  for name, source in link.parameters.items()}
    except (_NoLinkError, KeyError, ValueError, TypeError, OverflowError):  # a KeyError: what `problems` refuses
        return None
    if q.check_rules(target, dict(values)):
        return None
    query = {"report": target.id if framed else target.name}
    if mine:
        filters = [f for f in settings.view_filters(target) if f.field not in link.filters] + mine
        query[url_state.filters_key(target.id)] = json.dumps(settings.filter_entries(filters), separators=(",", ":"),
                                                             ensure_ascii=False)
    periods = {r.start: settings.CUSTOM for r in target.ranges if r.start in values}
    query |= {url_state.period_key(target.id, k): v for k, v in periods.items()}
    query |= {url_state.param_key(target.id, k): url_state._text(v) for k, v in values.items()}
    read = url_state.read(target, query)
    if read.skipped or (mine and read.filters != filters) or read.params != values or read.periods != periods:
        return None
    text = "?" + urlencode(query, quote_via=quote)
    return text if len(text) <= MAX_HREF else None


def targets(report: Report, reports: Mapping[str, Report], shown: Sequence[str]) -> dict[str, Report]:
    """The report each field of ``shown`` links to, among ``reports``, those the reader may open: a link to another one
    leaves no trace."""
    out = {}
    for name in shown:
        field = report.field_map.get(name)
        target = reports.get(field.link.report) if field and field.link else None
        if target and target.active and _named_alone(target, reports) and not _problems(report, field.link, target):
            out[name] = target
    return out


def hrefs(report: Report, name: str, target: Report, df: pd.DataFrame, framed: bool = False) -> list[str | None]:
    """The address behind each value of column ``name`` of ``df``."""
    link = report.field_map[name].link
    needed = list(dict.fromkeys([*link.filters.values(), *link.parameters.values()]))
    if any(n not in df.columns for n in needed):
        return [None] * len(df)
    rows = zip(*(df[n] for n in needed), strict=True)
    return [href(report, link, target, dict(zip(needed, r, strict=True)), framed) for r in rows]


def words(report: Report, name: str, target: Report) -> str:
    """What the link of field ``name`` says: its label, or the report it opens."""
    return report.field_map[name].link.label or tr("Open {report}", report=target.title)


SHOWN = r"#v=(.*)$"  # what a pivot's cell shows of the address ``as_links`` puts in it


def as_links(report: Report, name: str, target: Report, df: pd.DataFrame) -> pd.DataFrame | None:
    """``df`` with the values of column ``name`` as addresses, each followed by the value (``SHOWN``), an empty one left
    empty: what Streamlit's link column takes. None when a value has no address: that column would open whatever the
    value says, an address someone put in the data included, so it holds addresses made here or is not used."""
    found = hrefs(report, name, target, df)
    out: list[str | None] = []
    for h, v in zip(found, df[name], strict=True):
        if pd.isna(v):
            out.append(None)
        elif h is None:
            return None
        else:
            out.append(f"{h}#v={quote(str(v), safe='')}")  # the column decodes what SHOWN finds
    return df.assign(**{name: out}) if any(out) else None
