"""A statement nobody waits for any more is stopped, and only that one (``running``, ``engine._cancellable``)."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.conftest import db_url
from tests.test_timeout import QUICK, SLOW, _connection
from yamlboard import audit, board, logs, metrics, running, sources
from yamlboard import query as q
from yamlboard.dialects import DIALECTS, for_name
from yamlboard.engine import DB_ERRORS, Cancelled, LimitedUrl, TimeLimit, engine_for, execute, reader_text, run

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
        with ThreadPoolExecutor(1) as other:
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
            waits.result()
    assert not running.cancel("ana"), "nobody there"


def test_a_slot_shows_one_result_and_leaves_the_one_before():
    stopped = threading.Event()
    with ThreadPoolExecutor(2) as threads:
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
        assert old.result()


def test_without_a_slot_nobody_s_click_stops_it():
    """A result prepared ahead, or a command's: a reader who waits for it and leaves takes nothing away."""
    stopped = threading.Event()
    with running.asking("same"), running.registered(running.Handle(stopped.set)):
        with ThreadPoolExecutor(1) as other:
            other.submit(asked, "ana", "same", lambda: running.cancel("ana")).result()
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


# --- the databases ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", STOPPED)
def test_a_cancelled_statement_stops_and_the_connection_is_not_used_again(name, tmp_path, caplog, monkeypatch):
    counted = []
    monkeypatch.setattr(metrics, "ran", lambda seconds, outcome="ok": counted.append(outcome))
    caplog.set_level("INFO", "yamlboard")
    engine = engine_for(LimitedUrl(url(name, tmp_path), 290))  # a pool of its own: one connection in it
    before = _connection(engine)
    with ThreadPoolExecutor(1) as thread:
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
    with ThreadPoolExecutor(3) as threads:
        others = [threads.submit(bob) for _ in range(2)]
        try:
            for i in range(300):
                ana = threads.submit(asked, "ana", i, lambda: run(engine, q.Statement("SELECT 2 AS n", {})))
                end = time.perf_counter() + (i % 30) * 0.0001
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


def test_a_time_limit_is_still_told(tmp_path):
    engine = engine_for(LimitedUrl(url("sqlite", tmp_path), 1))
    with pytest.raises(TimeLimit):
        asked("ana", "k", lambda: run(engine, q.Statement(SLOW["sqlite"], {})))


def test_one_that_waits_for_the_file_does_not_start(tmp_path, caplog):
    """A DuckDB file's statements run one at a time."""
    caplog.set_level("INFO", "yamlboard")
    engine = engine_for(f"duckdb:///{tmp_path / 'f.duckdb'}")
    with ThreadPoolExecutor(2) as threads:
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
    with ThreadPoolExecutor(2) as threads:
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
        with ThreadPoolExecutor(2) as threads:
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
        with ThreadPoolExecutor(1) as thread:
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

    with ThreadPoolExecutor(3) as threads:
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


def test_a_source_is_cancelled_as_itself():
    place = joined(3, SLOW["duckdb"])
    with ThreadPoolExecutor(1) as thread:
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
