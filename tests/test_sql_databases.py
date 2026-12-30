"""The same report on every SQL database yamlboard reads, besides DuckDB.

SQLite always runs. The others are marked ``db`` and run when their URL is set (``tests/conftest.py``), e.g. with
the containers of docs/development.md:
``YAMLBOARD_TEST_PG_URL=postgresql+psycopg://yb:yb@127.0.0.1:55432/yb``,
``YAMLBOARD_TEST_MARIADB_URL=mariadb+pymysql://yb:yb@127.0.0.1:53306/yb``,
``YAMLBOARD_TEST_ORACLE_URL=oracle+oracledb://yb:yb@127.0.0.1:51521/?service_name=FREEPDB1``,
``YAMLBOARD_TEST_CLICKHOUSE_URL=clickhousedb://yb:yb@127.0.0.1:58123/yb``,
``YAMLBOARD_TEST_TRINO_URL=trino://yb@127.0.0.1:58080/memory/default``,
``YAMLBOARD_TEST_SNOWFLAKE_URL=snowflake://user:pw@account/db/schema?warehouse=wh``.
"""

from datetime import date, datetime, timedelta

import pandas as pd
import pytest
import yaml
from sqlalchemy import Column, Date, Integer, MetaData, String, Table, create_engine, insert

from tests.conftest import db_url
from yamlboard import discover, gantt
from yamlboard import query as q
from yamlboard.dialects import DIALECTS, for_name
from yamlboard.engine import Workspace, columns_for, dialect_of, engine_for, run
from yamlboard.schema import Aggregation as A
from yamlboard.schema import Grain, Report

# dialect name -> its ``db`` marker name in tests/conftest.py
SERVERS = {"postgresql": "postgres", "mariadb": "mariadb", "oracle": "oracle", "snowflake": "snowflake",
           "clickhousedb": "clickhouse", "trino": "trino"}
# ``yb_orders`` where SQLAlchemy's own statements do not do: ClickHouse's columns hold no NULL unless their type says so, its
# tables name an engine; Trino inserts row by row, a query each.
OWN_DDL = {
    "clickhousedb": ["create table yb_orders (order_date Date32, kind Nullable(String), qty Int32) engine MergeTree order by qty",
                     "insert into yb_orders select toDate32('2026-01-01') + number, ['a', 'b', NULL][number % 3 + 1], "
                     + "number from numbers(1, 90)"],
    "trino": ["create table yb_orders (order_date date, kind varchar(10), qty integer)",
              "insert into yb_orders select date_add('day', n, date '2026-01-01'), element_at(array['a', 'b', null], n % 3 + 1), "
              + "cast(n as integer) from unnest(sequence(1, 90)) t(n)"]}
START = date(2026, 1, 1)
P = {"since": START}


def _fill(url: str) -> None:
    """``yb_orders``: 90 days from 2026-01-02, kind a, b or NULL in turn, qty 1 to 90."""
    engine = create_engine(url)
    meta = MetaData()
    if own := OWN_DDL.get(engine.dialect.name):
        with engine.connect() as con:
            for sql in ("drop table if exists yb_orders", *own):
                con.exec_driver_sql(sql.replace("%", "%%") if engine.dialect.paramstyle == "pyformat" else sql)
        engine.dispose()
        return
    table = Table("yb_orders", meta, Column("order_date", Date), Column("kind", String(10)), Column("qty", Integer))
    meta.drop_all(engine, checkfirst=True)
    meta.create_all(engine)
    rows = [{"order_date": START + timedelta(days=i), "kind": ["a", "b", None][i % 3], "qty": i} for i in range(1, 91)]
    with engine.begin() as con:
        con.execute(insert(table), rows)
    engine.dispose()


def _report_yaml(name: str) -> dict:
    d = for_name(name)
    measures = ["sum", "median", "p90", "p95"] if d.has_median else ["sum"]
    return {
        "id": "orders", "title": "Orders", "datasource": "db",
        "parameters": [{"name": "since", "type": "date", "required": True}],
        # orderDate folds as the database folds it; "Kind" keeps its case: both resolve from the YAML names.
        "sql": f"select order_date as orderDate, kind as {d.quote('Kind')}, qty from yb_orders "
               "where order_date >= :since",
        "fields": [
            {"name": "orderDate", "type": "date", "filterable": True, "groupable_rows": True,
             "grains": [g.value for g in Grain if g not in (Grain.MINUTE, Grain.HOUR)]},
            {"name": "KIND", "filterable": True, "groupable": True},
            {"name": "qty", "type": "integer", "filterable": True, "measures": measures},
        ],
    }


def _report(name: str) -> Report:
    return Report.model_validate(_report_yaml(name))


@pytest.fixture(scope="module", params=["sqlite", *(pytest.param(n, marks=pytest.mark.db(s)) for n, s in SERVERS.items())])
def db(request, tmp_path_factory):
    name = request.param
    url = f"sqlite:///{tmp_path_factory.mktemp('sqlite') / 'w.db'}" if name == "sqlite" else db_url(SERVERS[name])
    _fill(url)
    engine = engine_for(url)
    d = dialect_of(engine)
    assert d is DIALECTS[name]
    report = _report(name)
    return engine, d, report, columns_for(engine, report, P)


def test_aggregate_by_month(db):
    engine, d, report, cmap = db
    df = run(engine, q.aggregate(report, d, P, rows=[q.Group("orderDate", Grain.MONTH)], columns=[q.Group("KIND")],
                                 measures=[q.Measure("qty", A.SUM)], columns_map=cmap))
    assert list(df.columns) == ["orderDate", "KIND", "sum_qty"]
    assert df["sum_qty"].sum() == sum(range(1, 91))
    assert sorted(pd.to_datetime(df["orderDate"]).dt.strftime("%Y-%m-%d").unique()) == [
        "2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01"]


@pytest.mark.parametrize("grain", [Grain.DAY, Grain.WEEK, Grain.MONTH, Grain.QUARTER, Grain.YEAR])
def test_every_grain_starts_its_period(db, grain):
    engine, d, report, cmap = db
    df = run(engine, q.aggregate(report, d, P, rows=[q.Group("orderDate", grain)], columns_map=cmap))
    starts = pd.to_datetime(df["orderDate"])
    assert df["count"].sum() == 90
    assert (starts.dt.time == pd.Timestamp(0).time()).all()
    expected = {Grain.DAY: 90, Grain.WEEK: 14, Grain.MONTH: 4, Grain.QUARTER: 2, Grain.YEAR: 1}[grain]
    assert len(starts) == expected
    if grain is Grain.WEEK:
        assert (starts.dt.dayofweek == 0).all() and starts.dt.strftime("%Y-%m-%d").iloc[0] == "2025-12-29"
    if grain in (Grain.MONTH, Grain.QUARTER, Grain.YEAR):
        assert (starts.dt.day == 1).all()
    if grain is Grain.QUARTER:
        assert starts.dt.month.tolist() == [1, 4]


# 23:00 in New York on 1 January is 04:00 on the 2nd in UTC. Oracle's driver drops the zone of `at`.
_ZONED = """select id, at, cast(at as timestamp with local time zone) as local_at, plain from (
select 1 as id, timestamp '2026-01-01 23:00:00 -05:00' as at, timestamp '2026-01-02 04:00:00' as plain from dual union all
select 2, timestamp '2026-01-02 04:00:00 +00:00', timestamp '2026-01-02 04:00:00' from dual union all
select 3, timestamp '2026-01-02 08:30:00 Asia/Tokyo', timestamp '2026-01-01 23:30:00' from dual union all
select 4, null, null from dual)"""


def test_only_a_column_with_a_lost_zone_is_converted_and_not_in_a_filter():
    report, d = _report("oracle"), for_name("oracle")
    group, day = q.Group("orderDate", Grain.DAY), q.Filter("orderDate", "between", ("2026-01-01", None))
    names = {"orderDate": "ORDERDATE", "KIND": "Kind", "qty": "QTY"}
    plain, zoned = (q.aggregate(report, d, P, [day], rows=[group], columns_map={**names, "orderDate": c}).sql
                    for c in ("ORDERDATE", q.ZonedColumn("ORDERDATE")))
    utc = """CAST("ORDERDATE" AT TIME ZONE 'UTC' AS TIMESTAMP(9))"""
    assert "AT TIME ZONE" not in plain and zoned.count(utc) == 3 and zoned.replace(utc, '"ORDERDATE"') == plain
    assert 'WHERE "ORDERDATE" >= ' in zoned


@pytest.fixture
def zoned_table():
    """The rows of ``_ZONED`` in a table: Oracle does not plan it as rows made in the query."""
    engine = create_engine(db_url("oracle"))
    drop = "begin execute immediate 'drop table yb_zoned'; exception when others then null; end;"
    with engine.begin() as con:
        con.exec_driver_sql(drop)
        con.exec_driver_sql(f"create table yb_zoned as {_ZONED}")
    yield "select * from yb_zoned"
    with engine.begin() as con:
        con.exec_driver_sql(drop)
    engine.dispose()


@pytest.mark.db("oracle")
@pytest.mark.parametrize("stored", [False, True])
def test_oracles_time_zones_are_read_in_utc(zoned_table, stored):
    engine = engine_for(db_url("oracle"))
    d = dialect_of(engine)
    names = ("at", "local_at", "plain")
    report = Report.model_validate({
        "id": "z", "title": "Z", "datasource": "db", "sql": zoned_table if stored else _ZONED, "fields": [
            {"name": "id", "type": "integer", "measures": ["sum"]},
            *({"name": n, "type": "timestamp", "filterable": True, "groupable": True, "grains": ["hour", "day", "month"],
               "measures": ["count", "count_distinct"]} for n in names)]})
    cmap = columns_for(engine, report, {})
    assert [n for n, c in cmap.items() if isinstance(c, q.ZonedColumn)] == ["at"]

    def same(make):
        """The three columns hold the same instants: each statement gives the same for them all."""
        one, *others = ([[str(v) for v in row] for row in run(engine, make(n)).itertuples(index=False)] for n in names)
        assert others == [one, one]
        return one

    late, early = "2026-01-02 04:00:00+00:00", "2026-01-01 23:30:00+00:00"
    rows = run(engine, q.detail(report, d, {}, order=[("id", False)], columns_map=cmap))
    assert [str(v) for v in rows["at"]] == [late, late, early, "NaT"]
    for desc in (False, True):
        same(lambda n, desc=desc: q.detail(report, d, {}, order=[(n, desc), ("id", False)], columns_map={
            **cmap, "at": cmap[n], "local_at": cmap[n], "plain": cmap[n]}))
    assert [r[0] for r in same(lambda n: q.distinct_values(report, d, {}, n, columns_map=cmap))] == [early, late, "NaT"]
    for grain in (None, Grain.HOUR, Grain.DAY, Grain.MONTH):
        same(lambda n, grain=grain: q.aggregate(report, d, {}, rows=[q.Group(n, grain)], columns_map=cmap))
    days = same(lambda n: q.aggregate(report, d, {}, rows=[q.Group(n, Grain.DAY)], columns_map=cmap))
    assert [(r[0][:10], r[1]) for r in days] == [("2026-01-01", "1"), ("2026-01-02", "2"), ("NaT", "1")]
    assert same(lambda n: q.aggregate(report, d, {}, columns_map=cmap, measures=[
        q.Measure(n, a) for a in (A.COUNT, A.COUNT_DISTINCT)])) == [["3", "2"]]
    same(lambda n: q.extents(report, d, {}, q.Group(n, Grain.MONTH), columns_map=cmap))
    for f, n_rows in ((("between", ("2026-01-02", "2026-01-02")), 2), (("between", (None, "2026-01-01")), 1),
                      (("in", ("2026-01-02T04:00:00Z",)), 2), (("not_in", ("2026-01-02T04:00:00Z",)), 2),
                      (("is_null", ()), 1), (("not_null", ()), 3)):
        assert same(lambda n, f=f: q.count(report, d, {}, [q.Filter(n, *f)], columns_map=cmap)) == [[str(n_rows)]], f


@pytest.mark.db("oracle")
def test_a_board_alert_and_export_read_oracles_zones_in_utc(tmp_path, monkeypatch):
    """The whole way: the board's cache keeps what the probe found, and the commands ask for it."""
    from yamlboard import alerts, board, export_cmd

    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": db_url("oracle")}))
    (tmp_path / "z.yml").write_text(yaml.safe_dump({
        "id": "z", "title": "Z", "datasource": "db", "sql": _ZONED,
        "fields": [{"name": "id", "type": "integer", "measures": ["sum"]},
                   {"name": "at", "type": "timestamp", "filterable": True, "groupable": True, "grains": ["day"]}],
        "view": {"rows": [{"field": "at", "grain": "day"}], "measures": [{"field": "id", "aggregation": "sum"}]},
        "alerts": [{"name": "a", "measure": {"field": "id", "aggregation": "sum"}, "date": "at", "period": "yesterday",
                    "when": {"above": 0}, "notify": ["c"]}]}))
    out = tmp_path / "z.csv"
    for view, expected in (("detail", "2026-01-02"), ("aggregate", "2026-01-02")):
        assert export_cmd.export_report(str(tmp_path), "z", view=view, fmt="csv", out=str(out)) == (0, "")
        text = out.read_text("utf-8-sig")
        assert expected in text and "23:00" not in text
    ws = Workspace.open(tmp_path)
    assert not ws.errors
    report = ws.reports["z"]
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-01-03")
    reading, = alerts.evaluate(report, report.alerts[0], ws.url(report), {}).values()
    assert reading.value == "3"  # the two rows of 2 January, in UTC
    monkeypatch.setattr(board.st, "session_state", {})
    board.st.cache_data.clear()
    for _ in range(2):  # the second from the cache
        cmap = board.resolved_columns(ws.url(report), report.model_dump_json(), {})
        assert isinstance(cmap["at"], q.ZonedColumn)


@pytest.mark.parametrize("agg, value", [(A.MEDIAN, 45.5), (A.P90, 81.1), (A.P95, 85.55)])
def test_median_and_percentiles(db, agg, value):
    engine, d, report, cmap = db
    stmt = lambda: q.aggregate(report, d, P, measures=[q.Measure("qty", agg)], columns_map=cmap)
    if not d.has_median:
        # its report cannot list them, or it would not load: here one that does, as after a change of datasource
        report = report.model_copy(update={"fields": [f.model_copy(update={"measures": [*(f.measures or []), agg]})
                                                      if f.name == "qty" else f for f in report.fields]})
        with pytest.raises(q.NotAllowed, match=f"{agg.value} is not available on {d.name}"):
            stmt()
        return
    try:
        df = run(engine, stmt())
    except Exception as e:  # SQLite built without its percentile functions (Python before 3.14)
        if d.name == "sqlite" and "no such function" in str(e):
            pytest.skip("this SQLite has no percentile functions")
        raise
    assert float(df[f"{agg.value}_qty"].iloc[0]) == pytest.approx(value, abs=1e-9)


def test_filters_and_distinct(db):
    engine, d, report, cmap = db
    n = lambda *f: run(engine, q.count(report, d, P, list(f), columns_map=cmap))["n"].iloc[0]
    assert n(q.Filter("KIND", "in", ("a", None))) + n(q.Filter("KIND", "not_in", ("a", None))) == 90
    assert n(q.Filter("qty", "between", (10, 20))) + n(q.Filter("qty", "not_between", (10, 20))) == 90
    assert n(q.Filter("orderDate", "between", ("2026-02-01", "2026-02-28"))) == 28
    assert n(q.Filter("KIND", "contains", ("A",))) == 30  # ignoring case
    assert n(q.Filter("KIND", "contains", ("%",))) == 0   # a wildcard is a plain character
    values = run(engine, q.distinct_values(report, d, P, "KIND", columns_map=cmap))["KIND"].tolist()
    assert values[:2] == ["a", "b"] and len(values) == 3


def test_detail_pages(db):
    engine, d, report, cmap = db
    df = run(engine, q.detail(report, d, P, order_by="qty", descending=True, limit=3, offset=1, columns_map=cmap))
    assert df["qty"].tolist() == [89, 88, 87]
    df = run(engine, q.detail(report, d, P, order_by="qty", limit=2, columns_map=cmap))
    assert df["qty"].tolist() == [1, 2]


def test_integer_and_nulls_last(db):
    engine, d, _, _ = db
    sql = (f"SELECT {d.integer('floor(qty / 0.5)')} AS n FROM yb_orders WHERE qty IN (3, 4) "
           f"ORDER BY {d.desc_nulls_last('qty')}")
    assert run(engine, q.Statement(sql, {})).iloc[:, 0].tolist() == [8, 6]


def test_discovery(db):
    engine, _, _, _ = db
    tables = discover.tables(engine)
    row = tables[tables["table"].str.lower() == "yb_orders"]
    assert len(row) == 1 and row["type"].iloc[0] == "table"
    cols = discover.columns(engine, row["schema"].iloc[0], row["table"].iloc[0])
    assert cols["column"].str.lower().tolist() == ["order_date", "kind", "qty"]
    assert cols["nullable"].dtype == bool


def test_gantt_rows(db):
    engine, d, _, _ = db
    report = Report.model_validate({
        "id": "plan", "title": "Plan", "datasource": "db", "sql": "select order_date, kind, qty from yb_orders",
        "fields": [{"name": "order_date", "type": "date"}, {"name": "kind", "filterable": True}, {"name": "qty", "type": "integer"}],
        "gantt": {"start": "order_date", "end": "order_date", "label": "qty", "color": "kind",
                  "planned_start": "order_date", "planned_end": "order_date"}})
    stmt = q.gantt_rows(report, d, {}, [q.Filter("kind", "in", ("a",))], columns_map=columns_for(engine, report, {}))
    b = gantt.bars(run(engine, stmt), report, datetime(2026, 12, 1))
    assert b.lines[:2] == ["3", "6"] and len(b.rows) == 30 and b.refused == 0
    assert (b.rows["from"].iloc[0], b.rows["to"].iloc[0], b.rows["lasts"].iloc[0]) == ("2026-01-04", "2026-01-04", "1 day")


def test_sessions_stay_in_utc(db):
    engine, d, _, _ = db
    sql = {"postgresql": "SELECT current_setting('TimeZone') AS tz", "mariadb": "SELECT @@session.time_zone AS tz", "oracle": "SELECT SESSIONTIMEZONE AS tz FROM dual",
           "snowflake": "SELECT CURRENT_TIMESTAMP()::varchar AS tz", "clickhousedb": "SELECT timezone() AS tz",
           "trino": "SELECT current_timezone() AS tz"}.get(d.name)
    if sql is None:
        pytest.skip(f"{d.name} has no session time zone")
    for _ in range(2):  # the SET must survive run()'s rollback on a pooled connection
        tz = str(run(engine, q.Statement(sql, {})).iloc[0, 0])
        assert tz in ("+00:00", "UTC") or tz.endswith(("+0000", "Z"))


# --- the SQL each dialect writes: no database needed -------------------------


def test_every_sqlalchemy_name_has_its_dialect():
    assert {"duckdb", "postgresql", "snowflake", "oracle", "mariadb", "mysql", "sqlite"} <= set(DIALECTS)
    assert DIALECTS["mysql"] is DIALECTS["mariadb"]


def test_fragments():
    s, o, m, lite = (DIALECTS[n] for n in ("snowflake", "oracle", "mariadb", "sqlite"))
    assert o.limit(10, 20) == "OFFSET 20 ROWS FETCH NEXT 10 ROWS ONLY" and o.limit(5) == "FETCH NEXT 5 ROWS ONLY"
    assert s.limit(10, 20) == "LIMIT 10 OFFSET 20"
    assert o.trunc(Grain.WEEK, "d") == "GREATEST(TRUNC(d, 'IW'), DATE '0001-01-01')" and s.trunc(Grain.WEEK, "d") == "date_trunc('week', d)"
    assert m.quote("a`b") == "`a``b`" and s.quote('a"b') == '"a""b"'
    # Snowflake and MariaDB read a backslash in a string literal as an escape: Snowflake's ESCAPE needs two.
    assert s.contains("c", ":p").endswith("ESCAPE '\\\\'")
    assert "ESCAPE" not in m.contains("c", ":p")
    assert o.contains("c", ":p").endswith("ESCAPE '\\'") and lite.contains("c", ":p").endswith("ESCAPE '\\'")
    assert m.desc_nulls_last("x") == "x DESC" and o.desc_nulls_last("x") == "x DESC NULLS LAST"
    assert lite.utc_session() is None and s.utc_session() == "ALTER SESSION SET TIMEZONE = 'UTC'"


def test_snowflake_aggregate_sql():
    report = _report("snowflake")
    stmt = q.aggregate(report, DIALECTS["snowflake"], P, rows=[q.Group("orderDate", Grain.MONTH)],
                       measures=[q.Measure("qty", A.MEDIAN)], limit=10)
    assert "date_trunc('month', orderDate)" in stmt.sql and "median(qty)" in stmt.sql
    assert stmt.sql.endswith("LIMIT 10")


def test_mysql_sorts_a_grain_by_what_it_can_tell_is_grouped():
    """Error 1055 under MySQL's default sql_mode for `key IS NULL`; a query without groups must not aggregate."""
    d = DIALECTS["mysql"]
    key = d.trunc(Grain.MONTH, "`d`")
    assert d.asc_group(key) == f"min({key}) IS NULL, {key}" and "min(" not in d.asc(key)


def test_sees_counts_other_values_and_values_without_a_row(db):
    from yamlboard import data_tests
    engine, d, _, _ = db
    # Named as the SQL names them, unquoted: a data test's columns are not matched by case as fields are.
    base = {**_report_yaml(d.name), "sql": "select order_date, kind, qty from yb_orders where order_date >= :since",
            "fields": [{"name": "order_date", "type": "date"}, {"name": "kind"}, {"name": "qty", "type": "integer"}]}

    def numbers(sees):
        report = Report.model_validate({**base, "tests": [{"sees": sees}]})
        return [(int(run(engine, c.statement).iloc[0, 0]), c.listed) for c in data_tests.build(report, d, P)]

    # 30 rows each of a, b and NULL
    assert numbers({"kind": ["a", "b", None]}) == [(0, None), (3, 3)]
    assert numbers({"kind": ["a", "b"]}) == [(30, None), (2, 2)]
    assert numbers({"kind": ["a", "c", None]}) == [(30, None), (2, 3)]
    assert numbers({"kind": [None]}) == [(60, None), (1, 1)]
    assert numbers({"qty": list(range(1, 91))}) == [(0, None), (90, 90)]
    if d.name != "sqlite":  # which has no date type
        assert numbers({"order_date": [START + timedelta(days=i) for i in range(1, 91)]}) == [(0, None), (90, 90)]


@pytest.mark.db("mariadb")
def test_mariadb_data_tests_on_reserved_names(tmp_path):
    """MySQL reserves rank and groups, MariaDB does not; both reserve key."""
    from yamlboard import data_tests
    names = ("rank", "groups", "key", "Plain")
    report = Report.model_validate({
        "id": "r", "title": "R", "sql": "select " + ", ".join(f"1 as `{n}`" for n in names),
        "result_columns": [{"name": n, "type": "integer"} for n in names],
        "tests": [{"not_null": ["rank", "groups", "key", "Plain"]}, {"unique": ["rank", "key"]},
                  {"accepted_values": {"groups": [1]}}]})
    engine = engine_for(db_url("mariadb"))
    checks = data_tests.build(report, dialect_of(engine), {})
    assert len(checks) == 6 and all(run(engine, c.statement).iloc[0, 0] == 0 for c in checks)


def test_a_median_report_is_refused_on_mariadb(tmp_path):
    (tmp_path / "orders.yml").write_text(yaml.safe_dump(_report_yaml("sqlite")), encoding="utf-8")
    (tmp_path / "datasources.yml").write_text('db: "mariadb+pymysql://u:${NOT_SET}@host/db"\n', encoding="utf-8")
    ws = Workspace.open(tmp_path)
    assert "orders" not in ws.reports and "median is not available on mariadb" in ws.errors["orders"]
    (tmp_path / "datasources.yml").write_text('db: "sqlite:///w.db"\n', encoding="utf-8")
    assert "orders" in Workspace.open(tmp_path).reports


def test_periods_map_and_graph(db):
    """The statements whose own result names (``yb_start``, ``yb_lat``, ``yb_source``…) the app reads back."""
    engine, d, _, _ = db
    report = Report.model_validate({
        "id": "places", "title": "Places", "datasource": "db",
        "sql": f"select order_date as orderDate, kind as {d.quote('Kind')}, "
               "case when qty > 45 then 'big' else 'small' end as sized, qty, qty / 10.0 as lat, qty / 20.0 as lon "
               "from yb_orders",
        "fields": [
            {"name": "orderDate", "type": "date", "groupable_rows": True, "grains": ["month"]},
            {"name": "KIND", "groupable": True}, {"name": "sized", "groupable": True},
            {"name": "qty", "type": "integer", "measures": ["sum"]},
            {"name": "lat", "type": "number"}, {"name": "lon", "type": "number"},
        ],
        "map": {"lat": "lat", "lon": "lon", "label": "KIND"},
        "graph": {"source": "KIND", "target": "sized"},
    })
    cmap = columns_for(engine, report, {})
    spans = run(engine, q.extents(report, d, {}, q.Group("orderDate", Grain.MONTH), columns_map=cmap))
    assert list(spans.columns) == ["yb_start", "yb_lo", "yb_hi"] and len(spans) == 4
    levels = run(engine, q.map_levels(report, d, {}, columns_map=cmap))
    assert list(levels.columns) == ["yb_rows", *(f"yb_{i}" for i in range(len(q.GRID)))]
    assert levels["yb_rows"].iloc[0] == 90
    points = run(engine, q.map_points(report, d, {}, measure=q.Measure("qty", A.SUM), columns_map=cmap))
    assert list(points.columns) == ["yb_lat", "yb_lon", "yb_n", "yb_s", "yb_label"] and len(points) == 90
    assert points["yb_s"].sum() == sum(range(1, 91)) and points["yb_n"].sum() == 90
    cells = run(engine, q.map_cells(report, d, {}, q.GRID[0], measure=q.Measure("qty", A.SUM), columns_map=cmap))
    assert {"yb_lat", "yb_lon", "yb_n", "yb_s", "yb_label"} <= set(cells.columns) and cells["yb_n"].sum() == 90
    assert cells["yb_s"].sum() == sum(range(1, 91))
    edges = run(engine, q.graph_edges(report, d, {}, measure=q.Measure("qty", A.SUM), columns_map=cmap))
    # a row with no source (KIND NULL, 30 of them) is no edge
    assert {"yb_source", "yb_target", "yb_n", "yb_m"} <= set(edges.columns) and edges["yb_n"].sum() == 60
    assert edges["yb_m"].tolist() == sorted(edges["yb_m"].tolist(), reverse=True)


def test_reader_values_bind_one_by_one(db):
    """Row-level security: ``IN (:reader_kinds)`` becomes one bind per value, ``IN (NULL)`` for none."""
    engine, d, _, _ = db
    spec = _report_yaml(d.name)
    spec["sql"] += " and kind in (:reader_kinds)"
    report = Report.model_validate(spec)

    def n(*kinds):
        params = {**P, **q.reader_params({"kinds": kinds})}
        return int(run(engine, q.count(report, d, params, columns_map=columns_for(engine, report, params)))["n"].iloc[0])

    assert (n("a"), n("a", "b"), n()) == (30, 60, 0)
    assert n("a' or 'x'='x") == 0   # a value, not SQL
