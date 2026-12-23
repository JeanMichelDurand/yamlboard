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


def test_readers_get_the_viewer_toolbar_the_dev_app_keeps_its_own(monkeypatch, tmp_path):
    """The board is for readers: Streamlit's Deploy button and developer menu are hidden ("viewer"). A deployer's
    variable or option wins, and the dev app, the report writer's tool, keeps Streamlit's default toolbar."""
    from yamlboard import cli

    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv("STREAMLIT_CLIENT_TOOLBAR_MODE", raising=False)
    assert main(["run", str(EXAMPLES / "reports"), "--log-dir", str(tmp_path)]) == 0
    assert seen["env"]["STREAMLIT_CLIENT_TOOLBAR_MODE"] == "viewer"
    assert main(["run", "--log-dir", str(tmp_path)]) == 0  # the empty board too
    assert seen["env"]["STREAMLIT_CLIENT_TOOLBAR_MODE"] == "viewer"
    assert main(["dev", "--log-dir", str(tmp_path)]) == 0
    assert "STREAMLIT_CLIENT_TOOLBAR_MODE" not in seen["env"]

    monkeypatch.setenv("STREAMLIT_CLIENT_TOOLBAR_MODE", "minimal")
    assert main(["run", str(EXAMPLES / "reports"), "--log-dir", str(tmp_path)]) == 0
    assert seen["env"]["STREAMLIT_CLIENT_TOOLBAR_MODE"] == "minimal"
