"""The dashboards the board's storage keeps, as the Dashboards page shows them (docs/design/storage.md): how a list names
them, their document as a ``Dashboard``, and what a save keeps of the charts its author may not see.

A stored document was written by someone, not by whoever maintains the reports: it names no file (``base=None``), its
text is shown as text (``as_text``), and each chart is checked against what its reader may see when it is drawn.

Pure: no Streamlit.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable
from dataclasses import replace

from yamlboard import dashboards, settings
from yamlboard.dashboards import Dashboard
from yamlboard.store import Entry, Stored

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~:$&])")


def as_text(text: str) -> str:
    """``text`` where Streamlit reads Markdown: shown as it is, on one line, with no link, image or formula."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


def options(entries: Iterable[Entry], hidden: Collection[str], taken: Collection[str] = ()) -> dict[str, Entry]:
    """The entries a reader is offered, by the name the list shows, which is also the one of the page's address:
    the same for everyone who opens a shared one. A shared one drawing only ``hidden`` reports is not offered; their own
    always is, to be deleted at least. A name taken twice, or by a file (``taken``), is told by its id."""
    shown = [e for e in entries if e.mine or not e.reports or any(r not in hidden for r in e.reports)]
    names = [_name(e) for e in shown]
    return {n if names.count(n) == 1 and n not in taken else f"{n} {e.id}": e for n, e in zip(names, shown, strict=True)}


def _name(e: Entry) -> str:
    return f"{e.name} ({'shared' if e.shared else 'personal'})"


def about(e: Entry) -> str:
    """Whose it is and who sees it, as text."""
    if e.mine:
        said = "Yours, shared with everyone who may open the board" if e.shared else "Yours: only you see it"
    else:
        said = f"Shared by {e.owner}" if e.owner else "Shared by someone the board no longer knows"
    return said + (f". Last changed by {e.updated_by}" if e.updated_by and e.updated_by != e.owner else "")


def load(stored: Stored) -> Dashboard:
    """The document as a dashboard. Its ``sig`` is its id and version: the page starts over when it is saved again."""
    return replace(dashboards.load(stored.doc, name=stored.entry.name), sig=f"{stored.entry.id}:{stored.entry.version}")


def with_hidden(text: str, before: str, hidden: Collection[str]) -> str:
    """The document ``text`` to save over ``before``, with the charts of ``before`` whose report is ``hidden`` from its
    author, each where it was as far as the grid still goes: nobody removes a chart they do not know is there."""
    doc = json.loads(text)
    for i, cell in enumerate(json.loads(before)["cells"]):
        if isinstance(cell, dict) and cell.get("report") in hidden:
            doc["cells"].insert(i, cell)
    return settings.dumps(doc)
