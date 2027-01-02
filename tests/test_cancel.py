"""A statement nobody waits for any more is stopped, and only that one (``running``, ``engine._cancellable``)."""

import contextlib
import json
import threading
import time
from concurrent.futures import Future, wait

import pytest

from tests.conftest import db_url
from tests.test_timeout import QUICK, SLOW, _connection
from yamlboard import audit, board, logs, metrics, running, sources
from yamlboard import query as q
from yamlboard.dialects import DIALECTS, for_name
from yamlboard.engine import DB_ERRORS, Cancelled, LimitedUrl, TimeLimit, engine_for, execute, reader_text, run


class Threads:
    """Threads that a failed test does not wait for: a pool's would be joined until the slow statement ends, hours later."""

    def __init__(self, _most=None):
        self.asked = []

    def submit(self, do, *args):
        future = Future()

        def work():
            try:
                future.set_result(do(*args))
            except BaseException as e:  # noqa: BLE001 — told by `result`
                future.set_exception(e)

        self.asked.append(future)
        threading.Thread(target=work, daemon=True).start()
        return future

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        assert kind or not wait(self.asked, 20).not_done, "a thread still waits"


STOPPED = ["duckdb", "sqlite", pytest.param("postgres", marks=pytest.mark.db("postgres"))]


@pytest.fixture(autouse=True)
def _nothing_left():
    yield
    until(lambda: not running._OPEN and not running._SLOTS)


def until(true, seconds=10):
    end = time.perf_counter() + seconds
    while not true():
        assert time.perf_counter() < end, "never came"
        time.sleep(0.002)


def url(name, tmp_path):
    return {"sqlite": f"sqlite:///{tmp_path / 'w.db'}", "duckdb": "duckdb:///:memory:"}.get(name) or db_url(name)


def started(slot):
    """Once the statement of ``slot`` is in the database's hands."""
    until(lambda: (a := running._SLOTS.get(slot)) and (a.question.running or any(p.running for p in a.question.parts)))


def asked(slot, key, do):
    with running.slot(slot), running.asking(key):
        return do()


# --- who waits ----------------------------------------------------------------------------------------------------------

def test_the_last_who_leaves_stops_it():
    stopped = threading.Event()
    with running.slot("ana"), running.asking("same"), running.registered(running.Handle(stopped.set)) as alive:
        assert alive
        question = running._SLOTS["ana"].question
        with Threads(1) as other:
            inside, go = threading.Event(), threading.Event()

            def bob():
                inside.set()
                go.wait(10)

            waits = other.submit(asked, "bob", "same", bob)
            assert inside.wait(10) and len(question.askers) == 2
            assert running.cancel("ana") and not running.unwanted()
            assert not stopped.wait(0.1), "bob waits for it"
            assert running.cancel("bob") and stopped.wait(10) and running.unwanted()
            go.set()
            waits.result(20)
    assert not running.cancel("ana"), "nobody there"


def test_a_slot_shows_one_result_and_leaves_the_one_before():
    stopped = threading.Event()
    with Threads(2) as threads:
        handle, go = running.Handle(stopped.set), threading.Event()

        def first():
            with running.registered(handle):
                go.wait(10)
                return running.unwanted()

        old = threads.submit(asked, ("ana", "box"), "a", first)
        started(("ana", "box"))
        asked(("ana", "other"), "b", lambda: None)
        assert not stopped.wait(0.1), "another place on the page"
        assert not asked(("ana", "box"), "a", lambda: stopped.wait(0.1)), "the same result again, which waits for it too"
        asked(("ana", "box"), "b", lambda: None)
        assert stopped.wait(10)
        go.set()
        assert old.result(20)


def test_without_a_slot_nobody_s_click_stops_it():
    """A result prepared ahead, or a command's: a reader who waits for it and leaves takes nothing away."""
    stopped = threading.Event()
    with running.asking("same"), running.registered(running.Handle(stopped.set)):
        with Threads(1) as other:
            other.submit(asked, "ana", "same", lambda: running.cancel("ana")).result(20)
        assert not stopped.wait(0.1) and not running.unwanted()


def test_a_stop_never_comes_after_the_end():
    sent = []
    handle = running.Handle(lambda: sent.append(1))
    assert not handle.end()
    handle.stop()
    assert not sent and not handle.end()

    def broken():
        raise OSError("host=db.example.com")

    handle = running.Handle(broken)
    handle.stop()
    assert handle.end(), "one that failed may have been received"


def test_one_that_everybody_left_starts_nothing():
    sent = []
    with running.slot("ana"), running.asking("k"):
        assert running.cancel("ana") and running.unwanted()
        with running.registered(running.Handle(lambda: sent.append(1))) as alive:
            assert not alive
    assert not sent, "it had not started"


def test_one_cancelled_before_it_joins_a_load_does_not_hold_it():
    stopped, shared = threading.Event(), None
    with running.slot("bob"), running.asking("b"):
        shared = running.part()
        assert running.wait_for(shared)
        with running.making(shared), running.registered(running.Handle(stopped.set)):
            with Threads() as other:
                def ana():
                    running.cancel("ana")
                    assert running.wait_for(shared)

                other.submit(asked, "ana", "a", ana).result(20)
            assert len(shared.askers) == 1 and not stopped.wait(0.1), "bob's"
            running.cancel("bob")
            assert stopped.wait(10)


def test_one_who_cannot_leave_holds_the_load_they_join():
    """A mailing's figures ask outside ``asking``: no click is theirs, and no one else's stops their rows."""
    stopped = threading.Event()
    with running.slot("ana"), running.asking("a"):
        shared = running.part()
        assert running.wait_for(shared)
        with running.making(shared), running.registered(running.Handle(stopped.set)):
            with Threads() as other:
                assert other.submit(running.wait_for, shared).result(20)
            running.cancel("ana")
            assert not stopped.wait(0.1)


def test_a_result_made_for_another_is_no_question_of_its_own():
    with running.slot("ana"), running.asking("whole"):
        mine = running._SLOTS["ana"].question
        with running.asking("a part of it"):
            assert list(running._OPEN.values()) == [mine] and running._SLOTS["ana"].question is mine
            running.cancel("ana")
            assert running.unwanted()


def test_a_click_does_not_wait_for_the_stop():
    """PostgreSQL's driver takes up to 5 s to send one."""
    sending, go = threading.Event(), threading.Event()

    def stop():
        sending.set()
        go.wait(20)

    with running.slot("ana"), running.asking("k"), running.registered(running.Handle(stop)):
        start = time.perf_counter()
        running.cancel("ana")
        assert time.perf_counter() - start < 5 and sending.wait(10)
        go.set()


def test_a_stop_is_sent_again_until_the_end():
    """One that comes just before the statement is lost."""
    sent, twice = [], threading.Event()

    def stop():
        sent.append(1)
        if len(sent) == 2:
            twice.set()

    with running.slot("ana"), running.asking("k"), running.registered(handle := running.Handle(stop)):
        running.cancel("ana")
        assert twice.wait(10) and handle.end()
    before = len(sent)
    time.sleep(0.3)
    assert len(sent) == before


@pytest.mark.parametrize("name", STOPPED)
def test_a_cancel_before_the_database_begins_is_not_lost(name, tmp_path, monkeypatch):
    engine, real = engine_for(url(name, tmp_path)), running.Handle.stop

    def send(handle):  # the first one comes too early
        if not hasattr(handle, "early"):
            handle.early = handle.sent = True
            return
        real(handle)

    monkeypatch.setattr(running.Handle, "stop", send)
    with Threads() as threads:
        ana = threads.submit(asked, "ana", "k", lambda: run(engine, q.Statement(SLOW[name], {})))
        started("ana")
        running.cancel("ana")
        with pytest.raises(Cancelled):
            ana.result(20)


# --- the databases ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", STOPPED)
def test_a_cancelled_statement_stops_and_the_connection_is_not_used_again(name, tmp_path, caplog, monkeypatch):
    counted = []
    monkeypatch.setattr(metrics, "ran", lambda seconds, outcome="ok": counted.append(outcome))
    caplog.set_level("INFO", "yamlboard")
    engine = engine_for(LimitedUrl(url(name, tmp_path), 290))  # a pool of its own: one connection in it
    before = _connection(engine)
    with Threads(1) as thread:
        slow = thread.submit(asked, "ana", "k", lambda: run(engine, q.Statement(SLOW[name], {})))
        started("ana")
        time.sleep(0.2)
        start = time.perf_counter()
        running.cancel("ana")
        with pytest.raises(Cancelled) as e:
            slow.result(20)
    assert time.perf_counter() - start < 5
    assert _connection(engine) is not before
    assert len(run(engine, q.Statement("SELECT 1 AS n", {}))) == 1
    assert counted == ["cancelled", "ok"] and isinstance(e.value, DB_ERRORS) and reader_text(e.value) == "cancelled"
    found = logs.read_text("\n".join(f"2027-01-02T00:00:00.000+00:00 {r.levelname} yamlboard {r.getMessage()}" for r in caplog.records))
    assert [(r.outcome, r.run_id == e.value.run_id) for r in found] == [("cancelled", True), ("ok", False)]
    assert not [r for r in caplog.records if r.levelname != "INFO"]


@pytest.mark.parametrize("name", STOPPED)
def test_a_cancel_as_the_statement_ends_reaches_nobody_else(name, tmp_path):
    """The cancels fall before, during and after the end of short statements, while another reader uses the same pool: theirs
    never fail."""
    engine, done, fine = engine_for(url(name, tmp_path)), threading.Event(), []

    def bob():
        while not done.is_set():
            fine.append(run(engine, q.Statement("SELECT 1 AS n", {}))["n"].tolist() == [1])

    outcomes = {"rows": 0, "cancelled": 0}
    with Threads(3) as threads:
        others = [threads.submit(bob) for _ in range(2)]
        try:
            took = []  # by one that nobody stops, among the others: this machine's own pace
            for i in range(20):
                start = time.perf_counter()
                threads.submit(asked, "ana", -1 - i, lambda: run(engine, q.Statement("SELECT 2 AS n", {}))).result(20)
                took.append(time.perf_counter() - start)
            for i in range(300):
                ana = threads.submit(asked, "ana", i, lambda: run(engine, q.Statement("SELECT 2 AS n", {})))
                end = time.perf_counter() + (i % 30) / 10 * sorted(took)[10]  # up to three times as long
                while time.perf_counter() < end:
                    pass
                running.cancel("ana")
                try:
                    assert ana.result(20)["n"].tolist() == [2]
                    outcomes["rows"] += 1
                except Cancelled:
                    outcomes["cancelled"] += 1
        finally:
            done.set()
        for o in others:
            o.result(20)  # raises what failed
    assert all(fine) and len(fine) > 50 and outcomes["rows"], outcomes


@pytest.mark.db("postgres")
def test_a_cancel_that_arrives_late_reaches_nobody_else(tmp_path, monkeypatch):
    """PostgreSQL is told of a cancel on another connection, so it can act on it after the statement's end, whose connection another reader
    would have by then. Here each one leaves 20 ms late: by then
    the connection is closed, and nobody was given it."""
    from yamlboard import dialects

    engine, done, fine, sent = engine_for(url("postgres", tmp_path)), threading.Event(), [], []
    real = dialects.Postgres.canceller

    def late(self, connection):
        stop = real(self, connection)
        return lambda: sent.append(1) or threading.Timer(0.02, stop).start()

    monkeypatch.setattr(dialects.Postgres, "canceller", late)

    def bob():
        while not done.is_set():
            fine.append(len(run(engine, q.Statement("SELECT pg_sleep(0.01), 1 AS n", {}))))

    with Threads(3) as threads:
        others = [threads.submit(bob) for _ in range(2)]
        try:
            for i in range(60):
                ana = threads.submit(asked, "ana", i, lambda: run(engine, q.Statement("SELECT pg_sleep(0.005), 2 AS n", {})))
                started("ana")
                running.cancel("ana")
                with contextlib.suppress(Cancelled):
                    ana.result(20)
                time.sleep(0.03)
        finally:
            done.set()
        for o in others:
            o.result(20)  # raises what failed
    assert len(fine) > 50 and set(fine) == {1}
    assert len(sent) > 30, "most of them were on their way"


def test_a_time_limit_is_still_told(tmp_path):
    engine = engine_for(LimitedUrl(url("sqlite", tmp_path), 1))
    with pytest.raises(TimeLimit):
        asked("ana", "k", lambda: run(engine, q.Statement(SLOW["sqlite"], {})))


def test_one_that_waits_for_the_file_does_not_start(tmp_path, caplog):
    """A DuckDB file's statements run one at a time."""
    caplog.set_level("INFO", "yamlboard")
    engine = engine_for(f"duckdb:///{tmp_path / 'f.duckdb'}")
    with Threads(2) as threads:
        first = threads.submit(asked, "ana", 1, lambda: run(engine, q.Statement(SLOW["duckdb"], {})))
        started("ana")
        second = threads.submit(asked, "bob", 2, lambda: run(engine, q.Statement("SELECT 1 AS n", {})))
        until(lambda: "bob" in running._SLOTS and caplog.text.count(" on duckdb") == 2)
        running.cancel("bob")
        running.cancel("ana")
        for f in (first, second):
            with pytest.raises(Cancelled):
                f.result(20)
    assert caplog.text.count("cancelled after") == 1 and "dropped: nobody waits" in caplog.text


def test_which_databases_stop_one():
    class Old:
        def cancel(self):
            pass

    class New(Old):
        def cancel_safe(self, timeout):
            return timeout

    known = {n for n in DIALECTS if n not in ("postgresql", "timescaledb") and for_name(n).interrupts}
    assert known == {"duckdb", "sqlite"}
    assert for_name("postgresql").canceller(New())() == 5 and for_name("postgresql").canceller(Old()) is not None
    assert for_name("postgresql").canceller(object()) is None is for_name("oracle").canceller(New())


# --- the board's cache --------------------------------------------------------------------------------------------------

@pytest.fixture
def slow_query(monkeypatch):
    """``board._query`` that lasts until told, or until it is cancelled; how many times it ran."""
    ran, go = [], threading.Event()
    real = board._query

    def query(place, sql, binds):
        ran.append(sql)
        stop = threading.Event()
        handle = running.Handle(stop.set)
        with running.registered(handle) as alive:
            if not alive:
                raise Cancelled
            until(lambda: go.is_set() or stop.is_set())
            if handle.end():
                raise Cancelled
        return real(place, sql, binds)

    monkeypatch.setattr(board, "_query", query)
    board.cached.cache_clear()
    yield ran, go
    go.set()


def fetched(slot, sql):
    with running.slot(slot):
        return board.fetch("duckdb:///:memory:", sql, {}, 86400)["n"].tolist()


def test_a_reader_who_leaves_takes_nothing_from_another(slow_query):
    ran, go = slow_query
    with Threads(2) as threads:
        ana = threads.submit(fetched, "ana", "select 7001 as n")
        started("ana")
        bob = threads.submit(fetched, "bob", "select 7001 as n")
        until(lambda: "bob" in running._SLOTS)
        running.cancel("ana")
        time.sleep(0.1)
        go.set()
        assert bob.result(20) == [7001] == ana.result(20) and len(ran) == 1


def test_one_who_arrives_as_it_is_cancelled_has_the_rows(slow_query):
    """They wait for the cache, whose statement is being stopped: it runs again for them."""
    ran, go = slow_query
    for i in range(30):
        sql = f"select {7100 + i} as n"
        ran.clear()
        go.clear()
        with Threads(2) as threads:
            ana = threads.submit(fetched, "ana", sql)
            started("ana")
            if i % 2:
                running.cancel("ana")
                bob = threads.submit(fetched, "bob", sql)
            else:
                bob = threads.submit(fetched, "bob", sql)
                running.cancel("ana")
            until(lambda bob=bob: bob.done() or "bob" in running._SLOTS and running._SLOTS["bob"].question.running or len(ran) == 1)
            go.set()
            assert bob.result(20) == [7100 + i]
            try:
                ana.result(20)
            except Cancelled:
                assert len(ran) == 2


def test_the_audit_trail_says_cancelled(slow_query, tmp_path, monkeypatch):
    trail = tmp_path / "audit.jsonl"
    monkeypatch.delenv(audit.VAR, raising=False)
    audit.start(str(trail))
    try:
        with Threads(1) as thread:
            ana = thread.submit(fetched, "ana", "select 7300 as n")
            started("ana")
            running.cancel("ana")
            with pytest.raises(Cancelled):
                ana.result(20)
        [line] = [json.loads(x) for x in trail.read_text().splitlines()]
        assert (line["event"], line["outcome"], line["reason"], line["rows"]) == ("read", "failed", "cancelled", None)
    finally:
        audit.start("")


# --- a joined report ----------------------------------------------------------------------------------------------------

def joined(n, sql):
    return q.Joined((q.SourceQuery("t", "shop", "duckdb:///:memory:", sql, (), (), 1000),), slot=(600, n, 0))


def test_the_rows_of_a_joined_report_are_loaded_for_who_still_waits(monkeypatch):
    """Two results, a chart's and a table's, wait for one load."""
    go, real, loads = threading.Event(), sources._load_source, []

    def load(s, notes):
        loads.append(s.name)
        stop = threading.Event()
        handle = running.Handle(stop.set)
        with running.registered(handle) as alive:
            if not alive:
                raise Cancelled
            until(lambda: go.is_set() or stop.is_set())
            if handle.end():
                raise Cancelled
        return real(s, notes)

    monkeypatch.setattr(sources, "_load_source", load)

    def rows(slot, place):
        return asked(slot, (slot, place.slot), lambda: run(sources.engine_at(place), q.Statement("select * from t", {}))["n"].tolist())

    with Threads(3) as threads:
        place = joined(1, "select 1 as n")
        ana = threads.submit(rows, "ana", place)
        started("ana")
        bob = threads.submit(rows, "bob", place)
        until(lambda: "bob" in running._SLOTS and running._SLOTS["bob"].question.parts)
        running.cancel("ana")
        time.sleep(0.05)
        go.set()
        assert bob.result(20) == [1] and len(loads) == 1
        with pytest.raises(Cancelled):
            ana.result(20)

        go.clear()
        place = joined(2, "select 2 as n")
        ana = threads.submit(rows, "ana", place)
        started("ana")
        running.cancel("ana")
        bob = threads.submit(rows, "bob", place)  # the load is being stopped: made again
        started("bob")
        go.set()
        assert bob.result(20) == [2] and len(loads) == 3
        with pytest.raises(Cancelled):
            ana.result(20)


def test_a_load_is_joined_by_who_asks_for_it_outside(monkeypatch):
    """A dashboard's figures, with no reader to click, while a page loads the same rows."""
    go, began, real = threading.Event(), threading.Event(), sources._load_source

    def load(s, notes):
        began.set()
        assert go.wait(20)
        return real(s, notes)

    monkeypatch.setattr(sources, "_load_source", load)
    place = joined(4, "select 4 as n")
    with Threads() as threads:
        ana = threads.submit(asked, "ana", 1, lambda: sources.engine_at(place))
        assert began.wait(20)
        figures = threads.submit(sources.engine_at, place)
        until(lambda: figures.done() or len(next(iter(running._SLOTS["ana"].question.parts)).askers) == 2)
        go.set()
        assert figures.result(20) is ana.result(20)


def test_a_source_is_cancelled_as_itself():
    place = joined(3, SLOW["duckdb"])
    with Threads(1) as thread:
        ana = thread.submit(asked, "ana", 1, lambda: sources.engine_at(place))
        started("ana")
        time.sleep(0.1)
        running.cancel("ana")
        with pytest.raises(Cancelled):
            ana.result(20)


def test_nothing_changes_for_who_does_not_ask_through_it():
    assert execute(engine_for("duckdb:///:memory:"), q.Statement("SELECT 1 AS n", {}),
                   lambda con, sql, binds: con.execute(sql, binds).fetchall())[0] == [(1,)]
    assert QUICK
