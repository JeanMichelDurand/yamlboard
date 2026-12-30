"""``yamlboard init``: the project it writes runs as written, and no file is ever overwritten."""

from __future__ import annotations

import io
import os
import shlex
import sys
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


@pytest.mark.parametrize("name", ["orders.yml", ".github/workflows/reports.yml", "Dockerfile"])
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
    assert {".*", "**/.*"} <= set((project / ".dockerignore").read_text("utf-8").splitlines())  # team/.env too


def test_ci_and_docker_pin_this_version_and_run_the_three_checks(project):
    workflow = yaml.safe_load((project / ".github" / "workflows" / "reports.yml").read_text("utf-8"))
    runs = [step["run"] for step in workflow["jobs"]["reports"]["steps"] if "run" in step]
    assert runs[0] == f'python -m pip install "yamlboard[auth]=={__version__}"'
    assert [r.split()[1] for r in runs[1:]] == ["validate", "check", "test"]
    assert f'"yamlboard[auth]=={__version__}"' in (project / "Dockerfile").read_text("utf-8")
    compose = yaml.safe_load((project / ".docker" / "compose.yaml").read_text("utf-8"))
    assert compose["services"]["yamlboard"]["build"] == "."  # from --project-directory .
    for name in ("Dockerfile", ".docker/compose.yaml"):
        text = (project / name).read_text("utf-8")
        assert "docker compose --project-directory . -f .docker/compose.yaml up" in text
    assert "docker run -p 127.0.0.1:8501:8501" in (project / "Dockerfile").read_text("utf-8")
    assert "__VERSION__" not in "".join(tree(project).values())


@pytest.mark.parametrize("error", [OSError(28, "No space left on device"), KeyboardInterrupt()])
def test_a_failure_midway_removes_what_it_made_and_only_that(error, tmp_path, monkeypatch, capsys):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "mine.txt").write_text("mine", "utf-8")
    opened = []

    class Full:  # the fifth file is made, then its write fails
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.f.close()

        def write(self, text):
            self.f.write(text[:10])
            raise error

    def failing(path, *args, **kwargs):
        opened.append(path)
        f = open(path, *args, **kwargs)  # noqa: SIM115
        return Full(f) if len(opened) == 5 else f

    monkeypatch.setattr(init_cmd, "open", failing, raising=False)
    if isinstance(error, OSError):
        assert cli.main(["init", str(tmp_path / "p")]) == 1
    else:
        with pytest.raises(KeyboardInterrupt):
            init_cmd.init(str(tmp_path / "p"))
    assert [p.name for p in (tmp_path / "p").iterdir()] == ["mine.txt"]
    assert "was removed" in capsys.readouterr().err
    monkeypatch.undo()
    assert cli.main(["init", str(tmp_path / "p")]) == 0


def test_a_console_that_cannot_write_the_name_leaves_a_whole_project(tmp_path, monkeypatch):
    out = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.chdir(tmp_path)
    assert init_cmd.init("\u00e9t\u00e9") == 0
    assert set(tree(tmp_path / "\u00e9t\u00e9")) == set(init_cmd.FILES)
    out.flush()
    assert b"yamlboard run" in out.buffer.getvalue()


def test_a_new_repositorys_files_are_kept_and_listed(tmp_path, capsys):
    mine = {"README.md": "# mine\n", ".gitignore": "logs/\n", "LICENSE": "MIT\n", ".git/HEAD": "ref: x\n"}
    for name, text in mine.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text, "utf-8")
    assert cli.main(["init", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert {name: tree(tmp_path)[name] for name in mine} == mine
    assert set(tree(tmp_path)) == set(init_cmd.FILES) | set(mine)
    for name in ("README.md", ".gitignore", "LICENSE", ".git"):
        assert f"kept    {tmp_path / name}" in out
    added = out.split("Add at the end of your .gitignore")[1].split("Next:")[0].split()
    assert ".streamlit/secrets.toml" in added and ".env" in added and "logs/" not in added


@pytest.mark.skipif(os.name == "nt", reason="the quoting of Unix shells")
@pytest.mark.parametrize("folder", ["a b", "a$HOME", "a`b", 'a"b', "a#b", "a'b", "-x", "./plain/"])
def test_the_printed_commands_name_the_folder_as_a_shell_reads_it(folder, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init", "--", folder]) == 0
    lines = capsys.readouterr().out.split("Next:\n")[1].splitlines()
    for line in lines:
        said = shlex.split(line)[2]
        assert not said.startswith("-") and Path(said) == Path(folder)


@pytest.mark.parametrize(("folder", "named"), [("reports", None), ("My Board", None), ("\u00e9", "reports"),
                                               ("_-", "reports")])
def test_compose_has_a_project_name_in_every_folder(folder, named, tmp_path):
    assert init_cmd.init(str(tmp_path / folder)) == 0
    compose = yaml.safe_load((tmp_path / folder / ".docker" / "compose.yaml").read_text("utf-8"))
    assert compose.get("name") == named  # None: Compose takes the folder's, given --project-directory .


def test_a_gitignore_that_brings_files_back_is_shown_every_line(tmp_path, capsys):
    (tmp_path / ".gitignore").write_text(init_cmd.GITIGNORE + "!.env\n", "utf-8")
    assert cli.main(["init", str(tmp_path)]) == 0
    added = capsys.readouterr().out.split("Add at the end of your .gitignore")[1].split("Next:")[0].split()
    assert set(init_cmd.GITIGNORE.split()) <= set(added)


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need a privilege on Windows")
def test_a_folder_linked_out_of_the_project_is_refused(tmp_path, capsys):
    project, other = tmp_path / "proj", tmp_path / "else"
    project.mkdir(), other.mkdir()
    (project / ".github").symlink_to(other)
    assert cli.main(["init", str(project)]) == 1
    assert "leads out of the project" in capsys.readouterr().err
    assert not list(other.iterdir()) and [p.name for p in project.iterdir()] == [".github"]
