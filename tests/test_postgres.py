"""Runs only with YAMLBOARD_TEST_PG_URL set, e.g. postgresql+psycopg://postgres:pw@localhost:55432/postgres."""

import os
from datetime import date

import pytest

from yamlboard import query as q
from yamlboard.engine import columns_for, dialect_of, engine_for, run
from yamlboard.schema import Aggregation as A
from yamlboard.schema import Grain, Report

URL = os.environ.get("YAMLBOARD_TEST_PG_URL")
pytestmark = pytest.mark.db("postgres")  # skipped without the URL: tests/conftest.py

REPORT = Report.model_validate({
    "id": "pg", "title": "PG", "datasource": "pg",
    "parameters": [{"name": "since", "type": "date", "required": True}],
    # orderDate folds to orderdate; "Kind" stays case-sensitive: both must resolve from the YAML names.
    "sql": """
        select d::date as orderDate, (array['a','b',null])[1 + i % 3] as "Kind", i::int as qty
        from generate_series(1, 90) i, lateral (select date '2026-01-01' + i as d) x
        where d >= cast(:since as date)
    """,
    "fields": [
        {"name": "orderDate", "type": "date", "filterable": True, "groupable_rows": True, "grains": ["month"]},
        {"name": "KIND", "filterable": True, "groupable": True},
        {"name": "qty", "type": "integer", "filterable": True, "measures": ["sum", "median"]},
    ],
})
P = {"since": date(2026, 1, 1)}


@pytest.fixture(scope="module")
def pg():
    engine = engine_for(URL)
    assert dialect_of(engine).name == "postgresql"
    return engine, dialect_of(engine), columns_for(engine, REPORT, P)


def test_aggregate(pg):
    engine, d, cmap = pg
    df = run(engine, q.aggregate(REPORT, d, P, rows=[q.Group("orderDate", Grain.MONTH)], columns=[q.Group("KIND")],
                                 measures=[q.Measure("qty", A.SUM)], columns_map=cmap))
    assert list(df.columns) == ["orderDate", "KIND", "sum_qty"]
    assert df["sum_qty"].sum() == sum(range(1, 91))
    df = run(engine, q.aggregate(REPORT, d, P, measures=[q.Measure("qty", A.MEDIAN)], columns_map=cmap))
    assert df["median_qty"].iloc[0] == 45.5


def test_filters_and_distinct(pg):
    engine, d, cmap = pg
    n = lambda *f: run(engine, q.count(REPORT, d, P, list(f), columns_map=cmap))["n"].iloc[0]
    assert n(q.Filter("KIND", "in", ("a", None))) + n(q.Filter("KIND", "not_in", ("a", None))) == 90
    assert n(q.Filter("qty", "between", (10, 20))) + n(q.Filter("qty", "not_between", (10, 20))) == 90
    assert n(q.Filter("orderDate", "between", ("2026-02-01", "2026-02-28"))) == 28
    values = run(engine, q.distinct_values(REPORT, d, P, "KIND", columns_map=cmap))["KIND"].tolist()
    assert values[:2] == ["a", "b"] and len(values) == 3


def test_detail(pg):
    engine, d, cmap = pg
    df = run(engine, q.detail(REPORT, d, P, order_by="qty", descending=True, limit=3, offset=1, columns_map=cmap))
    assert df["qty"].tolist() == [89, 88, 87]


def test_sessions_stay_in_utc(pg):
    engine, _, _ = pg
    for _ in range(2):  # the SET must survive run()'s rollback on a pooled connection
        df = run(engine, q.Statement("select current_setting('TimeZone') as tz, now() as t", {}))
        assert df["tz"].iloc[0] == "UTC" and str(df["t"].dt.tz) == "UTC"


def test_reader_values_bind_one_by_one(pg):
    """Row-level security: ``IN (:reader_kinds)`` becomes one bind per value, ``IN (NULL)`` for none."""
    engine, d, _ = pg
    report = Report.model_validate({**REPORT.model_dump(by_alias=False, exclude={"folder"}),
                                    "sql": REPORT.sql + " and (array['a','b',null])[1 + i % 3] in (:reader_kinds)"})

    def n(*kinds):
        params = {**P, **q.reader_params({"kinds": kinds})}
        return int(run(engine, q.count(report, d, params, columns_map=columns_for(engine, report, params)))["n"].iloc[0])

    assert (n("a"), n("a", "b"), n()) == (30, 60, 0)
    assert n("a' or 'x'='x") == 0   # a value, not SQL


# --- connections the server cuts -----------------------------------------------------------------------------------

@pytest.fixture
def cut():
    """An engine of its own, and ``cut(state)``: the server closes its connections that are in this state."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    engine = engine_for(make_url(URL).update_query_dict({"application_name": "yb_cut"}).render_as_string(hide_password=False))
    admin = create_engine(URL, isolation_level="AUTOCOMMIT")

    def do(state: str) -> int:
        with admin.connect() as con:
            return con.execute(text("select count(pg_terminate_backend(pid)) from pg_stat_activity "
                                    "where application_name = 'yb_cut' and state = :state"), {"state": state}).scalar()

    with admin.connect() as con:
        con.execute(text("drop sequence if exists yb_ran"))
        con.execute(text("create sequence yb_ran"))
        yield engine, do, lambda: con.execute(text("select last_value from yb_ran")).scalar()
        con.execute(text("drop sequence yb_ran"))
    engine.dispose()
    admin.dispose()


def test_connections_cut_while_idle_are_opened_again(cut):
    from concurrent.futures import ThreadPoolExecutor

    engine, do, _ = cut
    with ThreadPoolExecutor(4) as pool:
        def four():
            return [df["n"][0] for df in pool.map(lambda n: run(engine, q.Statement("select 1 as n, pg_sleep(0.3)", {})), range(4))]
        assert four() == [1] * 4
        assert do("idle") == 4
        assert four() == [1] * 4
    assert run(engine, q.Statement("show timezone", {})).iloc[0, 0] == "UTC"   # a new connection is set as the first


def test_a_statement_cut_while_it_runs_fails_and_is_not_run_again(cut):
    import threading
    import time

    from yamlboard.engine import DB_ERRORS, error_text

    engine, do, times_run = cut
    run(engine, q.Statement("select 1", {}))

    def later():
        until = time.monotonic() + 10
        while not do("active") and time.monotonic() < until:
            time.sleep(0.05)

    killer = threading.Thread(target=later)
    killer.start()
    with pytest.raises(DB_ERRORS) as failed:
        run(engine, q.Statement("select nextval('yb_ran'), pg_sleep(8)", {}))
    killer.join()
    assert "terminating connection" in error_text(failed.value)
    assert times_run() == 1   # a sequence is not rolled back
