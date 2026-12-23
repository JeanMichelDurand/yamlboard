"""What the board's pages share: the workspace, the cached queries and how a failed one is shown."""

from __future__ import annotations

import functools
import os
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from yamlboard import query as q
from yamlboard import uploads
from yamlboard.engine import DB_ERRORS, Workspace, columns_for, dialect_of, engine_for, error_text, run
from yamlboard.schema import Report
from yamlboard.source import Source

REPORT_PAGE = "board_pages/report.py"  # for st.switch_page, relative to app.py


IMPORTED = "yb:imported"  # the folder imported in this session (import_folder): it replaces `yamlboard run`'s
IMPORTS = "yb:imports"  # a counter moved on by each import, so the uploader starts empty again


def reports_dir() -> Path | None:
    """The folder imported in this session, else the one ``yamlboard run`` names; None: none yet, the board starts
    empty. Read on every run, not once: an import changes it, and so do the tests."""
    if st.session_state.get(IMPORTED) and can_import():
        return Path(st.session_state[IMPORTED])
    env = os.environ.get("YAMLBOARD_REPORTS")
    return Path(env) if env else None


def dashboards_dir() -> Path | None:
    folder = reports_dir()
    return None if folder is None else folder / "dashboards"


@st.cache_resource(ttl=60)
def _workspace(reports: str, datasources: str | None) -> Workspace:
    return Workspace.open(reports, datasources)


def workspace() -> Workspace:
    folder = reports_dir()
    if folder is None:
        return Workspace({}, {})
    # An imported folder brings its own datasources.yml: `--datasources` named the files of `yamlboard run`'s.
    datasources = None if can_import() else os.environ.get("YAMLBOARD_DATASOURCES")
    return _workspace(str(folder), datasources)


def can_import() -> bool:
    """``yamlboard run`` named no folder: the board imports one. That board listens on this machine only, since an
    imported folder runs its SQL here; a board started on a folder, served to others, never offers it."""
    return os.environ.get("YAMLBOARD_IMPORT") == "1"


# The previous folder's choices: a report id, a dashboard label, a dashboard opened or made from it.
FOLDER_STATE = ("report", "dashboard", "dashboard_opened", "dashboard_json")


def import_folder() -> None:
    """Import a folder of reports from the reader's disk: its YAML files, its ``datasources.yml``, its
    ``dashboards/`` and any data file in it are copied for this session, replacing the folder shown until then.
    Nothing when ``can_import`` says no."""
    if not can_import():
        return
    files = st.file_uploader(
        "Import a folder of reports", accept_multiple_files="directory",
        key=f"yb:folder{st.session_state.get(IMPORTS, 0)}",
        help="The reports' YAML files, with their datasources.yml and dashboards/, as in `yamlboard run FOLDER`. "
             "They are copied into a temporary folder of the machine running yamlboard, deleted when it stops: "
             "a dashboard saved there goes with it. A datasources.yml path is read from where yamlboard was started.")
    if not files:
        return
    try:
        folder = uploads.write((f.name, f.getvalue()) for f in files)
    except uploads.UploadError as e:
        st.error(str(e), icon=":material/error:")
        return
    previous = st.session_state.get(IMPORTED)
    st.session_state[IMPORTED] = str(folder)
    st.session_state[IMPORTS] = st.session_state.get(IMPORTS, 0) + 1
    for key in FOLDER_STATE:
        st.session_state.pop(key, None)
        st.query_params.pop(key, None)
    if previous:
        uploads.remove(previous)
    st.rerun()


CACHE_TTL = 600  # seconds a query result is reused, unless --cache-ttl says otherwise
MAX_CACHE_TTL = 86400
REFRESH = "yb:refresh"  # a counter in the session: auto-refresh and the refresh button move it on


def cache_ttl(default: int = CACHE_TTL) -> int:
    """``$YAMLBOARD_CACHE_TTL`` (``--cache-ttl``), read on every run; 0: no cache."""
    raw = os.environ.get("YAMLBOARD_CACHE_TTL")
    return default if raw in (None, "") else min(int(raw), MAX_CACHE_TTL)


def cache_key(default: int = CACHE_TTL) -> tuple[int, int] | None:
    """What keys a cached result besides its query: the TTL's current slot (a result is at most ``ttl`` seconds
    old) and the session's refresh count (a refresh runs the query again). None: no cache."""
    ttl = cache_ttl(default)
    if ttl <= 0:
        return None
    return int(time.time() // ttl), int(st.session_state.get(REFRESH, 0))


def refresh() -> None:
    st.session_state[REFRESH] = int(st.session_state.get(REFRESH, 0)) + 1


def _query(url: str, sql: str, binds: dict[str, Any]) -> pd.DataFrame:
    return run(engine_for(url), q.Statement(sql, binds))


@functools.cache
def cached(fn: Callable[..., Any], ttl: int, max_entries: int = 256, show_spinner: bool | str = False) -> Any:
    """``fn`` under ``st.cache_data`` for ``ttl`` seconds. The TTL is read on every run (``cache_ttl``) and the
    decorator takes it once: so the decorator is applied here, per TTL, and old slots expire with it."""
    return st.cache_data(ttl=ttl, max_entries=max_entries, show_spinner=show_spinner)(fn)


def _fetch(url: str, sql: str, binds: dict[str, Any], slot: tuple[int, int]) -> pd.DataFrame:
    return _query(url, sql, binds)  # `slot` only keys the cache: not `_slot`, which st.cache_data would not hash


def fetch(url: str, sql: str, binds: dict[str, Any]) -> pd.DataFrame:
    slot = cache_key()
    return _query(url, sql, binds) if slot is None else cached(_fetch, cache_ttl())(url, sql, binds, slot)


def _columns(url: str, definition: str, params: dict[str, Any]) -> dict[str, str]:
    return columns_for(engine_for(url), Report.model_validate_json(definition), params)


def _resolved_columns(url: str, definition: str, params: dict[str, Any], slot: tuple[int, int]) -> dict[str, str]:
    return _columns(url, definition, params)


def resolved_columns(url: str, definition: str, params: dict[str, Any]) -> dict[str, str]:
    """``definition``, the report as JSON, keys the cache on the report as it is now: the YAML reloads every
    minute, and the dev app's changes with each edit."""
    slot = cache_key()
    if slot is None:
        return _columns(url, definition, params)
    return cached(_resolved_columns, cache_ttl())(url, definition, params, slot)


def auto_refresh(key: str, every: float | None) -> None:
    """Rerun the whole page every ``every`` seconds, its queries anew. A fragment's timer reruns only the fragment:
    on a timer run (not one the page started, which sets ``key`` first) it moves the refresh count on and reruns the
    page."""
    if not every:
        return
    st.session_state[key] = True

    @st.fragment(run_every=every)
    def tick() -> None:
        if st.session_state.pop(key, False):
            return
        refresh()
        st.rerun(scope="app")

    tick()


def db_error(e: Exception) -> None:
    """The driver's message and the run in the log, not a traceback quoting the SQL to the report's readers."""
    run_id = getattr(e, "run_id", None)
    st.error(f"The database could not run this report: {error_text(e)}"
             + (f"\n\nRun `{run_id}` in the log." if run_id else ""), icon=":material/error:")


SOURCE = Source(fetch, resolved_columns, lambda url: dialect_of(engine_for(url)), DB_ERRORS, db_error, refresh,
                auto_refresh)


def shown_errors() -> AbstractContextManager[None]:
    """A refused request or a failed query, shown in place of the result."""
    return SOURCE.shown_errors()
