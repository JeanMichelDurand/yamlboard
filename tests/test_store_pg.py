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

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tests.store_contract import ADA, ANA, BEN, StoreContract, cell, dashboard
from tests.test_store import _methods
from yamlboard import store as st
from yamlboard import store_pg, store_schema
from yamlboard.cli import main
from yamlboard.store import Conflict, Refused, StoreDown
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
    role, schema = f"yb_role_{uuid.uuid4().hex[:12]}", address.rsplit("%3D", 1)[1]
    _sql(URL, f"CREATE ROLE {role} LOGIN PASSWORD 'pw'", f"GRANT USAGE ON SCHEMA {schema} TO {role}")
    board = _address(address, username=role, password="pw")
    try:
        with pytest.raises(Unavailable) as e:
            opened(board).prepare()
        assert "yamlboard store upgrade" in e.value.why
        opened().upgrade()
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
            except (Conflict, st.Missing, Refused):  # forgotten in between: the dashboard is not theirs any more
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


# --- the document that is not kept -----------------------------------------------------------------------------

def test_what_postgresql_refuses_does_not_stop_the_storage_for_others(opened):
    s = opened()
    with pytest.raises(Refused):
        s.keep_report_state(ANA, "r" * 20_000 + "".join(map(chr, range(0x4E00, 0x5E00))), "{}")  # too long to index
    with pytest.raises(Refused):
        s.keep_preferences(ANA, st.Preferences("a\x00b"))
    s.keep_report_state(BEN, "sales", "{}")


# --- the purge -------------------------------------------------------------------------------------------------

def _absent(address: str, who, days: int) -> None:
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


def test_a_statement_that_takes_too_long_is_stopped(opened):
    s = opened()

    def slow():
        with s._failures(), s._transaction(statement=0.2) as conn:
            conn.execute(text("SELECT pg_sleep(5)"))

    assert _down(slow) < 2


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


def test_run_makes_the_tables_and_passes_the_address_on(opened, address, monkeypatch, capsys, tmp_path):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.setenv("STORE_PASSWORD", make_url(address).password)
    url = _address(address, password="PLACE").replace("PLACE", "${STORE_PASSWORD}")
    (tmp_path / "access.yml").write_text("providers:\n  - name: idp\n")  # sign-in is asked for, however well
    assert main(["run", str(tmp_path), "--log-dir", str(tmp_path), "--store", url, "--store-keep", "90"]) == 0
    assert seen["env"]["YAMLBOARD_STORE"] == url and seen["env"]["YAMLBOARD_STORE_KEEP"] == "90"
    assert "tables are ready" in capsys.readouterr().err and opened().installed().version == LATEST
    assert not any("postgresql" in part for part in seen["cmd"])
    assert store_pg.from_env(seen["env"]) is store_pg.from_env(seen["env"])
    assert store_pg.from_env(seen["env"]).keep_days == 90
