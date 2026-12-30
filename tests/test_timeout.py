"""A datasource's ``timeout``: a statement past it is stopped, with a message a reader understands."""

import copy
import threading
import time
import types
from pathlib import Path

import duckdb
import pytest
import yaml
from sqlalchemy import make_url
from sqlalchemy.exc import SQLAlchemyError

from tests.conftest import db_url
from yamlboard import cli, export_cmd, sources
from yamlboard import query as q
from yamlboard.dialects import for_name
from yamlboard.engine import (
    DB_ERRORS,
    LimitedUrl,
    TimeLimit,
    Workspace,
    deadline,
    engine_for,
    error_text,
    execute,
    read_datasources,
    run,
)
from yamlboard.schema import timeout_seconds

SAID = "stopped after 1 s, the longest a query may take here (`timeout` in datasources.yml)"
READ = "stopped after 1 s, the longest a query may take here: a shorter period"
_COUNT = "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < {n}) SELECT count(*) AS n FROM t{more}"
_CROSS = "SELECT count(*) AS n FROM {t} a, {t} b, {t} c, {t} d, {t} e, {t} f WHERE a.{c} <> b.{c}"
# For hours each, on its database, unless stopped.
SLOW = {
    "duckdb": "SELECT count(*) AS n FROM range(100000000) a, range(100000000) b WHERE a.range + b.range = 7",
    "sqlite": _COUNT.format(n=10**12, more=""),
    "postgres": "SELECT count(*) AS n FROM generate_series(1, 1000000) a, generate_series(1, 1000000) b WHERE a + b = 7",
    "mariadb": _CROSS.format(t="information_schema.collations", c="id"),
    "clickhouse": "SELECT count() AS n FROM numbers(1000000000000000) WHERE number * number % 7 = 3",
    "trino": "SELECT count(*) AS n FROM {0} a(x), {0} b(y), {0} c(z), {0} d(w) WHERE x * y + z * w = 7".format(
        "UNNEST(sequence(1, 10000))"),
    "oracle": _CROSS.format(t="all_objects", c="object_id"),
}
QUICK = {"oracle": "SELECT 1 AS n FROM dual"}


def _connection(engine):
    """The driver's connection that the next statement gets."""
    with engine.connect() as con:
        return con.connection.dbapi_connection


def _url(name, tmp_path):
    if name == "duckdb":
        return "duckdb:///:memory:"
    return f"sqlite:///{tmp_path / 'w.db'}" if name == "sqlite" else db_url(name)


@pytest.mark.parametrize("name", ["duckdb", "sqlite", *(pytest.param(n, marks=pytest.mark.db(n))
                                                        for n in ("postgres", "mariadb", "oracle", "clickhouse", "trino"))])
def test_a_slow_statement_is_stopped_and_the_connection_serves_on(name, tmp_path, caplog):
    caplog.set_level("INFO", "yamlboard")
    engine = engine_for(LimitedUrl(_url(name, tmp_path), 1))
    quick = q.Statement(QUICK.get(name, "SELECT 1 AS n"), {})
    assert len(run(engine, quick)) == 1
    start = time.perf_counter()
    with pytest.raises(DB_ERRORS) as failed:
        run(engine, q.Statement(SLOW[name], {}))
    assert 1 <= time.perf_counter() - start < 10
    assert isinstance(failed.value, TimeLimit) and error_text(failed.value).startswith(SAID)
    assert len(failed.value.run_id) == 36 and "the database said: " in caplog.text  # its own words, in the log
    for _ in range(3):
        assert len(run(engine, quick)) == 1
    # Another error keeps its message.
    with pytest.raises(DB_ERRORS) as failed:
        run(engine, q.Statement("SELECT * FROM yb_nowhere", {}))
    assert not isinstance(failed.value, TimeLimit)


@pytest.mark.parametrize("name", ["duckdb", "sqlite", *(pytest.param(n, marks=pytest.mark.db(n))
                                                        for n in ("postgres", "mariadb", "oracle", "clickhouse", "trino"))])
def test_a_stopped_connection_is_not_used_again(name, tmp_path):
    engine = engine_for(LimitedUrl(_url(name, tmp_path), 1))
    before = _connection(engine)
    with pytest.raises(TimeLimit):
        run(engine, q.Statement(SLOW[name], {}))
    assert _connection(engine) is not before


@pytest.mark.parametrize("name", ["duckdb", "sqlite"])
def test_a_late_interrupt_stops_nothing_else(name, tmp_path, monkeypatch):
    """The timer fires once the statement has ended, its result in hand: the result stands, the next one runs."""
    engine = engine_for(LimitedUrl(_url(name, tmp_path), 1))
    before = _connection(engine)

    def read(con, sql, binds):
        rows = con.execute(sql, binds).fetchall()
        time.sleep(1.2)
        return rows

    assert execute(engine, q.Statement("SELECT 1 AS n", {}), read)[0] == [(1,)]
    assert len(run(engine, q.Statement("SELECT 2 AS n", {}))) == 1 and _connection(engine) is not before


@pytest.mark.db("postgres")
def test_postgresql_limits_the_transaction_only():
    """Nothing is left on the session, which a pooler may lend to another client."""
    engine = engine_for(LimitedUrl(db_url("postgres"), 7))
    shown = q.Statement("SELECT current_setting('statement_timeout') AS t", {})
    assert run(engine, shown)["t"].tolist() == ["7s"]
    with engine.connect() as con:
        assert con.exec_driver_sql("SHOW statement_timeout").scalar() == "0"
    assert run(engine_for(db_url("postgres")), shown)["t"].tolist() == ["0"]


@pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.db(n)) for n in ("postgres", "mariadb")])
def test_a_lower_limit_of_the_connection_stays(name):
    """As set on the account: the session starts with it. Its message is the database's, which knows its seconds."""
    def url(seconds):
        full = make_url(db_url(name))
        if name == "postgres":
            option = {"options": f"-c statement_timeout={seconds}s"}
        elif full.get_backend_name() == "mysql":
            option = {"init_command": f"SET max_execution_time = {seconds * 1000}"}
        else:
            option = {"init_command": f"SET max_statement_time = {seconds}"}
        return full.update_query_dict(option).render_as_string(hide_password=False)

    slow = q.Statement(SLOW[name], {})
    start = time.perf_counter()
    with pytest.raises(DB_ERRORS) as failed:
        run(engine_for(LimitedUrl(url(1), 30)), slow)
    assert 1 <= time.perf_counter() - start < 10
    assert not isinstance(failed.value, TimeLimit) and "30 s" not in error_text(failed.value)
    with pytest.raises(TimeLimit, match="stopped after 1 s"):
        run(engine_for(LimitedUrl(url(60), 1)), slow)


def test_the_wait_for_a_duckdb_file_does_not_count(tmp_path):
    engine = engine_for(LimitedUrl(f"duckdb:///{tmp_path / 'w.duckdb'}", 1))
    failed, got = [], []

    def slow():
        with pytest.raises(TimeLimit) as e:
            run(engine, q.Statement(SLOW["duckdb"], {}))
        failed.append(e.value)

    threads = [threading.Thread(target=slow) for _ in range(2)]
    threads.append(threading.Thread(target=lambda: got.append(run(engine, q.Statement("SELECT 1 AS n", {})))))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(failed) == 2 and len(got) == 1


# --- what each driver is told, without its server -----------------------------


class _Connection:
    def __init__(self, version="8.4.0", limit=0):
        self.sent, self.version, self.limit, self.description = [], version, limit, None
        self._client = types.SimpleNamespace(default_query_job_config=types.SimpleNamespace())

    def cursor(self):
        return self

    def execute(self, sql):
        self.sent.append(sql)
        self.description = [("v",)] if sql.startswith("SELECT") else None

    def fetchone(self):
        return (self.limit if "@@" in self.sent[-1] else self.version,)

    def close(self):
        pass


@pytest.mark.parametrize(("name", "version", "sent"), [
    ("snowflake", "", ["ALTER SESSION SET STATEMENT_TIMEOUT_IN_SECONDS = 30"]),
    ("databricks", "", ["SET STATEMENT_TIMEOUT = 30"]),
    ("mariadb", "11.4.2-MariaDB", ["SELECT version()", "SELECT @@max_statement_time",
                                  "SET SESSION max_statement_time = 30"]),
    ("mysql", "8.4.0", ["SELECT version()", "SELECT @@max_execution_time",
                        "SET SESSION max_execution_time = 30000"]),
    ("postgresql", "", []), ("duckdb", "", []), ("sqlite", "", []),
])
def test_the_session_is_told_its_limit(name, version, sent):
    connection = _Connection(version)
    for_name(name).limit_connection(connection, 30)
    assert connection.sent == sent


@pytest.mark.parametrize(("limit", "sets"), [(0, True), (20000, False), (30000, True), (60000, True)])
def test_mysqls_lower_limit_is_left_alone(limit, sets):
    connection = _Connection("8.4.0", limit)
    for_name("mysql").limit_connection(connection, 30)
    assert any(s.startswith("SET") for s in connection.sent) is sets


def test_the_driver_is_told_its_limit():
    for name, read in {"oracle": lambda c: c.call_timeout / 1000, "mssql": lambda c: c.timeout,
                       "bigquery": lambda c: c._client.default_query_job_config.job_timeout_ms / 1000}.items():
        connection = _Connection()
        for_name(name).limit_connection(connection, 30)
        assert read(connection) == 30 and not connection.sent


def test_bigquerys_client_takes_the_limit():
    bigquery = pytest.importorskip("google.cloud.bigquery")
    credentials = pytest.importorskip("google.auth.credentials").AnonymousCredentials()
    client = bigquery.Client("p", credentials, default_query_job_config=bigquery.QueryJobConfig())
    for_name("bigquery").limit_connection(types.SimpleNamespace(_client=client), 30)
    assert client.default_query_job_config.job_timeout_ms == "30000"


# --- datasources.yml ----------------------------------------------------------


def test_the_setting():
    assert [timeout_seconds(v) for v in (None, "off", False, 0, 45, "30s", "2m")] == [None, None, None, None, 45, 30, 120]
    for bad in ("soon", "2d", -1, True):
        with pytest.raises(ValueError, match="^timeout: "):
            timeout_seconds(bad)


def _project(tmp_path, entry, report=None):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": entry, "free": "duckdb:///:memory:"}))
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "datasource": "db", "sql": SLOW["duckdb"],
        "fields": [{"name": "n", "type": "integer"}],
        "tests": [{"unique": ["n"]}],
        "alerts": [{"name": "a", "when": {"above": 0}, "notify": ["mail"]}], **(report or {})}))
    if report and "sources" in report:  # a joined report names no datasource of its own
        p = tmp_path / "r.yml"
        p.write_text(yaml.safe_dump({k: v for k, v in yaml.safe_load(p.read_text()).items() if k != "datasource"}))
    return tmp_path


def test_datasources_yml(tmp_path):
    memory = "duckdb:///:memory:"
    _project(tmp_path, {"url": memory, "timeout": "30s", "cache": "5m"})
    urls, caches = read_datasources(tmp_path / "datasources.yml")
    assert urls == {"db": memory, "free": memory} and caches == {"db": 300}
    assert urls["db"].timeout == 30 and copy.deepcopy(urls["db"]).timeout == 30
    assert type(urls["free"]) is str
    engines = [engine_for(u) for u in (urls["db"], urls["free"], LimitedUrl(memory, 5))]
    assert len(set(map(id, engines))) == 3 and engine_for(urls["db"]) is engines[0]
    _project(tmp_path, {"url": memory, "timeout": "off"})
    assert type(read_datasources(tmp_path / "datasources.yml")[0]["db"]) is str
    _project(tmp_path, {"url": memory, "timeout": "soon"})
    with pytest.raises(ValueError, match="datasource 'db': timeout: not a duration: 'soon'"):
        read_datasources(tmp_path / "datasources.yml")


# --- where it applies ---------------------------------------------------------

LIMITED = {"url": "duckdb:///:memory:", "timeout": 1}


@pytest.mark.parametrize("command", [["check"], ["test"], ["alert", "--dry-run"]])
def test_the_commands(tmp_path, capsys, command, monkeypatch):
    monkeypatch.chdir(tmp_path)  # where `alert` keeps its state
    _project(tmp_path, LIMITED)
    assert cli.main([*command, str(tmp_path)]) not in (0, None)
    out = capsys.readouterr()
    assert SAID in out.out + out.err


def test_export(tmp_path, capsys):
    _project(tmp_path, LIMITED)
    code = cli.main(["export", "r", "--reports", str(tmp_path), "--format", "csv", "-o", str(tmp_path / "r.csv")])
    out = capsys.readouterr()
    assert code == export_cmd.DB_FAILED and SAID in out.out + out.err


def test_the_board(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    _project(tmp_path, LIMITED)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    at = AppTest.from_file(str(Path(cli.__file__).with_name("app.py")), default_timeout=30)
    at.run()
    assert not at.exception and any(READ in e.value for e in at.error)


def test_a_stopped_result_is_not_cached(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    path = str(tmp_path / "w.duckdb")

    def view(sql):
        with duckdb.connect(path) as con:
            con.execute(f"CREATE OR REPLACE VIEW v AS {sql}")

    view(SLOW["duckdb"])
    _project(tmp_path, {"url": f"duckdb:///{path}", "timeout": 1, "cache": "1h"}, {"sql": "select n from v"})
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    at = AppTest.from_file(str(Path(cli.__file__).with_name("app.py")), default_timeout=30).run()
    assert any(READ in e.value for e in at.error)
    view("SELECT 1 AS n")
    at.run()
    assert not at.exception and not at.error


def test_a_source_and_the_join(tmp_path):
    fields = {"sql": "select n from s"}
    _project(tmp_path, LIMITED, {**fields, "sources": {"s": {"datasource": "db", "sql": SLOW["duckdb"]}}})
    ws = Workspace.open(tmp_path)
    with pytest.raises(DB_ERRORS) as failed:
        sources.engine_at(q.place(ws.reports["r"], ws.url(ws.reports["r"]), {}))
    assert str(failed.value).startswith(f"source 's' (datasource 'db'): {SAID}")
    _project(tmp_path, LIMITED, {**fields, "sources": {"s": {"datasource": "db", "sql": "select 1 as n"}}})
    ws = Workspace.open(tmp_path)
    engine = sources.engine_at(q.place(ws.reports["r"], ws.url(ws.reports["r"]), {}))
    with pytest.raises(TimeLimit):
        run(engine, q.Statement(SLOW["duckdb"], {}))
    assert len(run(engine, q.Statement("select n from s", {}))) == 1


def test_batches_count_together(monkeypatch):
    in_time = deadline(engine_for(LimitedUrl("duckdb:///:memory:", 1)))
    in_time()
    late = time.perf_counter() + 1
    monkeypatch.setattr(time, "perf_counter", lambda: late)
    with pytest.raises(TimeLimit):
        in_time()
    deadline(engine_for("duckdb:///:memory:"))()


def test_the_error_is_copied_whole():
    error = TimeLimit(3)
    error.run_id = "x"
    again = copy.copy(error)
    assert again.seconds == 3 and again.run_id == "x" and str(again) == str(error) and isinstance(again, SQLAlchemyError)
