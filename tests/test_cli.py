import pytest

from tests.conftest import EXAMPLES
from yamlboard.cli import main


def test_validate(capsys):
    assert main(["validate", str(EXAMPLES)]) == 0
    assert "ok     sales" in capsys.readouterr().out


def test_validate_reports_errors(tmp_path, capsys):
    (tmp_path / "bad.yml").write_text("id: x\ntitle: X\nsql: select 1\nfields: [{name: a, grains: [day]}]\n")
    assert main(["validate", str(tmp_path)]) == 1
    assert "grains need a date" in capsys.readouterr().err


def test_sql(capsys):
    assert main(["sql", str(EXAMPLES / "sales.yml"), "-p", "start=2026-01-01", "-p", "end=2026-06-30",
                 "--dialect", "postgresql"]) == 0
    out = capsys.readouterr().out
    assert "date_trunc('week', order_date)" in out and "sum(amount)" in out  # six months: weeks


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
    """Installed, Streamlit runs as ``python -m streamlit``; in the standalone executable, which has no ``-m``, the
    executable calls itself back with the hidden first argument ``streamlit``, out of Streamlit's development mode."""
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv("STREAMLIT_GLOBAL_DEVELOPMENT_MODE", raising=False)
    assert main(["run", str(EXAMPLES / "reports"), "--log-dir", str(tmp_path)]) == 0
    assert seen["cmd"][1:4] == ["-m", "streamlit", "run"]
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


def test_a_streamlit_option_value_is_not_the_folder(monkeypatch, tmp_path):
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    assert main(["run", "--log-dir", str(tmp_path), "--server.port", "8600"]) == 0
    assert seen["cmd"][-2:] == ["--server.port", "8600"] and "YAMLBOARD_REPORTS" not in seen["env"]
    assert main(["run", str(EXAMPLES), "--log-dir", str(tmp_path), "--server.port", "8600"]) == 0
    assert seen["cmd"][-2:] == ["--server.port", "8600"] and seen["env"]["YAMLBOARD_REPORTS"] == str(EXAMPLES)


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
    assert out.count("ok     ") == 6 and "ok     sales" in out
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
