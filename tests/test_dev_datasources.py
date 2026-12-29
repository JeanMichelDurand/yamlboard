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


def test_the_default_of_a_folder_without_a_file_stays(tmp_path):
    f = tmp_path / "datasources.yml"
    saved(f, "ora", ORA)
    assert read_datasources(f)[0]["default"] == dd.MEMORY


@pytest.mark.parametrize("url, secret", [
    ("postgresql+psycopg://u:p/w:x@h/db", "p/w:x"),
    ("duckdb:///md:db?motherduck_token=abc123", "abc123"),
    ("snowflake://u@acc/db?private_key_passphrase=abc123", "abc123"),
    ("mssql+pyodbc:///?odbc_connect=DRIVER%3Dx%3BPWD%3Dabc123", "abc123"),
    ("postgresql+psycopg://u@h/db?password=abc123", "abc123"),
    ("postgresql+psycopg://u:abc123${X}@h/db", "abc123"),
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
    opened = str(tmp_path / "a" / "r.yml")
    assert dd.file_for(tmp_path / "a" / "sub" / "r.yml", None, None) == a
    assert dd.file_for(tmp_path / "b" / "r.yml", str(a), opened) == b  # found for the opened report, not asked for
    assert dd.file_for(tmp_path / "b" / "r.yml", str(a), None) == a  # --datasources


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
    (tmp_path / "datasources.yml").write_text("a: [\n")
    assert any("was not added" in m for m in save(opened, tmp_path / "r.yml"))
    assert (tmp_path / "r.yml").read_text() == REPORT and (tmp_path / "datasources.yml").read_text() == "a: [\n"


def test_nothing_opened_adds_nothing(opened, tmp_path):
    opened.session_state.url = dd.MEMORY
    save(opened, tmp_path / "r.yml")
    assert not (tmp_path / "datasources.yml").exists()
