"""The dashboards the board's storage keeps, as the Dashboards page shows them (docs/design/storage.md): how a list names
them, their document as a ``Dashboard``, and what a save keeps of the charts its author may not see.

A stored document was written by someone, not by whoever maintains the reports: it names no file (``base=None``), its
text is shown as text (``as_text``), and each chart is checked against what its reader may see when it is drawn.

Pure: no Streamlit.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import replace

from yamlboard import charts, dashboards, settings
from yamlboard.dashboards import Dashboard
from yamlboard.i18n import tr
from yamlboard.schema import Report
from yamlboard.store import Entry, Person, Profile, Stored

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~:$&])")
# Streamlit makes a link of a bare web address whatever is escaped in it (1.64.0): a word joiner, which does not show, after
# what it looks for breaks it.
_ADDRESS = re.compile(r"https?://|www(?=\.)", re.IGNORECASE)


def as_text(text: str) -> str:
    """``text`` where Streamlit reads Markdown: shown as it is, on one line, with no link, image or formula."""
    text = _ADDRESS.sub(lambda m: m[0] + "\u2060", " ".join(text.split()))
    return _MARKDOWN.sub(r"\\\1", text)


def hidden_in(reports: Iterable[str | None], entry: Entry | None, who: Person | None, hidden: Collection[str],
              known: Collection[str]) -> set[str]:
    """Those of a stored dashboard's ``reports`` that ``who`` is not told of: the ``hidden`` ones, and those not ``known``
    to the board, as nothing says who may see a report that is gone or does not load. Its owner and an admin are told of
    the latter: they can mend the dashboard."""
    told = entry is None or entry.mine or (who is not None and who.profile is Profile.ADMIN)
    return {r for r in reports if r is not None and (r in hidden or not (told or r in known))}


def options(entries: Iterable[Entry], who: Person | None, hidden: Collection[str], known: Collection[str],
            taken: Collection[str] = ()) -> dict[str, Entry]:
    """The entries a reader is offered, by the name the list shows, which is also the one of the page's address:
    the same for everyone who opens a shared one. A shared one drawing only reports ``hidden_in`` it is not offered; their
    own always is, to be deleted at least. A name taken twice, or by a file (``taken``), is told by its id."""
    shown = [e for e in entries if e.mine or not e.reports
             or len(hidden_in(e.reports, e, who, hidden, known)) < len(set(e.reports))]
    names = [_name(e) for e in shown]
    return {n if names.count(n) == 1 and n not in taken else f"{n} {e.id}": e for n, e in zip(names, shown, strict=True)}


def _name(e: Entry) -> str:
    return f"{e.name} ({'shared' if e.shared else 'personal'})"


def about(e: Entry) -> str:
    """Whose it is and who sees it, as text."""
    if e.mine:
        said = tr("Yours, shared with everyone who may open the board") if e.shared else tr("Yours: only you see it")
    else:
        said = tr("Shared by {owner}", owner=e.owner) if e.owner else tr("Shared by someone the board no longer knows")
    return said + (tr(". Last changed by {owner}", owner=e.updated_by) if e.updated_by and e.updated_by != e.owner else "")


def load(stored: Stored) -> Dashboard:
    """The document as a dashboard. Its ``sig`` is its id and version: the page starts over when it is saved again."""
    return replace(dashboards.load(stored.doc, name=stored.entry.name), sig=f"{stored.entry.id}:{stored.entry.version}")


def without(d: Dashboard, hidden: Collection[str], reports: Mapping[str, Report]) -> tuple[Dashboard, frozenset[str]]:
    """``d`` without the charts of ``hidden`` reports, nor the filters and colours on a field, or of a measure, that none
    of the charts left has: they name a hidden report's field, and its values. And these fields and measures (``_of``)."""
    cells = [c for c in d.cells if c.report not in hidden]
    if len(cells) == len(d.cells):
        return d, frozenset()
    left = {f for c in cells if (r := reports.get(c.report or "")) is not None for f in r.field_map} | {charts.MEASURE}
    fields = frozenset({v.field for v in d.variables} | set(d.colors)) - left
    colors = {f: c for f, c in d.colors.items() if f not in fields}
    known = {"Row count"} | {charts.measure_key(r, m) for c in cells if (r := reports.get(c.report or "")) is not None
                             for m in settings.measures(r).values()}
    measures = colors.pop(charts.MEASURE, {})
    if shown := {m: c for m, c in measures.items() if m in known}:
        colors[charts.MEASURE] = shown
    return (replace(d, cells=cells, variables=[v for v in d.variables if v.field not in fields], colors=colors),
            fields | {_of(m) for m in measures if m not in known})


def open_to_all(d: Dashboard, reports: Mapping[str, Report]) -> bool:
    """Whether everyone who may open the board finds a shared ``d`` in their list: a report of it names no right. Only then
    is its name posted where many people read (``yamlboard send``)."""
    return any((r := reports.get(c.report or "")) is not None and r.active and not r.rights for c in d.cells)


def _of(measure: str) -> str:
    """A measure's own colour, among the fields ``without`` left out."""
    return f"{charts.MEASURE}:{measure}"


def with_hidden(text: str, before: str, hidden: Collection[str], fields: Collection[str] = (), places: Collection[int] | None = None) -> str:
    """The document ``text`` to save over ``before``, with what ``without`` left out of it for its author: each chart where
    it was as far as the grid still goes, the filters and colours on ``fields``. Nobody removes what they do not know is
    there. ``places``: where these charts are, for a file, whose charts may name their report in a view file."""
    doc, old = json.loads(text), json.loads(before)
    for i, cell in enumerate(old["cells"]):
        if i in places if places is not None else isinstance(cell, dict) and cell.get("report") in hidden:
            doc["cells"].insert(i, cell)
    now = {v["field"] for v in doc.get("variables") or []}
    if back := [v for v in old.get("variables") or [] if v["field"] in fields and v["field"] not in now]:
        doc["variables"] = [*(doc.get("variables") or []), *back]
    colors = doc.get("colors") or {}
    back = {f: c for f, c in (old.get("colors") or {}).items() if f in fields}
    measures = {m: c for m, c in ((old.get("colors") or {}).get(charts.MEASURE) or {}).items() if _of(m) in fields}
    if measures:
        back[charts.MEASURE] = {**measures, **(colors.get(charts.MEASURE) or {})}
        colors = {f: c for f, c in colors.items() if f != charts.MEASURE}
    if back:
        doc["colors"] = {**back, **colors}
    return settings.dumps(doc)
