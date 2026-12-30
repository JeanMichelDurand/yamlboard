"""Databricks, BigQuery, SQL Server and Redshift: no CI job runs them, so their SQL is checked as text, parsed by sqlglot in
each database's dialect, and sent through a mocked connection (a fake SQLAlchemy dialect and DB-API driver
registered under the database's name: no credentials, no network)."""

from __future__ import annotations

import types
from datetime import date, datetime, timezone

import pytest
import yaml
from sqlalchemy.dialects import registry
from sqlalchemy.engine.default import DefaultDialect

from tests.test_sql_databases import P, _report, _report_yaml
from yamlboard import engine as yb_engine
from yamlboard import query as q
from yamlboard.dialects import DIALECTS, for_name
from yamlboard.engine import Workspace, dialect_of, engine_for, run
from yamlboard.schema import Aggregation as A
from yamlboard.schema import Grain

# yamlboard's dialect name -> sqlglot's
SQLGLOT = {"databricks": "databricks", "bigquery": "bigquery", "mssql": "tsql", "redshift": "redshift"}


def test_names_and_fragments():
    db, bq, ms = (for_name(n) for n in ("databricks", "bigquery", "mssql"))
    assert {db.name, bq.name, ms.name} <= set(DIALECTS)
    assert db.quote("a`b") == "`a``b`" and bq.quote("a`b") == "`a\\`b`" and ms.quote("a]b") == "[a]]b]"
    assert ms.ref("key") == "[key]" and bq.ref("hash") == "`hash`" and db.ref("orderDate") == "orderDate"
    assert db.trunc(Grain.WEEK, "d") == "date_trunc('week', d)"
    assert bq.trunc(Grain.WEEK, "d") == "TIMESTAMP_TRUNC(CAST(d AS TIMESTAMP), ISOWEEK)"
    assert ms.trunc(Grain.WEEK, "d") == "DATETRUNC(iso_week, d)" and ms.trunc(Grain.MONTH, "d") == "DATETRUNC(month, d)"
    # Databricks reads a backslash in a string literal as an escape, as Snowflake does; BigQuery's LIKE has none.
    assert db.contains("c", ":p").endswith("ESCAPE '\\\\'") and "ESCAPE" not in bq.contains("c", ":p")
    assert ms.contains("c", ":p").endswith("ESCAPE '\\'")
    assert db.median("x") == "median(x)" and not bq.has_median and not ms.has_median
    assert db.aggregate(A.P90, "x") == "percentile(x, 0.9)"
    for d in (bq, ms):
        with pytest.raises(ValueError, match="no exact percentile"):
            d.aggregate(A.P95, "x")
    assert ms.aggregate(A.AVG, "x") == "avg(CAST(x AS FLOAT))" and bq.aggregate(A.AVG, "x") == "avg(x)"
    # SQL Server keeps an INT's sum and a count in INT, which overflows past 2^31.
    assert ms.aggregate(A.SUM, "x", integer=True) == "sum(CAST(x AS BIGINT))" and ms.aggregate(A.SUM, "x") == "sum(x)"
    assert ms.aggregate(A.COUNT, "*") == "count_big(*)" and ms.aggregate(A.COUNT_DISTINCT, "x") == "count_big(DISTINCT x)"
    assert db.aggregate(A.SUM, "x", integer=True) == "sum(x)"
    # BigQuery's driver sends a naive datetime as DATETIME, not comparable with a TIMESTAMP column.
    naive = datetime(2026, 1, 1, 12)
    assert bq.bind_value(naive) == naive.replace(tzinfo=timezone.utc) and ms.bind_value(naive) is naive
    assert bq.bind_value(date(2026, 1, 1)) == date(2026, 1, 1)
    assert db.asc("x") == bq.asc("x") == "x NULLS LAST" and ms.asc("x") == "CASE WHEN x IS NULL THEN 1 ELSE 0 END, x"
    assert ms.desc_nulls_last("x") == "x DESC" and bq.desc_nulls_last("x") == "x DESC NULLS LAST"
    assert db.utc_session() == "SET TIME ZONE 'UTC'" and bq.utc_session() is None and ms.utc_session() is None
    assert bq.integer("x") == "CAST(x AS INT64)" and db.limit(10, 20) == "LIMIT 10 OFFSET 20"
    # OFFSET ... FETCH needs an ORDER BY on SQL Server: an unordered statement gets a neutral one.
    assert ms.limit(10, 20, ordered=True) == "OFFSET 20 ROWS FETCH NEXT 10 ROWS ONLY"
    assert ms.limit(5) == "ORDER BY (SELECT NULL) OFFSET 0 ROWS FETCH NEXT 5 ROWS ONLY"


def test_sql_server_escapes_its_bracket_wildcard():
    report = _report("mssql")
    stmt = q.detail(report, for_name("mssql"), P, filters=[q.Filter("KIND", "contains", ("[a]_%",))])
    assert "%\\[a]\\_\\%%" in stmt.binds.values()
    duck = q.detail(_report("duckdb"), for_name("duckdb"), P, filters=[q.Filter("KIND", "contains", ("[a]",))])
    assert "%[a]%" in duck.binds.values()


@pytest.mark.parametrize("name", ["bigquery", "mssql", "mariadb"])
def test_a_percentile_is_refused_where_there_is_no_median(tmp_path, name):
    field = {"name": "v", "type": "number", "measures": ["p90"]}
    report = {"id": "r", "title": "R", "datasource": "db", "sql": "select 1 as v", "fields": [field]}
    (tmp_path / "r.yml").write_text(yaml.safe_dump(report), encoding="utf-8")
    url = {"bigquery": "bigquery://p/d", "mssql": "mssql+pyodbc://u:${NOT_SET}@h/d",
           "mariadb": "mariadb+pymysql://u:${NOT_SET}@h/d"}[name]
    (tmp_path / "datasources.yml").write_text(f'db: "{url}"\n', encoding="utf-8")
    ws = Workspace.open(tmp_path)
    assert f"p90 is not available on {name} (fields v)" in ws.errors["r"]


def test_redshift_is_not_quite_postgresql():
    d = for_name("redshift")
    assert d.ref("tag") == '"tag"' and d.ref("orderDate") == "orderDate" and d.ref("Top") == "Top"
    assert d.aggregate(A.AVG, "x") == "avg(CAST(x AS DOUBLE PRECISION))" and d.aggregate(A.SUM, "x") == "sum(x)"
    for made, share in ((d.median("x"), 0.5), (d.aggregate(A.P95, "x"), 0.95)):
        assert made == f"percentile_cont({share}) WITHIN GROUP (ORDER BY CAST(x AS DOUBLE PRECISION))"
    assert d.contains("x", ":p") == "CAST(x AS VARCHAR(65535)) ILIKE :p"  # VARCHAR alone would cut at 256
    assert "svv_tables" in d.tables_sql() and "svv_columns" in d.columns_sql()


def test_a_percent_sign_reaches_redshift_once():
    """SQLAlchemy doubles each one; the driver halves those outside literals, quoted names and comments only."""
    sql = """SELECT '100%%', 'it''s %%s', "rate %%", a %% 2, %s -- 5%%\nFROM t"""
    assert for_name("redshift").placeholders(sql, {})[0] == """SELECT '100%', 'it''s %s', "rate %", a %% 2, %s -- 5%\nFROM t"""


def test_redshifts_error_is_its_message():
    error = Exception({"S": "ERROR", "C": "42P01", "M": 'relation "nowhere" does not exist'})
    assert yb_engine.error_text(error) == 'relation "nowhere" does not exist'


def test_the_log_keeps_redshifts_code_not_its_message():
    error = Exception({"S": "ERROR", "C": "22P02", "M": "invalid input syntax for integer: \"O'Ne"})
    there = types.SimpleNamespace(dialect=types.SimpleNamespace(name="redshift"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(yb_engine, "_HOLDS_READER", ())
        assert yb_engine._for_log(error, there, {"yb_r_m_0": "O'Neil"}).startswith("redshift error Exception 22P02. Its text is left out")
        assert "invalid input syntax" in yb_engine._for_log(error, there, {})
    assert for_name("redshift").error_codes(Exception({"C": "O'Neil"})) == [] == for_name("redshift").error_codes(Exception())


@pytest.mark.parametrize(("current", "sets"), [("0", True), ("10000", False), ("60000", True), ("10s", False), ("2min", True)])
def test_redshifts_lower_limit_is_left_alone(current, sets):
    sent = []

    class Cursor(_Cursor):
        def execute(self, sql, params=None):
            sent.append(sql)
            self.description, self._rows = (([("statement_timeout",)], [(current,)]) if sql.startswith("SHOW") else (None, []))

    for_name("redshift").limit_connection(types.SimpleNamespace(cursor=lambda: Cursor([])), 30)
    assert sent == ["SHOW statement_timeout", *(["SET statement_timeout TO 30000"] if sets else [])]


def _statements(name: str) -> list[q.Statement]:
    d, report = for_name(name), _report(name)
    measure = A.MEDIAN if d.has_median else A.SUM
    month = q.Group("orderDate", Grain.MONTH)
    kind_filter = [q.Filter("KIND", "contains", ("a_b",)), q.Filter("qty", "between", (1, 50))]
    return [
        q.aggregate(report, d, P, rows=[month], measures=[q.Measure("qty", measure)], filters=kind_filter, limit=10),
        q.aggregate(report, d, P, rows=[], measures=[q.Measure("qty", A.SUM)], limit=10),
        q.extents(report, d, P, month),
        q.detail(report, d, P, order=[("qty", True)], limit=20, offset=40),
        q.detail(report, d, P, filters=[q.Filter("KIND", "not_contains", ("x",))], limit=20),
        q.count(report, d, P),
        *([q.aggregate(report, d, P, measures=[q.Measure("qty", A.P90)])] if d.has_median else []),
        q.distinct_values(report, d, P, "KIND"),
    ]


@pytest.mark.parametrize("name", sorted(SQLGLOT))
def test_every_statement_parses_in_its_dialect(name):
    sqlglot = pytest.importorskip("sqlglot")
    d = for_name(name)
    for stmt in [*_statements(name), q.Statement(d.tables_sql(), {}), q.Statement(d.columns_sql(), {})]:
        sqlglot.parse_one(stmt.sql, read=SQLGLOT[name])  # raises on a syntax error


def test_statement_shapes():
    db, bq, ms = (_statements(n) for n in ("databricks", "bigquery", "mssql"))
    assert "date_trunc('month', orderDate)" in db[0].sql and "median(qty)" in db[0].sql
    assert "TIMESTAMP_TRUNC(CAST(orderDate AS TIMESTAMP), MONTH)" in bq[0].sql and "sum(qty)" in bq[0].sql
    assert "DATETRUNC(month, orderDate)" in ms[0].sql and "sum(CAST(qty AS BIGINT))" in ms[1].sql
    assert "count_big(*)" in ms[5].sql
    # SQL Server: an ORDER BY before every OFFSET, never two.
    for stmt in ms:
        assert stmt.sql.count("ORDER BY") <= 1
        assert "OFFSET" not in stmt.sql or "ORDER BY" in stmt.sql
    assert ms[0].sql.endswith("CASE WHEN DATETRUNC(month, orderDate) IS NULL THEN 1 ELSE 0 END, "
                              "DATETRUNC(month, orderDate)\nOFFSET 0 ROWS FETCH NEXT 10 ROWS ONLY")
    assert ms[1].sql.endswith("ORDER BY (SELECT NULL) OFFSET 0 ROWS FETCH NEXT 10 ROWS ONLY")
    assert ms[3].sql.endswith("ORDER BY qty DESC\nOFFSET 40 ROWS FETCH NEXT 20 ROWS ONLY")
    assert ms[4].sql.endswith("ORDER BY (SELECT NULL) OFFSET 0 ROWS FETCH NEXT 20 ROWS ONLY")


@pytest.mark.parametrize("name", ["bigquery", "mssql"])
def test_a_median_report_is_refused(tmp_path, name):
    report = _report_yaml("duckdb")  # asks for a median
    (tmp_path / "orders.yml").write_text(yaml.safe_dump(report), encoding="utf-8")
    url = {"bigquery": "bigquery://project/dataset", "mssql": "mssql+pyodbc://u:${NOT_SET}@host/db"}[name]
    (tmp_path / "datasources.yml").write_text(f'db: "{url}"\n', encoding="utf-8")
    ws = Workspace.open(tmp_path)
    assert "orders" not in ws.reports and f"median is not available on {name}" in ws.errors["orders"]


@pytest.mark.parametrize("asked", [None, "view", "alert"])
def test_a_default_median_does_not_stop_a_report_unless_it_is_asked_for(tmp_path, asked):
    report = {"id": "r", "title": "R", "datasource": "db", "sql": "SELECT 1 AS v",
              "result_columns": [{"name": "v", "type": "number"}]}
    measure = {"field": "v", "aggregation": "median"}
    if asked == "view":
        report["view"] = {"measures": [measure]}
    elif asked == "alert":
        report["alerts"] = [{"name": "a", "measure": measure, "when": {"above": 1}, "notify": "ops"}]
    (tmp_path / "r.yml").write_text(yaml.safe_dump(report), encoding="utf-8")
    (tmp_path / "datasources.yml").write_text('db: "bigquery://project/dataset"\n', encoding="utf-8")
    ws = Workspace.open(tmp_path)
    if asked:
        assert "median is not available on bigquery (fields v)" in ws.errors["r"]
    else:
        offered = ws.reports["r"].fields[0].measures
        assert A.MEDIAN not in offered and A.SUM in offered


# --- a mocked connection: the engine yamlboard builds, on a fake driver --------


class _Cursor:
    def __init__(self, log: list):
        self.log, self.description, self._rows = log, None, []

    def execute(self, sql, params=None):
        self.log.append((sql, dict(params or {})))
        if sql.lstrip().upper().startswith("SELECT"):
            self.description = [("orderDate", None, None, None, None, None, None),
                                ("qty", None, None, None, None, None, None)]
            self._rows = [(date(2026, 1, 1), 42)]
        else:
            self.description, self._rows = None, []

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def fetchone(self):
        return self.fetchall()[0] if self._rows else None

    def fetchmany(self, size=None):
        return self.fetchall()

    def close(self):
        pass

    rowcount = -1


class _Connection:
    def __init__(self, log: list):
        self.log = log

    def cursor(self):
        return _Cursor(self.log)

    def commit(self):
        self.log.append(("commit", {}))

    def rollback(self):
        self.log.append(("rollback", {}))

    def close(self):
        pass


def _fake_driver(log: list) -> types.ModuleType:
    dbapi = types.ModuleType("fake_dbapi")
    dbapi.paramstyle = "named"
    dbapi.Error = type("Error", (Exception,), {})
    dbapi.connect = lambda *a, **k: _Connection(log)
    return dbapi


@pytest.fixture
def fake_database(monkeypatch):
    """Registers a fake SQLAlchemy dialect under a database's name; yields its statement log."""
    log: list = []
    names: list[str] = []

    def register(name: str) -> list:
        dbapi = _fake_driver(log)
        cls = type(f"Fake_{name}", (DefaultDialect,), {
            "name": name, "driver": "fake", "paramstyle": "named", "supports_statement_cache": True,
            "import_dbapi": classmethod(lambda c: dbapi),
            "create_connect_args": lambda self, url: ([], {}),
            "_get_server_version_info": lambda self, con: (1, 0),
            "_get_default_schema_name": lambda self, con: "main",
            "get_isolation_level": lambda self, con: "AUTOCOMMIT",
            "do_ping": lambda self, con: True,
        })
        module = types.ModuleType(f"yb_fake_{name}")
        setattr(module, cls.__name__, cls)
        monkeypatch.setitem(__import__("sys").modules, module.__name__, module)
        registry.register(f"{name}.fake", module.__name__, cls.__name__)
        names.append(name)
        return log

    yield register
    for name in names:
        registry.impls.pop(f"{name}.fake", None)
    yb_engine._engine.cache_clear()


@pytest.mark.parametrize("name, utc", [("databricks", "SET TIME ZONE 'UTC'"), ("bigquery", None), ("mssql", None),
                                       ("redshift", "SET timezone TO 'UTC'")])
def test_a_statement_through_a_mocked_connection(fake_database, name, utc):
    log = fake_database(name)
    engine = engine_for(f"{name}+fake://user:secret@host/db")
    assert dialect_of(engine) is for_name(name)
    stmt = q.aggregate(_report(name), dialect_of(engine), P, rows=[q.Group("orderDate", Grain.MONTH)],
                       measures=[q.Measure("qty", A.SUM)], limit=10)
    # A timestamp filter's bound: sent as the driver's TIMESTAMP on BigQuery.
    stmt = q.Statement(stmt.sql.replace("where ", "where :yb_t IS NOT NULL AND ", 1),
                       {**stmt.binds, "yb_t": datetime(2026, 1, 1, 12)})
    df = run(engine, stmt)
    assert list(df.columns) == ["orderDate", "qty"] and df["qty"].tolist() == [42]
    sent = [s for s, _ in log]
    if utc:  # the session's time zone, set and committed on each new connection, before any report SQL
        at = sent.index(utc)
        assert sent[at + 1] == "commit" and at < next(i for i, s in enumerate(sent) if "FROM (" in s)
    else:
        assert not any(s.upper().startswith(("SET ", "ALTER ")) for s in sent)
    assert ("SET enable_case_sensitive_identifier TO true" in sent) is (name == "redshift")
    report_sql = next((s, b) for s, b in log if "FROM (" in s)
    t = report_sql[1].pop("yb_t")
    assert report_sql[1] == {"since": date(2026, 1, 1)}
    assert t.tzinfo is (timezone.utc if name == "bigquery" else None)
    assert sent[-1] == "rollback"  # yamlboard never writes: every run is rolled back


@pytest.mark.parametrize("name", SQLGLOT)
def test_the_data_tests_parse_and_name_their_subquery_columns(name):
    """SQL Server refuses a derived table with a column that has no name (``SELECT 1`` in ``unique``)."""
    sqlglot = pytest.importorskip("sqlglot")
    from yamlboard import data_tests
    from yamlboard.schema import Report

    report = Report.model_validate({
        "id": "r", "title": "R", "sql": "select id, kind from t", "result_columns": [{"name": "id"}, {"name": "kind"}],
        "tests": [{"not_null": ["id"]}, {"unique": ["id", "kind"]}, {"accepted_values": {"kind": ["a", "b"]}},
                  {"row_count": {"min": 1}}, {"expression": "id > 0"},
                  {"sees": {"kind": ["a", None]}}]})
    checks = data_tests.build(report, for_name(name), {})
    assert len(checks) == 7
    for check in checks:
        tree = sqlglot.parse_one(check.statement.sql, read=SQLGLOT[name])
        for sub in tree.find_all(sqlglot.exp.Subquery):
            named = (sqlglot.exp.Column, sqlglot.exp.Alias, sqlglot.exp.Star)
            assert all(isinstance(c, named) for c in sub.this.selects), check.statement.sql
