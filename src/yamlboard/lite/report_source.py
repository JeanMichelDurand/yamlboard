"""The board's report page (``report_view.show``) in the browser: its queries on DuckDB-WASM, on the opened file.

``report_view`` asks for each result as it draws, from sync code; DuckDB-WASM answers later. Where the browser
can wait for a promise inside sync code (JSPI: Chrome, Edge), ``fetch`` waits for it (``pyodide.ffi.run_sync``).
Elsewhere a result not yet in the session's cache is recorded as wanted and the page reruns: ``settle``, awaited
by the page before it draws, runs it; one rerun per new query.

The results stay for the session (``lite.state.cached``): the opened file never changes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pandas as pd
import streamlit as st

from yamlboard import query as q
from yamlboard.dialects import Dialect, for_name
from yamlboard.lite import duck
from yamlboard.lite import state as lite_state
from yamlboard.schema import Report
from yamlboard.source import Source

WANTED = "lite_wanted"  # the statement a run without JSPI could not wait for


class QueryError(Exception):
    """DuckDB refused a statement: its message, without the JS wrapping."""


def enable_components() -> None:
    """Streamlit's custom components (the detail's table, the map) ask ``Runtime.exists()`` and
    ``Runtime.instance()``, which stlite's ``Runtime`` lacks: it has ``streamlit.runtime.exists`` and
    ``get_instance`` instead, on the page's context. Points the first at the second; no-op once Streamlit has them."""
    from streamlit import runtime
    from streamlit.runtime import Runtime

    if not hasattr(Runtime, "exists"):
        Runtime.exists = staticmethod(runtime.exists)
        Runtime.instance = staticmethod(runtime.get_instance)


def _can_wait() -> bool:
    try:
        from pyodide.ffi import can_run_sync
    except ImportError:  # not in a browser (the tests)
        return False
    return can_run_sync()


def _wait(sql: str) -> pd.DataFrame:
    from pyodide.ffi import run_sync

    return run_sync(duck.query(sql))


def make(localize: Callable[[str], str], wait: Callable[[], bool] = _can_wait) -> Source:
    """The page's ``Source``; ``localize``: a statement's SQL pointed at the opened copy of its file."""

    def fetch(url: str, sql: str, binds: dict[str, Any], ttl: int | None = None) -> pd.DataFrame:  # no cache here: ttl unused
        try:
            full = duck.inline(localize(sql), binds)
        except ValueError as e:  # a bind with no value
            raise QueryError(str(e)) from e
        got = lite_state.stored(full)
        if got is None:
            if not wait():
                st.session_state[WANTED] = full
                st.rerun(scope="app")
            try:
                got = _wait(full)
            except Exception as e:  # DuckDB's error, as JS raised it
                raise QueryError(duck.error_text(e)) from e
            lite_state.keep(full, got)
        if isinstance(got, Exception):  # a failure ``settle`` ran into: shown once, tried again on the next run
            st.session_state.results.pop(full, None)
            raise got
        return got

    def resolved_columns(url: str, definition: str, params: dict[str, Any]) -> dict[str, str]:
        report = Report.model_validate_json(definition)
        stmt = q.probe(report, dialect(url), params)
        return q.resolve_columns(report, list(fetch(url, stmt.sql, stmt.binds).columns))

    def dialect(url: str) -> Dialect:
        return for_name("duckdb")

    return Source(fetch, resolved_columns, dialect, (QueryError,), error, deferred_downloads=False)


def error(e: Exception) -> None:
    st.error(f"DuckDB could not run this report: {e}", icon=":material/error:")


async def settle() -> None:
    """Run the statement a previous run wanted (no JSPI), keeping its result or its error."""
    sql = st.session_state.pop(WANTED, None)
    if sql is None or lite_state.stored(sql) is not None:
        return
    try:
        result: pd.DataFrame | Exception = await duck.query(sql)
    except Exception as e:  # noqa: BLE001 — DuckDB's error, as JS raised it
        result = QueryError(duck.error_text(e))
    lite_state.keep(sql, result)
