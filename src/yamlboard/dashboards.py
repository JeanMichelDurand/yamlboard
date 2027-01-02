"""Dashboards: a grid of charts, one per cell, each a report seen through a saved view, in a JSON file.

    {
      "yamlboard_dashboard": 1,
      "name": "Sales overview",
      "description": "Optional, under the name.",
      "grid": {"columns": 2, "height": 320},
      "cells": [
        {"view": "views/sales-view.json"},
        {"report": "sales", "title": "Orders by region", "width": 2,
         "view": {"chart": "bar", "row": "region", "measures": ["count"]}}
      ]
    }

A dashboard's ``settings`` apply to every chart, a cell's own ``settings`` to its chart, over the dashboard's:
``period`` (a period ending now, or ``custom`` with ``start`` and ``end`` dates), ``grain`` (of the chart's date
fields), ``chart``, ``hide_partial``, ``trim_empty`` and ``sort_by_value``. ``variables`` are filters on the whole dashboard, one per
field, ``{"field": "region", "values": ["North"]}``: each chart whose report has the field is filtered on it, in
place of its own filters on that field; no values, no filter. The board shows them all above the grid and on each
chart, where readers change them, and saves the dashboard as it shows it.

A value has one colour on the whole dashboard: the dashboard's ``colors``, ``{"region": {"North": "#d00000"}}``,
else the first chart's view (in grid order) that colours it, else the first report's ``colors`` on the field;
every chart split by the field, or with it as slices, takes it. The colour of a chart with one series stays its own.

The cells fill the grid row by row, ``width`` grid columns each (default 1), ``height`` pixels high (default the
grid's). A cell's ``view`` is a saved view
file (the board's :material/bookmark:), by its path from the dashboard's directory, or one report's part of
such a file, written in the cell next to its ``report``; no view is the report's own. Only the chart is shown:
the view's chart, grouping, measures, grains, colours, the chart's format, filters and period. The view is checked as an opened view
is (``settings.restore``): what a report no longer allows is skipped, and said so on the cell.

Dashboard files live in the reports directory's ``dashboards/`` (and its sub-directories); the board can also
open one from the reader's disk, and write one from saved view files.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from pathlib import Path, PurePosixPath
from typing import Any

from yamlboard import charts, formats, settings, times
from yamlboard import query as q
from yamlboard.formats import Formats
from yamlboard.i18n import known, mark, tr
from yamlboard.schema import ChartFormat, ChartType, FieldDef, Grain, Report, color_hex, value_key

VERSION = 1
MAX_COLUMNS = 6
DEFAULT_COLUMNS = 2
DEFAULT_HEIGHT = 320
HEIGHTS = (150, 1200)  # the chart's height in pixels, bounds included
KNOWN = ("yamlboard_dashboard", "name", "description", "grid", "settings", "variables", "colors", "cells")
CELL_KEYS = ("report", "title", "view", "width", "height", "settings")
GRID_KEYS = ("columns", "height")
VARIABLE_KEYS = ("field", "values")


class DashboardError(ValueError):
    """Not a dashboard file."""


FLAGS = ("hide_partial", "trim_empty", "sort_by_value")  # the settings that are on, off or not set


@dataclass(frozen=True)
class Settings:
    """What a reader sets on the whole dashboard or on one chart; None: not set, the next one down applies (the
    chart's over the dashboard's over the view's)."""

    period: str | None = None  # a times.PERIODS name, or settings.CUSTOM with ``dates``
    dates: tuple[date, date] | None = None
    grain: Grain | None = None
    chart: ChartType | None = None
    hide_partial: bool | None = None
    trim_empty: bool | None = None
    sort_by_value: bool | None = None

    def over(self, other: Settings) -> Settings:
        """These settings, and ``other``'s where these are not set."""
        mine = {k: v for k, v in self.to_dict(typed=True).items() if v is not None}
        if "period" in mine:
            mine["dates"] = self.dates
        return replace(other, **mine)

    def to_dict(self, typed: bool = False) -> dict[str, Any]:
        """The settings set, as the file writes them (``typed``: as the class holds them, ``dates`` left out)."""
        out: dict[str, Any] = {}
        for k in ("period", "grain", "chart", *FLAGS):
            v = getattr(self, k)
            if k == "period" and v == settings.CUSTOM and not self.dates and not typed:
                continue  # a range being picked: no period of its own yet
            if v is not None:
                out[k] = v if typed or not hasattr(v, "value") else v.value
        if not typed and self.period == settings.CUSTOM and self.dates:
            out["start"], out["end"] = (d.isoformat() for d in self.dates)
        return out


def read_settings(raw: Any) -> Settings:
    """``settings`` as a file writes them; DashboardError when one is not a setting."""
    if raw is None:
        return Settings()
    if not isinstance(raw, dict):
        raise DashboardError(f"settings {raw!r} is not a mapping")
    unknown = set(raw) - {"period", "start", "end", "grain", "chart", *FLAGS}
    if unknown:
        raise DashboardError(f"unknown settings: {', '.join(sorted(unknown))}")
    period, dates = raw.get("period"), None
    if period is not None and period != settings.CUSTOM and period not in times.PERIODS:
        raise DashboardError(f"period {period!r} is none of {', '.join([*times.PERIODS, settings.CUSTOM])}")
    if period == settings.CUSTOM:
        try:
            dates = date.fromisoformat(raw["start"]), date.fromisoformat(raw["end"])
        except (KeyError, TypeError, ValueError):
            raise DashboardError("a custom period takes a start and an end date, YYYY-MM-DD") from None
        if dates[0] > dates[1]:
            raise DashboardError(f"the custom period starts after it ends: {dates[0]} to {dates[1]}")

    def enum(name: str, kind: type) -> Any:
        v = raw.get(name)
        try:
            return None if v is None else kind(v)
        except ValueError:
            raise DashboardError(f"{name} {v!r} is none of {', '.join(k.value for k in kind)}") from None

    def flag(name: str) -> bool | None:
        v = raw.get(name)
        if v is not None and not isinstance(v, bool):
            raise DashboardError(f"{name} must be true or false, not {v!r}")
        return v

    return Settings(period, dates, enum("grain", Grain), enum("chart", ChartType), *map(flag, FLAGS))


@dataclass(frozen=True)
class Variable:
    """A filter on the whole dashboard: ``field`` in ``values`` (none: not filtered). On a date field, ``values`` are
    its two days, first and last: every chart whose report has the field is filtered to them (one date picker)."""

    field: str
    values: tuple[Any, ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False)  # as the file writes it, to save it back

    def to_dict(self) -> dict[str, Any]:
        out = {**self.raw, "field": self.field, "values": [settings._value(v) for v in self.values]}
        if self.raw and "values" not in self.raw and not self.values:
            del out["values"]
        return out


def _variables(raw: Any) -> list[Variable]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise DashboardError(f"variables {raw!r} is not a list")
    out: list[Variable] = []
    for v in raw:
        if not isinstance(v, dict) or not isinstance(v.get("field"), str) or not isinstance(v.get("values", []), list):
            raise DashboardError(f"variable {v!r}: a field name and a list of values")
        if any(isinstance(x, dict | list) for x in v.get("values", [])):
            raise DashboardError(f"variable {v['field']!r}: each value is a text, a number or true/false")
        if any(x.field == v["field"] for x in out):
            raise DashboardError(f"two variables on {v['field']!r}")
        out.append(Variable(v["field"], tuple(v.get("values", [])), v))
    return out


def read_colors(raw: Any) -> dict[str, dict[str, str]]:
    """``colors`` as a file writes them, ``{field: {value: "#rrggbb"}}``; DashboardError when one is not."""
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(v, dict) for v in raw.values()):
        raise DashboardError(f"colors {raw!r}: a mapping of fields to 'value: \"#rrggbb\"' pairs")
    if charts.SERIES in raw:
        raise DashboardError("colors: the colour of a chart with one series is the chart's, not the dashboard's")
    try:
        return {f: {value_key(v): color_hex(c) for v, c in values.items()} for f, values in raw.items() if values}
    except ValueError as e:
        raise DashboardError(f"colors: {e}") from None


@dataclass(frozen=True)
class Cell:
    """One chart: ``report``'s id, seen through ``view`` (one report's settings, as a saved view holds them).

    ``error``: why the cell cannot be drawn (its view file is missing…); the others are drawn.
    """

    report: str | None
    title: str | None = None
    width: int = 1
    view: Mapping[str, Any] = field(default_factory=dict)
    error: str | None = None
    height: int | None = None  # pixels; None: the grid's
    settings: Settings = field(default_factory=Settings)
    # Its place in the file, which names its state on the page whatever its place on the grid; a name of its own for one
    # added on the page.
    key: int | str = 0
    raw: Any = field(default_factory=dict)  # as the file writes it, to save it back


@dataclass(frozen=True)
class Dashboard:
    name: str
    cells: list[Cell]
    columns: int = DEFAULT_COLUMNS
    height: int = DEFAULT_HEIGHT
    description: str = ""
    folder: str = ""
    settings: Settings = field(default_factory=Settings)
    variables: list[Variable] = field(default_factory=list)
    colors: dict[str, dict[str, str]] = field(default_factory=dict)  # a value's colour on every chart, by field
    sig: str = ""  # a digest of the file: the page's state of a dashboard starts over when its file changes
    file: str = ""  # its path from the dashboards' directory; empty: opened from a disk, or not saved yet
    twin: bool = False  # another file gives the same name in the same folder: the label says which one this is
    extra: dict[str, Any] = field(default_factory=dict)  # what the file says that yamlboard does not know, saved back
    grid: dict[str, Any] = field(default_factory=dict)  # and what it says of its grid

    @property
    def label(self) -> str:
        """``folder - name``, as the board lists reports; the name alone at the top level."""
        label = f"{self.folder} - {self.name}" if self.folder else self.name
        return f"{label} ({PurePosixPath(self.file).name})" if self.twin else label


def _int(grid: Mapping[str, Any], name: str, default: int, lo: int, hi: int) -> int:
    value = grid.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise DashboardError(f"grid {name} must be a whole number from {lo} to {hi}, not {value!r}")
    return value


def _view_file(path: str, base: Path | None) -> tuple[str | None, dict[str, Any]]:
    """A saved view file's report and its settings; DashboardError when it cannot be read."""
    if base is None:
        raise DashboardError(f"view file {path!r}: a dashboard opened from a disk has its views written in")
    target = (base / path).resolve()
    if not target.is_relative_to(base.resolve()):  # the reports' directory only, not the server's disk
        raise DashboardError(f"view file {path!r} is outside the dashboards' directory")
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DashboardError(f"view file {path!r}: {e}") from None
    if not isinstance(doc, dict) or doc.get("yamlboard_settings") != settings.VERSION:
        raise DashboardError(f"view file {path!r} is not a saved view")
    rid = doc.get("report")
    views = doc.get("reports") if isinstance(doc.get("reports"), dict) else {}
    if rid is None and len(views) == 1:
        rid = next(iter(views))
    view = views.get(rid, {})
    return rid, view if isinstance(view, dict) else {}


def _cell(raw: Any, columns: int, base: Path | None, key: int = 0) -> Cell:
    if not isinstance(raw, dict):
        return Cell(None, error=f"not a cell: {raw!r}", key=key, raw=raw)
    title = raw.get("title") if isinstance(raw.get("title"), str) else None
    width = raw.get("width", 1)
    width = min(max(width, 1), columns) if isinstance(width, int) and not isinstance(width, bool) else 1
    height = raw.get("height")
    height = min(max(height, HEIGHTS[0]), HEIGHTS[1]) if isinstance(height, int) and not isinstance(height, bool) else None
    rid, view = raw.get("report"), raw.get("view") or {}
    shape = {"width": width, "height": height, "key": key, "raw": raw}
    try:
        own = read_settings(raw.get("settings"))
        if isinstance(view, str):
            from_file, view = _view_file(view, base)
            rid = rid or from_file
        elif not isinstance(view, dict):
            raise DashboardError(f"view {view!r} is neither a file nor a view")
    except DashboardError as e:
        return Cell(rid if isinstance(rid, str) else None, title, error=str(e), **shape)
    if not isinstance(rid, str):
        return Cell(None, title, error="no report", **shape)
    return Cell(rid, title, view=view, settings=own, **shape)


def load(text: str | bytes, base: Path | None = None, name: str = "", folder: str = "") -> Dashboard:
    """A dashboard from its JSON; ``base`` is the directory its view files are read from (none: inline views
    only). ``name`` when the file gives none. Raises DashboardError when ``text`` is not a dashboard."""
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise DashboardError(f"not JSON: {e}") from None
    if not isinstance(doc, dict) or doc.get("yamlboard_dashboard") != VERSION:
        raise DashboardError(f"not a yamlboard dashboard file (version {VERSION})")
    grid = doc.get("grid") or {}
    if not isinstance(grid, dict):
        raise DashboardError(f"grid {grid!r} is not a mapping")
    columns = _int(grid, "columns", DEFAULT_COLUMNS, 1, MAX_COLUMNS)
    height = _int(grid, "height", DEFAULT_HEIGHT, *HEIGHTS)
    cells = doc.get("cells")
    if not isinstance(cells, list) or not cells:
        raise DashboardError("no cells: a dashboard lists its charts in `cells`")
    return Dashboard(
        name=doc["name"] if isinstance(doc.get("name"), str) and doc["name"].strip() else name or "Dashboard",
        cells=[_cell(c, columns, base, i) for i, c in enumerate(cells)], columns=columns, height=height,
        description=doc.get("description") if isinstance(doc.get("description"), str) else "", folder=folder,
        settings=read_settings(doc.get("settings")), variables=_variables(doc.get("variables")),
        colors=read_colors(doc.get("colors")),
        sig=hashlib.sha1(text if isinstance(text, bytes) else text.encode()).hexdigest()[:12],
        extra={k: v for k, v in doc.items() if k not in KNOWN},
        grid={k: v for k, v in grid.items() if k not in GRID_KEYS},
    )


def dump(d: Dashboard, cells: Sequence[Cell], columns: int, height: int, shared: Settings,
         variables: Sequence[Variable], colors: Mapping[str, Mapping[str, str]] | None = None) -> dict[str, Any]:
    """The dashboard as the page shows it: ``cells`` in their order, sizes and settings, the grid, the dashboard's
    settings, variables and colours. Each cell keeps what its file says of it (its view file, its title)."""
    out: list[dict[str, Any]] = []
    for c in cells:
        if c.error:  # saved as the file has it: the page changes nothing of a cell it cannot draw
            out.append(c.raw)
            continue
        raw = {k: v for k, v in c.raw.items() if k not in ("width", "height", "settings")}
        if c.width != 1:
            raw["width"] = c.width
        if c.height is not None and c.height != height:
            raw["height"] = c.height
        if own := c.settings.to_dict():
            raw["settings"] = own
        out.append(raw)
    doc: dict[str, Any] = {"yamlboard_dashboard": VERSION, "name": d.name}
    if d.description:
        doc["description"] = d.description
    doc["grid"] = {"columns": columns, "height": height, **d.grid}
    if s := shared.to_dict():
        doc["settings"] = s
    if variables:
        doc["variables"] = [v.to_dict() for v in variables]
    if colors := {f: dict(c) for f, c in (colors or {}).items() if c}:
        doc["colors"] = colors
    doc["cells"] = out
    return {**doc, **d.extra}


def with_view(cell: Cell, title: str | None, changed: Mapping[str, Any]) -> Cell:
    """``cell`` with this title (None: the report's) and what ``changed`` sets of its view, as a file writes them. A
    view of a file of its own is then written in the cell: the file, which other dashboards may use, stays as it is. What
    is no cell stays as it is too."""
    if not isinstance(cell.raw, Mapping):
        return cell
    raw = {k: v for k, v in cell.raw.items() if k != "title"} | ({"title": title} if title else {})
    view = {**cell.view, **changed}
    if changed:
        raw |= {"report": cell.report, "view": view}
    return replace(cell, title=title or None, view=view, raw=raw)


def file_name(name: str, taken: Iterable[str]) -> str:
    """The file for a new dashboard called ``name``: ``Sales by day`` is ``sales-by-day.json``, then
    ``sales-by-day-2.json`` when a file of ``taken`` has it, whatever its case."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    stem = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60].strip("-") or "dashboard"
    held = {t.lower() for t in taken}
    return next(f for n in itertools.count(1) if (f := f"{stem}{'' if n == 1 else f'-{n}'}.json") not in held)


def load_dir(directory: str | Path) -> tuple[list[Dashboard], dict[str, str]]:
    """Every ``*.json`` dashboard in ``directory`` and its sub-directories (not hidden ones), by label, and the
    errors by file. A saved view file there is a cell's view, not a dashboard: skipped without an error."""
    root = Path(directory)
    found: list[Dashboard] = []
    errors: dict[str, str] = {}
    for path in sorted(root.rglob("*.json")) if root.is_dir() else []:
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8")
            if _is_view(text):
                continue
            d = load(text, path.parent, path.stem, "" if rel.parent == Path() else rel.parent.as_posix())
            found.append(replace(d, file=rel.as_posix()))
        except UnicodeDecodeError:
            errors[str(path)] = f"{rel}: not UTF-8 text"
        except (OSError, DashboardError) as e:
            errors[str(path)] = f"{rel}: {e}"
    names = Counter(d.label for d in found)
    found = [replace(d, twin=names[d.label] > 1) for d in found]
    return sorted(found, key=lambda d: (d.folder.lower(), d.name.lower(), d.file)), errors


def _is_view(text: str) -> bool:
    try:
        doc = json.loads(text)
    except ValueError:
        return False
    return isinstance(doc, dict) and "yamlboard_settings" in doc


def grid_rows(cells: Sequence[Cell], columns: int) -> list[list[Cell]]:
    """The cells row by row: a cell wider than what is left of a row starts the next one."""
    rows: list[list[Cell]] = []
    used = columns
    for c in cells:
        if used + c.width > columns:
            rows.append([])
            used = 0
        rows[-1].append(c)
        used += c.width
    return rows


@dataclass(frozen=True)
class Plan:
    """What a cell's chart needs: its parameters before coercion, its query's choices, its colours."""

    raw_params: dict[str, Any]
    filters: list[q.Filter]
    kind: ChartType
    row: str | None
    column: str | None
    measures: list[q.Measure]
    grains: dict[str, Grain | None]
    colors: dict[str, dict[str, str]]
    keys: dict[str, Any]  # the session-state keys of the view, to open it on the Reports page
    skipped: list[str]
    period: str = ""  # the first range's period, as a caption says it
    fmt: ChartFormat = field(default_factory=ChartFormat)
    hide_partial: bool = False
    unapplied: list[str] = field(default_factory=list)  # the dashboard's settings and variables this chart cannot take
    unfiltered: dict[str, str] = field(default_factory=dict)  # of ``unapplied``, the filters on no field of the report: their fields' titles, or ""
    no_period: str = ""  # the period asked for that this chart does not have, as a caption says it
    period_filter: q.Filter | None = None  # the dashboard's period, on a report without a range: one of ``filters``
    mode: str = "Chart"  # "Map", "Gantt", "Graph": the cell shows the report's own, as its view was saved on it

    @property
    def shown(self) -> list[q.Measure]:
        """The chart's measures: a pie shows the first."""
        return self.measures[:1] if self.kind.one_dimension else self.measures

    @property
    def kept(self) -> bool:
        """The first measure is split, and the others drawn over it (``charts.keeps_split``)."""
        return charts.keeps_split(self.kind, self.measures, self.column)

    def groups(self) -> tuple[list[q.Group], list[q.Group]]:
        rows = [q.Group(self.row, self.grains.get(self.row))] if self.row else []
        columns = [q.Group(self.column, self.grains.get(self.column))] if self.column else []
        return rows, columns


def _variable_filters(keys: dict[str, Any], report: Report, variables: Sequence[Variable],
                      unapplied: list[str], unfiltered: dict[str, str], titles: Mapping[str, str]) -> set[str]:
    """Each variable with values in place of the view's filters on its field, where the report can filter on it. The
    fields filtered."""
    done = set()
    rid, fields = report.id, report.field_map
    for v in variables:
        if not v.values:
            continue
        f = fields.get(v.field)
        if f is None or not f.filterable:
            unapplied.append(tr("filter on {field}: the report has no such filter", field=v.field))
            unfiltered[unapplied[-1]] = titles.get(v.field, "")  # none: a field that no reader is offered is not named
            continue
        try:
            values = tuple(None if x is None else settings._typed(f, x) for x in v.values)
        except ValueError as e:
            unapplied.append(tr("filter on {field}: {why}", field=v.field, why=e))
            continue
        if f.type.temporal and len(values) != 2:
            unapplied.append(tr("filter on {field}: a date field takes two days, from and to", field=v.field))
            continue
        if f.type.temporal and None not in values and values[0] > values[1]:
            unapplied.append(tr("filter on {field}: the first day is after the last", field=v.field))
            continue
        kept = [x for x in keys.get(f"{rid}:filters", settings.view_filters(report)) if x.field != v.field]
        keys[f"{rid}:filters"] = [*kept, q.Filter(v.field, "between" if f.type.temporal else "in", values)]
        done.add(v.field)
    return done


def period_field(report: Report, *groups: str | None) -> FieldDef | None:
    """The date field a dashboard's period filters in a report without a range: the first of ``groups`` (the chart's)
    that is one and filterable, else the report's only one. None: no such field, or several."""
    dates = {f.name: f for f in report.field_map.values() if f.filterable and f.type.temporal}
    return next((dates[g] for g in groups if g in dates), next(iter(dates.values())) if len(dates) == 1 else None)


def _period_filter(report: Report, over: Settings, groups: Sequence[str | None], unapplied: list[str]) -> q.Filter | None:
    """The filter ``over``'s period means on a report without a range; None, and why, when there is none."""
    if over.period is None or (over.period == settings.CUSTOM and not over.dates):
        return None
    label = (tr("dates {start} to {end}", start=over.dates[0], end=over.dates[1]) if over.period == settings.CUSTOM
             else tr("period {name}", name=times.period_name(over.period)))
    field = period_field(report, *groups)
    if field is None:
        several = [f.title for f in report.field_map.values() if f.filterable and f.type.temporal]
        unapplied.append(tr("{label}: the report has several dates ({fields}) and the chart is grouped by none of them", label=label,
                            fields=", ".join(several)) if several else
                         tr("{label}: the report has no date that can be filtered", label=label))
        return None
    if over.period == settings.CUSTOM:
        return q.Filter(field.name, "between", over.dates)
    if over.period not in q.period_names(field.type):
        unapplied.append(tr("{label}: {field} has no time of day", label=label, field=field.title))
        return None
    return q.Filter(field.name, "period", (over.period,))


def _restored(cell: Cell, report: Report) -> tuple[dict[str, Any], list[str]]:
    """The cell's view as session-state keys, checked as an opened view is, and what was skipped."""
    keys, skipped = settings.restore(json.dumps({"yamlboard_settings": settings.VERSION,
                                                 "reports": {report.id: cell.view}}, default=str), {report.id: report})
    keys.pop("report", None)
    return keys, skipped


def palette(charts_of: Sequence[tuple[Cell, Report]],
            own: Mapping[str, Mapping[str, str]] | None = None) -> dict[str, dict[str, str]]:
    """Each value's colour on the dashboard, by field: ``own`` (the dashboard's), else the first of ``charts_of``
    (its cells in grid order) whose view colours it, else the first report's ``colors`` on the field."""
    views: dict[str, dict[str, str]] = {}
    presets: dict[str, dict[str, str]] = {}
    for cell, report in charts_of:
        keys, _ = _restored(cell, report)
        for f, values in keys.get(f"{report.id}:colors", {}).items():
            if f != charts.SERIES:
                views[f] = {**values, **views.get(f, {})}
        for f in report.fields:
            if f.colors:
                presets[f.name] = {**f.colors, **presets.get(f.name, {})}
    return {f: {**presets.get(f, {}), **views.get(f, {}), **(own or {}).get(f, {})}
            for f in dict.fromkeys([*presets, *views, *(own or {})])}


def colourable(seen: Mapping[str, Mapping[str, Any]], coloured: Mapping[str, Mapping[str, str]]) -> dict[str, list[str]]:
    """The values to offer for colouring, by field: those the charts show (``seen``) and those with a colour, even if
    no chart shows them now. Sorted, as the charts finish in any order; a field with no value (a chart left empty) is
    left out."""
    fields: dict[str, set[str]] = {f: set(values) for f, values in seen.items()}
    for f, values in coloured.items():
        fields.setdefault(f, set()).update(values)
    return {f: sorted(fields[f]) for f in sorted(fields) if fields[f]}


def plan(cell: Cell, report: Report, over: Settings | None = None, variables: Sequence[Variable] = (),
         colors: Mapping[str, Mapping[str, str]] | None = None, titles: Mapping[str, str] | None = None) -> Plan:
    """The chart a cell shows: ``over`` (the chart's settings over the dashboard's), ``variables`` and ``colors``
    (the dashboard's ``palette``) over its view's settings over the report's own, as the Reports page opens them.
    What of ``over`` and ``variables`` the report cannot take (a period its rules refuse, a grain its field does
    not offer) is left out, and said in ``unapplied``. ``titles``: what the dashboard calls each variable (``filter_titles``).

    A period filters the parameters of the report's ``ranges``; without one, a date field (``period_field``)."""
    rid = report.id
    over = over or Settings()
    keys, skipped = _restored(cell, report)
    view = report.view
    unapplied: list[str] = []
    unfiltered: dict[str, str] = {}
    if over.chart is not None:
        keys[f"{rid}:chart"] = over.chart
    keys |= {f"{rid}:{flag}": mine for flag in FLAGS if (mine := getattr(over, flag)) is not None}
    picked = _variable_filters(keys, report, variables, unapplied, unfiltered, titles or {})
    mine = keys.get(f"{rid}:colors", {})
    shared = {f: c for f, c in (colors or {}).items() if f in report.field_map or f == charts.MEASURE}
    if shared:  # the Reports page opens on them too
        keys[f"{rid}:colors"] = {f: {**mine.get(f, {}), **shared.get(f, {})} for f in dict.fromkeys([*mine, *shared])}

    def setting(name: str, default: Any) -> Any:
        return keys.get(f"{rid}:{name}", default)

    raw: dict[str, Any] = {}
    period = ""
    params = report.param_map
    in_range = set()
    refused = False  # the period asked for
    for rg in report.ranges:
        offered = settings.periods(report, rg)
        name = setting(f"period:{rg.start}", settings.default_period(report, rg, offered))
        dates = None
        if over.period == settings.CUSTOM and over.dates:
            if problems := q.check_rules(report, dict(zip((rg.start, rg.end), over.dates, strict=True))):
                unapplied.append(tr("dates {start} to {end}", start=over.dates[0], end=over.dates[1]) + f": {'; '.join(problems)}")
                refused = True
            else:
                name, dates = settings.CUSTOM, over.dates
        elif over.period in offered:
            name = over.period
        elif over.period not in (None, settings.CUSTOM):
            unapplied.append(tr("period {name}: the report does not allow it", name=times.period_name(over.period)))
            refused = True
        if name == settings.CUSTOM and dates is None:  # its dates are not saved: the period the report opens on
            name = settings.default_period(report, rg, offered)
        if dates is not None:
            bounds = dates
            keys[f"{rid}:range:{rg.start}"] = dates  # the Reports page opens on them
            fm = formats.of(report)
            period = period or tr("{start} to {end}", start=fm.day(dates[0]), end=fm.day(dates[1]))
        elif name == settings.CUSTOM:
            bounds = settings.default_range(report, params[rg.start])
        else:
            bounds = settings.period_ends(report, rg, name)
            period = period or formats.of(report).period(name, params[rg.start].clock(bounds[0]), params[rg.end].clock(bounds[1]))
        keys[f"{rid}:period:{rg.start}"] = name
        raw[rg.start], raw[rg.end] = bounds
        in_range |= {rg.start, rg.end}
    for p in report.parameters:
        if p.name not in in_range:
            default = q.typed(p, p.default)
            raw[p.name] = times.today(report.time_zone) if default is None and p.type.temporal else default

    kind = setting("chart", view.chart)
    row = setting("row", view.rows[0] if view.rows else None)
    offered = settings.measures(report)
    measures = [offered[a] for a in setting("measures", settings.default_measures(report))]
    alone = len(measures) > 1 and not (row and setting("split_first", view.split_first))  # several measures, none split
    column = None if kind.one_dimension or kind.cards or alone else setting("col", view.columns[0] if view.columns else None)
    if column == row:
        column = None
    filters = setting("filters", settings.view_filters(report))
    told = len(unapplied)
    own = None if report.ranges else _period_filter(report, over, (row, column), unapplied)
    if kind.cards:  # no group: the view's only told which date the dashboard's period filters
        row = None
    if len(unapplied) > told:
        refused = True
    fm = formats.of(report)
    no_period = "" if not refused else tr("{start} to {end}", start=fm.day(over.dates[0]), end=fm.day(over.dates[1])) if (
        over.period == settings.CUSTOM) else times.period_name(over.period)
    if own and own.field in picked:  # the dashboard's filter on that date says more
        own = None
    if own:  # in place of what the view keeps of that date, not of what it leaves out
        filters = [f for f in filters if f.field != own.field or f.op in q.NEGATED] + [own]
        keys[f"{rid}:filters"] = filters
    dated = [f for f in (row, column) if f and report.field_map[f].grains]
    if over.grain is not None:
        for f in dated:
            if over.grain in report.field_map[f].grains:
                keys[f"{rid}:grain:{f}"] = over.grain
            else:
                unapplied.append(tr("date step {grain} on {field}: not offered", grain=charts.grain_name(over.grain), field=report.field_map[f].title))
    grains = {f: setting(f"grain:{f}", None) for f in dated}
    fmt, problems = settings.format_of(keys, report)
    return Plan(raw, filters, kind, row, column, measures, grains, setting("colors", {}), keys,
                skipped + [f"{rid}: {p}" for p in problems], period, fmt, bool(setting("hide_partial", view.hide_partial)),
                unapplied, unfiltered, no_period, own, cell_mode(keys, report))


def cell_mode(keys: Mapping[str, Any], report: Report) -> str:
    """What a cell draws: ``"Gantt"`` or ``"Map"`` when the report has one and the view was saved on it (without the
    Chart), or was never given rows, as the Reports page opens it; else ``"Chart"``. A view saved on several draws
    one, the chart first: a cell is one picture. ``"Graph"`` only when the view says so: before 1.11 a cell drew none, and
    a dashboard keeps what it shows."""
    offered = [m for m, section in (("Gantt", report.gantt), ("Map", report.map)) if section]
    saved = keys.get(f"{report.id}:mode:advanced") or keys.get(f"{report.id}:mode:basic")
    if saved:
        drawn = [*offered, *(["Graph"] if report.graph else [])]
        return "Chart" if "Chart" in saved else next((m for m in drawn if m in saved), "Chart")
    cards = keys.get(f"{report.id}:chart", report.view.chart).cards  # they need no row group to open on
    return "Chart" if cards or report.view.rows or not offered else offered[0]


def new_cell(report: Report) -> dict[str, Any]:
    """A report as the editor puts it on a dashboard. One whose page opens on the Graph says so in its view."""
    opens_on_graph = report.graph and not report.view.charted and not report.gantt
    return {"report": report.id} | ({"view": {"views": {m: ["Graph"] for m in settings.MODES}}} if opens_on_graph else {})


def with_grains(p: Plan, report: Report, params: Mapping[str, Any]) -> Plan:
    """``p`` with each date field's grain: the view's, else the one the period shown calls for."""
    grains = {f: g or q.default_grain(report, f, params, p.filters) for f, g in p.grains.items()}
    return replace(p, grains=grains)


_OP_WORDS = {"not_in": mark("{field} not {values}"), "contains": mark("{field} contains {values}"),
             "not_contains": mark("{field} does not contain {values}")}
VALUES_LIMIT = 500  # the values a variable offers, from each report that has its field
MAX_FILTER_VALUES = 4  # a filter on a long list reads "A, B, C, D +7"


def _bound(v: Any, fm: Formats, zone: str | None = None) -> str:
    """A filter's value as a caption says it: a day or a time, a midnight without its time. ``zone``: the field's."""
    if isinstance(v, datetime):
        v = times.wall(v, zone)
        return fm.day(v.date() if v.time() == time(0) else v)
    return fm.day(v) if isinstance(v, date) else fm.number(v, str(v))


def filter_text(f: q.Filter, report: Report, most: int = MAX_FILTER_VALUES, text: Callable[[str], str] = str) -> str:
    """One filter as a cell's caption says it, with ``most`` of its values: ``Region: North, South``, ``Amount: 10 to 50``, ``City is empty``.
    ``text``: how a value that is a text is written, ``as_text`` where Markdown is read."""
    title = report.field_map[f.field].title if f.field in report.field_map else f.field
    zone = report.field_map[f.field].zone if f.field in report.field_map else None
    fm = formats.of(report)
    if f.op == "is_null":
        return tr("{field} is empty", field=title)
    if f.op == "not_null":
        return tr("{field} is not empty", field=title)
    if f.op == "period":
        if (of := report.field_map.get(f.field)) is None:
            return f"{title}: {times.period_name(f.values[0])}"
        return f"{title}: {fm.period(f.values[0], *map(of.clock, q.dated(of, f).values))}"
    if f.op in ("between", "not_between") and len(f.values) == 2:
        lo, hi = f.values
        span = ((tr("{start} to {end}", start=_bound(lo, fm, zone), end=_bound(hi, fm, zone)) if isinstance(lo, date) else
                 tr("{low} to {high}", low=_bound(lo, fm, zone), high=_bound(hi, fm, zone))) if lo is not None and hi is not None else
                tr("from {start}", start=_bound(lo, fm, zone)) if lo is not None else tr("up to {end}", end=_bound(hi, fm, zone)))
        return tr("{field} not: {span}", field=title, span=span) if f.op == "not_between" else f"{title}: {span}"
    values = [text(v) if isinstance(v, str) else _bound(v, fm, zone) for v in f.values]
    shown = ", ".join(values[:most]) + (f" +{len(values) - most}" if len(values) > most else "")
    word = _OP_WORDS.get(f.op)
    return f"{title}: {shown}" if word is None else known(word, field=title, values=shown)


def filter_titles(reports: Iterable[Report]) -> dict[str, str]:
    """The fields that a dashboard of ``reports`` can filter on, with the title the first one gives each."""
    out: dict[str, str] = {}
    for report in reports:
        for f in report.field_map.values():  # not ``fields``, which has the excluded ones
            if f.filterable:
                out.setdefault(f.name, f.title)
    return out


def not_applied(p: Plan) -> list[str]:
    """What a chart says of the dashboard's filters that its report has no field for, and of a period it cannot take."""
    named = [title for title in p.unfiltered.values() if title]
    return [*([tr("Dashboard filter not applied: {fields}", fields=", ".join(named))] if named else []),
            *([tr("A dashboard filter is not applied")] if len(named) < len(p.unfiltered) else []),
            *([tr("Period not applied: {period}", period=p.no_period)] if p.no_period else [])]


def chart_title(p: Plan, report: Report) -> str:
    if p.mode == "Gantt":
        return tr("Schedule by {field}", field=report.field_map[report.gantt.label].title)
    if p.mode == "Map":
        label = charts.measure_label(report, p.measures[0]) if p.measures else tr("Rows")
        return tr("{measure} by place", measure=label)
    if p.mode == "Graph":
        return tr("{measure} by link", measure=charts.measure_label(report, p.measures[0]) if p.measures else tr("Row count"))
    return charts.title(report, p.shown, p.row, p.grains.get(p.row), p.column, p.grains.get(p.column))


def skeleton(name: str, views: Sequence[tuple[str, bytes]], columns: int = DEFAULT_COLUMNS,
             height: int = DEFAULT_HEIGHT) -> tuple[dict[str, Any], list[str]]:
    """A dashboard of saved view files' contents, one cell each in the files' order, their views written in;
    and the files skipped, with why."""
    cells: list[dict[str, Any]] = []
    skipped: list[str] = []
    for filename, text in views:
        try:
            doc = json.loads(text)
        except ValueError as e:
            skipped.append(f"{filename}: not JSON ({e})")
            continue
        reports = doc.get("reports") if isinstance(doc, dict) else None
        if not isinstance(reports, dict) or doc.get("yamlboard_settings") != settings.VERSION:
            skipped.append(f"{filename}: not a saved view")
            continue
        rid = doc.get("report") if doc.get("report") in reports else next(iter(reports), None)
        if rid is None:
            skipped.append(f"{filename}: no report in it")
            continue
        cells.append({"report": rid, "view": reports[rid]})
    doc = {"yamlboard_dashboard": VERSION, "name": name, "grid": {"columns": columns, "height": height},
           "cells": cells}
    return doc, skipped
