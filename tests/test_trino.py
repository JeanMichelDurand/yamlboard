"""The Trino datasource: what the shared tests (test_sql_databases.py, test_timeout.py) do not ask.

What needs a server runs only with YAMLBOARD_TEST_TRINO_URL set, e.g. trino://yb@127.0.0.1:58080/memory/default: a
catalog that takes ``create table``.
"""

import re

import pandas as pd
import pytest
import yaml
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError

from tests.conftest import db_url
from tests.test_clickhouse import FIELDS, FILTERS, REPORT, ROWS, twin
from yamlboard import cli, data_tests, discover, sources
from yamlboard import query as q
from yamlboard.dialects import DIALECTS, _trino_seconds
from yamlboard.engine import DB_ERRORS, LimitedUrl, Workspace, engine_for, error_text, execute, run
from yamlboard.rest import LEFT_OUT
from yamlboard.schema import Aggregation as A
from yamlboard.schema import Grain, Report

D = DIALECTS["trino"]
server = pytest.mark.db("trino")


def test_the_fragments():
    assert D.limit(10, 20) == "OFFSET 20 ROWS LIMIT 10" and D.limit(5) == "LIMIT 5"
    assert D.ref("order") == '"order"' and D.aggregate(A.AVG, "x") == "avg(CAST(x AS DOUBLE))"
    assert D.zoned("timestamp(3) with time zone") and not D.zoned("timestamp(3)") and not D.drops_zones
    assert [_trino_seconds(v) for v in ("100.00d", "10.00m", "2.50s", "500.00ms")] == [8640000, 600, 2.5, 0.5]


def test_https_on_a_port_of_its_own():
    """The driver's own URL reads no scheme: a password was refused on any port but 443."""
    pytest.importorskip("trino")
    engine = engine_for("trino://u:p@127.0.0.1:1/memory/default?http_scheme=https")
    seen = []
    event.listen(engine, "do_connect", lambda dialect, record, args, options: seen.append(options["http_scheme"]))
    with pytest.raises(DB_ERRORS):  # nobody listens there
        run(engine, q.Statement("select 1", {}))
    assert seen == ["https"]


@pytest.fixture(scope="module")
def tables():
    engine = create_engine(db_url("trino"))
    names = ("events", "tenants")

    def literal(kind, v):
        return "null" if v is None else f"{kind} '" + str(v).replace("'", "''") + "'"

    events = ", ".join(f"({literal('date', d)}, timestamp '{at} UTC' at time zone 'Asia/Tokyo', {literal('varchar', k)}, "
                       f"{'null' if n is None else n}, {literal('decimal', p)})" for d, at, k, n, p in ROWS)
    with engine.connect() as con:
        columns = "day date, moment timestamp(3) with time zone, kind varchar, qty integer, price decimal(12, 2)"
        for sql in (*(f"drop table if exists yb_{n}" for n in names),
                    f"create table yb_events ({columns})", f"insert into yb_events values {events}",
                    "create table yb_tenants (tenant varchar, n integer)",
                    "insert into yb_tenants values ('a', 1), ('b', 2), (null, 3)"):
            con.exec_driver_sql(sql)
        yield
        for n in names:
            con.exec_driver_sql(f"drop table yb_{n}")
    engine.dispose()


@pytest.fixture(scope="module")
def both(tables, tmp_path_factory):
    return twin(engine_for(db_url("trino")), D, tmp_path_factory.mktemp("duck") / "w.duckdb")


@server
@pytest.mark.parametrize("field", ["day", "moment"])
def test_periods_and_aggregates_are_duckdbs(both, field):
    """`moment` is in Tokyo's time: its periods are UTC's all the same."""
    measures = [q.Measure(f, a) for f in ("qty", "price") for a in A]
    for grain in Grain if field == "moment" else [g for g in Grain if g not in (Grain.MINUTE, Grain.HOUR)]:
        assert len(both(lambda d, cmap, g=grain: q.aggregate(
            REPORT, d, {}, rows=[q.Group(field, g)], measures=measures, columns_map=cmap))) >= 3
        both(lambda d, cmap, g=grain: q.extents(REPORT, d, {}, q.Group(field, g), columns_map=cmap))


@server
def test_no_row_gives_no_value(both):
    none = [q.Filter("qty", "in", (12345,))]
    row, = both(lambda d, cmap: q.aggregate(REPORT, d, {}, none, measures=[q.Measure("qty", a) for a in A], columns_map=cmap))
    assert sorted(row, key=str) == [0, 0, *[None] * (len(row) - 2)]


@server
@pytest.mark.parametrize("f", FILTERS, ids=str)
def test_filters_are_duckdbs(both, f):
    month = [q.Group("day", Grain.MONTH)]
    assert both(lambda d, cmap: q.aggregate(REPORT, d, {}, [f], rows=month, columns_map=cmap))
    both(lambda d, cmap: q.detail(REPORT, d, {}, [f], order=[("day", False), ("moment", True)], columns_map=cmap))


@server
def test_the_values_go_apart_from_the_sql(tables, monkeypatch):
    requests = pytest.importorskip("requests")
    sent, post = [], requests.Session.post

    def spy(self, url, data=None, **kwargs):
        sent.append(data.decode() if isinstance(data, bytes) else str(data))
        return post(self, url, data=data, **kwargs)

    monkeypatch.setattr(requests.Session, "post", spy)
    mark = "yb'mark') or 1=1 --"
    report = REPORT.model_copy(update={"sql": "select * from yb_events where kind = :k or kind = '?'"})
    stmt = q.count(report, D, {}, [])
    stmt.binds["k"] = mark
    assert run(engine_for(db_url("trino")), stmt).iloc[0, 0] == 0
    asked = next(s for s in sent if "yb_events" in s)
    sql, values = asked.rsplit(" USING ", 1)
    assert "kind = ? or" in sql and "mark" not in sql and values == "'yb''mark'') or 1=1 --'"


@server
def test_a_reader_sees_the_rows_of_their_values_only(tables):
    engine = engine_for(db_url("trino"))
    report = Report.model_validate({"id": "t", "title": "T", "datasource": "db", "fields": [{"name": "n", "type": "integer"}],
                                    "sql": "select tenant, n from yb_tenants where tenant in (:reader_tenants)"})

    def seen(*tenants):
        params = q.reader_params({"tenants": tenants})
        return run(engine, q.detail(report, D, params, order_by="n"))["n"].tolist()

    assert (seen("a"), seen("a", "b"), seen(), seen("a') or 1=1 --")) == ([1], [1, 2], [], [])


@server
def test_a_machine_in_another_zone_computes_in_utc(monkeypatch):
    """The driver sends the machine's zone unless told."""
    monkeypatch.setattr(pytest.importorskip("tzlocal"), "get_localzone_name", lambda: "Asia/Tokyo")
    engine = engine_for(db_url("trino") + "?source=tokyo")  # an engine of its own
    df = run(engine, q.Statement("select current_timezone() as tz, date_format(from_unixtime(0), '%H:%i') as t", {}))
    assert df.iloc[0].tolist() == ["UTC", "00:00"]


@server
def test_a_lower_limit_of_the_connection_stays():
    shown = q.Statement("show session like 'query_max_run_time'", {})
    own = db_url("trino") + '?session_properties={"query_max_run_time": "20s"}'
    assert run(engine_for(LimitedUrl(own, 30)), shown).iloc[0, 1] == "20s"
    assert run(engine_for(LimitedUrl(own, 10)), shown).iloc[0, 1] == "10s"


@server
def test_data_tests_check_and_test(tables, tmp_path, capsys):
    engine = engine_for(db_url("trino"))
    report = Report.model_validate({
        "id": "t", "title": "T", "sql": "select tenant, n from yb_tenants", "fields": [{"name": "n", "type": "integer"}],
        "tests": [{"not_null": ["n", "tenant"]}, {"unique": ["n"]}, {"accepted_values": {"n": [1, 2, 3]}},
                  {"expression": "n > 1"}, {"sees": {"n": [1, 2, 3]}}, {"row_count": {"min": 3}}]})
    found = [int(run(engine, c.statement).iloc[0, 0]) for c in data_tests.build(report, D, {})]
    assert found == [0, 1, 0, 0, 1, 0, 3, 3]
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": {"url": db_url("trino"), "timeout": "30s"}}))
    (tmp_path / "e.yml").write_text(yaml.safe_dump({
        "id": "e", "title": "E", "datasource": "db", "sql": "select * from yb_events", "fields": FIELDS,
        "tests": [{"not_null": ["day"]}]}))
    assert cli.main(["check", str(tmp_path)]) in (0, None), capsys.readouterr()
    assert cli.main(["test", str(tmp_path)]) in (0, None), capsys.readouterr()


def test_a_refusal_after_a_reader_value_was_sent_keeps_its_class_only(monkeypatch, caplog):
    """The driver's HttpError, of a proxy that quotes the request, is no DB-API error: it is wrapped, and carries what the log says."""
    HttpError = pytest.importorskip("trino.exceptions").HttpError
    engine = create_engine("sqlite://")
    monkeypatch.setattr("yamlboard.engine.for_name", lambda name: D)

    def read(*_):
        raise HttpError("error 502: b'ana@example.com'")

    caplog.set_level("INFO", logger="yamlboard")
    with pytest.raises(OperationalError) as failed:
        execute(engine, q.Statement("select :yb_r_m_0", {"yb_r_m_0": "ana@example.com"}), read)
    assert failed.value.for_log == "sqlite error HttpError. " + LEFT_OUT.format("Its text is", "it")
    assert "ana@" not in caplog.text and "ana@" in error_text(failed.value)  # the page shows it


@server
def test_errors_reach_the_board_as_the_databases(tables, monkeypatch):
    for sql, said in (("select * from yb_nowhere", "TABLE_NOT_FOUND"), ("select 1 / 0", "DIVISION_BY_ZERO")):
        with pytest.raises(DB_ERRORS) as failed:
            run(engine_for(db_url("trino")), q.Statement(sql, {}))
        assert said in error_text(failed.value)
    import requests

    refused = requests.Response()
    refused.status_code, refused._content = 401, b"Invalid credentials"
    with monkeypatch.context() as m, pytest.raises(DB_ERRORS) as failed:  # an error of the driver's that is no DB-API one
        m.setattr(requests.Session, "post", lambda *a, **k: refused)
        run(engine_for(db_url("trino") + "?source=refused"), q.Statement("select 1", {}))
    assert "Invalid credentials" in error_text(failed.value) and len(failed.value.run_id) == 36
    assert "Invalid credentials" in failed.value.for_log  # no value was sent yet
    with pytest.raises(DB_ERRORS):  # nobody listens there
        run(engine_for("trino://yb@127.0.0.1:1/memory/default?max_attempts=1"), q.Statement("select 1", {}))


@server
def test_discovery_and_a_draft(tables):
    engine = engine_for(db_url("trino"))
    columns = discover.columns(engine, "default", "yb_events")
    assert columns["column"].tolist() == ["day", "moment", "kind", "qty", "price"]
    sample = run(engine, q.Statement(discover.select_all(engine, "default", "yb_events"), {}))
    assert [discover.infer_type(sample[c]).value for c in sample][:3] == ["date", "timestamp", "string"]


@server
@pytest.mark.parametrize("since", ["2020-01-01", "2090-01-01"])  # with rows, then with none
def test_a_source_joined_in_duckdb(tables, tmp_path, since):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"tr": db_url("trino")}))
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "parameters": [{"name": "since", "type": "date", "required": True}],
        "sources": {"e": {"datasource": "tr", "sql": "select * from yb_events where day >= :since"}},
        "sql": "select * from e", "result_columns": [{"name": "qty", "type": "integer"}]}))
    ws = Workspace.open(tmp_path)
    assert not ws.errors
    report = ws.reports["r"]
    engine = sources.engine_at(q.place(report, ws.url(report), {"since": since}))
    got = run(engine, q.Statement("select typeof(day) d, typeof(moment) a, typeof(kind) k, typeof(qty) q from "
                                  "(select 1) left join e on true limit 1", {}))
    assert got.iloc[0].tolist() == ["DATE", "TIMESTAMP", "VARCHAR", "BIGINT"]
    at = run(engine, q.Statement("select min(moment) as moment from e", {}))["moment"][0]
    assert str(at)[:19] == "2024-02-29 12:00:00" if since < "2025" else pd.isna(at)


@server
@pytest.mark.parametrize("value", ["2026-01-02 ana", "O'Neil\nx", 2.0])
@pytest.mark.parametrize("sql", ["select cast(cast(:v as varchar) as integer) + 1 / 0", "select fail(cast(:v as varchar))",
                                 "select date_parse(cast(:v as varchar), '%Y-%m-%d'), 1 / 0", "select nope where cast(:v as varchar) = 'x'"])
def test_the_run_log_holds_no_reader_value_of_a_query_that_fails(sql, value, caplog):
    """The server's message can quote a value, written its way, or the end of one: malformed at " ana"."""
    caplog.set_level("INFO", logger="yamlboard")
    with pytest.raises(DB_ERRORS):
        run(engine_for(db_url("trino")), q.Statement(sql.replace(":v", ":yb_r_mail_0"), {"yb_r_mail_0": value}))
    failed = next(r.getMessage() for r in caplog.records if "failed after" in r.getMessage())
    assert re.search(r" s: trino error Trino\w+ [A-Z_]{8,}\. " + re.escape(LEFT_OUT.format("Its text is", "it")) + "$", failed), failed
