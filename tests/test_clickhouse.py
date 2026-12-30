"""The ClickHouse datasource: what the shared tests (test_sql_databases.py, test_timeout.py) do not ask.

What needs a server runs only with YAMLBOARD_TEST_CLICKHOUSE_URL set, e.g. clickhousedb://yb:yb@127.0.0.1:58123/yb, an
account that may create users.
"""

import re
import types
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import duckdb
import pandas as pd
import pytest
import yaml
from sqlalchemy import make_url
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from tests.conftest import db_url
from yamlboard import cli, data_tests, discover, sources
from yamlboard import query as q
from yamlboard.dialects import _CLICKHOUSE_ERRORS, DIALECTS
from yamlboard.engine import (
    DB_ERRORS,
    LimitedUrl,
    Workspace,
    _for_log,
    columns_for,
    engine_for,
    error_text,
    run,
)
from yamlboard.rest import LEFT_OUT
from yamlboard.schema import Aggregation as A
from yamlboard.schema import Grain, Report

D = DIALECTS["clickhousedb"]
server = pytest.mark.db("clickhouse")
# (day, instant, kind, qty, price), the instants near midnight, a month's end, a leap day and before 1970
ROWS = [
    (date(2026, 1, 1), datetime(2025, 12, 31, 15, 30), "a", 1, Decimal("1.10")),
    (date(2026, 1, 31), datetime(2026, 1, 31, 23, 59, 59), "a", 2, Decimal("2.20")),
    (date(2026, 2, 1), datetime(2026, 2, 1), "É_%", 4, Decimal("3.30")),
    (date(2024, 2, 29), datetime(2024, 2, 29, 12), "it's \\ `x`", 8, Decimal("4.45")),
    (date(2026, 6, 30), datetime(2026, 6, 30, 22, 15, 7), None, None, None),
    (date(1925, 3, 4), datetime(1925, 3, 4, 5, 6, 7), "b", 32, Decimal("-6.00")),
    (date(2026, 1, 1), datetime(2026, 1, 1, 0, 0, 1), "b", 64, Decimal("0.05")),
]


# --- without a server ---------------------------------------------------------


def test_a_value_becomes_a_placeholder_the_server_binds():
    binds = {"a": "x' OR 1=1 --", "b": 1, "c": True, "d": 2.5, "e": Decimal("1.20"), "f": None, "g": date(2026, 1, 1),
             "h": datetime(2026, 1, 1, tzinfo=timezone.utc), "i": 2**63, "j": Decimal("1E+3"), "k": Decimal("0.001")}
    sql, sent = D.placeholders(" ".join(f"%({k})s" for k in binds) + " '%%(a)s' 5 %% 2", binds)
    assert sql == ("{a:String} {b:Int64} {c:Bool} {d:Float64} {e:Decimal(3, 2)} {f:Nullable(Nothing)} {g:Date32} "
                   "{h:DateTime64(6, 'UTC')} {i:Int256} {j:Decimal(4, 0)} {k:Decimal(3, 3)} '%(a)s' 5 % 2")
    assert sent is binds
    assert D.placeholders("SELECT 5 %% 2", {}) == ("SELECT 5 %% 2", {})  # without values, the driver reads the %%


def test_the_fragments():
    assert D.quote("a`b\\") == "`a\\`b\\\\`" and D.ref("orderDate") == "orderDate"
    assert D.trunc(Grain.WEEK, "x") == "date_trunc('week', toDateTime64(x, 6, 'UTC'))"
    assert D.aggregate(A.SUM, "x") == "sumOrNull(x)" and D.aggregate(A.COUNT, "*") == "count(*)"
    assert D.utc_session() is None and "ESCAPE" not in D.contains("x", ":p")


class _Client:
    """The driver's client, as far as the settings go."""

    def __init__(self, tz="UTC", readonly=0, **settings):
        self.server_tz, self.sent = tz, {}
        known = {"session_timezone": "", "transform_null_in": "0", "max_execution_time": "0",
                 "timeout_overflow_mode": "throw", **settings}
        self.server_settings = {k: types.SimpleNamespace(value=v, readonly=readonly) for k, v in known.items()}

    def get_client_setting(self, name):
        return self.sent.get(name)

    def set_client_setting(self, name, value):
        self.sent[name] = value


@pytest.mark.parametrize(("client", "sent"), [
    (_Client(), {}),
    (_Client(tz="Asia/Tokyo"), {"session_timezone": "UTC"}),
    (_Client(session_timezone="Asia/Tokyo"), {"session_timezone": "UTC"}),
    (_Client(tz="Asia/Tokyo", session_timezone="UTC"), {}),
    (_Client(transform_null_in="1"), {"transform_null_in": "0"}),
    (_Client(readonly=1), {}),
    (_Client(readonly=1, tz="Asia/Tokyo"), None),
    (_Client(readonly=1, transform_null_in="1"), None),
])
def test_what_a_connection_asks_for(client, sent):
    connection = types.SimpleNamespace(client=client)
    if sent is None:
        with pytest.raises(SQLAlchemyError, match="this ClickHouse account may not change"):
            D.open_connection(connection)
    else:
        D.open_connection(connection)
        assert client.sent == sent


@pytest.mark.parametrize(("client", "sent"), [
    (_Client(), {"max_execution_time": "30"}),
    (_Client(max_execution_time="60"), {"max_execution_time": "30"}),
    (_Client(max_execution_time="10"), {}),
    (_Client(readonly=1, max_execution_time="10"), {}),
    (_Client(readonly=1), None),
    (_Client(timeout_overflow_mode="break"), {"max_execution_time": "30", "timeout_overflow_mode": "throw"}),
])
def test_the_limit_a_connection_gets(client, sent):
    connection = types.SimpleNamespace(client=client)
    if sent is None:
        with pytest.raises(SQLAlchemyError, match="may not change max_execution_time"):
            D.limit_connection(connection, 30)
    else:
        D.limit_connection(connection, 30)
        assert client.sent == sent


# --- on a server --------------------------------------------------------------


@pytest.fixture(scope="module")
def admin():
    client = engine_for(db_url("clickhouse")).connect().connection.dbapi_connection.client
    names = ("events", "tenants")
    for name in names:
        client.command(f"drop table if exists yb_{name}")
    client.command("create table yb_events (day Date32, moment DateTime64(3, 'Asia/Tokyo'), kind LowCardinality(Nullable(String)), "
                   "qty Nullable(Int32), price Nullable(Decimal(12, 2))) engine MergeTree order by day")
    client.insert("yb_events", [(d, at.replace(tzinfo=timezone.utc), *rest) for d, at, *rest in ROWS])
    client.command("create table yb_tenants (tenant Nullable(String), n Int32) engine MergeTree order by n")
    client.insert("yb_tenants", [("a", 1), ("b", 2), (None, 3)])
    yield client
    for name in names:
        client.command(f"drop table yb_{name}")


@pytest.fixture
def account(admin):
    """``account(settings)``: the URL of an account that may only select, with these settings."""
    made = []

    def make(settings=""):
        name = f"yb_reader_{uuid.uuid4().hex[:8]}"  # not one that an engine still has a connection of
        made.append(name)
        admin.command(f"create user {name} identified by 'pw' {'settings ' + settings if settings else ''}")
        admin.command(f"grant select on {admin.database}.* to {name}")
        return make_url(db_url("clickhouse")).set(username=name, password="pw").render_as_string(hide_password=False)

    yield make
    for name in made:
        admin.command(f"drop user {name}")


FIELDS = [
    {"name": "day", "type": "date", "filterable": True, "groupable": True, "grains": ["day", "week", "month", "quarter", "year"]},
    {"name": "moment", "type": "timestamp", "filterable": True, "groupable": True, "grains": [g.value for g in Grain]},
    {"name": "kind", "filterable": True, "groupable": True},
    {"name": "qty", "type": "integer", "filterable": True, "measures": [a.value for a in A]},
    {"name": "price", "type": "number", "filterable": True, "measures": [a.value for a in A]},
]
REPORT = Report.model_validate({"id": "e", "title": "E", "datasource": "db", "sql": "select * from yb_events", "fields": FIELDS})


FILTERS = [
    q.Filter("day", "between", ("2026-01-01", "2026-01-31")), q.Filter("day", "between", ("2026-01-02", None)),
    q.Filter("day", "in", ("2026-01-01", None)), q.Filter("moment", "between", ("2026-01-01", "2026-01-31")),
    q.Filter("moment", "in", ("2026-01-31T23:59:59Z",)), q.Filter("moment", "not_in", ("2026-01-31T23:59:59Z",)),
    q.Filter("kind", "in", ("it's \\ `x`", None)), q.Filter("kind", "not_in", ("a",)), q.Filter("kind", "not_in", ("a", None)),
    q.Filter("kind", "contains", ("é_%",)), q.Filter("kind", "contains", ("_",)), q.Filter("kind", "contains", ("\\",)),
    q.Filter("kind", "not_contains", ("A",)), q.Filter("qty", "in", ("1", "64")), q.Filter("qty", "between", ("2", None)),
    q.Filter("price", "in", ("1.1", "4.45")), q.Filter("price", "between", ("-6", "1.1")), q.Filter("price", "is_null"),
]


def twin(engine, dialect, path):
    """``same(make)``: the rows of the statement ``make(dialect, columns_map)`` on ``engine``, whose ``yb_events`` holds
    ``ROWS``, once they are DuckDB's on the same data. Also for tests/test_trino.py."""
    with duckdb.connect(str(path)) as con:
        con.execute("create table yb_events (day date, moment timestamp, kind varchar, qty integer, "
                    "price decimal(12, 4))")  # two more places than the server's: DuckDB's median keeps the column's
        con.executemany("insert into yb_events values (?, ?, ?, ?, ?)", ROWS)
    engines = [(engine, dialect), (engine_for(f"duckdb:///{path}"), DIALECTS["duckdb"])]

    def plain(v):
        if pd.isna(v):
            return None
        if isinstance(v, date):  # a day, or its midnight: the same start of a period
            v = pd.Timestamp(v)
            return str(v.tz_convert("UTC").tz_localize(None) if v.tzinfo else v)
        return round(float(v), 9) if hasattr(v, "__float__") else v

    def same(make):
        found = []
        for database, d in engines:
            df = run(database, make(d, columns_for(database, REPORT, {})))
            found.append([tuple(plain(v) for v in row) for row in df.astype(object).itertuples(index=False)])
        assert found[0] == found[1]
        return found[0]

    return same


@pytest.fixture(scope="module")
def both(admin, tmp_path_factory):
    return twin(engine_for(db_url("clickhouse")), D, tmp_path_factory.mktemp("duck") / "w.duckdb")


@server
@pytest.mark.parametrize("field", ["day", "moment"])
@pytest.mark.parametrize("grain", list(Grain))
def test_periods_and_aggregates_are_duckdbs(both, field, grain):
    """`moment` is in Tokyo's time: its periods are UTC's all the same. 1925 is before what a Date holds."""
    if field == "day" and grain in (Grain.MINUTE, Grain.HOUR):
        return
    measures = [q.Measure(f, a) for f in ("qty", "price") for a in A]
    rows = both(lambda d, cmap: q.aggregate(REPORT, d, {}, rows=[q.Group(field, grain)], measures=measures, columns_map=cmap))
    assert len(rows) >= 3
    both(lambda d, cmap: q.extents(REPORT, d, {}, q.Group(field, grain), columns_map=cmap))


@server
def test_no_row_gives_no_value(both):
    none = [q.Filter("qty", "in", (12345,))]
    row, = both(lambda d, cmap: q.aggregate(REPORT, d, {}, none, measures=[q.Measure("qty", a) for a in A], columns_map=cmap))
    assert sorted(row, key=str) == [0, 0, *[None] * (len(row) - 2)]


@server
@pytest.mark.parametrize("f", FILTERS, ids=str)
def test_filters_are_duckdbs(both, f):
    """Grouped by the month of the filtered field: an alias must not take the column's place in the WHERE."""
    month = [q.Group("day", Grain.MONTH)]
    assert both(lambda d, cmap: q.aggregate(REPORT, d, {}, [f], rows=month, columns_map=cmap))
    both(lambda d, cmap: q.detail(REPORT, d, {}, [f], order=[("day", False), ("moment", True)], columns_map=cmap))


@server
def test_no_value_reaches_the_text_of_a_query(monkeypatch):
    """Seen where the driver sends it. (The server's query_log shows the values in their place: it puts them there.)"""
    urllib3 = pytest.importorskip("urllib3")
    mark, sent, request = "yb'\\mark", [], urllib3.PoolManager.request

    def spy(self, method, url, *args, **kwargs):
        sent.append((url, kwargs.get("fields") or {}))
        return request(self, method, url, *args, **kwargs)

    monkeypatch.setattr(urllib3.PoolManager, "request", spy)
    report = REPORT.model_copy(update={"sql": "select * from yb_events where kind <> :k or kind is null"})
    stmt = q.count(report, D, {}, [q.Filter("kind", "not_in", (mark,))])
    stmt.binds["k"] = mark
    assert run(engine_for(db_url("clickhouse")), stmt).iloc[0, 0] == len(ROWS)
    url, fields = next((u, f) for u, f in sent if "yb_events" in str(f.get("query")))
    assert "{k:String}" in str(fields["query"]) and "mark" not in str(fields["query"]) and "mark" in str(fields["param_k"])
    assert "param_" not in url  # which a proxy logs, and the driver's error quotes when the server is out of reach


@server
def test_literals_reach_the_server_as_written():
    sql = "select '%(x)s 100% :b {b:Int8}' as v, 7 % 4 as m, :b as b"
    for binds in ({"b": "\\N\r\n\t'"}, {"b": ""}, {"b": None}):
        row = run(engine_for(db_url("clickhouse")), q.Statement(sql, binds)).iloc[0].tolist()
        assert row == ["%(x)s 100% :b {b:Int8}", 3, binds["b"]]
    assert run(engine_for(db_url("clickhouse")), q.Statement("select '100%' as v, 7 % 4 as m", {})).iloc[0].tolist() == ["100%", 3]


@server
@pytest.mark.parametrize("settings", ["", "readonly = 2", "readonly = 1", "transform_null_in = 1"])
def test_a_reader_sees_the_rows_of_their_values_only(account, settings):
    engine = engine_for(account(settings))
    report = Report.model_validate({"id": "t", "title": "T", "datasource": "db", "fields": [{"name": "n", "type": "integer"}],
                                    "sql": "select tenant, n from yb_tenants where tenant in (:reader_tenants)"})

    def seen(*tenants):
        params = q.reader_params({"tenants": tenants})
        return run(engine, q.detail(report, D, params, order_by="n"))["n"].tolist()

    assert (seen("a"), seen("a", "b"), seen(), seen("a') or 1=1 --")) == ([1], [1, 2], [], [])


@server
def test_a_read_only_account_that_leaves_a_null_tenant_visible_is_refused(account):
    """Its connection cannot be told that NULL is in no list: no query runs."""
    with pytest.raises(DB_ERRORS, match="may not change transform_null_in"):
        run(engine_for(account("transform_null_in = 1, readonly = 1")), q.Statement("select 1", {}))


@server
@pytest.mark.parametrize("settings", ["", "readonly = 2", "readonly = 1"])
def test_a_reporting_account_writes_nothing(account, settings):
    engine = engine_for(account(settings))
    for sql in ("insert into yb_tenants values ('x', 9)", "alter table yb_tenants delete where 1", "drop table yb_tenants",
                "create table yb_x (a Int8) engine Memory"):
        with pytest.raises(DB_ERRORS):
            run(engine, q.Statement(sql, {}))
    assert run(engine, q.Statement("select count() from yb_tenants", {})).iloc[0, 0] == 3


@server
def test_the_accounts_own_limit(account):
    slow = q.Statement("SELECT count() FROM numbers(1000000000000000) WHERE number * number % 7 = 3", {})
    with pytest.raises(DB_ERRORS) as failed:  # the lower one, of the account: the server's own message
        run(engine_for(LimitedUrl(account("max_execution_time = 1, readonly = 1"), 30)), slow)
    assert "TIMEOUT_EXCEEDED" in error_text(failed.value)
    with pytest.raises(DB_ERRORS, match="may not change max_execution_time"):
        run(engine_for(LimitedUrl(account("readonly = 1"), 30)), slow)


@server
def test_a_session_in_another_zone_computes_in_utc(account):
    url = account("session_timezone = 'Asia/Tokyo'")
    df = run(engine_for(url), q.Statement("select toString(toDateTime(0)) as t, toDateTime('2026-01-01 00:00:00') as moment", {}))
    assert df["t"].tolist() == ["1970-01-01 00:00:00"] and str(df["moment"][0]).startswith("2026-01-01 00:00:00")


@server
def test_a_wrong_password_is_not_quoted(monkeypatch):
    monkeypatch.setenv("YB_CH_PW", "s3cret-pw")
    url = make_url(db_url("clickhouse"))
    with pytest.raises(DB_ERRORS) as failed:
        run(engine_for(f"clickhousedb://nobody:${{YB_CH_PW}}@{url.host}:{url.port}/yb"), q.Statement("select 1", {}))
    assert "s3cret" not in error_text(failed.value) and "AUTHENTICATION_FAILED" in error_text(failed.value)


@server
def test_data_tests_on_a_column_called_as_their_own(admin):
    """`n` is a frequent name; an alias of the check's SELECT would take its place in the WHERE."""
    report = Report.model_validate({
        "id": "t", "title": "T", "sql": "select tenant, n from yb_tenants", "fields": [{"name": "n", "type": "integer"}],
        "tests": [{"not_null": ["n", "tenant"]}, {"unique": ["n"]}, {"accepted_values": {"n": [1, 2, 3]}},
                  {"expression": "n > 1"}, {"sees": {"n": [1, 2, 3]}}, {"row_count": {"min": 3}}]})
    engine = engine_for(db_url("clickhouse"))
    found = [int(run(engine, c.statement).iloc[0, 0]) for c in data_tests.build(report, D, {})]
    assert found == [0, 1, 0, 0, 1, 0, 3, 3]


@server
def test_check_and_test_commands(admin, tmp_path, capsys):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": {"url": db_url("clickhouse"), "timeout": "10s"}}))
    (tmp_path / "e.yml").write_text(yaml.safe_dump({
        "id": "e", "title": "E", "datasource": "db", "sql": "select * from yb_events", "fields": FIELDS,
        "tests": [{"not_null": ["day"]}]}))
    assert cli.main(["check", str(tmp_path)]) in (0, None), capsys.readouterr()
    assert cli.main(["test", str(tmp_path)]) in (0, None), capsys.readouterr()
    (tmp_path / "e.yml").write_text((tmp_path / "e.yml").read_text().replace("name: qty", "name: nowhere"))
    assert cli.main(["check", str(tmp_path)]) not in (0, None)


@server
def test_discovery_and_a_draft(admin):
    engine = engine_for(db_url("clickhouse"))
    columns = discover.columns(engine, admin.database, "yb_events")
    assert columns["nullable"].tolist() == [False, False, True, True, True]
    sample = run(engine, q.Statement(discover.select_all(engine, admin.database, 'yb_events'), {}))
    assert [discover.infer_type(sample[c]).value for c in sample] == ["date", "timestamp", "string", "number", "number"]  # an integer with a NULL is a float in pandas


@server
@pytest.mark.parametrize("since", ["2020-01-01", "2090-01-01"])  # with rows, then with none
def test_a_source_joined_in_duckdb(admin, tmp_path, since):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"ch": db_url("clickhouse")}))
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "parameters": [{"name": "since", "type": "date", "required": True}],
        "sources": {"e": {"datasource": "ch", "sql": "select * from yb_events where day >= :since"}},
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


SECRET = ["ana@example.com", "O'Neil\\x\ty", "É_%", "z" * 3000, "Z", 987654, 7, -7.25, 2.0, 1e20, 123456789012345678901,
          date(2026, 1, 31), ["O'Neil", "b\\c"]]
LEFT = ". " + LEFT_OUT.format("Its text is", "it")


@server
@pytest.mark.parametrize("value", SECRET, ids=lambda v: repr(v)[:12])
@pytest.mark.parametrize("sql", ["select nope where toString(:v) = 'x'", "select throwIf(1, toString(:v))", "select toDate(concat(toString(:v), '!'))",
                                 "select toInt32(concat('?', toString(:v))) where 1 in (1, 2)", "select intDiv(1, 0), :v", "select * from nowhere where a = :v",
                                 "select throwIf(number = 200000, toString(:v)), number from numbers(300000) settings max_block_size = 1000"])
def test_the_run_log_holds_no_reader_value_of_a_query_that_fails(sql, value, caplog):
    """The server's message has the whole statement, its values written in it, or a part of one: only its code is kept."""
    caplog.set_level("INFO", logger="yamlboard")
    with pytest.raises(DB_ERRORS):
        run(engine_for(db_url("clickhouse")), q.Statement(sql.replace(":v", ":yb_r_mail_0"), {"yb_r_mail_0": value}))
    failed = next(r.getMessage() for r in caplog.records if "failed after" in r.getMessage())
    assert re.search(r" s: clickhousedb error \w+ \d+ [A-Z_]{8,}" + re.escape(LEFT) + "$", failed), failed


@server
@pytest.mark.parametrize("where", ["alone", "joined"])
def test_a_data_test_as_a_reader_says_no_value_of_a_query_that_fails(where, tmp_path, capsys, caplog):
    """``yamlboard test`` prints the error, in a CI log."""
    caplog.set_level("INFO", logger="yamlboard")
    sql = "select toInt32('a') as n where 'x' in (:reader_names)"
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"ch": db_url("clickhouse")}))
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "result_columns": [{"name": "n", "type": "integer"}],
        **({"datasource": "ch", "sql": sql} if where == "alone" else {"sql": "select * from s", "sources": {"s": {"datasource": "ch", "sql": sql}}}),
        "tests": [{"reader": {"values": {"names": ["O'Neil\\x"]}}, "not_null": ["n"]}]}))
    assert cli.main(["test", str(tmp_path)]) == 1
    out, err = capsys.readouterr()
    assert re.search(r"clickhousedb error \w+ 6 CANNOT_PARSE_TEXT\. Its text is left out", out + err)
    assert "Neil" not in out + err + caplog.text


class ProgrammingError(Exception):
    """As the driver's."""


def for_log(text_, binds):
    """What the log keeps of the driver's error ``text_``, as SQLAlchemy wraps it."""
    driver = ProgrammingError(text_)
    return _for_log(DBAPIError.instance("select 1", {}, driver, Exception), types.SimpleNamespace(dialect=types.SimpleNamespace(name=D.name)), binds)


def test_an_error_cut_short_holds_no_reader_value_either(monkeypatch):
    monkeypatch.setattr("yamlboard.engine._HOLDS_READER", ())
    ana = {"yb_r_m_0": "ana@example.com"}
    assert for_log("server response: Code: 38. DB::Exception: Cannot parse date here: ana@exampl", ana) == (
        "clickhousedb error ProgrammingError 38 CANNOT_PARSE_DATE" + LEFT)
    older = "Code: 38. DB::Exception: Cannot parse: ana@e. (CANNOT_PARSE_DATE) (version 25.8.33.6 (official build)) (for url http://h)"
    assert for_log(older, ana) == "clickhousedb error ProgrammingError 38 CANNOT_PARSE_DATE" + LEFT
    cut = "Code: 38. DB::Exception: Cannot parse: (ANABOB) (for url h"  # before the server's own name
    assert for_log(cut, {"yb_r_m_0": "(ANABOB) (for url h"}) == "clickhousedb error ProgrammingError 38 CANNOT_PARSE_DATE" + LEFT
    assert D.error_codes(ProgrammingError(cut.replace("38", "99999"))) == ["99999"]
    assert for_log("cannot convert ana@", ana) == "clickhousedb error ProgrammingError" + LEFT
    whole = "Code: 47. DB::Exception: Unknown identifier `nope`. (UNKNOWN_IDENTIFIER) (for url http://h)"
    assert whole in for_log(whole, {"p": "nope"})  # a query without reader values keeps it all


@server
def test_the_names_of_errors_are_the_servers():
    asked = ", ".join(f"errorCodeToName({n}) as e{n}" for n in _CLICKHOUSE_ERRORS)
    found = run(engine_for(db_url("clickhouse")), q.Statement(f"select {asked}", {})).iloc[0]
    assert found.tolist() == list(_CLICKHOUSE_ERRORS.values())


def test_what_the_database_says_of_a_time_limit_holds_no_reader_value():
    text_ = "Code: 159. DB::Exception: Timeout exceeded: In scope SELECT 'ana@ex'. (TIMEOUT_EXCEEDED) (for url http://h)"
    assert D.error_codes(ProgrammingError(text_)) == ["159", "TIMEOUT_EXCEEDED"]

