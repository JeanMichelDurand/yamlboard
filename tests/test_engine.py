"""Connections: a DuckDB file is not held open between statements and its statements take turns, and a failed
run names its log entry."""

import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus

import duckdb
import pytest
from sqlalchemy.exc import NoSuchModuleError
from sqlalchemy.pool import NullPool

from yamlboard import engine as engine_module
from yamlboard.dialects import for_name
from yamlboard.engine import DB_ERRORS, dialect_of, engine_for, error_text, run, sql_text
from yamlboard.names import DIALECT_NAMES, DRIVERS
from yamlboard.query import Statement

WRITER = "import duckdb, sys; duckdb.connect(sys.argv[1]).close(); print('opened')"


def test_a_duckdb_file_is_free_between_statements(tmp_path):
    path = tmp_path / "w.duckdb"
    duckdb.connect(str(path)).execute("create table t as select 1 as a").close()
    engine = engine_for(f"duckdb:///{path}?access_mode=READ_ONLY")
    assert isinstance(engine.pool, NullPool)
    assert run(engine, Statement("select a from t", {}))["a"].tolist() == [1]
    # Another process (a notebook kernel, a loader) can open it for writing while the app idles.
    writer = subprocess.run([sys.executable, "-c", WRITER, str(path)], capture_output=True, text=True, check=False)
    assert writer.stdout.strip() == "opened", writer.stderr


def test_a_duckdb_files_statements_take_turns(tmp_path, monkeypatch):
    # The connections one process opens to a file share its memory_limit: four heavy dashboard cells at once
    # ran it out of memory. Threads queue for the file instead.
    path = tmp_path / "t.duckdb"
    duckdb.connect(str(path)).execute("create table t as select 1 as a").close()
    engine = engine_for(f"duckdb:///{path}?access_mode=READ_ONLY")
    real, guard, inside, most = engine_module.pd.read_sql, threading.Lock(), [0], [0]

    def read_sql(*args, **kwargs):
        with guard:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        time.sleep(0.05)
        try:
            return real(*args, **kwargs)
        finally:
            with guard:
                inside[0] -= 1

    monkeypatch.setattr(engine_module.pd, "read_sql", read_sql)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: run(engine, Statement("select a from t", {})), range(4)))
    assert [r["a"].tolist() for r in results] == [[1]] * 4
    assert most[0] == 1


def test_memory_keeps_its_pool():
    assert not isinstance(engine_for("duckdb:///:memory:").pool, NullPool)


def test_a_failed_run_names_its_log_entry(tmp_path):
    missing = engine_for(f"duckdb:///{tmp_path / 'missing.duckdb'}?access_mode=READ_ONLY")
    with pytest.raises(DB_ERRORS) as failed:   # fails on connect, before any SQL
        run(missing, Statement("select 1", {}))
    assert len(failed.value.run_id) == 36 and "does not exist" in error_text(failed.value)
    with pytest.raises(DB_ERRORS) as failed:
        run(engine_for("duckdb:///:memory:"), Statement("select * from nowhere", {}))
    assert failed.value.run_id and "nowhere" in error_text(failed.value) and "select" not in error_text(failed.value)


def test_a_colon_in_a_literal_or_a_comment_is_not_a_bind():
    """As ``schema.sql_binds`` reads the SQL: a report that validates also runs."""
    sql = "select ':a' as s, 'x :b y' as t, :v as v -- :todo\n/* :c */"
    df = run(engine_for("duckdb:///:memory:"), Statement(sql, {"v": 1}))
    assert df.iloc[0].tolist() == [":a", "x :b y", 1]
    assert sql_text("select '12:30', 'a::int'").text == "select '12:30', 'a::int'"   # no bind there: unchanged


def test_a_slice_is_not_a_bind():
    """SQLAlchemy reads ``:2`` as a bind, ``schema.sql_binds`` does not: the report validates, so it runs."""
    df = run(engine_for("duckdb:///:memory:"), Statement("select [1,2,3][:2] as x, :v as v", {"v": 1}))
    assert df.iloc[0].tolist()[1] == 1 and list(df.iloc[0]["x"]) == [1, 2]


def test_two_spellings_of_one_file_share_its_lock(tmp_path, monkeypatch):
    path = tmp_path / "same.duckdb"
    duckdb.connect(str(path)).close()
    monkeypatch.chdir(tmp_path)
    absolute, relative = engine_for(f"duckdb:///{path}"), engine_for("duckdb:///same.duckdb")
    assert absolute is not relative
    assert engine_module._ONE_AT_A_TIME[absolute] is engine_module._ONE_AT_A_TIME[relative]


def test_a_statement_of_a_page_that_is_gone_is_dropped(tmp_path):
    path = tmp_path / "gone.duckdb"
    duckdb.connect(str(path)).close()
    engine, gone = engine_for(f"duckdb:///{path}"), threading.Event()
    with engine_module.abandoned_when(gone):
        assert run(engine, Statement("select 1 as a", {}))["a"].tolist() == [1]
        gone.set()
        with pytest.raises(engine_module.Abandoned):
            run(engine, Statement("select 1 as a", {}))
    assert run(engine, Statement("select 1 as a", {}))["a"].tolist() == [1]   # out of the block: run


def test_in_memory_engine_serves_many_threads():
    """Dashboard cells run in threads. The default pool for an in-memory DuckDB (one connection a thread, five
    kept) closed the oldest threads' connections while they ran: 74 to 492 of 480 to 2,400 statements failed
    from 16 threads, "Connection already closed!" (2026-12-23)."""
    eng = engine_for("duckdb:///:memory:")

    def work(_: int) -> int:
        return int(run(eng, Statement("SELECT sum(range) AS s FROM range(100000)", {}))["s"].iloc[0])

    with ThreadPoolExecutor(16) as pool:
        assert set(pool.map(work, range(320))) == {sum(range(100000))}


# --- ${VAR} in a datasource URL ------------------------------------------------


@pytest.fixture(autouse=True)
def no_secrets_from_other_tests(monkeypatch):
    monkeypatch.setattr(engine_module, "_SECRETS", {})


def test_a_changed_variable_builds_a_new_engine(tmp_path, monkeypatch):
    """The cache keys on the URL once expanded: the same ``${VAR}`` URL reaches the file the variable names now."""
    url = "duckdb:///${YB_TEST_FILE}?access_mode=READ_ONLY"
    for name, value in (("a", 1), ("b", 2)):
        path = tmp_path / f"{name}.duckdb"
        duckdb.connect(str(path)).execute(f"create table t as select {value} as v").close()
    monkeypatch.setenv("YB_TEST_FILE", str(tmp_path / "a.duckdb"))
    first = engine_for(url)
    assert run(first, Statement("select v from t", {}))["v"].tolist() == [1]
    monkeypatch.setenv("YB_TEST_FILE", str(tmp_path / "b.duckdb"))
    second = engine_for(url)
    assert second is not first
    assert run(second, Statement("select v from t", {}))["v"].tolist() == [2]
    monkeypatch.setenv("YB_TEST_FILE", str(tmp_path / "a.duckdb"))
    assert engine_for(url) is first  # unchanged: still one engine a URL


def test_no_secret_in_a_log_line_or_an_error(monkeypatch, caplog):
    """A query value is a secret (SQLAlchemy's hide_password covers only the password): DuckDB quotes the one it
    cannot cast, and the shown error, the log and the INFO line's URL say ``${VAR}``."""
    monkeypatch.setenv("YB_TEST_SECRET", "abcS3cret")
    caplog.set_level("INFO", logger="yamlboard")
    engine = engine_for("duckdb:///:memory:?threads=${YB_TEST_SECRET}")
    with pytest.raises(DB_ERRORS) as failed:
        run(engine, Statement("select 1", {}))
    assert "abcS3cret" in str(failed.value)  # the driver's own message quotes it...
    assert "abcS3cret" not in error_text(failed.value) and "${YB_TEST_SECRET}" in error_text(failed.value)
    lines = [r.getMessage() for r in caplog.records]
    assert lines and not [m for m in lines if "abcS3cret" in m]
    assert "?threads=${YB_TEST_SECRET}\n" in lines[0]  # the URL as written


def test_a_secret_is_caught_decoded_too(monkeypatch):
    """SQLAlchemy URL-decodes a query value before the driver sees it, and quotes."""
    monkeypatch.setenv("YB_TEST_SECRET", "ab%40cS3cret")
    with pytest.raises(DB_ERRORS) as failed:
        run(engine_for("duckdb:///:memory:?threads=${YB_TEST_SECRET}"), Statement("select 1", {}))
    assert "ab@cS3cret" in str(failed.value) and "ab@cS3cret" not in error_text(failed.value)


def test_a_host_or_port_variable_is_no_secret(monkeypatch):
    """Only the password and query values are redacted: a port of 1 must not rewrite "LINE 1" in every error."""
    monkeypatch.setenv("YB_TEST_PORT", "1")
    monkeypatch.setenv("YB_TEST_HOST", "localhost")
    monkeypatch.setenv("YB_TEST_PW", "pw")
    monkeypatch.setenv("YB_TEST_TOKEN", "t0k")
    engine_module._remember_secrets("postgresql://u:${YB_TEST_PW}@${YB_TEST_HOST}:${YB_TEST_PORT}/db?t=${YB_TEST_TOKEN}")
    assert engine_module.redact("LINE 1: localhost") == "LINE 1: localhost"
    assert engine_module.redact("pw t0k") == "${YB_TEST_PW} ${YB_TEST_TOKEN}"
    assert engine_module._secret_names("duckdb:///${DIR}/w.duckdb") == set()


def test_an_engine_that_cannot_be_built_keeps_its_error_type(monkeypatch):
    """SQLAlchemy's error quoting the URL it could not use: the same type (in DB_ERRORS, which the board catches),
    no secret, no chained original."""
    from sqlalchemy.exc import ArgumentError

    def refuse(full):
        raise ArgumentError(f"Could not use {full}")

    monkeypatch.setattr(engine_module, "_engine", refuse)
    monkeypatch.setenv("YB_TEST_KEY", "k3yS3cret")
    with pytest.raises(ArgumentError) as bad:
        engine_for("postgresql://u:${YB_TEST_KEY}@h/db")
    assert str(bad.value) == "Could not use postgresql://u:${YB_TEST_KEY}@h/db"
    assert bad.value.__cause__ is None and bad.value.__suppress_context__


def test_a_url_shown_keeps_its_variables_and_hides_its_password():
    shown = engine_module.shown_url
    assert shown("postgresql://u:pw@h/db") == "postgresql://u:***@h/db"
    assert shown("duckdb:///${DIR}/w.duckdb") == "duckdb:///${DIR}/w.duckdb"
    assert shown("snowflake://${U}:${P}@acct/db?token=${T}") == "snowflake://${U}:***@acct/db?token=${T}"
    assert shown("postgresql://u:pw@h:${PORT}/db") == "postgresql://***@h:${PORT}/db"


def test_dialect_of_an_unreachable_postgres():
    """Asking for the dialect connects (TimescaleDB is read from the server); a server that is down must fail at the
    statement, where the pages catch it, not here."""
    pytest.importorskip("psycopg")
    engine = engine_for("postgresql+psycopg://nobody@127.0.0.1:1/none")
    assert dialect_of(engine) is for_name("postgresql")


# The password is S3cr@t+x/9 (or the like), as typed: SQLAlchemy reads the host from what follows its first @.
@pytest.mark.parametrize("password, parts", [("S3cr@t+x/9", ("S3cr", "t+x")), ("S3cr@tail", ("S3cr", "tail")),
                                             ("S3cr@t:x9", ("S3cr", "x9")), ("S3cr@t?x9", ("S3cr", "x9"))])
@pytest.mark.parametrize("driver", ["postgresql+psycopg", "mariadb+pymysql"])
@pytest.mark.parametrize("variable", [True, False])
def test_no_part_of_a_password_that_is_not_encoded_shows(monkeypatch, caplog, driver, password, parts, variable):
    pytest.importorskip(driver.split("+")[1])
    monkeypatch.setenv("YB_TEST_PW", password)
    caplog.set_level("INFO", logger="yamlboard")
    url = f"{driver}://u:{'${YB_TEST_PW}' if variable else password}@127.0.0.1:1/db"
    with pytest.raises((*DB_ERRORS, ValueError)) as failed:
        run(engine_for(url), Statement("select 1", {}))
    assert "%40" in str(failed.value) and "%40" in error_text(failed.value)
    said = "\n".join([str(failed.value), error_text(failed.value), engine_module.shown_url(url), caplog.text])
    assert not [p for p in parts if p in said], said
    assert failed.value.__cause__ is None and failed.value.__context__ is None


@pytest.mark.parametrize("url, shown", [
    ("duckdb:///x.duckdb?motherduck_token=S3cr", "duckdb:///x.duckdb?motherduck_token=***"),
    ("postgresql+psycopg://u@h/db?password=S3cr&sslmode=require", "postgresql+psycopg://u@h/db?password=***&sslmode=require"),
    ("mssql+pyodbc:///?odbc_connect=SERVER%3Dh%3BPWD%3DS3cr", "mssql+pyodbc:///?odbc_connect=***"),
    ("clickhousedb://u@h/d?https_proxy=http://a:S3cr@p", "clickhousedb://u@h/d?https_proxy=***"),
    ("clickhousedb://u@h/d?https_proxy=http%3A%2F%2Fa%3AS3%2540cr%40p%3A80&x=1", "clickhousedb://u@h/d?https_proxy=***&x=1"),
    *((f"clickhousedb://u@h/d?https_proxy={write(p)}", "clickhousedb://u@h/d?https_proxy=***")  # an e-mail, a domain's user
      for p in ("http://me@corp.com:S3cr@p:80", "http://DOM/u:S3cr@p", "me@corp.com:S3cr@p:80") for write in (str, quote_plus)),
    ("trino://u@h/c?proxy_url=a:S3cr@p:80", "trino://u@h/c?proxy_url=***"),
    ("postgresql://u:S3cr@h/d?proxy_url=http://:S3cr@p", "postgresql://***"),
    ("clickhousedb://u@h/d?http_proxy=http://a:S3cr&9@p", "clickhousedb://u@h/d?http_proxy=***"),
    *((f"clickhousedb://u@h/d?http_proxy={p}", f"clickhousedb://u@h/d?http_proxy={quote_plus(p)}") for p in (
        "http://p:80", "http://p", "http://a@p:80/", "p:80", "http://[::1]:80")),  # no password in it
    ("clickhousedb://u@h/d?http_proxy=${PROXY}", "clickhousedb://u@h/d?http_proxy=${PROXY}"),
    ("duckdb:///x.duckdb?motherduck_token=${TOK}", "duckdb:///x.duckdb?motherduck_token=${TOK}"),
    ("postgresql://DOM/u:S3cr@h/db", "postgresql://***@h/db"),
    ("postgresql://r:S3cr@h/db?password=S3cr@S3cr", "postgresql://***"),
    ("postgresql:///u:S3cr@h/db", "postgresql://***@h/db"),
    ("postgresql://h:5432/db?user=ann@x.com&password=S3cr@S3cr", "postgresql://***"),
    ("postgresql://u:S3cr@S3cr@h/db?password=S3cr", "postgresql://***@h/db?password=***"),
    ("postgresql+psycopg://user:S3cr/db", "postgresql+psycopg://***"), ("postgresql:/user:S3cr@host/db", "***"),
    ("user:S3cr@h/db?next=http://y", "***")])
def test_a_shown_url_hides_what_its_options_and_login_hold(url, shown):
    assert engine_module.shown_url(url) == shown


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://user:S3cret9/db", "postgresql+psycopg://user:S3cret9", "postgresql:/user:S3cret9@host/db",
    "postgresql:user:S3cret9@host/db", "user:S3cret9@host/db", "my sql://user:S3cret9@host/db",
    "Server=host;Password=S3cret9", "jdbc:postgresql://host/db?password=S3cret9", "postgresql:///user:S3cret9@host/db"])
def test_a_url_that_cannot_be_read_is_not_quoted(url):
    with pytest.raises(Exception) as e:
        engine_for(url).connect()
    assert "S3cret9" not in str(e.value), str(e.value)
    assert "URL" in str(e.value) or isinstance(e.value, ImportError)  # a driver that is not installed
    assert "S3cret9" not in repr(e.value.args) and e.value.__cause__ is None


def test_an_at_sign_elsewhere_in_a_url_is_no_password():
    tail = engine_module._misread_password
    assert tail("postgresql://u:S3cr@t@h/db") and tail("postgresql://ann@example.com:S3cr@t@h/db")
    for url in ("postgresql://u:S3cr%40t@h/db", "postgresql://ann@example.com:pw@h/db", "duckdb:///a@b/c@d.duckdb",
                "postgresql://u@h/db@x", "sqlite:///file:a@b@c.db?mode=ro&uri=true", "duckdb:///C:a@b.duckdb", "postgresql:///db"):
        assert not tail(url), url


@pytest.mark.parametrize(("url", "driver", "pinged"), [
    ("postgresql+psycopg://u@h/d", "psycopg", True), ("mysql+pymysql://u@h/d", "pymysql", True),
    ("mariadb+pymysql://u@h/d", "pymysql", True), ("oracle+oracledb://u@h/?service_name=s", "oracledb", True),
    ("mssql+pyodbc://u@h/d?driver=x", "pyodbc", True), ("snowflake://u:p@a/d", "snowflake.sqlalchemy", False),
    ("sqlite://", "sqlite3", False), ("duckdb:///:memory:", "duckdb", False)])
def test_a_server_s_pooled_connection_is_checked_before_use(url, driver, pinged):
    pytest.importorskip(driver, exc_type=ImportError)
    assert engine_for(url).pool._pre_ping is pinged


@pytest.mark.parametrize("scheme", sorted(DRIVERS))
def test_a_driver_that_is_not_there_names_its_extra(scheme, monkeypatch):
    """Not "No module named 'psycopg'", which names no package of yamlboard."""
    from yamlboard import engine

    name, extra, written, _ = DRIVERS[scheme]

    def gone(*args):
        raise ModuleNotFoundError("No module named 'x'")

    monkeypatch.setattr(engine, "_engine", gone)
    monkeypatch.setattr(engine, "find_spec", lambda module: None)
    with pytest.raises(ModuleNotFoundError) as e:
        engine.engine_for(f"{written}://u:s3cretpw@h/{scheme}")
    assert str(e.value) == f'the driver of {name} is not there: install it with `pip install "yamlboard[{extra}]"`'
    if written != scheme:
        with pytest.raises(ModuleNotFoundError) as e:
            engine.engine_for(f"{scheme}://u:s3cretpw@h/{scheme}")
        assert f"start the address with {written}://" in str(e.value) and "s3cretpw" not in str(e.value)
        monkeypatch.setattr(engine, "find_spec", lambda module: object())   # installed: SQLAlchemy 2.0 asks psycopg2 for postgresql://
        with pytest.raises(ModuleNotFoundError) as e:
            engine.engine_for(f"{scheme}://u:s3cretpw@h/{scheme}")
        assert str(e.value) == f"the driver of {name} is not there: start the address with {written}://"


@pytest.mark.parametrize(("scheme", "written"), [
    ("postgres", "postgresql+psycopg"), ("timescaledb", "postgresql+psycopg"), ("PostgreSQL+psycopg", "postgresql+psycopg"),
    ("clickhouse", "clickhousedb"), ("sqlserver", "mssql+pyodbc")])
def test_another_name_of_a_database_says_how_to_write_it(scheme, written, monkeypatch):
    """Raised here: once loaded, clickhouse-connect makes SQLAlchemy know ``clickhouse`` too, whatever test loaded it."""
    def unknown(*args):
        raise NoSuchModuleError(f"Can't load plugin: sqlalchemy.dialects:{scheme}")

    monkeypatch.setattr(engine_module, "_engine", unknown)
    with pytest.raises(NoSuchModuleError, match=rf"start the address with {re.escape(written)}://$"):
        engine_for(f"{scheme}://u:s3cretpw@h/db")


def test_redshift_with_the_driver_of_its_library_says_how_to_write_it(monkeypatch):
    """The library's default is psycopg2, and it says so with an ``ImportError`` that is no ``ModuleNotFoundError``."""
    def gone(*args):
        raise ImportError("No module named psycopg2")

    monkeypatch.setattr(engine_module, "_engine", gone)
    monkeypatch.setattr(engine_module, "find_spec", lambda module: object())
    with pytest.raises(ImportError, match=r"start the address with redshift\+redshift_connector://$"):
        engine_for("redshift://u:p@h/db")


def test_a_driver_that_misses_a_library_of_the_system_says_which(monkeypatch):
    def broken(*args):
        raise ImportError("libodbc.so.2: cannot open shared object file")

    monkeypatch.setattr(engine_module, "_engine", broken)
    with pytest.raises(ImportError, match=r"^libodbc.so.2: cannot open"):
        engine_for("mssql+pyodbc://u:p@h/db")


def test_a_driver_named_in_a_right_address_is_not_corrected(monkeypatch):
    def gone(*args):
        raise ModuleNotFoundError("No module named 'clickhouse_connect'")

    monkeypatch.setattr(engine_module, "_engine", gone)
    monkeypatch.setattr(engine_module, "find_spec", lambda module: None)
    with pytest.raises(ModuleNotFoundError) as e:
        engine_for("clickhousedb+connect://u:p@h/db")
    assert str(e.value) == 'the driver of ClickHouse is not there: install it with `pip install "yamlboard[clickhouse]"`'
    monkeypatch.setattr(sys, "frozen", True, raising=False)   # the standalone executable has no pip
    with pytest.raises(ModuleNotFoundError) as e:
        engine_for("clickhousedb://u:p@h/db")
    assert "pip install" not in str(e.value) and "yamlboard's Python package with its extra `clickhouse`" in str(e.value)


def test_each_driver_has_its_extra_and_its_line_in_the_quickstart():
    from pathlib import Path

    root = Path(__file__).parents[1]
    project, quickstart = ((root / f).read_text(encoding="utf-8") for f in ("pyproject.toml", "docs/quickstart.md"))
    assert set(DRIVERS) == set(DIALECT_NAMES) - {"duckdb", "sqlite"}
    for _, extra, _, _ in DRIVERS.values():
        assert re.search(rf"^{extra} = \[", project, re.MULTILINE) and f"yamlboard[{extra}]" in quickstart


def test_a_number_sqlite_cannot_hold_is_a_database_error(tmp_path):
    engine = engine_for(f"sqlite:///{tmp_path / 'a.db'}")
    with pytest.raises(DB_ERRORS):
        run(engine, Statement("select :n as n", {"n": 2**63}))
    assert run(engine, Statement("select :n as n", {"n": 2**63 - 1})).iloc[0, 0] == 2**63 - 1
