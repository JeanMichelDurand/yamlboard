"""The pages read ahead of their readers when new data is there: ``prepare`` in ``board.yml`` (docs/design/fresh-data.md).

What is asked here is what each page asks when it opens, built by the same functions (``dashboards.plan``, ``query``): the results are
found by their statement, so one that differed would be read for nobody. ``tests/test_prepare.py`` prepares the pages, opens them, and
counts what they still ask.

Nothing here has a reader: a report that binds a reader's value is left out. No Streamlit: ``board`` gives what reads and keeps.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from yamlboard.dashboards import Cell, Dashboard
from yamlboard.region import Prepare
from yamlboard.said import Said
from yamlboard.schema import Report


@dataclass(frozen=True)
class Opening:
    """What one report's page, or one chart of a dashboard, asks when it opens."""

    page: str  # the name of the page on the list
    report: Report
    cell: Cell | None = None
    dashboard: Dashboard | None = None


NO_VERSION = "it has no `version`, nor has its datasource, so the board cannot know when its data changes"


def why_not(report: Report, url: Any) -> str | None:
    """Why the results of ``report``, which reads at ``url`` (``Workspace.url``), are not prepared; None: they are."""
    if report.sources:
        return "it joins several datasources, which is not prepared yet"
    if not getattr(url, "watched", ()):
        return NO_VERSION
    if report.reader_values:
        return "it binds a reader's values, which is not prepared yet"
    if report.cache == 0:
        return "its `cache` is off"
    return None


def openings(asked: Prepare, reports: Mapping[str, Report], found: list[Dashboard]) -> tuple[list[Opening], list[Said]]:
    """What the pages of the list ask, in its order, and the names that are no page."""
    out, wrong = [], []
    for i, name in enumerate(asked.dashboards):
        those = [d for d in found if name in (d.label, d.name, d.file)]
        those = [d for d in those if d.label == name] or those  # a name alone can be that of several folders
        if len(those) != 1:
            what = "several dashboards have this name: write the folder too, as the board lists it" if those else "no such dashboard"
            wrong.append(Said(f"prepare: dashboards: {name!r}: {what}", ("prepare", "dashboards", i), sorted(d.label for d in those or found)))
            continue
        out += [Opening(name, report, cell, those[0]) for cell in those[0].cells
                if (report := reports.get(cell.report or "")) is not None and report.active and not cell.error]
    for i, rid in enumerate(asked.reports):
        report = reports.get(rid)
        if report is None or not report.active:
            wrong.append(Said(f"prepare: reports: {rid!r}: {'not active' if report else 'no such report'}", ("prepare", "reports", i),
                              sorted(k for k, r in reports.items() if r.active)))
            continue
        out.append(Opening(rid, report))
    return out, wrong


def problems(asked: Prepare, reports: Mapping[str, Report], found: list[Dashboard], urls: Mapping[str, Any]) -> tuple[list[Said], list[Said]]:
    """What is wrong in the list, and what to say of it. ``urls``: where each report reads, by its id."""
    every, wrong = openings(asked, reports, found)
    notes: list[Said] = []
    for kind, names in (("dashboards", asked.dashboards), ("reports", asked.reports)):
        for i, name in enumerate(names):
            of = [o.report for o in every if o.page == name and (o.dashboard is not None) == (kind == "dashboards")]
            reasons = {r.id: why_not(r, urls[r.id]) for r in of}
            at = ("prepare", kind, i)
            if reasons and set(reasons.values()) == {NO_VERSION}:
                wrong.append(Said(f"prepare: {kind}: {name!r}: " + (NO_VERSION if kind == "reports" else
                                  "none of its reports has a `version`, nor have their datasources, so the board cannot know when its data changes"), at))
                continue
            notes += [Said(f"prepare: {kind}: {name!r}: " + (f"report {rid!r} is not prepared: {why}" if kind == "dashboards" else
                           f"not prepared: {why}"), at) for rid, why in reasons.items() if why]
    return wrong, notes
