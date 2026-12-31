"""A datasource from its fields (connections.py), its test (engine.check_connection) and the screen (datasource_form.py)."""

import re
import socket
import time
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy import make_url

from tests.test_report_editor import app, folder, keys  # noqa: F401 — the fixtures
from yamlboard import connections, datasource_form, dev_datasources, editing, engine, refs
from yamlboard.connections import BY_NAME, FILE, KINDS, NONE, VARIABLE, Wrong
from yamlboard.names import DRIVERS

ODD = {"host": "db.example.com", "port": "1234", "database": "ware house", "user": "rep@corp/x", "service_name": "S&P",
       "http_path": "/sql/1.0/w", "warehouse": "W 1", "role": "R+D", "schema": "PUBLIC", "catalog": "c&d", "driver": "ODBC Driver 18 for SQL Server",
       "credentials_path": "/secrets/a b.json", "sslmode": "require", "secure": "true", "path": "/data/a file.x"}
SERVERS = [k for k in KINDS if k.fields[0].key != "path"]


def filled(kind, **more):
    return {f.key: ODD[f.key] for f in kind.fields} | more


@pytest.mark.parametrize("kind", SERVERS, ids=lambda k: k.name)
def test_each_field_comes_back_as_it_was_typed(kind, monkeypatch):
    monkeypatch.setenv("W_PASSWORD", "s3cr%40t")
    url = connections.url_of(kind, filled(kind), "${W_PASSWORD}")
    assert ("${W_PASSWORD}" in url) == bool(kind.secret) and "s3cr" not in url
    read = make_url(engine.expand_env(url))
    keys_ = {f.key for f in kind.fields}
    assert read.host == "db.example.com" and read.password == ("s3cr@t" if kind.secret else None)
    assert read.port == (1234 if "port" in keys_ else None)
    if "user" in keys_:
        assert read.username == "rep@corp/x"
    for option in keys_ & set(read.query):
        assert read.query[option] == ODD[option]
    assert not engine._misread_password(refs.mask(url)[0])
    assert dev_datasources.without_secrets(url, "w") == (url, ())


@pytest.mark.parametrize("kind", [k for k in SERVERS if k.name != "BigQuery"], ids=lambda k: k.name)  # it asks Google who runs it
def test_the_driver_reads_the_address(kind):
    """Its SQLAlchemy dialect is found and takes the URL. Nothing connects."""
    if connections.missing_driver(kind):
        pytest.skip(f"no driver for {kind.name}")
    url = make_url(connections.url_of(kind, filled(kind, credentials_path="")))
    found = url.get_dialect()
    try:
        dialect = found(dbapi=found.import_dbapi())
    except ImportError as e:  # pyodbc, without the system's ODBC
        pytest.skip(str(e))
    dialect.create_connect_args(url)
    assert connections.kind_of(url.render_as_string()) == kind.name


@pytest.mark.parametrize("name", ["DuckDB", "SQLite", "Excel"])
def test_a_file_is_opened_read_only_by_its_whole_path(name, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    url = connections.url_of(BY_NAME[name], {"path": "data.x"})
    assert str(tmp_path) in url and (name == "Excel" or "read_only" in url or "mode=ro" in url)
    with pytest.raises(Wrong):
        connections.url_of(BY_NAME["DuckDB"], {"path": "postgresql://u:hunter2@h/d"})


@pytest.mark.parametrize(("field", "typed"), [
    ("host", "postgresql://u:hunter2@db/x"), ("host", "u:hunter2@db"), ("host", "db/hunter2"), ("host", "db:5432"),
    ("host", "db[hunter2]"), ("host", "[hunter2]"), ("host", "[::1"), ("host", "::1]"), ("host", "[::1]hunter2"), ("host", "[::1%hunter2]"),
    ("user", "rep:hunter2"), ("database", "x?password=hunter2"), ("database", "u:hunter2@db"), ("port", "hunter2"), ("port", "${hunter2}"), ("host", ""),
    ("user", "a\nhunter2")])
def test_a_password_in_another_field_is_refused_and_not_quoted(field, typed):
    pg = BY_NAME["PostgreSQL"]
    with pytest.raises(Wrong) as e:
        connections.url_of(pg, filled(pg, **{field: typed}), "${PW}")
    assert "hunter2" not in str(e.value)


def test_an_ipv6_address():
    pg = BY_NAME["PostgreSQL"]
    url = connections.url_of(pg, filled(pg, host="[2001:db8::1]"), "${PW}")
    assert "@[2001:db8::1]:1234/" in url and make_url(url).host == "2001:db8::1"


def test_a_variable_is_kept_in_any_field():
    pg = BY_NAME["PostgreSQL"]
    url = connections.url_of(pg, filled(pg, host="${PGHOST}", database="${PGDB}"), "${file:/run/secrets/pg}")
    assert url == "postgresql+psycopg://rep%40corp%2Fx:${file:/run/secrets/pg}@${PGHOST}:1234/${PGDB}?sslmode=require"


def test_where_the_password_is():
    assert connections.reference(VARIABLE, "PW_1") == "${PW_1}" and connections.reference(NONE, "x") == ""
    for where, what in ((VARIABLE, "hunter2"), (VARIABLE, "1PW"), (VARIABLE, "P-W"), (FILE, "hunter2"), (FILE, "/a}b"), (FILE, "")):
        with pytest.raises(Wrong) as e:
            connections.reference(where, what)
        assert not what or what not in str(e.value)
    assert connections.variable_for("sales 2", BY_NAME["Oracle"]) == "SALES_2_PASSWORD"
    assert connections.variable_for("2", BY_NAME["Databricks"]) == "DB_2_TOKEN"


def test_every_database_is_offered_and_its_missing_driver_named(monkeypatch):
    from yamlboard.dialects import DIALECTS
    assert {re.split(r"\+", k.scheme)[0] for k in KINDS} | {"mysql"} == {*DIALECTS, "mysql", "excel"} - {"ansi"}
    monkeypatch.setattr(connections, "find_spec", lambda module: None)
    assert connections.missing_driver(BY_NAME["PostgreSQL"]) == "pip install 'yamlboard[postgres]'"
    assert connections.missing_driver(BY_NAME["DuckDB"]) is None


# --- the test of a connection ----------------------------------------------------------------------------------------

def test_a_connection_that_answers(tmp_path):
    before = engine._engine.cache_info().currsize
    assert engine.check_connection("duckdb:///:memory:") is None
    assert "nowhere" in engine.check_connection(f"duckdb:///{tmp_path}/nowhere.duckdb?access_mode=read_only")
    assert engine._engine.cache_info().currsize == before  # nothing of it is kept


def test_a_server_that_never_answers_does_not_hold_the_page(monkeypatch):
    pytest.importorskip("psycopg")
    monkeypatch.setenv("PW", "hunter2")
    with socket.create_server(("127.0.0.1", 0)) as silent:
        start = time.monotonic()
        why = engine.check_connection(f"postgresql+psycopg://u:${{PW}}@127.0.0.1:{silent.getsockname()[1]}/d", 0.5)
        assert why.startswith("No answer in 0.5 s") and time.monotonic() - start < 5


@pytest.mark.parametrize("password", ["hunter2", "hun@ter/2", "hun:ter2"])
def test_no_error_quotes_the_password(password, monkeypatch):
    pytest.importorskip("psycopg")
    monkeypatch.setenv("PW", password)
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    why = engine.check_connection(f"postgresql+psycopg://u:${{PW}}@127.0.0.1:{port}/d")
    assert why and not any(part in why for part in (password, "hunter2", "ter/2", "ter2"))


@pytest.mark.db("postgres")
def test_a_real_server_answers_or_says_why(monkeypatch):
    import os
    url = make_url(os.environ["YAMLBOARD_TEST_PG_URL"])
    assert engine.check_connection(url.render_as_string(hide_password=False)) is None
    monkeypatch.setenv("PW", "wr%40ng%2Fhunter2")
    why = engine.check_connection(url.set(password="PW_HERE").render_as_string(hide_password=False).replace("PW_HERE", "${PW}"))
    assert why and "hunter2" not in why and "wr@ng" not in why


# --- the screen ------------------------------------------------------------------------------------------------------

def fill(at, kind, **fields):
    at.button(key="yb:datasources_open").click().run()
    at.selectbox(key="yb:ds:kind").set_value(kind).run()
    for key, value in fields.items():
        at.text_input(key=f"yb:ds:{key}" if key in ("name", "variable", "file") else f"yb:ds:{kind}:{key}").input(value)
    return at.run()


def said(at):
    assert not at.exception, at.exception
    return " ".join(e.value for e in [*at.error, *at.info, *at.success, *at.warning, *at.caption])


def test_a_datasource_is_added(app, folder, monkeypatch):  # noqa: F811
    file = folder / "datasources.yml"
    before = file.read_text(encoding="utf-8")
    fill(app, "PostgreSQL", name="shop", host="db", database="shop", user="rep")
    assert app.text_input(key="yb:ds:variable").value == "SHOP_PASSWORD" and "Not set" in said(app)
    assert "export SHOP_PASSWORD='password'" in [c.value for c in app.code]
    monkeypatch.setenv("SHOP_PASSWORD", "hunter2")
    fill(app, "PostgreSQL", name="shop", host="db", database="shop", user="rep")
    assert "Set. Its value is not shown." in said(app)
    app.button(key="yb:ds:save").click().run()
    assert not app.error and "Datasource shop added" in app.toast[0].value and "yb:ds:save" not in keys(app)
    assert not any("hunter2" in str(w.value) for kind in ("text_input", "markdown", "caption", "code") for w in app.get(kind))
    after = file.read_text(encoding="utf-8")
    assert after.startswith(before)
    assert after.removeprefix(before).strip() == 'shop: "postgresql+psycopg://rep:${SHOP_PASSWORD}@db:5432/shop"'


def test_a_name_in_use_and_a_connection_that_is_there(app, folder):  # noqa: F811
    file = folder / "datasources.yml"
    file.write_text("shop: 'postgresql+psycopg://rep:${PW}@db:5432/shop'\n", encoding="utf-8")
    before = file.read_bytes()
    fill(app, "PostgreSQL", name="shop", host="other", database="shop", user="rep")
    app.button(key="yb:ds:save").click().run()
    assert "shop is already another datasource" in said(app) and file.read_bytes() == before
    fill(app, "PostgreSQL", name="again", host="db", database="shop", user="rep")
    app.button(key="yb:ds:save").click().run()
    assert "already there: shop" in said(app) and file.read_bytes() == before


def test_a_datasource_is_tested(app, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(datasource_form, "check_connection", lambda url: asked.append(url) or "refused")
    monkeypatch.setattr(datasource_form.connections, "missing_driver", lambda kind: None)  # the drivers are extras
    fill(app, "PostgreSQL", name="shop", host="db", database="shop", user="rep")
    app.button(key="yb:ds:test").click().run()
    assert not asked and "not set yet" in said(app)
    fill(app, "Oracle", name="erp", host="db", service_name="ERP", user="rep")
    app.radio(key="yb:ds:where").set_value(NONE).run()
    app.button(key="yb:ds:test").click().run()
    assert asked == ["oracle+oracledb://rep@db:1521?service_name=ERP"] and "No connection: refused" in said(app)


def test_nobody_tests_or_saves_once_the_board_edits_no_file(app, folder, monkeypatch):  # noqa: F811
    """The rights are read again at each step, not only where the button is drawn."""
    asked = []
    monkeypatch.setattr(datasource_form, "check_connection", asked.append)
    before = (folder / "datasources.yml").read_bytes()
    target = datasource_form._board()
    assert target.allowed()
    (folder / "access.yml").write_text("providers: [google]\n")
    assert not target.allowed()
    stopped = []
    monkeypatch.setattr(datasource_form.st, "rerun", lambda **_: stopped.append(1) or (_ for _ in ()).throw(RuntimeError))
    for step in (lambda: datasource_form._content(target), lambda: datasource_form._test(target, "duckdb:///:memory:")):
        with pytest.raises(RuntimeError):
            step()
    assert len(stopped) == 2 and not asked and (folder / "datasources.yml").read_bytes() == before
    with pytest.raises(editing.EditError):
        target.add(dev_datasources.Change(target.path, "x", 'x: "duckdb:///:memory:"\n'))


def test_who_may_propose_tests_no_connection(folder, monkeypatch):  # noqa: F811
    """A board that readers reach: what answers on its network is not theirs to know, editor or admin."""
    from yamlboard import propose_dialog
    from yamlboard.names import PROPOSE_VAR

    monkeypatch.delenv("YAMLBOARD_EDIT")
    monkeypatch.setenv(PROPOSE_VAR, "{}")
    monkeypatch.delenv("YAMLBOARD_RULED", raising=False)
    asked = []
    monkeypatch.setattr(datasource_form, "check_connection", asked.append)
    monkeypatch.setattr(datasource_form.st, "rerun", lambda **_: (_ for _ in ()).throw(RuntimeError))
    assert propose_dialog.enabled()
    target = datasource_form._board()
    assert not target.allowed()
    with pytest.raises(RuntimeError):
        datasource_form._test(target, "postgresql://10.0.0.1/x")
    assert not asked


def test_no_button_without_edit(app, monkeypatch):  # noqa: F811
    assert "yb:datasources_open" in keys(app)
    monkeypatch.delenv("YAMLBOARD_EDIT")
    app.session_state[datasource_form.OPEN] = True
    app.run()
    assert not {"yb:datasources_open", "yb:ds:save"} & keys(app)


def test_a_file_that_is_no_yaml_is_not_quoted(app, folder):  # noqa: F811
    (folder / "datasources.yml").write_text("a: 'x'\nshop: postgresql://u:hunter2@h/d: [\n", encoding="utf-8")
    app.button(key="yb:datasources_open").click().run()
    shown = [e.value for e in app.error if "Correct it first" in e.value]
    assert len(shown) == 1 and "it is not valid YAML: " in shown[0] and "line 2" in shown[0] and "hunter2" not in shown[0]
    assert "yb:ds:save" not in keys(app)


def test_a_file_outside_the_reports_folder_is_shown_the_line(app, folder, tmp_path, monkeypatch):  # noqa: F811
    other = tmp_path / "elsewhere.yml"
    other.write_text("a: 'duckdb:///:memory:'\n")
    monkeypatch.setenv("YAMLBOARD_DATASOURCES", str(other))
    fill(app, "PostgreSQL", name="shop", host="db", database="shop", user="rep")
    app.button(key="yb:ds:save").click().run()
    assert 'shop: "postgresql+psycopg://rep:${SHOP_PASSWORD}@db:5432/shop"' in [c.value for c in app.code]
    assert other.read_text() == "a: 'duckdb:///:memory:'\n"


def test_the_dev_app_adds_it_too(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from tests.test_dev import DEV

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("YAMLBOARD_DEV_URL", "duckdb:///:memory:")
    for var in ("YAMLBOARD_DEV_FILE", "YAMLBOARD_DEV_YAML", "YAMLBOARD_DEV_DATASOURCES"):
        monkeypatch.delenv(var, raising=False)
    import duckdb
    duckdb.connect(str(tmp_path / "w.duckdb")).close()
    at = AppTest.from_file(str(DEV), default_timeout=60).run()
    next(b for b in at.button if b.label == "Fill in the fields").click().run()
    at.selectbox(key="yb:ds:kind").set_value("DuckDB").run()
    at.text_input(key="yb:ds:name").input("w")
    at.text_input(key="yb:ds:DuckDB:path").input("w.duckdb")
    at.button(key="yb:ds:save").click().run()
    assert not at.exception and not at.error
    url = f"duckdb:///{tmp_path}/w.duckdb?access_mode=read_only"
    assert yaml.safe_load((tmp_path / "datasources.yml").read_text()) == {"w": url} and at.session_state.url == url


def test_the_drivers_are_those_the_hint_of_a_typed_address_names():
    """Two lists, one for the form and one light enough for the command line (``names.DRIVERS``)."""
    form = {k.scheme.partition("+")[0]: (k.extra, k.modules) for k in connections.KINDS if k.extra}
    assert {b: extra for b, (extra, _) in form.items()} == {b: extra for b, (_, extra, _, _) in DRIVERS.items()}
    assert all(DRIVERS[b][3] in modules for b, (_, modules) in form.items())


def test_a_driver_that_is_not_there_is_said_with_what_can_be_done(app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(connections, "missing_driver", lambda kind: f"pip install 'yamlboard[{kind.extra}]'")
    fill(app, "PostgreSQL", name="shop")
    assert "pip install 'yamlboard[postgres]'" in app.warning[-1].value
    with monkeypatch.context() as m:  # the standalone executable has no pip
        m.setattr(datasource_form, "sys", SimpleNamespace(frozen=True))
        fill(app, "PostgreSQL", name="shop")
    assert "pip install" not in app.warning[-1].value and "yamlboard's Python package, with its extra `postgres`" in app.warning[-1].value
