"""Where a report's queries run, for ``report_view.show``: the board's database (``board.SOURCE``) or DuckDB-WASM in
the browser (``lite.report_source``). The page draws the same; only the queries, their errors and the refresh
controls come from here."""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pandas as pd
import streamlit as st

from yamlboard import query as q
from yamlboard import times
from yamlboard.dialects import Dialect
from yamlboard.plain_text import without_links
from yamlboard.schema import Report


@dataclass(frozen=True)
class Source:
    fetch: Callable[..., pd.DataFrame]  # (place, sql, binds, ttl=report.cache): the result
    resolved_columns: Callable[[q.Place, str, dict[str, Any]], dict[str, str]]  # (place, report as JSON, params)
    dialect: Callable[[q.Place], Dialect]  # (place)
    errors: tuple[type[BaseException], ...]  # what a failed query raises: shown by ``error``, not as a traceback
    error: Callable[[Exception], None]
    refresh: Callable[[], None] | None = None  # None: the results never go stale, no refresh controls
    auto_refresh: Callable[[str, float | None], None] | None = None  # (key, every)
    # A download's file built on click (Streamlit's deferred data), not on every run. stlite 1.9 loses the file
    # before the click ("Deferred file … not found"): lite builds each file as the page draws.
    deferred_downloads: bool = True
    # The signed-in reader's values (access.yml `reader`) for the reports binding them; None, or a None result:
    # nobody signed in, and such a report is refused. Only the board has sign-in.
    reader: Callable[[], dict[str, tuple[Any, ...]] | None] | None = None
    # What keeps the reader's choices, called with a report's id: ``drawn`` after a part of the page that reruns alone,
    # ``forget`` to go back to the report's own view. None: only the browser may keep them (``local_settings``).
    drawn: Callable[[str], None] | None = None
    forget: Callable[[str], None] | None = None
    # Called first in a fragment that shows rows: it reruns alone, without the page's sign-in. Given the report as the
    # page was, it reruns the page if the reader may no longer see it so. None: no sign-in.
    recheck: Callable[[Report], None] | None = None
    # The board's audit trail: told of a request the report does not allow; and given a download (its view, its format,
    # its rows, what builds it), what builds it once recorded. None: no trail.
    refused: Callable[[q.NotAllowed], None] | None = None
    recorded: Callable[[str, str, pd.DataFrame, Callable[[], Any]], Callable[[], Any]] | None = None
    # The report stands alone in another application's page: its parameters above it and not in a sidebar, no saved view.
    framed: bool = False
    # Around what builds a download's file, which runs outside the page: refuses it once the reader's time is over.
    download: Callable[[Callable[[], Any]], Callable[[], Any]] | None = None
    # For a file of more rows than the page shows. Called as the page draws, with the report as the page was given it, where it
    # reads, the rows (``query.EveryRow``), how many it says there are, its cache and the file's format, it gives what reads the rows on the click, for who reads now, and
    # writes them with the function given last. None: lite, which prepares the file in the page.
    whole: Callable[..., Callable[[], Any]] | None = None
    # For a list searched as the reader types (``choice_box``): its result, as ``fetch`` gives one, with its own cache, log and time limit
    # (place, sql, binds, the name of what is chosen, ttl=report.cache, datasource=the list's own or None). None: ``fetch`` is used.
    search: Callable[..., pd.DataFrame] | None = None
    listed: Callable[[Report, str], q.Place | None] | None = None  # where a report's list is read, by its datasource's name; None: not known here
    too_long: Callable[[BaseException], bool] | None = None  # whether a search failed for the time it took
    # For a report that runs on request (``on_request.Kept``): ``fetch`` and ``resolved_columns`` then take its ``ask``. None: they do not.
    kept: Any = None
    within: Callable[[q.Place, int], q.Place] | None = None  # a place whose statements take these seconds at most (``explore``). None: no limit here
    # Writes the HTML download (``html_report.write``). None: not offered, as in lite, which does not carry its library.
    html: Callable[..., str] | None = None

    # When a result was read, in words, and on the board what is known of its data since.
    as_of: Callable[[pd.DataFrame, str | None], str] = lambda df, zone: times.as_of(df.attrs.get("read_at"), zone)

    # What stands for now in a report's periods: given where it reads and its cache. None, its answer too: now is now.
    stands_at: Callable[[q.Place, int | None], datetime | None] | None = None

    def clock(self, report: Report, place: q.Place) -> AbstractContextManager[None]:
        """Around what reads and shows ``report``'s periods."""
        return times.holding(functools.partial(self.stands_at, place, report.cache) if self.stands_at else None)

    @contextmanager
    def shown_errors(self) -> Iterator[None]:
        """A refused request or a failed query, shown in place of the result."""
        try:
            yield
        except q.NotAllowed as e:
            if self.refused:
                self.refused(e)
            st.error(without_links(str(e)), icon=":material/block:")
        except q.ColumnMismatch as e:
            st.error(without_links(str(e)), icon=":material/error:")
        except self.errors as e:
            self.error(e)
