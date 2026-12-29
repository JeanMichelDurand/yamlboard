"""``yamlboard init``: the project it writes runs as written, and no file is ever overwritten."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest
import yaml

from tests.test_api_sources import app
from yamlboard import __version__, access, cli, init_cmd


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text("utf-8") for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def project(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init", "my board"]) == 0
    capsys.readouterr()
    return tmp_path / "my board"


def test_it_writes_the_project_and_the_next_two_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init", "my board"]) == 0
    out = capsys.readouterr().out
    assert set(tree(tmp_path / "my board")) == set(init_cmd.FILES)
    commands = [shlex.split(line) for line in out.split("Next:\n")[1].splitlines()]
    assert commands == [["yamlboard", "check", "my board"], ["yamlboard", "run", "my board"]]


def test_without_a_folder_it_writes_here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init"]) == 0
    assert (tmp_path / "orders.yml").is_file()


def test_the_project_validates_runs_and_passes_its_tests(project, capsys):
    for command in ("validate", "check", "test"):
        assert cli.main([command, str(project)]) == 0, capsys.readouterr().err
    assert "PASS   orders  unique(order_id)" in capsys.readouterr().out


def test_the_board_opens_on_it_without_sign_in(project, monkeypatch):
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=project).run()
    assert not at.exception and not at.error and not at.warning
    assert at.title[0].value == "Orders"
    assert at.get("vega_lite_chart") or at.get("arrow_vega_lite_chart")


@pytest.mark.parametrize("name", ["orders.yml", ".github/workflows/reports.yml", ".gitignore"])
def test_no_file_is_overwritten_and_nothing_is_written(name, tmp_path, capsys):
    mine = tmp_path / name
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text("mine", "utf-8")
    assert cli.main(["init", str(tmp_path)]) == 1
    assert tree(tmp_path) == {name: "mine"}
    assert str(mine) in capsys.readouterr().err


def test_a_file_where_a_folder_goes_stops_it_before_anything_is_written(tmp_path, capsys):
    (tmp_path / ".docker").write_text("mine", "utf-8")
    assert cli.main(["init", str(tmp_path)]) == 1
    assert tree(tmp_path) == {".docker": "mine"}
    assert "not a folder" in capsys.readouterr().err
    assert cli.main(["init", str(tmp_path / ".docker")]) == 1 and (tmp_path / ".docker").read_text("utf-8") == "mine"


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need a privilege on Windows")
def test_a_link_to_nowhere_is_a_file_that_exists(tmp_path):
    (tmp_path / "orders.yml").symlink_to(tmp_path / "elsewhere")
    assert cli.main(["init", str(tmp_path)]) == 1
    assert not (tmp_path / "elsewhere").exists() and not (tmp_path / "datasources.yml").exists()


def test_sign_in_is_off_until_filled_in_and_the_example_loads(project, capsys):
    assert access.load(project) is None
    (project / "access.yml").write_text((project / "access.yml.example").read_text("utf-8"), "utf-8")
    assert access.load(project).providers == {"google": "Google"}
    assert cli.main(["validate", str(project)]) == 0, capsys.readouterr().err


def test_it_writes_no_secret(project):
    secrets = (project / ".streamlit" / "secrets.toml.example").read_text("utf-8")
    for key in ("cookie_secret", "client_id", "client_secret"):
        assert f'\n{key} = ""' in secrets
    assert ".streamlit/secrets.toml" in (project / ".gitignore").read_text("utf-8").splitlines()
    assert ".*" in (project / ".dockerignore").read_text("utf-8").splitlines()  # .env, .git, .streamlit


def test_ci_and_docker_pin_this_version_and_run_the_three_checks(project):
    workflow = yaml.safe_load((project / ".github" / "workflows" / "reports.yml").read_text("utf-8"))
    runs = [step["run"] for step in workflow["jobs"]["reports"]["steps"] if "run" in step]
    assert runs[0] == f'python -m pip install "yamlboard[auth]=={__version__}"'
    assert [r.split()[1] for r in runs[1:]] == ["validate", "check", "test"]
    assert f'"yamlboard[auth]=={__version__}"' in (project / "Dockerfile").read_text("utf-8")
    compose = yaml.safe_load((project / ".docker" / "compose.yaml").read_text("utf-8"))
    assert compose["services"]["yamlboard"]["build"] == ".."
    assert "__VERSION__" not in "".join(tree(project).values())
