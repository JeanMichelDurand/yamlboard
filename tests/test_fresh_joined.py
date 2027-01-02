"""A report that joins several datasources, under the versions of their data (``sources.engine_at``, docs/design/fresh-data.md)."""

import itertools
import sqlite3
import threading
import time
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
import yaml

from tests.conftest import db_url
from tests.test_cancel import Threads, started, until
from tests.test_fresh_data import VERSION, Data, looks  # noqa: F401  a fixture
from yamlboard import board, cli, prepare, running, sources
from yamlboard import query as q
from yamlboard.engine import Cancelled, LimitedUrl, VersionQuery, Workspace, all_watched, engine_for, watched_by
from yamlboard.on_request import Ask, NotRun
from yamlboard.results import Results
from yamlboard.schema import NO_VERSION, Report
from yamlboard.sources import SERVES

STOCK = {"sql": "select max(batch) as batch from stock", "every": "1s"}
SQL = "select sum(amount) as n, sum(units) as u from ({}) r"
JOIN = "select s.region, s.amount, t.units from s join t using (region)"


class Joined(Data):
    """Sales in DuckDB, whose datasource has a version, and a stock in SQLite, whose source has one."""

    def __init__(self, root):
        self.stock_file = root.parent / "stock.sqlite"
        with sqlite3.connect(self.stock_file) as con:
            con.execute("create table stock (region text, units integer, batch integer)")
        super().__init__(root)
        self.stock(1)
        self.both()

    def stock(self, units):
        with sqlite3.connect(self.stock_file) as con:
            [batch] = con.execute("select coalesce(max(batch), 0) + 1 from stock").fetchone()
            con.execute("delete from stock")
            con.executemany("insert into stock values (?, ?, ?)", [("North", units, batch), ("South", units, batch)])

    def both(self, s=None, t=None, where="", shop=None, **more):
        (self.root / "datasources.yml").write_text(yaml.safe_dump({
            "default": {"url": f"duckdb:///{self.file}", "version": VERSION}, "shop": {"url": f"sqlite:///{self.stock_file}", **(shop or {})}}))
        self.report("sales", sql=JOIN, view={"rows": ["region"]}, **{"cache": "1d", "sources": {
            "s": {"datasource": "default", "sql": f"select region, amount from sales {where}", **(s or {})},
            "t": {"datasource": "shop", "sql": "select region, units from stock", **({"version": STOCK} if t is None else t)}}, **more})

    def place(self, **params):
        ws = Workspace.open(self.root)
        return q.place(ws.reports["sales"], ws.url(ws.reports["sales"]), params)

    def read(self, sql=SQL, binds=None, **params):
        ws = Workspace.open(self.root)
        return board.fetch(self.place(**params), sql.format(JOIN), binds or {}, ws.reports["sales"].cache)

    def both_totals(self, **more):
        [(n, u)] = self.read(**more).itertuples(index=False)
        return int(n), int(u)


@pytest.fixture
def clock(monkeypatch, midday):
    """The machine's time and the store's, which the test moves together."""
    ahead, real, real_ns, mono = [0.0], time.time, time.time_ns, time.monotonic
    monkeypatch.setattr(time, "time", lambda: real() + ahead[0])
    monkeypatch.setattr(time, "time_ns", lambda: real_ns() + int(ahead[0] * 10**9))
    return SimpleNamespace(later=lambda s: ahead.__setitem__(0, ahead[0] + s), mono=lambda: mono() + ahead[0])


@pytest.fixture
def data(tmp_path, monkeypatch, looks, clock):  # noqa: F811
    monkeypatch.setattr(board.st, "session_state", {})
    monkeypatch.setattr(board, "KEPT", Results(10**6, clock.mono))
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.st.cache_data.clear()
    sources.forget()
    made = Joined(tmp_path / "reports")
    yield made
    board.st.cache_data.clear()
    sources.forget()


@pytest.fixture
def loads(monkeypatch):
    """The sources loaded, in order."""
    out, real = [], sources._load_source
    monkeypatch.setattr(sources, "_load_source", lambda s, notes: out.append(s.name) or real(s, notes))
    return out


def known(data, looks, loads):  # noqa: F811
    """The versions are known, and what was loaded before them is out of the way."""
    data.read()
    looks.pass_()
    data.read()
    loads.clear()


# --- the rows -----------------------------------------------------------------------------------------------------------


def test_the_rows_are_loaded_again_when_either_changes(data, looks, loads, clock):  # noqa: F811
    known(data, looks, loads)
    clock.later(3600)
    looks.pass_()
    assert data.both_totals() == (30, 2) and not loads, "an hour later, nothing changed"
    data.load(100)
    looks.pass_()
    assert data.both_totals() == (300, 2) and loads == ["s", "t"]
    data.stock(7)
    looks.pass_()
    assert data.both_totals() == (300, 14) and loads == ["s", "t"] * 2
    assert data.both_totals() == (300, 14) and len(loads) == 4


def test_all_the_results_of_a_page_are_made_from_one_load(data, looks, loads):  # noqa: F811
    known(data, looks, loads)
    data.load(100)
    looks.pass_()
    for i in range(3):
        assert int(data.read(sql=f"select sum(amount) + {i} as n from ({{}}) r")["n"][0]) == 300 + i
    assert loads == ["s", "t"]


def test_the_cache_ends_the_rows_and_all_that_was_made_from_them(data, looks, loads, clock):  # noqa: F811
    """A result made late from rows loaded early is as old as they are."""
    data.both(cache="10m")
    known(data, looks, loads)
    late = "select sum(amount) + 1 as n from ({}) r"
    clock.later(500)
    looks.pass_()
    data.read(sql=late)
    assert not loads
    clock.later(200)
    looks.pass_()
    data.read(sql=late)
    assert loads == ["s", "t"]


def test_one_without_a_version_goes_by_time_and_the_whole_with_it(data, looks, loads, clock):  # noqa: F811
    data.both(t={})
    known(data, looks, loads)
    clock.later(60)
    looks.pass_()
    data.load(100)
    looks.pass_()
    assert data.both_totals() == (300, 2) and loads == ["s", "t"], "the version of the other one still counts"
    data.stock(7)
    clock.later(601)
    looks.pass_()
    assert data.both_totals() == (300, 14), "10 minutes, not the day written for the version's sake"
    assert "versions" not in data.read().attrs, "the page does not say that no newer data is there"


def test_an_unknown_version_goes_by_time(data, looks, loads, clock):  # noqa: F811
    known(data, looks, loads)
    data.both(t={"version": {"sql": "select nothing from stock", "every": "1s"}})
    data.read()
    looks.pass_()
    data.read()
    data.stock(9)
    clock.later(1201)
    looks.pass_()
    assert data.both_totals() == (30, 18)


def test_the_refresh_button_loads_again_for_all(data, looks, loads, monkeypatch):  # noqa: F811
    known(data, looks, loads)
    ana, bob = {board.CLICKED: time.time_ns()}, {}
    monkeypatch.setattr(board.st, "session_state", ana)
    first = data.read().attrs["run_id"]
    assert loads == ["s", "t"]
    data.read(sql="select count(*) as n from ({}) r")
    assert loads == ["s", "t"], "her other chart has the same rows"
    monkeypatch.setattr(board.st, "session_state", bob)
    assert data.read().attrs["run_id"] == first and loads == ["s", "t"]


def test_the_rows_of_an_older_version_are_let_go(data, looks, loads, clock):  # noqa: F811
    known(data, looks, loads)
    for amount in (100, 200, 300):
        data.load(amount)
        clock.later(SERVES + 1)
        looks.pass_()
        data.read()
    clock.later(SERVES + 1)
    data.read(sql="select count(*) as n from ({}) r")
    assert len([x for x in sources._LOADS.values() if x.numbers]) == 1


def test_a_page_that_began_before_keeps_nothing_under_its_version(data, looks, loads, clock):  # noqa: F811
    """Its number is the older one: what it loads now serves it, and is not there for a day."""
    known(data, looks, loads)
    place, old = data.place(), tuple((v, k.number) for v, k in board.versions_now(data.place()).items())
    data.load(100)
    looks.pass_()
    data.read()
    sources.engine_at(board._under(place, dict(old), 86400, time.time_ns()))
    [late] = [x for x in sources._LOADS.values() if x.numbers == dict(old)]
    assert late.until - time.time() <= SERVES


def test_readers_with_other_values_never_share_rows(data, looks, loads):  # noqa: F811
    data.both(where="where region in (:reader_regions)")
    for _ in range(2):
        north = data.both_totals(reader_regions=q.ReaderValues(("North",)))
        looks.pass_()
    loads.clear()
    assert north == (10, 1) and data.both_totals(reader_regions=q.ReaderValues(("South",))) == (20, 1) and loads == ["s", "t"]
    assert data.both_totals(reader_regions=q.ReaderValues(("North",))) == (10, 1) and loads == ["s", "t"]


def test_two_urls_of_one_text_are_two_questions(data, looks, monkeypatch, tmp_path):  # noqa: F811
    """A ``${file:}`` can change under a board that runs."""
    place = data.place()
    monkeypatch.setenv("YB_FILE", str(data.stock_file))
    hidden = q.Joined((q.SourceQuery("t", "shop", LimitedUrl("sqlite:///${YB_FILE}"), "select 1 as n", (), (), 9),))
    first = board._result_key(board._fetch, hidden, "select 1", {})
    monkeypatch.setenv("YB_FILE", str(tmp_path / "other.sqlite"))
    assert board._result_key(board._fetch, hidden, "select 1", {}) != first
    assert board._result_key(board._fetch, place, "select 1", {}) == board._result_key(board._fetch, data.place(), "select 1", {})


def test_a_reader_who_leaves_takes_nothing_from_another(data, looks, loads, monkeypatch):  # noqa: F811
    """Two charts of two pages, on the same rows."""
    known(data, looks, loads)
    data.load(100)
    looks.pass_()
    go, real = threading.Event(), sources._load_source

    def load(s, notes):
        stop = threading.Event()
        handle = running.Handle(stop.set)
        with running.registered(handle):
            until(lambda: go.is_set() or stop.is_set())
            if handle.end():
                raise Cancelled
        return real(s, notes)

    def reader(name, sql):
        with running.slot(name):
            return int(data.read(sql=sql)["n"][0])

    monkeypatch.setattr(sources, "_load_source", load)
    with Threads() as threads:
        ana = threads.submit(reader, "ana", "select sum(amount) as n from ({}) r")
        started("ana")
        bob = threads.submit(reader, "bob", "select count(*) as n from ({}) r")
        until(lambda: "bob" in running._SLOTS and running._SLOTS["bob"].question.parts)
        running.cancel("ana")
        time.sleep(0.1)
        go.set()
        assert bob.result(20) == 2
        with pytest.raises(Cancelled):
            ana.result(20)


@pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.db(n)) for n in ("postgres", "mariadb")])
def test_with_a_server(name, data, looks, loads):  # noqa: F811
    url = db_url(name)

    def write(*statements):
        with engine_for(url).connect() as con:
            for s in statements:
                con.exec_driver_sql(s)
            con.commit()

    write("drop table if exists yb_joined", "create table yb_joined (region varchar(20), units integer)", "insert into yb_joined values ('North', 1), ('South', 1)")
    try:
        data.both(t={"sql": "select region, units from yb_joined", "version": {"sql": "select count(*) as n, sum(units) as u from yb_joined", "every": "1s"}},
                  shop={"url": url, "timeout": "10s"})
        known(data, looks, loads)
        assert data.both_totals() == (30, 2) and not loads
        write("update yb_joined set units = 5")
        looks.pass_()
        assert data.both_totals() == (30, 10) and loads == ["s", "t"]
    finally:
        write("drop table yb_joined")


# --- what the page says, and its periods ---------------------------------------------------------------------------------


def test_the_age_is_the_oldest_of_all(monkeypatch):
    at = lambda text: pd.Timestamp(text, tz="UTC").timestamp()
    ages = {1: datetime(2026, 12, 30, 14, 30), 2: datetime(2026, 12, 30, 9, tzinfo=timezone.utc), 3: None, 4: date(2026, 12, 30), 5: date(2026, 12, 31)}
    monkeypatch.setattr(board, "VERSIONS", SimpleNamespace(standing=lambda n: SimpleNamespace(
        at=at("2026-12-30 16:05"), newer=False, data_at=ages[n])))

    def said(versions):
        df = pd.DataFrame()
        df.attrs |= {"read_at": at("2026-12-30 15:00"), "versions": versions}
        return board.as_of(df)

    assert "data of" in said([[1], [2]]) and "09:00" in said([[1], [2]])
    assert "data of" not in said([[1], [3]]), "the age of one is not that of all"
    assert "14:30" in said([[1, 3]]), "two versions of one datasource"
    assert "data of 2026-12-30," in said([[1], [4]]) and "14:30" in said([[5], [1]]), "a day is as old as its first instant"


def test_now_is_held_when_all_have_a_version(data, looks, loads):  # noqa: F811
    known(data, looks, loads)
    ws = Workspace.open(data.root)
    url = ws.url(ws.reports["sales"])
    assert all_watched(url) and board.stands_at(url, 86400) is not None
    data.both(t={})
    ws = Workspace.open(data.root)
    url = ws.url(ws.reports["sales"])
    board.st.session_state.clear()
    assert not all_watched(url) and board.stands_at(url, 86400) is None


# --- which versions ------------------------------------------------------------------------------------------------------


def names(data):
    ws = Workspace.open(data.root)
    return [(str(url).partition(":")[0], v.name) for url, v in watched_by(ws.url(ws.reports["sales"]))]


def test_each_source_has_its_own_beside_its_datasources(data):
    assert names(data) == [("duckdb", "default"), ("sqlite", "shop/sales/t")]
    data.both(s={"version": {"sql": "select 1 as v"}})
    assert names(data) == [("duckdb", "default"), ("duckdb", "default/sales/s"), ("sqlite", "shop/sales/t")]
    data.both(s={"version": "off"})
    assert names(data) == [("sqlite", "shop/sales/t")]
    data.both(version="off")
    assert names(data) == []


def test_shared_sources_have_theirs(data):
    (data.root / "snippets").mkdir()
    (data.root / "snippets" / "sources.yml").write_text(yaml.safe_dump({
        "s": {"datasource": "default", "sql": "select region, amount from sales", "version": "off"},
        "t": {"datasource": "shop", "sql": "select region, units from stock", "version": STOCK}}))
    data.report("sales", sql=JOIN, sources="shared", view={"rows": ["region"]})
    assert names(data) == [("sqlite", "shop/sales/t")]


def test_a_source_is_read_back_from_its_json(data):
    data.both(s={"version": "off"})
    report = Workspace.open(data.root).reports["sales"]
    again = Report.model_validate_json(report.model_dump_json())
    assert again.sources == report.sources and again.sources["s"].version == NO_VERSION


def test_a_list_follows_its_own_datasource(data):
    """The report's ``cache`` is that of its versions: a list with none has the board's."""
    ws = Workspace.open(data.root)
    assert ws.list_url(ws.reports["sales"], "shop").brief
    assert [v.name for v in ws.list_url(ws.reports["sales"], "default").watched] == ["default"]


@pytest.mark.parametrize(("more", "code", "said"), [
    ({"t": {"version": {"sql": "select 1 as v; select 2 as v"}}}, 1, "report 'sales': sources.t.version.sql: "),
    ({"t": {"version": {"sql": "select :x as v"}}}, 1, "it takes no parameter"),
    ({"t": {"version": 3}}, 1, "the query that says the version, or `off`"),
    ({"t": {"version": STOCK, "sql": "select region, units from stock where current_date > ''"}}, 0, "sources.t.sql reads the clock"),
    ({"t": {"sql": "select region, units from stock where current_date > ''"}}, 0, ""),
    ({"version": {"sql": "select 1 as v"}}, 1, "write it in each source")])
def test_validate(data, capsys, more, code, said):
    data.both(**more)
    assert cli.main(["validate", str(data.root)]) == code
    found = capsys.readouterr()
    assert said in found.out + found.err, found
    assert said or "reads the clock" not in found.err, "without a version, its cache says how long"


def test_validate_says_when_the_cache_is_not_what_readers_get(data, capsys):
    def said(**more):
        data.both(**more)
        assert cli.main(["validate", str(data.root)]) == 0
        return "its source 't' has no `version`, so its `cache` is not what readers get" in capsys.readouterr().err

    assert said(t={}) and said(t={"version": "off"})
    assert not said() and not said(t={}, cache="10m") and not said(t={}, version="off"), "each has one, or the cache is what it says"


def test_an_api_has_none(data, capsys):
    data.both(t={"sql": None, "request": {"path": "/x", "fields": {"region": "r"}}, "version": STOCK})
    assert cli.main(["validate", str(data.root)]) == 1
    assert "an API has none" in capsys.readouterr().err


def test_check_asks_each_once(data, capsys):
    data.both(t={"version": {"sql": "select region as v from stock"}})
    assert cli.main(["check", str(data.root)]) == 1
    assert "report 'sales': sources.t.version" in capsys.readouterr().err


# --- read ahead ---------------------------------------------------------------------------------------------------------


def test_one_query_at_a_time_on_each_database_and_nothing_held_while_waiting():
    turns, place = board._Turns(), lambda *urls: {u: LimitedUrl(u, watched=(VersionQuery("v", "select 1", 1),)) for u in urls}
    a, b = "sqlite:///a", "sqlite:///b"
    order, hangs = [], threading.Event()

    def reads(name, *urls, until_=None):
        with turns.on(place(*urls)):
            order.append(name)
            assert until_ is None or until_.wait(20)

    with Threads() as threads:
        threads.submit(lambda: reads("a hangs", a, until_=hangs))
        until(lambda: order == ["a hangs"])
        joined = threads.submit(reads, "both", a, b)
        time.sleep(0.1)
        threads.submit(reads, "b", b).result(20)
        assert order == ["a hangs", "b"] and not joined.done()
        hangs.set()
        joined.result(20)


def urls(*names):
    return {n: LimitedUrl(f"sqlite:///{n}") for n in names}


@pytest.fixture
def pages():
    """``pages(turns, name, seconds)``: a thread that reads pages of one database without end; how many it read, and when."""
    stop, threads, read = threading.Event(), [], {}

    def start(turns, name, seconds):
        def work():
            while not stop.is_set():
                with turns.on(urls(name)):
                    read.setdefault(name, []).append(time.monotonic())
                    time.sleep(seconds)

        threads.append(threading.Thread(target=work, daemon=True))
        threads[-1].start()
        return read

    yield start
    stop.set()
    for t in threads:
        t.join(10)


def test_a_joined_page_has_its_turn_between_pages_that_never_end(pages):
    """The pages of a and those of b overlap: the two are never free at one time by themselves."""
    turns = board._Turns()
    pages(turns, "a", 0.05)
    time.sleep(0.025)
    read = pages(turns, "b", 0.05)
    time.sleep(0.1)

    def both():
        before = {k: len(v) for k, v in read.items()}
        with turns.on(urls("a", "b")):
            return max(len(read[k]) - before[k] for k in read)

    with Threads() as threads:
        for _ in range(5):
            assert threads.submit(both).result(5) <= 2 * turns.PASSED + 1, "passed a few times"


def test_one_that_waits_for_a_database_that_hangs_holds_nobody(pages, monkeypatch):
    monkeypatch.setattr(board._Turns, "PATIENT", 0.3)
    turns, hangs, order = board._Turns(), threading.Event(), []

    def both():
        with turns.on(urls("a", "b")):
            order.append("both")

    def hung():
        with turns.on(urls("a")):
            hangs.wait(20)

    with Threads() as threads:
        threads.submit(hung)
        until(lambda: turns._taken)
        threads.submit(both)
        until(lambda: turns._waiting)
        read = pages(turns, "b", 0.01)
        time.sleep(2.5)
        at = read["b"]
        assert max(b - a for a, b in itertools.pairwise(at)) < 1.6, "a pause once, not for as long as it hangs"
        assert at[-1] - at[0] > 2 and len([x for x in at if x > at[-1] - 1]) > 30 and not order
        hangs.set()
        until(lambda: order)


def test_who_asked_first_goes_first():
    turns, order, go = board._Turns(), [], threading.Event()
    first, second = (board._Turn(frozenset(x)) for x in ([b"a"], [b"a", b"b"]))
    turns._waiting = [first, second]
    assert turns._first(first) and not turns._first(second), "both could go: whichever thread wakes first"
    turns._waiting = []

    def reads(name, *where):
        with turns.on(urls(*where)):
            order.append(name)

    def holds():
        with turns.on(urls("a")):
            go.wait(20)

    with Threads() as threads:
        threads.submit(holds)
        until(lambda: turns._taken)
        for i, where in enumerate([("a",), ("a", "b"), ("a",), ("a",)], 1):
            threads.submit(reads, i, *where)
            until(lambda i=i: len(turns._waiting) == i)
        reads("apart", "c")
        go.set()
        until(lambda: len(order) == 5)
    assert order == ["apart", 1, 2, 3, 4]


def test_a_reader_s_load_goes_first_on_each_of_its_databases(data):
    place = data.place()
    alone = str(next(s.url for s in place.sources if s.name == "t"))
    with board.READERS.asking(place):
        start = time.perf_counter()
        board.READERS.first(alone, 0.2)
        assert time.perf_counter() - start >= 0.19
    board.READERS.first(alone, 5)
    assert time.perf_counter() - start < 2


def test_the_rounds_name_all_that_is_read(data):
    ws = Workspace.open(data.root)
    assert prepare._on(ws.reports["sales"]) == "default + shop"


# --- run on request -----------------------------------------------------------------------------------------------------


@pytest.fixture
def asked(data, looks):  # noqa: F811
    """``asked(found)`` reads it as a page where *Run* was pressed; ``only``: as one where it was not."""
    def read(found, only=False, sql=SQL, **params):
        ws = Workspace.open(data.root)
        made = board.fetch(data.place(**params), sql.format(JOIN), {}, ws.reports["sales"].cache, Ask("sales", "a", found, {}, only))
        return made
    return read


def test_on_request_follows_the_data_of_both_and_runs_nothing_by_itself(data, looks, loads, asked):  # noqa: F811
    known(data, looks, loads)
    sources.forget()
    with pytest.raises(NotRun):
        asked({}, only=True)
    assert not loads
    mine = {}
    first = asked(mine)
    assert first.u[0] == 2 and sorted(loads) == ["s", "t"] and not board.newer(first)
    assert board.as_of(first)
    data.stock(5)
    looks.pass_()
    data.read()  # another page, which learns of it
    loads.clear()
    still = asked(mine, only=True)
    assert still.u[0] == 2 and board.newer(still) and not loads, "theirs stays, and is told to be older"
    with pytest.raises(NotRun):
        asked({}, only=True)
    assert asked({}).u[0] == 10, "who presses Run has the new rows"


def test_on_request_readers_with_other_values_never_share_rows(data, looks, loads, asked):  # noqa: F811
    data.both(where="where region in (:reader_regions)")
    north, south = ({"reader_regions": q.ReaderValues((r,))} for r in ("North", "South"))
    for _ in range(2):
        assert asked({}, **north).n[0] == 10
        looks.pass_()
    theirs = {}
    asked(theirs, **north)
    with pytest.raises(NotRun):
        asked(theirs, only=True, **south)  # even in the same tab
    assert asked({}, **south).n[0] == 20 and asked({}, only=True, **north).n[0] == 10


def test_on_request_one_without_a_version_goes_by_time(data, looks, loads, clock, asked):  # noqa: F811
    data.both(t={})
    known(data, looks, loads)
    mine = {}
    assert not board.newer(asked(mine))
    clock.later(601)  # the board's --cache-ttl, whatever ``cache: 1d`` says
    with pytest.raises(NotRun):
        asked(mine, only=True)


def test_on_request_a_load_longer_than_the_cache_is_not_over_on_arrival(data, looks, loads, clock, asked, monkeypatch):  # noqa: F811
    data.both(cache="5m")
    known(data, looks, loads)
    sources.forget()
    real = sources._load_source
    monkeypatch.setattr(sources, "_load_source", lambda s, notes: clock.later(200) or real(s, notes))
    mine = {}
    asked(mine)
    assert len(loads) == 2 and asked(mine, only=True).n[0] == 30
    clock.later(301)
    with pytest.raises(NotRun):
        asked(mine, only=True)


def test_on_request_rows_loaded_before_are_as_old_as_they_are(data, looks, loads, clock, asked):  # noqa: F811
    data.both(cache="5m")
    known(data, looks, loads)
    sources.forget()
    asked({})
    clock.later(200)
    mine = {}
    asked(mine, sql="select max(units) as u from ({}) r")
    assert sorted(loads) == ["s", "t"], "made from the rows that are there"
    clock.later(101)
    with pytest.raises(NotRun):
        asked(mine, only=True, sql="select max(units) as u from ({}) r")


@pytest.mark.parametrize("version", [True, False])
@pytest.mark.parametrize("seconds", [200, 20], ids=["longer than the cache", "shorter"])
def test_on_request_the_figures_stay_when_the_columns_loaded_the_rows(data, looks, loads, clock, monkeypatch, seconds, version):  # noqa: F811
    data.both(cache="5m", **({} if version else {"t": {}}))
    if not version:
        (data.root / "datasources.yml").write_text(yaml.safe_dump({"default": {"url": f"duckdb:///{data.file}"}, "shop": {"url": f"sqlite:///{data.stock_file}"}}))
    known(data, looks, loads)
    sources.forget()
    real = sources._load_source
    monkeypatch.setattr(sources, "_load_source", lambda s, notes: clock.later(seconds) or real(s, notes))
    mine, ws = {}, Workspace.open(data.root)

    def read(only):
        ask = Ask("sales", "a", mine, {}, only)
        report, place = ws.reports["sales"], data.place()
        board.fetch(place, f"select max(units) as u from ({JOIN}) r", {}, report.cache, ask)
        if not only:
            clock.later(15)  # past the least that a load serves
        return board.fetch(place, SQL.format(JOIN), {}, report.cache, ask)
    read(only=False)
    assert sorted(loads) == ["s", "t"], "one load for all the statements of a request"
    clock.later(270)
    assert read(only=True).n[0] == 30
    clock.later(20)
    with pytest.raises(NotRun):
        read(only=True)


@pytest.mark.parametrize(("on_request", "version"), [(True, True), (True, False), (False, True)])  # by time, a slot ends with the day
def test_a_new_day_loads_the_rows_again(data, looks, loads, clock, monkeypatch, on_request, version):  # noqa: F811
    """A source's SQL can read the day, as the statement over them can: nothing changed, and yesterday's rows are not today's."""
    data.both(**({} if version else {"t": {}}))
    if not version:
        (data.root / "datasources.yml").write_text(yaml.safe_dump({"default": {"url": f"duckdb:///{data.file}"}, "shop": {"url": f"sqlite:///{data.stock_file}"}}))
    known(data, looks, loads)
    ws = Workspace.open(data.root)

    def read():
        report, ask = ws.reports["sales"], Ask("sales", "a", {}, {}, only=False) if on_request else None
        return board.fetch(data.place(), SQL.format(JOIN), {}, report.cache, ask)
    sources.forget()
    board.KEPT.clear()
    board.st.cache_data.clear()
    read()
    assert sorted(loads) == ["s", "t"]
    clock.later(15)
    monkeypatch.setattr(board.time, "gmtime", lambda: (2000, 1, 1))
    read()
    assert sorted(loads) == ["s", "s", "t", "t"]
