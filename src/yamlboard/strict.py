"""``yamlboard validate --strict``: the mistakes a report or a dashboard loads with.

- A key of a report that yamlboard does not know. It is ignored, so a misspelt ``filterable`` says nothing.
- A dashboard that does not load, and what each of its charts would leave out: a field, a measure or a period its report
  does not allow. The board says it on the chart, once someone opens the page.

The keys come from the pydantic models (``report_schema``), and the dashboards go through ``dashboards.load_dir`` and
``dashboards.plan``, as on the board: there is no second list of what is allowed. No database is read.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from difflib import get_close_matches
from pathlib import Path
from typing import Any

import yaml

from yamlboard import dashboards, report_schema, settings
from yamlboard.schema import Report

DASHBOARDS = "dashboards"  # the folder, in the reports'


def _shapes(node: Any, defs: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """The schemas ``node`` may stand for, its references and its alternatives followed."""
    if not isinstance(node, dict):
        return
    if "$ref" in node:
        yield from _shapes(defs[node["$ref"].rsplit("/", 1)[-1]], defs)
    for way in ("anyOf", "oneOf", "allOf"):
        for one in node.get(way, ()):
            yield from _shapes(one, defs)
    yield node


def _unknown(key: Any, known: Iterable[Any], where: str = "") -> str:
    near = get_close_matches(str(key), [str(k) for k in known], n=1)
    return f"unknown key {where}{key}" + (f": did you mean {near[0]}?" if near else "")


def unknown_keys(data: Any, node: Any, defs: Mapping[str, Any], where: str = "") -> Iterator[str]:
    """What to say of each key of ``data`` that no schema of ``node`` names, with its path. A mapping whose keys are the
    author's own (``colors``, ``snippets``) takes any."""
    shapes = list(_shapes(node, defs))
    if isinstance(data, list):
        items = [s["items"] for s in shapes if "items" in s]
        for i, x in enumerate(data):
            yield from unknown_keys(x, {"anyOf": items}, defs, f"{where}{i}.")
    elif isinstance(data, dict):
        known: dict[Any, list[Any]] = {}
        for s in shapes:
            for k, v in s.get("properties", {}).items():
                known.setdefault(k, []).append(v)
        free = [s["additionalProperties"] for s in shapes if isinstance(s.get("additionalProperties"), dict)]
        for k, v in data.items():
            if k in known or free:
                yield from unknown_keys(v, {"anyOf": known.get(k, free)}, defs, f"{where}{k}.")
            elif known:  # else the schema says nothing of this mapping's keys
                yield _unknown(k, known, where)


def report_problems(paths: Iterable[str]) -> Iterator[tuple[str, str]]:
    """The unknown keys of each report file, with its path. A file that is no report says nothing here: it did not load."""
    schema = report_schema.build()
    known = {**schema, "properties": schema["properties"] | {k: {} for k in report_schema._INTERNAL}}  # `filename` in older files
    for path in paths:
        try:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        if isinstance(data, dict) and "sql" in data:
            for said in unknown_keys(data, known, schema.get("$defs", {})):
                yield path, f"{path}: {said}"


def _cells(d: dashboards.Dashboard, reports: Mapping[str, Report]) -> Iterator[tuple[bool, str]]:
    """Of each chart of ``d``, what it leaves out: (whether it is a mistake, what to say)."""
    for i, cell in enumerate(d.cells, 1):
        at = f"chart {i}" + (f" ({cell.report})" if cell.report else "")
        report = reports.get(cell.report or "")
        if cell.error or report is None or not report.active:
            yield True, f"{at}: {cell.error or ('no such report' if report is None else 'the report is not active')}"
            continue
        yield from ((True, f"{at}: {_unknown(k, dashboards.CELL_KEYS)}") for k in cell.raw if k not in dashboards.CELL_KEYS)
        yield from ((True, f"{at}: {_unknown(k, settings.KEYS, 'view.')}") for k in cell.view if k not in settings.KEYS)
        plan = dashboards.plan(cell, report, cell.settings.over(d.settings), d.variables)
        yield from ((True, f"{at}: {s}") for s in plan.skipped)
        # The dashboard's filters and period are for the charts that have the field: one that has not is no mistake.
        yield from ((False, f"{at}: left out: {s}") for s in plan.unapplied)


def dashboard_problems(folder: str | Path, reports: Mapping[str, Report]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """The mistakes and the warnings of the dashboards of the reports ``folder``, each with its file."""
    root = Path(folder) / DASHBOARDS
    found, unread = dashboards.load_dir(root)
    errors, warnings = [(path, f"{DASHBOARDS}/{e}") for path, e in unread.items()], []
    for d in found:
        path, name = str(root / d.file), f"{DASHBOARDS}/{d.file}"
        errors += [(path, f"{name}: {_unknown(k, dashboards.KNOWN)}") for k in d.extra]
        for wrong, said in _cells(d, reports):
            (errors if wrong else warnings).append((path, f"{name}: {said}"))
        drawn = [reports[c.report].field_map for c in d.cells if c.report in reports]
        errors += [(path, f"{name}: variable {v.field}: no chart's report has a filterable field of that name") for v in d.variables
                   if drawn and not any(v.field in fields and fields[v.field].filterable for fields in drawn)]
    return errors, warnings
