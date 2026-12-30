"""``yamlboard run DIR --store URL``: what the board keeps for each person, in PostgreSQL (docs/design/storage.md).

The store's own small connection pool, not ``engine.run``: that one rolls every statement back, and writes its values
to the run log. Here the log gets who shared or deleted which dashboard, and never a document.

When the server does not answer the board goes on without storage: connecting takes ``CONNECT`` seconds at most, a
transaction ``TRANSACTION``, and after a failure nobody tries again for ``RETRY``. One operation that takes too long, or
crosses another, is ``Busy`` and stops nobody else. What a reader reads (``StoreDown``)
says nothing of why; ``Unavailable.why`` and the log do, their secrets taken out.
"""

from __future__ import annotations

import contextlib
import logging
import os
import socket
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime
from functools import lru_cache, wraps
from typing import Any, NoReturn, TypeVar
from urllib.parse import quote, quote_plus

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL, Connection, Engine, Row, make_url
from sqlalchemy.exc import DataError, DBAPIError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from yamlboard import engine as eng
from yamlboard import logs, store, store_schema
from yamlboard.i18n import tr
from yamlboard.store import Action, Busy, Entry, Item, Person, Preferences, Refused, Stored, StoreDown, StoreError

log = logging.getLogger(logs.LOGGER)

URL_VAR = "YAMLBOARD_STORE"  # as given: its ${VAR} are expanded by the process that connects
KEEP_VAR = "YAMLBOARD_STORE_KEEP"

CONNECT = 3  # seconds, for each address the host name has (libpq's rule)
STATEMENT = 2  # seconds, counted by the server
TRANSACTION = 4.0  # seconds, counted here: a server that accepted the connection and went silent counts nothing
MIGRATION = 60  # seconds for `STATEMENT`, while replicas wait for the one that migrates; `MARGIN` more for `TRANSACTION`
HEAVY = 20  # seconds for a statement that deletes one person, who may have kept a lot
MARGIN = 3  # seconds a transaction has beyond a long statement: the server's limit then speaks first, and says why
RETRY = 30.0  # seconds without a try after a failure, which each click would otherwise pay
CHECK = 60.0  # seconds between two looks at the tables' version: another replica may have upgraded them
PURGE_BATCH = 500  # people a transaction; fewer after one that took too long
_PURGE_LOCK = store_schema.LOCK + 1
_CUT = "now() - make_interval(days => :days)"  # who was last seen before then is forgotten


class StoreSetup(ValueError):
    """A mistake in ``--store``: the board does not start. Its message quotes no secret."""


class Unavailable(StoreDown):
    """``why``: the reason, for whoever runs the board; no secret in it."""

    def __init__(self, why: str) -> None:
        super().__init__(tr("The board's storage does not answer: saved views and personal dashboards are not available."))
        self.why = why


class _Crossed(Busy):
    """A deadlock: PostgreSQL undid this transaction to let another end."""


# --- the address -----------------------------------------------------------------------------------------------

def parse(url: str) -> URL:
    """``url`` with its ``${VAR}`` expanded, for psycopg 3; ``StoreSetup`` when it cannot be a store's."""
    eng._remember_secrets(url)  # an error quotes them back as ${VAR}
    try:
        full = eng.expand_env(url)
    except ValueError as e:
        raise StoreSetup(str(e)) from None
    try:
        parsed = make_url(full)
    except Exception:  # noqa: BLE001 — any cause; its message may quote the address
        raise StoreSetup("not a database address: postgresql+psycopg://user:${PASSWORD}@host:5432/database") from None
    if parsed.drivername not in ("postgresql", "postgresql+psycopg"):
        raise StoreSetup(f"the storage is a PostgreSQL database (postgresql+psycopg://…), not {parsed.drivername}")
    if "@" in (parsed.host or ""):  # the end of a password, which an error would quote
        raise StoreSetup("an @ in the user name or the password must be written %40")
    if "@" in (parsed.database or ""):  # the same, after a / in the user name
        raise StoreSetup("an @ or a / in the user name or the password must be written %40 or %2F")
    return parsed.set(drivername="postgresql+psycopg")


def _hidden(url: URL) -> set[str]:
    """The passwords written in the address itself, in the forms an error may quote."""
    given = [url.password, *(url.query.get(k) for k in ("password", "sslpassword"))]
    return {form for v in given if isinstance(v, str) and v for form in (v, quote(v, safe=""), quote_plus(v))}


def _engine(url: URL) -> Engine:
    try:
        return create_engine(
            url, hide_parameters=True, isolation_level="READ COMMITTED", pool_size=5, max_overflow=5,
            pool_timeout=CONNECT, pool_recycle=300, connect_args={
                "connect_timeout": CONNECT, "application_name": "yamlboard-store", "keepalives_idle": 60,
                "client_encoding": "utf8",  # whatever the server or the address says: names and documents are any text
                "prepare_threshold": None})  # no prepared statement: a pooler may hand each transaction to another
    except ModuleNotFoundError:
        raise StoreSetup('PostgreSQL\'s driver is missing: pip install "yamlboard[postgres]"') from None
    except (SQLAlchemyError, ValueError, TypeError):
        raise StoreSetup("not a PostgreSQL address the driver takes") from None


class _Fuse:
    """Cuts a network connection ``seconds`` from now, unless put ``out`` before: the driver waits for ever on a server
    that accepted the connection and says nothing more, and the statement timeout is the server's."""

    def __init__(self, fileno: int, seconds: float) -> None:
        self._line = socket.fromfd(fileno, socket.AF_INET, socket.SOCK_STREAM)  # a duplicate: its number stays ours,
        self._lock, self._out = threading.Lock(), False  # even if the driver closes its own meanwhile
        self._timer = threading.Timer(seconds, self._cut)
        self._timer.daemon = True
        self._timer.start()

    def _cut(self) -> None:
        with self._lock:
            if not self._out:
                with contextlib.suppress(OSError):
                    self._line.shutdown(socket.SHUT_RDWR)

    def out(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._out = True
        self._line.close()


@contextlib.contextmanager
def _within(conn: Connection, seconds: float) -> Iterator[None]:
    """Cut ``conn``'s network connection if the block takes longer."""
    fuse = _Fuse(conn.connection.driver_connection.fileno(), seconds)
    try:
        yield
    finally:
        fuse.out()


_F = TypeVar("_F", bound=Callable[..., Any])


def _again(write: _F) -> _F:
    """``write`` done once more when it met a deadlock, which left nothing of it."""
    @wraps(write)
    def call(*args: Any, **kwargs: Any) -> Any:
        try:
            return write(*args, **kwargs)
        except _Crossed:
            return write(*args, **kwargs)
    return call  # type: ignore[return-value]


# --- the store -------------------------------------------------------------------------------------------------

_ENTRY = """
SELECT d.id, d.name, d.shared, d.version, d.reports, d.updated_at AT TIME ZONE 'UTC' AS updated_at,
       coalesce(o.issuer = :iss AND o.subject = :sub, false) AS mine,
       o.id AS owner_id, o.email AS owner_email, o.name AS owner_name,
       u.id AS by_id, u.email AS by_email, u.name AS by_name{doc}
FROM yamlboard_dashboards d
LEFT JOIN yamlboard_people o ON o.id = d.owner_id
LEFT JOIN yamlboard_people u ON u.id = d.updated_by
WHERE (d.shared OR (o.issuer = :iss AND o.subject = :sub))"""
_LIST = text(_ENTRY.format(doc=""))
_ONE = _ENTRY.format(doc=", d.doc::text AS doc") + " AND d.id = :id"
_ITEM = "id, report_id, title, cell::text AS cell, added_at AT TIME ZONE 'UTC' AS added_at"


def _shown(id: int | None, email: str, name: str) -> str:
    return "" if id is None else Person("-", "-", email, name).shown


def _entry(row: Row) -> Entry:
    return Entry(str(row.id), row.name, row.mine, _shown(row.owner_id, row.owner_email, row.owner_name), row.shared,
                 row.version, tuple(row.reports), row.updated_at, _shown(row.by_id, row.by_email, row.by_name))


def _item(row: Row) -> Item:
    return Item(str(row.id), row.report_id, row.title, row.cell, row.added_at)


def _reads(who: Person) -> bool:
    """Whether something may be kept for ``who``; ``Refused`` when their id is one no store can hold."""
    if who.known:
        store.storable(who)
    return who.known


def _of(who: Person) -> dict[str, Any]:
    return {"iss": who.issuer, "sub": who.subject}


_ME = "person_id = (SELECT id FROM yamlboard_people WHERE issuer = :iss AND subject = :sub)"


class PostgresStore:
    """One a process (``from_env``): its connection pool, and its pause after a failure, are shared by every session.

    Nothing connects before the first call, which also makes or upgrades the tables."""

    keeps_reports = keeps_dashboards = has_worklist = True

    def __init__(self, url: str, keep_days: int = store.KEEP_DAYS) -> None:
        parsed = parse(url)
        self.shown = eng.shown_url(url).split("?")[0]  # its options can hold a password too
        self.keep_days = keep_days
        self._secrets = _hidden(parsed)
        self._engine = _engine(parsed)
        self._lock = threading.Lock()
        self._until = 0.0  # no try before then (time.monotonic)
        self._why = ""
        self._checked: float | None = None  # when the tables' version was last read
        self._purged: float | None = None  # when this process last asked whether a purge is due
        self._preparing = threading.Lock()
        self._connecting = threading.local()  # the fuses of the connections this thread is opening
        event.listen(self._engine, "do_connect", self._connect)

    # --- connections and failures
    def _text(self, e: BaseException) -> str:
        """An error's first line, without a secret: what follows it can quote the row."""
        out = eng.error_text(e)
        for secret in sorted(self._secrets, key=len, reverse=True):
            out = out.replace(secret, "***")
        return out

    def _down(self, why: str) -> NoReturn:
        with self._lock:
            first = self._until <= time.monotonic()
            self._until, self._why, self._checked = time.monotonic() + RETRY, why, None
        if first:
            log.warning("the storage is not available, next try in %d s: %s", RETRY, why)
        raise Unavailable(why)

    @contextlib.contextmanager
    def _failures(self) -> Iterator[None]:
        """What goes wrong in the block, as the interface says it; nothing is tried while the store is paused."""
        with self._lock:
            paused, why = self._until > time.monotonic(), self._why
        if paused:
            raise Unavailable(why)
        try:
            yield
        except StoreError:
            raise
        except PoolTimeout:  # too many at once, all the others being served: not a reason to stop them
            raise Unavailable("every connection to the storage is in use") from None
        except DBAPIError as e:
            # Refused for what was sent (22 data, 23 integrity, 54 limits), not for the server's state: one person's
            # odd document must not take the storage from everyone.
            if isinstance(e, DataError) or (getattr(e.orig, "sqlstate", None) or "")[:2] in ("22", "23", "54"):
                log.warning("the storage refused what it was given: %s", type(e.orig).__name__)
                raise Refused(tr("This cannot be kept.")) from None
            state = getattr(e.orig, "sqlstate", None)
            if state in ("57014", "55P03", "40P01"):  # it took or waited too long, or a deadlock: about this one, not the server
                log.warning("the storage gave up one operation: %s", self._text(e))
                raise (_Crossed if state == "40P01" else Busy)(tr("The board's storage is busy: try again.")) from None
            if state == "42501":  # the grants of docs/how-to/storage.md
                self._down(f"{self._text(e)}: the board's database user needs SELECT, INSERT, UPDATE and DELETE on every "
                           "yamlboard_ table, and `yamlboard store upgrade` and `downgrade` need the tables' owner")
            problem: BaseException = e
        except (SQLAlchemyError, OSError, self._engine.dialect.loaded_dbapi.Error) as e:  # the driver's own: while
            # SQLAlchemy opens a connection
            problem = e
        else:
            return
        self._down(self._text(problem))

    @contextlib.contextmanager
    def _transaction(self, statement: float = STATEMENT, whole: float = TRANSACTION) -> Iterator[Connection]:
        """A transaction, committed at the end of the block. The first statement also tells whether a connection kept
        from before is still good: the server may have restarted since, and a new one is then tried once.

        It sees the connection's own schema only: a name not found there must not reach another board's table."""
        for last in (False, True):
            conn = self._open_connection()
            kept = conn.info.setdefault("yamlboard_used", False)
            conn.info["yamlboard_used"] = True
            try:
                with _within(conn, STATEMENT):
                    conn.execute(text("SELECT set_config('statement_timeout', :ms, true), set_config('search_path', "
                                      "coalesce(quote_ident(current_schema()) || ', pg_temp', ''), true)"),
                                 {"ms": str(int(statement * 1000))})
                break
            except DBAPIError:
                conn.invalidate()
                conn.close()
                if last or not kept:
                    raise
                self._engine.dispose()  # the others are as old
        try:
            with _within(conn, whole):
                yield conn
                conn.commit()
        except BaseException:
            self._undo(conn)
            raise
        finally:
            conn.close()

    @staticmethod
    def _undo(conn: Connection) -> None:
        """Roll back, in time: a connection that does not answer that either is thrown away."""
        if conn.invalidated:
            return
        try:
            with _within(conn, STATEMENT):
                conn.rollback()
        except Exception:  # noqa: BLE001 — the error that brought us here is the one to tell
            conn.invalidate()

    def _connect(self, dialect: Any, record: Any, args: Any, options: Any) -> Any:
        """SQLAlchemy asks the first connection about the server, with no limit of its own: it gets one here."""
        made = dialect.connect(*args, **options)
        if (fuses := getattr(self._connecting, "fuses", None)) is not None:
            fuses.append(_Fuse(made.fileno(), STATEMENT))
        return made

    def _open_connection(self) -> Connection:
        fuses: list[_Fuse] = []
        self._connecting.fuses = fuses
        try:
            return self._engine.connect()
        finally:
            self._connecting.fuses = None
            for fuse in fuses:
                fuse.out()

    @contextlib.contextmanager
    def _work(self, statement: float = STATEMENT, whole: float = TRANSACTION) -> Iterator[Connection]:
        with self._failures():
            self._prepare()
            with self._transaction(statement, whole) as conn:
                yield conn

    def _prepare(self, wait: float = STATEMENT) -> None:
        """The tables are there, in a version this code can use; ``wait`` seconds at most for another replica that
        upgrades them. One thread looks: were the server silent, each of the
        others would wait for it in turn."""
        if self._ready():
            return
        if not self._preparing.acquire(timeout=2 * STATEMENT):
            raise Busy(tr("The board's storage is getting ready: try again."))
        try:
            with self._failures():  # they find the pause the first one's failure starts
                if not self._ready():
                    self._look(wait)
        finally:
            self._preparing.release()

    def _ready(self) -> bool:
        with self._lock:
            return self._checked is not None and time.monotonic() - self._checked < CHECK

    def _look(self, wait: float) -> None:
        with self._transaction() as conn:
            now = store_schema.installed(conn)
        if now.version < store_schema.LATEST:
            try:
                now = self._upgrade(wait)[1]
            except DBAPIError as e:
                if getattr(e.orig, "sqlstate", None) != "42501":  # insufficient_privilege
                    raise
                self._down(f"its tables are to be made or upgraded (version {now.version}, {store_schema.LATEST} "
                           "needed), which this database user may not do: run `yamlboard store upgrade` with one "
                           "who may")
        if not now.usable_by(store_schema.LATEST):
            self._down(f"its tables are at version {now.version}, made by a newer yamlboard, and need one that knows "
                       f"version {now.compatible_from}: this one knows {store_schema.LATEST}")
        with self._lock:
            self._checked = time.monotonic()

    def _upgrade(self, wait: float = MIGRATION) -> tuple[list[int], store_schema.Installed]:
        with self._transaction(MIGRATION, MIGRATION + MARGIN) as conn:
            conn.execute(text("SELECT set_config('lock_timeout', :ms, true)"), {"ms": str(int(wait * 1000))})
            done = store_schema.upgrade(conn)
            now = store_schema.installed(conn)
        if done:
            log.info("the storage's tables are upgraded to version %d", now.version)
        return done, now

    # --- for whoever runs the board (`yamlboard store`, the start of `yamlboard run`)
    def prepare(self) -> None:
        """Connect, and make or upgrade the tables; ``Unavailable`` says why it cannot."""
        with self._failures():
            self._prepare(MIGRATION)

    def installed(self) -> store_schema.Installed:
        with self._failures(), self._transaction() as conn:
            return store_schema.installed(conn)

    def counts(self) -> dict[str, int]:
        with self._failures(), self._transaction() as conn:
            row = conn.execute(text("SELECT (SELECT count(*) FROM yamlboard_people) AS people, (SELECT count(*) FROM "
                                    "yamlboard_dashboards) AS dashboards, (SELECT count(*) FROM yamlboard_dashboards "
                                    "WHERE shared) AS shared")).one()
            return dict(row._mapping)

    def close(self) -> None:
        """Let its connections go; the next call opens others."""
        self._engine.dispose()

    def upgrade(self) -> list[int]:
        with self._failures():
            return self._upgrade()[0]

    def downgrade(self, to: int) -> list[int]:
        with self._failures(), self._transaction(MIGRATION, MIGRATION + MARGIN) as conn:
            return store_schema.downgrade(conn, to)

    # --- people
    @staticmethod
    def _person(conn: Connection, who: Person, alone: bool = False) -> int:
        """``who``'s row, made when missing, kept from being deleted until the end of the transaction. Each write takes
        it first, then the dashboard's: ``forget`` takes them in the same order, so neither waits on the other.
        ``alone``: their other writes wait, so that what is counted next stays true.

        A write shows that they still come, as a visit does: a tab can stay open for weeks."""
        store.identified(who)
        for _ in range(3):  # deleted between the two statements: made again
            conn.execute(text("INSERT INTO yamlboard_people (issuer, subject, email, name) VALUES (:iss, :sub, :email, "
                              ":name) ON CONFLICT (issuer, subject) DO NOTHING"),
                         {**_of(who), "email": store.label(who.email, ""), "name": store.label(who.name, "")})
            me = conn.execute(text("SELECT id, last_seen < now() - interval '1 day' AS stale FROM yamlboard_people "
                                   "WHERE issuer = :iss AND subject = :sub FOR "
                                   + ("NO KEY UPDATE" if alone else "KEY SHARE")), _of(who)).first()
            if me is not None:
                if me.stale:
                    conn.execute(text("UPDATE yamlboard_people SET last_seen = now() WHERE id = :id"), {"id": me.id})
                return me.id
        raise Busy(tr("The board's storage is busy: try again."))

    @_again
    def visit(self, who: Person, signed_in: datetime | None = None) -> None:
        with self._work() as conn:
            conn.execute(text("UPDATE yamlboard_people SET email = CASE WHEN later THEN p.email ELSE :email END, "
                              "name = CASE WHEN later THEN p.name ELSE :name END, last_seen = now() FROM (SELECT id, email, name, "
                              "coalesce(signed_in_at > CAST(:at AS timestamp) AT TIME ZONE 'UTC', false) AS later "
                              "FROM yamlboard_people WHERE id = :id) p WHERE yamlboard_people.id = p.id"),
                         {"id": self._person(conn, who), "email": store.label(who.email, ""),
                          "name": store.label(who.name, ""), "at": signed_in})
        with self._lock:
            due = self._purged is None or time.monotonic() - self._purged > 3600
            self._purged = time.monotonic() if due else self._purged
        if due:  # beside the reader, who does not wait for it
            threading.Thread(target=self._purge_if_due, name="yamlboard-store-purge", daemon=True).start()

    def preferences(self, who: Person) -> Preferences:
        if not _reads(who):
            return Preferences()
        with self._work() as conn:
            row = conn.execute(text("SELECT last_report, advanced FROM yamlboard_people WHERE issuer = :iss AND "
                                    "subject = :sub"), _of(who)).first()
        return Preferences(row.last_report, row.advanced) if row else Preferences()

    @_again
    def keep_preferences(self, who: Person, preferences: Preferences) -> None:
        store.checked_preferences(preferences)
        with self._work() as conn:
            conn.execute(text("UPDATE yamlboard_people SET last_report = :report, advanced = :advanced WHERE id = :id"),
                         {"id": self._person(conn, who), "report": preferences.last_report,
                          "advanced": preferences.advanced})

    @_again
    def forget(self, who: Person, shared_too: bool = False) -> None:
        if not _reads(who):
            return
        with self._work(HEAVY, HEAVY + MARGIN) as conn:
            ids = conn.execute(text("SELECT id FROM yamlboard_people WHERE issuer = :iss AND subject = :sub "
                                    "FOR UPDATE"), _of(who)).scalars().all()
            self._delete(conn, ids, shared_too)
        if ids:
            self._log(who, "deleted what the storage kept for them")

    @staticmethod
    def _delete(conn: Connection, ids: Sequence[int], shared_too: bool = False) -> None:
        """The people ``ids``, whose rows this transaction locked, and what goes with them. Their address leaves the
        mailings of others, unless someone who stays has it too (their account of another provider), and one left with nobody
        goes."""
        conn.execute(text(
            "WITH gone AS (SELECT array_agg(lower(p.email)) AS emails FROM yamlboard_people p WHERE p.id = ANY(:ids) AND p.email "
            "<> '' AND NOT EXISTS (SELECT 1 FROM yamlboard_people o WHERE lower(o.email) = lower(p.email) AND o.id <> ALL(:ids))) "
            "UPDATE yamlboard_mailings SET recipients = ARRAY(SELECT r FROM unnest(recipients) r WHERE r <> ALL(gone.emails)), "
            "done = ARRAY(SELECT r FROM unnest(done) r WHERE r <> ALL(gone.emails)) "
            "FROM gone WHERE recipients && gone.emails OR done && gone.emails"), {"ids": list(ids)})
        conn.execute(text("DELETE FROM yamlboard_mailings WHERE recipients = '{}'"))
        conn.execute(text("DELETE FROM yamlboard_dashboards WHERE owner_id = ANY(:ids) AND (:all OR NOT shared)"),
                     {"ids": list(ids), "all": shared_too})
        conn.execute(text("DELETE FROM yamlboard_people WHERE id = ANY(:ids)"), {"ids": list(ids)})
        # Those someone stopped sharing between these two statements: the second took their owner, nobody can open them.
        conn.execute(text("DELETE FROM yamlboard_dashboards WHERE owner_id IS NULL AND NOT shared"))
        PostgresStore._unsendable(conn)

    @staticmethod
    def _unsendable(conn: Connection) -> None:
        """The mailings of a dashboard that is no longer kept go with it."""
        conn.execute(text("DELETE FROM yamlboard_mailings m WHERE m.dashboard NOT LIKE 'file:%' AND NOT EXISTS (SELECT 1 "
                          "FROM yamlboard_dashboards d WHERE d.id::text = m.dashboard)"))

    def people(self, email: str) -> list[tuple[Person, int]]:
        """Those last seen with ``email``, case ignored, and how many dashboards each shares."""
        if not (email := email.strip()).isprintable():
            return []  # it would be kept with a space in place of such a character
        with self._failures(), self._transaction() as conn:
            rows = conn.execute(text(
                "SELECT p.issuer, p.subject, p.email, p.name, (SELECT count(*) FROM yamlboard_dashboards d WHERE "
                "d.owner_id = p.id AND d.shared) AS shared FROM yamlboard_people p WHERE lower(p.email) = lower(:email) "
                "AND p.email <> '' ORDER BY p.id"), {"email": email}).all()
        return [(Person(r.issuer, r.subject, r.email, r.name), r.shared) for r in rows]

    # --- retention
    def purge(self) -> int:
        """Forget who has not opened the board for ``keep_days``, now; how many they were."""
        with self._failures():
            self._prepare()
            return self._purge()

    def not_counted(self) -> str:
        """Why ``purge`` forgets nobody for now, whatever their last visit; empty when it does."""
        with self._work() as conn:
            row = conn.execute(text(f"SELECT coalesce(used_at < {_CUT}, false) AS off, coalesce(back_at >= {_CUT}, "
                                    "false) AS back FROM yamlboard_schema"), {"days": self.keep_days}).one()
        return (f"nobody has opened the board for {self.keep_days} days: the days count again once somebody does"
                if row.off else f"the board was not used for a while, and is again since less than {self.keep_days} days"
                if row.back else "")

    def _purge(self) -> int:
        """In small transactions, smaller after one that took too long; a person who cannot be deleted even alone is
        left for the next purge, and does not keep the others."""
        total, size, after, limit = 0, PURGE_BATCH, 0, STATEMENT
        while True:
            ids: Sequence[int] = ()
            try:
                with self._failures(), self._transaction(limit, 8 * limit) as conn:  # it runs 7 statements
                    ids = conn.execute(text(
                        f"SELECT id FROM yamlboard_people WHERE last_seen < {_CUT} AND id > :after AND EXISTS (SELECT 1 "
                        f"FROM yamlboard_schema WHERE (used_at IS NULL OR used_at >= {_CUT}) AND (back_at IS NULL OR "
                        f"back_at < {_CUT})) ORDER BY id LIMIT :n FOR UPDATE SKIP LOCKED"),
                        {"days": self.keep_days, "after": after, "n": size}).scalars().all()
                    self._delete(conn, ids)
            except Busy:
                if size > 1:
                    size = max(1, size // 5)
                elif limit < HEAVY:
                    limit = HEAVY
                elif ids:
                    after, limit = ids[-1], STATEMENT
                else:
                    raise
                continue
            total += len(ids)
            if len(ids) < size:
                break
            after, limit = ids[-1], STATEMENT
        if total:
            log.info("the storage forgot %d people who had not opened the board for %d days", total, self.keep_days)
        return total

    def _purge_if_due(self) -> int | None:
        """``purge``, unless a replica did it, or started to, in the last 24 hours (None). Somebody just opened the
        board: when nobody had for longer than people are kept, their days count from now, or this visit would delete
        everyone else before they could come back. Not at each such gap, or a board opened that seldom would keep them
        for ever. A date in the future, from a clock since set right, counts as today."""
        try:
            with self._failures():
                with self._transaction() as conn:
                    conn.execute(text(f"UPDATE yamlboard_schema SET used_at = now(), back_at = CASE WHEN back_at > now() OR (used_at < "
                                      f"{_CUT} AND coalesce(back_at < now() - make_interval(days => 2 * :days), true)) "
                                      "THEN now() ELSE back_at END"), {"days": self.keep_days})
                with self._transaction() as conn:
                    if not conn.execute(text("SELECT pg_try_advisory_xact_lock(:lock)"),
                                        {"lock": _PURGE_LOCK}).scalar():
                        return None
                    if not conn.execute(text("UPDATE yamlboard_schema SET purged_at = now() WHERE purged_at IS NULL "
                                             "OR purged_at < now() - interval '1 day'")).rowcount:
                        return None
                return self._purge()
        except StoreError:  # logged where it happened
            return None

    # --- report states
    def report_state(self, who: Person, report: str) -> str | None:
        if not _reads(who):
            return None
        store.checked_report(report)
        with self._work() as conn:
            return conn.execute(text(f"SELECT state::text FROM yamlboard_report_states WHERE {_ME} "
                                     "AND report_id = :report"), {**_of(who), "report": report}).scalar()

    @_again
    def keep_report_state(self, who: Person, report: str, state: str | None) -> None:
        store.checked_state(report, state)
        with self._work() as conn:
            me = self._person(conn, who, alone=True)
            if state is None:
                conn.execute(text("DELETE FROM yamlboard_report_states WHERE person_id = :me AND report_id = :report"),
                             {"me": me, "report": report})
            else:
                new = conn.execute(text(
                    "INSERT INTO yamlboard_report_states (person_id, report_id, state, updated_at) VALUES (:me, :report, "
                    "CAST(:state AS json), clock_timestamp()) ON CONFLICT (person_id, report_id) DO UPDATE SET state = "
                    "excluded.state, updated_at = excluded.updated_at RETURNING xmax = 0"),  # 0: a row just made
                    {"me": me, "report": report, "state": state}).scalar()
                if new:
                    conn.execute(text("DELETE FROM yamlboard_report_states WHERE person_id = :me AND report_id IN ("
                                      "SELECT report_id FROM yamlboard_report_states WHERE person_id = :me ORDER BY "
                                      "report_id = :report DESC, updated_at DESC OFFSET :kept)"),
                                 {"me": me, "report": report, "kept": store.MAX_STATES})

    # --- dashboards
    def dashboards(self, who: Person) -> list[Entry]:
        if not _reads(who):
            return []
        with self._work() as conn:
            found = [_entry(r) for r in conn.execute(_LIST, _of(who))]
        return sorted(found, key=lambda e: (e.name.casefold(), e.id))

    @staticmethod
    def _open(conn: Connection, who: Person, id: str, lock: bool = False) -> Stored:
        row = conn.execute(text(_ONE + (" FOR UPDATE OF d" if lock else "")),
                           {**_of(who), "id": store.valid_id(id)}).first() if _reads(who) else None
        if row is None:
            store.missing()
        return Stored(_entry(row), row.doc)

    def dashboard(self, who: Person, id: str) -> Stored:
        with self._work() as conn:
            return self._open(conn, who, id)

    def _changing(self, conn: Connection, who: Person, action: Action, id: str, seen: int | None) -> Entry:
        """The dashboard ``who`` may do ``action`` on, still at the version they saw, locked until the commit."""
        self._open(conn, who, id, lock=True)
        entry = self._open(conn, who, id).entry  # again: a wait for the lock renews the dashboard's row, not its owner's
        store.check(who, action, entry)
        if entry.version != seen:
            store.conflict()
        return entry

    @_again
    def save_dashboard(self, who: Person, doc: str, id: str | None = None, seen: int | None = None,
                       placed: Sequence[str] = ()) -> Stored:
        name, reports = store.checked_dashboard(doc)
        with self._work() as conn:
            me = self._person(conn, who, alone=id is None)
            values = {"me": me, "name": name, "reports": list(reports), "doc": doc}
            if id is None:
                store.check(who, Action.BUILD)
                self._room(conn, "yamlboard_dashboards WHERE owner_id", me, store.MAX_DASHBOARDS, "dashboards")
                id = str(uuid.uuid4())
                conn.execute(text("INSERT INTO yamlboard_dashboards (id, owner_id, name, reports, doc, updated_by) "
                                  "VALUES (:id, :me, :name, CAST(:reports AS text[]), CAST(:doc AS json), :me)"),
                             {**values, "id": id})
            else:
                id = self._changing(conn, who, Action.CHANGE, id, seen).id
                conn.execute(text("UPDATE yamlboard_dashboards SET name = :name, reports = CAST(:reports AS text[]), "
                                  "doc = CAST(:doc AS json), version = version + 1, updated_by = :me, "
                                  "updated_at = now() WHERE id = :id"), {**values, "id": id})
            if items := store.valid_ids(placed):
                conn.execute(text("DELETE FROM yamlboard_worklist WHERE person_id = :me AND id = ANY(CAST(:ids AS "
                                  "uuid[]))"), {"me": me, "ids": items})
            return self._open(conn, who, id)

    @staticmethod
    def _room(conn: Connection, rows: str, me: int, limit: int, what: str) -> None:
        """``me`` is locked ``alone``: two tabs at once cannot pass the limit."""
        store.limited(conn.execute(text(f"SELECT count(*) FROM {rows} = :me"), {"me": me}).scalar_one(), limit, what)

    @_again
    def share(self, who: Person, id: str, shared: bool, seen: int) -> Stored:
        with self._work() as conn:
            me = self._person(conn, who)
            stored = self._changing(conn, who, Action.SHARE if shared else Action.UNSHARE, id, seen)
            conn.execute(text("UPDATE yamlboard_dashboards SET shared = :shared, version = version + 1, "
                              "updated_by = :me, updated_at = now() WHERE id = :id"),
                         {"shared": shared, "me": me, "id": stored.id})
            row = conn.execute(text(_ONE.replace("WHERE (d.shared OR", "WHERE (true OR")),  # an admin's last look at it
                               {**_of(who), "id": stored.id}).one()
        self._log(who, f"dashboard {stored.id} is {'shared' if shared else 'no longer shared'}")
        return Stored(_entry(row), row.doc)

    @_again
    def delete_dashboard(self, who: Person, id: str, seen: int) -> None:
        with self._work() as conn:
            self._person(conn, who)
            id = self._changing(conn, who, Action.DELETE, id, seen).id
            conn.execute(text("DELETE FROM yamlboard_dashboards WHERE id = :id"), {"id": id})
            self._unsendable(conn)
        self._log(who, f"dashboard {id} is deleted")

    @staticmethod
    def _log(who: Person, message: str) -> None:
        with logs.context(sub=who.subject, email=who.email):
            log.info("storage: %s", message)

    # --- the worklist
    def worklist(self, who: Person) -> list[Item]:
        if not _reads(who):
            return []
        with self._work() as conn:
            return [_item(r) for r in conn.execute(text(f"SELECT {_ITEM} FROM yamlboard_worklist WHERE {_ME} "
                                                        "ORDER BY yamlboard_worklist.added_at, id"), _of(who))]

    @_again
    def add_item(self, who: Person, cell: str) -> Item:
        report, title = store.checked_cell(cell)
        with self._work() as conn:
            me = self._person(conn, who, alone=True)
            store.check(who, Action.BUILD)
            self._room(conn, "yamlboard_worklist WHERE person_id", me, store.MAX_ITEMS, "charts in your worklist")
            return _item(conn.execute(text("INSERT INTO yamlboard_worklist (id, person_id, report_id, title, cell) VALUES "
                                           f"(:id, :me, :report, :title, CAST(:cell AS json)) RETURNING {_ITEM}"),
                                      {"id": str(uuid.uuid4()), "me": me, "report": report, "title": title,
                                       "cell": cell}).one())

    @_again
    def remove_item(self, who: Person, id: str) -> None:
        with self._work() as conn:
            me = self._person(conn, who)
            conn.execute(text("DELETE FROM yamlboard_worklist WHERE person_id = :me AND id = ANY(CAST(:ids AS uuid[]))"),
                         {"me": me, "ids": store.valid_ids([id])})


@lru_cache(maxsize=4)
def _store(url: str, keep_days: int) -> PostgresStore:
    return PostgresStore(url, keep_days)


def from_env(env: Mapping[str, str] = os.environ) -> PostgresStore | None:
    """The process's store, as ``yamlboard run --store`` set it; None without one."""
    url = env.get(URL_VAR, "").strip()
    return _store(url, int(env.get(KEEP_VAR) or store.KEEP_DAYS)) if url else None
