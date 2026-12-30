"""``--store`` and ``yamlboard store``: what needs no server (docs/how-to/storage.md). The rest: test_store_pg.py."""

import socket

import pytest

from yamlboard import cli
from yamlboard.cli import main

pytest.importorskip("psycopg")

from yamlboard import store_pg
from yamlboard.store_pg import PostgresStore, StoreSetup, Unavailable


@pytest.fixture
def ran(monkeypatch):
    """The environment ``yamlboard run`` gives the board; empty while nothing started."""
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(env) or 0)
    monkeypatch.delenv("YAMLBOARD_STORE", raising=False)
    monkeypatch.delenv("YAMLBOARD_STORE_KEEP", raising=False)
    return seen


@pytest.fixture
def closed_port():
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


@pytest.mark.parametrize("url, says", [
    ("duckdb:///file.duckdb", "PostgreSQL database"),
    ("postgresql+psycopg2://a:s3cr3t@db/x", "PostgreSQL database"),
    ("a:s3cr3t@db", "not a database address"),
    ("postgresql://a:s3cr3t@db:port/x", "not a database address"),
    ("postgresql://a:s3@cr3t@db/x", "%40"),
    ("postgresql://a/b:s3cr3t@db/x", "%2F"),
    ("postgresql://a:${NOT_SET}@db/x", "NOT_SET is not set"),
])
def test_a_mistake_in_the_address_stops_the_start(url, says, ran, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("NOT_SET", raising=False)
    with pytest.raises(StoreSetup, match=says):
        PostgresStore(url)
    assert main(["run", str(tmp_path), "--log-dir", str(tmp_path), "--store", url]) == 2 and not ran
    monkeypatch.setenv("YAMLBOARD_STORE", url)
    assert main(["store", "status"]) == 2
    err = capsys.readouterr().err
    assert says in err and "cr3t" not in err


def test_the_driver_is_an_extra(ran, tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(__import__("sys").modules, "psycopg", None)
    assert main(["run", str(tmp_path), "--log-dir", str(tmp_path), "--store", "postgresql://db/x"]) == 2 and not ran
    assert 'pip install "yamlboard[postgres]"' in capsys.readouterr().err


def test_no_folder_no_store(ran, tmp_path, monkeypatch, capsys):
    assert main(["run", "--log-dir", str(tmp_path), "--store", "postgresql://db/x"]) == 2
    monkeypatch.setenv("YAMLBOARD_STORE", "postgresql://db/x")
    assert main(["run", "--log-dir", str(tmp_path)]) == 2 and not ran
    assert capsys.readouterr().err.count("needs a folder") == 2


def test_the_retention_is_checked(ran, tmp_path, monkeypatch, capsys):
    run = ["run", str(tmp_path), "--log-dir", str(tmp_path)]
    assert main([*run, "--store-keep", "30"]) == 2 and "goes with --store" in capsys.readouterr().err
    for days in ("0", "x"):
        with pytest.raises(SystemExit):
            main([*run, "--store", "postgresql://db/x", "--store-keep", days])
    monkeypatch.setenv("YAMLBOARD_STORE_KEEP", "soon")
    assert main([*run, "--store", "postgresql://db/x"]) == 2 and not ran
    assert "YAMLBOARD_STORE_KEEP: 'soon'" in capsys.readouterr().err
    assert main(run) == 0 and "YAMLBOARD_STORE_KEEP" not in ran  # no store: nothing to keep


def test_without_sign_in_the_store_is_not_opened(ran, tmp_path, closed_port, monkeypatch, capsys):
    monkeypatch.setattr(PostgresStore, "prepare", lambda self: pytest.fail("connected"))
    assert main(["run", str(tmp_path), "--log-dir", str(tmp_path), "--store", f"postgresql://u:pw@127.0.0.1:{closed_port}/x"]) == 0
    assert ran and "needs sign-in" in capsys.readouterr().err


def test_the_board_starts_when_the_server_is_down(ran, tmp_path, closed_port, capsys):
    (tmp_path / "access.yml").write_text("providers:\n  - name: idp\n")
    url = f"postgresql://u:s3cr3t@127.0.0.1:{closed_port}/x"
    assert main(["run", str(tmp_path), "--log-dir", str(tmp_path), "--store", url]) == 0
    err = capsys.readouterr().err
    assert ran["YAMLBOARD_STORE"] == url and "starts without its storage" in err and "s3cr3t" not in err
    assert main(["store", "status", "--store", url]) == 1
    assert main(["store", "status"]) == 2


def test_the_board_starts_whatever_goes_wrong_with_the_storage(ran, tmp_path, monkeypatch, capsys):
    def broken(self):
        raise RuntimeError("s3cr3t")

    (tmp_path / "access.yml").write_text("providers:\n  - name: idp\n")
    monkeypatch.setattr(PostgresStore, "prepare", broken)
    assert main(["run", str(tmp_path), "--log-dir", str(tmp_path), "--store", "postgresql://db/x"]) == 0 and ran
    err = capsys.readouterr().err
    assert "starts without its storage: RuntimeError" in err and "s3cr3t" not in err


def test_a_failure_is_not_tried_again_at_once(closed_port, monkeypatch):
    s = PostgresStore(f"postgresql://127.0.0.1:{closed_port}/x")
    with pytest.raises(Unavailable) as first:
        s.prepare()
    monkeypatch.setattr(s, "_transaction", lambda *a: pytest.fail("tried again"))
    with pytest.raises(Unavailable) as second:
        s.prepare()
    assert second.value.why == first.value.why != ""


def test_the_address_is_shown_without_its_secrets():
    shown = PostgresStore("postgresql://u:s3cr3t@db/x?password=s3cr3t&sslmode=require").shown
    assert shown == "postgresql://u:***@db/x"


def test_from_env():
    assert store_pg.from_env({}) is None and store_pg.from_env({"YAMLBOARD_STORE": " "}) is None
