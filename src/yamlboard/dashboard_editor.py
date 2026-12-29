"""The dashboard editor's contract between the page that opens it and the component that draws it
(docs/design/storage.md, "The editor"). Not built yet: ``edit`` raises.

The component shows two lists, the reports and the worklist, and a grid. It moves cards; what a card's chart shows is
the page's business.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Card:
    """A chart on the grid, or an entry of one of the two lists."""

    key: str  # names it among the cards given to ``edit``, whatever its place: the page's for those it gives
    title: str  # plain text
    kind: str = ""  # of chart, for its icon: a ``ChartType``'s value; empty: the report's own
    width: int = 1  # grid columns, 1 to ``Layout.columns``
    height: int | None = None  # pixels, within ``dashboards.HEIGHTS``; None: the grid's
    source: str = ""  # of a card dropped or added in the editor: the ``key`` of the list entry it came from


@dataclass(frozen=True)
class Layout:
    columns: int  # 1 to ``dashboards.MAX_COLUMNS``
    cards: tuple[Card, ...] = ()  # in reading order: they fill the grid row by row


def edit(layout: Layout, reports: Sequence[Card], worklist: Sequence[Card], key: str) -> Layout | None:
    """Draw the editor on ``layout``; the layout as the reader changed it since the last run, None: they did not.

    ``key`` names the component's state: another key starts over. The keys of ``reports`` and of ``worklist`` are
    distinct, across both. A card added from a list gets a new ``key`` and that entry's as its ``source``, and keeps
    both: the page gives it back so until the dashboard is saved. A report can be added several times, a worklist entry
    once: it is not offered while a card has it as its ``source``. A card no longer in the layout was removed.
    """
    raise NotImplementedError("the dashboard editor is not built yet")
