"""The instructions for AI assistants (``skills/yamlboard``): what they say is true of this version, and ``yamlboard assistant``
writes them without losing what their owner changed."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import sys
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path

import pytest
import yaml
from sqlalchemy.engine import make_url

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    tomllib = None

from yamlboard import access, assistant, cli, dashboard_figures, dashboards, init_cmd
from yamlboard.engine import Workspace

ROOT = Path(__file__).resolve().parents[1]
FILES = assistant.files()
GUIDE = ROOT / "docs" / "how-to" / "ai-assistants.md"
TEXTS = {**FILES, "ai-assistants.md": GUIDE.read_text(encoding="utf-8")}
DOCS = "https://jeanmicheldurand.github.io/yamlboard/docs/"


def blocks(text: str, language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```", text, re.DOTALL | re.MULTILINE)


def slug(heading: str) -> str:
    """As GitHub and MkDocs name a heading of plain words."""
    return re.sub(r"[\s]+", "-", re.sub(r"[^\w\s-]", "", heading.replace("`", "").lower()).strip())


def anchors(text: str) -> set[str]:
    outside = re.sub(r"^```.*?^```", "", text, flags=re.DOTALL | re.MULTILINE)
    return {slug(h) for h in re.findall(r"^#+ (.+?)(?: \{#.*\})?$", outside, re.MULTILINE)} | set(re.findall(r"\{#([\w-]+)\}", text))


# --- the format: https://agentskills.io/specification ---------------------------------------------------------------

def test_the_skill_is_within_the_formats_limits():
    head, body = re.match(r"---\n(.*?)\n---\n(.*)", FILES["SKILL.md"], re.DOTALL).groups()
    meta = yaml.safe_load(head)
    assert meta["name"] == assistant.SOURCE.name and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", meta["name"])
    assert len(meta["name"]) <= 64 and 1 <= len(meta["description"]) <= 1024
    assert set(meta) <= {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    assert len(FILES["SKILL.md"].splitlines()) < 200 and body.strip()
    assert all(n == "SKILL.md" or re.fullmatch(r"references/[a-z-]+\.md", n) for n in FILES)  # one level, as it asks


def test_every_page_is_named_by_skill_md():
    assert {n for n in FILES if n != "SKILL.md"} <= set(re.findall(r"\]\((references/[a-z-]+\.md)", FILES["SKILL.md"]))


def _migration_pages():
    spec = importlib.util.spec_from_file_location("migration_pages", ROOT / "packaging" / "migration_pages.py")
    pages = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pages)
    return pages


def test_people_and_assistants_read_the_same_migration_pages():
    pages = _migration_pages()
    assert {f"references/{n}.md" for n in pages.PAGES} == {n for n in FILES if "/migrate" in n}
    for name in pages.PAGES:
        page = pages.render(name)
        assert (ROOT / "docs" / "how-to" / f"{name}.md").read_text("utf-8") == page, (
            "the instructions changed: run `uv run python packaging/migration_pages.py` and commit")
        assert "assistant -->" not in page and "in the conversation" not in page and DOCS not in page
    assert "never delete" in FILES["references/migrate.md"]  # said to an assistant


@pytest.mark.parametrize("name", [n for n in FILES if "/migrate-" in n])
def test_each_tool_s_page_says_what_is_lost_and_what_is_not_known(name):
    heads = re.findall(r"^## (.+)$", FILES[name], re.MULTILINE)
    assert {"What to collect", "Rights", "What does not carry over", "Compare", "Where this comes from"} <= set(heads)
    assert "was moved to test this page" in " ".join(FILES[name].split("## Where this comes from")[1].split())


def test_the_importers_are_said_with_their_limits():
    said = FILES["references/migrate.md"].split("## Importers")[1]
    assert "yamlboard import metabase" in said and "yamlboard import redash" in said
    for limit in ("no `rights`", "API key", "It imports no chart, dashboard, alert or permission", "not on the export of a large one"):
        assert limit in " ".join(said.split()), limit


# --- what it says exists ---------------------------------------------------------------------------------------------

def commands(text: str) -> list[list[str]]:
    """Every ``yamlboard …`` of the code blocks and between backticks, as words, its comment left out."""
    lines = [x for b in blocks(text, "bash") for x in b.splitlines()] + re.findall(r"(?<!`)`(yamlboard [^`\n]+)`", text)
    return [shlex.split(m.group(1), comments=True) for x in lines if (m := re.match(r"\s*(?:uv run )?yamlboard (.+)", x))]


@pytest.mark.parametrize("name", TEXTS)
def test_every_command_exists_with_its_options(name, capsys):
    for words in commands(TEXTS[name]):
        if words[0].startswith("--") or words[0].isupper():  # yamlboard --help, yamlboard COMMAND --help
            continue
        with pytest.raises(SystemExit) as e:
            cli.main([words[0], "--help"])
        said = capsys.readouterr().out
        assert e.value.code == 0, words
        for option in (w.split("=")[0] for w in words[1:] if re.match(r"--?[a-z]", w)):
            if words[0] == "run" and option.startswith("--server."):  # Streamlit's
                continue
            assert re.search(rf"(?<![\w-]){re.escape(option)}(?![\w-])", said), f"{name}: yamlboard {' '.join(words)}: no {option}"
        if words[0] in ("assistant", "init"):
            assert {b for a, b in pairwise(words) if a == "--for"} <= {*assistant.TOOLS, "TOOL"}


@pytest.mark.skipif(tomllib is None, reason="tomllib is of Python 3.11")
def test_every_extra_exists():
    known = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["optional-dependencies"]
    named = {x for t in TEXTS.values() for group in re.findall(r"yamlboard\[([\w,]+)\]", t) for x in group.split(",")}
    assert {"postgres", "snowflake", "databricks"} <= named <= set(known)


@pytest.mark.parametrize("name", TEXTS)
def test_every_link_resolves(name):
    here = GUIDE if name == "ai-assistants.md" else assistant.SOURCE / name
    for link in re.findall(r"\]\(([^)\s]+)\)", TEXTS[name]) + re.findall(r"<(https://[^>]+)>", TEXTS[name]):
        path, _, anchor = link.partition("#")
        if link.startswith(DOCS):
            rest = path.removeprefix(DOCS).strip("/")
            page = ROOT / "docs" / (rest if rest.endswith(".json") else f"{rest or 'index'}.md")
        elif link.startswith("http"):
            continue
        else:
            page = (here.parent / path).resolve() if path else here
        assert page.is_file(), f"{name}: {link}"
        if anchor:
            assert anchor in anchors(page.read_text("utf-8")), f"{name}: {link}"


def test_every_address_is_one_sqlalchemy_reads():
    found = [a for a in re.findall(r"`([a-z+]+://[^`…]+)`", FILES["references/datasources.md"])]
    assert len(found) >= 10
    for address in found:
        assert make_url(address).drivername


# --- its examples load and run ---------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def project(tmp_path_factory):
    """Every example of the pages in one project, on a small shop whose last order is of today."""
    import duckdb

    root = tmp_path_factory.mktemp("skill")
    reports = root / "reports"
    (reports / "dashboards").mkdir(parents=True)
    (root / "data").mkdir()
    con = duckdb.connect(str(root / "data" / "shop.duckdb"))
    con.execute("""create table orders as select i as order_id, current_date - cast(i % 200 as integer) as order_date,
        ['North', 'South', 'East'][i % 3 + 1] as region, ['Book', 'Lamp'][i % 2 + 1] as product, cast(5 + i % 90 as double) as amount,
        case when i % 10 = 0 then 'refunded' else 'paid' end as status, i % 9 as delivery_days from range(1000) t(i)""")
    con.close()
    (root / "data" / "visits.csv").write_text("day,page,visits\n2026-01-01,/home,3\n2026-01-02,/shop,5\n", "utf-8")
    found = {}
    for name, text in FILES.items():
        for block in blocks(text, "yaml"):
            data = yaml.safe_load(block)
            if "id" in data:
                assert data["id"] not in found, f"{name}: {data['id']} twice"
                found[data["id"]] = block
                (reports / f"{data['id']}.yml").write_text(block, "utf-8")
            elif "providers" in data:
                (root / "access.yml").write_text(block, "utf-8")  # read by a test of its own: the reports have no rights
            else:
                assert {"default", "files"} == set(data), f"{name}: an example this test does not run"
                (reports / "datasources.yml").write_text(block, "utf-8")
        for block in blocks(text, "json"):
            (reports / "dashboards" / f"{name.rsplit('/')[-1]}.json").write_text(block, "utf-8")
    assert set(found) == {"orders", "visits", "sales", "late-orders", "sales-kpi", "revenue", "refunds"}
    return root


def test_the_examples_pass_the_loop_the_first_time(project, monkeypatch, capsys):
    monkeypatch.chdir(project)
    period = ["-p", f"start={date.today() - timedelta(days=30)}", "-p", f"end={date.today()}"]
    assert cli.main(["validate", "reports", "--strict"]) == 0, capsys.readouterr().err
    assert "warn" not in capsys.readouterr().err
    assert cli.main(["check", "reports", *period]) == 0, capsys.readouterr().err
    assert cli.main(["test", "reports", *period]) == 0, capsys.readouterr()
    assert cli.main(["export", "revenue", "--reports", "reports", "--format", "csv", "-o", "revenue.csv", *period]) == 0
    assert (project / "revenue.csv").read_text("utf-8").count("\n") > 3


def test_the_example_of_access_yml_loads(project):
    rules = access.load(project)
    assert not rules.undefined(["finance"]) and not rules.undefined_values(["regions"])


def test_every_chart_of_the_example_dashboard_has_figures(project, monkeypatch):
    monkeypatch.chdir(project)
    ws = Workspace.open("reports", None)
    (board,), errors = dashboards.load_dir("reports/dashboards")
    panels = dashboard_figures.panels(board, ws, None, dashboard_figures.Reads())
    assert not errors and len(panels) == 3 and all(p.rows and not p.failed for p in panels)


# --- yamlboard assistant ---------------------------------------------------------------------------------------------

def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text("utf-8") for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("tool", assistant.TOOLS)
def test_it_writes_the_same_text_for_each_tool(tool, tmp_path, capsys):
    assert cli.main(["assistant", str(tmp_path), "--for", tool]) == 0
    folder = f"{assistant.TOOLS[tool]}/yamlboard/"
    assert {k.removeprefix(folder): v for k, v in tree(tmp_path).items() if not k.endswith(assistant.RECORD)} == FILES
    assert f"wrote   {tmp_path / folder / 'SKILL.md'}" in capsys.readouterr().out


def test_a_changed_file_is_kept_and_an_older_text_is_updated(tmp_path, monkeypatch, capsys):
    target = tmp_path / ".claude/skills/yamlboard"
    monkeypatch.setattr(assistant, "files", lambda: {n: f"older\n{t}" for n, t in FILES.items()})
    assert assistant.main(str(tmp_path), ["claude"]) == 0
    monkeypatch.undo()
    (target / "references/report.md").write_text("mine", "utf-8")
    crlf = (target / "references/check.md").read_text("utf-8").replace("\n", "\r\n").encode()
    (target / "references/check.md").write_bytes(crlf)  # a checkout on Windows: not a change
    capsys.readouterr()
    for _ in range(2):  # the second run keeps it too
        assert assistant.main(str(tmp_path), ["claude"]) == 0
        assert f"kept    {target / 'references/report.md'}" in capsys.readouterr().out
        now = tree(target)
        now.pop(assistant.RECORD)
        assert now == {**FILES, "references/report.md": "mine"}


def test_running_it_again_writes_nothing(tmp_path, capsys):
    assert assistant.main(str(tmp_path), ["codex"]) == 0
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    capsys.readouterr()
    assert assistant.main(str(tmp_path), ["codex"]) == 0
    assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")} == before
    out = capsys.readouterr().out
    assert "wrote" not in out and out.count("same ") == len(FILES)


@pytest.mark.parametrize("record", [None, "[]", "{bad", '{"files": {"SKILL.md": 1}}'])
def test_a_file_that_is_not_its_own_is_kept(record, tmp_path):
    target = tmp_path / ".claude/skills/yamlboard"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("theirs", "utf-8")
    if record:
        (target / assistant.RECORD).write_text(record, "utf-8")
    assert assistant.main(str(tmp_path), ["claude"]) == 0
    assert (target / "SKILL.md").read_text("utf-8") == "theirs"


def test_the_projects_own_instructions_are_not_touched(tmp_path):
    for name in ("AGENTS.md", "CLAUDE.md"):
        (tmp_path / name).write_text("mine", "utf-8")
    assert init_cmd.init(str(tmp_path), list(assistant.TOOLS)) == 0
    assert (tmp_path / "AGENTS.md").read_text("utf-8") == (tmp_path / "CLAUDE.md").read_text("utf-8") == "mine"


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need a privilege on Windows")
def test_a_linked_file_is_not_written_through(tmp_path):
    (tmp_path / "elsewhere.md").write_text("theirs", "utf-8")
    target = tmp_path / ".claude/skills/yamlboard"
    target.mkdir(parents=True)
    (target / "SKILL.md").symlink_to(tmp_path / "elsewhere.md")
    assert assistant.main(str(tmp_path), ["claude"]) == 0
    assert (target / "SKILL.md").is_symlink() and (tmp_path / "elsewhere.md").read_text("utf-8") == "theirs"


def test_a_folder_that_is_none_writes_nothing(tmp_path, capsys):
    assert assistant.main(str(tmp_path / "none"), ["claude"]) == 1 and not (tmp_path / "none").exists()
    (tmp_path / ".github").write_text("mine", "utf-8")
    assert cli.main(["assistant", str(tmp_path), "--for", "claude", "--for", "copilot"]) == 1
    assert tree(tmp_path) == {".github": "mine"} and "not a folder" in capsys.readouterr().err
    assert cli.main(["init", str(tmp_path), "--for", "copilot"]) == 1 and tree(tmp_path) == {".github": "mine"}


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need a privilege on Windows")
def test_a_linked_folder_is_followed_inside_the_project_only(tmp_path, capsys):
    project, other = tmp_path / "proj", tmp_path / "else"
    project.mkdir(), other.mkdir()
    (project / ".claude").symlink_to(other)
    assert cli.main(["assistant", str(project), "--for", "claude"]) == 1
    assert "leads out of the project" in capsys.readouterr().err and not list(other.iterdir())
    assert cli.main(["init", str(project), "--for", "claude"]) == 1 and [p.name for p in project.iterdir()] == [".claude"]
    (project / ".claude").unlink()
    (project / ".shared").mkdir()
    (project / ".claude").symlink_to(project / ".shared")
    assert cli.main(["assistant", str(project), "--for", "claude"]) == 0
    assert (project / ".shared/skills/yamlboard/SKILL.md").is_file()
    (tmp_path / "linked").symlink_to(project)  # the project itself may be reached through a link
    assert cli.main(["assistant", str(tmp_path / "linked"), "--for", "codex"]) == 0


def test_a_failure_halfway_says_what_is_written(tmp_path, monkeypatch, capsys):
    put, calls = assistant._put, []

    def full(path, text):
        calls.append(path)
        if len(calls) == 3:
            raise OSError("No space left on device")
        put(path, text)

    monkeypatch.setattr(assistant, "_put", full)
    assert cli.main(["init", str(tmp_path / "p"), "--for", "claude"]) == 1
    out = capsys.readouterr()
    assert out.out.count(".claude") == 2 and "Next:" not in out.out
    assert "No space left" in out.err and "the project is written" in out.err
    monkeypatch.undo()
    assert cli.main(["assistant", str(tmp_path / "p"), "--for", "claude"]) == 0  # and the next run finishes it
    assert capsys.readouterr().out.count("wrote") == len(FILES) - 2


def test_init_writes_them_and_the_project_still_passes(tmp_path, capsys):
    assert cli.main(["init", str(tmp_path / "p"), "--for", "claude", "--for", "genie"]) == 0
    assert "yamlboard run" in capsys.readouterr().out.split("Next:")[1]
    assert (tmp_path / "p/.claude/skills/yamlboard/SKILL.md").is_file()
    assert (tmp_path / "p/.assistant/skills/yamlboard/SKILL.md").is_file()
    assert cli.main(["validate", str(tmp_path / "p"), "--strict"]) == 0


def test_a_tool_must_be_named(capsys):
    with pytest.raises(SystemExit):
        cli.main(["assistant"])
    with pytest.raises(SystemExit):
        cli.main(["assistant", "--for", "abacus"])
    assert "copilot" in capsys.readouterr().err


def test_the_record_says_what_it_is(tmp_path):
    assistant.main(str(tmp_path), ["kiro"])
    record = json.loads((tmp_path / ".kiro/skills/yamlboard" / assistant.RECORD).read_text("utf-8"))
    assert set(record["files"]) == set(FILES)


def test_the_tools_and_the_keys_it_names_exist():
    from yamlboard import answers
    from yamlboard.mcp_server import Folder

    check = TEXTS["references/check.md"]
    in_json = check.partition("## In JSON")[2].partition("\n## ")[0]
    assert {"file", "line", "key", "allowed", "message"} <= set(answers.SCHEMA["properties"]["problems"]["items"]["properties"])
    assert all(f"`{k}`" in in_json for k in ("ok", "problems", "file", "line", "key", "allowed", "message"))
    tools = check.partition("## With the MCP server")[2].partition("\n## ")[0]
    named = {n for n in re.findall(r"`(\w+)`", tools) if re.match(r"(list|read|check|report)_", n)}
    assert named == {"list_reports", "report_schema", "read_report", "check_draft", "check_report"}
    assert all(callable(getattr(Folder, n)) for n in named)
