"""A dashboard as a page of ``html_file``, for one person: each chart computed as in the messages of ``yamlboard send``
(``dashboard_figures``), and drawn as on the board. Pure: no Streamlit."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from yamlboard import dashboard_figures, dashboards, export, html_report
from yamlboard import query as q
from yamlboard.dashboard_figures import Noted, Panel, Reads
from yamlboard.dashboards import Dashboard, Plan
from yamlboard.dialects import Dialect
from yamlboard.engine import DB_ERRORS, Workspace
from yamlboard.html_file import Card, Page
from yamlboard.schema import Report

MAX_ROWS = 200  # of each table: a page of several charts is read for them


@dataclass(frozen=True)
class Made:
    """A chart's card, and whose figures it holds: its report, and each query it was made with."""

    card: Card
    report: str = ""
    runs: tuple[tuple[str | None, int], ...] = ()
    failed: bool = False


def made(d: Dashboard, ws: Workspace, values: Mapping[str, tuple[Any, ...]] | None, read: Reads) -> list[Made]:
    """Each chart of ``d`` (``dashboard_figures.seen_by``), with the reader ``values`` of the person it is for."""
    colors = dashboards.palette([(c, ws.reports[c.report]) for c in d.cells if c.report in ws.reports], d.colors)
    out = [dashboard_figures.each(c, d, ws, values, read, _card, colors) for c in d.cells]
    return [Made(told(m.title, m.note, m.about), failed=m.failed) if isinstance(m, Panel) else m for m in out]


def _card(title: str, _about: str, report: Report, plan: Plan, params: dict[str, Any], place: q.Place, dialect: Dialect,
          ws: Workspace, read: Reads) -> Made:
    noted = Noted(read)
    got = html_report.fetch(report, plan, params, place, ws.url(report), dialect,
                            read.columns(place, report, params), noted, DB_ERRORS)
    return Made(drawn(title, report, plan, params, got), report.id, tuple(noted.runs))


def drawn(title: str, report: Report, plan: Plan, params: Mapping[str, Any], got: html_report.Read) -> Card:
    """A chart under its title on the dashboard, from what was read."""
    about = html_report.about(report, plan, params, got.df.attrs.get("read_at"))
    return replace(html_report.planned(report, plan, params, got, MAX_ROWS), heading=title, about=about)


def told(title: str, note: str, about: str = "") -> Card:
    """A chart that is not drawn, and why."""
    return Card(title, about, notes=[note])


def not_offered(reports: Mapping[str, Report]) -> Collection[str]:
    """The reports whose ``formats`` leave HTML out: the board offers no such file of them."""
    return {k for k, r in reports.items() if "HTML" not in export.formats(r.formats)}


def page(d: Dashboard, cards: Sequence[Card]) -> Page:
    return Page(d.name, html_report.fitted(cards), d.description)
