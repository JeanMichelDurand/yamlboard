"""``yamlboard validate --strict``: the mistakes a report or a dashboard loads with.

- A key of a report that yamlboard does not know. It is ignored, so a misspelt ``filterable`` says nothing. A key written twice
  is the same kind of mistake: the last one wins.
- A dashboard that does not load, and what each of its charts would leave out: a field, a measure or a period its report
  does not allow. The board says it on the chart, once someone opens the page.

The keys come from the pydantic models (``report_schema``), and the dashboards go through ``dashboards.load_dir`` and
``dashboards.plan``, as on the board: there is no second list of what is allowed. No database is read.

No message quotes a value of a filter, a colour or a share line: it can be a customer's name, and many read a CI's log.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from difflib import get_close_matches
from pathlib import Path
from typing import Any

import yaml

from yamlboard import charts, dashboards, region, report_schema, settings, yaml_text
from yamlboard.i18n import LANGUAGES
from yamlboard.said import Said, under
from yamlboard.schema import Report

DASHBOARDS = "dashboards"  # the folder, in the reports'
# How ``dashboards.plan`` ends what it says of a filter without quoting its values.
PLAIN = ("the report has no such filter", "a date field takes two days, from and to", "the first day is after the last")
OWN = "x-"  # a key of the report's top level that starts so is its author's: the usual place of YAML anchors


def _shapes(node: Any, defs: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """The schemas ``node`` may stand for, its references and its alternatives followed."""
    if not isinstance(node, dict):
        return
    if "$ref" in node:
        yield from _shapes(defs[node["$ref"].rsplit("/", 1)[-1]], defs)
    for way in ("anyOf", "oneOf", "allOf"):
        for one in node.get(way, ()):
            yield from _shapes(one, defs)
    for way in ("if", "then", "else"):  # an older section's shape is under `then` (``report_schema._older``)
        yield from _shapes(node.get(way), defs)
    yield node


def _unknown(key: Any, known: Iterable[Any], where: str = "", at: tuple[Any, ...] = (), older: Iterable[Any] = ()) -> Said:
    """``at``: the mapping that holds the key. ``older``: the known keys that nobody should write now."""
    near = get_close_matches(str(key), [str(k) for k in known if k not in older], n=1)
    near = f": did you mean {near[0]}?" if near else ""
    return Said(f"unknown key {where}{key}{near}", (*at, key), [k for k in known if k not in older],
                bare=f"unknown key {yaml_text.where((*at, key))}{near}")


def unknown_keys(data: Any, node: Any, defs: Mapping[str, Any], at: tuple[Any, ...] = ()) -> Iterator[Said]:
    """What to say of each key of ``data`` that no schema of ``node`` names, with its path. A mapping whose keys are the
    author's own (``colors``, ``snippets``) takes any."""
    shapes, where = list(_shapes(node, defs)), "".join(f"{k}." for k in at)
    if isinstance(data, list):
        items = [s["items"] for s in shapes if "items" in s]
        for i, x in enumerate(data):
            yield from unknown_keys(x, {"anyOf": items}, defs, (*at, i))
    elif isinstance(data, dict):
        known: dict[Any, list[Any]] = {}
        for s in shapes:
            for k, v in s.get("properties", {}).items():
                known.setdefault(k, []).append(v)
        if any(s.get("additionalProperties") is False for s in shapes):  # its model refused them already
            data = {k: v for k, v in data.items() if k in known}
        free = [s["additionalProperties"] for s in shapes if isinstance(s.get("additionalProperties"), dict)]
        for k, v in data.items():
            if k in known or free:
                yield from unknown_keys(v, {"anyOf": known.get(k, free)}, defs, (*at, k))
            elif known:  # else the schema says nothing of this mapping's keys
                yield _unknown(k, known, where, at, [n for n, nodes in known.items() if any(
                    isinstance(o, dict) and o.get("doNotSuggest") for o in nodes)])


def misspelt(data: Any, places: Iterable[Sequence[Any]], model: str = "") -> Iterator[Said]:
    """What to say of the unknown keys that look like a known one, at the ``places`` of ``data`` where a key is missing: a report,
    or the ``model`` it holds. For a file that is refused already: without ``--strict``, one that loads says nothing of them."""
    schema = report_schema.build()
    defs = schema.get("$defs", {})
    for place in dict.fromkeys(map(tuple, places)):
        shapes, held = list(_shapes(defs[model] if model else schema, defs)), data
        for step in place:
            nodes = [s["items"] for s in shapes if "items" in s] if isinstance(step, int) else [
                found for s in shapes if (found := s.get("properties", {}).get(step, s.get("additionalProperties")))]
            shapes = list(_shapes({"anyOf": nodes}, defs))
            try:
                held = held[step]
            except (LookupError, TypeError):  # a name of pydantic's own in the place, not a key of the file
                held = None
        known = {k: isinstance(v, dict) and v.get("doNotSuggest") for s in shapes for k, v in s.get("properties", {}).items()}
        now = [k for k, older in known.items() if not older]
        for k in held if isinstance(held, dict) else ():
            if k not in known and k not in report_schema._INTERNAL and (near := get_close_matches(str(k), [n for n in now if n not in held], n=1)):
                yield Said(f"unknown key {''.join(f'{x}.' for x in place)}{yaml_text.key(k)}: did you mean {near[0]}?", (*place, k), now)


def _twice(text: str) -> Iterator[Said]:
    """Each key a YAML text writes twice in one mapping, with its line."""
    todo, seen = [yaml.compose(text, yaml.SafeLoader)], set()
    while todo:
        node = todo.pop()
        if id(node) in seen:  # an anchor, or None
            continue
        seen.add(id(node))
        if isinstance(node, yaml.SequenceNode):
            todo += node.value
        elif isinstance(node, yaml.MappingNode):
            keys = set()
            for k, v in node.value:
                todo.append(v)
                if isinstance(k, yaml.ScalarNode) and k.tag != "tag:yaml.org,2002:merge":
                    if k.value in keys:
                        twice = "this key is written twice, and only the last one counts"
                        yield Said(f"line {k.start_mark.line + 1}: {twice}", line=k.start_mark.line + 1, bare=twice)
                    keys.add(k.value)


def report_problems(paths: Iterable[str]) -> Iterator[tuple[str, str]]:
    """The unknown keys of each report file, with its path. A file that is no report says nothing here: it did not load."""
    schema = report_schema.build()
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        yield from ((path, under(f"{path}: ", said)) for said in text_problems(text, path, schema))


def text_problems(text: str, path: str, schema: Mapping[str, Any] | None = None) -> Iterator[Said]:
    """The unknown keys of the text of a report, that of ``path``, and those written twice. ``schema``: the reports', once built."""
    try:
        data = yaml_text.load(text)
    except yaml.YAMLError:
        return
    if isinstance(data, dict) and "sql" in data:
        schema = schema or report_schema.build()
        known = {**schema, "properties": schema["properties"] | {k: {} for k in report_schema._INTERNAL}}  # `filename` in older files
        data = {k: v for k, v in data.items() if not str(k).startswith(OWN)}
        if isinstance(data.get("options"), dict):  # the older format's own key, which never did anything here
            data["options"] = {k: v for k, v in data["options"].items() if k != "viewType"}
        wrong = [Said(w, (w.partition(" ")[0],)) for w in region.misplaced(data, path)]
        data = {k: v for k, v in data.items() if k not in region.ONLY_HERE}
        yield from (*wrong, *unknown_keys(data, known, schema.get("$defs", {})), *_twice(text))


def missing_texts(reports: Iterable[Report]) -> list[tuple[str, str]]:
    """The texts that a report's ``translations`` leave out, with its path: a warning, as the report's own show there."""
    return [(r.path, Said(f"report {r.id!r}: translations.{lang} leaves out {', '.join(missing)}", ("translations", lang)))
            for r in reports for lang, missing in r.untranslated().items()]


def same_titles(reports: Iterable[Report]) -> list[tuple[str, str]]:
    """The reports that have the title of another one in some language, with their path: a warning, as the list then needs
    their ids to tell them apart."""
    active = [r for r in reports if r.active]
    out: dict[tuple[str, str, str], tuple[str, str]] = {}
    for lang in LANGUAGES:
        first: dict[str, Report] = {}
        for r in active:
            name = r.told(lang).name
            if (one := first.setdefault(name, r)) is not r:
                out.setdefault((one.id, r.id, name), (r.path, Said(
                    f"report {r.id!r}: has the title of report {one.id!r}, {name!r}, for who reads the board in {lang!r}: the "
                    "list shows their ids after it", ("title",))))
    return [*out.values()]


def _hushed(said: str) -> str:
    """``said`` without what it quotes of a file whose shape is wrong, which can be a value: a mapping, a list, or the text
    found in the place of one."""
    said = re.sub(r"[\[{].*[\]}]", "…", said, flags=re.DOTALL)
    said = re.sub(r"(not a cell: ).*", r"\1…", said, flags=re.DOTALL)
    return re.sub(r"\b(variables?|settings|colors|grid|view) (['\"\d]).*?(?=: a field name| is not a | is neither|: a mapping)", r"\1 …",
                  said, flags=re.DOTALL)


def _view(view: Mapping[str, Any]) -> Iterator[Said]:
    """The keys of a cell's view, at each level, that the board does not read."""
    yield from (_unknown(k, settings.KEYS, "view.", ("view",)) for k in view if k not in settings.KEYS)
    for name, known in settings.NESTED.items():
        held = view.get(name)
        parts = held.items() if isinstance(held, dict) else enumerate(held) if isinstance(held, list) else ()
        for at, part in parts:
            if isinstance(part, dict):
                yield from (_unknown(k, known, f"view.{name}.{at}.", ("view", name, at)) for k in part if k not in known)


def _left_out(cell: dashboards.Cell, report: Report, d: dashboards.Dashboard) -> Iterator[tuple[bool, str]]:
    """What the board would leave out of a chart: (whether it is a mistake, what to say)."""
    entries = cell.view.get("filters") or []
    if not isinstance(entries, list):
        yield True, Said("view.filters is not a list", ("view", "filters"))
    else:
        for i, entry in enumerate(entries):
            if settings.checked_filters(report, [entry])[1]:
                name = entry.get("field") if isinstance(entry, dict) else None
                yield True, Said(f"view.filters.{i} on {name} is not allowed: it takes a filterable field, an operator, and the values "
                                 "that go with both", ("view", "filters", i), [n for n, f in report.field_map.items() if f.filterable])
    plan = dashboards.plan(replace(cell, view={k: v for k, v in cell.view.items() if k != "filters"}), report,
                           cell.settings.over(d.settings), d.variables)
    for said in plan.skipped:
        what = said.removeprefix(f"{report.id}: ")
        if what.startswith("share"):
            said = "view.share is not allowed: it takes a field the chart can be split by, and values of its type"
        elif what.startswith("colour"):
            said = "view.colors is not allowed: it takes fields of the report, and colours written \"#rrggbb\""
        yield True, Said(said, ("view",))
    for v in d.variables:
        if not v.values and not ((f := report.field_map.get(v.field)) and f.filterable):  # ``plan`` says it once a value is picked
            yield False, f"left out: filter on {v.field}: the report has no such filter"
    for said in plan.unapplied:  # for the charts that have the field: one that has not is no mistake
        # The other reasons are a value's that is not of the field's type, and quote it.
        if said.startswith("filter on ") and not said.endswith(PLAIN):
            said = f"{said.partition(': ')[0]}: a value is not of the field's type"
        yield False, f"left out: {said}"


def _cells(d: dashboards.Dashboard, reports: Mapping[str, Report], broken: Iterable[str]) -> Iterator[tuple[bool, str]]:
    """Of each chart of ``d``, what is wrong or left out: (whether it is a mistake, what to say)."""
    for i, cell in enumerate(d.cells, 1):
        at = f"chart {i}" + (f" ({cell.report})" if cell.report else "")
        report = reports.get(cell.report or "")
        if cell.error or report is None or not report.active:
            no_report = cell.report is not None and not cell.error
            yield True, Said(f"{at}: " + (_hushed(cell.error) if cell.error else "the report is not active" if report else
                                          "its report did not load" if cell.report in broken else "no such report"),
                             ("cells", i - 1, "report") if no_report else ("cells", i - 1),
                             [r.id for r in reports.values() if r.active] if no_report else None)
            continue
        yield from ((True, under(f"{at}: ", _unknown(k, dashboards.CELL_KEYS), "cells", i - 1)) for k in cell.raw if k not in dashboards.CELL_KEYS)
        yield from ((True, under(f"{at}: ", said, "cells", i - 1)) for said in _view(cell.view))
        yield from ((wrong, under(f"{at}: ", said, "cells", i - 1)) for wrong, said in _left_out(cell, report, d))


def _ids(paths: Iterable[str]) -> set[str]:
    """The ``id`` of each file that did not load, where it can be read."""
    out = set()
    for path in paths:
        try:
            data = yaml_text.load(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            out.add(data["id"])
    return out


def dashboard_problems(folder: str | Path, reports: Mapping[str, Report],
                       unloaded: Iterable[str] = ()) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    """The mistakes and the warnings of the dashboards of the reports ``folder``, each with its file, and the dashboards
    that have no mistake. ``unloaded``: the report files that did not load."""
    root, broken = Path(folder) / DASHBOARDS, _ids(unloaded)
    found, unread = dashboards.load_dir(root)
    errors, warnings = [(path, f"{DASHBOARDS}/{_hushed(e)}") for path, e in unread.items()], []
    fine = []
    for d in found:
        path, name = str(root / d.file), f"{DASHBOARDS}/{d.file}"
        wrong = [_unknown(k, dashboards.KNOWN) for k in d.extra]
        wrong += [_unknown(k, dashboards.GRID_KEYS, "grid.", ("grid",)) for k in d.grid]
        wrong += [_unknown(k, dashboards.VARIABLE_KEYS, f"variables.{i}.", ("variables", i)) for i, v in enumerate(d.variables) for k in v.raw
                  if k not in dashboards.VARIABLE_KEYS]
        drawn = [reports[c.report].field_map for c in d.cells if c.report in reports]
        if drawn:
            wrong += [Said(f"variable {v.field}: no chart's report has a filterable field of that name", ("variables", i, "field"))
                      for i, v in enumerate(d.variables)
                      if not any(v.field in fields and fields[v.field].filterable for fields in drawn)]
            wrong += [Said(f"colors.{f}: no chart's report has a field of that name", ("colors", f)) for f in d.colors
                      if f != charts.MEASURE and not any(f in fields for fields in drawn)]
        cells = list(_cells(d, reports, broken))
        wrong += [said for bad, said in cells if bad]
        errors += [(path, under(f"{name}: ", w)) for w in wrong]
        warnings += [(path, under(f"{name}: ", said)) for bad, said in cells if not bad]
        if not wrong:
            fine.append(name)
    return errors, warnings, fine
