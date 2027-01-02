"""``explore``: what a report may say, the statements of its bars and its rows, and what ``validate`` and ``check`` find."""

import random
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

import duckdb
import pytest
import yaml
from sqlalchemy import BigInteger, Column, DateTime, MetaData, String, Table, create_engine, insert
from sqlalchemy.dialects import mysql, oracle

from tests.conftest import db_url
from yamlboard import explore, times
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import DIALECTS, for_name
from yamlboard.engine import columns_for, dialect_of, engine_for, run
from yamlboard.region import Board
from yamlboard.schema import ReportError, parse_report

DAY = datetime(2026, 12, 1)
SQL = "select * from app_log where logged >= :since and logged < :until"
EXPLORE = {"time": "logged", "key": "id", "search": ["message", "service"], "longest": "7d", "longest_for": {"customer": "30d"}}


def text(sql=SQL, over=None, columns=(), **more):
    """A report with ``explore``, ``over`` its keys (None: taken out)."""
    doc = {"id": "app_log", "title": "Log", "datasource": "logs", "sql": sql,
           "parameters": [{"name": "since", "type": "timestamp"}, {"name": "until", "type": "timestamp"}], "ranges": [{"start": "since", "end": "until"}],
           "explore": {k: v for k, v in {**EXPLORE, **(over or {})}.items() if v is not None},
           "result_columns": [{"name": "logged", "type": "timestamp"}, {"name": "id", "type": "integer"}, {"name": "customer", "type": "integer"},
                              {"name": "service"}, {"name": "message", "filterable": False}, {"name": "secret", "visible": False}, *columns]}
    return yaml.safe_dump({**doc, **more}, sort_keys=False)


def read(*args, **more):
    return parse_report(text(*args, **more))


def look(r, d="duckdb", since=DAY, until=DAY + timedelta(days=1), filters=(), search="", **more):
    return explore.Look(r, for_name(d) if isinstance(d, str) else d, {"since": since, "until": until, **more.pop("params", {})}, filters, search, **more)


# --- what a report may say ----------------------------------------------------------------------------------------------

def test_a_report_with_explore_loads_and_is_written_as_it_was_read():
    e = read().explore
    assert (e.longest, e.longest_for, e.opens_on, e.timeout) == (7 * 86400, {"customer": 30 * 86400}, "last_hour", 10)
    assert e.model_dump(mode="json") == {**EXPLORE, "opens_on": "last_hour", "timeout": "10s"}


@pytest.mark.parametrize("over, said", [
    ({"time": "message"}, "explore.time: 'message' is not a timestamp field that readers see"), ({"key": "logged"}, "explore.key: 'logged' is not a text or integer field"),
    ({"key": "secret"}, "explore.key: 'secret' is not a text or integer field that readers see"), ({"search": ["secret"]}, "explore.search: 'secret' is not a text field that readers see"), ({"search": ["id"]}, "explore.search: 'id'"),
    ({"longest": None}, "explore.longest"), ({"longest": "2y"}, "not the length of a period"), ({"longest": "0d"}, "not the length of a period"),
    ({"longest": "400d"}, "over 366 days"), ({"longest_for": {"customer": "7d"}}, "explore.longest_for.customer: 7d is not longer than `longest`, 7d"),
    ({"longest_for": {"message": "30d"}}, "'message' is not a text or integer field that readers may filter on"),
    ({"longest_for": {"logged": "30d"}}, "'logged' is not a text"), ({"opens_on": "last_month"}, "explore.opens_on: last_month can be 31d long"),
    ({"opens_on": "soon"}, "'soon' is not a period"), ({"timeout": "off"}, "explore always has a limit"), ({"colour": 1}, "colour")])
def test_what_explore_may_not_say(over, said):
    with pytest.raises(ReportError, match=re.escape(said)):
        read(over=over)


@pytest.mark.parametrize("over, fine", [({}, True), ({"longest": "36h", "opens_on": "yesterday", "timeout": 20}, True), ({"longest": 7}, False), ({"longest": "2y"}, False),
                                        ({"longest_for": {"customer": "0d"}}, False), ({"opens_on": "soon"}, False), ({"timeout": "off"}, False), ({"colour": 1}, False)])
def test_an_editor_marks_what_does_not_load(over, fine):
    from jsonschema import Draft202012Validator

    from yamlboard import report_schema

    written = text(over=over)
    assert Draft202012Validator(report_schema.build()).is_valid(yaml.safe_load(written)) is fine
    if not fine:
        with pytest.raises(ReportError):
            parse_report(written)


def test_the_sql_takes_the_period_itself():
    with pytest.raises(ReportError, match="it needs one range without a `field`"):
        read("select * from app_log", ranges=[{"start": "since", "end": "until", "field": "logged"}])
    with pytest.raises(ReportError, match="parameters never used in sql: until"):
        read("select * from app_log where logged >= :since")
    with pytest.raises(ReportError, match="parameter 'since' is an end of its period, and needs `type: timestamp`"):
        read(parameters=[{"name": "since", "type": "date"}, {"name": "until", "type": "timestamp"}])


def test_a_report_read_from_its_json_opens_the_same_columns():
    """The board keys what it keeps on it, and reads it again."""
    r = read(columns=[{"name": "team", "visible": False, "filterable": True}, {"name": "zone", "filterable": False}])
    again = type(r).model_validate_json(r.model_dump_json())
    opened = [f.name for f in explore.opened(r).fields if f.filterable]
    assert opened == [f.name for f in explore.opened(again).fields if f.filterable] == ["logged", "id", "customer", "service"]


@pytest.mark.parametrize("value", ["yes", True, ["at"], {"colour": "red"}, {}, {"search": True}, {"timeout": "never"}])
def test_an_explore_of_an_older_report_stays_ignored_and_is_said(value, tmp_path, capsys):
    assert read(explore=value).explore is None
    main(["validate", folder(tmp_path, "duckdb:///x.duckdb", explore=value)])
    said = capsys.readouterr()
    assert "explore is not used" in said.out + said.err


def test_no_other_parameter_which_the_page_would_not_show():
    with pytest.raises(ReportError, match="parameter 'team' is not an end of its period"):
        read(SQL + " and team = :team", parameters=[{"name": "since", "type": "timestamp"}, {"name": "until", "type": "timestamp"}, {"name": "team"}])


def test_not_in_a_report_that_joins_sources():
    with pytest.raises(ReportError, match="not in a report with `sources`"):
        read(datasource=None, sources={"app_log": {"datasource": "a", "sql": "select 1 as id"}})


# --- what a reader may do ------------------------------------------------------------------------------------------------

def test_a_visible_column_is_open_unless_it_says_no_and_the_report_s_own_page_does_not_change():
    r = read(columns=[{"name": "team", "visible": False, "filterable": True}])
    assert [f.name for f in explore.opened(r).fields if f.filterable] == ["logged", "id", "customer", "service"]
    assert [f.name for f in r.fields if f.filterable] == ["team"]
    for name in ("message", "secret", "team"):  # a hidden column is never open, whatever it says
        for of in (explore.bars, explore.rows):
            with pytest.raises(q.NotAllowed, match="is not filterable"):
                of(look(r, filters=[q.Filter(name, "contains", ("a",))]))
    with pytest.raises(q.NotAllowed, match="'nowhere' is not a field"):
        explore.rows(look(r, filters=[q.Filter("nowhere", "in", ("a",))]))
    assert '"secret"' not in explore.rows(look(r)).sql  # nor is it read


def test_a_report_without_explore_or_without_a_search_box_refuses():
    with pytest.raises(q.NotAllowed, match="has no `explore`"):
        explore.bars(look(read(explore=None)))
    with pytest.raises(q.NotAllowed, match="no column to search"):
        explore.rows(look(read(over={"search": None}), search="a"))
    with pytest.raises(q.NotAllowed, match="200 characters"):
        explore.rows(look(read(), search="a" * 201))


ONE = q.Filter("customer", "in", (7,))


@pytest.mark.parametrize("filters, days", [
    ([ONE], 30), ([], 7), ([q.Filter("customer", "in", (7, 7))], 30), ([q.Filter("customer", "in", (7, 8))], 7), ([q.Filter("customer", "not_in", (7,))], 7),
    ([ONE, q.Filter("customer", "in", (8,))], 7), ([ONE, q.Filter("customer", "is_null")], 7), ([ONE, q.Filter("customer", "between", (1, None))], 7),
    ([q.Filter("customer", "in", (None,))], 7), ([q.Filter("customer", "in", ("",))], 7), ([ONE, q.Filter("customer", "not_in", (9,))], 30),
    ([q.Filter("service", "in", ("a",))], 7)])
def test_a_longer_period_only_while_one_value_is_kept(filters, days):
    r, until = read(), DAY + timedelta(days=31)
    for of in (explore.bars, explore.rows):
        of(look(r, since=until - timedelta(days=days), until=until, filters=filters))
        with pytest.raises(q.NotAllowed, match=f"longer than {days}d"):
            of(look(r, since=until - timedelta(days=days, minutes=1), until=until, filters=filters))


def test_a_query_without_the_value_has_the_usual_period():
    """What came before a row, from every service, or the values of a column without its own filter: the page's period does not count."""
    r, until = read(), DAY + timedelta(days=31)
    around = explore.Place(until - timedelta(days=3), 5)
    explore.rows(look(r, since=until - timedelta(days=30), until=until, filters=[ONE]), around)
    for filters in ([], [q.Filter("service", "in", ("pay",))]):
        with pytest.raises(q.NotAllowed, match="longer than 7d"):
            explore.rows(look(r, since=until - timedelta(days=30), until=until, filters=filters), around)


def test_the_rules_of_the_report_still_apply():
    r = read(rules=[{"param": "since", "other": "until", "rule": "max_days", "value": 2}])
    with pytest.raises(q.InvalidParameters, match="more than 2 day"):
        explore.rows(look(r, until=DAY + timedelta(days=3)))


def test_a_value_dropped_shortens_the_period_and_keeps_its_end():
    r, until = read(), DAY + timedelta(days=31)
    since = until - timedelta(days=30)
    assert explore.shortened(r, since, until, [ONE]) == since
    assert explore.shortened(r, since, until) == until - timedelta(days=7)
    assert explore.shortened(r, until - timedelta(days=2), until) == until - timedelta(days=2)


def test_the_last_7_days_are_7_days_when_the_clock_goes_back():
    r = read().placed(Board(time_zone="Europe/Paris"))
    until = datetime(2026, 10, 27, 11)
    since = times.period_bounds("last_7_days", False, until, "Europe/Paris")[0]
    assert until - since == timedelta(days=7, hours=1)
    assert sum(1 for _ in explore.bars(look(r, since=since, until=until)).starts()) <= explore.MAX_BARS + 1


def test_a_period_is_needed_and_has_a_length():
    with pytest.raises(q.InvalidParameters, match="since is required"):
        explore.rows(look(read(), since=None))
    with pytest.raises(q.NotAllowed, match="ends before it begins"):
        explore.rows(look(read(), until=DAY))


# --- the statements, on each database ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", DIALECTS)
def test_each_statement_holds_the_reader_s_rights_and_the_period_and_no_value(name):
    """Every statement goes through the author's SQL with the reader's own values, and nothing chosen or typed is in its text."""
    r = read(SQL + " and region in (:reader_regions)", over={"key": "service"})
    d = DIALECTS[name]
    typed = "O'Hara 50%"
    chosen = [q.Filter("service", "in", ("pay'ments",)), q.Filter("customer", "not_in", (4812,))]
    v = look(r, d, filters=chosen, search=typed, params={"reader_regions": q.ReaderValues(("no'rth", "south"))})
    past = explore.Place(DAY.replace(hour=5, microsecond=123456), "k'ey")
    for s in (explore.bars(v).statement, explore.rows(v), explore.rows(v, past), explore.rows(v, past, older=False), explore.not_told_apart(v)):
        assert "logged >= :since and logged < :until and region in (:yb_r_regions_0, :yb_r_regions_1)" in s.sql
        assert [s.binds[f"yb_r_regions_{i}"] for i in (0, 1)] == ["no'rth", "south"]
        col = d.column(d.ref("logged"))
        assert re.search(rf"\n\) yb_base\nWHERE {re.escape(col)} >= (:yb_\d+)\n  AND {re.escape(col)} < (:yb_\d+)\n", s.sql)
        assert not re.search("Hara|ments|4812|north|k'ey|05:00|2026", s.sql)
        assert {"pay'ments", 4812} <= set(s.binds.values())
        assert all(k.startswith(q.SEARCH_BIND) for k, x in s.binds.items() if "Hara" in str(x)) and any("Hara" in str(x) for x in s.binds.values())
        assert not re.search("offset [1-9]", s.sql, re.IGNORECASE)
    with pytest.raises(q.NotAllowed, match="each signed-in reader"):
        explore.rows(look(r, d))


def test_the_rows_after_one_are_bounded_by_the_time_alone_first():
    """What an index serves: with the OR by itself, PostgreSQL goes through every row of the period."""
    s = explore.rows(look(read(), "postgresql"), explore.Place(DAY, 5))
    assert "AND logged <= :yb_1\n" in s.sql and "(logged < :yb_0 OR id < :yb_2 OR id IS NULL)" in s.sql and s.sql.endswith("ORDER BY logged DESC, id DESC\nLIMIT 101")
    s = explore.rows(look(read(), "postgresql"), explore.Place(DAY, 5), older=False)
    assert "AND logged >= :yb_0\n" in s.sql and "(logged > :yb_1 OR id > :yb_2 OR id IS NULL)" in s.sql and "ORDER BY logged ASC, id ASC" in s.sql


def test_oracle_s_instants_keep_their_fractions_and_an_index_on_a_date_serves():
    """A date column has no fractions: beside the exact bounds, those of the whole seconds around are bound as they are."""
    s = explore.rows(look(read(), "oracle"), explore.Place(DAY.replace(microsecond=123456), 5))
    assert (s.binds["yb_0"], s.binds["yb_1"]) == ("2026-12-01T00.00.00.123455", "2026-12-01T00.00.00.123457") and "TO_TIMESTAMP(:yb_0, " in s.sql
    assert (s.binds["yb_2"], s.binds["yb_3"]) == (DAY, DAY + timedelta(seconds=1)) and "\n  AND logged <= :yb_3\n" in s.sql and "logged >= :yb_2 AND" in s.sql


# --- run ---------------------------------------------------------------------------------------------------------------------

def every_page(r, engine, cmap, limit, filters=(), until=DAY + timedelta(days=1), back=True):
    """All the rows, a page at a time, as the page does it, then the way back."""
    v = look(r, dialect_of(engine), until=until, filters=filters, columns_map=cmap)
    got, past = [], None
    for _ in range(1000):  # a page that gives the same rows again would never end
        df = run(engine, explore.rows(v, past, limit=limit))
        page = list(zip(df["logged"][:limit], df["id"][:limit], strict=True))
        got += page
        if len(df) <= limit:
            break
        past = explore.place(v, page)
    newer = []
    if back:
        past = explore.place(v, got[-1:], older=False)
        for _ in range(1000):
            df = run(engine, explore.rows(v, past, older=False, limit=limit))
            newer += list(zip(df["logged"][:limit], df["id"][:limit], strict=True))
            if len(df) <= limit:
                break
            past = explore.place(v, newer[::-1], older=False)
    return [k for _, k in got], [k for _, k in newer]


def logged(n=240):
    """Rows of a log: many in one instant, some a microsecond apart, one without a time. The key does not follow the time."""
    rng = random.Random(4)
    ids = rng.sample(range(10_000), n)
    at = [DAY + timedelta(hours=5) if i < 130 else DAY + timedelta(hours=6, microseconds=i % 7) if i < 180 else DAY + timedelta(minutes=5 * i) for i in range(n)]
    return [*zip(at, ids, strict=True), (None, 20_000), (DAY - timedelta(seconds=1), 20_001), (DAY + timedelta(days=1), 20_002)]


@pytest.fixture(scope="module", params=["sqlite", *(pytest.param(n, marks=pytest.mark.db(n)) for n in ("postgres", "mariadb", "oracle"))])
def server(request, tmp_path_factory):
    url = f"sqlite:///{tmp_path_factory.mktemp('explore') / 'l.db'}" if request.param == "sqlite" else db_url(request.param)
    engine, meta = create_engine(url), MetaData()
    stamp = DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb").with_variant(oracle.TIMESTAMP(), "oracle")
    table = Table("yb_explore_rows", meta, Column("logged", stamp), Column("id", BigInteger), Column("customer", BigInteger), Column("service", String(20)),
                  Column("message", String(50)), Column("secret", String(5)))
    meta.drop_all(engine, checkfirst=True)
    meta.create_all(engine)
    with engine.begin() as con:
        con.execute(insert(table), [{"logged": at, "id": i, "customer": i % 3, "service": "pay", "message": f"Line {i}", "secret": "s"} for at, i in logged()])
    yield url
    meta.drop_all(engine)
    engine.dispose()


@pytest.mark.parametrize("limit", [7, 50, 129, 1000])
def test_every_row_once_whatever_the_page(server, limit):
    """130 rows of one instant: a page can end among them."""
    r = read(SQL.replace("app_log", "yb_explore_rows") + " or logged is null")  # a row without a time is in no period, whatever the SQL says
    engine = engine_for(server)
    cmap = columns_for(engine, r, {"since": DAY, "until": DAY + timedelta(days=1)})
    got, newer = every_page(r, engine, cmap, limit)
    inside = sorted(((at, i) for at, i in logged() if at and DAY <= at < DAY + timedelta(days=1)), reverse=True)
    assert got == [i for _, i in inside]
    assert newer == got[:-1][::-1]


def test_the_bars_count_every_row_once(server):
    r = read(SQL.replace("app_log", "yb_explore_rows"))
    engine = engine_for(server)
    cmap = columns_for(engine, r, {"since": DAY, "until": DAY + timedelta(days=1)})
    for since, until, step in ((DAY, DAY + timedelta(days=1), 15), (DAY + timedelta(hours=5, minutes=58, seconds=30), DAY + timedelta(hours=7), 1),
                               (DAY - timedelta(days=5), DAY + timedelta(days=1, hours=3), 120)):
        b = explore.bars(look(r, dialect_of(engine), since=since, until=until, columns_map=cmap))
        assert b.step == timedelta(minutes=step)
        bars = b.counted(run(engine, b.statement).itertuples(index=False))
        expected = Counter(b.start_of(at) for at, _ in logged() if at and since <= at < until)
        assert {at: n for at, n in bars if n} == dict(expected) and [at for at, _ in bars] == list(b.starts())


def test_a_text_and_a_value_kept_are_in_the_bars_and_in_the_rows(server):
    r = read(SQL.replace("app_log", "yb_explore_rows"))
    engine = engine_for(server)
    cmap = columns_for(engine, r, {"since": DAY, "until": DAY + timedelta(days=1)})
    v = look(r, dialect_of(engine), filters=[q.Filter("customer", "in", (1,))], search="INE 1", columns_map=cmap)
    expected = {i for at, i in logged(240)[:240] if i % 3 == 1 and str(i).startswith("1") and DAY <= at < DAY + timedelta(days=1)}
    assert expected and set(run(engine, explore.rows(v, limit=1000))["id"]) == expected
    b = explore.bars(v)
    assert sum(n for _, n in b.counted(run(engine, b.statement).itertuples(index=False))) == len(expected)


@pytest.fixture
def duck(tmp_path):
    """``(type, rows) -> the address of a DuckDB with app_log``."""
    def make(kind, rows):
        file = tmp_path / f"{re.sub(r'[^a-z]', '', kind.lower())}.duckdb"
        con = duckdb.connect(str(file))
        con.execute("set TimeZone = 'UTC'")
        con.execute(f"create or replace table app_log (logged {kind}, id bigint, customer bigint, service varchar, message varchar, secret varchar)")
        con.execute("insert into app_log select unnest($1::varchar[])::" + kind + ", unnest($2::bigint[]), 1, 'pay', 'a', 's'", [[a and str(a) for a, _ in rows], [i for _, i in rows]])
        con.close()
        return f"duckdb:///{file}"
    return make


@pytest.mark.parametrize("kind", ["timestamp", "timestamptz"])
def test_a_column_with_a_zone_and_one_without_give_the_same(duck, kind):
    """The same instants: +05:00 in a column that has a zone, UTC in one that has not."""
    zone = timezone(timedelta(hours=5))
    rows = [(at.replace(tzinfo=timezone.utc).astimezone(zone) if at and kind == "timestamptz" else at, i) for at, i in logged()]
    engine, r = engine_for(duck(kind, rows)), read()
    cmap = columns_for(engine, r, {"since": DAY, "until": DAY + timedelta(days=1)})
    got, _ = every_page(r, engine, cmap, 50)
    assert len(got) == len(set(got)) == 240 - sum(1 for at, i in logged()[:240] if not DAY <= at < DAY + timedelta(days=1))
    b = explore.bars(look(r, dialect_of(engine), columns_map=cmap))
    bars = dict(b.counted(run(engine, b.statement).itertuples(index=False)))
    assert bars[DAY + timedelta(hours=5)] == 130 and sum(bars.values()) == len(got)


def test_rows_100_ns_apart_are_all_read(duck):
    """Seven to a page, with keys that do not follow the time: a page read on from Python's rounded time lost 29 of 100."""
    rows = [(f"2026-12-01 05:00:00.{n * 100:09d}", (n * 37) % 100) for n in range(100)]
    engine, r = engine_for(duck("timestamp_ns", rows)), read()
    cmap = columns_for(engine, r, {"since": DAY, "until": DAY + timedelta(days=1)})
    assert every_page(r, engine, cmap, 7)[0] == [i for _, i in reversed(rows)]


DRIVERS = {"as it is": (timedelta(microseconds=1), 1), "as SQL Server's": (timedelta(milliseconds=1), 1000)}


@pytest.mark.parametrize("driver", DRIVERS)
@pytest.mark.parametrize("apart, limit", [(3, 50), (5000, 50), (5000, 7), (0, 50)])
def test_hundreds_of_rows_that_python_sees_at_one_time(duck, monkeypatch, driver, apart, limit):
    """``apart`` nanoseconds. A driver that gives milliseconds, as SQL Server's does of a `datetime`, is simulated, rounding up too."""
    rows = [(f"2026-12-01 05:00:00.{n * apart:09d}", (n * 37) % 300) for n in range(300)]
    engine, r = engine_for(duck("timestamp_ns", rows)), read()
    blur, step = DRIVERS[driver]
    monkeypatch.setattr(type(dialect_of(engine)), "blur", blur)
    real = explore._read
    monkeypatch.setattr(explore, "_read", lambda at: real(at) if step == 1 else DAY + timedelta(milliseconds=round((real(at) - DAY) / timedelta(milliseconds=1))))
    cmap = columns_for(engine, r, {"since": DAY, "until": DAY + timedelta(days=1)})
    got, newer = every_page(r, engine, cmap, limit)
    assert got == ([i for _, i in reversed(rows)] if apart else list(range(299, -1, -1))) and newer == got[:-1][::-1]


@pytest.mark.parametrize("rows", [[(DAY, i if i % 3 else None) for i in range(30)], [(DAY, i if i != 50 else None) for i in range(400)]])
def test_a_row_without_a_key_is_said_and_not_lost(duck, rows):
    """Nothing tells it from the others of its instant: the page that shows it is the last one, and says why."""
    engine, r = engine_for(duck("timestamp", rows)), read()
    cmap = columns_for(engine, r, {"since": DAY, "until": DAY + timedelta(days=1)})
    with pytest.raises(q.NotAllowed, match="a row has no 'id'"):
        every_page(r, engine, cmap, 7)


def test_a_percent_and_an_underscore_are_plain_characters(duck):
    url = duck("timestamp", [(DAY, 1), (DAY, 2), (DAY, 3)])
    con = duckdb.connect(url.removeprefix("duckdb:///"))
    con.execute("update app_log set message = case id when 1 then '50% of a_b' when 2 then '50 of axb' else 'back\\slash' end")
    con.close()
    engine, r = engine_for(url), read()
    for typed, ids in (("50%", [1]), ("%", [1]), ("A_B", [1]), ("_", [1]), ("\\", [3]), ("50", [2, 1])):
        assert list(run(engine, explore.rows(look(r, dialect_of(engine), search=typed, columns_map=columns_for(engine, r, {"since": DAY, "until": DAY}))))["id"]) == ids


def test_rows_less_than_a_microsecond_apart_are_not_lost(duck):
    """Python's clock has no nanoseconds: the time a page reads on from is not quite that of its last row."""
    rows = [(f"2026-12-01 05:00:00.123456{n:03d}", (n * 37) % 1000) for n in range(0, 1000, 20)]
    engine, r = engine_for(duck("timestamp_ns", rows)), read()
    cmap = columns_for(engine, r, {"since": DAY, "until": DAY + timedelta(days=1)})
    for limit in (1, 7, 20):
        got, newer = every_page(r, engine, cmap, limit)
        assert got == [i for _, i in reversed(rows)] and newer == got[:-1][::-1]


@pytest.mark.parametrize("zone", ["Europe/Paris", "America/New_York", "Asia/Kathmandu", "Australia/Lord_Howe", "America/Havana", None])
@pytest.mark.parametrize("local", [False, True])
def test_the_bars_of_a_zone_are_cut_on_its_clock(duck, zone, local):
    """A year around both changes of the clock, a row every 50 minutes."""
    start = datetime(2026, 1, 1)
    rows = [(start + timedelta(minutes=50 * i), i) for i in range(366 * 24 * 60 // 50)]
    r = parse_report(yaml.safe_dump({**yaml.safe_load(text()), "explore": {**EXPLORE, "longest": "366d", "longest_for": {}}, "parameters": [
        {"name": n, "type": "timestamp", "local_time": local} for n in ("since", "until")], "result_columns": [
        {"name": "logged", "type": "timestamp", "local_time": local}, {"name": "id", "type": "integer"}, {"name": "service"}, {"name": "message"}]}))
    r = r.placed(Board(time_zone=zone, first_day="sunday"))
    engine = engine_for(duck("timestamp", rows))
    field = r.field_map["logged"]
    cmap = columns_for(engine, r, {"since": start, "until": start})
    for since, days in ((datetime(2026, 3, 1, 3, 20), 50), (datetime(2026, 10, 1, 7), 60), (datetime(2026, 10, 20), 12), (datetime(2026, 3, 27), 3.5), (datetime(2026, 1, 2), 360)):
        until = since + timedelta(days=days)
        lo, hi = (field.typed(x) for x in (since, until))  # the parameters are as the column is
        b = explore.bars(look(r, dialect_of(engine), since=lo, until=hi, columns_map=cmap))
        bars = b.counted(run(engine, b.statement).itertuples(index=False))
        assert {at: n for at, n in bars if n} == dict(Counter(b.start_of(at) for at, _ in rows if lo <= at < hi))
        assert len(bars) <= explore.MAX_BARS + 1 and [at for at, _ in bars] == list(b.starts())
        last = times.wall(hi - timedelta(microseconds=1), field.zone)
        assert bars[-1][0] <= hi - timedelta(microseconds=1) < bars[-1][0] + b.step + timedelta(hours=1)
        assert b.step < timedelta(days=1) or b.step > timedelta(days=1) or times.wall(bars[-1][0], field.zone).date() == last.date()
        for at, _ in bars:
            there = times.wall(at, field.zone)
            if b.step >= timedelta(days=1) and zone != "America/Havana":  # whose midnight may not exist
                assert (there.hour, there.minute) == (0, 0) and (b.step == timedelta(days=1) or there.weekday() == 6)
            elif b.step >= timedelta(hours=2) and zone not in ("America/Havana", "Australia/Lord_Howe"):
                assert there.minute == 0 and (there.hour % (b.step // timedelta(hours=1)) == 0 or there.hour == 3)  # 3: when 2 o'clock is skipped


# --- validate and check --------------------------------------------------------------------------------------------------------

def folder(tmp_path, url, *args, access="", **more):
    (tmp_path / "log.yml").write_text(text(*args, **more))
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"logs": url}))
    if access:
        (tmp_path / "access.yml").write_text(access)
    return str(tmp_path)


WHEN = ["-p", "since=2026-12-01T00:00:00Z", "-p", "until=2026-12-02T00:00:00Z"]


def test_check_runs_the_page_s_queries(duck, tmp_path, capsys):
    url = duck("timestamp", [(at, i) for at, i in logged()])
    assert main(["check", folder(tmp_path, url), *WHEN]) == 0
    assert "explore" not in capsys.readouterr().err


@pytest.mark.parametrize("where, said", [
    (":since is not null and :until is not null", ["1971, it gives rows", "logged < :until", "2100, it gives rows", "logged >= :since"]),
    ("logged >= :since and :until is not null", ["2100, it gives rows"][:0] + ["1971, it gives rows"]), ("logged < :until and :since is not null", ["2100, it gives rows"]),
    ("(logged >= :since and logged < :until) or logged is null", ["1971", "2100"])])
def test_check_proves_that_the_sql_limits_its_rows(duck, tmp_path, capsys, where, said):
    url = duck("timestamp", logged())
    assert main(["check", folder(tmp_path, url, f"select * from app_log where {where}"), *WHEN]) == 1
    err = capsys.readouterr()
    for s in said:
        assert s in err.out + err.err
    assert ("2100, it" in err.out + err.err) is any("2100" in s for s in said)


@pytest.mark.parametrize("more", [[(DAY, 1), (DAY, 1)], [(DAY, None)]])
def test_check_says_that_a_key_does_not_tell_rows_apart(duck, tmp_path, capsys, more):
    assert main(["check", folder(tmp_path, duck("timestamp", [(DAY, 5), (DAY + timedelta(hours=1), 5), *more])), *WHEN]) == 1
    said = capsys.readouterr()
    assert "explore.key: 'id' does not tell rows apart" in said.out + said.err


def test_check_says_what_it_did_not_prove(duck, tmp_path, capsys):
    rows = [(at, i) for at, i in logged()]
    where = folder(tmp_path, duck("timestamp", rows))
    assert main(["check", where]) == 0  # the last hour has no row
    said = capsys.readouterr()
    assert "not proved that the `sql` limits its rows to the period, nor that the key" in said.out + said.err
    assert main(["check", where, "--probe-only"]) == 0
    assert "explore" not in capsys.readouterr().err
    where = folder(tmp_path, duck("timestamp", []), SQL + " and service in (:reader_services)", access="reader: {services: [{everyone: true, values: [pay]}]}\n")
    main(["check", where, *WHEN])
    said = capsys.readouterr()
    assert "a reader without values, who has no row" in said.out + said.err


@pytest.mark.parametrize("more, options, said", [
    ({"rules": [{"param": "since", "rule": "min", "value": "2020-01-01"}]}, [], None), ({"rules": [{"param": "until", "rule": "max", "value": "2030-01-01"}]}, [], None),
    ({}, ["-p", "since=2026-01-01T00:00:00Z"], "explore: the period is longer than 7d"),
    ({"sql": "select cast(logged as varchar) as logged, id, customer, service, message, secret from app_log where logged >= :since and logged < :until"}, [], "explore: ")])
def test_check_goes_on_to_the_next_report(duck, tmp_path, capsys, more, options, said):
    """A rule of the report is not for the two years that ``check`` tries; what the page would refuse is the report's error."""
    where = folder(tmp_path, duck("timestamp", logged()), **more)
    (tmp_path / "other.yml").write_text(text(id="zz_other"))
    code = main(["check", where, *WHEN, *(x.replace("since=", "app_log:since=") for x in options)])
    got = capsys.readouterr()
    assert "ok     zz_other" in got.out and "Traceback" not in got.out + got.err
    assert (code, "ok     app_log" in got.out) == ((1, False) if said else (0, True)) and (said or "") in got.err


def test_check_stops_a_query_at_explore_s_own_limit(duck, tmp_path, capsys):
    slow = "select l.* from app_log l, (select sum(a.range * b.range) as n from range(300000) a, range(300000) b) s where s.n > 0 and logged >= :since and logged < :until"
    where = folder(tmp_path, duck("timestamp", logged()), slow, over={"timeout": "1s"})
    from yamlboard import cli
    from yamlboard.engine import Workspace

    ws = Workspace.open(where)
    r = ws.reports["app_log"]
    wrong, unclear = cli._explore_errors(r, ws, {"since": DAY, "until": DAY + timedelta(days=1)}, None)
    assert not wrong and len(unclear) == 5 and all("took more than 1 s and was stopped" in u for u in unclear)


def test_validate_asks_who_may_explore_and_says_which_limit_counts(tmp_path, capsys):
    allow = "providers: {company: Company}\nallow: {emails: [ann@example.com]}\nrights:\n  support: {emails: [ann@example.com]}\n"
    where = folder(tmp_path, {"url": "duckdb:///x.duckdb", "timeout": "5s"})
    assert main(["validate", where]) == 0
    said = capsys.readouterr()
    assert "stops its queries after 5 s" in said.out + said.err and "everyone who signs in" not in said.out + said.err
    (tmp_path / "access.yml").write_text(allow)
    main(["validate", where])
    said = capsys.readouterr()
    assert "explore: everyone who signs in can look for any row" in said.out + said.err
    folder(tmp_path, "duckdb:///x.duckdb", rights=["support"])
    main(["validate", where])
    said = capsys.readouterr()
    assert "explore:" not in said.out + said.err


def test_the_design_s_example_loads():
    from pathlib import Path

    written = (Path(__file__).parents[1] / "docs/design/explore.md").read_text(encoding="utf-8")
    r = parse_report(re.search(r"```yaml\n(.*?)```", written, re.DOTALL)[1].replace(", around: 5m", ""))
    assert r.explore.longest_for == {"customer_id": 30 * 86400, "request_id": 30 * 86400}
    assert [f.name for f in explore.opened(r).fields if not f.filterable] == ["message"]
