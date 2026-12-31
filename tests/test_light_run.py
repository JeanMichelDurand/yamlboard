"""``yamlboard run`` and ``dev`` wait for the app they started, for as long as it runs: what they load by then stays in memory
beside each board. Named by module, not by megabytes: a number would change with each machine.

``run --edit``, the address of ``dev`` and a storage load more, which their checks need: Streamlit's own reading of its options and
of its file, the database."""

import json
import os
import subprocess
import sys

import pytest

from yamlboard.dialects import DIALECTS
from yamlboard.names import DIALECT_NAMES

HEAVY = ("altair", "duckdb", "duckdb_engine", "numpy", "pandas", "plotly", "psycopg", "pyarrow", "pydantic", "sqlalchemy", "streamlit",
         "yaml", "yamlboard.engine", "yamlboard.query", "yamlboard.schema")
# The command as it is typed, but for the app: in its place, the modules loaded by the time the command waits for it.
WAITING = """import json, sys
from yamlboard import cli
def waiting(cmd, env):
    print(json.dumps(sorted(sys.modules)))
    return 7
cli._call = waiting
sys.exit(cli.main(json.loads(sys.argv[1])))"""



def loaded(tmp_path, *command):
    """The modules of the command as it waits, from a folder and with a home that have no settings of Streamlit."""
    p = subprocess.run([sys.executable, "-c", WAITING, json.dumps(command)], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                       check=False, env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)})
    assert p.returncode == 7, p.stderr
    modules = json.loads(p.stdout.splitlines()[-1])
    assert "yamlboard.cli" in modules
    return modules


@pytest.mark.parametrize("command", [
    ["run", "{folder}"], ["run"], ["dev"], ["dev", "--file", "{folder}/a.csv", "--charts", "plotly"],
    ["run", "{folder}", "--today", "2026-01-31", "--cache-ttl", "0", "--audit", "-", "--charts", "plotly", "--server.port", "8600"],
])
def test_a_command_that_waits_loads_nothing_heavy(tmp_path, command):
    pytest.importorskip("plotly")
    assert not {*HEAVY} & {*loaded(tmp_path, *(a.format(folder=tmp_path) for a in command))}


def test_a_theme_loads_what_reads_it_and_no_more(tmp_path):
    (tmp_path / "theme.yml").write_text("dark:\n")
    heavy = {*HEAVY} & {*loaded(tmp_path, "run", str(tmp_path))}
    assert heavy == {"pydantic", "yaml", "yamlboard.schema"}


def test_access_rules_load_what_reads_them_and_no_more(tmp_path):
    (tmp_path / "access.yml").write_text("providers: [x]\n")
    assert {*HEAVY} & {*loaded(tmp_path, "run", str(tmp_path))} <= {"pydantic", "yaml"}


@pytest.mark.parametrize(("args", "variable", "address"), [
    ([], None, None), (["--server.port", "8600"], None, None), (["--server.address", "192.0.2.1"], None, "192.0.2.1"),
    (["--server.address=192.0.2.1"], None, "192.0.2.1"), ([], "192.0.2.1", "192.0.2.1"), (["--server.address=::1"], "192.0.2.1", "::1")])
def test_an_address_is_read_wherever_it_is_given(monkeypatch, args, variable, address):
    """The shortcut that spares Streamlit must not miss one: whoever reaches the dev app runs SQL."""
    from yamlboard import cli

    monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS", raising=False)
    if variable:
        monkeypatch.setenv("STREAMLIT_SERVER_ADDRESS", variable)
    assert cli._address(args) == cli._named_address(args) == address


@pytest.mark.parametrize("args", [
    ["--server.address", "a", "--server.address=b"], ["--server.address=b", "--server.address", "a"], ["--browser.serverAddress", "x"],
    ["--browser.serverAddress=x", "--server.address=a"], ["--server.port", "8600", "--server.address", "a", "--theme.base=dark"],
    ["--server.address="], ["--server.port", "8799", "--", "--server.address=localhost"],
    ["--server.address", "a", "--", "--server.address=b"]])
def test_the_address_read_without_streamlit_is_the_one_it_reads(monkeypatch, args):
    from yamlboard import cli

    for variable in (None, "", "192.0.2.1"):
        monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS", raising=False)
        if variable is not None:
            monkeypatch.setenv("STREAMLIT_SERVER_ADDRESS", variable)
        assert (cli._named_address(args) or None) == (cli._address(args) or None), variable


@pytest.mark.parametrize("how", ["option", "variable"])
def test_a_board_told_where_to_listen_does_not_keep_streamlit(tmp_path, monkeypatch, how):
    """As the container image starts it: the line on who can open the board read the address with Streamlit, 43 MB more."""
    if how == "variable":
        monkeypatch.setenv("STREAMLIT_SERVER_ADDRESS", "0.0.0.0")
    assert not {*HEAVY} & {*loaded(tmp_path, "run", str(tmp_path), *(["--server.address=0.0.0.0"] if how == "option" else []))}


def test_the_databases_offered_are_those_of_the_dialects():
    assert list(DIALECT_NAMES) == sorted(DIALECTS)
