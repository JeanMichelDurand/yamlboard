"""PostgreSQL's own behaviour; the reports it runs as every database does are in tests/test_sql_databases.py. Only with
YAMLBOARD_TEST_PG_URL set, e.g. postgresql+psycopg://postgres:pw@localhost:55432/postgres."""

import os

import pytest
from sqlalchemy import make_url

from tests.conftest import db_url
from yamlboard import query as q
from yamlboard.dialects import for_name
from yamlboard.engine import engine_for, run

URL = os.environ.get("YAMLBOARD_TEST_PG_URL")
pytestmark = pytest.mark.db("postgres")  # skipped without the URL: tests/conftest.py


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


@pytest.mark.parametrize("url, given", [
    ("postgresql+psycopg://h/d", {"prepare_threshold": None}), ("postgresql+psycopg://h/d?prepare_threshold=7", {"prepare_threshold": 7}),
    ("postgresql+psycopg://h/d?prepare_threshold=none", {"prepare_threshold": None}), ("postgresql+psycopg2://h/d", {}),
    ("postgresql+pg8000://h/d", {})])
def test_what_the_driver_is_told_of_prepared_statements(url, given):
    assert for_name("postgresql").connect_args(make_url(url)) == given


@pytest.mark.db("postgres")
def test_no_statement_is_prepared_unless_the_address_asks():
    """In one transaction, as the board's rollback would hide it."""
    def prepared(url):
        with engine_for(url).connect() as con:
            for _ in range(20):
                con.exec_driver_sql("SELECT 1")
            return con.exec_driver_sql("SELECT count(*) FROM pg_prepared_statements").scalar()

    url = make_url(db_url("postgres"))
    assert prepared(url.render_as_string(hide_password=False)) == 0
    asked = url.update_query_dict({"prepare_threshold": "3"}).render_as_string(hide_password=False)
    assert prepared(asked) == 1
