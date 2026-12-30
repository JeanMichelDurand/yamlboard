"""*Save* in the dev app: the connection's line in ``datasources.yml``."""

from pathlib import Path

import pytest
import yaml
from sqlalchemy import make_url

from tests.test_dev import button, dev  # noqa: F401 — the fixture
from yamlboard import dev_datasources as dd
from yamlboard.engine import read_datasources

ORA = "oracle+oracledb://rep:s3cr%40t@db:1521/?service_name=PDB1"


def saved(path: Path, name: str, url: str) -> dd.Change:
    change = dd.plan(path, name, url)
    dd.add(change)
    return change


def test_the_file_is_created_without_the_password(tmp_path, monkeypatch):
    f = tmp_path / "datasources.yml"
    change = saved(f, "default", ORA)
    assert f.read_text() == 'default: "oracle+oracledb://rep:${DEFAULT_PASSWORD}@db:1521/?service_name=PDB1"\n'
    assert change.variables == (("DEFAULT_PASSWORD", "s3cr%40t"),)
    monkeypatch.setenv(*change.variables[0])
    from yamlboard.engine import expand_env
    assert make_url(expand_env(read_datasources(f)[0]["default"])).password == "s3cr@t"


def test_a_line_is_added_and_the_rest_kept(tmp_path):
    f = tmp_path / "datasources.yml"
    old = "# ours\r\npg: 'postgresql+psycopg://u:${PW}@h/db'  # do not touch"
    f.write_bytes(old.encode())
    saved(f, "ora", ORA)
    assert f.read_bytes().decode().startswith(old + "\r\nora: ")
    assert list(read_datasources(f)[0]) == ["pg", "ora"]
    before = f.read_bytes()
    assert saved(f, "ora", ORA.replace("s3cr%40t", "other")).line is None  # the same but for its password
    assert f.read_bytes() == before


def test_a_name_taken_by_another_connection(tmp_path):
    f = tmp_path / "datasources.yml"
    f.write_text("default: 'duckdb:///w.duckdb'\noracle: 'oracle+oracledb://x@y/z'\n")
    assert saved(f, "default", ORA).name == "oracle_2"
    assert dd.plan(f, "default", ORA) == dd.Change(f, "oracle_2")  # found under its name, not added twice
    assert dd.plan(f, "default", "duckdb:///w.duckdb?access_mode=read_only").line is None


def test_a_new_file_keeps_the_default_of_the_other_reports(tmp_path):
    f, mine = tmp_path / "datasources.yml", tmp_path / "mine.yml"
    mine.write_text("id: mine\nsql: select 1\n")
    assert dd.plan(f, "default", ORA, mine).name == "default"  # alone in the folder
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "old.yml").write_text("id: old\nsql: select * from 'a.csv'\n")
    change = dd.plan(f, "default", ORA, mine)
    dd.add(change)
    assert change.name == "oracle" and read_datasources(f)[0]["default"] == dd.MEMORY


@pytest.mark.parametrize("limit", ["MAX_ENTRIES", "MAX_READ"])
def test_a_folder_too_large_to_read_keeps_it_too(tmp_path, monkeypatch, limit):
    monkeypatch.setattr(dd, limit, 1)
    for n in "ab":
        (tmp_path / f"{n}.yml").write_text("")
    assert dd.plan(tmp_path / "datasources.yml", "default", ORA).name == "oracle"


def test_a_variable_of_another_entry_is_not_taken(tmp_path):
    f = tmp_path / "datasources.yml"
    f.write_text("default: 'oracle+oracledb://rep:${ORACLE_PASSWORD}@prod/?service_name=P'\n")
    assert saved(f, "default", ORA).variables == (("ORACLE_PASSWORD_2", "s3cr%40t"),)


@pytest.mark.parametrize("a, b, same", [
    ("mssql+pyodbc:///?odbc_connect=SERVER%3Dprod%3BPWD%3D${P}", "mssql+pyodbc:///?odbc_connect=SERVER%3Ddev%3BPWD%3Dx", False),
    ("mssql+pyodbc:///?odbc_connect=SERVER%3Dprod%3BPWD%3D${P}", "mssql+pyodbc:///?odbc_connect=SERVER%3Dprod%3BPWD%3Dx", True),
    ("mssql+pyodbc:///?odbc_connect=PWD%3D{a%3Bb}%3BSERVER%3Dp", "mssql+pyodbc:///?odbc_connect=PWD%3Dx%3BSERVER%3Dp", True),
    ("duckdb:///md:w?motherduck_token=one", "duckdb:///md:w?motherduck_token=two", False),
    ("duckdb:///md:w?motherduck_token=${NOT_SET}", "duckdb:///md:w?motherduck_token=two", True),
    ("postgresql+psycopg://a@h/d", "postgresql+psycopg://b@h/d", False),
])
def test_which_connections_are_the_same(a, b, same):
    assert dd._same(a, b) is dd._same(b, a) is same


@pytest.mark.parametrize("password", ["p@ss", "a b+c", "100%", "${x"])
def test_the_variable_s_value_from_a_jdbc_password(tmp_path, monkeypatch, password):
    from urllib.parse import quote

    from yamlboard.discover import to_url

    url = to_url(f"jdbc:postgresql://db/w?user=u&password={quote(password, safe='')}")
    change = dd.plan(tmp_path / "datasources.yml", "default", url)
    assert not dd.works(change, url)
    monkeypatch.setenv(*change.variables[0])
    assert dd.works(change, url)


@pytest.mark.parametrize("password", ["x", "a+b%c d", "{p;w}"])
def test_an_odbc_string_keeps_its_server_and_is_added_once(tmp_path, monkeypatch, password):
    from urllib.parse import quote_plus

    f = tmp_path / "datasources.yml"
    url = f"mssql+pyodbc:///?odbc_connect={quote_plus(f'SERVER=p;UID=u;PWD={password};Encrypt=yes')}"
    change = saved(f, "default", url)
    assert "SERVER%3Dp" in f.read_text() and quote_plus(password) + "%3B" not in f.read_text()
    assert dd.plan(f, "default", url) == dd.Change(f, "default")  # its variable is not set
    monkeypatch.setenv(*change.variables[0])
    assert dd.works(change, url)
    assert dd.plan(f, "default", url.replace("SERVER%3Dp", "SERVER%3Dq")).name == "mssql"


def test_a_raw_value_that_breaks_the_url_does_not_work(tmp_path, monkeypatch):
    url = "postgresql+psycopg://u:p%40ss@db/w"
    change = dd.plan(tmp_path / "datasources.yml", "default", url)
    monkeypatch.setenv("DEFAULT_PASSWORD", "p@ss")
    assert not dd.works(change, url)


@pytest.mark.parametrize("odbc", [
    "SERVER=p;PWD=pw1;KeystoreSecret=Zq9", "SERVER=p;PWD=pw1;ClientKey=file:/k.pem,password:Zq9", "SERVER=p; pwd = Zq9 ;UID=u",
    "SERVER=p;TrustStorePassword=Zq9", "SERVER=p;ClientSecret={Zq9;x}", "SERVER=p;PWD= {Zq9;a} ;UID=u;;", "PWD={a}}Zq9;b};SERVER=p",
    "SERVER=p;PWD={Zq9;b}c", "SERVER=p;Zq9", "SERVER=p;PWD=a;PWD=Zq9;",
])
def test_no_secret_of_an_odbc_string_is_written(tmp_path, monkeypatch, odbc):
    from urllib.parse import quote_plus

    f = tmp_path / "datasources.yml"
    url = f"mssql+pyodbc:///?odbc_connect={quote_plus(odbc)}"
    change = saved(f, "default", url)
    assert "Zq9" not in f.read_text() and "pw1" not in f.read_text()
    for name, value in change.variables:
        monkeypatch.setenv(name, value)
    assert dd.works(change, url) and dd.plan(f, "default", url).line is None
    if "c" not in odbc[-1:] and not odbc.endswith(";Zq9"):  # those two are not read: added again, never shown
        for name, _ in change.variables:
            monkeypatch.delenv(name)
        assert dd.plan(f, "default", url).line is None


def test_a_client_keys_password_in_the_url_is_not_written(tmp_path):
    f = tmp_path / "datasources.yml"
    saved(f, "default", "mssql+pyodbc://u:pw1@h/db?driver=X&ClientKey=file:/k.pem,password:Zq9")
    assert "Zq9" not in f.read_text() and "pw1" not in f.read_text()


@pytest.mark.parametrize("key", ["SERVER", "Servername", "Failover_Partner"])
def test_two_odbc_servers_are_two_connections(tmp_path, key):
    f, url = tmp_path / "datasources.yml", "mssql+pyodbc:///?odbc_connect={}%3D{}%3BPWD%3Dx"
    saved(f, "default", url.format(key, "prod"))
    assert saved(f, "default", url.format(key, "dev")).line is not None


def test_an_odbc_variable_in_braces_is_kept(tmp_path):
    url = "mssql+pyodbc:///?odbc_connect=SERVER%3Dp%3BPWD%3D%7B${MYPW}%7D"
    assert saved(tmp_path / "datasources.yml", "default", url).variables == ()


@pytest.mark.parametrize("folder", ["work", "a b%20c"])
@pytest.mark.parametrize("typed", ["shop.duckdb", "./shop.duckdb", "shop.db", "duckdb:///shop.duckdb", "sqlite:///shop.db"])
def test_a_file_is_found_from_any_directory(tmp_path, monkeypatch, folder, typed):
    import sqlite3

    import duckdb

    from yamlboard.discover import to_url
    from yamlboard.engine import engine_for
    work = tmp_path / folder
    work.mkdir()
    monkeypatch.chdir(work)
    with sqlite3.connect("shop.db") as c:
        c.execute("create table here (n int)")
    duckdb.connect("shop.duckdb").execute("create table here (n int)").close()
    f = work / "datasources.yml"
    url = to_url(typed)
    change = saved(f, "default", url)
    assert dd.works(change, url) and saved(f, "default", url).line is None  # a second Save adds nothing
    monkeypatch.chdir(tmp_path)
    engine = engine_for(read_datasources(f)[0]["default"])
    with engine.connect() as c:
        c.exec_driver_sql("select * from here")
    engine.dispose()


@pytest.mark.parametrize("kind", ["duckdb", "sqlite"])
def test_a_path_through_a_link_is_the_file_it_opens(tmp_path, kind):
    """``lnk/..`` is the parent of the folder the link leads to for DuckDB 1; DuckDB 2 and SQLite's plain form drop it
    as text."""
    import duckdb

    from yamlboard.engine import engine_for

    follows = kind == "duckdb" and duckdb.__version__.startswith(("0.", "1."))
    opened, other = ("real", "here") if follows else ("here", "real")

    (tmp_path / "real" / "deep").mkdir(parents=True)
    (tmp_path / "here").mkdir()
    try:
        (tmp_path / "here" / "lnk").symlink_to(tmp_path / "real" / "deep", target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot make a symbolic link")
    url = f"{kind}:///{tmp_path}/here/lnk/../a.{kind}"
    engine = engine_for(url)
    with engine.connect() as c:
        c.exec_driver_sql("create table t (n int)")
        c.commit()
    engine.dispose()
    assert (tmp_path / opened / f"a.{kind}").exists() and not (tmp_path / other / f"a.{kind}").exists()
    assert dd._same(url, f"{kind}:///{tmp_path}/{opened}/a.{kind}")
    assert not dd._same(url, f"{kind}:///{tmp_path}/{other}/a.{kind}")


@pytest.mark.parametrize("url", ["duckdb:///:memory:", "duckdb:///md:db", "duckdb:///s3://b/a.duckdb", "duckdb:///~/a.duckdb", "duckdb:///${DIR}/a.duckdb",
                                 "duckdb:////data/a.duckdb", "sqlite://", "duckdb://", "sqlite:///file:/data/a.db?mode=ro&uri=true", ORA])
def test_a_url_without_a_relative_file_is_kept(url):
    assert dd.absolute(url) == url


def test_an_api_beside_it_is_left_alone(tmp_path):
    f = tmp_path / "datasources.yml"
    old = "default: {api: 'https://h.example.com/${ORACLE_PASSWORD}'}\n"
    f.write_text(old)
    change = saved(f, "default", ORA)
    assert (change.name, change.variables[0][0]) == ("oracle", "ORACLE_PASSWORD_2")
    assert f.read_text().startswith(old) and list(read_datasources(f)[0]) == ["default", "oracle"]


@pytest.mark.parametrize("url, secret", [
    ("postgresql+psycopg://u:p/w:x@h/db", "p/w:x"),
    ("duckdb:///md:db?motherduck_token=abc123", "abc123"),
    ("snowflake://u@acc/db?private_key_passphrase=abc123", "abc123"),
    ("mssql+pyodbc:///?odbc_connect=DRIVER%3Dx%3BPWD%3Dabc123", "abc123"),
    ("postgresql+psycopg://u@h/db?password=abc123", "abc123"),
    ("clickhousedb://u@h/db?https_proxy=http://a:abc123@p:80", "abc123"),
    ("clickhousedb://u@h/db?https_proxy=http%3A%2F%2Fme%40corp.com%3Aabc123%40p%3A80", "abc123"),
    ("postgresql+psycopg://u:abc123${X}@h/db", "abc123"),
    ("postgresql+psycopg://u@h/db?password=abc123&password=abc123", "abc123"),
    ("duckdb:///x.db?encryption_key=abc123", "abc123"),
    ("mssql+pyodbc:///?odbc_connect=SERVER%3Dx%3BAccessToken%3Dabc123", "abc123"),
])
def test_no_secret_is_written(tmp_path, url, secret):
    f = tmp_path / "datasources.yml"
    assert saved(f, "my db", url).variables
    assert secret not in f.read_text() and "${MY_DB_" in f.read_text()


def test_a_variable_is_kept_as_written(tmp_path):
    f = tmp_path / "datasources.yml"
    url = "postgresql+psycopg://rep:${PGPASSWORD}@db/w?sslmode=require"
    assert saved(f, "default", url).variables == ()
    assert yaml.safe_load(f.read_text()) == {"default": url}


@pytest.mark.parametrize("text", ["{a: 'duckdb:///x'}\n", "a: 'duckdb:///x'\n...\n", "- a\n", "a: [\n"])
def test_a_file_that_takes_no_line_is_left_alone(tmp_path, text):
    f = tmp_path / "datasources.yml"
    f.write_text(text)
    with pytest.raises(ValueError):
        saved(f, "ora", ORA)
    assert f.read_text() == text


@pytest.mark.parametrize("name", ["on", "a b", "1", "x: y", 'q"', "é"])
def test_any_name_is_read_back(tmp_path, name):
    f = tmp_path / "datasources.yml"
    saved(f, name, ORA)
    assert name in read_datasources(f)[0]
    assert yaml.safe_load(dd.renamed("id: r  # keep\nsql: |\n  select 1\n", name))["datasource"] == name


def test_which_file(tmp_path):
    (tmp_path / "a" / "sub").mkdir(parents=True)
    (tmp_path / "b").mkdir()
    a, b = tmp_path / "a" / "datasources.yml", tmp_path / "b" / "datasources.yml"
    a.write_text("")
    assert dd.file_for(tmp_path / "a" / "sub" / "r.yml", None) == a
    assert dd.file_for(tmp_path / "b" / "r.yml", None) == b
    assert dd.file_for(tmp_path / "b" / "r.yml", str(a)) == a  # --datasources


@pytest.mark.parametrize("option", [True, False])
def test_the_command_tells_a_given_file_from_a_found_one(tmp_path, monkeypatch, option):
    from yamlboard import cli

    f, report, seen = tmp_path / "datasources.yml", tmp_path / "r.yml", {}
    f.write_text("")
    report.write_text(REPORT)
    monkeypatch.setattr(cli, "_streamlit", lambda app, env, *a: seen.update(env) or 0)
    cli.main(["dev", "--yaml", str(report), *(["--datasources", str(f)] if option else [])])
    assert seen["YAMLBOARD_DEV_DATASOURCES"] == str(f)
    assert ("YAMLBOARD_DEV_DATASOURCES_GIVEN" in seen) is option


REPORT = """id: r
title: R
sql: select region from orders
fields:
  - {name: region, groupable: true}
"""


def save(dev, target):  # noqa: F811
    dev.text_input(key="yaml_path").set_value(str(target)).run()
    button(dev, "Save").click().run()
    assert not dev.exception
    return [m.value for m in (*dev.success, *dev.info, *dev.warning)]


@pytest.fixture
def opened(dev, monkeypatch, tmp_path):  # noqa: F811
    source = tmp_path / "draft.txt"
    source.write_text(REPORT)
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(source))
    monkeypatch.delenv("YAMLBOARD_DEV_DATASOURCES", raising=False)
    dev.run()
    dev.switch_page("dev_pages/report.py").run()
    return dev


def test_save_creates_then_adds_nothing(opened, tmp_path, warehouse_url):
    target = tmp_path / "r.yml"
    assert any("added to" in m for m in save(opened, target))
    f = tmp_path / "datasources.yml"
    assert read_datasources(f)[0] == {"default": warehouse_url} and target.read_text() == REPORT
    before = f.read_text()
    assert not any("added to" in m for m in save(opened, target))
    assert f.read_text() == before


def test_a_new_report_reads_the_line_added_an_old_one_keeps_its_own(opened, tmp_path):
    f = tmp_path / "datasources.yml"
    f.write_text("default: 'postgresql+psycopg://prod/w'\n")
    old, new = tmp_path / "old.yml", tmp_path / "new.yml"
    old.write_text(REPORT)
    assert any("still reads the datasource `default`" in m for m in save(opened, old))
    assert old.read_text() == REPORT and list(read_datasources(f)[0]) == ["default", "duckdb"]
    save(opened, new)
    assert yaml.safe_load(new.read_text())["datasource"] == "duckdb"
    assert list(read_datasources(f)[0]) == ["default", "duckdb"]


def test_a_broken_datasources_file_does_not_stop_the_save(opened, tmp_path):
    (tmp_path / "datasources.yml").write_text("a: 'x://u:s3cret@h\n")
    messages = save(opened, tmp_path / "r.yml")
    assert any("was not added" in m for m in messages) and not any("s3cret" in m for m in messages)
    assert (tmp_path / "r.yml").read_text() == REPORT


def test_a_report_is_not_renamed_when_the_line_is_not_added(opened, tmp_path):
    (tmp_path / "datasources.yml").write_text("{default: 'postgresql+psycopg://prod/w'}\n")
    assert any("was not added" in m for m in save(opened, tmp_path / "r.yml"))
    assert (tmp_path / "r.yml").read_text() == REPORT


def test_nothing_opened_adds_nothing(opened, tmp_path):
    opened.session_state.url = dd.MEMORY
    save(opened, tmp_path / "r.yml")
    assert not (tmp_path / "datasources.yml").exists()


@pytest.mark.parametrize("url", ["postgresql+psycopg://u:S3cr@tail@h/db", "postgresql+psycopg://DOM/u:S3cr@h/db"])
def test_a_password_that_may_be_misread_is_not_written(url):
    with pytest.raises(ValueError, match="%40") as refused:
        dd.without_secrets(url, "default")
    assert "S3cr" not in str(refused.value) and "tail" not in str(refused.value)
