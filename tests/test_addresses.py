"""An address typed wrong never shows its password, and never starts a board: every form of it, on every command."""

import json
import logging

import pytest

from yamlboard import cli, places
from yamlboard.cli import main

PW = "hunter2"
FORMS = [f"postgres://u:{PW}@h.invalid/db", f"POSTGRESQL://u:{PW}@h.invalid/db", f"az://u:{PW}@acc/c/b", f"snowflake://u:{PW}@acc/db",
         f"https://h.invalid/x?sig={PW}", f"s3://KEY:{PW}@bucket/x", f"s3://:{PW}@bucket/x", f"s3://KEY:{PW}/x", f"s3://b/x?secret={PW}",
         f"s3://b/x#{PW}", f"azure://u:{PW}@acc/c", f"azure://u:{PW}@acc/c/b", f"gs://u:{PW}@b/x", f"gs://[u:{PW}@b/x",
         f"postgresql+nodriver://u:{PW}@h.invalid/db", f"postgresql+psycopg://u:{PW}", f"postgresql+psycopg://u:a/{PW}@h.invalid/db",
         f"postgresql+psycopg://u:a?{PW}@h.invalid/db", f"postgresql+psycopg://u:a#{PW}@h.invalid/db", f"postgresql+psycopg://u:a@{PW}@h.invalid/db",
         f"postgresql+psycopg://u:a {PW}@h.invalid/db", f"postgresql+psycopg://h.invalid/db?password={PW}", f"postgresql+psycopg://h.invalid/db?{PW}=1",
         f"mysql://u:{PW}@h.invalid/db?nothing={PW}", f"oracle://u:{PW}@h.invalid/?x={PW}", f"mssql+pyodbc:///?odbc_connect=PWD={PW}",
         f"x{PW}://u@h", f"u:{PW}@://h", f"postgresql:/u:{PW}@h/db", f"u:{PW}@h/db"]
COMMANDS = {
    "run": ["run", "{}"], "run --edit": ["run", "{}", "--edit"], "validate": ["validate", "{}"], "check": ["check", "{}"], "test": ["test", "{}"],
    "validate github": ["validate", "{}", "--format", "github"], "alert": ["alert", "{}"], "send": ["send", "{}"], "theme": ["theme", "{}"],
    "store": ["store", "status", "--store", "{}"], "run store": ["run", ".", "--store", "{}"], "sql": ["sql", "{}"], "export": ["export", "sales", "--reports", "{}", "-o", "x.csv"],
    "export report": ["export", "{}", "--reports", ".", "-o", "x.csv"],
    "deploy from": ["deploy", "{}", "s3://b/x"], "deploy to": ["deploy", ".", "{}"], "deploy to github": ["deploy", ".", "{}", "--format", "github"],
    "compare": ["compare", "{}", "old.csv", "--reports", "."], "compare old": ["compare", "sales", "{}", "--reports", "."],
    "compare reports": ["compare", "sales", "old.csv", "--reports", "{}"], "changes": ["changes", "{}", "--from", "main"],
    "mcp": ["mcp", "{}"], "validate json": ["validate", "{}", "--format", "json"], "check json": ["check", "{}", "--format", "json"],
    "propose": ["run", ".", "--propose", "{}"],
    "more": ["deploy", ".", "s3://b/x", "{}"], "option": ["validate", ".", "--to={}"], "no command": ["{}"],
    "datasources": ["validate", ".", "--datasources", "{}"], "run datasources": ["run", ".", "--datasources", "{}"],
}


@pytest.fixture
def started(monkeypatch, tmp_path):
    """What would have been started."""
    found = []
    monkeypatch.setattr(cli, "_streamlit", lambda *a, **k: found.append(a) or 0)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(places, "CONNECT", 1)
    return found


@pytest.mark.parametrize("command", COMMANDS)
def test_no_command_shows_the_password_of_an_address(command, started, capsys, caplog):
    shown = []
    with caplog.at_level(logging.DEBUG):
        for form in FORMS:
            try:
                code = main([a.replace("{}", form) for a in COMMANDS[command]])
            except SystemExit as e:
                code = e.code
            said = capsys.readouterr()
            text = f"{said.out}{said.err}{caplog.text}{code}"
            caplog.clear()
            # what is before the :// is shown: no address has a password there
            if PW in text.replace(f"x{PW}", ""):
                shown.append((form, text))
            assert code or command == "run store", form
    assert not shown and (not started or command == "run store")  # a board runs without its storage


@pytest.mark.parametrize("command", [["deploy", ".", "{}"], ["export", "sales", "--format", "csv", "-o", "x.csv", "--reports", "{}"], ["alert", "{}"],
                                     ["store", "status", "--store", "{}"]])
def test_a_password_cut_in_two_by_the_shell(command, capsys):
    typed = [part for a in command for part in a.replace("{}", f"postgresql://u:a {PW}@h/db").split(" ")]
    with pytest.raises(SystemExit) as stopped:
        main(typed)
    said = "".join(capsys.readouterr())
    assert stopped.value.code == 2 and "unrecognized arguments: quote an address" in said and PW not in said


def test_the_answer_in_json_says_it_in_json(capsys):
    assert main(["validate", f"postgres://u:{PW}@h/db", "--format", "json"]) == 2
    said = capsys.readouterr()
    assert "postgres://***@h/db" in json.loads(said.out)["problems"][0]["message"] and said.err == ""


@pytest.mark.parametrize("form", [f for f in FORMS if not places.is_address(f)])
def test_a_board_does_not_start_on_an_address_it_does_not_know(form, started, capsys):
    assert main(["run", form]) == 2 and started == []
    assert "the address of a deployed copy: s3://BUCKET/NAME" in capsys.readouterr().err


@pytest.mark.parametrize(("typed", "shown"), [
    ("reports", "reports"), ("C:\\reports", "C:\\reports"), ("s3://b/a/x.zip", "s3://b/a/x.zip"), ("azure://acc/c/b", "azure://acc/c/b"),
    ("postgresql+psycopg://yb:${PW}@db:5432/yb?sslmode=require", "postgresql+psycopg://***@db:5432/yb"),
    ("mssql+pyodbc:///?odbc_connect=x", "mssql+pyodbc:///"), ("postgresql://yb:12345", "postgresql://***"),
])
def test_what_is_shown_of_an_address(typed, shown):
    assert places.shown(typed) == shown


@pytest.mark.parametrize(("given", "driver"), [("postgres", "postgresql+psycopg"), ("postgresql", "postgresql+psycopg"), ("mysql", "mysql+pymysql"),
                                               ("mariadb", "mariadb+pymysql"), ("oracle", "oracle+oracledb"), ("postgresql+asyncpg", "postgresql+asyncpg")])
def test_an_address_as_a_host_hands_it_out(given, driver, monkeypatch):
    """Without a driver: the one yamlboard installs."""
    asked = []
    monkeypatch.setattr(places, "Table", asked.append)
    assert places.is_address(f"{given}://u:p@h/db")
    places.open_place(f"{given}://u:p@h/db")
    assert asked == [f"{driver}://u:p@h/db"]


def test_the_browsers_key_holds_nothing_of_the_password(monkeypatch):
    from yamlboard import deployed

    names = set()
    for password in ("a", "b"):
        monkeypatch.setenv(deployed.ADDRESS_VAR, f"postgresql+psycopg://u:{password}@h/db")
        names.add(deployed.name())
    assert len(names) == 1
