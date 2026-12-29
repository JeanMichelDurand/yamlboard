"""``yamlboard run DIR --store URL``: what the board keeps for each person, in PostgreSQL (docs/design/storage.md).

The store's own small connection pool, not ``engine.run``: that one rolls every statement back, and writes its values
to the run log. Here the log gets who shared or deleted which dashboard, and never a document.

When the server does not answer the board goes on without storage: connecting takes ``CONNECT`` seconds at most, a
transaction ``TRANSACTION``, and after a failure nobody tries again for ``RETRY``. What a reader reads (``StoreDown``)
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
from collections.abc import Iterator, Mapping, Sequence
from functools import lru_cache
from typing import Any, NoReturn
from urllib.parse import quote, quote_plus

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection, Engine, Row, make_url
from sqlalchemy.exc import DataError, DBAPIError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from yamlboard import engine as eng
from yamlboard import logs, store, store_schema
from yamlboard.store import Action, Entry, Item, Person, Preferences, Refused, Stored, StoreDown, StoreError

log = logging.getLogger(logs.LOGGER)

URL_VAR = "YAMLBOARD_STORE"  # as given: its ${VAR} are expanded by the process that connects
KEEP_VAR = "YAMLBOARD_STORE_KEEP"

CONNECT = 3  # seconds, for each address the host name has (libpq's rule)
STATEMENT = 2  # seconds, counted by the server
TRANSACTION = 4.0  # seconds, counted here: a server that accepted the connection and went silent counts nothing
MIGRATION = 60  # seconds for `STATEMENT`, while replicas wait for the one that migrates; as much for `TRANSACTION`
RETRY = 30.0  # seconds without a try after a failure, which each click would otherwise pay
CHECK = 60.0  # seconds between two looks at the tables' version: another replica may have upgraded them
PURGE_BATCH = 500  # people a transaction
_PURGE_LOCK = store_schema.LOCK + 1


class StoreSetup(ValueError):
    """A mistake in ``--store``: the board does not start. Its message quotes no secret."""


class Unavailable(StoreDown):
    """``why``: the reason, for whoever runs the board; no secret in it."""

    def __init__(self, why: str) -> None:
        super().__init__("The board's storage does not answer: saved views and personal dashboards are not available.")
        self.why = why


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
                "prepare_threshold": None})  # no prepared statement: a pooler may hand each transaction to another
    except ModuleNotFoundError:
        raise StoreSetup('PostgreSQL\'s driver is missing: pip install "yamlboard[postgres]"') from None
    except (SQLAlchemyError, ValueError, TypeError):
        raise StoreSetup("not a PostgreSQL address the driver takes") from None


@contextlib.contextmanager
def _within(conn: Connection, seconds: float) -> Iterator[None]:
    """Cut ``conn``'s network connection if the block takes longer: the driver waits for ever on a server that
    accepted the connection and says nothing more, and the statement timeout is the server's."""
    line = socket.fromfd(conn.connection.driver_connection.fileno(), socket.AF_INET, socket.SOCK_STREAM)  # a duplicate:
    lock, done = threading.Lock(), False  # its number stays ours, even if the driver closes its own meanwhile

    def cut() -> None:
        with lock:
            if not done:
                with contextlib.suppress(OSError):
                    line.shutdown(socket.SHUT_RDWR)

    timer = threading.Timer(seconds, cut)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        with lock:
            done = True
        line.close()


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
                raise Refused("This cannot be kept.") from None
            problem: BaseException = e
        except (SQLAlchemyError, OSError) as e:
            problem = e
        else:
            return
        self._down(self._text(problem))

    @contextlib.contextmanager
    def _transaction(self, statement: float = STATEMENT, whole: float = TRANSACTION) -> Iterator[Connection]:
        """A transaction, committed at the end of the block. The first statement also tells whether a connection kept
        from before is still good: the server may have restarted since, and a new one is then tried once."""
        for last in (False, True):
            conn = self._engine.connect()
            kept = conn.info.setdefault("yamlboard_used", False)
            conn.info["yamlboard_used"] = True
            try:
                with _within(conn, STATEMENT):
                    conn.exec_driver_sql(f"SET LOCAL statement_timeout = {int(statement * 1000)}")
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
        finally:
            conn.close()  # rolls back what was not committed

    @contextlib.contextmanager
    def _work(self) -> Iterator[Connection]:
        with self._failures():
            self._prepare()
            with self._transaction() as conn:
                yield conn

    def _prepare(self) -> None:
        """The tables are there, in a version this code can use."""
        with self._lock:
            if self._checked is not None and time.monotonic() - self._checked < CHECK:
                return
        with self._transaction() as conn:
            now = store_schema.installed(conn)
        if now.version < store_schema.LATEST:
            try:
                now = self._upgrade()[1]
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

    def _upgrade(self) -> tuple[list[int], store_schema.Installed]:
        with self._transaction(MIGRATION, MIGRATION) as conn:
            done = store_schema.upgrade(conn)
            now = store_schema.installed(conn)
        if done:
            log.info("the storage's tables are upgraded to version %d", now.version)
        return done, now

    # --- for whoever runs the board (`yamlboard store`, the start of `yamlboard run`)
    def prepare(self) -> None:
        """Connect, and make or upgrade the tables; ``Unavailable`` says why it cannot."""
        with self._failures():
            self._prepare()

    def installed(self) -> store_schema.Installed:
        with self._failures(), self._transaction() as conn:
            return store_schema.installed(conn)

    def counts(self) -> dict[str, int]:
        with self._failures(), self._transaction() as conn:
            row = conn.execute(text("SELECT (SELECT count(*) FROM yamlboard_people) AS people, (SELECT count(*) FROM "
                                    "yamlboard_dashboards) AS dashboards, (SELECT count(*) FROM yamlboard_dashboards "
                                    "WHERE shared) AS shared")).one()
            return dict(row._mapping)

    def upgrade(self) -> list[int]:
        with self._failures():
            return self._upgrade()[0]

    def downgrade(self, to: int) -> list[int]:
        with self._failures(), self._transaction(MIGRATION, MIGRATION) as conn:
            return store_schema.downgrade(conn, to)

    # --- people
    @staticmethod
    def _person(conn: Connection, who: Person) -> int:
        """``who``'s row, made when missing, kept from being deleted until the end of the transaction. Each write takes
        it first, then the dashboard's: ``forget`` takes them in the same order, so neither waits on the other."""
        store.identified(who)
        for _ in range(3):  # deleted between the two statements: made again
            conn.execute(text("INSERT INTO yamlboard_people (issuer, subject, email, name) VALUES (:iss, :sub, :email, "
                              ":name) ON CONFLICT (issuer, subject) DO NOTHING"),
                         {**_of(who), "email": store.label(who.email, ""), "name": store.label(who.name, "")})
            me = conn.execute(text("SELECT id FROM yamlboard_people WHERE issuer = :iss AND subject = :sub "
                                   "FOR KEY SHARE"), _of(who)).scalar()
            if me is not None:
                return me
        raise Unavailable("a person's row keeps being deleted")

    def visit(self, who: Person) -> None:
        with self._work() as conn:
            conn.execute(text("UPDATE yamlboard_people SET email = :email, name = :name, last_seen = now() "
                              "WHERE id = :id"), {"id": self._person(conn, who), "email": store.label(who.email, ""),
                                                  "name": store.label(who.name, "")})
        with self._lock:
            due = self._purged is None or time.monotonic() - self._purged > 3600
            self._purged = time.monotonic() if due else self._purged
        if due:  # beside the reader, who does not wait for it
            threading.Thread(target=self._purge_if_due, name="yamlboard-store-purge", daemon=True).start()

    def preferences(self, who: Person) -> Preferences:
        if not who.known:
            return Preferences()
        with self._work() as conn:
            row = conn.execute(text("SELECT last_report, advanced FROM yamlboard_people WHERE issuer = :iss AND "
                                    "subject = :sub"), _of(who)).first()
        return Preferences(row.last_report, row.advanced) if row else Preferences()

    def keep_preferences(self, who: Person, preferences: Preferences) -> None:
        with self._work() as conn:
            conn.execute(text("UPDATE yamlboard_people SET last_report = :report, advanced = :advanced WHERE id = :id"),
                         {"id": self._person(conn, who), "report": preferences.last_report,
                          "advanced": preferences.advanced})

    def forget(self, who: Person, shared_too: bool = False) -> None:
        if not who.known:
            return
        with self._work() as conn:
            ids = conn.execute(text("SELECT id FROM yamlboard_people WHERE issuer = :iss AND subject = :sub "
                                    "FOR UPDATE"), _of(who)).scalars().all()
            self._delete(conn, ids, shared_too)
        if ids:
            self._log(who, "deleted what the storage kept for them")

    @staticmethod
    def _delete(conn: Connection, ids: Sequence[int], shared_too: bool = False) -> None:
        """The people ``ids``, whose rows this transaction locked, and what goes with them."""
        conn.execute(text("DELETE FROM yamlboard_dashboards WHERE owner_id = ANY(:ids) AND (:all OR NOT shared)"),
                     {"ids": list(ids), "all": shared_too})
        conn.execute(text("DELETE FROM yamlboard_people WHERE id = ANY(:ids)"), {"ids": list(ids)})

    def people(self, email: str) -> list[tuple[Person, int]]:
        """Those last seen with ``email``, case ignored, and how many dashboards each shares."""
        with self._failures(), self._transaction() as conn:
            rows = conn.execute(text(
                "SELECT p.issuer, p.subject, p.email, p.name, (SELECT count(*) FROM yamlboard_dashboards d WHERE "
                "d.owner_id = p.id AND d.shared) AS shared FROM yamlboard_people p WHERE lower(p.email) = lower(:email) "
                "AND p.email <> '' ORDER BY p.id"), {"email": email.strip()}).all()
        return [(Person(r.issuer, r.subject, r.email, r.name), r.shared) for r in rows]

    # --- retention
    def purge(self) -> int:
        """Forget who has not opened the board for ``keep_days``, now; how many they were."""
        with self._failures():
            self._prepare()
            return self._purge()

    def _purge(self) -> int:
        total = 0
        while True:
            with self._transaction() as conn:
                ids = conn.execute(text("SELECT id FROM yamlboard_people WHERE last_seen < now() - "
                                        "make_interval(days => :days) ORDER BY id LIMIT :n FOR UPDATE SKIP LOCKED"),
                                   {"days": self.keep_days, "n": PURGE_BATCH}).scalars().all()
                self._delete(conn, ids)
                # One an admin stopped sharing in the very moment its owner was deleted: nobody can open it.
                conn.execute(text("DELETE FROM yamlboard_dashboards WHERE owner_id IS NULL AND NOT shared"))
            total += len(ids)
            if len(ids) < PURGE_BATCH:
                break
        if total:
            log.info("the storage forgot %d people who had not opened the board for %d days", total, self.keep_days)
        return total

    def _purge_if_due(self) -> int | None:
        """``purge``, unless a replica did it, or started to, in the last 24 hours (None)."""
        try:
            with self._failures():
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
        if not who.known:
            return None
        with self._work() as conn:
            return conn.execute(text(f"SELECT state::text FROM yamlboard_report_states WHERE {_ME} "
                                     "AND report_id = :report"), {**_of(who), "report": report}).scalar()

    def keep_report_state(self, who: Person, report: str, state: str | None) -> None:
        if state is not None:
            store.checked_state(report, state)
        with self._work() as conn:
            me = self._person(conn, who)
            if state is None:
                conn.execute(text("DELETE FROM yamlboard_report_states WHERE person_id = :me AND report_id = :report"),
                             {"me": me, "report": report})
            else:
                conn.execute(text("INSERT INTO yamlboard_report_states (person_id, report_id, state) VALUES (:me, "
                                  ":report, CAST(:state AS json)) ON CONFLICT (person_id, report_id) DO UPDATE "
                                  "SET state = excluded.state, updated_at = now()"),
                             {"me": me, "report": report, "state": state})

    # --- dashboards
    def dashboards(self, who: Person) -> list[Entry]:
        if not who.known:
            return []
        with self._work() as conn:
            found = [_entry(r) for r in conn.execute(_LIST, _of(who))]
        return sorted(found, key=lambda e: (e.name.casefold(), e.id))

    @staticmethod
    def _open(conn: Connection, who: Person, id: str, lock: bool = False) -> Stored:
        row = conn.execute(text(_ONE + (" FOR UPDATE OF d" if lock else "")),
                           {**_of(who), "id": store.valid_id(id)}).first() if who.known else None
        if row is None:
            store.missing()
        return Stored(_entry(row), row.doc)

    def dashboard(self, who: Person, id: str) -> Stored:
        with self._work() as conn:
            return self._open(conn, who, id)

    def _changing(self, conn: Connection, who: Person, action: Action, id: str, seen: int | None) -> Entry:
        """The dashboard ``who`` may do ``action`` on, still at the version they saw, locked until the commit."""
        entry = self._open(conn, who, id, lock=True).entry
        store.check(who, action, entry)
        if entry.version != seen:
            store.conflict()
        return entry

    def save_dashboard(self, who: Person, doc: str, id: str | None = None, seen: int | None = None,
                       placed: Sequence[str] = ()) -> Stored:
        name, reports = store.checked_dashboard(doc)
        with self._work() as conn:
            me = self._person(conn, who)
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
            if items := _uuids(placed):
                conn.execute(text("DELETE FROM yamlboard_worklist WHERE person_id = :me AND id = ANY(CAST(:ids AS "
                                  "uuid[]))"), {"me": me, "ids": items})
            return self._open(conn, who, id)

    @staticmethod
    def _room(conn: Connection, rows: str, me: int, limit: int, what: str) -> None:
        """Two tabs at once can pass the limit by one: it stops a runaway, no more."""
        store.limited(conn.execute(text(f"SELECT count(*) FROM {rows} = :me"), {"me": me}).scalar_one(), limit, what)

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

    def delete_dashboard(self, who: Person, id: str, seen: int) -> None:
        with self._work() as conn:
            self._person(conn, who)
            id = self._changing(conn, who, Action.DELETE, id, seen).id
            conn.execute(text("DELETE FROM yamlboard_dashboards WHERE id = :id"), {"id": id})
        self._log(who, f"dashboard {id} is deleted")

    @staticmethod
    def _log(who: Person, message: str) -> None:
        with logs.context(sub=who.subject, email=who.email):
            log.info("storage: %s", message)

    # --- the worklist
    def worklist(self, who: Person) -> list[Item]:
        if not who.known:
            return []
        with self._work() as conn:
            return [_item(r) for r in conn.execute(text(f"SELECT {_ITEM} FROM yamlboard_worklist WHERE {_ME} "
                                                        "ORDER BY yamlboard_worklist.added_at, id"), _of(who))]

    def add_item(self, who: Person, cell: str) -> Item:
        report, title = store.checked_cell(cell)
        with self._work() as conn:
            me = self._person(conn, who)
            store.check(who, Action.BUILD)
            self._room(conn, "yamlboard_worklist WHERE person_id", me, store.MAX_ITEMS, "charts in your worklist")
            return _item(conn.execute(text("INSERT INTO yamlboard_worklist (id, person_id, report_id, title, cell) VALUES "
                                           f"(:id, :me, :report, :title, CAST(:cell AS json)) RETURNING {_ITEM}"),
                                      {"id": str(uuid.uuid4()), "me": me, "report": report, "title": title,
                                       "cell": cell}).one())

    def remove_item(self, who: Person, id: str) -> None:
        with self._work() as conn:
            me = self._person(conn, who)
            conn.execute(text("DELETE FROM yamlboard_worklist WHERE person_id = :me AND id = ANY(CAST(:ids AS uuid[]))"),
                         {"me": me, "ids": _uuids([id])})


def _uuids(ids: Sequence[str]) -> list[str]:
    """Those that are ids: the others name nothing."""
    out = []
    for i in ids:
        with contextlib.suppress(store.Missing):
            out.append(store.valid_id(i))
    return out


@lru_cache(maxsize=4)
def _store(url: str, keep_days: int) -> PostgresStore:
    return PostgresStore(url, keep_days)


def from_env(env: Mapping[str, str] = os.environ) -> PostgresStore | None:
    """The process's store, as ``yamlboard run --store`` set it; None without one."""
    url = env.get(URL_VAR, "").strip()
    return _store(url, int(env.get(KEEP_VAR) or store.KEEP_DAYS)) if url else None
