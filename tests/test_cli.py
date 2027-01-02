import os
import shlex

import pytest

from tests.conftest import EXAMPLES
from yamlboard import cli
from yamlboard.cli import main


def test_validate(capsys):
    assert main(["validate", str(EXAMPLES)]) == 0
    assert "ok     sales" in capsys.readouterr().out


def test_validate_reports_errors(tmp_path, capsys):
    (tmp_path / "bad.yml").write_text("id: x\ntitle: X\nsql: select 1\nfields: [{name: a, grains: [day]}]\n")
    assert main(["validate", str(tmp_path)]) == 1
    assert "grains need a date" in capsys.readouterr().err


def test_an_error_does_not_start_with_the_library_s_words(tmp_path, capsys):
    (tmp_path / "bad.yml").write_text("id: x\ntitle: X\nsql: select 1\nfields: [{name: a, grains: [day]}]\n")
    assert main(["validate", str(tmp_path)]) == 1
    assert "bad.yml: fields.0: field 'a': grains need" in capsys.readouterr().err
    (tmp_path / "datasources.yml").write_text("a: {api: 'ftp://h'}\n")
    assert main(["validate", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "datasource 'a': " in err and "Value error" not in err


def test_the_help_is_plain_text(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    assert "``" not in capsys.readouterr().out


@pytest.mark.parametrize("command", ["check", "test"])
def test_a_database_error_is_printed_once_without_the_library_s_link(command, tmp_path):
    """In a process of its own: the run log's line went to the terminal beside the command's."""
    import subprocess
    import sys

    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n')
    (tmp_path / "r.yml").write_text("id: r\ntitle: R\nsql: select * from no_such_table\nfields: [{name: a, type: integer}]\n"
                                    "tests: [{not_null: [a]}]\n")
    done = subprocess.run([sys.executable, "-m", "yamlboard.cli", command, str(tmp_path)], capture_output=True, text=True,
                          cwd=tmp_path, timeout=120, check=False)
    said = done.stdout + done.stderr
    assert done.returncode == 1 and "sqlalche.me" not in said, said
    assert said.count("no_such_table does not exist") == {"check": 1, "test": 2}[command], said   # test: its list, then its errors


@pytest.mark.parametrize("command", ["validate", "check", "test"])
def test_a_file_in_place_of_the_folder_is_said(command, tmp_path, capsys):
    """Nothing was checked: not a crash, and not a success without a word."""
    (tmp_path / "bad.yml").write_text("id: x\n")
    assert main([command, str(tmp_path / "bad.yml")]) == 0   # as in 1.10.0: a script that does it keeps running
    assert "bad.yml is a file, not a folder of reports: nothing was checked" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["validate", "check", "test"])
def test_a_folder_that_is_not_there_is_an_error(command, tmp_path, capsys):
    """It holds no report, so nothing was wrong with one: a CI job on a mistyped path was green."""
    assert main([command, str(tmp_path / "nothere")]) == 1
    assert capsys.readouterr().err == f"error  {tmp_path / 'nothere'} is not there: nothing was checked\n"
    assert main([command, str(tmp_path / "nothere"), "--format", "github"]) == 1
    assert "::error" in "".join(capsys.readouterr())


def test_the_board_says_that_its_folder_is_not_there(tmp_path, capsys, monkeypatch):
    """And starts: a mounted folder may come after it."""
    from yamlboard import cli

    monkeypatch.setattr(cli, "_streamlit", lambda *a: 0)
    assert main(["run", str(tmp_path / "nothere")]) == 0
    assert "nothere is not a folder" in capsys.readouterr().err
    assert main(["run", str(tmp_path)]) == 0
    assert "not a folder" not in capsys.readouterr().err


def test_sql(capsys):
    assert main(["sql", str(EXAMPLES / "sales.yml"), "-p", "start=2026-01-01", "-p", "end=2026-06-30",
                 "--dialect", "postgresql"]) == 0
    out = capsys.readouterr().out
    assert "date_trunc('week', order_date)" in out and "sum(amount)" in out  # six months: weeks


@pytest.fixture
def unreadable(tmp_path):
    """Report files that no command can read, beside one that is right."""
    folder = tmp_path / "reports"
    (folder / "folder.yml").mkdir(parents=True)
    (folder / "latin.yml").write_bytes(b"id: \xe9t\xe9\n")
    for name in ("sales.yml", "datasources.yml"):
        (folder / name).write_bytes((EXAMPLES / name).read_bytes())
    return folder


@pytest.mark.parametrize("name", ["missing.yml", "folder.yml", "latin.yml", "sales.yml/x.yml"])
def test_a_report_file_that_cannot_be_read_is_said_in_a_line(unreadable, name, capsys, monkeypatch):
    path = str(unreadable / name)
    assert main(["sql", path]) == 1
    assert (said := capsys.readouterr().err).startswith(f"{path}: cannot be read") and said.count("\n") == 1
    monkeypatch.setattr(cli, "_call", lambda *_: pytest.fail("it started"))
    assert main(["dev", "--yaml", path]) == 2
    assert f"yamlboard dev --yaml: {path}: cannot be read" in capsys.readouterr().err
    assert main(["export", path, "--reports", str(unreadable), "--format", "csv", "-o", str(unreadable / "o.csv")]) == 2


def test_a_file_that_cannot_be_read_does_not_stop_the_others(unreadable, capsys):
    assert main(["validate", str(unreadable)]) == 1
    said = capsys.readouterr()
    assert "ok     sales" in said.out
    assert all(f"{name}: cannot be read" in said.out + said.err for name in ("folder.yml", "latin.yml"))


@pytest.mark.parametrize("option", ["-p", "-r"])
def test_sql_says_that_a_value_has_no_name(option, capsys):
    assert main(["sql", str(EXAMPLES / "sales.yml"), option, "x"]) == 1
    assert capsys.readouterr().err == f"{option} 'x': expected NAME=VALUE\n"


def test_sql_bad_params(capsys):
    assert main(["sql", str(EXAMPLES / "sales.yml")]) == 1
    assert "is required" in capsys.readouterr().err


def test_datasource_env(tmp_path, monkeypatch):
    import pytest

    from yamlboard.engine import expand_env, load_datasources

    monkeypatch.setenv("YB_PW", "s3cret")
    assert expand_env("postgresql://u:${YB_PW}@h/db") == "postgresql://u:s3cret@h/db"
    with pytest.raises(ValueError, match="YB_MISSING is not set"):
        expand_env("${YB_MISSING}")
    (tmp_path / "ds.yml").write_text("default: duckdb:///:memory:\n")
    with pytest.raises(ValueError, match="quote URLs"):
        load_datasources(tmp_path / "ds.yml")


def test_dev_listens_on_localhost_unless_told(monkeypatch, tmp_path, capsys):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS", raising=False)
    assert main(["dev", "--log-dir", str(tmp_path)]) == 0
    assert seen["env"]["STREAMLIT_SERVER_ADDRESS"] == "localhost" and "warning" not in capsys.readouterr().err
    assert main(["dev", "--log-dir", str(tmp_path), "--server.address", "0.0.0.0"]) == 0
    assert "STREAMLIT_SERVER_ADDRESS" not in seen["env"] and "--server.address" in seen["cmd"]
    assert "listens on 0.0.0.0" in capsys.readouterr().err
    assert main(["dev", "--log-dir", str(tmp_path), "--server.address=127.0.0.1"]) == 0
    assert "warning" not in capsys.readouterr().err


def test_streamlit_command_installed_or_frozen(monkeypatch, tmp_path):
    """yamlboard calls itself back with the hidden first argument ``streamlit``: as ``python -m yamlboard`` installed; the
    standalone executable has no ``-m``, and is taken out of Streamlit's development mode."""
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv("STREAMLIT_GLOBAL_DEVELOPMENT_MODE", raising=False)
    assert main(["run", str(EXAMPLES / "reports"), "--log-dir", str(tmp_path)]) == 0
    assert seen["cmd"][1:5] == ["-m", "yamlboard", "streamlit", "run"] and seen["env"][cli.SERVES] == "1"
    assert "STREAMLIT_GLOBAL_DEVELOPMENT_MODE" not in seen["env"]

    monkeypatch.setattr(cli, "FROZEN", True)
    assert main(["run", str(EXAMPLES / "reports"), "--log-dir", str(tmp_path)]) == 0
    assert seen["cmd"][1:3] == ["streamlit", "run"] and seen["cmd"][3].endswith("app.py")
    assert seen["env"]["STREAMLIT_GLOBAL_DEVELOPMENT_MODE"] == "false"


def test_frozen_executable_runs_streamlit(monkeypatch):
    from yamlboard import cli

    calls = []
    monkeypatch.setattr(cli, "_run_streamlit", lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(cli, "FROZEN", True)
    assert main(["streamlit", "run", "app.py", "--server.port", "8600"]) == 0
    assert calls == [["run", "app.py", "--server.port", "8600"]]
    monkeypatch.setattr(cli, "FROZEN", False)  # installed: not a command
    with pytest.raises(SystemExit) as e:
        main(["streamlit", "run", "app.py"])
    assert e.value.code == 2
    assert len(calls) == 1
    monkeypatch.setenv(cli.SERVES, "1")  # but for yamlboard itself, and for it alone: not for what it starts
    assert main(["streamlit", "run", "app.py"]) == 0 and len(calls) == 2
    assert cli.SERVES not in os.environ


def test_the_executable_without_arguments_opens_the_empty_board(monkeypatch, tmp_path):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.setattr(cli, "FROZEN", True)
    monkeypatch.setenv("YAMLBOARD_REPORTS", "/somewhere")  # a shell's: not the folder of a run that names none
    monkeypatch.chdir(tmp_path)  # the run log goes to logs/ here
    assert main([]) == 0
    assert seen["cmd"][3].endswith("app.py") and "YAMLBOARD_REPORTS" not in seen["env"]
    assert seen["env"]["YAMLBOARD_IMPORT"] == "1" and seen["env"]["STREAMLIT_SERVER_ADDRESS"] == "localhost"


@pytest.mark.parametrize("argv", [["run", str(EXAMPLES)], ["dev"]])
def test_usage_statistics_are_off_unless_asked_for(monkeypatch, tmp_path, argv):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv("STREAMLIT_BROWSER_GATHER_USAGE_STATS", raising=False)
    assert main([*argv, "--log-dir", str(tmp_path)]) == 0
    assert seen["env"]["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] == "false"
    monkeypatch.setenv("STREAMLIT_BROWSER_GATHER_USAGE_STATS", "true")
    assert main([*argv, "--log-dir", str(tmp_path)]) == 0
    assert seen["env"]["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] == "true"


@pytest.mark.parametrize("command", [["run", str(EXAMPLES)], ["run"], ["dev"]], ids=" ".join)
@pytest.mark.parametrize("option", ["postScriptGC", "magicEnabled"])
def test_what_streamlit_does_for_nothing_is_off_unless_asked_for(monkeypatch, tmp_path, command, option):
    """Streamlit's defaults hold every reader for a full collection after each click, and rewrite our pages. The deployer's
    variable, config.toml or option wins."""
    import click
    from streamlit import config
    from streamlit.web import cli as stcli

    from yamlboard import cli

    var, seen = {"postScriptGC": "STREAMLIT_RUNNER_POST_SCRIPT_GC", "magicEnabled": "STREAMLIT_RUNNER_MAGIC_ENABLED"}[option], {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    def does(*options: str) -> bool:
        """What Streamlit decides from the command and the environment it is started with, and from config.toml."""
        assert main([*command, "--log-dir", str(tmp_path), *options]) == 0
        with monkeypatch.context() as m:
            m.setattr("os.environ", seen["env"])
            top = click.Context(stcli.main, info_name="streamlit", **stcli.main.context_settings)
            given = stcli.main_run.make_context("run", seen["cmd"][seen["cmd"].index("run") + 1:], parent=top).params
        file = config.get_config_options(force_reparse=True)[f"runner.{option}"].value
        return file if given[f"runner_{option}"] is None else given[f"runner_{option}"]

    file = tmp_path / ".streamlit" / "config.toml"
    try:
        assert does() is False
        assert does(f"--runner.{option}=true") is True
        monkeypatch.setenv(var, "true")
        assert does() is True
        monkeypatch.delenv(var)
        file.parent.mkdir()
        file.write_text(f"[runner]\n{option} = true\n", encoding="utf-8")
        assert does() is True
        assert does(f"--runner.{option}=false") is False
    finally:
        file.unlink(missing_ok=True)
        config.get_config_options(force_reparse=True)


def test_only_a_run_without_a_folder_imports_one(monkeypatch, tmp_path, capsys):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.setenv("YAMLBOARD_IMPORT", "1")  # a shell's: not the run's
    monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS", raising=False)
    assert main(["run", str(EXAMPLES), "--log-dir", str(tmp_path)]) == 0
    assert "YAMLBOARD_IMPORT" not in seen["env"] and "STREAMLIT_SERVER_ADDRESS" not in seen["env"]
    assert main(["run", "--log-dir", str(tmp_path), "--server.address=0.0.0.0"]) == 0
    assert seen["env"]["YAMLBOARD_IMPORT"] == "1" and "warning: the board started without a folder" in capsys.readouterr().err


def test_run_says_who_can_open_a_board_without_sign_in(monkeypatch, tmp_path, capsys):
    """One line, and the address stays Streamlit's: a container and a server need it."""
    from streamlit import config

    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "reports"
    folder.mkdir()

    def said(*options: str) -> list[str]:
        assert main(["run", str(folder), "--log-dir", str(tmp_path / "logs"), *options]) == 0
        return [line for line in capsys.readouterr().err.splitlines() if "anyone who can reach this" in line]

    monkeypatch.setattr(cli, "_in_container", lambda: False)
    [line] = said()
    assert "--server.address localhost" in line and "access.yml" in line
    with monkeypatch.context() as m:  # there, localhost would be out of everyone's reach
        m.setattr(cli, "_in_container", lambda: True)
        [line] = said("--server.address=0.0.0.0")
        assert "--server.address localhost" not in line and "-p 127.0.0.1:8501:8501" in line and "access.yml" in line
    assert said() and "STREAMLIT_SERVER_ADDRESS" not in seen["env"] and not any("address" in x for x in seen["cmd"])
    assert said("--server.address=0.0.0.0") and said("--server.address", "192.0.2.1")
    assert not said("--server.address", "localhost") and not said("--server.address=127.0.0.1")
    assert said("--server.port", "8799", "--", "--server.address=localhost")    # the app's, not Streamlit's: it listens everywhere
    monkeypatch.setenv("YAMLBOARD_LOG_DIR", str(tmp_path / "logs"))
    assert main(["run", str(folder), "--", "--server.address", "localhost"]) == 0   # Python takes a -- right after the folder away
    assert "anyone who can reach" not in capsys.readouterr().err and seen["cmd"][-2:] == ["--server.address", "localhost"]
    for here in ("[::1]", "::1", "localhost.", "LOCALHOST", "ip6-localhost"):
        assert not said("--server.address", here), here
    monkeypatch.setenv("STREAMLIT_SERVER_ADDRESS", "localhost")
    assert not said()
    monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS")
    file = tmp_path / ".streamlit" / "config.toml"
    file.parent.mkdir()
    try:
        file.write_text('[server]\naddress = "localhost"\n', encoding="utf-8")
        config.get_config_options(force_reparse=True)
        assert not said()
    finally:
        file.unlink()
        config.get_config_options(force_reparse=True)
    assert said()
    (folder / "access.yml").write_text("everyone: {reports: [\"*\"]}\n", encoding="utf-8")
    assert not said()


def test_a_streamlit_option_value_is_not_the_folder(monkeypatch, tmp_path):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    assert main(["run", "--log-dir", str(tmp_path), "--server.port", "8600"]) == 0
    assert seen["cmd"][-2:] == ["--server.port", "8600"] and "YAMLBOARD_REPORTS" not in seen["env"]
    assert main(["run", str(EXAMPLES), "--log-dir", str(tmp_path), "--server.port", "8600"]) == 0
    assert seen["cmd"][-2:] == ["--server.port", "8600"] and seen["env"]["YAMLBOARD_REPORTS"] == str(EXAMPLES)


def test_no_page_has_the_deploy_button(monkeypatch, tmp_path):
    """The board is for readers: Streamlit's Deploy button and developer menu are hidden ("viewer"). A deployer's
    variable or option wins. In the dev app too: *Deploy* would publish the page and its connection."""
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv("STREAMLIT_CLIENT_TOOLBAR_MODE", raising=False)
    assert main(["run", str(EXAMPLES / "reports"), "--log-dir", str(tmp_path)]) == 0
    assert seen["env"]["STREAMLIT_CLIENT_TOOLBAR_MODE"] == "viewer"
    assert main(["run", "--log-dir", str(tmp_path)]) == 0  # the empty board too
    assert seen["env"]["STREAMLIT_CLIENT_TOOLBAR_MODE"] == "viewer"
    assert main(["dev", "--log-dir", str(tmp_path)]) == 0
    assert seen["env"]["STREAMLIT_CLIENT_TOOLBAR_MODE"] == "viewer"

    monkeypatch.setenv("STREAMLIT_CLIENT_TOOLBAR_MODE", "minimal")
    assert main(["run", str(EXAMPLES / "reports"), "--log-dir", str(tmp_path)]) == 0
    assert seen["env"]["STREAMLIT_CLIENT_TOOLBAR_MODE"] == "minimal"


# --- yamlboard check -----------------------------------------------------------


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    """The DuckDB file examples/reports/duckdb/catalog.yml reads."""
    import duckdb

    path = tmp_path / "catalog.duckdb"
    duckdb.connect(str(path)).close()
    monkeypatch.setenv("YAMLBOARD_DUCKDB", str(path))


def _check_args(*extra: str) -> list[str]:
    from datetime import datetime, timedelta, timezone

    today = datetime.now(timezone.utc).date()
    week, day = (str(today - timedelta(days=n)) for n in (7, 1))
    return ["check", str(EXAMPLES), "-p", f"start={week}", "-p", f"end={today}", "-p", f"pg-activity:start={day}",
            "-p", f"ash-activity:datedeb={day}", "-p", f"ash-activity:datefin={today}", *extra]


def test_check_runs_every_example_report(catalog, capsys):
    assert main(_check_args()) == 0
    out = capsys.readouterr().out
    assert out.count("ok     ") == 8 and "ok     sales" in out
    assert main(_check_args("--probe-only")) == 0


def test_check_a_report_param_wins_and_a_typo_fails(catalog, capsys):
    from yamlboard.cli import check_params

    assert check_params(["a=1", "r:a=2", "s:t=x=y"]) == {None: {"a": "1"}, "r": {"a": "2"}, "s": {"t": "x=y"}}
    assert main(_check_args("-p", "sales:nope=1", "-p", "ghost:a=1")) == 1
    err = capsys.readouterr().err
    assert "report 'sales': no parameter nope" in err and "no report 'ghost'" in err
    with pytest.raises(SystemExit) as bad:
        main(["check", str(EXAMPLES), "-p", "novalue"])
    assert bad.value.code == 2 and "expected [REPORT_ID:]NAME=VALUE: novalue" in capsys.readouterr().err


def test_check_fails_on_a_missing_parameter_or_column(tmp_path, capsys):
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', encoding="utf-8")
    (tmp_path / "r.yml").write_text(
        "id: r\ntitle: R\nparameters: [{name: n, type: integer, required: true}]\n"
        "sql: select :n as a\nfields: [{name: a, type: integer}]\n", encoding="utf-8")
    (tmp_path / "gone.yml").write_text(
        "id: gone\ntitle: Gone\nsql: select 1 as a\nfields: [{name: b, type: integer}]\n", encoding="utf-8")
    assert main(["check", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "report 'r':" in err and "required" in err
    assert "report 'gone':" in err and "b" in err
    assert main(["check", str(tmp_path), "-p", "r:n=3"]) == 1  # gone still fails
    assert "report 'r'" not in capsys.readouterr().err


def test_check_uses_a_parameter_default(tmp_path, capsys):
    """A parameter given no -p keeps its default, as on the board."""
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', encoding="utf-8")
    (tmp_path / "r.yml").write_text(
        "id: r\ntitle: R\nparameters: [{name: n, type: integer, required: true, default: 4}]\n"
        "sql: select :n as a\nfields: [{name: a, type: integer, measures: [sum]}]\n", encoding="utf-8")
    assert main(["check", str(tmp_path)]) == 0 and "ok     r" in capsys.readouterr().out


def test_check_runs_a_row_level_security_report_as_a_reader_with_no_values(capsys):
    """examples/rls binds :reader_regions: with no reader, it runs with IN (NULL) rather than failing."""
    assert main(["check", str(EXAMPLES.parent / "rls")]) == 0
    assert "ok     regional_sales" in capsys.readouterr().out


def test_validate_format_github_annotates_the_report_file(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path.parent))   # the file= path is relative to the repository
    (tmp_path / "bad.yml").write_text("id: x\ntitle: X\nsql: select 1\nfields: [{name: a, grains: [day]}]\n")
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n')
    assert main(["validate", str(tmp_path), "--format", "github"]) == 1
    out, err = capsys.readouterr()
    assert f"::error file={tmp_path.name}/bad.yml,title=yamlboard error::" in out
    assert "grains need a date" in err   # the text lines stay on stderr


def test_check_format_github_annotates_a_loaded_report(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    (tmp_path / "y.yml").write_text("id: y\ntitle: Y\nsql: select 1 as a\nfields: [{name: zz}]\n")
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n')
    assert main(["check", str(tmp_path), "-p", "nobody:x=1", "--format", "github"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert any(line.startswith("::error file=y.yml,") and "fields not in the SQL result" in line
               for line in out)
    assert "::error title=yamlboard error::-p nobody:...: no report 'nobody'" in out   # no file: no file=


def test_github_escaping():
    from yamlboard.cli import _escape
    assert _escape("50% a\nb,c:d") == "50%25 a%0Ab,c:d"
    assert _escape("C:/r,1.yml", prop=True) == "C%3A/r%2C1.yml"


def test_text_format_prints_no_workflow_command(capsys):
    assert main(["validate", str(EXAMPLES)]) == 0
    assert "::" not in capsys.readouterr().out


def test_github_file_outside_the_workspace_stays_absolute(tmp_path, monkeypatch):
    from yamlboard.cli import _workspace_file
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path / "repo"))
    assert _workspace_file(str(tmp_path / "other" / "x.yml")) == (tmp_path / "other" / "x.yml").as_posix()
    monkeypatch.delenv("GITHUB_WORKSPACE")
    monkeypatch.chdir(tmp_path)
    assert _workspace_file("reports/x.yml") == "reports/x.yml"


def test_report_cache_and_datasource_default(tmp_path):
    from yamlboard.engine import Workspace
    from yamlboard.schema import cache_seconds

    assert [cache_seconds(v) for v in ("10m", "90s", 45, "off", False, None, "1d")] == [600, 90, 45, 0, 0, None, 86400]
    for bad in ("2d", "soon", True, "-5"):
        with pytest.raises(ValueError):
            cache_seconds(bad)
    (tmp_path / "datasources.yml").write_text(
        "default:\n  url: 'duckdb:///:memory:'\n  cache: 5m\nother: 'duckdb:///:memory:'\n", encoding="utf-8")
    report = "id: {id}\ntitle: T\ndatasource: {ds}\nsql: select 1 as n\nresult_columns: [{{name: n, type: number}}]\n"
    (tmp_path / "plain.yml").write_text(report.format(id="plain", ds="default"), encoding="utf-8")
    (tmp_path / "own.yml").write_text(report.format(id="own", ds="default") + "cache: off\n", encoding="utf-8")
    (tmp_path / "unset.yml").write_text(report.format(id="unset", ds="other"), encoding="utf-8")
    ws = Workspace.open(tmp_path)
    assert not ws.errors and ws.url(ws.reports["plain"]) == "duckdb:///:memory:"
    assert {k: r.cache for k, r in ws.reports.items()} == {"plain": 300, "own": 0, "unset": None}
    (tmp_path / "datasources.yml").write_text("default:\n  url: 'duckdb:///:memory:'\n  cache: later\n", encoding="utf-8")
    with pytest.raises(ValueError, match="datasource 'default'"):
        Workspace.open(tmp_path)


def test_a_board_that_edits_listens_on_this_machine_and_refuses_access_rules(monkeypatch, tmp_path, capsys):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")  # a shell's: not the run's
    monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS", raising=False)
    folder, logs_to = tmp_path / "r", ["--log-dir", str(tmp_path)]
    folder.mkdir()
    assert main(["run", str(folder), *logs_to]) == 0
    assert "YAMLBOARD_EDIT" not in seen["env"] and "STREAMLIT_SERVER_ADDRESS" not in seen["env"]
    assert main(["run", str(folder), "--edit", *logs_to]) == 0
    assert seen["env"]["YAMLBOARD_EDIT"] == "1" and seen["env"]["STREAMLIT_SERVER_ADDRESS"] == "localhost"
    here = ["run", str(folder), "--edit", *logs_to]
    for options in (["--server.address=127.0.0.1"], ["--server.address", "0.0.0.0", "--server.address=::1"]):
        assert main([*here, *options]) == 0
    seen.clear()
    monkeypatch.chdir(tmp_path)
    config = tmp_path / ".streamlit" / "config.toml"
    config.parent.mkdir()

    def refused(*options):
        return main([*here, *options]) == 2 and not seen and "Editing is for this machine only" in capsys.readouterr().err
    assert refused("--server.address=0.0.0.0") and refused("--server.address", "192.0.2.1") and refused("--server.address=")
    assert refused("--server.address=localhost", "--server.address=0.0.0.0")  # the last one is Streamlit's
    config.write_text('[server]\naddress = "0.0.0.0"\n')
    assert refused()
    assert main([*here, "--server.address=localhost"]) == 0  # an option wins over the file
    config.write_text('[server]\naddress = "127.0.0.1"\n')
    assert main(here) == 0 and seen["env"]["STREAMLIT_SERVER_ADDRESS"] == "127.0.0.1"
    seen.clear()
    monkeypatch.setenv("STREAMLIT_SERVER_ADDRESS", "0.0.0.0")
    assert refused()

    seen.clear()
    (folder / "access.yml").write_text("providers: [google]\n")
    for argv, why in ((["run", str(folder), "--edit"], "access rules"), (["run", "--edit"], "name the folder"),
                      (["run", str(tmp_path / "none"), "--edit"], "not a folder")):
        assert main([*argv, *logs_to]) == 2
        assert why in capsys.readouterr().err and not seen


def test_version(capsys):
    from yamlboard import __version__

    with pytest.raises(SystemExit) as stop:
        main(["--version"])
    assert stop.value.code == 0 and capsys.readouterr().out == f"yamlboard {__version__}\n"


@pytest.mark.parametrize("command", ["check", "test"])
def test_a_missing_parameter_says_what_to_add(tmp_path, capsys, command):
    """The options named are ready to copy: added as they are, the report runs."""
    (tmp_path / "r.yml").write_text("""id: r
title: R
parameters:
  - {name: start, label: From, type: date, required: true}
  - {name: at, type: timestamp, required: true}
  - {name: n, type: integer, required: true}
  - {name: site, required: true}
  - {name: kept, type: integer, required: true, default: 3}
  - {name: free}
sql: select 1 as a where :start < :at and :n < :kept and :site <> coalesce(:free, '')
result_columns: [{name: a, type: integer}]
tests: [{row_count: {min: 0}}]
""")
    assert main([command, str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "From is required" in err
    options = shlex.split(err.split("add, with your values: ")[1])
    assert [o.partition("=")[0] for o in options[1::2]] == ["start", "at", "n", "site"] and set(options[::2]) == {"-p"}
    assert main([command, str(tmp_path), *options]) == 0, capsys.readouterr().err
    capsys.readouterr()
    assert main([command, str(tmp_path), *options[:6]]) == 1
    assert capsys.readouterr().err.strip().endswith("site is required; add, with your values: -p site=VALUE")
