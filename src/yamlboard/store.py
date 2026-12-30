"""What the board keeps for each person: their report states, their dashboards, their worklist (docs/design/storage.md).

``Store`` is the interface the pages use, whatever the mode: ``NoStore`` (yamlboard lite) keeps nothing,
``SessionStore`` (the board without ``--store``) keeps a worklist while the session lasts, ``store_pg.PostgresStore``
keeps everything. A page asks what a store can do (``keeps_reports``, ``keeps_dashboards``, ``has_worklist``), never
which one it is.

Who may do what is decided here (``may``), and every store asks it again in each write: a hidden button is no control.
Nothing stored gives a right: a document is checked against the reports its reader may see each time it opens
(``settings.restore``, ``dashboards.plan``).

Pure: no Streamlit, no SQLAlchemy.
"""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, NoReturn, Protocol

from yamlboard import times
from yamlboard.i18n import known, mark, number, tr


class Profile(str, Enum):
    READER = "reader"
    EDITOR = "editor"
    ADMIN = "admin"


# --- choices the owner may still change (docs/design/storage.md, "For the owner to decide") --------------------
BUILDERS = frozenset(Profile)  # who may build personal dashboards and use the worklist
SHARERS = frozenset({Profile.EDITOR, Profile.ADMIN})  # who may share their dashboards with everyone on the board
KEEP_DAYS = 365  # a person who has not opened the board for as long is forgotten
# The fourth, "shared means with everyone who may open the board", is the one boolean `Entry.shared`.

# They stop a runaway, not a use: the states of the example reports' opening views take 331 to 459 bytes (2026-12-29).
MAX_DOCUMENT = 256 * 1024  # bytes of UTF-8, for a state, a dashboard or a worklist item
MAX_DASHBOARDS = 200  # a person
MAX_ITEMS = 100  # a person's worklist
MAX_STATES = 1000  # report states a person: past it, the one changed longest ago makes room for the new one
MAX_NAME = 200  # characters
MAX_ID = 300  # characters, for a report's id and a sign-in's issuer and subject: PostgreSQL indexes 2,704 bytes a row


class StoreError(Exception):
    """Its message is for the reader: no address, no secret, no SQL."""


class StoreDown(StoreError):
    """The store does not answer, or not in time. What was asked is not done, or not known to be done."""


class Busy(StoreDown):
    """This one took too long, or crossed another: it is not done, and the store still answers everyone else."""


class Conflict(StoreError):
    """The dashboard was saved by someone else, or in another tab, since the version this save started from."""


class Missing(StoreError):
    """No such dashboard for this person: deleted, never there, or somebody's own (which it never says)."""


class Refused(StoreError):
    """This person may not do it, or the document cannot be kept."""


@dataclass(frozen=True)
class Person:
    """Who is signed in: the ID token's issuer and subject, never the email, which can pass to someone else.
    ``email``: the one ``access.reader`` trusts, to show who shared a dashboard."""

    issuer: str
    subject: str
    email: str | None = None
    name: str = ""
    profile: Profile = Profile.READER

    @property
    def known(self) -> bool:
        return bool(self.issuer and self.subject)

    @property
    def shown(self) -> str:
        """What others read as the owner, never empty. The name is one its bearer may have chosen: only without an
        email."""
        return label(self.email, "") or label(self.name, "Someone")


NOBODY = Person("", "")  # nobody signed in: nothing is kept for them but in the session


@dataclass(frozen=True)
class Entry:
    """A dashboard in a list. ``owner``: as ``Person.shown``, empty when its owner was forgotten."""

    id: str
    name: str
    mine: bool
    owner: str
    shared: bool
    version: int  # one more after each save, and each time it is shared or no longer is
    reports: tuple[str, ...]  # the ids its cells name: a list hides a dashboard with none its reader may see
    updated_at: datetime  # naive UTC, as everywhere (times.py)
    updated_by: str = ""  # as ``owner``: an admin may have changed it


@dataclass(frozen=True)
class Stored:
    entry: Entry
    doc: str  # the dashboard as its JSON file would hold it, for ``dashboards.load(doc, base=None)``


@dataclass(frozen=True)
class Item:
    """A chart sent to the worklist: a dashboard's cell (``{"report": ..., "title": ..., "view": {...}}``)."""

    id: str
    report: str
    title: str
    cell: str  # JSON
    added_at: datetime


@dataclass(frozen=True)
class Preferences:
    last_report: str | None = None
    advanced: bool | None = None


class Store(Protocol):
    """Every method may raise ``StoreDown``; the writes, ``Refused`` too, and so does a read about a person or a
    report whose id no store could hold. A read of what is not kept gives nothing, and nor does any read for
    ``NOBODY``: without a sign-in, not even the shared dashboards open."""

    keeps_reports: bool  # False: the browser keeps the report states, or nobody
    keeps_dashboards: bool  # False: dashboards are files; no *Save* on the board, no *Share*
    has_worklist: bool

    def visit(self, who: Person, signed_in: datetime | None = None) -> None:
        """``who`` opened the board, once a session: their email and name are refreshed, the date kept. Not from a sign-in
        (``signed_in``, naive UTC) older than the last one known: another browser would bring an old address back."""

    def preferences(self, who: Person) -> Preferences: ...

    def keep_preferences(self, who: Person, preferences: Preferences) -> None: ...

    def report_state(self, who: Person, report: str) -> str | None:
        """A saved view file's content for this one report (``settings.dumps(settings.export(...))``); None: none."""

    def keep_report_state(self, who: Person, report: str, state: str | None) -> None:
        """In place of the one kept; None forgets it. Past ``MAX_STATES``, the one changed longest ago goes."""

    def dashboards(self, who: Person) -> list[Entry]:
        """Theirs and the shared ones, by name."""

    def dashboard(self, who: Person, id: str) -> Stored:
        """``Missing`` when it is neither theirs nor shared."""

    def save_dashboard(self, who: Person, doc: str, id: str | None = None, seen: int | None = None,
                       placed: Sequence[str] = ()) -> Stored:
        """``doc`` as a new personal dashboard, or as ``id``'s next version: ``seen`` is the version it was opened
        at, ``Conflict`` when that is no longer the current one. Its name is the document's. The ``placed`` items
        leave the worklist with the save, or stay with a failed one."""

    def share(self, who: Person, id: str, shared: bool, seen: int) -> Stored:
        """Show it to everyone who may open the board, or to its owner only. ``Conflict`` as for a save: nobody
        shares a version they have not seen."""

    def delete_dashboard(self, who: Person, id: str, seen: int) -> None: ...

    def worklist(self, who: Person) -> list[Item]:
        """The oldest first."""

    def add_item(self, who: Person, cell: str) -> Item: ...

    def remove_item(self, who: Person, id: str) -> None:
        """Nothing when it is not there."""

    def forget(self, who: Person, shared_too: bool = False) -> None:
        """Delete everything kept for ``who``. Their shared dashboards stay, without an owner, unless ``shared_too``.
        A session still open keeps its own copy: the page must stop writing it."""


# --- the rules every store applies -----------------------------------------------------------------------------

class Action(str, Enum):
    BUILD = "build"  # a new personal dashboard, the worklist
    CHANGE = "change"
    SHARE = "share"
    UNSHARE = "unshare"
    DELETE = "delete"


def may(who: Person, action: Action, entry: Entry | None = None) -> bool:
    """Whether ``who`` may do ``action``, on ``entry`` where it is about one they can open (theirs, or shared).

    To change a shared dashboard is to publish it: its owner needs what sharing needs, so an editor made a reader can
    only take theirs back. Another person's: an admin, and only while it is shared.
    """
    if action is Action.BUILD:
        return who.profile in BUILDERS
    if entry is None:
        return False
    admin = who.profile is Profile.ADMIN and entry.shared
    if action is Action.CHANGE:
        return who.profile in (SHARERS if entry.shared else BUILDERS) if entry.mine else admin
    if action is Action.SHARE:
        return who.profile in SHARERS if entry.mine else admin
    if action is Action.UNSHARE and not entry.owner and not entry.mine:
        return False  # nobody could open it any more: an admin deletes it
    return entry.mine or admin


_REFUSED = {Action.BUILD: mark("Your profile ({profile}) does not let you build dashboards."),
            Action.CHANGE: mark("Your profile ({profile}) does not let you change this dashboard."),
            Action.SHARE: mark("Your profile ({profile}) does not let you share dashboards."),
            Action.UNSHARE: mark("Your profile ({profile}) does not let you stop sharing this dashboard."),
            Action.DELETE: mark("Your profile ({profile}) does not let you delete this dashboard.")}


def check(who: Person, action: Action, entry: Entry | None = None) -> None:
    if not may(who, action, entry):
        raise Refused(known(_REFUSED[action]).replace("{profile}", who.profile.value))


def identified(who: Person) -> None:
    """``Refused`` for ``NOBODY``, whom a store cannot tell from anyone else."""
    if not who.known:
        raise Refused(tr("Nothing is kept for someone who is not signed in."))
    storable(who)


def storable(who: Person) -> None:
    """``Refused`` when a store cannot hold ``who``'s identity."""
    if not (_plain(who.issuer) and _plain(who.subject)):
        raise Refused(tr("Nothing can be kept for this sign-in: its id is too long, or has characters that cannot be kept."))


def _plain(id: str) -> bool:
    """Whether ``id`` can be a key: no control character, no half of a surrogate pair, not too long to index."""
    return id.isprintable() and len(id) <= MAX_ID


def _not_json(constant: str) -> NoReturn:
    raise ValueError(f"{constant} is not JSON")  # Python reads NaN and Infinity, PostgreSQL does not


def _document(text: str) -> dict[str, Any]:
    """``text``'s JSON object; ``Refused`` when a store cannot keep it."""
    try:
        size = len(text.encode("utf-8"))
        doc = json.loads(text, parse_constant=_not_json)
    except (ValueError, RecursionError):  # UnicodeEncodeError (half a surrogate pair) and JSONDecodeError are ones
        raise Refused(tr("This cannot be kept: it is not valid JSON.")) from None
    if size > MAX_DOCUMENT:
        raise Refused(tr("This is too large to keep: {n} bytes, {most} at most.", n=number(size), most=number(MAX_DOCUMENT)))
    if not isinstance(doc, dict):
        raise Refused(tr("This cannot be kept: it is not a JSON object."))
    return doc


def label(text: Any, instead: str) -> str:
    """``text`` as a one-line name: no control character (PostgreSQL refuses a NUL), ``MAX_NAME`` at most."""
    raw = text if isinstance(text, str) else ""
    kept = "".join(c if c.isprintable() else " " for c in raw)
    return " ".join(kept.split())[:MAX_NAME] or instead


def _report_of(cell: Any) -> str:
    """The report a cell names. A stored cell is complete: ``Refused`` when its view is a file's path."""
    if not isinstance(cell, dict) or not isinstance(cell.get("report"), str) or not _plain(cell["report"]):
        raise Refused(tr("A chart that names no report cannot be kept."))
    if not isinstance(cell.get("view") or {}, dict):
        raise Refused(tr("A chart whose view is in a file cannot be kept: its view must be written in."))
    return cell["report"]


def checked_report(report: str) -> None:
    if not report or not _plain(report):
        raise Refused(tr("This cannot be kept: it names no report."))


def checked_state(report: str, text: str | None) -> None:
    checked_report(report)
    if text is not None:
        _document(text)


def checked_preferences(preferences: Preferences) -> None:
    if preferences.last_report is not None:
        checked_report(preferences.last_report)


def checked_dashboard(text: str) -> tuple[str, tuple[str, ...]]:
    """A dashboard document's name and the reports its cells name, each once."""
    doc = _document(text)
    if "yamlboard_dashboard" not in doc or not isinstance(doc.get("cells"), list):
        raise Refused(tr("This cannot be kept: it is not a dashboard."))
    return label(doc.get("name"), "Dashboard"), tuple(dict.fromkeys(_report_of(c) for c in doc["cells"]))


def checked_cell(text: str) -> tuple[str, str]:
    """A worklist item's report and title."""
    cell = _document(text)
    report = _report_of(cell)
    return report, label(cell.get("title"), report)


def limited(count: int, limit: int, what: str) -> None:
    """``Refused`` when ``count`` are kept already."""
    if count >= limit:
        raise Refused(tr("You have {n} {what}, the most the board keeps: delete some first.", n=limit, what=known(what)))


def valid_id(id: str) -> str:
    """``id`` as a UUID is written; ``Missing`` for anything else, as an address can hold anything."""
    try:
        return str(uuid.UUID(id))
    except (ValueError, AttributeError, TypeError):
        missing()


def valid_ids(ids: Sequence[str]) -> list[str]:
    """Those that are ids, as ``valid_id`` writes them: the others name nothing."""
    out = []
    for i in ids:
        with contextlib.suppress(Missing):
            out.append(valid_id(i))
    return out


def missing() -> NoReturn:
    raise Missing(tr("This dashboard does not exist, or is not shared with you."))


def conflict() -> NoReturn:
    raise Conflict(tr("This dashboard was saved again since you opened it: nothing was written over it."))


# --- the stores without a database -----------------------------------------------------------------------------

class NoStore:
    """yamlboard lite: nothing is kept."""

    keeps_reports = keeps_dashboards = has_worklist = False

    def visit(self, who: Person, signed_in: datetime | None = None) -> None:
        return

    def preferences(self, who: Person) -> Preferences:
        return Preferences()

    def keep_preferences(self, who: Person, preferences: Preferences) -> None:
        self._refuse()

    def report_state(self, who: Person, report: str) -> str | None:
        return None

    def keep_report_state(self, who: Person, report: str, state: str | None) -> None:
        self._refuse()

    def dashboards(self, who: Person) -> list[Entry]:
        return []

    def dashboard(self, who: Person, id: str) -> Stored:
        missing()

    def save_dashboard(self, who: Person, doc: str, id: str | None = None, seen: int | None = None,
                       placed: Sequence[str] = ()) -> Stored:
        self._refuse()

    def share(self, who: Person, id: str, shared: bool, seen: int) -> Stored:
        self._refuse()

    def delete_dashboard(self, who: Person, id: str, seen: int) -> None:
        self._refuse()

    def worklist(self, who: Person) -> list[Item]:
        return []

    def add_item(self, who: Person, cell: str) -> Item:
        self._refuse()

    def remove_item(self, who: Person, id: str) -> None:
        return

    def forget(self, who: Person, shared_too: bool = False) -> None:
        return

    def _refuse(self) -> NoReturn:
        raise Refused(tr("This board runs without storage: it keeps nothing."))


WORKLIST = "yb:worklist"  # the session's key


class SessionStore(NoStore):
    """The board without ``--store``: a worklist in ``state`` (``st.session_state``), lost with the session. The report
    states stay in the browser (``local_settings``), dashboards in files. One session is one person: ``who`` is not
    looked at."""

    has_worklist = True

    def __init__(self, state: MutableMapping[Any, Any]) -> None:
        self._state = state

    def worklist(self, who: Person) -> list[Item]:
        return list(self._state.get(WORKLIST, ()))

    def add_item(self, who: Person, cell: str) -> Item:
        report, title = checked_cell(cell)
        items = self.worklist(who)
        limited(len(items), MAX_ITEMS, mark("charts in your worklist"))
        item = Item(str(uuid.uuid4()), report, title, cell, times.now())
        self._state[WORKLIST] = [*items, item]
        return item

    def remove_item(self, who: Person, id: str) -> None:
        self._state[WORKLIST] = [i for i in self.worklist(who) if i.id != id]

    def forget(self, who: Person, shared_too: bool = False) -> None:
        self._state.pop(WORKLIST, None)
