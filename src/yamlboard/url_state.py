"""A report's filters, periods and parameters in the page address, so a link reopens the filtered view.

The keys are the session-state keys of the same settings, so the browser's stored settings
(``local_settings.restored_keys``) leave alone what the link sets:

- ``<rid>:filters``: the filters as JSON, ``[{"field": ..., "op": ..., "values": [...]}]`` (``settings.filter_entries``);
- ``<rid>:period:<start>``: a range's period by name (``last_7_days``, ``custom``);
- ``<rid>:param:<name>``: a parameter's value as text, ISO-8601 for dates. Only a value that differs from the
  report's default is written.

A value the report does not allow now (a field gone, a value not of its type, an unknown period) is left out, and
``read`` says why. The signed-in reader's row-level security values are never read from here: they are not report
parameters, and ``query.coerce_parameters`` trusts only those the board's sign-in gives.

``report`` names the report as the list shows it (``labels``). ``open`` names it by its id, once: the link of an alert,
which another report's title cannot take.

Pure: no Streamlit here; ``report_view`` reads and writes ``st.query_params`` with it.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from yamlboard import query as q
from yamlboard import settings, times
from yamlboard.i18n import tr
from yamlboard.schema import FieldType, Report

OPEN = "open"  # the address key that names a report by its id


def labels(reports: Iterable[Report]) -> dict[str, str]:
    """What the list calls each report, by its id: its name, with its id after it when another has that name. The list, as
    the address, finds its choice again by this text."""
    names = {r.id: r.name for r in reports}
    held = Counter(names.values())
    return {rid: name if held[name] == 1 else f"{name} ({rid})" for rid, name in names.items()}


def named(report: Report, text: str) -> bool:
    """Whether ``text`` is what the list calls ``report``, in any language."""
    return any(text in (name, f"{name} ({report.id})") for name in report.names())

BOOLEANS = {"true": True, "1": True, "yes": True, "false": False, "0": False, "no": False}


def filters_key(rid: str) -> str:
    return f"{rid}:filters"


def period_key(rid: str, start: str) -> str:
    return f"{rid}:period:{start}"


def param_key(rid: str, name: str) -> str:
    return f"{rid}:param:{name}"


def is_link_key(key: str) -> bool:
    """A query parameter this module writes, for any report."""
    return key.endswith(":filters") or ":period:" in key or ":param:" in key


@dataclass
class Link:
    """What a page address sets for one report. None or absent: the address does not set it."""

    filters: list[q.Filter] | None = None
    periods: dict[str, str] = field(default_factory=dict)  # range start -> period name
    params: dict[str, Any] = field(default_factory=dict)  # parameter name -> typed value
    skipped: list[str] = field(default_factory=list)  # why each value left out was left out


def _param(ftype: FieldType, text: str) -> Any:
    """A parameter's value from its text; ValueError if it is not of ``ftype``."""
    if ftype is FieldType.BOOLEAN:
        if text.strip().lower() not in BOOLEANS:
            raise ValueError("not true or false")
        return BOOLEANS[text.strip().lower()]
    if ftype is FieldType.STRING:
        return text  # an emptied text is a value too: the link reopens it empty
    value = q.coerce(ftype, text)
    if value is None:
        raise ValueError("empty")
    return value


def read(report: Report, query: Mapping[str, str]) -> Link:
    """The settings ``query`` (the page's query parameters) gives ``report``, each checked against it."""
    rid, link = report.id, Link()
    if (text := query.get(filters_key(rid))) is not None:
        try:
            entries = json.loads(text)
        except ValueError:
            link.skipped.append(tr("the filters are not readable"))
        else:
            link.filters, problems = settings.checked_filters(report, entries)
            link.skipped += problems
    for rg in report.ranges:
        if (name := query.get(period_key(rid, rg.start))) is not None:
            if name in [*settings.periods(report, rg), settings.CUSTOM]:
                link.periods[rg.start] = name
            else:
                link.skipped.append(tr("period {name} is not offered", name=repr(name)))
    for p in report.parameters:
        if (text := query.get(param_key(rid, p.name))) is None:
            continue
        try:
            link.params[p.name] = _param(p.type, text)
        except (TypeError, ValueError):
            link.skipped.append(tr("{parameter}: {value} is not a valid {type}", parameter=p.title, value=repr(text), type=q.type_name(p.type)))
    return link


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(times.iso(value))


def write(report: Report, filters: list[q.Filter], periods: Mapping[str, str], params: Mapping[str, Any],
          defaults: Mapping[str, Any]) -> dict[str, str | None]:
    """The query parameters that hold ``report``'s settings: a text, or None for a key to remove (a setting back
    to its default). ``periods``: each range's period; ``params``: each parameter's value as entered;
    ``defaults``: each parameter's value when the report opens."""
    rid = report.id
    out: dict[str, str | None] = {
        filters_key(rid): json.dumps(settings.filter_entries(filters), separators=(",", ":"), ensure_ascii=False)
        if filters != settings.view_filters(report) else None}
    for rg in report.ranges:
        name = periods.get(rg.start)
        out[period_key(rid, rg.start)] = name if name and name != settings.default_period(
            report, rg, settings.periods(report, rg)) else None
    custom = {n for rg in report.ranges if periods.get(rg.start) == settings.CUSTOM for n in (rg.start, rg.end)}
    in_range = {n for rg in report.ranges for n in (rg.start, rg.end)}
    for p in report.parameters:
        value = params.get(p.name)
        keep = (p.name in custom or p.name not in in_range) and value is not None and value != defaults.get(p.name)
        out[param_key(rid, p.name)] = _text(value) if keep else None
    return out
