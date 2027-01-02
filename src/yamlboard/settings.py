"""A user's board settings as a JSON file, to come back to a view: each report's views, chart, grouping, measures,
grains, partial periods hidden or not, colours, the chart's format (empty cells and their trim, each measure's chart and axis, the
axes), filters, period, detail options (columns in their order, sort, page size) and the graph's (steps per line,
number format).

Settings live in Streamlit's session state under ``{report_id}:…`` keys; ``export`` reads them and ``restore``
turns a file back into those keys. A file is checked against the reports as they are now: a value a report no
longer allows (a removed field, a measure it dropped) is skipped with a warning, never applied. A range is kept
as its period (``last_7_days``), which ends when the view is opened again; custom dates and the other
parameters are not kept: they are about the day the file was written.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, MutableMapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any

from yamlboard import times
from yamlboard.formats import NUMBER_STYLES
from yamlboard.graphs import ONE_LINE
from yamlboard.i18n import tr
from yamlboard.query import (
    MAX_IN_VALUES,
    Filter,
    Measure,
    _check_filter,
    check_rules,
    coerce_value,
    same_as,
    same_parts,
    view_measures,
)
from yamlboard.query import OPS as QUERY_OPS
from yamlboard.schema import (
    MAX_DECIMALS,
    SERIES_CHARTS,
    AxisDef,
    AxisSide,
    ChartFormat,
    ChartType,
    Compare,
    Empty,
    FieldDef,
    FieldType,
    Grain,
    Parameter,
    ParamRange,
    Report,
    Rule,
    Series,
    Share,
    ShareDef,
    color_hex,
    value_key,
)

VERSION = 1
MODES = ("basic", "advanced")
VIEWS = ("Chart", "Map", "Graph", "Gantt", "Pivot", "Detail")  # Map, Graph, Gantt: a report with that section
PAGE_SIZES = (1, 5, 10, 50, 200)
OPS = set(QUERY_OPS)
CUSTOM = "custom"  # a range entered as two dates
SERIES = "*"  # charts.SERIES: the colour key of a chart with one series
MEASURE = "__measure"  # charts.MEASURE: the colour key of a chart of several measures
AXIS_PROPS = tuple(AxisDef.model_fields)  # min, max, log, units, decimals, prefix, suffix


# What one report's settings may hold: ``_restore_report`` and ``format_of`` read these, and ignore any other.
KEYS = ("axes", "chart", "colors", "column", "columns", "decimals", "descending", "empty", "filters", "grains", "graph_decimals",
        "graph_number_style", "graph_wrap", "hide_partial", "measure", "measures", "number_style", "page_size", "periods", "row",
        "series", "share", "sort", "sort_by_value", "split_first", "trim_empty", "views")
# And, in those that hold mappings, what each one may hold.
NESTED = {"axes": AXIS_PROPS, "series": ("chart", "axis"), "sort": ("field", "descending"), "filters": ("field", "op", "values")}


def measures(report: Report) -> dict[str, Measure]:
    """The measures the board offers on ``report``, by alias: a row count, then each field's aggregations."""
    return {m.alias: m for m in [Measure()] + [Measure(f.name, a) for f in report.field_map.values()
                                              for a in f.measures]}


def day_range(report: Report, rg: ParamRange) -> bool:
    """Whether a range is entered as days: not when both its parameters are timestamps."""
    params = report.param_map
    return not (params[rg.start].type is params[rg.end].type is FieldType.TIMESTAMP)


def periods(report: Report, rg: ParamRange) -> list[str]:
    """The periods offered for a range: those its rules accept."""
    days = day_range(report, rg)
    names = times.DAY_PERIODS if days else tuple(times.PERIODS)
    return [n for n in names
            if not check_rules(report, dict(zip((rg.start, rg.end), period_ends(report, rg, n), strict=True)))]


def period_ends(report: Report, rg: ParamRange, name: str) -> tuple[Any, Any]:
    """The two values a period gives a range."""
    days, params = day_range(report, rg), report.param_map
    return params[rg.start].period(name, days)[0], params[rg.end].period(name, days)[1]


def default_period(report: Report, rg: ParamRange, offered: list[str]) -> str:
    """The longest period ending now a span rule allows, else 7 days (as the custom range); custom when none fits."""
    capped = any({r.param, r.other} == {rg.start, rg.end} and r.rule in (Rule.MAX_DAYS, Rule.MAX_HOURS)
                 for r in report.rules)
    offered = [n for n in offered if n not in times.CALENDAR]  # picked by a reader, never what a report opens on
    if not offered:
        return CUSTOM
    return offered[-1] if capped or "last_7_days" not in offered else "last_7_days"


def default_range(report: Report, start: Parameter) -> tuple[date, date]:
    """The two dates a custom range opens on: as many days back as its ``max_days`` rule allows, else 7."""
    span = next((r.value for r in report.rules if r.param == start.name and r.rule is Rule.MAX_DAYS), 7)
    today = times.today(report.time_zone)
    return today - timedelta(days=int(span)), today


def _value(v: Any) -> Any:
    if isinstance(v, Decimal):  # a NUMERIC column's value: JSON has no decimal
        return int(v) if v == v.to_integral_value() else float(v)
    v = times.iso(v)
    return v.item() if hasattr(v, "item") else v  # numpy scalars from a result


def plain(field: FieldDef, v: Any) -> Any:
    """A result's value as a setting keeps it: an integer field's 3.0 (a column with empty values) is 3."""
    return _typed(field, _value(v))


def export(state: Mapping[str, Any], reports: Mapping[str, Report], current: str | None = None) -> dict[str, Any]:
    """Every report's settings found in ``state``; a report never opened has none."""
    out: dict[str, Any] = {}
    for rid, report in reports.items():
        s: dict[str, Any] = {}
        views = {m: list(state[f"{rid}:mode:{m}"]) for m in MODES if f"{rid}:mode:{m}" in state}
        if views:
            s["views"] = views
        for name, key in (("chart", "chart"), ("row", "row"), ("column", "col"), ("measures", "measures"),
                          ("page_size", "page_size"), ("columns", "detail_cols"),
                          ("decimals", "decimals"), ("number_style", "number_style"),
                          ("graph_decimals", "graph_decimals"), ("graph_number_style", "graph_number_style"),
                          ("graph_wrap", "graph_wrap"),
                          ("hide_partial", "hide_partial"), ("empty", "empty"), ("trim_empty", "trim_empty"),
                          ("sort_by_value", "sort_by_value"), ("split_first", "split_first")):
            if f"{rid}:{key}" in state:
                v = state[f"{rid}:{key}"]
                s[name] = v.value if isinstance(v, Enum) else list(v) if isinstance(v, list | tuple) else v
        fmt, _ = format_of(state, report)
        series = {a: {"chart": c.chart.value if c.chart else None, "axis": c.axis.value}
                  for a in sorted(_series_aliases(state, rid)) if (c := fmt.series.get(a))}
        if series:
            s["series"] = series
        prefix = f"{rid}:share:"
        shares = {f: [_value(x) for x in v] for k, v in state.items()
                  if str(k).startswith(prefix) and v is not None
                  and not _as_authored(state, report, f := str(k).removeprefix(prefix))}
        if shares:  # an empty list: no line, whatever the report's view says when it is opened again
            s["share"] = shares
        axes = {side.value: _axis_dict(a) for side, a in fmt.axes.items() if _axis_dict(a)}
        if any(str(k).startswith(f"{rid}:axis:") for k in state):
            s["axes"] = axes
        grains = {f: state[f"{rid}:grain:{f}"] for f in report.field_map if f"{rid}:grain:{f}" in state}
        if grains:
            s["grains"] = {f: getattr(g, "value", g) for f, g in grains.items() if g is not None}
        colors = {f: dict(c) for f, c in (state.get(f"{rid}:colors") or {}).items() if c}
        if colors:
            s["colors"] = colors
        chosen = {rg.start: state[f"{rid}:period:{rg.start}"] for rg in report.ranges
                  if f"{rid}:period:{rg.start}" in state}
        if chosen:
            s["periods"] = chosen
        if f"{rid}:order" in state:
            s["sort"] = [{"field": f, "descending": bool(d)} for f, d in state[f"{rid}:order"]]
        if state.get(f"{rid}:filters"):
            s["filters"] = filter_entries(state[f"{rid}:filters"])
        if s:
            out[rid] = s
    doc: dict[str, Any] = {"yamlboard_settings": VERSION}
    if current:
        doc["report"] = current
    if "advanced" in state:
        doc["advanced"] = bool(state["advanced"])
    doc["reports"] = out
    return doc


def _series_aliases(state: Mapping[str, Any], rid: str) -> set[str]:
    """The measures (aliases) whose chart or axis ``state`` holds."""
    return {str(k).rsplit(":", 1)[1] for k in state if str(k).startswith((f"{rid}:series_chart:", f"{rid}:series_axis:"))}


def _axis_dict(a: AxisDef) -> dict[str, Any]:
    """An axis's format as a file or the YAML writes it: its settings that are not the default."""
    return {k: v.value if isinstance(v, Enum) else v for k, v in a.model_dump(exclude_defaults=True).items()}


def format_of(state: Mapping[str, Any], report: Report) -> tuple[ChartFormat, list[str]]:
    """The chart format ``state`` holds for ``report`` (the board's keys, or ``restore``'s), the view's where it
    holds none; and the problems of the axes it could not take (a min above the max), drawn from the data."""
    rid, view = report.id, report.view.chart_format()
    empty = state.get(f"{rid}:empty") or view.empty
    series = dict(view.series)
    for a in _series_aliases(state, rid):
        own = series.get(a, Series())
        series[a] = Series(state.get(f"{rid}:series_chart:{a}", own.chart),
                           state.get(f"{rid}:series_axis:{a}") or own.axis)
    axes: dict[AxisSide, AxisDef] = {}
    problems: list[str] = []
    for side in AxisSide:
        values = (view.axes.get(side) or AxisDef()).model_dump()
        values |= {p: state[f"{rid}:axis:{side.value}:{p}"] for p in AXIS_PROPS if f"{rid}:axis:{side.value}:{p}" in state}
        try:
            axis = AxisDef.model_validate({k: v for k, v in values.items() if v is not None or k in ("min", "max", "decimals")})
        except ValueError as e:
            problems.append(tr("Primary axis: {why}", why=_reason(e)) if side is AxisSide.PRIMARY else tr("Secondary axis: {why}", why=_reason(e)))
            continue
        if axis != AxisDef():
            axes[side] = axis
    trim = state.get(f"{rid}:trim_empty", view.trim_empty)
    split = state.get(f"{rid}:col", report.view.columns[0] if report.view.columns else None)
    ordered = state.get(f"{rid}:sort_by_value", view.sort_by_value)
    return ChartFormat(Empty(empty), series, axes, bool(trim), _share_of(state, report, split), bool(ordered)), problems


def _share_of(state: Mapping[str, Any], report: Report, split: str | None) -> Share | None:
    """The share line of a chart split by ``split``: the reader's values, else the view's; its name is the view's
    while its values are."""
    if split not in report.field_map:
        return None
    own = report.view.chart_format().share
    own = own if own and own.field == split else None
    values = state.get(f"{report.id}:share:{split}")
    held = _held(state, report).get(split)
    if values is None or (held and _same(report, split, values, held["shown"])):  # the author's list
        values = held["given"] if held else None
        if values is None:
            return own
    if own and _same(report, split, values, own.values):
        return own
    return Share(split, tuple(values)) if values else None


# In a report with row-level security, the values an author listed (the YAML's, or a dashboard cell's opened on the
# Reports page: ``given``) may name what the reader's rows do not hold. The picker then holds only the ones they do
# hold, ``shown``; while it does, the line is the author's list, whole, and a saved view does not write its own.

def _held(state: Mapping[str, Any], report: Report) -> dict[str, dict[str, Any]]:
    """By split field: what the picker was ``shown`` of the author's values, and the cell's list if one was
    ``given``. Empty in a report without row-level security."""
    return (state.get(f"{report.id}:share_held") or {}) if report.reader_values else {}


def _same(report: Report, field: str, a: Iterable[Any], b: Iterable[Any]) -> bool:
    ftype = report.field_map[field].type
    return {same_as(ftype, v) for v in a} == {same_as(ftype, v) for v in b}


def _as_authored(state: Mapping[str, Any], report: Report, field: str) -> bool:
    """The picker holds what it was shown of the report's own list: the reader chose nothing."""
    held, share = _held(state, report).get(field), report.view.share
    return bool(held and held.get("given") is None and share and report.view.columns[0] == field
                and _same(report, field, state[f"{report.id}:share:{field}"], held["shown"]))


def share_choices(state: MutableMapping[str, Any], report: Report, field: str, found: Iterable[Any]) -> list[Any]:
    """What the share line's picker offers: the values ``found`` in the rows, and those chosen that they no longer
    hold. Sets the state it opens on, each value as the rows have it (a boolean may be 0 or 1). In a report with
    row-level security, an author's value the rows do not hold is neither offered nor in that state."""
    key, ftype = f"{report.id}:share:{field}", report.field_map[field].type
    offered = {same_as(ftype, v): v for v in found}
    held = _held(state, report)
    entry = held.get(field)
    authored = report.reader_values and (state.get(key) is None
                                         or (entry and _same(report, field, state[key], entry["shown"])))
    share = _share_of(state, report, field)
    chosen = [offered.get(same_as(ftype, v), v) for v in (share.values if share else ())]
    if authored:
        chosen = [v for v in chosen if same_as(ftype, v) in offered]
        given = entry.get("given") if entry else None
        state[f"{report.id}:share_held"] = {**held, field: {"shown": chosen, "given": given}}
    elif entry:  # changed: the reader's own from now on, an empty list too
        state[f"{report.id}:share_held"] = {f: e for f, e in held.items() if f != field}
    if state.get(key) is None or list(map(repr, state[key])) != list(map(repr, chosen)):
        state[key] = chosen
    return list({**offered, **{same_as(ftype, v): v for v in chosen}}.values())


def over_page(keys: Mapping[str, Any], reports: Iterable[Report]) -> dict[str, Any]:
    """Restored state ``keys`` to put over the page's. A view that says nothing of the share line, as one saved
    before 1.9, opens on its report's own, not on the line the page shows; one saved without a line holds an empty
    list, and opens without."""
    out: dict[str, Any] = {}
    for r in reports:
        if any(str(k).startswith(f"{r.id}:") for k in keys):
            out |= {k: v for k, v in format_keys(r).items() if k.startswith(f"{r.id}:share")}
    return out | dict(keys)


def given_by_author(keys: Mapping[str, Any], report: Report) -> dict[str, Any]:
    """The state ``keys`` of a dashboard's cell, to open on the Reports page: in a report with row-level security,
    its share values are the author's, not the reader's (see ``share_choices``)."""
    if not report.reader_values:
        return dict(keys)
    prefix = f"{report.id}:share:"
    given = {k.removeprefix(prefix): v for k, v in keys.items() if k.startswith(prefix) and v is not None}
    return {**keys, **{prefix + f: None for f in given},
            f"{report.id}:share_held": {f: {"shown": [], "given": v} for f, v in given.items()}}


def _reason(e: ValueError) -> str:
    """A pydantic error's message, without its location and its links."""
    errors = getattr(e, "errors", None)
    return "; ".join(str(x["msg"]).removeprefix("Value error, ") for x in errors()) if errors else str(e)


def format_keys(report: Report) -> dict[str, Any]:
    """The session-state keys of the chart format ``report``'s view opens with: empty cells, each of its measures'
    chart and axis, both axes."""
    rid, view = report.id, report.view.chart_format()
    keys: dict[str, Any] = {f"{rid}:empty": view.empty, f"{rid}:trim_empty": view.trim_empty,
                            f"{rid}:sort_by_value": view.sort_by_value}
    for a, c in view.series.items():
        keys[f"{rid}:series_chart:{a}"], keys[f"{rid}:series_axis:{a}"] = c.chart, c.axis
    for f in report.fields:  # none: the view's (``share_choices``)
        if f.groupable_columns and not f.type.temporal:
            keys[f"{rid}:share:{f.name}"] = None
    if report.reader_values:
        keys[f"{rid}:share_held"] = {}
    for side in AxisSide:
        axis = view.axes.get(side) or AxisDef()
        keys |= {f"{rid}:axis:{side.value}:{p}": getattr(axis, p) for p in AXIS_PROPS}
    return keys


def opens_on(report: Report) -> str:
    """The view that the Reports page opens on: ``Chart``, else the report's ``Gantt``, ``Graph`` or ``Map``."""
    if report.view.chart.cards or report.view.rows:
        return "Chart"
    return "Gantt" if report.gantt else "Graph" if report.graph else "Map" if report.map else "Chart"


def view_filters(report: Report) -> list[Filter]:
    """The filters ``report``'s view opens with, their values of the field's type."""
    fields = report.field_map
    return [Filter(f.field, f.op, _typed_values(fields[f.field], f.op, f.values)) for f in report.view.filters]


def view_keys(report: Report) -> dict[str, Any]:
    """The session-state keys of the view ``report`` opens on: its chart, groups, measures, filters, partial
    periods, the chart's format.

    Grains are not among them: the board picks a date's grain from the period shown, the view's one only without.
    """
    rid, v = report.id, report.view
    return {f"{rid}:chart": v.chart, f"{rid}:row": v.rows[0] if v.rows else None,
            f"{rid}:col": v.columns[0] if v.columns else None,
            f"{rid}:measures": default_measures(report),
            f"{rid}:filters": view_filters(report), f"{rid}:hide_partial": v.hide_partial,
            f"{rid}:split_first": v.split_first} | format_keys(report)


def default_measures(report: Report) -> list[str]:
    """The aliases of the measures the view opens with: those the board offers, else its first one."""
    offered = measures(report)
    return [m.alias for m in view_measures(report) if m.alias in offered] or [next(iter(offered))]


def _yaml_value(field: FieldDef, v: Any) -> Any:
    """A filter value as YAML writes it: a date on a date field (a chart pick gives a timestamp), else as typed."""
    v = _typed(field, _value(v))
    return v.date() if field.type is FieldType.DATE and isinstance(v, datetime) else v


def view_of(state: Mapping[str, Any], report: Report) -> dict[str, Any]:
    """``report``'s ``view`` section as the board shows it in ``state``: its YAML mapping.

    What the state does not hold (a control never drawn) keeps the view's value. Each row, column and measure
    list holds the one shown, the board's only one; a value's colour on a split stays on the board (it belongs to
    the field's ``colors``), the colour of a chart with one series is the view's ``color``.
    """
    rid, v, fields = report.id, report.view, report.field_map
    s = export(state, {rid: report})["reports"].get(rid, {})
    row = s["row"] if "row" in s else (v.rows[0] if v.rows else None)
    col = s["column"] if "column" in s else (v.columns[0] if v.columns else None)
    offered = measures(report)
    ms = [offered[a] for a in s.get("measures", []) if a in offered] or view_measures(report)
    fmt, _ = format_of(state, report)
    out: dict[str, Any] = {}
    if row:
        out["rows"] = [row]
    if col and col != row:
        out["columns"] = [col]
    grains = {f: g.value for f, g in v.grains.items()} | {f: g for f, g in s.get("grains", {}).items()
                                                         if f in (row, col)}
    if grains:
        out["grains"] = grains
    out["measures"] = []
    goods = {Measure(m.field, m.aggregation).alias: m.good for m in v.measures}
    for m in ms:
        item: dict[str, Any] = {"field": "*"} if m.field == "*" else {"field": m.field, "aggregation": m.aggregation.value}
        c = fmt.series.get(m.alias, Series())
        if len(ms) > 1 and c.chart:
            item["chart"] = c.chart.value
        if len(ms) > 1 and c.axis is not AxisSide.PRIMARY:
            item["axis"] = c.axis.value
        if good := goods.get(m.alias):
            item["good"] = good.value
        out["measures"].append(item)
    out["chart"] = s.get("chart", v.chart.value)
    if color := (s.get("colors") or {}).get(SERIES, {}).get(SERIES) or v.color:
        out["color"] = color
    filters = state[f"{rid}:filters"] if f"{rid}:filters" in state else view_filters(report)
    if filters:
        out["filters"] = [{"field": f.field, "op": f.op}
                          | ({"values": [x if f.op == "period" else _yaml_value(fields[f.field], x) for x in f.values]}
                             if f.values else {})
                          for f in filters]
    if s.get("split_first", v.split_first):
        out["split_first"] = True
    if s.get("hide_partial", v.hide_partial):
        out["hide_partial"] = True
    if fmt.empty is not Empty.GAPS:
        out["empty"] = fmt.empty.value
    if fmt.trim_empty:
        out["trim_empty"] = True
    if fmt.sort_by_value:
        out["sort_by_value"] = True
    axes = {side.value: _axis_dict(a) for side, a in fmt.axes.items() if _axis_dict(a)}
    if axes:
        out["axes"] = axes
    if v.kpi.compare is not Compare.PREVIOUS:
        out["kpi"] = {"compare": v.kpi.compare.value}
    if v.parts_add_up:  # said of the view's own parts: not of others the board shows now
        kind = ChartType(out["chart"])
        alone = "columns" not in out or (len(ms) > 1 and not out.get("split_first"))
        by = {f: Grain(g) for f, g in grains.items()}
        if same_parts(report, kind, ms, row, None if alone else col, by.get(row), by.get(col)):
            out["parts_add_up"] = True
    if fmt.share and "columns" in out:
        split = fields[col]
        label = fmt.share.label and report.own.view.share.label  # the YAML's: the page has it in the reader's language
        out["share"] = {"values": [_share_value(split, x) for x in fmt.share.values]} | ({"label": label} if label else {})
    return out


def _share_value(field: FieldDef, v: Any) -> Any:
    """A share line's value as the YAML must write it: a boolean field's true, though its database has 1; a text
    field's "True", which unquoted would be refused."""
    if v is not None and field.type is FieldType.BOOLEAN:
        return same_as(field.type, v)
    return value_key(v) if isinstance(v, bool) else _yaml_value(field, v)


def dumps(doc: Mapping[str, Any]) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


class SettingsError(ValueError):
    """Not a settings file."""


def _typed(field: FieldDef, v: Any) -> Any:
    if v is None:
        return None
    if field.type.temporal:
        return times.parse_date(v) if times.is_day(v) else times.parse_timestamp(v)
    if field.type is FieldType.INTEGER and isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _typed_values(field: FieldDef, op: str, values: Iterable[Any]) -> tuple[Any, ...]:
    """A filter's values of its field's type; a period keeps its name."""
    return tuple(values) if op == "period" else tuple(_typed(field, v) for v in values)


def filter_entries(filters: list[Filter]) -> list[dict[str, Any]]:
    """Filters as a saved view and a link write them."""
    return [{"field": f.field, "op": f.op, "values": [_value(v) for v in f.values]} for f in filters]


def checked_filters(report: Report, entries: Any) -> tuple[list[Filter], list[str]]:
    """The filters of ``entries`` (``filter_entries``' form) that ``report`` allows now, and why each other one is
    left out: a field gone or not filterable, an unknown operator, a value not of the field's type."""
    if not isinstance(entries or [], list):
        return [], [f"filters {entries!r} is not a list"]
    fields = report.field_map
    filters: list[Filter] = []
    skipped: list[str] = []
    listed: dict[tuple[str, str], set[Any]] = {}  # the values of all the filters on a field, as the query joins them
    for f in entries or []:
        entry = f if isinstance(f, dict) else {}
        name, op, values = entry.get("field"), entry.get("op"), entry.get("values", [])
        if (name not in fields or not fields[name].filterable or op not in OPS or not isinstance(values, list)
                or not all(v is None or isinstance(v, (str, int, float)) for v in values)):  # bool is an int
            skipped.append(tr("filter {filter} is not allowed", filter=repr(f)))
            continue
        try:
            new = Filter(name, op, _typed_values(fields[name], op, values))
            _check_filter(report, new)  # its number of values: a between has two
            for v in () if op == "period" else new.values:  # a value of the field's type: "abc" on a number would fail the query
                if not (v == "" and fields[name].type is FieldType.STRING):
                    coerce_value(fields[name].type, v, name)
            if op in ("in", "not_in"):
                together = listed.get((name, op), set()) | set(new.values)
                if len(together) > MAX_IN_VALUES:
                    skipped.append(tr("the filter on {field}: more than {n} values", field=fields[name].title, n=MAX_IN_VALUES))
                    continue
                listed[name, op] = together
        except (TypeError, ValueError, OverflowError) as e:  # NotAllowed is one; 1e999 is infinite
            skipped.append(tr("filter on {field}: {why}", field=repr(name), why=e))
            continue
        filters.append(new)
    return filters, skipped


def _items(s: dict[str, Any], name: str, skipped: list[str], rid: str) -> list[tuple[Any, Any]]:
    """The pairs of a mapping setting (``views``, ``grains``); none, and a note, when it is not a mapping."""
    value = s.get(name) or {}
    if not isinstance(value, dict):
        skipped.append(tr("{report}: {name} {value} is not a mapping", report=rid, name=name, value=repr(value)))
        return []
    return list(value.items())


def restore(text: str | bytes, reports: Mapping[str, Report]) -> tuple[dict[str, Any], list[str]]:
    """The session-state keys to set from a settings file, and what was skipped and why.

    Raises SettingsError when ``text`` is not a settings file at all.
    """
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise SettingsError(tr("not JSON: {why}", why=e)) from None
    if not isinstance(doc, dict) or doc.get("yamlboard_settings") != VERSION or not isinstance(doc.get("reports"), dict):
        raise SettingsError(tr("not a yamlboard settings file (version {version})", version=VERSION))
    keys: dict[str, Any] = {}
    skipped: list[str] = []
    if isinstance(doc.get("advanced"), bool):
        keys["advanced"] = doc["advanced"]
    if doc.get("report") in reports:
        keys["report"] = doc["report"]
    for rid, s in doc["reports"].items():
        if rid not in reports:
            skipped.append(tr("{report}: no such report", report=rid))
            continue
        if not isinstance(s, dict):
            skipped.append(tr("{report}: not a settings object", report=rid))
            continue
        report_keys: dict[str, Any] = {}
        report_skipped: list[str] = []
        try:
            _restore_report(rid, s, reports[rid], report_keys, report_skipped)
        except (TypeError, AttributeError) as e:  # a shape no check expected (a list where a name goes…)
            skipped.append(tr("{report}: malformed settings, none applied ({why})", report=rid, why=e))
            continue
        keys.update(report_keys)
        skipped += report_skipped
    return keys, skipped


def _restore_report(rid: str, s: dict[str, Any], r: Report, keys: dict[str, Any], skipped: list[str]) -> None:
    """One report's settings into ``keys``, what is not allowed into ``skipped``."""
    fields = r.field_map

    def keep(name: str, key: str, ok: bool, value: Any) -> None:
        if ok:
            keys[f"{rid}:{key}"] = value
        else:
            skipped.append(tr("{report}: {name} {value} is not allowed", report=rid, name=name, value=repr(s.get(name))))

    for mode, views in _items(s, "views", skipped, rid):
        allowed = VIEWS if mode == "advanced" else ("Chart", "Map", "Graph", "Gantt", "Detail")
        keep("views", f"mode:{mode}", mode in MODES and isinstance(views, list)
             and set(views) <= set(allowed), [v for v in VIEWS if v in (views or [])])
    if "chart" in s:
        keep("chart", "chart", s["chart"] in {c.value for c in ChartType},
             ChartType(s["chart"]) if s["chart"] in {c.value for c in ChartType} else None)
    if "row" in s:
        keep("row", "row", s["row"] is None or (s["row"] in fields and fields[s["row"]].groupable_rows), s["row"])
    if "column" in s:
        keep("column", "col", s["column"] is None or (s["column"] in fields
                                                      and fields[s["column"]].groupable_columns), s["column"])
    offered = measures(r)
    if "measures" in s:
        ms = s["measures"]
        ok = isinstance(ms, list) and bool(ms) and all(isinstance(a, str) and a in offered for a in ms)
        keep("measures", "measures", ok, list(dict.fromkeys(ms)) if ok else None)
    elif "measure" in s:  # a file from before several measures
        keep("measure", "measures", isinstance(s["measure"], str) and s["measure"] in offered, [s["measure"]])
    if "empty" in s:
        keep("empty", "empty", s["empty"] in {e.value for e in Empty},
             Empty(s["empty"]) if s["empty"] in {e.value for e in Empty} else None)
    for alias, c in _items(s, "series", skipped, rid):
        chart = c.get("chart") if isinstance(c, dict) else None
        side = c.get("axis", AxisSide.PRIMARY.value) if isinstance(c, dict) else None
        if (alias not in offered or chart not in (None, *(x.value for x in SERIES_CHARTS))
                or side not in {x.value for x in AxisSide}):
            skipped.append(tr("{report}: series {name} {value} is not allowed", report=rid, name=repr(alias), value=repr(c)))
            continue
        keys[f"{rid}:series_chart:{alias}"] = ChartType(chart) if chart else None
        keys[f"{rid}:series_axis:{alias}"] = AxisSide(side)
    for f, values in _items(s, "share", skipped, rid):
        try:
            if f not in fields or not fields[f].groupable_columns or fields[f].type.temporal or not isinstance(values, list):
                raise ValueError(tr("{field} is not a field the chart can be split by, with a list of values", field=repr(f)))
            for v in ShareDef(values=values).values if values else ():
                coerce_value(fields[f].type, v, f)
            keys[f"{rid}:share:{f}"] = values
        except ValueError as e:  # pydantic's ValidationError and NotAllowed are ones
            skipped.append(tr("{report}: share: {why}", report=rid, why=_reason(e)))
    if "axes" in s:
        for side in AxisSide:  # a side the file leaves out is the default
            keys |= {f"{rid}:axis:{side.value}:{p}": getattr(AxisDef(), p) for p in AXIS_PROPS}
    for side, a in _items(s, "axes", skipped, rid):
        try:
            axis = AxisDef.model_validate(a)
            keys |= {f"{rid}:axis:{AxisSide(side).value}:{p}": getattr(axis, p) for p in AXIS_PROPS}
        except ValueError as e:  # pydantic's ValidationError is one
            skipped.append(tr("{report}: {side} axis: {why}", report=rid, side=side, why=_reason(e)))
    for f, g in _items(s, "grains", skipped, rid):
        grains = {x.value: x for x in fields[f].grains} if f in fields else {}
        if g in grains:
            keys[f"{rid}:grain:{f}"] = grains[g]
        else:
            skipped.append(tr("{report}: date step {grain} on {field} is not allowed", report=rid, grain=repr(g), field=repr(f)))
    if "hide_partial" in s:
        keep("hide_partial", "hide_partial", isinstance(s["hide_partial"], bool), s["hide_partial"])
    for flag in ("trim_empty", "sort_by_value", "split_first"):
        if flag in s:
            keep(flag, flag, isinstance(s[flag], bool), s[flag])
    if "page_size" in s:
        keep("page_size", "page_size", s["page_size"] in PAGE_SIZES, s["page_size"])
    if "columns" in s:
        cols = s["columns"]
        keep("columns", "detail_cols", isinstance(cols, list) and set(cols) <= set(fields), cols)
    if isinstance(s.get("sort"), list):  # the sort keys, first one first
        order = [(k.get("field"), k.get("descending", False)) for k in s["sort"] if isinstance(k, dict)]
        keep("sort", "order", len(order) == len(s["sort"]) and all(f in fields and isinstance(d, bool) for f, d in order)
             and len({f for f, _ in order}) == len(order), order)
    elif "sort" in s or "descending" in s:  # a file from before several keys: one field and its direction
        field, desc = s.get("sort"), s.get("descending", False)
        keep("sort", "order", (field is None or field in fields) and isinstance(desc, bool),
             [(field, desc)] if field else [])
    if "decimals" in s:
        d = s["decimals"]
        keep("decimals", "decimals", isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= MAX_DECIMALS, d)
    if "number_style" in s:
        keep("number_style", "number_style", s["number_style"] in NUMBER_STYLES, s["number_style"])
    if "graph_decimals" in s:
        d = s["graph_decimals"]
        keep("graph_decimals", "graph_decimals",
             isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= MAX_DECIMALS, d)
    if "graph_number_style" in s:
        keep("graph_number_style", "graph_number_style", s["graph_number_style"] in NUMBER_STYLES,
             s["graph_number_style"])
    if "graph_wrap" in s:  # steps per line: auto, one line (0; none in a file written before) or a number from 2
        w = s["graph_wrap"]
        keep("graph_wrap", "graph_wrap", r.graph is not None and (w is None or w == "auto" or (
            isinstance(w, int) and not isinstance(w, bool) and (w == ONE_LINE or w >= 2))), ONE_LINE if w is None else w)
    colors: dict[str, dict[str, str]] = {}
    for f, values in _items(s, "colors", skipped, rid):
        if (f not in fields and f not in (SERIES, MEASURE)) or not isinstance(values, dict):
            skipped.append(tr("{report}: colours of {field} are not allowed", report=rid, field=repr(f)))
            continue
        for v, c in values.items():
            try:
                colors.setdefault(f, {})[str(v)] = color_hex(c)
            except ValueError as e:
                skipped.append(tr("{report}: colour of {value} on {field}: {why}", report=rid, value=repr(v), field=repr(f), why=e))
    if "colors" in s:
        keys[f"{rid}:colors"] = colors
    ranges = {rg.start: rg for rg in r.ranges}
    for start, name in _items(s, "periods", skipped, rid):
        if start in ranges and (name == CUSTOM or name in periods(r, ranges[start])):
            keys[f"{rid}:period:{start}"] = name
        else:
            skipped.append(tr("{report}: period {name} on {start} is not allowed", report=rid, name=repr(name), start=repr(start)))
    if "filters" in s:
        filters, problems = checked_filters(r, s["filters"])
        skipped += [f"{rid}: {p}" for p in problems]
        keys[f"{rid}:filters"] = filters
