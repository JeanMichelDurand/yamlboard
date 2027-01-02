"""The cache that follows the data: ``version`` in a datasource and in a report (docs/design/fresh-data.md)."""

import json
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import duckdb
import pandas as pd
import pytest
import yaml
from streamlit.testing.v1 import AppTest

import yamlboard
from tests.conftest import db_url
from yamlboard import board, cli, results, versions
from yamlboard import query as q
from yamlboard.engine import DB_ERRORS, LimitedUrl, TimeLimit, Workspace, engine_for, execute
from yamlboard.results import Results
from yamlboard.schema import NO_VERSION, Report, parse_report, reads_clock
from yamlboard.version_query import look, look_failure, plain

APP = Path(yamlboard.__file__).with_name("app.py")
VERSION = {"sql": "select max(id) as id, max(done) as data_at from loads", "every": "1s"}


class Data:
    """A reports folder on a DuckDB file, whose load writes its version with the rows."""

    def __init__(self, root):
        self.root, self.loads = root, 0
        root.mkdir()
        self.file = root.parent / "w.duckdb"
        self.write("create table sales (region text, amount integer)", "create table loads (id integer, done timestamp)")
        self.load(10)
        self.datasource(version=VERSION)
        self.report("sales")

    def write(self, *statements):
        with duckdb.connect(str(self.file)) as con:
            for s in ("begin", *statements, "commit"):
                con.execute(s)

    def load(self, amount):
        self.loads += 1
        self.write("delete from sales", f"insert into sales values ('North', {amount}), ('South', {amount * 2})",
                   f"insert into loads values ({self.loads}, '2026-12-30 14:30:00')")

    def datasource(self, **more):
        (self.root / "datasources.yml").write_text(yaml.safe_dump({"default": {"url": f"duckdb:///{self.file}"} | more}))

    def report(self, rid, **more):
        (self.root / f"{rid}.yml").write_text(yaml.safe_dump({
            "id": rid, "title": rid, "sql": "select region, amount from sales", "view": {"rows": ["region"]}, "result_columns": [
                {"name": "region", "groupable_rows": True}, {"name": "amount", "type": "integer", "measures": ["sum"]}], **more}))

    def fetch(self, rid="sales", sql="select sum(amount) as n from sales", binds=None):
        ws = Workspace.open(self.root)
        report = ws.reports[rid]
        return board.fetch(q.place(report, ws.url(report), {}), sql, binds or {}, report.cache)

    def total(self, **more):
        return int(self.fetch(**more)["n"][0])


@pytest.fixture
def looks(monkeypatch):
    """The board's versions, looked at by ``turn`` alone, on a clock that the test moves."""
    clock = [1000.0]
    made = versions.Versions(look_failure, threads=False, clock=lambda: clock[0])
    made.pass_ = lambda s=2: (clock.__setitem__(0, clock[0] + s), made.turn(), board.st.session_state.pop(board.LOOKED, None))
    monkeypatch.setattr(board, "VERSIONS", made)
    monkeypatch.setattr(board, "KEPT", Results(10**6))
    return made


@pytest.fixture
def data(tmp_path, monkeypatch, looks, midday):
    monkeypatch.setattr(board.st, "session_state", {})
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.st.cache_data.clear()
    made = Data(tmp_path / "reports")
    yield made
    board.st.cache_data.clear()


def known(data, looks):
    """The first look done, the cache of the time before it out of the way."""
    data.fetch()
    looks.pass_()
    return data


# --- the cache ----------------------------------------------------------------------------------------------------------


def test_a_result_is_reused_until_the_data_changes(data, looks):
    known(data, looks)
    first = data.fetch()
    assert int(first["n"][0]) == 30
    data.load(100)
    assert data.total() == 30, "the change is not seen yet"
    looks.pass_()
    assert data.total() == 300
    run = data.fetch().attrs["run_id"]
    looks.pass_()
    assert data.fetch().attrs["run_id"] == run != first.attrs["run_id"], "no change: nothing is read again"


def test_data_loaded_while_a_query_waits_is_read_once_more(data, looks, monkeypatch):
    """The version is read before the query: a result that a load came into is not taken for the new version's."""
    known(data, looks)
    real = board.run

    def late(engine, statement):
        df = real(engine, statement)
        if data.loads == 1:
            data.load(100)  # after its rows were read, before they are kept
            looks.pass_()
        return df

    monkeypatch.setattr(board, "run", late)
    assert data.total() == 30
    assert data.total() == 300


def test_a_page_run_keeps_the_version_it_read_first(data, looks):
    known(data, looks)
    numbers = data.fetch().attrs["versions"]
    data.load(100)
    looks._clock.__closure__[0].cell_contents[0] += 2
    looks.turn()
    assert data.fetch(sql="select max(amount) as n from sales").attrs["versions"] == numbers
    board.st.session_state.pop(board.LOOKED)
    assert data.fetch().attrs["versions"] != numbers


def test_the_cache_duration_still_ends_a_result(data, looks, monkeypatch):
    known(data, looks)
    clock = [0.0]
    monkeypatch.setattr(board, "KEPT", Results(10**6, clock=lambda: clock[0]))
    a = data.fetch().attrs["run_id"]
    clock[0] = 599
    assert data.fetch().attrs["run_id"] == a
    clock[0] = 600
    assert data.fetch().attrs["run_id"] != a


def test_an_unknown_version_falls_back_to_the_boards_time_at_most(data, looks):
    data.report("sales", cache="1d")
    data.datasource(version={"sql": "select nothing from nowhere", "every": "1s"})
    data.fetch()
    looks.pass_()
    assert "versions" not in data.fetch().attrs
    seen = []
    real = board.cached
    board.cached, was = lambda fn, ttl: seen.append(ttl) or real(fn, ttl), board.cached
    try:
        data.fetch()
    finally:
        board.cached = was
    assert seen == [600], "not the day written for the version's sake"


@pytest.mark.parametrize("off", ["0", None])
def test_no_cache_means_no_look(data, looks, monkeypatch, off):
    if off:
        monkeypatch.setenv("YAMLBOARD_CACHE_TTL", off)
    else:
        data.report("sales", cache="off")
    a, b = data.fetch(), data.fetch()
    assert a.attrs["run_id"] != b.attrs["run_id"] and looks.turn() == 0


def test_the_refresh_button_reads_again_and_the_others_get_what_it_found(data, looks, monkeypatch):
    known(data, looks)
    a, b = {}, {}

    def at(session):
        monkeypatch.setattr(board.st, "session_state", session)
        return data.fetch().attrs["run_id"]

    first = at(a)
    assert at(b) == first
    board.refresh()  # b
    again = at(b)
    assert again != first and at(b) == again == at(a)


def test_the_timer_reads_again_only_what_changed(data, looks):
    known(data, looks)
    a = data.fetch().attrs["run_id"]
    board.refresh(30)
    assert data.fetch().attrs["run_id"] == a
    data.load(7)
    looks.pass_()
    assert data.total() == 21


def test_readers_with_other_values_never_share(data, looks):
    known(data, looks)
    sql = "select sum(amount) as n from sales where region = :yb_r_regions_0"
    got = [data.fetch(sql=sql, binds={"yb_r_regions_0": r}) for r in ("North", "South", "North")]
    assert [int(x["n"][0]) for x in got] == [10, 20, 10]
    assert got[0].attrs["run_id"] == got[2].attrs["run_id"] != got[1].attrs["run_id"]


def test_a_reader_whose_time_ended_while_they_waited_gets_nothing(data, looks, monkeypatch):
    known(data, looks)
    real = board.run

    def ends(engine, statement):
        board.st.session_state[board.RIGHTS] = board.access.REFUSED
        return real(engine, statement)

    monkeypatch.setattr(board, "run", ends)
    with pytest.raises(board.NotLetIn):
        data.fetch()


def test_a_new_day_reads_again(data, looks, monkeypatch):
    """SQL can read the day, which changes with no new data."""
    known(data, looks)
    a = data.fetch().attrs["run_id"]
    monkeypatch.setattr(board.times, "today", lambda zone=None: "tomorrow")
    b = data.fetch().attrs["run_id"]
    monkeypatch.setattr(board.time, "gmtime", lambda: (2000, 1, 1))  # the database's day, UTC's
    assert len({a, b, data.fetch().attrs["run_id"]}) == 3


def test_each_run_of_the_page_reads_the_versions_again(data, looks, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(data.root))
    known(data, looks)
    for again in (board.settle, lambda: board.recheck(None)):
        data.fetch()
        assert board.LOOKED in board.st.session_state
        again()
        assert board.LOOKED not in board.st.session_state


def test_the_columns_follow_the_version_too(data, looks):
    known(data, looks)
    ws = Workspace.open(data.root)
    report = ws.reports["sales"]
    ask = lambda: board.resolved_columns(q.place(report, ws.url(report), {}), report.model_dump_json(), {})
    assert ask()["region"] == "region"
    data.write("alter table sales rename region to REGION_", "alter table sales add column region text")
    assert ask()["region"] == "region"


def test_a_folder_without_a_version_uses_nothing_of_this(data, looks, monkeypatch):
    data.datasource()
    monkeypatch.setattr(board, "KEPT", None)
    assert type(Workspace.open(data.root).url(Workspace.open(data.root).reports["sales"])) is str
    data.fetch()
    assert "versions" not in data.fetch().attrs and not looks._lookers


# --- which versions -----------------------------------------------------------------------------------------------------


def watched(data, rid="sales"):
    ws = Workspace.open(data.root)
    return [(v.name, v.every) for v in getattr(ws.url(ws.reports[rid]), "watched", ())]


def test_a_reports_version_is_added_to_its_datasources(data, looks):
    own = {"sql": "select count(*) as n from stock"}
    data.write("create table stock (n integer)")
    data.report("sales", version=own)
    assert watched(data) == [("default", 1), ("default/sales", 10)]
    data.fetch()
    looks.pass_()
    [numbers] = data.fetch().attrs["versions"]
    data.write("insert into stock values (1)")
    looks.pass_(11)
    [after] = data.fetch().attrs["versions"]
    assert after[0] == numbers[0] and after[1] > numbers[1]
    data.load(5)
    looks.pass_(11)
    assert data.total() == 15, "what its datasource watches is not hidden"


def test_off_takes_a_report_out(data):
    data.report("sales", version="off")
    assert watched(data) == []


def test_the_guides_version_of_parquet_files(data, looks, tmp_path):
    """On a DuckDB in memory, as it is written in the guide but for the folder."""
    guide = (Path(__file__).parent.parent / "docs" / "how-to" / "cache.md").read_text(encoding="utf-8")
    block = next(b for b in guide.split("```yaml")[1:] if "read_blob" in b).partition("```")[0]
    files = tmp_path / "data"
    files.mkdir()

    def write(name, n):
        duckdb.sql(f"copy (select {n} as n) to '{files / name}' (format parquet)")

    write("a.parquet", 1)
    (data.root / "datasources.yml").write_text(block.replace("data/", f"{files}/").replace("files:\n", "default:\n", 1))
    sql = f"select sum(n)::integer as n from '{files}/*.parquet'"
    data.report("sales", sql="select 'x' as region, 1 as amount")
    data.fetch(sql=sql)
    looks.pass_()
    assert data.total(sql=sql) == 1 and data.fetch(sql=sql).attrs["versions"]
    write("b.parquet", 5)
    assert data.total(sql=sql) == 1
    looks.pass_(11)
    assert data.total(sql=sql) == 6
    (files / "a.parquet").unlink()
    looks.pass_(11)
    assert data.total(sql=sql) == 5


def test_a_version_of_a_table_in_memory_goes_by_time(data, looks):
    (data.root / "datasources.yml").write_text(yaml.safe_dump({"default": {"url": "duckdb:///:memory:", "version": VERSION}}))
    data.fetch(sql="select 1 as n")
    looks.pass_()
    assert "versions" not in data.fetch(sql="select 1 as n").attrs


@pytest.mark.parametrize("value", [3, "1.2", "select 1", [1], {"major": 1, "minor": 2}, {}])
def test_a_version_that_meant_nothing_before_still_means_nothing(data, capsys, value):
    data.report("sales", version=value)
    assert Workspace.open(data.root).reports["sales"].version is None
    assert cli.main(["validate", str(data.root)]) == 0
    assert "version: not used" in capsys.readouterr().err
    if isinstance(value, dict):  # with `sql`, it is one of ours, and must be right
        data.report("sales", version={"sql": "select 1 as v", **value, "major": 1})
        assert cli.main(["validate", str(data.root)]) == 1
        assert "major" in capsys.readouterr().err


@pytest.mark.parametrize("version", [None, "off", {"sql": "select 1 as v", "every": "5m"}])
def test_a_report_is_read_back_from_its_json(version):
    report = parse_report(yaml.safe_dump({"id": "a", "title": "A", "sql": "select 1 as n", "version": version,
                                          "result_columns": [{"name": "n"}]}))
    back = Report.model_validate_json(report.model_dump_json())
    assert back == report and (back.version is NO_VERSION) == (version == "off")


# --- the query ---------------------------------------------------------------------------------------------------------


def test_a_look_is_rolled_back_and_not_in_the_run_log(data, caplog):
    caplog.set_level("DEBUG", "yamlboard")
    url = f"duckdb:///{data.file}"
    assert look(url, VERSION["sql"], lambda _: None)[0][0] == ("id", 1)
    assert caplog.text == ""
    with pytest.raises(ValueError, match=r"(?i)parenthes|query|statement"):
        look(url, "select 1) x; delete from sales; select * from (select 1", lambda _: None)
    assert data.total() == 30


@pytest.mark.parametrize("sql", ["select cast('hunter2' as integer) as n", "select hunter2 from loads", "select error('hunter2') as n"])
def test_a_failure_says_nothing_of_the_data(data, sql):
    with pytest.raises(Exception) as e:
        look(f"duckdb:///{data.file}", sql, lambda _: None)
    assert look_failure(e.value) and "hunter2" not in look_failure(e.value)


def test_a_look_that_waits_for_its_turn_says_so(data):
    """A DuckDB file runs one statement at a time: a long one before the look is no slow look."""
    url, told, go, on = f"duckdb:///{data.file}", [], threading.Event(), threading.Event()

    def slow(con, sql, binds):
        on.set()
        go.wait(5)
        return []

    other = threading.Thread(target=lambda: execute(engine_for(url), q.Statement("select 1", {}), slow))
    other.start()
    on.wait(5)
    asked = threading.Thread(target=lambda: look(url, VERSION["sql"], told.append))
    asked.start()
    time.sleep(0.1)
    assert told == [False]
    go.set()
    asked.join(5)
    other.join(5)
    assert told == [False, True]


@pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.db(n)) for n in ("postgres", "mariadb")])
def test_on_a_server(name):
    url = db_url(name)
    sql = "select max(n) as n, count(*) as c from (select 3 as n union all select 4) t"
    assert look(url, sql, lambda _: None) == [[("n", 4), ("c", 2)]]
    start = time.monotonic()
    with pytest.raises(Exception) as e:
        look(LimitedUrl(url, 1), f"select {'pg_sleep(8)' if name == 'postgres' else 'sleep(8)'} as s", lambda _: None)
    assert time.monotonic() - start < 4 and "stopped after 1 s" in look_failure(e.value)
    with pytest.raises(Exception) as e:
        look(url, "select hunter2 from nowhere", lambda _: None)
    assert look_failure(e.value) and "hunter2" not in look_failure(e.value) and "nowhere" not in look_failure(e.value)


SERVERS = ("postgres", "mariadb", "oracle", "clickhouse", "trino", "snowflake")


@pytest.mark.parametrize("name", ["duckdb", "sqlite", *(pytest.param(n, marks=pytest.mark.db(n)) for n in SERVERS)])
def test_a_count_and_a_time_are_a_version_on_each_database(name, tmp_path):
    """What nearly every version is made of comes back as values that can be compared, and one of them as the age of the data."""
    url = f"{name}:///{tmp_path / 'v.db'}" if name in ("duckdb", "sqlite") else db_url(name)
    at = "'2027-01-02 14:30:00'" if name == "sqlite" else "timestamp '2027-01-02 14:30:00'"
    sql = f"select count(*) as n, max(t) as data_at from (select {at} as t{' from dual' if name == 'oracle' else ''}) x"
    (row, data_at), (again, _) = (versions.read_row(look(url, sql, lambda _: None)) for _ in range(2))
    assert row == again and len(row) == 2
    assert data_at is None if name == "sqlite" else f"{data_at:%Y-%m-%d %H:%M}" == "2027-01-02 14:30"


def test_a_drivers_numbers_are_made_plain():
    import numpy as np

    assert [type(plain(v)) for v in (np.int64(3), np.float64(1.5), 3, None)] == [int, float, int, type(None)]


@pytest.mark.parametrize(("sql", "clock"), [
    ("select now() as n", True), ("select * from t where d > CURRENT_DATE", True), ("select getdate() as n", True), ("select sysdate from dual", True),
    ("select 'now()' as n -- current_date", False), ("select now_total, today from t", False), ("select updated_at from t", False)])
def test_sql_that_reads_the_clock(sql, clock):
    assert reads_clock(sql) is clock


def test_the_metrics_name_the_version_and_not_its_row(data, looks, monkeypatch):
    from yamlboard import metrics

    data.datasource(version={"sql": "select 'hunter2' as v", "every": "1s"})
    known(data, looks)
    monkeypatch.setattr(versions, "_shared", looks)
    said = metrics.render(lambda: 0)
    assert 'yamlboard_version_looks_total{version="default",outcome="ok"} 1' in said and "hunter2" not in said
    assert 'yamlboard_version_known{version="default"} 1' in said
    monkeypatch.setattr(versions, "_shared", None)
    assert "yamlboard_version" not in metrics.render(lambda: 0)


# --- validate and check ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("version", "said"), [
    ({"sql": "select :a as v"}, "takes no parameter"), ({"sql": "select 1 as v", "every": "0"}, "a second at least"),
    ({"sql": "select 1 as v", "every": "2d"}, "over a day"), ({"sql": "{{ snippet('a') }}"}, "snippet"),
    ({"sql": "select 1 as v", "evry": 1}, "evry"), ({"sql": "select 1) x; drop table sales; select * from (select 1"}, "version.sql"),
])
@pytest.mark.parametrize("where", ["report", "datasource"])
def test_validate_refuses_a_wrong_version(data, capsys, version, said, where):
    data.datasource(version=version) if where == "datasource" else data.report("sales", version=version)
    assert cli.main(["validate", str(data.root)]) == 1
    assert said in capsys.readouterr().err


def test_validate_refuses_a_version_beside_sources_and_warns_in_memory(data, capsys):
    data.report("joined", version={"sql": "select 1 as v"}, sources={"s": {"datasource": "default", "sql": "select 1 as n"}})
    assert cli.main(["validate", str(data.root)]) == 1
    assert "a report with `sources` has none of its own" in capsys.readouterr().err
    (data.root / "joined.yml").unlink()
    (data.root / "datasources.yml").write_text(yaml.safe_dump({"default": {"url": "duckdb:///:memory:", "version": VERSION}}))
    assert cli.main(["validate", str(data.root), "--format", "json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert "DuckDB in memory" in json.dumps(answer) and "datasources.yml" in json.dumps(answer)


def test_validate_warns_of_sql_that_reads_the_clock(data, capsys):
    data.report("sales", sql="select region, amount from sales where current_date > date '2020-01-01'")
    assert cli.main(["validate", str(data.root)]) == 0
    assert "sql reads the clock" in capsys.readouterr().err
    data.report("sales", result_columns=[{"name": "amount", "type": "integer"}, {"name": "region", "filterable": True, "choices": {
        "sql": "select region from sales where now() > date '2020-01-01'", "value": "region", "search": {"region": "anywhere"}}}], view={})
    assert cli.main(["validate", str(data.root)]) == 0
    assert "the sql of the choices of 'region' reads the clock" in capsys.readouterr().err
    data.datasource()
    cli.main(["validate", str(data.root)])
    assert "reads the clock" not in capsys.readouterr().err


def test_check_asks_each_version_once_and_never_shows_it(data, capsys):
    data.datasource(version={"sql": "select 'hunter2' as v"})
    data.report("other")
    assert cli.main(["check", str(data.root)]) == 0
    out = "".join(capsys.readouterr())
    assert out.count("datasource 'default': version (") == 1 and "hunter2" not in out


@pytest.mark.parametrize(("sql", "said"), [("select id from loads where false", "no row"), ("select region from sales", "several rows"),
                                           ("select null as v", "only empty values"), ("select nope from loads", "nope")])
def test_check_refuses_an_answer_that_is_no_version(data, capsys, sql, said):
    data.report("sales", version={"sql": sql})
    assert cli.main(["check", str(data.root)]) == 1
    assert said in capsys.readouterr().err


# --- the store ---------------------------------------------------------------------------------------------------------


def test_a_statement_asked_by_several_runs_once_and_outlives_the_first():
    store, runs, go, got = Results(10**6), [], threading.Event(), []

    def make():
        runs.append(1)
        go.wait(5)
        return {"a": [1]}

    asking = [threading.Thread(target=lambda: got.append(store.get("k", {"v": 1}, 60, 0, make))) for _ in range(20)]
    for t in asking:
        t.start()
    time.sleep(0.1)
    go.set()
    for t in asking:
        t.join(5)
    assert len(runs) == 1 and got == [{"a": [1]}] * 20
    got[0]["a"].append(2)
    assert store.get("k", {"v": 1}, 60, 0, make) == {"a": [1]}, "each has their own copy"


def test_a_page_that_leaves_does_not_stop_the_query_of_the_others():
    from yamlboard.engine import abandoned_when, check_wanted

    store, gone = Results(10**6), threading.Event()

    def make():
        gone.set()  # the page is rerun while its query waits for its turn
        check_wanted("run")
        return 1

    with abandoned_when(gone):
        assert store.get("k", {"v": 1}, 60, 0, make) == 1


def test_a_failure_goes_to_each_who_waited_and_is_not_kept():
    store, go, got = Results(10**6), threading.Event(), []

    def fails():
        go.wait(5)
        e = KeyError("x")
        e.run_id = "r1"
        raise e

    def ask():
        try:
            store.get("k", {"v": 1}, 60, 0, fails)
        except KeyError as e:
            got.append(e)

    asking = [threading.Thread(target=ask) for _ in range(5)]
    for t in asking:
        t.start()
    time.sleep(0.1)
    go.set()
    for t in asking:
        t.join(5)
    assert len({id(e) for e in got}) == 5 and {e.run_id for e in got} == {"r1"}
    assert store.get("k", {"v": 1}, 60, 0, lambda: 2) == 2


def test_an_older_versions_results_go_and_a_late_one_is_not_kept():
    store = Results(10**6)
    store.get("a", {"v": 1}, 60, 0, lambda: "old")
    store.get("b", {"w": 1}, 60, 0, lambda: "other")

    def late():
        store.get("a", {"v": 2}, 60, 0, lambda: "new")
        return "late"

    assert store.get("c", {"v": 1}, 60, 0, late) == "late"
    assert list(store._kept) == ["b", "a"] and store.get("a", {"v": 2}, 60, 0, lambda: "no") == "new"


def test_a_page_on_an_older_version_does_not_get_a_newer_ones_result():
    """It would say of it what is known of the older one."""
    store = Results(10**6)
    store.get("a", {"v": 2}, 60, 0, lambda: "new")
    assert store.get("a", {"v": 1}, 60, 0, lambda: "asked") == "asked"
    assert store.get("a", {"v": 2}, 60, 0, lambda: "no") == "new"


def test_the_store_keeps_to_its_size():
    store = Results(5000)
    for i in range(100):
        store.get(str(i), {"v": 1}, 60, 0, lambda: "x" * 1000)
        assert store._used <= 5000
    assert len(store._kept) == 4 and store._used == sum(len(k.data) for k in store._kept.values())
    assert store.get("big", {"v": 1}, 60, 0, lambda: "x" * 6000) and len(store._kept) == 4


def test_a_key_tells_types_apart():
    assert len({results.key("s", {"a": v}) for v in (1, 1.0, True, "1", None)}) == 5
    assert results.key({"a": 1, "b": 2}) == results.key({"b": 2, "a": 1})


@pytest.mark.parametrize(("one", "other"), [
    ([1, [2, 3]], [[1, 2], 3]), (["a", "b"], ["a,strb"]), ("1", 1), (b"1", "1"), (Decimal("1.0"), Decimal("1.00")), ({"a": 1}, {"a": "1"}),
    (datetime(2027, 1, 2), date(2027, 1, 2)), (pd.Timestamp("2027-01-02 00:00:00.000000001"), pd.Timestamp("2027-01-02")),
    ([None], []), (float("inf"), "inf"), ("x" * 9999 + "a" + "x" * 9999, "x" * 9999 + "b" + "x" * 9999)])
def test_two_questions_never_have_one_key(one, other):
    assert results.key(one) and results.key(one) == results.key(one) != results.key(other)


def test_a_value_of_another_type_is_not_kept(data, looks, monkeypatch):
    """``repr`` cuts the middle of an array: two would have had one key."""
    import numpy as np

    said = []
    a, b = np.zeros(5000), np.zeros(5000)
    b[2500] = 1
    assert repr(a) == repr(b) and results.key(a) is results.key({"x": [b]}) is results.key(object()) is None
    monkeypatch.setattr(results.log, "debug", lambda text, *values: said.append(text % values))
    known(data, looks)
    runs = [data.fetch(sql="select 1 as n where :x is not null", binds={"x": UUID(int=1)}).attrs["run_id"] for _ in range(2)]
    assert runs[0] != runs[1] and not board.KEPT._kept
    assert said[-1] == "a result is not kept: a value of the type UUID has no exact text"
    assert results.key([1, "a"]) == results.key((1, "a")) != results.key([1, ["a"]])


def waiting(store, make, n=1, **more):
    """``make`` asked in a thread, then asked by ``n`` others who wait for it: what each one got."""
    got, on = [], threading.Event()

    def first():
        on.set()
        return make()

    def ask(what):
        try:
            got.append(store.get("k", {"v": 1}, 60, 0, what, **more))
        except BaseException as e:  # noqa: BLE001
            got.append(e)

    asking = [threading.Thread(target=ask, args=(first,))]
    asking[0].start()
    on.wait(5)
    return asking, got, ask


def test_who_waits_for_a_query_that_was_stopped_runs_it_again():
    store, go, runs = Results(10**6), threading.Event(), []

    def stopped():
        go.wait(5)
        raise KeyboardInterrupt

    asking, got, ask = waiting(store, stopped)
    asking += [threading.Thread(target=ask, args=(lambda: runs.append(1) or time.sleep(0.1) or "made",)) for _ in range(5)]
    for t in asking[1:]:
        t.start()
    time.sleep(0.1)
    go.set()
    for t in asking:
        t.join(5)
    assert sorted(map(str, got)) == ["", *["made"] * 5] and runs == [1], "one of them, once"


def test_a_query_stopped_twice_is_an_error():
    store, go = Results(10**6), [threading.Event(), threading.Event()]

    def stopped(i):
        go[i].wait(5)
        raise KeyboardInterrupt

    asking, got, ask = waiting(store, lambda: stopped(0))
    asking += [threading.Thread(target=ask, args=(lambda: stopped(1),)) for _ in range(2)]
    for t in asking[1:]:
        t.start()
    time.sleep(0.1)
    go[0].set()
    time.sleep(0.1)
    go[1].set()
    for t in asking:
        t.join(5)
    assert sorted(type(e).__name__ for e in got) == ["KeyboardInterrupt", "KeyboardInterrupt", "_Interrupted"]
    assert all(isinstance(e, (KeyboardInterrupt, *DB_ERRORS)) for e in got)


def test_who_waits_has_the_datasources_limit():
    store, go = Results(10**6), threading.Event()
    asking, got, ask = waiting(store, lambda: go.wait(10), wait=0)
    start = time.monotonic()
    ask(lambda: "no")
    assert 0.9 < time.monotonic() - start < 3 and isinstance(got[0], TimeLimit)
    go.set()
    asking[0].join(5)


def test_the_limit_of_the_datasource_is_the_one_of_who_waits(data, looks, monkeypatch):
    known(data, looks)
    given = []
    real = Results.get
    monkeypatch.setattr(Results, "get", lambda self, *a: given.append(a[5]) or real(self, *a))
    data.fetch()
    data.datasource(version=VERSION, timeout="7s")
    data.fetch()
    assert given == [None, 7]


def test_the_rows_of_a_report_are_read_once_after_a_change(data, page, rerun_fragment, monkeypatch):
    """The detail reruns alone: after the data changed, its first click reads again, not each one."""
    page.session_state["sales:mode:basic"] = ["Detail"]
    page.run()
    assert not page.exception and not page.error
    asked = []
    real = board.run
    monkeypatch.setattr(board, "run", lambda engine, statement: asked.append(1) or real(engine, statement))
    data.load(50)
    until = time.monotonic() + 10
    while not asked and time.monotonic() < until:
        time.sleep(0.2)
        rerun_fragment(page)
    first = len(asked)
    for _ in range(3):
        rerun_fragment(page)
    assert first and len(asked) == first


# --- what the page says ------------------------------------------------------------------------------------------------


@pytest.fixture
def page(data, monkeypatch):
    monkeypatch.undo()
    data.datasource(version={**VERSION, "every": "1s"})
    (data.root / "dashboards").mkdir()
    (data.root / "dashboards" / "d.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 1, "height": 200}, "cells": [{"report": "sales"}]}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(data.root))
    made = versions.Versions(look_failure)  # not the process's: its looks would be in the metrics of other tests
    monkeypatch.setattr(board, "VERSIONS", made)
    yield AppTest.from_file(str(APP), default_timeout=60)
    for looker in made._lookers.values():
        looker.versions.clear()  # its thread ends


def lines(at):
    assert not at.exception and not at.error
    return [c.value for c in at.caption if " UTC" in c.value]


@pytest.mark.parametrize("where", ["report", "dashboard"])
def test_the_page_says_the_age_of_the_data(page, data, where):
    page.run()
    if where == "dashboard":
        page.switch_page("board_pages/dashboard.py").run()
    assert lines(page) and all("data of 2026-12-30 14:30 UTC, no newer data at " in line for line in lines(page)), lines(page)


def test_the_words(monkeypatch):
    at = 1_800_000_000.0  # 2027-01-15 08:00 UTC
    monkeypatch.setattr(board.times.time, "time", lambda: at)
    say = board.times.checked
    assert say(at - 3600, None, at - 60) == "as of 07:00 UTC, no newer data at 07:59"
    assert say(at, None, None) == "as of 08:00 UTC, newer data is there"
    assert say(at, datetime(2027, 1, 15, 6), at, "Europe/Paris") == "data of 07:00 Paris, no newer data at 09:00"
    assert say(at, date(2027, 1, 14), at) == "data of 2027-01-14, no newer data at 08:00"
    assert say(None, None, at) == ""
