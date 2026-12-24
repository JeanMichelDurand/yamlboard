"""The PostgreSQL datasource on TimescaleDB: a hypertable and a continuous aggregate.

Runs only with YAMLBOARD_TEST_TIMESCALE_URL set, e.g. postgresql+psycopg://postgres:pw@localhost:55433/postgres.
"""

import os

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from yamlboard import discover
from yamlboard import query as q
from yamlboard.dialects import TimescaleDB, for_name
from yamlboard.engine import columns_for, dialect_of, engine_for, run
from yamlboard.schema import Aggregation as A
from yamlboard.schema import FieldType, Grain, Report

URL = os.environ.get("YAMLBOARD_TEST_TIMESCALE_URL")
pytestmark = pytest.mark.db("timescale")  # skipped without the URL: tests/conftest.py

# One row an hour from 2026-01-01 to 2026-03-31, three devices, value 1.
SETUP = [
    "CREATE EXTENSION IF NOT EXISTS timescaledb",
    "DROP SCHEMA IF EXISTS yb_ts CASCADE",
    "CREATE SCHEMA yb_ts",
    "CREATE TABLE yb_ts.readings (ts timestamptz NOT NULL, device text, value double precision)",
    "SELECT create_hypertable('yb_ts.readings', 'ts')",
    """INSERT INTO yb_ts.readings
       SELECT t, 'd' || (extract(hour FROM t)::int % 3), 1
       FROM generate_series(timestamptz '2026-01-01 00:00+00', '2026-03-31 23:00+00', interval '1 hour') t""",
    """CREATE MATERIALIZED VIEW yb_ts.daily WITH (timescaledb.continuous) AS
       SELECT time_bucket(interval '1 day', ts) AS day, device, sum(value) AS value
       FROM yb_ts.readings GROUP BY 1, 2 WITH NO DATA""",
    "CALL refresh_continuous_aggregate('yb_ts.daily', NULL, NULL)",
]
ROWS = 90 * 24


@pytest.fixture(scope="module")
def ts():
    admin = create_engine(URL, isolation_level="AUTOCOMMIT")  # a continuous aggregate refuses a transaction
    with admin.connect() as con:
        for statement in SETUP:
            con.execute(text(statement))
    engine = engine_for(URL)
    yield engine
    with admin.connect() as con:
        con.execute(text("DROP SCHEMA yb_ts CASCADE"))
    admin.dispose()


def drafted(engine, table: str) -> Report:
    sql = discover.select_all(engine, "yb_ts", table)
    return Report.model_validate(discover.draft_report(sql, discover.preview(engine, sql), table))


def test_seen_before_the_first_statement(ts):
    """The board asks for the dialect before it runs anything: a new engine must already answer TimescaleDB's."""
    fresh = engine_for(URL + ("&" if "?" in URL else "?") + "application_name=yb_fresh")
    assert isinstance(dialect_of(fresh), TimescaleDB)


def test_browse(ts):
    tables = discover.tables(ts)
    assert set(tables[tables["schema"] == "yb_ts"].itertuples(index=False, name=None)) == {
        ("yb_ts", "readings", "table"), ("yb_ts", "daily", "view")}
    assert not [s for s in tables["schema"] if "timescaledb" in s]
    assert discover.columns(ts, "yb_ts", "readings")["column"].tolist() == ["ts", "device", "value"]


@pytest.mark.parametrize(("table", "time", "rows"), [("readings", "ts", ROWS), ("daily", "day", 90 * 3)])
def test_draft_filter_aggregate(ts, table, time, rows):
    report = drafted(ts, table)
    fields = {f.name: f.type.value for f in report.fields}
    assert fields == {time: "timestamp", "device": "string", "value": "number"}
    d, cmap = dialect_of(ts), columns_for(ts, report, {})
    assert run(ts, q.count(report, d, {}, columns_map=cmap))["n"].iloc[0] == rows
    february = [q.Filter(time, "between", ("2026-02-01", "2026-02-28")), q.Filter("device", "in", ("d1",))]
    df = run(ts, q.aggregate(report, d, {}, february, rows=[q.Group("device")],
                             measures=[q.Measure("value", A.SUM)], columns_map=cmap))
    assert df.values.tolist() == [["d1", 28 * 8]]


@pytest.mark.parametrize("grain", list(Grain))
def test_buckets_equal_date_trunc(ts, grain):
    report = drafted(ts, "readings")
    d, cmap = dialect_of(ts), columns_for(ts, report, {})

    def grouped(dialect):
        return q.aggregate(report, dialect, {}, rows=[q.Group("ts", grain)], measures=[q.Measure("value", A.SUM)],
                           columns_map=cmap)

    statement, plain = grouped(d), grouped(for_name("postgresql"))
    monthly = grain in (Grain.MONTH, Grain.QUARTER, Grain.YEAR)
    assert ("time_bucket" in statement.sql) == (d.monthly or not monthly)
    assert "time_bucket" not in plain.sql
    df = run(ts, statement)
    pd.testing.assert_frame_equal(df, run(ts, plain))
    assert df["sum_value"].sum() == ROWS


@pytest.mark.parametrize("kind", ["timestamptz", "timestamp"])
@pytest.mark.parametrize("grain", list(Grain))
def test_buckets_equal_date_trunc_over_two_centuries(ts, grain, kind):
    """Before and after the origins ``time_bucket`` counts from (2000), and on NULL."""
    report = Report.model_validate({
        "id": "span", "title": "Span",
        "sql": f"SELECT CAST(t AS {kind}) AS t FROM generate_series(timestamptz '1890-01-01 13:17+00', "
               "'2110-01-01+00', interval '17 days 5 hours 3 minutes') t UNION ALL SELECT NULL",
        "fields": [{"name": "t", "type": "timestamp", "groupable_rows": True, "grains": [grain.value]}]})
    cmap = columns_for(ts, report, {})

    def grouped(dialect):
        return run(ts, q.aggregate(report, dialect, {}, rows=[q.Group("t", grain)], columns_map=cmap))

    pd.testing.assert_frame_equal(grouped(dialect_of(ts)), grouped(for_name("postgresql")))


def test_a_date_keeps_date_trunc(ts):
    """``time_bucket`` would return a date where ``date_trunc`` returns a timestamp."""
    report = Report.model_validate({
        "id": "dates", "title": "Dates", "sql": "SELECT CAST(ts AS date) AS d FROM yb_ts.readings",
        "fields": [{"name": "d", "type": "date", "groupable_rows": True, "grains": ["week"]}]})
    d = dialect_of(ts)
    statement = q.aggregate(report, d, {}, rows=[q.Group("d", Grain.WEEK)], columns_map=columns_for(ts, report, {}))
    assert "date_trunc" in statement.sql and "time_bucket" not in statement.sql
    assert run(ts, statement)["d"].iloc[0] == pd.Timestamp("2025-12-29", tz="UTC")


@pytest.mark.parametrize("kind", ["timestamptz", "timestamp"])
@pytest.mark.parametrize("grain", list(Grain))
def test_buckets_keep_infinity(ts, grain, kind):
    """``date_trunc`` returns an infinity as it is. Compared as text: the driver reads no infinite timestamp."""
    source = f"(SELECT CAST(v AS {kind}) AS t FROM (VALUES ('infinity'), ('-infinity')) i(v)) s"
    bucketed = dialect_of(ts).bucket(grain, "t", FieldType.TIMESTAMP)
    df = run(ts, q.Statement(f"SELECT CAST(t AS text) AS t, CAST({bucketed} AS text) AS b FROM {source}", {}))
    assert df["b"].tolist() == df["t"].tolist() == ["infinity", "-infinity"]
