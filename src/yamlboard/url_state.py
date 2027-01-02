"""A report's filters, periods and parameters in the page address, so a link reopens the filtered view.

The keys are the session-state keys of the same settings, so the browser's stored settings
(``local_settings.restored_keys``) leave alone what the link sets:

- ``<rid>:filters``: the filters as JSON, ``[{"field": ..., "op": ..., "values": [...]}]`` (``settings.filter_entries``);
- ``<rid>:period:<start>``: a range's period by name (``last_7_days``, ``custom``);
- ``<rid>:param:<name>``: a parameter's value as text, ISO-8601 for dates, several as a JSON list. Only a value that differs from the
  report's default is written.

A value the report does not allow now (a field gone, a value not of its type, an unknown period) is left out, and
``read`` says why. The signed-in reader's row-level security values are never read from here: they are not report
parameters, and ``query.coerce_parameters`` trusts only those the board's sign-in gives.

A dashboard's address has ``period`` (a name, ``custom`` with ``from`` and ``to``, or ``none``: each chart's own), ``grain`` and
``filter:<field>``, the values of one of its variables as JSON (``read_dashboard``, ``write_dashboard``).

``report`` names the report as the list shows it (``labels``). ``open`` names it by its id, once: the link of an alert,
which another report's title cannot take.

Pure: no Streamlit here; ``report_view`` reads and writes ``st.query_params`` with it.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from yamlboard import query as q
from yamlboard import settings, times
from yamlboard.i18n import tr
from yamlboard.schema import FieldType, Grain, Parameter, Report

if TYPE_CHECKING:
    from yamlboard.dashboards import Settings, Variable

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


def _params(p: Parameter, text: str) -> tuple[Any, ...]:
    if (values := q.typed(p, text)) is None:
        raise ValueError("empty")
    return values


def read(report: Report, query: Mapping[str, str]) -> Link:
    """The settings ``query`` (the page's query parameters) gives ``report``, each checked against it."""
    rid, link = report.id, Link()
    if (text := query.get(filters_key(rid))) is not None:
        try:
            entries = json.loads(text)
        except (ValueError, RecursionError):  # nested too deep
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
            link.params[p.name] = _params(p, text) if p.multiple else _param(p.type, text)
        except (TypeError, ValueError):
            link.skipped.append(tr("{parameter}: {value} is not a valid {type}", parameter=p.title, value=repr(text), type=q.type_name(p.type)))
    return link


def _text(value: Any) -> str:
    if isinstance(value, tuple):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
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


# --- a dashboard's ------------------------------------------------------------------------------------------------------

PERIOD, FROM, TO, GRAIN, FILTER = "period", "from", "to", "grain", "filter:"
NONE = "none"  # each chart's own, where the dashboard's file has one for them all


def is_dashboard_key(key: str) -> bool:
    return key in (PERIOD, FROM, TO, GRAIN) or key.startswith(FILTER)


@dataclass
class DashboardLink:
    """What a page address sets of a dashboard; None or absent: it does not. ``NONE`` for a period or a grain."""

    period: str | None = None
    dates: tuple[date, date] | None = None  # of the custom period
    grain: str | None = None
    values: dict[str, list[Any]] = field(default_factory=dict)  # variable -> its values, or its two days; empty: not filtered
    skipped: list[str] = field(default_factory=list)  # what was left out; no value is quoted


def read_dashboard(query: Mapping[str, str], variables: Mapping[str, Report | None]) -> DashboardLink:
    """The settings ``query`` (the page's query parameters) gives a dashboard. ``variables``: its filters, each with a report of
    its charts that can be filtered on it, of those this reader may see, or None."""
    link = DashboardLink()
    if (name := query.get(PERIOD)) != settings.CUSTOM and (FROM in query or TO in query):
        link.skipped.append(tr("the dates of the period"))  # they go with the custom one only
    if name is not None:
        if name == settings.CUSTOM:
            try:
                days = times.parse_date(query.get(FROM)), times.parse_date(query.get(TO))
            except (TypeError, ValueError):
                days = None
            if days and days[0] <= days[1]:
                link.period, link.dates = name, days
            else:
                link.skipped.append(tr("the dates of the period"))
        elif name == NONE or name in times.PERIODS:
            link.period = name
        else:
            link.skipped.append(tr("the period"))
    if (grain := query.get(GRAIN)) is not None:
        if grain == NONE or grain in {g.value for g in Grain}:
            link.grain = grain
        else:
            link.skipped.append(tr("the grain"))
    for key in query:
        if not key.startswith(FILTER):
            continue
        name = key.removeprefix(FILTER)
        if name not in variables:  # said once, without the name: it is whatever the link says
            if (unknown := tr("a filter this dashboard does not have")) not in link.skipped:
                link.skipped.append(unknown)
            continue
        if (report := variables[name]) is None:
            link.skipped.append(tr("the filter on {field}: no chart here can be filtered on it", field=name))
            continue
        try:
            values = json.loads(query[key])
        except (ValueError, RecursionError):
            values = None
        if isinstance(values, list) and len(values) > q.MAX_IN_VALUES:  # what a report's filter takes
            link.skipped.append(tr("the filter on {field}: more than {n} values", field=report.field_map[name].title, n=q.MAX_IN_VALUES))
            continue
        dated, texts = report.field_map[name].type.temporal, report.field_map[name].type is FieldType.STRING
        found, _ = settings.checked_filters(report, [{"field": name, "op": "between" if dated else "in", "values": values}])
        if values == []:
            link.values[name] = []
        elif (found and None not in (kept := found[0].values) and not (texts and any(not isinstance(v, str) for v in kept))
              and not (dated and kept[0] > kept[1])):  # the page's picker would drop such days, and the filter with them
            link.values[name] = list(kept if dated else dict.fromkeys(kept))
        else:
            link.skipped.append(tr("the filter on {field}: its values are not of its type", field=report.field_map[name].title))
    return link


def write_dashboard(filed: Settings, now: Settings, given: Sequence[Variable], values: Sequence[Variable]) -> dict[str, str]:
    """The query parameters that hold what a reader changed of a dashboard: ``now`` and ``values`` where they are not its file's,
    ``filed`` and ``given``."""
    out: dict[str, str] = {}
    if (now.period, now.dates) != (filed.period, filed.dates) and not (now.period == settings.CUSTOM and now.dates is None):
        out[PERIOD] = now.period or NONE
        if now.period == settings.CUSTOM:
            out[FROM], out[TO] = (d.isoformat() for d in now.dates)
    if now.grain != filed.grain:
        out[GRAIN] = Grain(now.grain).value if now.grain else NONE
    was = {v.field: v.values for v in given}
    for v in values:
        if v.values != was.get(v.field, ()):
            out[FILTER + v.field] = json.dumps(settings.filter_entries([q.Filter(v.field, "in", v.values)])[0]["values"],
                                               separators=(",", ":"), ensure_ascii=False)
    return out
