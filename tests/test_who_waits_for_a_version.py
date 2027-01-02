"""Results kept under a version of the data, and the statements that nobody waits for any more: the two together (``results``,
``running``, docs/design/search-and-request.md)."""

import json
import threading
import time
from datetime import timedelta

import pytest
import yaml

from tests.test_cancel import Threads, _nothing_left, started, until  # noqa: F401  its check after each test
from tests.test_fresh_data import VERSION, data, known, looks  # noqa: F401  fixtures
from yamlboard import board, logs, metrics, results, running, times
from yamlboard import query as q
from yamlboard.engine import Cancelled, LimitedUrl, Workspace
from yamlboard.version_query import look

SQL = "select sum(amount) as n from sales"


@pytest.fixture
def slow(monkeypatch):
    """``board.run``, a reader's and a round's, that lasts until told, or until it is stopped; how many times it ran, was stopped."""
    ran, stopped, go, real = [], [], threading.Event(), board.run

    def run(engine, statement):
        ran.append(statement.sql)
        stop = threading.Event()
        handle = running.Handle(stop.set)
        with running.registered(handle) as alive:
            if alive:
                until(lambda: go.is_set() or stop.is_set())
            if not alive or handle.end():
                stopped.append(statement.sql)
                raise Cancelled
        return real(engine, statement)

    monkeypatch.setattr(board, "run", run)
    yield ran, stopped, go
    go.set()


@pytest.fixture
def ready(data, looks):  # noqa: F811
    """The version is known."""
    return known(data, looks)


def place_of(data):  # noqa: F811
    ws = Workspace.open(data.root)
    return ws.url(ws.reports["sales"])


def reader(data, name, sql=SQL):  # noqa: F811
    with running.slot(name):
        return data.total(sql=sql)


def round_(data, sql=SQL):  # noqa: F811
    place = place_of(data)
    return int(board._Ahead(board.versions_now(place), None).fetch(place, sql, {})["n"][0])


def waiting():
    """Who waits, for all the questions."""
    return sum(len(x.askers) for x in running._OPEN.values())


def test_a_reader_who_leaves_takes_nothing_from_another(ready, slow):
    ran, stopped, go = slow
    with Threads() as threads:
        threads.submit(reader, ready, "ana")
        started("ana")
        bob = threads.submit(reader, ready, "bob")
        until(lambda: waiting() == 2)
        running.cancel("ana")
        time.sleep(0.2)
        go.set()
        assert bob.result(20) == 30 and len(ran) == 1 and not stopped


def test_the_query_stops_with_the_last_reader_and_nothing_of_it_is_kept(ready, slow):
    ran, stopped, go = slow
    kept = dict(board.KEPT._kept)
    with Threads() as threads:
        ana = threads.submit(reader, ready, "ana")
        started("ana")
        bob = threads.submit(reader, ready, "bob")
        until(lambda: waiting() == 2)
        running.cancel("ana")
        running.cancel("bob")
        for one in (ana, bob):
            with pytest.raises(Cancelled):
                one.result(20)
    assert len(ran) == len(stopped) == 1 and board.KEPT._kept == kept and not board.KEPT._runs
    go.set()
    assert reader(ready, "ana") == 30 and len(ran) == 2


def test_who_refreshed_leaves_the_query_before(ready, slow, monkeypatch):
    """It is for the same result, but they wait for the new one alone: the older one stops."""
    ran, stopped, go = slow
    with Threads() as threads:
        ana = threads.submit(reader, ready, "ana")
        started("ana")
        board.st.session_state[board.CLICKED] = time.time_ns()
        again = threads.submit(reader, ready, "ana again")
        until(lambda: len(ran) == 2)
        running.cancel("ana")
        with pytest.raises(Cancelled):
            ana.result(20)
        go.set()
        assert again.result(20) == 30 and len(stopped) == 1


def test_one_who_arrives_as_it_is_stopped_has_the_rows(ready, slow):
    """They wait for the query that is being stopped for the one before them: it is made again for them."""
    ran, _stopped, go = slow
    for i in range(30):
        ran.clear()
        go.clear()
        sql = f"select sum(amount) + {i} as n from sales"
        with Threads() as threads:
            ana = threads.submit(reader, ready, "ana", sql)
            started("ana")
            if i % 2:
                running.cancel("ana")
                bob = threads.submit(reader, ready, "bob", sql)
            else:
                bob = threads.submit(reader, ready, "bob", sql)
                running.cancel("ana")
            until(lambda bob=bob: bob.done() or ("bob" in running._SLOTS and running._SLOTS["bob"].question.running) or len(ran) == 1)
            go.set()
            assert bob.result(20) == 30 + i
            try:
                ana.result(20)
            except Cancelled:
                assert len(ran) == 2


def test_one_who_waited_for_a_stopped_query_runs_it_again(ready, slow, monkeypatch):
    """The same, sure to happen: the stop is not heeded before the second one waits."""
    ran, stopped, go = slow
    heeds, told, own = threading.Event(), [], results._own
    monkeypatch.setattr(results, "_own", lambda e: told.append(1) or own(e))  # who made it, and who waited
    send = running._send
    monkeypatch.setattr(running, "_send", lambda h: threading.Thread(target=lambda: (heeds.wait(20), send(h)), daemon=True).start())
    with Threads() as threads:
        ana = threads.submit(reader, ready, "ana")
        started("ana")
        running.cancel("ana")
        bob = threads.submit(reader, ready, "bob")
        until(lambda: waiting() == 1)
        time.sleep(0.2)  # it waits in the store
        heeds.set()
        with pytest.raises(Cancelled):
            ana.result(20)
        until(lambda: len(ran) == 2)
        go.set()
        assert bob.result(20) == 30 and len(stopped) == 1 and len(told) == 2


# --- what is read ahead -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["reader", "round"])
def test_a_round_is_one_who_waits(ready, slow, first):
    ran, stopped, go = slow
    with Threads() as threads:
        if first == "reader":
            threads.submit(reader, ready, "ana")
            started("ana")
            ahead = threads.submit(round_, ready)
        else:
            ahead = threads.submit(round_, ready)
            until(lambda: ran)
            threads.submit(reader, ready, "ana")
        until(lambda: waiting() == 2)
        running.cancel("ana")
        time.sleep(0.2)
        go.set()
        assert ahead.result(20) == 30 and len(ran) == 1 and not stopped
    assert reader(ready, "bob") == 30 and len(ran) == 1, "it was kept for who opens the page"


def test_a_round_lets_the_readers_go_first_until_one_asks_the_same(ready, slow):
    ran, stopped, go = slow
    with Threads() as threads:
        threads.submit(reader, ready, "ana", "select 1 as n")
        started("ana")
        ahead = threads.submit(round_, ready)
        time.sleep(0.2)
        assert len(ran) == 1
        threads.submit(reader, ready, "bob")
        until(lambda: waiting() == 3)
        running.cancel("bob")
        time.sleep(0.2)
        go.set()
        assert ahead.result(20) == 30 and len(ran) == 2 and not stopped


def test_a_round_that_comes_as_the_readers_query_is_stopped_reads_it(ready, slow):
    ran, _stopped, go = slow
    with Threads() as threads:
        threads.submit(reader, ready, "ana")
        started("ana")
        running.cancel("ana")
        ahead = threads.submit(round_, ready)
        until(lambda: len(ran) == 2 or ahead.done())
        go.set()
        assert ahead.result(20) == 30


def test_a_reader_stops_neither_a_look_nor_a_round(ready, monkeypatch):
    """Nor is one written down as cancelled. On the database itself: the reader left before it was sent."""
    lines, counted = [], []
    monkeypatch.setattr(logs.logging.getLogger("yamlboard"), "handle", lambda r: lines.append(r.getMessage()))
    monkeypatch.setattr(metrics, "ran", lambda seconds, outcome="ok", *a: counted.append(outcome))
    place = place_of(ready)
    with running.slot("ana"), running.asking("k"):
        running.cancel("ana")
        assert running.unwanted()
        [row] = look(place, VERSION["sql"], lambda sent: None)
        assert dict(row)["id"] == 1
    assert round_(ready) == 30
    assert counted == ["ok"] and not any("cancelled" in x or "dropped" in x for x in lines)


# --- a list that is searched --------------------------------------------------------------------------------------------

LIST = "select region from sales where region like :t"


def searched(place, text="N%", ttl=None, **more):
    return board.search(place, LIST, {"t": text}, "region", ttl, **more)["region"].tolist()


@pytest.fixture
def asked(monkeypatch):
    out, real = [], board.run
    monkeypatch.setattr(board, "run", lambda engine, statement: out.append(statement) or real(engine, statement))
    return out


def test_a_search_is_kept_until_the_data_changes(ready, looks, asked):  # noqa: F811
    place = place_of(ready)
    assert searched(place) == searched(place) == ["North"] and len(asked) == 1
    assert searched(place, "S%") == ["South"] and len(asked) == 2, "what is typed, as what the reader may see, is in the key"
    ready.write("insert into sales values ('Nord', 1)", "insert into loads values (9, '2026-12-30 15:00:00')")
    looks.pass_()
    assert sorted(searched(place)) == ["Nord", "North"] and len(asked) == 3


def test_the_columns_of_a_list_are_kept_as_its_report_is(ready):
    from yamlboard import choices
    from yamlboard.schema import parse_report

    report = parse_report(yaml.safe_dump({"id": "r", "title": "r", "datasource": "d", "sql": "select 1 as a", "cache": "1d", "result_columns": [
        {"name": "a", "filterable": True, "choices": {"sql": "select 1 as a", "value": "a", "search": {"a": "anywhere"}}}]}))
    assert choices.listing(report, report.fields[0]).cache == 86400


def test_a_search_does_not_take_a_reports_result(ready, asked):
    """Each has its own: one is stopped at 5 seconds, and its run is logged as a search."""
    place = place_of(ready)
    searched(place)
    board.fetch(place, LIST, {"t": "N%"})
    assert len(asked) == 2


def test_a_shorter_limit_keeps_what_the_address_carries():
    url = LimitedUrl("duckdb://", 60, "v", ("w",), "Europe/Paris", True)
    less = LimitedUrl.within(url, 5)
    assert less == url and vars(less) == vars(url) | {"timeout": 5}
    assert LimitedUrl.within(LimitedUrl("duckdb://", 3), 5).timeout == 3 and LimitedUrl.within("duckdb://", 5).timeout == 5


def elsewhere(data, monkeypatch, more, **report):  # noqa: F811
    """Where a list of the report is read, on another datasource."""
    (data.root / "datasources.yml").write_text(yaml.safe_dump({
        "default": {"url": f"duckdb:///{data.file}", "version": VERSION}, "lists": {"url": f"duckdb:///{data.file}", **more}}))
    data.report("sales", cache="1d", **report)
    ws = Workspace.open(data.root)
    monkeypatch.setattr(board, "workspace", lambda: ws)
    return ws.reports["sales"], board.listed(ws.reports["sales"], "lists")


def test_a_list_elsewhere_follows_its_own_datasource(ready, looks, asked, monkeypatch):  # noqa: F811
    """The report's version says nothing of it."""
    report, place = elsewhere(ready, monkeypatch, {"version": {**VERSION, "sql": "select count(*) as n from loads"}, "timeout": "40s"}, version={"sql": "select 1 as v"})
    assert [v.name for v in place.watched] == ["lists"] and place.timeout == 40
    searched(place, ttl=report.cache, datasource="lists")
    looks.pass_()
    searched(place, ttl=report.cache, datasource="lists")
    searched(place, ttl=report.cache, datasource="lists")
    assert len(asked) == 2
    ready.load(3)
    looks.pass_()
    searched(place, ttl=report.cache, datasource="lists")
    assert len(asked) == 3


def test_a_list_elsewhere_without_a_version_is_not_kept_for_the_versions_time(ready, asked, monkeypatch):
    report, place = elsewhere(ready, monkeypatch, {})
    searched(place, ttl=report.cache, datasource="lists")
    now = time.time
    monkeypatch.setattr(time, "time", lambda: now() + 601)
    searched(place, ttl=report.cache, datasource="lists")
    assert report.cache == 86400 and len(asked) == 2
    report, place = elsewhere(ready, monkeypatch, {}, version="off")
    searched(place, ttl=report.cache, datasource="lists")
    monkeypatch.setattr(time, "time", lambda: now() + 1802)
    searched(place, ttl=report.cache, datasource="lists")
    assert len(asked) == 3, "without a version, the report's `cache` is what it says"


# --- now, as the page holds it ------------------------------------------------------------------------------------------


def test_a_search_that_reruns_alone_has_the_periods_of_its_page(ready, looks, asked, rerun_fragment, monkeypatch):  # noqa: F811
    """A list without SQL is the report's own rows, in the period that the reader chose: two minutes later, the same search is the same."""
    from streamlit.testing.v1 import AppTest

    from tests.test_prepare import APP

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(ready.root))
    ready.report("own", sql="select region, amount, now()::timestamp - interval 90 second as seen from sales", view={
        "rows": ["region"], "filters": [{"field": "seen", "op": "period", "values": ["last_hour"]}]}, result_columns=[
            {"name": "region", "groupable_rows": True, "filterable": True, "choices": {"min_length": 1}},
            {"name": "amount", "type": "integer", "measures": ["sum"]}, {"name": "seen", "type": "timestamp", "filterable": True}])
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["report"] = "own"
    at.run()
    at.selectbox(key="own:new_field").set_value("region").run()
    at.text_input(key="own:new:region:search").set_value("nor").run()
    assert not at.exception and not at.error
    searches = [s for s in asked if any(k.startswith(q.SEARCH_BIND) for k in s.binds)]
    assert len(searches) == 1
    asked.clear()
    real = times.now
    monkeypatch.setattr(times, "now", lambda zone=None: real(zone) + timedelta(minutes=2))
    fragments = getattr(getattr(at, "_fragment_storage", None), "_fragments", {})
    for i in range(len(fragments) or 1):  # the box's is one of them; with none kept, `rerun_fragment` skips
        rerun_fragment(at, i)
        assert not at.exception
    assert not [s.sql for s in asked if any(k.startswith(q.SEARCH_BIND) for k in s.binds)], json.dumps([str(s.binds) for s in asked])
