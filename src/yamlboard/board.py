"""What the board's pages share: the workspace, the cached queries and how a failed one is shown."""

from __future__ import annotations

import contextlib
import functools
import importlib.util
import itertools
import logging
import os
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn, TypeVar
from urllib.parse import urlsplit

import pandas as pd
import streamlit as st
from streamlit.delta_generator import DeltaGenerator
from streamlit.runtime.scriptrunner import StopException, add_script_run_ctx, get_script_run_ctx

from yamlboard import (
    access,
    audit,
    channels,
    dashboards,
    deployed,
    embed_token,
    embedding,
    formats,
    html_report,
    i18n,
    kept_dashboards,
    logs,
    mailings,
    metrics,
    on_request,
    prepare,
    reader_alerts,
    region,
    results,
    running,
    settings,
    snippets,
    store,
    theme,
    times,
    ui,
    uploads,
    url_state,
    versions,
)
from yamlboard import query as q
from yamlboard.dialects import Dialect
from yamlboard.engine import (
    DB_ERRORS,
    Cancelled,
    LimitedUrl,
    TimeLimit,
    VersionQuery,
    Workspace,
    all_watched,
    at_most,
    check_wanted,
    columns_for,
    every_row,
    reader_text,
    run,
    urls_of,
    watched_by,
)
from yamlboard.i18n import known, language, later, mark, tr, trn
from yamlboard.names import RESULTS_VAR, RULED_VAR, megabytes
from yamlboard.plain_text import without_links
from yamlboard.rest import ApiSource
from yamlboard.schema import CACHE_TTL, CHANNELS_FILE, Report, ReportError, shared_sources
from yamlboard.source import Source
from yamlboard.sources import address_of, dialect_at, engine_at, named, refreshed_at
from yamlboard.version_query import LIMIT, look, look_failure

REPORT_PAGE = "board_pages/report.py"  # for st.switch_page, relative to app.py


T = TypeVar("T")
SIGN_IN_DOCS = "https://jeanmicheldurand.github.io/yamlboard/docs/concepts/sign-in/"  # docs/concepts/sign-in.md
IMPORTED = "yb:imported"  # the folder imported in this session (import_folder): it replaces `yamlboard run`'s
IMPORTS = "yb:imports"  # a counter moved on by each import, so the uploader starts empty again


def reports_dir() -> Path | None:
    """The folder imported in this session, else the one ``yamlboard run`` names; None: none yet, the board starts
    empty. Read on every run, not once: an import changes it, and so do the tests."""
    if st.session_state.get(IMPORTED) and can_import():
        return Path(st.session_state[IMPORTED])
    if deployed.on():
        return (st.session_state.get(VERSION) or deployed.follower().current()).folder
    env = os.environ.get("YAMLBOARD_REPORTS")
    return Path(env) if env else None


VERSION = "yb:version"  # the version of a deployed copy this session shows (deployed.Version)


def _settle_version() -> None:
    """The version of a deployed copy this run of the page shows. It only ever refuses, when the board may show none, and stops
    the page then: it gives no right."""
    try:
        version = deployed.follower().current()
    except deployed.Closed:
        st.session_state[RIGHTS] = access.REFUSED
        st.error(tr("This board shows nothing for now: it cannot read its reports. Try again later."), icon=":material/lock:")
        st.stop()
    if version.signs_in:
        _RULED.add(str(version.folder))
    st.session_state[VERSION] = version


def _moved_on() -> bool:
    """A full run would show another version than this session does, or none."""
    if not deployed.on():
        return False
    try:
        return deployed.follower().current() is not st.session_state.get(VERSION)
    except deployed.Closed:
        return True


def folder_name() -> str:
    """The reports' folder, as the browser keeps this board's settings under it: a deployed copy's stays from one version to
    the next."""
    return deployed.name() if deployed.on() else str(reports_dir())


def dashboards_dir() -> Path | None:
    folder = reports_dir()
    return None if folder is None else folder / "dashboards"


READ = "yb:read"  # the folder as this run of the page shows it: its path, and what ``_read`` gave


@dataclass(frozen=True, eq=False)
class _Folder:
    """A folder as it was read once. An error in a part's place is raised where the part is asked for (``_part``)."""

    rules: access.Access | Exception | None
    reports: Workspace | Exception
    board: region.Board | Exception  # board.yml, which the reports' weeks and days are counted by
    dashboards: tuple[list[dashboards.Dashboard], dict[str, str]]  # its files; of a folder without rules, they are read as they are asked for
    shared: snippets.Shared | Exception  # its snippets and shared sources, for a draft of one of its reports


@st.cache_resource(ttl=60)
def _read(folder: str, datasources: str | None, _board: region.Board | Exception, board: str) -> _Folder:
    """The folder, kept for a minute: its reports, the access rules they are shown by, and its settings, always of one read.
    ``board``: what ``board.yml`` holds. Its change is read at once, with all the rest."""
    def content() -> tuple[Workspace | Exception, tuple[list[dashboards.Dashboard], dict[str, str]], snippets.Shared | Exception]:
        try:
            ws: Workspace | Exception = Workspace.open(folder, datasources)
        except Exception as e:  # noqa: BLE001 — raised by ``_part``
            ws = e
        return ws, dashboards.load_dir(Path(folder) / "dashboards"), _held(folder)

    try:
        rules, (ws, files, shared) = access.together(folder, content, _rules)
    except access.AccessError as e:
        rules, (ws, files, shared) = e, content()
    if isinstance(ws, Workspace):
        metrics.declare({k: metrics.JOINED if r.sources else r.datasource for k, r in ws.reports.items()})
    return _Folder(rules, ws, _board, files, shared)


def _held(folder: str) -> snippets.Shared | Exception:
    """What the folder's reports share, read now and not when a report asks."""
    try:
        shared = snippets.shared(Path(folder))
        for name, s in shared.items():
            with contextlib.suppress(OSError, UnicodeDecodeError):
                shared[name] = replace(s, text=s.read(), path=None)
        with contextlib.suppress(ReportError):  # wrong or not there: said to the report that asks for them
            shared_sources(shared)
    except Exception as e:  # noqa: BLE001 — raised by ``_part``
        return e
    return shared


def _latest(folder: str) -> _Folder:
    """The folder as it is now, a minute old at most. What did not load is tried again each time."""
    try:
        place: region.Board | Exception = region.load(folder)
    except region.RegionError as e:
        place = e
    # An imported folder brings its own datasources.yml: `--datasources` named the files of `yamlboard run`'s.
    asked = (folder, None if can_import() else os.environ.get("YAMLBOARD_DATASOURCES"), place,
             place.model_dump_json() if isinstance(place, region.Board) else str(place))
    found = _read(*asked)
    if isinstance(found.rules, Exception) or isinstance(found.reports, Exception):
        _read.clear(*asked)
    return found


def settle() -> None:
    """First in each run of the page: the folder as all of this run shows it, on a deployed copy that of one version. A part that
    reruns alone keeps it (``recheck``)."""
    _say_memory()
    _look_again()
    if deployed.on():
        _settle_version()
    folder = reports_dir()
    if folder is None:
        st.session_state.pop(READ, None)
    else:
        st.session_state[READ] = (str(folder), latest := _latest(str(folder)))
        if PREPARING is None and isinstance(latest.board, region.Board) and latest.board.prepared and not can_import() and cache_ttl():
            start_preparing()  # the board did not start with a list (``cli``): it has one now


def _shown(folder: str) -> _Folder:
    kept = st.session_state.get(READ)
    return kept[1] if kept and kept[0] == folder else _latest(folder)


def _part(found: T | Exception) -> T:
    if isinstance(found, Exception):
        raise found
    return found


def _access(folder: str) -> access.Access | None:
    """The folder's access rules; None: it has none, and the board is open. ``AccessError``: they do not load."""
    return _part(_shown(folder).rules)


def _workspace(folder: str) -> Workspace:
    return _part(_shown(folder).reports)


_access.clear = _workspace.clear = _read.clear  # type: ignore[attr-defined]  # one read: neither is forgotten alone


def read_again() -> None:
    """A file of the folder was written here: this run reads it again too."""
    _read.clear()
    st.session_state.pop(READ, None)


def shared() -> snippets.Shared:
    """The folder's snippets and shared sources, those the reports of this page were read with."""
    return _part(_shown(str(reports_dir())).shared)


def dashboard_files() -> tuple[list[dashboards.Dashboard], dict[str, str]]:
    """The folder's dashboards, by label, and what is wrong with the others. With access rules, those read with the
    reports and the rules."""
    folder = reports_dir()
    if folder is None:
        return [], {}
    found = _shown(str(folder))
    return dashboards.load_dir(folder / "dashboards") if found.rules is None else found.dashboards


def _every(folder: Path) -> Workspace:
    """Every report of ``folder``, whatever the reader may see."""
    try:
        _part(_shown(str(folder)).board)
        return _workspace(str(folder))
    except region.RegionError as e:  # its weeks would start on the wrong day: no report, rather than wrong totals
        st.error(tr("The board's regional settings do not load, so it shows nothing. {why}", why=e), icon=":material/public_off:")
        st.stop()


def workspace() -> Workspace:
    """The reports of the folder this reader may see (``gate`` signed them in), their texts in the reader's language. With access control, the reports
    that failed to load are not listed: their errors name files the reader may not see (``yamlboard validate``)."""
    folder = reports_dir()
    if folder is None:
        return Workspace({}, {})
    ws = _every(folder).told(language())
    held = held_rights()
    if held is access.REFUSED:
        return Workspace({}, {})
    if held is None:  # nobody signed in: a report of each reader's own rows has no reader, so it is not offered
        return Workspace({k: r for k, r in ws.reports.items() if not r.reader_values}, ws.errors, ws.datasources)
    return Workspace({k: r for k, r in ws.reports.items() if access.can_see(r.rights, held)}, {}, ws.datasources)


# --- sign-in: access.yml in the reports' folder (access.py) ----------------------------------------------------

def hidden_reports() -> set[str]:
    """The ids of the folder's reports this reader may not see: a dashboard drops their cells rather than show a
    card naming a report the reader cannot open. Empty without access control."""
    folder = reports_dir()
    held = held_rights()
    if folder is None:
        return set()
    if held is None:
        return {k for k, r in _every(folder).reports.items() if r.reader_values}
    return {k for k, r in _every(folder).reports.items() if not access.can_see(r.rights, held)}


RIGHTS = "yb:rights"  # the signed-in reader's rights, or ``access.REFUSED``; absent: the board has no access control
RIGHTS_OF = "yb:rights_of"  # in a frame, the reader they were read for (``Identity.key``)
PERSON = "yb:person"  # who signed in, for the storage (store.Person); absent: nobody
VISITED = "yb:visited"  # the storage knows that this session's reader came
ASKED_BY = "yb:asked_by"  # who signed in last in this session, for what it has run
GATED = "yb:gated"  # in the session of a page that ``gate`` guards: ``recheck`` checks it
READER = "yb:reader"  # the signed-in reader's values (access.yml `reader`), name -> tuple; absent: nobody signed in


def reader_values() -> dict[str, tuple[Any, ...]] | None:
    """The signed-in reader's values, which the reports bind as ``:reader_<name>``; None: nobody signed in, and a
    report binding one is refused (``query.coerce_parameters``). ``NotAllowed`` for a reader who is refused."""
    _check_let_in()
    return st.session_state.get(READER)


_RULED: set[str] = set()  # the folders where this process has seen access rules, broken ones included


def held_rights() -> access.Held:
    """What this session's reader holds: the one place the pages and the queries ask. In a frame, never None: ``REFUSED``
    as soon as the reader's time is over, or once a new token names them otherwise and until ``gate`` has read their
    rights again. A part of a page that reruns alone does not go through ``gate``, but it comes here."""
    held = st.session_state.get(RIGHTS)
    if embedding.framed():
        who = embedding.identity()
        if who is None or held is None or st.session_state.get(RIGHTS_OF) != who.key:
            return access.REFUSED
    return held


class NotLetIn(q.NotAllowed):
    """This session's reader is refused, or not there any more."""


@dataclass(frozen=True)
class _Asker:
    """Who a dashboard's cells were asked for, and the audit session they are recorded in."""

    frame_key: tuple[str, str, str] | None  # ``Identity.key``; None outside a frame, where a session keeps its reader
    session: str | None  # None: no audit trail
    audited: set[tuple]


_ASKER: ContextVar[_Asker | None] = ContextVar("yb_asker", default=None)


def for_cells() -> Callable[[], AbstractContextManager[None]]:
    """Called on the page, gives what each of its threads enters. Streamlit starts the page of a frame's next reader while the
    threads of the one before still run, with the same session: these ask for nothing more, and are not recorded as the next."""
    who = embedding.identity() if embedding.framed() else None
    asker = _Asker(who.key if who else None, *((_audit_session(), st.session_state.setdefault(AUDITED, set()))
                                               if audit.active() else (None, set())))

    @contextlib.contextmanager
    def entered() -> Iterator[None]:
        token = _ASKER.set(asker)
        try:
            yield
        finally:
            _ASKER.reset(token)

    return entered


def _check_let_in() -> None:
    asker, gone = _ASKER.get(), False
    if asker is not None and embedding.framed():
        who = embedding.identity()
        gone = who is None or who.key != asker.frame_key
    if gone or held_rights() is access.REFUSED:
        raise NotLetIn(tr("Your session has ended in the application that shows this page.") if embedding.framed() else
                       tr("You are not signed in any more: reload the page."))


def _rules(folder: str) -> access.Access | None:
    """The folder's access rules as they are now; None: it has none, and the board is open. A folder that cannot be read (a volume
    that is gone) is an error, not a folder without rules, and so are rules that were there before (a deployment that replaces the
    files)."""
    try:
        os.listdir(folder)
    except OSError as e:
        raise access.AccessError(f"{folder}: cannot be read: {e}") from e
    try:
        rules = access.load(folder)
    except access.AccessError:  # broken, but there
        _RULED.add(folder)
        raise
    if rules is not None:
        _RULED.add(folder)
    elif folder in _RULED or (os.environ.get(RULED_VAR) and folder == os.environ.get("YAMLBOARD_REPORTS")):
        raise access.AccessError(f"{folder}: `{access.ACCESS_FILE}` was there and is gone. Put it back, or restart the board to "
                                 "open it to everyone")
    return rules


def claims() -> dict[str, Any] | None:
    """The signed-in reader's ID-token claims, in a frame those of the application's token; None: nobody is signed in."""
    if embedding.framed():
        who = embedding.identity()
        return who.claims if who else None
    return st.user.to_dict() if st.user.is_logged_in else None


def logged_reader() -> AbstractContextManager[None]:
    """Around every query, one the cache answers too: its run is logged with the reader ``gate`` signed in (``_named``).
    ``NotLetIn`` for a reader who is refused."""
    _check_let_in()
    named = _named()
    _check_let_in()  # again, after: a frame's reader can change at any time under a dashboard's thread (``for_cells``)
    return named


def _named() -> AbstractContextManager[None]:
    """The records of the block name the reader ``gate`` let in; without access control, or for one who is refused,
    nobody. The email is the one the access rules trust (``Access.reader``), never a claim taken as it is."""
    signed = claims() if held_rights() not in (None, access.REFUSED) else None
    try:  # a fragment rerun skips `gate`: a file broken since then fails the next full run, not this query
        rules = _access(str(reports_dir())) if signed else None
    except access.AccessError:
        rules = None
    return logs.context(**logs.reader_fields(signed, rules.reader(signed).email if rules else None))


# --- the audit trail (audit.py): what cannot be recorded is not shown ----------------------------------------------

AUDIT_SESSION, AUDITED = "yb:audit:session", "yb:audit:seen"  # an id of ours for the session, and the events it wrote


class NotAudited(q.NotAllowed):
    """The audit trail cannot be written, so the reader gets nothing: the pages show it as a refused request."""


def _audit_session() -> str:
    # not Streamlit's session id, which lets a browser join the session again
    return st.session_state.setdefault(AUDIT_SESSION, uuid.uuid4().hex)


def _write_audit(event: str, outcome: str = "ok", **known: Any) -> None:
    try:
        audit.write(event, outcome, channel="board", **known)
    except audit.AuditError as e:
        logging.getLogger(logs.LOGGER).error("%s", e)
        raise NotAudited(tr("This board records who reads what, and its record cannot be written: nothing is shown. "
                            "Tell the person who runs it.")) from e


def audited(event: str, outcome: str = "ok", key: tuple = (), **known: Any) -> None:
    """Write an event of this session, with the reader, report, view and dashboard of the run log's context. Once a
    session for the same event and ``key``: Streamlit reruns the page on every click."""
    if not audit.active():
        return
    known = {**audit.fields(), **known}
    told = ("reason", "report", "view", "dashboard", "dashboard_id", "run_id")
    once = (event, outcome, *(known.get(k) for k in told), *key)
    asker = _ASKER.get()
    seen = asker.audited if asker else st.session_state.setdefault(AUDITED, set())
    if once not in seen:
        _write_audit(event, outcome, session=asker.session if asker else _audit_session(), **known)
        seen.add(once)  # after: one that could not be written is tried again


_CHANGES = {store.Action.BUILD: "create", store.Action.CHANGE: "change", store.Action.SHARE: "share",
            store.Action.UNSHARE: "unshare", store.Action.DELETE: "delete"}


def _note(event: str, outcome: str = "ok", **known: Any) -> None:
    """``_write_audit`` of what is done already: one that cannot be written is in the run log only."""
    with contextlib.suppress(NotAudited):
        _write_audit(event, outcome, **known)


def _about(entry: store.Entry) -> dict[str, Any]:
    return {"dashboard": entry.name, "dashboard_id": entry.id, "own": entry.mine}


def changed(action: store.Action | None, do: Callable[[], T], entry: store.Entry | None = None,
            also: Sequence[store.Entry] = ()) -> T:
    """``do()``, a change to what the storage keeps for this person, and its records: one before it (``started``), or it
    is not made, and one of what came of it. So a disk that fills in between leaves a line all the same. ``action``:
    None deletes all their data, and ``also`` the dashboards that go with it. Raises what ``do`` does, and
    ``StoreError`` when the first record cannot be written."""
    if not audit.active():
        return do()
    event = f"dashboard_{_CHANGES[action]}" if action else "data_delete"

    def ended(done: T, known: dict[str, Any]) -> None:
        for gone in also:
            _note("dashboard_delete", **{**known, **_about(gone)})
        _note(event, **{**known, **(_about(done.entry) if isinstance(done, store.Stored) else {})})

    return _around(event, _about(entry) if entry else {}, do, ended,
                   lambda: action is None or store.may(person(), action, entry))


def asked(event: str, do: Callable[[], T], **about: Any) -> T:
    """As ``changed``, for what a person asks to be sent: a mailing, an alert."""
    if not audit.active():
        return do()
    return _around(event, about, do, lambda _done, known: _note(event, **known), lambda: True)


def _around(event: str, about: Mapping[str, Any], do: Callable[[], T], ended: Callable[[T, dict[str, Any]], None],
            allowed: Callable[[], bool]) -> T:
    """``do()`` between its two records. ``allowed``: a refusal is the request's, not a right's."""
    known = {"own": True, **about, "session": _audit_session()}
    with _named():
        known = {**{k: v for k, v in audit.fields().items() if k in ("sub", "tid", "email")}, **known}
        try:
            _write_audit(event, "started", **known)
        except NotAudited:
            raise store.StoreError(tr("This board records who changes what, and its record cannot be written. Tell the "
                                      "person who runs it.")) from None
        try:
            done = do()
        except store.Refused:
            _note(event, "refused", reason="request" if allowed() else "rights", **known)
            raise
        except store.StoreError as e:
            reason = "conflict" if isinstance(e, (store.Conflict, store.Missing)) else "storage"
            _note(event, "failed", reason=reason, **known)
            raise
        except Exception:
            _note(event, "failed", reason="error", **known)
            raise
        ended(done, known)
    return done


def refused_dashboard(name: str, id: str | None = None) -> None:
    """An address naming a dashboard that is not listed. The page opens another one, so this need not stop it."""
    with contextlib.suppress(NotAudited), _named():
        audited("read", "refused", dashboard=name, dashboard_id=id,
                reason="rights" if held_rights() is not None else "reader_values")


def refused_request(e: q.NotAllowed) -> None:
    """A request the report does not allow. Nothing is shown, so a trail that cannot be written changes nothing."""
    if not isinstance(e, (NotAudited, NotLetIn)):  # the second: `gate` records who it refuses
        with contextlib.suppress(NotAudited), _named():
            audited("read", "refused", key=(str(e),), reason="request")


def _recorded(view: str, fmt: str, df: pd.DataFrame, build: Callable[[], Any]) -> Callable[[], Any]:
    """``build``, a download's file, recorded each time it is built, before the browser gets it. Streamlit builds it on a
    click, in a thread that knows no session: who and what are read now."""
    if not audit.active():
        return build
    with _named():
        known = {"view": view, **audit.fields(), "session": _audit_session(), "format": fmt.lower(), "rows": len(df),
                 "run_id": df.attrs.get("run_id")}

    def recorded() -> Any:
        content = build()
        _write_audit("export", **known)
        return content

    return recorded


# The files of ``whole`` that a process makes at once: each takes a core and holds its rows. One of 100,000 rows of 15 columns
# took 13 s alone, and four at once 70 s each (2026-12-30, 4 cores). The others wait, less than the 180 s a browser does. A
# session has one at a time, and its other clicks do not wait: each would hold one of the few threads that make every download.
_MAKING = threading.BoundedSemaphore(2)
_MAKING_WAIT = 30  # seconds
_MAKERS: set[str] = set()  # the sessions whose file is being made, or waits
_MAKERS_LOCK = threading.Lock()


def _maker(ctx: Any) -> str:
    return ctx.session_id


def whole(report: Report, place: q.Place, rows: q.EveryRow, announced: int, ttl: int | None, fmt: str,
          write: Callable[[pd.DataFrame], str | bytes]) -> Callable[[], Any]:
    """What builds, on a click, a file of ``rows``: ``Source.whole``. Streamlit calls it in a thread of its own pool, long
    after the page: another one enters the reader's session, asks again whether they may still see ``report`` as the page was
    given it, runs the statement and records the file with the rows it has. The result is not kept in the cache, which every
    reader shares. ``announced``: the rows that the page says it has. ``ui.NoFile``: none was built, and why."""
    ctx, asker, about = get_script_run_ctx(), for_cells(), logs.current()

    def read() -> Any:
        add_script_run_ctx(threading.current_thread(), ctx)
        with asker(), logs.context(**about):
            session = _maker(ctx)
            with _MAKERS_LOCK:
                if free := session not in _MAKERS:
                    _MAKERS.add(session)
            if not free:
                _export_audit("failed", fmt, reason="busy")
                raise ui.NoFile(tr("Another file of yours was being made: download this one again."))
            try:
                if not _MAKING.acquire(timeout=_MAKING_WAIT):
                    _export_audit("failed", fmt, reason="busy")
                    raise ui.NoFile(tr("Too many files were being made on this board: try again."))
                try:
                    return make()
                finally:
                    _MAKING.release()
            finally:
                with _MAKERS_LOCK:
                    _MAKERS.discard(session)

    def make() -> Any:
        if not _unchanged(report):  # after the wait
            _export_audit("refused", fmt, reason="rights")
            raise ui.NoFile(tr("The report, or what your account may see, has changed: reload the page."))
        try:
            with logged_reader():
                there = _now(place, cache_ttl(own=ttl), cache_key(own=ttl))
                df, unsorted = every_row(lambda stmt: _query(there, stmt.sql, stmt.binds), rows,
                                         place if isinstance(place, str) else "")
        except q.NotAllowed as e:
            raise ui.NoFile(str(e)) from None
        except DB_ERRORS as e:  # its text can quote a row: the run's line of the log has what it may
            _export_audit("failed", fmt, reason="database", run_id=getattr(e, "run_id", None))
            raise ui.NoFile(tr("The database could not run this report: {why}", why=reader_text(e))) from None
        run_id, cut = df.attrs.get("run_id"), len(df) > rows.most
        if cut and not rows.settled:  # the page, whose count can be as old as the cache, said that the file has every row
            _export_audit("failed", fmt, reason="conflict", run_id=run_id)
            refresh()  # the page counts them again when it is drawn, which is when it says this
            raise ui.NoFile(tr("There are more rows than when the page counted them, and more than a file takes ({n}): see the "
                               "new count, and download again.", n=i18n.number(rows.most)))
        df = df.head(rows.most)
        try:
            content = write(df)
            if isinstance(content, str):
                content = content.encode()  # as Streamlit does, but where a text that cannot be is said
        except Exception as e:  # noqa: BLE001 — no memory, a full disk, a text that the format cannot hold
            log = logging.getLogger(logs.LOGGER)
            log.error("run %s: its %s file could not be made: %s", run_id, fmt, type(e).__name__)
            _export_audit("failed", fmt, reason="error", run_id=run_id)
            raise ui.NoFile(tr("The file could not be made: try another format, or fewer rows.")) from None
        try:
            _export_audit("ok", fmt, rows=len(df), run_id=run_id)
        except NotAudited as e:
            raise ui.NoFile(str(e)) from None
        notes = []
        if len(df) != announced:
            notes.append(trn("The file has {n} row, not {announced}: they have changed since the page counted them.",
                             "The file has {n} rows, not {announced}: they have changed since the page counted them.",
                             len(df), announced=i18n.number(announced)))
        if cut and unsorted:
            notes.append(tr("The database cannot sort {fields}: another download may have other rows.",
                            fields=", ".join(report.field_map[f].title for f in unsorted)))
        return ui.Noted(content, " ".join(notes)) if notes else content

    build = later(times.still(read))

    def built() -> Any:
        with ThreadPoolExecutor(1, thread_name_prefix="yamlboard-file") as thread:  # not Streamlit's, which would keep the session
            return thread.submit(build).result()

    return built


def _export_audit(outcome: str, fmt: str, **known: Any) -> None:
    if not audit.active():
        return
    with _named():
        known = {**audit.fields(), "format": fmt.lower(), "session": _audit_session(), **known}
    if outcome == "ok":
        _write_audit("export", **known)
    else:  # there is no file either way
        _note("export", outcome, **known)


def recorded_dashboard(name: str, id: str | None, read: Sequence[Mapping[str, Any]],
                       build: Callable[[], Any]) -> Callable[[], Any]:
    """``build``, a dashboard's file, recorded as a download is (``_recorded``): a line per chart in it, of ``read``: its
    report, its rows, its run."""
    if not audit.active():
        return build
    with logged_reader():
        known = {**audit.fields(), "view": "Dashboard", "dashboard": name, "dashboard_id": id, "session": _audit_session(),
                 "format": "html"}

    def recorded() -> Any:
        content = build()
        for one in read or [{}]:
            _write_audit("export", **{**known, **one})
        return content

    return recorded


def _audit_gate(folder: Path | None) -> None:
    """Record the reader ``gate`` let in, and an address naming a report they may not see, or none: the page opens
    another one."""
    if not audit.active():
        return
    _audit_session()  # both made here: a dashboard's cells, each in its thread, would make their own
    st.session_state.setdefault(AUDITED, set())
    with _named():
        if held_rights() is not None:
            audited("sign_in")
        meant = st.query_params.get(url_state.OPEN)
        asked = meant or st.query_params.get("report")
        if folder is None or not asked or embedding.framed():  # a frame's page opens no other one: it says so (`not_here`)
            return
        every = _every(folder).reports
        named = [rid for rid, r in every.items() if asked == rid or (not meant and url_state.named(r, asked))]
        if not named:
            audited("read", "refused", reason="unknown_report")
        hidden = hidden_reports().intersection(named)
        if not hidden or any(every[rid].active for rid in named if rid not in hidden):  # one they may see has that name: it opens
            return
        for rid in hidden:
            audited("read", "refused", report=rid,
                    reason="rights" if held_rights() is not None else "reader_values")


def _sign_out() -> None:
    try:
        with _named():
            audited("sign_out")
    except NotAudited:  # logged: a reader can always leave
        pass
    from yamlboard import unsaved

    unsaved.forget(person())
    st.logout()


def _auth_secrets() -> Mapping[str, Any]:
    try:
        return st.secrets.get("auth") or {}
    except Exception:  # noqa: BLE001 — no secrets.toml at all (StreamlitSecretNotFoundError) or a malformed one
        return {}


def missing_providers(names: list[str]) -> list[str]:
    """The providers ``access.yml`` names that ``secrets.toml`` does not configure (``[auth.<name>]``)."""
    auth = _auth_secrets()
    shared = ("redirect_uri", "cookie_secret")
    if not all(auth.get(k) for k in shared):
        return names
    return [n for n in names if not isinstance(auth.get(n), Mapping) or not auth[n].get("client_id")]


# Microsoft Entra ID's sign-in hosts: the global cloud, US Government, China (21Vianet)
MICROSOFT_HOSTS = ("login.microsoftonline.com", "login.microsoftonline.us", "login.partner.microsoftonline.cn",
                   "login.chinacloudapi.cn")


def microsoft_providers(names: list[str]) -> list[str]:
    """The providers among ``names`` that sign in with Microsoft Entra ID: their ``server_metadata_url`` in
    ``secrets.toml`` is on a Microsoft sign-in host. ``access.Access.unbound_microsoft`` asks them for ``tenants``."""
    auth = _auth_secrets()
    found = []
    for n in names:
        section = auth.get(n)
        url = str(section.get("server_metadata_url") or "") if isinstance(section, Mapping) else ""
        if (urlsplit(url).hostname or "").lower() in MICROSOFT_HOSTS:
            found.append(n)
    return found


AUTH_PACKAGES = ("authlib", "httpx")  # what st.login imports: the `auth` extra (pyproject.toml)


def missing_auth_packages(needed: tuple[str, ...] = AUTH_PACKAGES) -> list[str]:
    return [m for m in needed if importlib.util.find_spec(m) is None]


def reader_without_access(folder: Path) -> list[str]:
    """The reports of ``folder`` binding reader values although it has no ``access.yml``: refused, not listed."""
    return sorted(r.id for r in _every(folder).reports.values() if r.reader_values)


def rights_without_access(folder: Path) -> list[str]:
    """The reports of ``folder`` naming ``rights`` although it has no ``access.yml``: they show to every reader."""
    return sorted(r.id for r in _every(folder).reports.values() if r.rights)


def person() -> store.Person:
    """Who ``gate`` signed in, as the storage knows them; ``store.NOBODY`` without a sign-in."""
    return st.session_state.get(PERSON, store.NOBODY)


def profile() -> store.Profile:
    """The profile ``access.yml`` gives the signed-in person now, in the folder as ``recheck`` looks at it: a part of a page that reruns
    alone would go on with the one they had."""
    folder = reports_dir()
    try:
        rules = _part(_latest(str(folder)).rules) if folder is not None else None
    except access.AccessError:
        rules = None
    signed = claims() if rules else None
    if rules is None or signed is None or embedding.framed():
        return store.Profile.READER
    who = rules.reader(signed)
    return store.Profile.READER if _refusal(rules, who) else rules.profile_of(who)


def storage() -> store.Store | None:
    """What keeps each person's report settings (``yamlboard run --store``). None without it, without a sign-in, or for
    a sign-in no store could tell apart: the browser keeps them then, as before. None in a frame: the application's page
    decides what it opens on (docs/design/embedding.md, decision 8)."""
    who = person()
    if embedding.framed() or not who.known or not os.environ.get("YAMLBOARD_STORE", "").strip():
        return None
    from yamlboard import store_pg

    try:
        store.storable(who)
    except store.Refused:
        return None
    return store_pg.from_env()


def sends_dashboards() -> channels.People | None:
    """Who may be written to, a dashboard or an alert of theirs (``people`` in channels.yml); None: nobody."""
    folder = reports_dir()
    return _channels(str(folder)).sends_dashboards() if folder is not None and storage() is not None else None


@st.cache_resource(ttl=60)
def _channels(folder: str) -> channels.Channels:
    try:
        found = channels.load(Path(folder) / CHANNELS_FILE)
        found.sends_dashboards()
        return found
    except (OSError, ValueError):  # `yamlboard validate` says why
        return channels.Channels()


def posts_to() -> tuple[str, ...]:
    """The Slack and Teams channels a shared dashboard may be posted to (``dashboards`` in channels.yml)."""
    folder = reports_dir()
    return _channels(str(folder)).posts_to() if folder is not None and storage() is not None else ()


def asked_mailings(kept: store.Store) -> mailings.Mailings:
    from yamlboard.mailings_pg import PostgresMailings

    return PostgresMailings(kept)


def asked_alerts(kept: store.Store) -> reader_alerts.ReaderAlerts:
    from yamlboard.reader_alerts_pg import PostgresAlerts

    return PostgresAlerts(kept)


def _visit(signed: Mapping[str, Any], who: access.Reader) -> None:
    """Once a session: the storage keeps the date, to forget who no longer comes. On a board that writes to people, also
    what ``yamlboard send`` and ``alert`` find their rights by."""
    if st.session_state.get(VISITED) == person() or (kept := storage()) is None:
        return
    try:
        at = mailings.signed_in_at(signed)
        kept.visit(person(), at)
        if (sends_dashboards() is not None or posts_to()) and at is not None:
            asked_mailings(kept).signed_in(person(), who, at)
    except store.StoreError:
        return  # the next run tries again; the page says what is not kept
    st.session_state[VISITED] = person()


def _signed_out(rules: access.Access | None) -> None:
    """Nobody is signed in: with ``rules``, nothing is theirs to see until someone is."""
    if rules is not None or embedding.framed():  # first, and never absent in between: a thread would take the board for open
        st.session_state[RIGHTS] = access.REFUSED
    else:
        st.session_state.pop(RIGHTS, None)
    for key in (RIGHTS_OF, READER, PERSON):
        st.session_state.pop(key, None)


def _refusal(rules: access.Access, who: access.Reader) -> str | None:
    """Why ``who``, signed in, may not open the board; None: they may."""
    if embedding.framed() and ((held := embedding.identity()) is None or not rules.vouched(held.issuer, held.email)):
        return mark("the application may not say who you are any more")
    return rules.refusal(who)


def _let_in(rules: access.Access, who: access.Reader, signed: Mapping[str, Any]) -> None:
    """What ``access.yml`` gives this reader now, into the session. In a frame they are a plain reader, whatever their
    email holds elsewhere: a profile is not the application's to give."""
    frame = embedding.identity()
    by = (str(signed.get("iss") or ""), str(signed.get("sub") or ""))
    if st.session_state.get(ASKED_BY, by) != by:  # the same tab: what the one before ran is not theirs
        on_request.forget()
    st.session_state[ASKED_BY] = by
    st.session_state[RIGHTS] = rules.rights_of(who)
    st.session_state[RIGHTS_OF] = frame.key if frame else None
    st.session_state[READER] = rules.reader_values(who)
    st.session_state[PERSON] = store.Person(str(signed.get("iss") or ""), str(signed.get("sub") or ""), who.email, who.name,
                                            store.Profile.READER if embedding.framed() else rules.profile_of(who))


def _frame_gate(folder: Path | None) -> None:
    """``gate`` for a page inside another application: only its token lets a reader in. No reason is shown but in the
    log: this page may be in anybody's frame."""
    st.session_state[DRAWN_FOR] = _asked_about()
    why = ""
    try:
        rules = _access(str(folder)) if folder is not None else None
        why = "" if rules and rules.embed else "access.yml has no `embed`"
    except access.AccessError as e:
        rules, why = None, str(e)
    if not why and (missing := missing_auth_packages(embed_token.PACKAGES)):
        why = f"{', '.join(missing)} is not installed: pip install \"yamlboard[auth]\""
    if why:
        _signed_out(rules)
        embedding.log.error("embedding is off: %s", why)
        st.error(tr("This board does not open inside another application."), icon=":material/lock:")
        st.stop()
    signed = claims()
    if signed is None:
        _signed_out(rules)
        if embedding.closed():
            st.error(tr("The application did not prove who you are. Reload its page, or tell its team."), icon=":material/lock:")
        else:
            st.info(tr("This page opens inside its application, which says who you are."), icon=":material/lock:")
        st.stop()
    who = rules.reader(signed)
    if why := _refusal(rules, who):
        _signed_out(rules)
        audited("sign_in", "refused", reason=rules.refusal_code(who) or "account", **audit.reader(signed, who.email))
        st.warning(tr("This page does not open: {why}.", why=known(why)), icon=":material/block:")
        st.stop()
    _let_in(rules, who, signed)


DRAWN_FOR = "yb:drawn_for"  # in a frame, what `gate` was last asked about (``_asked_about``)


def _asked_about() -> tuple[tuple[str, str, str] | None, bool]:
    """The reader of a frame, let in or not, None for nobody; and whether the application is still asked for one."""
    who = embedding.identity()
    return who.key if who else None, embedding.closed()


def ask_application() -> None:
    """In a frame, ask the application around it for its reader's token, now and before each one's end. In a fragment:
    a renewal changes nothing on the page, which runs again only when its reader comes, leaves, or is given other rights."""
    whole = [True]  # this run is the page's, and `gate` comes next

    def given(token: object, rules: access.Access | None, folder: Path) -> None:
        if not embedding.hand(token, rules, folder):
            with contextlib.suppress(NotAudited):
                audited("sign_in", "refused", reason="no_identity", key=("token",))  # by nobody: a bad token names no one

    @st.fragment
    def ask() -> None:
        folder = reports_dir()
        now = _latest(str(folder)) if folder is not None else None
        try:
            rules = _part(now.rules) if now else None
        except access.AccessError:
            rules = None
        embedding.broker(sorted({o for h in rules.embed for o in h.origins}) if rules else [],
                         lambda token: given(token, rules, folder))
        if whole:
            whole.clear()
            return
        if _asked_about() != st.session_state.get(DRAWN_FOR) or (
                held_rights() is not access.REFUSED and not _as_drawn(now)):
            st.rerun(scope="app")

    ask()


def while_here(build: Callable[[], Any]) -> Callable[[], Any]:
    """``build``, a download's, for as long as the reader of this frame is there."""
    return embedding.while_here(build, get_script_run_ctx().session_state)


def not_here(what: str, report: str = "") -> NoReturn:
    """A page of a frame that names nothing this reader may see. One sentence for both cases: which reports exist is not
    everybody's to know. The audit trail has the ``report`` asked for, when there is one, never the address's own text."""
    if report:
        hidden = report in hidden_reports()
        with contextlib.suppress(NotAudited), _named():
            audited("read", "refused", report=report if hidden else None, reason="rights" if hidden else "unknown_report")
    st.info(tr("This dashboard does not open: there is none of this name, or your account may not see it.") if what == "dashboard" else
            tr("This report does not open: there is none of this name, or your account may not see it."), icon=":material/lock:")
    st.stop()


def gate(frame: bool = False) -> None:
    """``_gate``, then its record in the audit trail; one that cannot be written stops the page."""
    try:
        _gate(frame)
        _audit_gate(reports_dir())
    except NotAudited as e:
        st.error(str(e), icon=":material/lock:")
        st.stop()


def _gate(frame: bool) -> None:
    """Sign the reader in when the reports' folder holds ``access.yml``; stop the page for a reader it refuses.
    Without the file, nothing: every report shows, as before 1.3. A broken file or a provider missing from
    ``secrets.toml`` stops the board: it never falls back to showing every report. ``frame``: the page is the one for
    other applications (``embedding``), and a session of the one kind never opens the other's pages."""
    folder = reports_dir()
    st.session_state[GATED] = True
    if not embedding.is_kind(frame):
        st.session_state[RIGHTS] = access.REFUSED
        st.error(tr("This page does not open here. Reload it."), icon=":material/lock:")
        st.stop()
    if frame:
        _frame_gate(folder)
        return
    try:
        rules = _access(str(folder)) if folder is not None else None
    except access.AccessError as e:
        st.error(tr("The board's access rules do not load, so it shows nothing. {why}", why=e), icon=":material/lock:")
        st.session_state[RIGHTS] = access.REFUSED
        st.stop()
    if rules is None:
        _signed_out(None)
        if folder is not None and (named := reader_without_access(folder)):
            st.sidebar.warning(tr("{n} report(s) show each signed-in reader their own rows, but the folder has no "
                                  "`{access_file}`: nobody signs in, so they are not offered ({names}). See the README, § "
                                  "Row-level security.", n=len(named), access_file=access.ACCESS_FILE, names=', '.join(named)), icon=":material/lock:")
        if folder is not None and (named := rights_without_access(folder)):
            st.sidebar.warning(tr("{n} report(s) name `rights` but the folder has no `{access_file}`: every reader sees "
                                  "them ({names}). See {sign_in_docs}", n=len(named), access_file=access.ACCESS_FILE, names=', '.join(named), sign_in_docs=SIGN_IN_DOCS),
                               icon=":material/lock_open:")
        return
    _signed_out(rules)  # until the end of this function: whatever stops it leaves nothing open
    if not rules.providers:
        st.info(tr("This board opens inside its application, which says who you are."), icon=":material/lock:")
        st.stop()
    if missing := missing_auth_packages():
        st.error(tr("`access.yml` asks readers to sign in, but {names} is not installed: `pip install "
                    "\"yamlboard[auth]\"`.", names=', '.join(missing)), icon=":material/lock:")
        st.stop()
    if unbound := rules.unbound_microsoft(microsoft_providers(list(rules.providers))):
        st.error(tr("`access.yml` lists the Microsoft Entra ID provider(s) {names} without `tenants`: any "
                    "organisation's accounts would sign in, with the app roles their own admin gives them. "
                    "Add `tenants: [<your tenant id>]`. See {sign_in_docs}", names=', '.join(unbound), sign_in_docs=SIGN_IN_DOCS), icon=":material/lock:")
        st.stop()
    if missing := missing_providers(list(rules.providers)):
        st.error(tr("`access.yml` asks readers to sign in, but `.streamlit/secrets.toml` does not configure "
                    "`[auth]` (redirect_uri, cookie_secret) and `[auth.<name>]` for: {names}. See "
                    "{sign_in_docs}", names=', '.join(missing), sign_in_docs=SIGN_IN_DOCS), icon=":material/lock:")
        st.stop()
    signed = claims()
    if signed is None:
        _sign_in(rules)
        st.stop()
    who = rules.reader(signed)
    if why := _refusal(rules, who):
        audited("sign_in", "refused", reason=rules.refusal_code(who), **audit.reader(signed, who.email))
        st.warning(tr("Signed in as {name}, but {why}.", name=who.name or tr("an unknown account"), why=known(why)), icon=":material/block:")
        st.button(tr("Sign out"), on_click=_sign_out, icon=":material/logout:")
        st.stop()
    _let_in(rules, who, signed)
    _visit(signed, who)
    with st.sidebar:
        row = st.container(horizontal=True, vertical_alignment="center")
        row.caption(who.name)
        row.button(tr("Sign out"), on_click=_sign_out, icon=":material/logout:", type="tertiary", key="yb:sign_out")
        if storage() is not None:
            _own_data(row)


def _own_data(slot: DeltaGenerator) -> None:
    """*Your data*, in ``slot``: what the storage keeps of this person, and the button that deletes it."""
    with slot.popover(ui.icon("manage_accounts", tr("Your data")), type="tertiary", help=tr("Your data on this board")):
        st.markdown(tr("This board keeps your reports' settings, your dashboards, your name and email, and the date of your "
                    "last visit.") + (" " + tr("To send dashboards and alerts, also those you ask for, to whom, and the domain, "
                                                 "organisation, groups and roles of your last sign-in.") if sends_dashboards() is not None or posts_to() else ""))
        st.checkbox(tr("Also delete the dashboards I shared"), key="yb:forget_shared",
                    help=tr("Otherwise they stay for the others, without your name."))
        st.button(tr("Delete my data and sign out"), key="yb:forget", on_click=_forget)
        if why := st.session_state.pop("yb:forget_failed", None):
            st.error(why, icon=":material/error:")


def _forget() -> None:
    kept, who, shared_too = storage(), person(), bool(st.session_state.get("yb:forget_shared"))
    try:
        gone = [e for e in kept.dashboards(who) if e.mine and (shared_too or not e.shared)] if audit.active() else []
        changed(None, lambda: kept.forget(who, shared_too), also=gone)
    except store.StoreError as e:
        st.session_state["yb:forget_failed"] = tr("Not deleted: {why}", why=e)
        return
    _sign_out()  # a session that went on would be a visit again


def recheck(report: Report | None) -> None:
    """For a fragment, which reruns without ``gate``: rerun the whole page, so that ``gate`` decides, when it would no
    longer give this reader what the page was drawn with (their rights, their values), or when ``report``, as the page
    was given it, was changed or taken from them (None: a fragment on no report in particular). It looks at the folder as it is now (``_latest``), a minute old at most. Nothing on a page ``gate`` does not guard (the dev app)."""
    _look_again()  # drawn with the version of the data as it is now
    if not _unchanged(report):
        st.rerun(scope="app")


def _unchanged(report: Report | None) -> bool:
    if not st.session_state.get(GATED):
        return True
    folder = reports_dir()
    now = _latest(str(folder)) if folder is not None else None
    return held_rights() is not access.REFUSED and _as_drawn(now) and (report is None or _still_there(report, now))


def _still_there(report: Report, now: _Folder | None) -> bool:
    """Whether ``workspace`` would still give this reader the report, unchanged. Not by its texts in the reader's language, which
    the folder's own report does not have."""
    held = held_rights()
    found = now.reports.reports.get(report.id) if now and isinstance(now.reports, Workspace) else None
    return found is not None and found.own == report.own and (
        not report.reader_values if held is None else access.can_see(report.rights, held))


def _as_drawn(now: _Folder | None) -> bool:
    """Whether ``gate`` would give this reader what it gave them for the page on screen. ``now``: the folder; None: there is none."""
    if _moved_on():
        return False
    held, given = held_rights(), st.session_state.get(READER)
    try:
        rules = _part(now.rules) if now else None
    except access.AccessError:
        return False
    # Nobody was signed in: the page decides. Without `[auth]` in secrets.toml, which it checks first, `claims` raises.
    signed = claims() if rules and held is not None else None
    if rules is None or signed is None:
        return rules is None and held is None
    who = rules.reader(signed)
    return not _refusal(rules, who) and held == rules.rights_of(who) and given == rules.reader_values(who)


def formats_of_board() -> formats.Formats:
    """How the board writes a number and a day where no report says: ``board.yml``, else the language."""
    folder, mine = reports_dir(), i18n.formats()
    return formats.Formats(**mine | (_part(_shown(str(folder)).board).formats if folder else {}))


def zone() -> str | None:
    """The board's time zone (``board.yml``); None: UTC."""
    folder = reports_dir()
    return _part(_shown(str(folder)).board).zone if folder else None


def foot() -> None:
    """The theme's own text and help link, at the foot of the sidebar."""
    look = theme.current()
    if look.help or look.footer:
        with st.sidebar:
            st.divider()
            if look.help:
                st.link_button(kept_dashboards.as_text(look.help.text), look.help.link, icon=":material/help:", type="tertiary")
            if look.footer:
                st.caption(kept_dashboards.as_text(look.footer))


def title() -> str:
    """The board's title where Streamlit reads Markdown: as plain text, whatever it holds."""
    return kept_dashboards.as_text(theme.current().title)


def _sign_in(rules: access.Access) -> None:
    _, middle, _ = st.columns([1, 2, 1])
    with middle.container(border=True):
        st.subheader(tr("Sign in to {title}", title=title()), anchor=False)
        st.caption(tr("This board shows each reader the reports their account allows."))
        for name, label in rules.providers.items():
            st.button(tr("Sign in with {label}", label=label), key=f"yb:login:{name}", on_click=st.login, args=(name,),
                      icon=":material/login:", width="stretch")
        ui.speak()


def can_import() -> bool:
    """``yamlboard run`` named no folder: the board imports one. That board listens on this machine only, since an
    imported folder runs its SQL here; a board started on a folder, served to others, never offers it."""
    return os.environ.get("YAMLBOARD_IMPORT") == "1"


# The previous folder's choices: a report id, a dashboard label, a dashboard opened or made from it.
FOLDER_STATE = ("report", "dashboard", "dashboard_opened", "dashboard_json", "dash:draft", "dash:incoming")


def import_folder() -> None:
    """Import a folder of reports from the reader's disk: its YAML files, its ``datasources.yml``, its
    ``dashboards/`` and any data file in it are copied for this session, replacing the folder shown until then.
    Nothing when ``can_import`` says no."""
    if not can_import():
        return
    files = st.file_uploader(
        tr("Import a folder of reports"), accept_multiple_files="directory",
        key=f"yb:folder{st.session_state.get(IMPORTS, 0)}",
        help=tr("The reports' YAML files, with their datasources.yml and dashboards/, as in `yamlboard run FOLDER`. "
             "They are copied into a temporary folder of the machine running yamlboard, deleted when it stops: "
             "a dashboard saved there goes with it. A datasources.yml path is read from where yamlboard was started."))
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


MAX_CACHE_TTL = 86400
# Of the results kept under a version. One of 60 rows of a text, a time and a number is 3 kB as it is kept, one of 10,000 rows, the
# most of a chart, 309 kB (measured 2027-01-02, pandas on Python 3.13): this is some 200 of the largest.
RESULTS_MB = 64  # of memory, unless $YAMLBOARD_RESULTS_MB says another
CLICKED = "yb:refresh:clicked"  # in the session: when the button last did (ns)
LOOKED = "yb:versions"  # in the session: the versions of the data this run of the page has read, so that its charts agree
STANDS = "yb:now"  # in the session: what stands for now on this run of the page, by the versions (``stands_at``)
REFRESH = "yb:refresh"  # in the session: when auto-refresh or the refresh button last asked for new rows (ns); 0: never


def cache_ttl(default: int = CACHE_TTL, own: int | None = None) -> int:
    """``own``, the report's ``cache`` (else its datasource's); else ``$YAMLBOARD_CACHE_TTL`` (``--cache-ttl``), read
    on every run. 0: no cache. ``--cache-ttl 0`` turns every cache off, the reports' own too: a switch to debug."""
    raw = os.environ.get("YAMLBOARD_CACHE_TTL")
    board = default if raw in (None, "") else min(int(raw), MAX_CACHE_TTL)
    return board if own is None or board == 0 else min(own, MAX_CACHE_TTL)


def cache_key(default: int = CACHE_TTL, own: int | None = None) -> tuple[int, int] | None:
    """What keys a cached result besides its query: the TTL's current slot (a result is at most ``ttl`` seconds
    old) and the session's last refresh in that slot, else 0: what the others found in a later slot is newer than the
    refresh, and shared again. None: no cache. The reader's values are in the query's binds already: a result is never
    shared between readers with different values."""
    ttl = cache_ttl(default, own)
    if ttl <= 0:
        return None
    slot, refreshed = int(time.time() // ttl), int(st.session_state.get(REFRESH, 0))
    return slot, refreshed if refreshed > slot * ttl * 10**9 else 0


def refresh(every: float | None = None) -> None:
    """Run the queries of this session again. The time, not a count: a count is the same in two sessions, and the
    second to refresh would get what the first one's refresh found. ``every``, the seconds of an auto-refresh: the time
    is rounded down to it, so that the viewers of one report share what the first of them finds."""
    last, now = int(st.session_state.get(REFRESH, 0)), time.time_ns()
    if every:
        step = int(every * 10**9)
        at = max(now // step * step, last)  # not before what the button found
    else:
        at = max(now, last + 1)
        st.session_state[CLICKED] = at
        VERSIONS.called(again=False)
    st.session_state[REFRESH] = at
    refreshed_at(at)


def _now(place: q.Place, ttl: int, slot: tuple[int, int] | None) -> q.Place:
    """``place`` as this result asks for it: a joined report's rows are loaded once for the results of a slot, and
    again with each refresh, as the results themselves (``sources.engine_at``)."""
    if isinstance(place, str):
        return place
    number, refreshed = slot or (0, int(st.session_state.get(REFRESH, 0)))
    return replace(place, slot=(ttl if slot else 0, number, refreshed))


class _Readers:
    """The queries that run for readers, by datasource: what is read ahead of them lets them go first."""

    def __init__(self) -> None:
        self._changed, self._running = threading.Condition(), Counter[Any]()

    @contextlib.contextmanager
    def asking(self, place: q.Place) -> Iterator[None]:
        where = _databases(place)
        with self._changed:
            self._running.update(where)
            self._changed.notify_all()  # for ``joined``
        try:
            yield
        finally:
            with self._changed:
                self._running.subtract(where)
                self._changed.notify_all()

    def first(self, place: q.Place, most: float, joined: Callable[[], bool] = lambda: False) -> None:
        """Wait until none runs there, or until one of them is the one to read (``joined``), ``most`` seconds at most: a board that is always
        read must not stop the preparing."""
        where = _databases(place)
        with self._changed:
            self._changed.wait_for(lambda: not any(self._running[w] > 0 for w in where) or joined(), most)


def _databases(place: Where) -> frozenset[bytes]:
    """What tells each database read there from another."""
    return frozenset(address_of(url) for url in urls_of(place) if isinstance(url, str))


class _Turns:
    """One query read ahead at a time on a database, also when a report joins several: it takes them all at once, and holds none while it
    waits. Who asked first goes first. One that has to wait for another database is passed by those who need not, ``PASSED`` times; then they
    wait for it, unless a database it waits for has been held for ``PATIENT`` seconds: one that hangs must not stop another one's pages.
    But a report that has its turn and hangs on one of its databases holds the others until that one's time limit."""

    PASSED, PATIENT = 3, 10.0

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._taken: dict[bytes, float] = {}  # and since when
        self._waiting: list[_Turn] = []  # the first who asked first

    def _first(self, turn: _Turn) -> bool:
        """Whether it goes now."""
        if not self._taken.keys().isdisjoint(turn.where):
            return False
        now = time.monotonic()
        for before in self._waiting:
            if before is turn:
                return True
            if turn.where.isdisjoint(before.where):
                continue
            held = [now - since for where, since in self._taken.items() if where in before.where]
            if not held or (before.passed >= self.PASSED and max(held) < self.PATIENT):
                return False
        return True

    @contextlib.contextmanager
    def on(self, place: q.Place) -> Iterator[None]:
        turn = _Turn(_databases(place))
        with self._changed:
            self._waiting.append(turn)
            try:
                while not self._first(turn):
                    self._changed.wait(1)  # and not only when told: a database becomes one that hangs by the time alone
                for before in self._waiting[:self._waiting.index(turn)]:
                    before.passed += not turn.where.isdisjoint(before.where)
                self._taken |= dict.fromkeys(turn.where, time.monotonic())
            finally:
                self._waiting.remove(turn)
                self._changed.notify_all()
        try:
            yield
        finally:
            with self._changed:
                for where in turn.where:
                    del self._taken[where]
                self._changed.notify_all()


@dataclass(eq=False)
class _Turn:
    where: frozenset[bytes]
    passed: int = 0  # by who asked later


READERS, AHEAD = _Readers(), _Turns()
AFTER_READERS = 10.0  # seconds that one query read ahead waits for those of the readers


def _query(place: q.Place, sql: str, binds: dict[str, Any]) -> pd.DataFrame:
    with READERS.asking(place):
        return run(engine_at(place), q.Statement(sql, binds))


@functools.cache
def cached(fn: Callable[..., Any], ttl: int, max_entries: int = 256, show_spinner: bool | str = False) -> Any:
    """``fn`` under ``st.cache_data`` for ``ttl`` seconds. The TTL is read on every run (``cache_ttl``) and the
    decorator takes it once: so the decorator is applied here, per TTL, and old slots expire with it. Each TTL gets
    its own cache: Streamlit keys a cache on the function's name, and clears it when the same function comes back
    with another TTL, so two reports with different ``cache`` would empty each other's."""
    def per_ttl(*args: Any) -> Any:
        return fn(*args)

    per_ttl.__qualname__ = f"{fn.__qualname__}_ttl{ttl}"
    return st.cache_data(ttl=ttl, max_entries=max_entries, show_spinner=show_spinner)(per_ttl)


def _fetch(place: q.Place, sql: str, binds: dict[str, Any], slot: tuple[int, int]) -> pd.DataFrame:
    return _query(place, sql, binds)  # `slot` only keys the cache: not `_slot`, which st.cache_data would not hash


Where = q.Place | Mapping[str, str | ApiSource]  # where a report reads (``Workspace.url``), or one of its statements (``query.place``)
VERSIONS = versions.shared(look_failure)


KEPT = results.Results((megabytes(os.environ.get(RESULTS_VAR, "")) or RESULTS_MB) * 2**20)


@functools.cache
def _say_memory() -> None:
    """Once, when there is a log: ``yamlboard run`` refuses a wrong value, a board started another way takes the default."""
    if (text := os.environ.get(RESULTS_VAR, "").strip()) and megabytes(text) is None:
        log = logging.getLogger(logs.LOGGER)
        log.warning("%s: not a number of megabytes from 1: %d is used", RESULTS_VAR, RESULTS_MB)


def _versions(place: q.Place, ttl: int) -> dict[Any, versions.Known] | None:
    """The versions of the data that the results on ``place`` depend on, read before any of their queries; None: it has none, or one
    is not known, and its results are kept by time. ``ttl`` 0: no cache, so nobody looks."""
    return _looked(place, st.session_state.setdefault(LOOKED, {}), (0, LIMIT)) if ttl and watched_by(place) else None


def _looked(place: Where, read: dict[Any, versions.Known | None], waits: tuple[float, ...]) -> dict[Any, versions.Known] | None:
    """``read``: what was found already, which stays. ``waits``: the seconds for a look, each time they are asked for."""
    watched, out = [(_version_key(url, v), url, v) for url, v in watched_by(place)], {}
    for wait in waits:  # all are asked for, then waited for
        for key, url, (name, sql, every) in watched:
            if key not in read:
                found = VERSIONS.now(key[0], name, sql, functools.partial(look, url, sql), every, wait)
                if found or wait == waits[-1]:
                    read.setdefault(key, found)  # the charts are in threads: the first one's for all
    for key, _, _ in watched:
        if (known := read[key]) is None:
            return None
        out[key] = known
    return out


def _version_key(url: str, v: VersionQuery) -> tuple[bytes, str]:
    return address_of(url), v.sql


def _zone(place: Where) -> str | None:
    """The board's, which comes with the versions."""
    return next((zone for url in urls_of(place) if (zone := getattr(url, "zone", None))), None)


def _look_again() -> None:
    """A run of the page starts: what the one before read of the versions is of then."""
    st.session_state.pop(LOOKED, None)
    st.session_state.pop(STANDS, None)


def stands_at(place: Where, own: int | None) -> datetime | None:
    """What stands for now in the periods of a report on ``place``, whose ``cache`` is ``own``, the same for all of a page run: their
    statement would else change every minute, and nothing read ahead would be found. None: no version is known, or something read there has none: now is now."""
    if not all_watched(place) or not (known := _versions(place, cache_ttl(own=own))):
        return None
    read, key = st.session_state.setdefault(STANDS, {}), tuple(known)
    if key not in read:
        read.setdefault(key, _stands(place, known))
    return read[key]


def _stands(place: Where, known: Mapping[Any, versions.Known]) -> datetime | None:
    at = VERSIONS.stands_at(known.values())
    return at and max(at, times.day_start(times.today(_zone(place)), _zone(place)))  # never of the day before


def _where(place: q.Place) -> Any:
    """``place`` in the name of a result."""
    return place if isinstance(place, str) else named(place)


def _numbers_by_source(place: q.Place, numbers: Mapping[Any, int]) -> list[list[int]]:
    """The versions that a result was made under, by what it reads."""
    return [[numbers[_version_key(url, v)] for v in url.watched] for url in urls_of(place)]


def _result_key(by_time: Callable[..., Any], place: q.Place, *args: Any) -> str | None:
    """What names a result in ``KEPT``, whoever asks for it: a reader, or the board ahead of them."""
    return results.key(by_time.__name__, _where(place), *args, *_day(place))


def _day(place: q.Place) -> tuple[Any, ...]:
    """Today, for the page and for a database in UTC: SQL can read either."""
    return times.today(_zone(place)), time.gmtime()[:3]


def _under(place: q.Place, numbers: Mapping[Any, int], seconds: int, after: int, from_ready: bool = False) -> q.Place:
    """``place`` as a result under these versions asks for it: a joined report's rows are loaded under them as well."""
    return place if isinstance(place, str) else replace(place, under=q.Under(tuple(numbers.items()), seconds, after, from_ready, _day(place)))


def _age(made: Any) -> float:
    """How old the rows are that a result was made from: a joined report's are loaded once for many."""
    return _since(made, "read_at")


def _ready(made: Any) -> float:
    """The same, from when they were all there: for a report on request, whose time begins then. The load can be another statement's, as the
    columns'."""
    return _since(made, "ready_at")


def _since(made: Any, when: str) -> float:
    return max(0.0, time.time() - made.attrs.get(when, time.time())) if isinstance(made, pd.DataFrame) else 0.0


def _reused(fn: Callable[..., T], by_time: Callable[..., T], place: q.Place, own: int | None, *args: Any) -> T:
    """``fn(place, *args)``, kept for the report's ``cache`` (``own``): under the versions of the data when they are known, else by time,
    with ``by_time``, the same with the slot that keys it."""
    known, short = _versions(place, cache_ttl(own=own)), own if own is None else min(own, cache_ttl())
    if known:
        check_wanted("a query")
        numbers, after = {v: k.number for v, k in known.items()}, int(st.session_state.get(CLICKED, 0))
        seconds = cache_ttl(own=own if all_watched(place) else short)  # what has no version goes by time, and the whole with it
        key, at = _result_key(by_time, place, *args), _under(place, numbers, seconds, after)
        if key is None:
            with running.asking(None):
                made = fn(at, *args)
        else:  # it asks by itself
            made = KEPT.get(key, numbers, seconds, after, lambda: fn(at, *args), getattr(place, "timeout", None),
                            **({} if isinstance(place, str) else {"age": _age}))
        _check_let_in()  # it can have waited for the query of another reader
        if isinstance(made, pd.DataFrame) and all_watched(place):
            made.attrs["versions"] = _numbers_by_source(place, numbers)
        return made
    if watched_by(place) or getattr(place, "brief", False):
        own = short  # a longer one was written for the version's sake
    slot = cache_key(own=own)
    place = _now(place, cache_ttl(own=own), slot)
    with running.asking(None if slot is None else (by_time.__name__, place, args, slot)):
        return fn(place, *args) if slot is None else cached(by_time, cache_ttl(own=own))(place, *args, slot)


def _on_request(fn: Callable[..., T], by_time: Callable[..., T], place: q.Place, own: int | None, ask: on_request.Ask, *args: Any) -> T:
    """``_reused`` for a report that runs on request, all in ``KEPT``, which can be asked without running. A version is in the name of its result:
    new data does not take away what a reader has on screen. A refresh of another page does not count here. ``NotRun`` when nothing is there and
    ``ask`` does not run it, or when this request had it already: a slow query is sent twice for no one who did not press *Run* twice."""
    known = _versions(place, cache_ttl(own=own))
    whole = bool(known) and all_watched(place)
    if own is not None and not whole and (watched_by(place) or getattr(place, "brief", False)):
        own = min(own, cache_ttl())  # as in ``_reused``
    ttl, found, numbers = cache_ttl(own=own), ask.found, {v: k.number for v, k in (known or {}).items()}
    seconds = ttl or CACHE_TTL  # with no cache, the time that this request alone keeps what it ran
    name = results.key(by_time.__name__, _where(place), *args)
    asked = name or repr((by_time.__name__, args))
    key = _result_key(by_time, place, *args, sorted(numbers.values()) if known else None, None if ttl else ask.request) if name else None
    if key:
        for kept in dict.fromkeys((found.get(asked, key), key)):
            if (made := KEPT.held(kept, seconds)) is not None:
                found[asked] = kept
                return made
    if ask.only or asked in found:
        raise on_request.NotRun(asked in found, bool(found.get(asked)))

    def make() -> T:
        made = fn(_under(place, numbers, ttl, 0, True) if ttl else _now(place, 0, None), *args)
        if whole and isinstance(made, pd.DataFrame):
            made.attrs["versions"] = _numbers_by_source(place, numbers)
        return made

    check_wanted("a query")
    try:
        if key:
            made = KEPT.get(key, {}, seconds, 0, make, getattr(place, "timeout", None), from_end=True,
                            **({} if isinstance(place, str) else {"age": _ready}))
        else:
            with running.asking(None):
                made = make()
    except Cancelled:  # it was not had
        raise
    except Exception:
        found[asked] = ""
        raise
    found[asked] = key or asked  # never found under this one
    if (not key or KEPT.lost(key, {}, seconds) == results.ROOM) and isinstance(made, pd.DataFrame):
        made.attrs[on_request.TOO_LARGE] = True
        _too_large(logs.current().get("report", ""))
    _check_let_in()  # as in ``_reused``
    return made


@functools.lru_cache(maxsize=10_000)
def _too_large(report: str) -> None:
    """Once a report."""
    log = logging.getLogger(logs.LOGGER)
    log.warning("report %s: a result is too large to keep, so its reader has it until the next click: see %s", report, RESULTS_VAR)


def newer(df: pd.DataFrame) -> bool:
    """Whether the board knows of newer data than this result's."""
    return any(s is not None and s.newer for of_one in df.attrs.get("versions") or () for s in map(VERSIONS.standing, of_one))


def as_of(df: pd.DataFrame, zone: str | None = None) -> str:
    """When the result was read, and what is known of its data since: by its own versions, as they are when this is asked."""
    read, numbers = df.attrs.get("read_at"), df.attrs.get("versions")
    each = [[VERSIONS.standing(n) for n in of_one] for of_one in numbers or ()]  # by what it reads
    found = [s for of_one in each for s in of_one]
    if not found or None in found:
        return times.as_of(read, zone)
    ages = [next((s.data_at for s in reversed(of_one) if s.data_at), None) for of_one in each]  # the report's own first
    return times.checked(read, None if None in ages else times.oldest(ages, zone), None if any(s.newer for s in found) else min(s.at for s in found), zone)


STAYS = 2.0  # seconds a statement goes on after its page is rerun, a choice: the new run may ask for the same rows, and then waits for them too


@functools.cache
def _unreadable() -> None:
    """Once."""
    log = logging.getLogger(logs.LOGGER)
    log.warning("this version of Streamlit (%s) does not say when a page is left: its queries go on to their end", st.__version__)


def _left(ctx: Any, replaced: bool) -> float | None:
    """For ``running.watched``: the seconds after which nobody waits for what this run of a page asks; None: its reader does. Streamlit asks a
    run to stop when the page is rerun, and when the tab is closed. ``replaced``: as soon as the same fragment is to run again, which waits
    for this run to end."""
    requests = ctx.script_requests
    if not (hasattr(requests, "_state") and hasattr(requests, "_rerun_data")):
        _unreadable()
        return None
    state = requests._state.name
    if state == "STOP":
        return STAYS
    if replaced and state == "RERUN" and set(ctx.fragment_ids_this_run or ()) & set(requests._rerun_data.fragment_id_queue):
        return 0
    return None


_WAITS = itertools.count()


def cancel(place: str) -> None:
    """*Cancel*: what this session waits for in ``place`` (``on_request.Ask.place``) is waited for no more."""
    here = (get_script_run_ctx().session_id, place)
    running.cancel_all(lambda name: isinstance(name, tuple) and name[:2] == here)


@contextlib.contextmanager
def waited(replaced: bool = False, place: str = "") -> Iterator[None]:
    """What is asked of a database in the block is for this run of the page, and is stopped once nobody waits for it. The run then ends there:
    its reader has another one, or none. ``place``: what ``cancel`` names."""
    ctx = get_script_run_ctx(suppress_warning=True)
    if ctx is None or ctx.script_requests is None:
        yield
        return
    try:
        with running.watched((ctx.session_id, place, next(_WAITS)), lambda: _left(ctx, replaced)):
            yield
    except Cancelled:
        if _ASKER.get() is None and _left(ctx, replaced) is not None:  # not in a dashboard's thread: its page has ended
            raise StopException from None  # not `st.stop`, which would forget the run that is asked for
        raise


def _why(e: BaseException) -> str:
    """The audit trail's reason for a query that gave nothing."""
    return "cancelled" if isinstance(e, Cancelled) else "database"


def fetch(place: q.Place, sql: str, binds: dict[str, Any], ttl: int | None = None, ask: on_request.Ask | None = None) -> pd.DataFrame:
    """The result on ``place`` (``query.place``), its run logged with the signed-in reader; a result the cache serves
    is logged too. ``ttl``: the report's ``cache``, None to use the board's. Every result a reader sees comes through
    here, dashboards included: the audit trail records it before it is returned. ``ask``: of a report that runs on request."""
    with waited(place=ask.place if ask else ""), logged_reader(), logs.watch_runs() as fresh:
        try:
            df = _on_request(_query, _fetch, place, ttl, ask, sql, binds) if ask else _reused(_query, _fetch, place, ttl, sql, binds)
        except DB_ERRORS as e:
            audited("read", "failed", reason=_why(e), run_id=getattr(e, "run_id", None))
            raise
        run_id = df.attrs.get("run_id")
        from_cache = logs.served(run_id, fresh)
        audited("read", rows=len(df), cached=run_id not in fresh, run_id=run_id)
        if from_cache:  # after the record: what it refuses was not served
            metrics.hit()
    return df


SEARCH_SECONDS = 5  # the most a search of a list may take, unless its datasource's `timeout` is shorter: a choice, past which nobody waits


def _searched(place: q.Place, sql: str, binds: dict[str, Any], slot: tuple[int, int]) -> pd.DataFrame:
    """Of its own name, so a cache of its own by time: searches do not push the reports' results out. Under a version, they share the
    memory of ``KEPT`` with them: 2 KB a search of 21 choices, and 30 pages read ahead went after some 32,000 others (2027-01-02)."""
    return _search(place, sql, binds)


def _search(place: q.Place, sql: str, binds: dict[str, Any]) -> pd.DataFrame:
    if isinstance(place, q.Joined):
        engine_at(place)  # its sources are loaded for the page as well: not in a search's time
        with at_most(SEARCH_SECONDS):
            return _query(place, sql, binds)
    return _query(place, sql, binds)  # its URL has the limit


def search(place: q.Place, sql: str, binds: dict[str, Any], about: str, ttl: int | None = None, datasource: str | None = None) -> pd.DataFrame:
    """``fetch`` for a list searched as the reader types (``choice_box``), ``about`` the field it is for, on a ``datasource`` of its own or
    the report's. The run log says so, with
    the length of what is typed and no view: it is no reading. The audit trail has one line a tab for each list, not one a pause."""
    if isinstance(place, str):
        place = LimitedUrl.within(place, SEARCH_SECONDS)
    with waited(replaced=True), logged_reader(), logs.context(searched=about), metrics.source(datasource) if datasource else contextlib.nullcontext(), logs.watch_runs() as fresh:
        try:
            df = _reused(_search, _searched, place, ttl, sql, binds)
        except Cancelled:  # by what was typed since
            raise
        except DB_ERRORS as e:
            audited("read", "failed", reason=_why(e), run_id=getattr(e, "run_id", None))
            raise
        logs.served(df.attrs.get("run_id"), fresh)
        audited("read", key=("search", about))
    return df


def listed(report: Report, datasource: str) -> str | None:
    """Where a list of ``report`` on this ``datasource``, not its own, is read."""
    return workspace().list_url(report, datasource)


def _columns(place: q.Place, definition: str, params: dict[str, Any]) -> dict[str, str]:
    with READERS.asking(place):
        return columns_for(engine_at(place), Report.model_validate_json(definition), params)


def _resolved_columns(place: q.Place, definition: str, params: dict[str, Any],
                      slot: tuple[int, int]) -> dict[str, str]:
    return _columns(place, definition, params)


def resolved_columns(place: q.Place, definition: str, params: dict[str, Any], ask: on_request.Ask | None = None) -> dict[str, str]:
    """``definition``, the report as JSON, keys the cache on the report as it is now: the YAML reloads every
    minute, and the dev app's changes with each edit. Its ``cache`` sets how long."""
    own = Report.model_validate_json(definition).cache
    with waited(place=ask.place if ask else ""), logged_reader():
        try:
            if ask:  # once known, they stay as long as the request: gone before the figures, they would take these away
                if (name := repr((definition, params))) not in ask.columns:
                    found = dict(ask.found)
                    try:
                        ask.columns[name] = _on_request(_columns, _resolved_columns, place, own, replace(ask, found=found), definition, params)
                    except Exception:
                        ask.found.update(found)  # that it failed; else the figures alone say what the request has
                        raise
                return dict(ask.columns[name])
            return _reused(_columns, _resolved_columns, place, own, definition, params)
        except DB_ERRORS as e:  # before any ``fetch``: a table that is gone, a database that is down
            audited("read", "failed", reason=_why(e), run_id=getattr(e, "run_id", None))
            raise


class _Ahead:
    """What ``prepare`` reads with, under the versions ``known``: for no reader and in no session. The results are kept where
    ``_reused`` finds them. They are in the run log, as prepared; the audit trail has them when a reader gets them."""

    errors = ()  # a page shows a KPI card without the period before when that one fails; here it is not ready

    def __init__(self, known: Mapping[Any, versions.Known], own: int | None) -> None:
        self._numbers, self._own = {v: k.number for v, k in known.items()}, own
        self._keys: list[str | None] = []

    def _keep(self, by_time: Callable[..., T], place: q.Place, make: Callable[[q.Place], T], *args: Any) -> T:
        seconds = cache_ttl(own=self._own)
        at = _under(place, self._numbers, seconds, 0)
        self._keys.append(key := _result_key(by_time, place, *args))
        with AHEAD.on(place):
            if key is None:
                READERS.first(place, AFTER_READERS)
                return make(at)
            # Not when a reader's query is this very one: it is waited for with them, and goes on though they leave.
            READERS.first(place, AFTER_READERS, lambda: KEPT.being_made(key, self._numbers))
            return KEPT.get(key, self._numbers, seconds, 0, lambda: make(at), getattr(place, "timeout", None),
                            **({} if isinstance(place, str) else {"age": _age}))

    def lost(self) -> str:
        """Why a page would not find now all that was read: ``Results.lost``."""
        why = [results.OLD if key is None else KEPT.lost(key, self._numbers, cache_ttl(own=self._own)) for key in self._keys]
        return results.ROOM if results.ROOM in why else next(filter(None, why), "")

    def dialect(self, place: q.Place) -> Dialect:
        return dialect_at(place)

    def fetch(self, place: q.Place, sql: str, binds: dict[str, Any]) -> pd.DataFrame:
        return self._keep(_fetch, place, lambda at: run(engine_at(at), q.Statement(sql, binds)), sql, binds)

    def search(self, place: q.Place, sql: str, binds: dict[str, Any], about: str) -> pd.DataFrame:
        with logs.context(searched=about):
            return self._keep(_searched, place, lambda at: run(engine_at(at), q.Statement(sql, binds)), sql, binds)

    def columns(self, place: q.Place, definition: str, params: dict[str, Any]) -> dict[str, str]:
        return self._keep(_resolved_columns, place, lambda at: columns_for(engine_at(at), Report.model_validate_json(definition), params),
                          definition, params)


def versions_now(place: Where, wait: float = 0) -> dict[Any, versions.Known] | None:
    """The versions that ``place`` depends on as they are now, for no page. None: one is not known."""
    return _looked(place, {}, (0, wait) if wait else (0,))


def read_ahead(one: prepare.Opening, place: Where, known: Mapping[Any, versions.Known]) -> Callable[[], str]:
    """Read what a page asks when it opens, and keep it under the versions ``known``, read before. What tells later why it is not all
    there any more (``_Ahead.lost``)."""
    about = {"view": "Dashboard", "dashboard": one.dashboard.label} if one.dashboard else {"view": settings.opens_on(one.report)}
    with logs.context(report=one.report.id, **about, prepared="yes"), times.holding(_stands(place, known)):
        prepare.read(one, place, ahead := _Ahead(known, one.report.cache))
    return ahead.lost


class _Prepared:
    """What ``prepare.Rounds`` needs of this board."""

    def where(self, url: Where) -> Any:
        return _databases(url)

    def look(self, url: Where, wait: bool) -> prepare.Now | None:
        """``wait``: a few seconds for a first look. Each is a use of the version: it is looked at though nobody reads."""
        known = versions_now(url, LIMIT if wait else 0)
        return known and prepare.Now(tuple(k.number for k in known.values()), known, (times.today(_zone(url)), time.gmtime()[:3]))

    def read(self, one: prepare.Opening, url: Where, known: Any) -> Callable[[], str]:
        with i18n.spoken(i18n.ENGLISH):  # no browser says another
            return read_ahead(one, url, known)


def pages_to_prepare(before: Any) -> tuple[Any, list[tuple[prepare.Opening, Where]]] | None:
    """The list of ``board.yml`` with where each page reads, and what it was read from; None: that is ``before``. Read apart from the
    sessions' (``_latest``), for no reader."""
    copy = deployed.follower().current() if deployed.on() else None  # held by the caller as long as its list is in use
    folder, datasources = copy.folder if copy else Path(os.environ["YAMLBOARD_REPORTS"]), os.environ.get("YAMLBOARD_DATASOURCES")
    if (now := copy or prepare.files(folder, datasources)) == before:
        return None
    asked = region.load(folder).prepare
    if not (asked.dashboards or asked.reports):
        return now, []
    ws = Workspace.open(folder, datasources)
    pages, wrong = prepare.openings(asked, ws.reports, dashboards.load_dir(folder / "dashboards")[0])
    for problem in wrong:  # a report that does not load is none: `validate` says why
        logging.getLogger(logs.LOGGER).warning("%s", problem)
    return now, [(one, url) for one in pages if prepare.why_not(one.report, url := ws.url(one.report), one) is None]


PREPARING: prepare.Rounds | None = None
_STARTING = threading.Lock()


def start_preparing() -> None:
    """Prepare the pages of ``board.yml`` from now on, in threads of their own; once."""
    global PREPARING
    _say_memory()
    with _STARTING:
        if PREPARING is None:
            PREPARING = prepare.Rounds(_Prepared())
            VERSIONS.moved = PREPARING.wake
            threading.Thread(target=_follow_pages, args=(PREPARING,), name="yamlboard-pages", daemon=True).start()


def _follow_pages(rounds: prepare.Rounds, stop: threading.Event | None = None) -> None:
    seen, said, stop, log = None, "", stop or threading.Event(), logging.getLogger(logs.LOGGER)
    while not stop.is_set():
        try:
            if found := pages_to_prepare(seen):
                seen, pages = found
                rounds.show(pages)
            said = ""
        except deployed.Closed:  # the board shows nothing either
            pass
        except Exception as e:  # noqa: BLE001 — a folder that does not load now may do later; its pages say why
            if (why := type(e).__name__) != said:
                log.warning("prepare: the reports folder does not load: %s", why)
            said = why
        stop.wait(prepare.TICK)


def auto_refresh(key: str, every: float | None) -> None:
    """Rerun the whole page every ``every`` seconds, its queries anew. A fragment's timer reruns only the fragment:
    on a timer run (not one the page started, which sets ``key`` first) it asks for new rows (``refresh``) and
    reruns the page."""
    if not every:
        return
    st.session_state[key] = True

    @st.fragment(run_every=every)
    def tick() -> None:
        if st.session_state.pop(key, False):
            return
        refresh(every)
        st.rerun(scope="app")

    tick()


def db_error(e: Exception) -> None:
    """The driver's message and the run in the log, not a traceback quoting the SQL to the report's readers."""
    run_id = getattr(e, "run_id", None)
    st.error(tr("The database could not run this report: {why}", why=without_links(reader_text(e)))
             + ("\n\n" + tr("Run `{run}` in the log.", run=run_id) if run_id else ""), icon=":material/error:")


SOURCE = Source(fetch, resolved_columns, dialect_at, DB_ERRORS, db_error, refresh, auto_refresh,
                reader=reader_values, recheck=recheck, refused=refused_request, recorded=_recorded, whole=whole,
                html=html_report.write, as_of=as_of, stands_at=stands_at, search=search, listed=listed,
                too_long=lambda e: isinstance(e, TimeLimit), kept=on_request.Kept(newer, cancel), within=LimitedUrl.within)


def shown_errors() -> AbstractContextManager[None]:
    """A refused request or a failed query, shown in place of the result."""
    return SOURCE.shown_errors()
