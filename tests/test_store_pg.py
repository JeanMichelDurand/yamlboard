"""The storage on a real PostgreSQL: runs with YAMLBOARD_TEST_PG_URL set, each test in a schema of its own.

What needs no server (the address, the command's mistakes) is in tests/test_store_cmd.py.
"""

import contextlib
import json
import logging
import os
import socket
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.parse import quote

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tests.store_contract import ADA, ANA, BEN, StoreContract, cell, dashboard
from tests.test_store import _methods
from yamlboard import store as st
from yamlboard import store_pg, store_schema
from yamlboard.cli import main
from yamlboard.store import Busy, Conflict, Refused, StoreDown
from yamlboard.store_pg import PostgresStore, Unavailable
from yamlboard.store_schema import LATEST, STEPS, Installed, SchemaError, Step

pytestmark = pytest.mark.db("postgres")
URL = os.environ.get("YAMLBOARD_TEST_PG_URL", "")


def _sql(url: str, *statements: str):
    """Run by a connection of the test's own; the last statement's rows."""
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            for sql in statements:
                result = conn.execute(text(sql))
            return result.all() if result.returns_rows else None
    finally:
        engine.dispose()


def _schema(address: str) -> str:
    return address.rsplit("%3D", 1)[1]


def _address(url: str, **changes) -> str:
    return make_url(url).set(**changes).render_as_string(hide_password=False)


@pytest.fixture
def address():
    """An empty schema, in which the address's connections work."""
    name = f"yb_store_{uuid.uuid4().hex}"
    _sql(URL, f"CREATE SCHEMA {name}")
    yield make_url(URL).update_query_dict({"options": f"-csearch_path={name}"}).render_as_string(hide_password=False)
    _sql(URL, f"DROP SCHEMA {name} CASCADE")


@pytest.fixture
def opened(address):
    """Makes stores on the address, and closes their connections."""
    made = []

    def make(url=address, **options):
        made.append(PostgresStore(url, **options))
        return made[-1]

    yield make
    for s in made:
        s._engine.dispose()


class TestPostgresStore(StoreContract):
    @pytest.fixture
    def store(self, opened):
        return opened()


def test_it_has_the_interface_s_methods():
    ours, wanted = _methods(PostgresStore), _methods(st.Store)
    assert {n: ours[n] for n in wanted} == wanted


# --- migrations ------------------------------------------------------------------------------------------------

def test_replicas_starting_together_make_the_tables_once(opened, caplog):
    caplog.set_level(logging.INFO, "yamlboard")
    stores = [opened() for _ in range(8)]
    start = threading.Barrier(8)

    def begin(s):
        start.wait()
        s.prepare()
        return s.installed()

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(begin, stores)) == [Installed(LATEST, STEPS[-1].compatible_from)] * 8
    assert sum("upgraded" in r.getMessage() for r in caplog.records) == 1


SECOND = Step(LATEST + 1, LATEST, ("ALTER TABLE yamlboard_people ADD COLUMN color text",),
              ("ALTER TABLE yamlboard_people DROP COLUMN color",), "each person's colour")


def _in(s: PostgresStore, work):
    with s._engine.begin() as conn:
        return work(conn)


def test_up_down_and_up_again_with_rows_in_the_tables(opened):
    s = opened()
    assert s.upgrade() == [step.version for step in STEPS] and s.upgrade() == []
    e = s.save_dashboard(ANA, dashboard()).entry
    s.share(ANA, e.id, True, 1)
    s.add_item(ANA, cell())
    s.keep_report_state(ANA, "sales", "{}")
    both = [*STEPS, SECOND]
    assert _in(s, lambda c: store_schema.upgrade(c, both)) == [LATEST + 1]
    assert s.installed() == Installed(LATEST + 1, LATEST)
    s.prepare()
    assert s.worklist(ANA) and s.dashboards(BEN)  # an older board keeps running on newer tables that allow it
    assert _in(s, lambda c: store_schema.downgrade(c, LATEST, both)) == [LATEST + 1]
    assert s.installed() == Installed(LATEST, STEPS[-1].compatible_from) and s.worklist(ANA)
    assert s.downgrade(0) == [step.version for step in reversed(STEPS)] and s.installed() == Installed()
    assert s.upgrade() == [step.version for step in STEPS] and s.installed().version == LATEST


def test_a_step_that_fails_leaves_nothing(opened):
    s = opened()
    broken = Step(LATEST + 1, LATEST, ("CREATE TABLE half (a int)", "SELECT 1 / 0"), (), "")
    with pytest.raises(Exception, match="division by zero"):
        _in(s, lambda c: store_schema.upgrade(c, [*STEPS, broken]))
    assert s.installed() == Installed()


def test_an_older_board_treats_newer_tables_as_down_and_says_why(opened):
    s = opened()
    newer = replace(SECOND, compatible_from=LATEST + 1)
    _in(s, lambda c: store_schema.upgrade(c, [*STEPS, newer]))
    with pytest.raises(Unavailable) as e:
        s.dashboards(ANA)
    assert "made by a newer yamlboard" in e.value.why and "newer" not in str(e.value)
    with pytest.raises(SchemaError, match="newer"):
        opened().downgrade(0)


def test_the_board_s_user_may_be_one_who_cannot_make_tables(opened, address):
    role, schema = f"yb_role_{uuid.uuid4().hex[:12]}", _schema(address)
    _sql(URL, f"CREATE ROLE {role} LOGIN PASSWORD 'pw'", f"GRANT USAGE ON SCHEMA {schema} TO {role}")
    board = _address(address, username=role, password="pw")
    try:
        with pytest.raises(Unavailable) as e:
            opened(board).prepare()
        assert "yamlboard store upgrade" in e.value.why
        opened().upgrade()
        with pytest.raises(Unavailable) as e:
            opened(board).visit(ANA)
        assert "permission denied" in e.value.why and "needs SELECT, INSERT, UPDATE and DELETE" in e.value.why
        _sql(address, f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {schema} TO {role}")
        s = opened(board)  # as docs/how-to/storage.md says
        s.visit(ANA)
        made = s.save_dashboard(ANA, dashboard()).entry
        s.share(ANA, made.id, True, 1)
        s.add_item(ANA, cell())
        s.purge()
        s.forget(ANA, shared_too=True)
    finally:
        _sql(URL, f"DROP OWNED BY {role}", f"DROP ROLE {role}")


def test_another_board_s_tables_further_on_the_search_path_are_not_ours(opened, address):
    a, name = opened(), f"yb_store_{uuid.uuid4().hex}"
    a.save_dashboard(ANA, dashboard("Private to A"))
    _sql(URL, f"CREATE SCHEMA {name}")
    try:
        b = opened(address.replace(_schema(address), f"{name}%2C{_schema(address)}"))
        assert b.installed() == Installed() and b.dashboards(ANA) == []
        assert b.installed().version == LATEST
        b.keep_report_state(ANA, "sales", "{}")
        _sql(address, "UPDATE yamlboard_people SET last_seen = now() - interval '999 days'")
        assert b.purge() == 0
        _sql(address.replace(_schema(address), name), "DROP TABLE yamlboard_worklist")
        with pytest.raises(StoreDown):  # a table of ours is missing: not theirs instead
            b.worklist(ANA)
        b._until = 0.0
        _sql(address.replace(_schema(address), name), "CREATE TABLE yamlboard_worklist (a int)")
        b.downgrade(0)
        assert a.installed().version == LATEST and [e.name for e in a.dashboards(ANA)] == ["Private to A"]
    finally:
        _sql(URL, f"DROP SCHEMA {name} CASCADE")


# --- conflicts -------------------------------------------------------------------------------------------------

def test_of_eight_saves_of_one_version_one_is_written(opened):
    s, other = opened(), opened()
    e = s.save_dashboard(ANA, dashboard()).entry
    items = [s.add_item(ANA, cell(title=str(i))) for i in range(8)]
    start = threading.Barrier(8)

    def save(i):
        start.wait()
        try:
            return (s, other)[i % 2].save_dashboard(ANA, dashboard(f"Save {i}"), e.id, 1, [items[i].id]).entry
        except Conflict:
            return None

    with ThreadPoolExecutor(8) as pool:
        saved = [x for x in pool.map(save, range(8)) if x]
    assert len(saved) == 1 and saved[0].version == 2
    assert s.dashboard(ANA, e.id).entry == saved[0]
    assert len(s.worklist(ANA)) == 7  # the refused saves kept theirs


def test_forgetting_someone_while_they_write_ends_well(opened):
    s = opened()
    done, wrong = threading.Event(), []

    def write():
        while not done.is_set():
            try:
                e = s.save_dashboard(ANA, dashboard()).entry
                s.share(ANA, e.id, True, 1)
                s.save_dashboard(ANA, dashboard(), e.id, 2)
            except (Conflict, st.Missing, Refused, Busy):  # forgotten in between, or each time their row was made again
                pass
            except Exception as x:  # noqa: BLE001 — a deadlock, a foreign key: any other is the failure
                wrong.append(x)
                return

    threads = [threading.Thread(target=write) for _ in range(3)]
    for t in threads:
        t.start()
    for _ in range(30):
        s.forget(ANA, shared_too=True)
    done.set()
    for t in threads:
        t.join()
    assert wrong == []


def test_a_write_that_meets_a_deadlock_is_done_again(opened, address, monkeypatch):
    s = opened()
    e = s.save_dashboard(ANA, dashboard()).entry
    s.visit(BEN)
    person, theirs = PostgresStore._person, threading.Event()
    calls = []

    def other():
        """Takes the dashboard, then Ana's row: the other way round."""
        with s._engine.begin() as conn:
            conn.execute(text("SET LOCAL deadlock_timeout = '10s'"))  # the store's own is the one PostgreSQL undoes
            conn.execute(text(f"SELECT 1 FROM {_schema(address)}.yamlboard_dashboards FOR UPDATE"))
            theirs.set()
            conn.execute(text(f"SELECT 1 FROM {_schema(address)}.yamlboard_people WHERE subject = 'ana' FOR UPDATE"))

    def then_wait(conn, who, alone=False):
        me = person(conn, who, alone)
        calls.append(who)
        if len(calls) == 1:
            thread.start()
            theirs.wait(5)
        return me

    thread = threading.Thread(target=other)
    monkeypatch.setattr(PostgresStore, "_person", staticmethod(then_wait))
    assert s.save_dashboard(ANA, dashboard("Again"), e.id, 1).entry.version == 2
    thread.join()
    assert len(calls) == 2


def test_a_dashboard_taken_back_while_its_owner_is_forgotten_is_not_left_behind(opened, address):
    s, other = opened(), opened()

    def unshare(id, start):
        start.wait()
        with contextlib.suppress(st.StoreError):
            other.share(ADA, id, False, 2)

    for i in range(60):
        who = replace(ANA, subject=f"p{i}")
        e = s.save_dashboard(who, dashboard()).entry
        s.share(who, e.id, True, 1)
        start = threading.Barrier(2)
        thread = threading.Thread(target=unshare, args=(e.id, start))
        thread.start()
        start.wait()
        s.forget(who)
        thread.join()
    assert _sql(address, "SELECT count(*) FROM yamlboard_dashboards WHERE owner_id IS NULL AND NOT shared") == [(0,)]


def test_adds_at_once_do_not_pass_the_limits(opened, monkeypatch):
    s = opened()
    s.visit(ANA)
    monkeypatch.setattr(st, "MAX_ITEMS", 5)
    monkeypatch.setattr(st, "MAX_STATES", 5)
    monkeypatch.setattr(st, "MAX_DASHBOARDS", 5)

    def add(i):
        s.keep_report_state(ANA, f"r{i}", "{}")
        for write in (lambda: s.add_item(ANA, cell()), lambda: s.save_dashboard(ANA, dashboard())):
            with contextlib.suppress(Refused):
                write()

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(add, range(24)))
    assert len(s.worklist(ANA)) == len(s.dashboards(ANA)) == 5
    assert sum(s.report_state(ANA, f"r{i}") is not None for i in range(24)) == 5


# --- the document that is not kept -----------------------------------------------------------------------------

def test_what_postgresql_refuses_does_not_stop_the_storage_for_others(opened, monkeypatch):
    s = opened()
    monkeypatch.setattr(st, "checked_state", lambda *a: None)  # what our own checks would let through one day
    for report, state in (("r" * 20_000 + "".join(map(chr, range(0x4E00, 0x5E00))), "{}"), ("a\x00b", "{}"), ("a", "{")):
        with pytest.raises(Refused):
            s.keep_report_state(ANA, report, state)
    s.keep_report_state(BEN, "sales", "{}")


# --- the purge -------------------------------------------------------------------------------------------------

def _absent(address: str, who, days: float) -> None:
    _sql(address, f"UPDATE yamlboard_people SET last_seen = now() - interval '{days} days' "
                  f"WHERE subject = '{who.subject}'")


def test_the_purge_forgets_who_has_been_away_for_longer(opened, address, monkeypatch):
    monkeypatch.setattr(store_pg, "PURGE_BATCH", 1)
    s = opened(keep_days=30)
    for who in (ANA, BEN, ADA):
        s.visit(who)
        s.keep_report_state(who, "sales", "{}")
        e = s.save_dashboard(who, dashboard(who.name)).entry
        if who is ANA:
            s.share(who, e.id, True, 1)
    _absent(address, ANA, 31)
    _absent(address, BEN, 31)
    _absent(address, ADA, 29)
    assert s.purge() == 2 and s.purge() == 0
    assert s.report_state(ANA, "sales") is None and s.report_state(ADA, "sales") == "{}"
    assert [(d.name, d.owner) for d in s.dashboards(ADA)] == [("Ada", "ada@example.com"), ("Ana", "")]
    assert _sql(address, "SELECT count(*) FROM yamlboard_dashboards")[0][0] == 2  # Ben's own is gone


def test_who_writes_is_seen_once_a_day(opened, address):
    s = opened()
    s.visit(ANA)
    for days, moved in ((0.5, False), (2, True)):
        _absent(address, ANA, days)
        before = _sql(address, "SELECT last_seen FROM yamlboard_people")
        s.keep_report_state(ANA, "sales", "{}")
        assert (_sql(address, "SELECT last_seen FROM yamlboard_people") != before) is moved


def test_a_board_back_after_a_long_time_off_forgets_nobody_at_once(opened, address, monkeypatch, capsys):
    s = opened(keep_days=30)
    for who in (ANA, BEN):
        s.keep_report_state(who, "sales", "{}")
        _absent(address, who, 45)
    _sql(address, "UPDATE yamlboard_schema SET used_at = now() - interval '40 days', purged_at = now() - interval '40 days'")
    monkeypatch.setenv("YAMLBOARD_STORE", address)
    assert main(["store", "purge", "--store-keep", "30"]) == 0  # by hand, before anybody is back
    assert "nobody has opened the board for 30 days" in capsys.readouterr().out
    s._purged = time.monotonic()
    s.visit(ADA)
    assert s._purge_if_due() == 0 and s.purge() == 0 and "less than 30 days" in s.not_counted()
    assert s.report_state(ANA, "sales") == "{}"
    _sql(address, "UPDATE yamlboard_schema SET back_at = now() - interval '31 days'")  # used again for 31 days
    assert s.purge() == 2 and s.not_counted() == ""


def test_a_board_opened_seldom_still_forgets_people(opened, address):
    s = opened(keep_days=30)
    s.keep_report_state(ANA, "sales", "{}")

    def days_go_by(n):
        _sql(address, f"UPDATE yamlboard_people SET last_seen = last_seen - interval '{n} days'",
             f"UPDATE yamlboard_schema SET used_at = used_at - interval '{n} days', back_at = back_at - interval '{n} days', "
             f"purged_at = purged_at - interval '{n} days'")

    s._purge_if_due()
    days_go_by(31)
    assert s._purge_if_due() == 0  # back after a gap: she has 30 days to come back
    days_go_by(31)
    assert s._purge_if_due() == 1


def test_a_date_in_the_future_does_not_stop_the_purge(opened, address):
    s = opened(keep_days=30)
    s.keep_report_state(ANA, "sales", "{}")
    _sql(address, "UPDATE yamlboard_schema SET back_at = now() + interval '9 years', used_at = now() + interval '9 years'")
    s._purge_if_due()
    assert _sql(address, "SELECT back_at <= now() AND used_at <= now() FROM yamlboard_schema") == [(True,)]


def test_the_state_just_kept_stays_whatever_the_clock_says(opened, address, monkeypatch):
    monkeypatch.setattr(st, "MAX_STATES", 1)
    s = opened()
    s.keep_report_state(ANA, "old", "{}")
    _sql(address, "UPDATE yamlboard_report_states SET updated_at = now() + interval '1 hour'")
    s.keep_report_state(ANA, "new", "{}")
    assert (s.report_state(ANA, "old"), s.report_state(ANA, "new")) == (None, "{}")


def test_any_name_is_kept_whatever_the_address_says_of_its_encoding(opened, address):
    s = opened(make_url(address).update_query_dict({"client_encoding": "latin1"}).render_as_string(hide_password=False))
    s.save_dashboard(ANA, dashboard("Ventes 東京 €"))
    assert [d.name for d in s.dashboards(ANA)] == ["Ventes 東京 €"]


def test_a_reader_does_not_wait_for_a_replica_s_upgrade(opened, address, monkeypatch):
    s = opened()
    with s._engine.connect() as other:
        other.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": store_schema.LOCK})
        start = time.monotonic()
        with pytest.raises(Busy):
            s.dashboards(ANA)
        assert time.monotonic() - start < 2 * store_pg.STATEMENT
    assert s.dashboards(ANA) == []  # no pause


def test_a_purge_too_long_for_one_transaction_goes_on_in_smaller_ones(opened, address, monkeypatch):
    s = opened(keep_days=30)
    s.prepare()
    _sql(address, "INSERT INTO yamlboard_people (issuer, subject, last_seen) SELECT 'i', g::text, now() - interval "
                  "'99 days' FROM generate_series(1, 40) g",
         """CREATE FUNCTION slow() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
              PERFORM pg_sleep(CASE OLD.subject WHEN '7' THEN 0.6 WHEN '9' THEN 5 ELSE 0.04 END); RETURN OLD; END $$""",
         "CREATE TRIGGER slow BEFORE DELETE ON yamlboard_people FOR EACH ROW EXECUTE FUNCTION slow()")
    monkeypatch.setattr(store_pg, "STATEMENT", 0.3)
    monkeypatch.setattr(store_pg, "HEAVY", 1.2)
    assert s.purge() == 39  # 7 with more time; 9 not even then
    assert _sql(address, "SELECT subject FROM yamlboard_people") == [("9",)]
    assert s.dashboards(ANA) == []  # and the storage was never paused


def test_one_replica_purges_once_a_day(opened, address):
    stores = [opened() for _ in range(6)]
    stores[0].prepare()
    start = threading.Barrier(6)

    def purge(s):
        start.wait()
        return s._purge_if_due()

    with ThreadPoolExecutor(6) as pool:
        assert sorted(pool.map(purge, stores), key=str) == [0, None, None, None, None, None]
    assert stores[1]._purge_if_due() is None
    _sql(address, "UPDATE yamlboard_schema SET purged_at = now() - interval '25 hours'")
    assert stores[1]._purge_if_due() == 0


def test_a_visit_starts_the_purge(opened, address):
    s = opened()
    s.keep_report_state(BEN, "sales", "{}")
    _absent(address, BEN, st.KEEP_DAYS + 1)
    s.visit(ANA)
    until = time.monotonic() + 10
    while s.report_state(BEN, "sales") is not None and time.monotonic() < until:
        time.sleep(0.02)
    assert s.report_state(BEN, "sales") is None
    s.keep_report_state(ANA, "sales", "{}")  # she came back today: kept


# --- the server that does not answer ---------------------------------------------------------------------------

class Link:
    """A TCP relay to the test's server, that can go ``silent`` (it accepts, and forwards nothing) or ``cut``."""

    def __init__(self) -> None:
        self.target = (make_url(URL).host, make_url(URL).port or 5432)
        self.silent = False
        self.accepted = 0
        self._pairs: list[socket.socket] = []
        self._listen(0)

    def _listen(self, port: int) -> None:
        self._server = socket.create_server(("127.0.0.1", port))
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._accept, args=(self._server,), daemon=True).start()

    def _accept(self, server: socket.socket) -> None:
        while True:
            try:
                a, _ = server.accept()
            except OSError:
                return
            self.accepted += 1
            b = socket.create_connection(self.target)
            self._pairs += [a, b]
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self._pump, args=(x, y), daemon=True).start()

    def _pump(self, a: socket.socket, b: socket.socket) -> None:
        try:
            while data := a.recv(65536):
                if not self.silent:
                    b.sendall(data)
        except OSError:
            pass
        for s in (a, b):
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)

    def cut(self) -> None:
        """The server stops: nothing listens, and the open connections end."""
        with contextlib.suppress(OSError):  # stopped already
            self._server.shutdown(socket.SHUT_RDWR)
        self._server.close()
        self.drop()

    def drop(self) -> None:
        for s in self._pairs:
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
        self._pairs = []

    def back(self) -> None:
        self.silent = False
        self._listen(self.port)


@pytest.fixture
def link():
    out = Link()
    yield out
    out.cut()


@pytest.fixture
def through(address, link, opened):
    s = opened(_address(address, host="127.0.0.1", port=link.port))
    s._purged = time.monotonic()  # no purge beside the test, on a second connection
    return s


def _down(call) -> float:
    start = time.monotonic()
    with pytest.raises(StoreDown) as e:
        call()
    assert "does not answer" in str(e.value)
    return time.monotonic() - start


def test_down_then_back_with_what_was_kept(through, link, monkeypatch, caplog):
    through.keep_report_state(ANA, "sales", '{"kept": 1}')
    link.cut()
    _down(lambda: through.report_state(ANA, "sales"))
    link.back()
    seen = link.accepted
    for _ in range(20):  # paused: no try, so no wait
        assert _down(lambda: through.keep_report_state(ANA, "sales", "{}")) < 0.1
    assert link.accepted == seen
    assert len([r for r in caplog.records if "not available" in r.getMessage()]) == 1
    monkeypatch.setattr(through, "_until", 0.0)  # 30 s later
    assert through.report_state(ANA, "sales") == '{"kept": 1}'


def test_down_at_the_start(opened, address, link):
    link.cut()
    s = opened(_address(address, host="127.0.0.1", port=link.port))
    _down(s.prepare)


def test_a_server_that_restarted_costs_nobody_an_error(through, link):
    through.visit(ANA)
    link.drop()  # the connections kept from before are dead, new ones work
    assert through.dashboards(ANA) == []


def test_a_server_that_goes_silent_is_given_up(through, link):
    through.visit(ANA)
    link.silent = True
    waited = _down(lambda: through.dashboards(ANA))
    assert waited < store_pg.STATEMENT + store_pg.CONNECT + 2, waited  # the kept connection, then a new one
    assert _down(lambda: through.dashboards(ANA)) < 0.1


def test_a_server_silent_in_the_middle_of_a_transaction(through, link, monkeypatch):
    monkeypatch.setattr(store_pg, "TRANSACTION", 0.5)
    through.prepare()

    def silent_half_way():
        with through._failures(), through._transaction(whole=0.5) as conn:
            link.silent = True
            conn.execute(text("SELECT 1"))

    assert _down(silent_half_way) < 2


def test_a_statement_that_takes_too_long_stops_nobody_else(opened):
    s = opened()
    s.visit(BEN)

    def slow():
        with s._failures(), s._transaction(statement=0.2) as conn:
            conn.execute(text("SELECT pg_sleep(5)"))

    start = time.monotonic()
    with pytest.raises(Busy, match="busy"):
        slow()
    assert time.monotonic() - start < 2
    assert s.dashboards(BEN) == []  # no pause


def test_a_row_someone_else_holds_stops_nobody_else(opened, address, monkeypatch):
    monkeypatch.setattr(store_pg, "STATEMENT", 0.3)
    monkeypatch.setattr(PostgresStore._transaction.__wrapped__, "__defaults__", (0.3, 4.0))
    monkeypatch.setattr(PostgresStore._work.__wrapped__, "__defaults__", (0.3, 4.0))
    s = opened()
    e = s.save_dashboard(ANA, dashboard()).entry
    with s._engine.connect() as other:
        other.execute(text(f"SELECT 1 FROM {_schema(address)}.yamlboard_dashboards FOR UPDATE"))
        with pytest.raises(Busy):
            s.save_dashboard(ANA, dashboard(), e.id, 1)
        assert s.report_state(BEN, "sales") is None
    assert s.save_dashboard(ANA, dashboard(), e.id, 1).entry.version == 2


def test_a_server_silent_when_a_refused_save_is_undone(through, link, monkeypatch):
    e = through.save_dashboard(ANA, dashboard()).entry
    conflict = st.conflict

    def silent_then_conflict():
        link.silent = True
        conflict()

    monkeypatch.setattr(st, "conflict", silent_then_conflict)
    assert _in_time(lambda: through.save_dashboard(ANA, dashboard(), e.id, 9), Conflict) < store_pg.STATEMENT + 1


def test_a_server_that_signs_in_then_says_nothing(address, link, opened, monkeypatch):
    import psycopg

    connect = psycopg.connect

    def then_silent(*args, **options):
        made = connect(*args, **options)
        link.silent = True
        return made

    monkeypatch.setattr(psycopg, "connect", then_silent)
    s = opened(_address(address, host="127.0.0.1", port=link.port))
    with ThreadPoolExecutor(6) as pool:  # the others do not wait for it in turn
        waited = list(pool.map(lambda _: _in_time(lambda: s.dashboards(ANA), StoreDown), range(6)))
    assert max(waited) < store_pg.STATEMENT + 2, waited


def _in_time(call, error) -> float:
    """How long ``call`` took to fail with ``error``; a call that hangs fails the test, and does not stop it."""
    got: list = []

    def run():
        try:
            got.append(call())
        except Exception as e:  # noqa: BLE001 — told apart below
            got.append(e)

    start = time.monotonic()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(15)
    assert got and isinstance(got[0], error), got or "it hangs"
    return time.monotonic() - start


# --- nothing secret in an error or the log ---------------------------------------------------------------------

def test_no_error_and_no_log_line_holds_a_secret_or_a_document(opened, address, link, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, "yamlboard")
    secret, private = "s3cr3t%2Fpass word", "Northwind Traders"
    monkeypatch.setenv("STORE_PASSWORD", secret)
    shown = []

    def note(call, *kinds):
        with pytest.raises(kinds or (st.StoreError,)) as e:
            call()
        shown.extend([*traceback.format_exception(e.value), getattr(e.value, "why", "")])

    user = f"yb_nobody_{uuid.uuid4().hex[:8]}"
    note(opened(_address(address, username=user, password="lit3ral/pw")).prepare)
    base = _address(address, username=user, password="PLACE").replace("PLACE", "${STORE_PASSWORD}")
    note(opened(base).prepare)
    note(opened(base.replace(":${STORE_PASSWORD}@", "@") + "&password=${STORE_PASSWORD}").prepare)
    note(lambda: opened(base + "&no_such_option=${STORE_PASSWORD}").prepare())

    s = opened(_address(address, host="127.0.0.1", port=link.port))
    doc = json.dumps({"yamlboard_dashboard": 1, "name": private,
                      "cells": [{"report": "sales", "title": private, "view": {"filters": {"customer": private}}}]})
    e = s.save_dashboard(ANA, doc).entry
    s.share(ANA, e.id, True, 1)
    note(lambda: s.save_dashboard(ANA, doc, e.id, 1))
    with monkeypatch.context() as m:
        m.setattr(st, "checked_state", lambda *a: None)
        note(lambda: s.keep_report_state(ANA, "r" * 20_000 + "".join(map(chr, range(0x4E00, 0x5E00))),
                                         json.dumps({"a": private})))
    _sql(address, "ALTER TABLE yamlboard_dashboards ADD CONSTRAINT odd CHECK (version < 3)")  # DETAIL quotes the row
    note(lambda: s.save_dashboard(ANA, doc, e.id, 2))
    _sql(address, "ALTER TABLE yamlboard_dashboards DROP COLUMN doc")
    note(lambda: s.save_dashboard(ANA, doc))
    s._until = 0.0
    link.cut()
    note(lambda: s.save_dashboard(ANA, doc))
    told = "\n".join([*shown, *(r.getMessage() + str(r.exc_info or "") for r in caplog.records)])
    for hidden in (secret, "s3cr3t", "lit3ral", private):
        assert hidden not in told
    assert "password authentication failed" in told or "does not exist" in told  # still says why
    assert f"dashboard {e.id} is shared" in told


# --- `yamlboard store` and `yamlboard run --store` -------------------------------------------------------------

def test_the_command_from_nothing_to_nothing(opened, address, monkeypatch, capsys):
    monkeypatch.setenv("YAMLBOARD_STORE", address)
    assert main(["store", "status"]) == 0
    out = capsys.readouterr().out
    assert "tables: none" in out and "store upgrade" in out and ":***@" in out
    assert main(["store", "upgrade"]) == 0 and main(["store", "upgrade"]) == 0
    assert capsys.readouterr().out == f"upgraded to version {LATEST}\nalready at version {LATEST}\n"
    s = opened()
    e = s.save_dashboard(ANA, dashboard()).entry
    s.share(ANA, e.id, True, 1)
    s.keep_report_state(BEN, "sales", "{}")
    assert main(["store", "status"]) == 0
    assert "people: 2\ndashboards: 1, of which shared: 1" in capsys.readouterr().out

    assert main(["store", "forget", "--email", "nobody@example.com"]) == 1
    assert main(["store", "forget", "--email", "ANA@example.com"]) == 2 and s.dashboards(ANA)[0].mine
    assert main(["store", "forget", "--email", "ANA@example.com", "--yes"]) == 0
    assert [d.owner for d in s.dashboards(ANA)] == [""]
    _absent(address, BEN, 40)
    capsys.readouterr()
    assert main(["store", "purge"]) == 0 and main(["store", "purge", "--store-keep", "30"]) == 0
    assert capsys.readouterr().out.splitlines() == [f"people forgotten: 0 (no visit for {st.KEEP_DAYS} days)",
                                                    "people forgotten: 1 (no visit for 30 days)"]
    assert main(["store", "downgrade", "--to", "7"]) == 2
    assert main(["store", "downgrade", "--to", str(LATEST)]) == 0
    assert main(["store", "downgrade", "--to", "0"]) == 2 and s.installed().version == LATEST
    assert "deletes everything" in capsys.readouterr().out
    assert main(["store", "downgrade", "--to", "0", "--yes"]) == 0 and s.installed() == Installed()


def test_the_command_makes_no_table_to_delete_from(opened, address, monkeypatch, capsys):
    monkeypatch.setenv("YAMLBOARD_STORE", address)
    assert main(["store", "purge"]) == 0 and "no tables yet" in capsys.readouterr().out
    assert main(["store", "forget", "--email", "ana@example.com", "--yes"]) == 1
    assert "no tables yet" in capsys.readouterr().err and opened().installed() == Installed()
    assert main(["store", "upgrade"]) == 0
    assert main(["store", "forget", "--email", "\udcff@example.com"]) == 1  # a byte of the console that is no letter


def test_run_makes_the_tables_and_passes_the_address_on(opened, address, monkeypatch, capsys, tmp_path):
    from yamlboard import cli

    seen = {}
    made, engine = [], store_pg._engine
    monkeypatch.setattr(store_pg, "_engine", lambda url: made.append(engine(url)) or made[-1])

    def call(cmd, env):
        seen.update(cmd=cmd, env=env, kept=sum(e.pool.checkedin() for e in made))
        return 0

    monkeypatch.setattr(cli, "_call", call)
    monkeypatch.setenv("STORE_PASSWORD", quote(make_url(address).password or "", safe=""))  # as an address holds it
    url = _address(address, password="PLACE").replace("PLACE", "${STORE_PASSWORD}")
    (tmp_path / "access.yml").write_text("providers:\n  - name: idp\n")  # sign-in is asked for, however well
    assert main(["run", str(tmp_path), "--log-dir", str(tmp_path), "--store", url, "--store-keep", "90"]) == 0
    assert seen["env"]["YAMLBOARD_STORE"] == url and seen["env"]["YAMLBOARD_STORE_KEEP"] == "90"
    assert made and seen["kept"] == 0  # no connection held while the board runs
    assert "the storage is ready" in capsys.readouterr().err and opened().installed().version == LATEST
    assert not any("postgresql" in part for part in seen["cmd"])
    assert store_pg.from_env(seen["env"]) is store_pg.from_env(seen["env"])
    assert store_pg.from_env(seen["env"]).keep_days == 90
