import gc
import logging
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from yamlboard.engine import Workspace

pytest.register_assert_rewrite("tests.store_contract")  # its asserts explain themselves, as a test file's do

EXAMPLES = Path(__file__).parents[1] / "examples" / "reports"
FIXTURES = Path(__file__).parent / "fixtures"

# ``@pytest.mark.db(name)``: the test needs that database server, and runs only when its URL is set, so a plain
# ``pytest`` stays offline. YAMLBOARD_TEST_REQUIRE (comma-separated names, as CI sets it) turns a missing URL
# into a failure: a CI job whose service is not wired must not go green on skips.
DB_URLS = {"postgres": "YAMLBOARD_TEST_PG_URL", "mariadb": "YAMLBOARD_TEST_MARIADB_URL",
           "oracle": "YAMLBOARD_TEST_ORACLE_URL", "snowflake": "YAMLBOARD_TEST_SNOWFLAKE_URL",
           "timescale": "YAMLBOARD_TEST_TIMESCALE_URL",
           "influxdb3": "YAMLBOARD_TEST_INFLUXDB3_URL", "influxdb2": "YAMLBOARD_TEST_INFLUXDB2_URL",
           "clickhouse": "YAMLBOARD_TEST_CLICKHOUSE_URL",
           "trino": "YAMLBOARD_TEST_TRINO_URL",
           "neo4j": "YAMLBOARD_TEST_NEO4J_URL",  # http://user:password@host:7474
           "arangodb": "YAMLBOARD_TEST_ARANGODB_URL",  # http://user:password@host:8529
           "s3": "YAMLBOARD_TEST_S3_URL", "azure": "YAMLBOARD_TEST_AZURE_URL",  # an emulator's address: tests/test_places.py
           "gcs": "YAMLBOARD_TEST_GCS_URL",
           "replicas": "YAMLBOARD_TEST_REPLICAS_URL"}  # not a database: two boards and a proxy, tests/test_replicas.py
# ``@pytest.mark.browser``: the test drives a browser with Playwright, and runs only when this names one (chromium,
# firefox, webkit). ``browser`` in YAMLBOARD_TEST_REQUIRE does as for a database.
BROWSER = "YAMLBOARD_TEST_BROWSER"


def db_url(name: str) -> str | None:
    return os.environ.get(DB_URLS[name]) or None


def pytest_configure(config):
    if any(map(db_url, DB_URLS)) and config.getoption("dist", "no") == "load":
        config.option.dist = "loadfile"  # with -n: the tests of a file share their tables of the server (yb_orders)
    unknown = set(_required()) - set(DB_URLS) - {"browser"}
    if unknown:
        raise pytest.UsageError(f"YAMLBOARD_TEST_REQUIRE: unknown database {', '.join(sorted(unknown))}; "
                                f"known: {', '.join([*DB_URLS, 'browser'])}")


def _required() -> list[str]:
    return [n.strip() for n in os.environ.get("YAMLBOARD_TEST_REQUIRE", "").split(",") if n.strip()]


def pytest_collection_finish():
    """What the collection made stays to the end: the garbage collector no longer looks through it. ``sources.forget``
    collects around hundreds of tests, whose set-up and clean-up took 147 s in all, 36 s so (4 cores, 2026-12-30)."""
    gc.collect()
    gc.freeze()


def pytest_unconfigure():
    gc.unfreeze()  # else Python 3.14 aborts at its exit once DuckDB is loaded (return code 134, after "passed")


def pytest_runtest_setup(item):
    if item.get_closest_marker("browser") and not os.environ.get(BROWSER):
        if "browser" in _required():
            pytest.fail(f"{BROWSER} not set, and YAMLBOARD_TEST_REQUIRE lists browser")
        pytest.skip(f"{BROWSER} not set")
    for mark in item.iter_markers("db"):
        name = mark.args[0]
        if name not in DB_URLS:
            pytest.fail(f"@pytest.mark.db({name!r}): unknown database; known: {', '.join(DB_URLS)}")
        if not db_url(name):
            if name in _required():
                pytest.fail(f"{DB_URLS[name]} not set, and YAMLBOARD_TEST_REQUIRE lists {name}")
            pytest.skip(f"{DB_URLS[name]} not set")

# 240 orders over 2026-01-01 .. 2026-04-30 (every 12 hours), 4 regions, every 7th unpaid, every 10th
# without a channel; 12 customers; a view on the North orders; an empty table in another schema.
WAREHOUSE_SQL = """
CREATE SCHEMA sales;
CREATE TABLE sales.customers AS
SELECT i AS customer_id, 'C' || lpad(CAST(i AS VARCHAR), 2, '0') AS customer_name,
       ['retail', 'pro'][1 + i % 2] AS segment
FROM range(1, 13) t(i);
CREATE TABLE sales.orders AS
SELECT i AS order_id,
       1 + i % 12 AS customer_id,
       CAST(TIMESTAMP '2026-01-01 08:00' + i * INTERVAL 12 HOUR AS DATE) AS order_date,
       TIMESTAMP '2026-01-01 08:00' + i * INTERVAL 12 HOUR AS "CreatedAt",
       ['North', 'South', 'East', 'West'][1 + i % 4] AS region,
       CASE WHEN i % 10 = 0 THEN NULL WHEN i % 2 = 0 THEN 'web' ELSE 'store' END AS channel,
       CAST(10 + i % 5 * 2.5 AS DECIMAL(10, 2)) AS amount,
       i % 7 <> 0 AS paid
FROM range(0, 240) t(i);
CREATE VIEW sales.v_orders_north AS SELECT * FROM sales.orders WHERE region = 'North';
CREATE TABLE main.notes (id INTEGER, body VARCHAR);
"""


@pytest.fixture(scope="session", autouse=True)
def log_dir(tmp_path_factory):
    """The apps' compulsory log, out of the repository."""
    mp = pytest.MonkeyPatch()
    d = tmp_path_factory.mktemp("logs")
    mp.setenv("YAMLBOARD_LOG_DIR", str(d))
    yield d
    mp.undo()


@pytest.fixture(autouse=True)
def open_log():
    """The app's log is set up once a process, on the stderr of then: that of a test which captured it is closed by now, and
    each record would print an error into the output of the test that runs."""
    for handler in logging.getLogger("yamlboard").handlers:
        if type(handler) is logging.StreamHandler and getattr(handler.stream, "closed", False):
            handler.stream = sys.__stderr__  # not setStream, which flushes the closed one


@pytest.fixture(scope="session", autouse=True)
def cases_root(tmp_path_factory):
    """fetch's cases, and every command's purge of the expired ones, out of the home directory."""
    mp = pytest.MonkeyPatch()
    d = tmp_path_factory.mktemp("cases")
    mp.setenv("YAMLBOARD_CASES", str(d))
    yield d
    mp.undo()


@pytest.fixture
def midday(monkeypatch):
    """Python's clock runs from 12:05 UTC today: a result is cached until the clock passes a multiple of its TTL, so a test
    that counts what the cache spares fails when the minute, the ten minutes or the day ends under it."""
    real, real_ns = time.time, time.time_ns
    ahead = 12 * 3600 + 300 - int(real()) % 86400
    monkeypatch.setattr(time, "time", lambda: real() + ahead)
    monkeypatch.setattr(time, "time_ns", lambda: real_ns() + ahead * 10**9)


@pytest.fixture
def same_hour():
    """The test begins with 30 seconds left in the hour, or waits for the next one: for data that the SQL makes up around
    its own ``now()`` or ``current_date``, which no test can set, and that must not move between two statements."""
    left = 3600 - time.time() % 3600
    if left < 30:
        time.sleep(left + 0.01)


@pytest.fixture(scope="session")
def ws() -> Workspace:
    return Workspace.open(EXAMPLES)


@pytest.fixture
def sales_params(same_hour) -> dict:
    today = date.today()
    return {"start": today - timedelta(days=365), "end": today}


@pytest.fixture(scope="session")
def warehouse_file(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("warehouse") / "warehouse.duckdb"
    con = duckdb.connect(str(path))
    con.execute(WAREHOUSE_SQL)
    con.close()
    return path


@pytest.fixture(scope="session")
def warehouse_url(warehouse_file) -> str:
    """Read-only, as a reporting connection should be."""
    return f"duckdb:///{warehouse_file}?access_mode=read_only"


@pytest.fixture(scope="session")
def warehouse(warehouse_url):
    from yamlboard.engine import engine_for

    return engine_for(warehouse_url)


@pytest.fixture
def rerun_fragment(monkeypatch):
    """``rerun(at, which=-1)``: what the browser sends for a click inside a fragment, a rerun of that fragment and not of
    the page. AppTest always reruns the page: here its request is given the id of the page's fragment ``which``."""
    import dataclasses

    from streamlit.runtime.scriptrunner_utils.script_requests import ScriptRequests
    from streamlit.testing.v1.local_script_runner import LocalScriptRunner

    def rerun(at, which=-1):
        ids = list(getattr(getattr(at, "_fragment_storage", None), "_fragments", {}))
        if not ids:
            pytest.skip("this Streamlit's AppTest keeps no fragment between runs")

        def request(self, data):
            self._requests = ScriptRequests()  # AppTest queued a run of the page, which would take this one in
            return self._requests.request_rerun(dataclasses.replace(data, fragment_id=ids[which]))

        with monkeypatch.context() as m:
            m.setattr(LocalScriptRunner, "request_rerun", request)
            return at.run()

    return rerun
