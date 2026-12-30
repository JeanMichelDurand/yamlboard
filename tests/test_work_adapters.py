"""``examples/work-adapters``: each tool's data, made up, turned into the model of ``examples/work``: the same columns and
types as its sample, the figures its reports then show, and the cases each tool has of its own."""

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine, text

from tests.conftest import db_url
from tests.test_api_sources import server  # noqa: F401  (a fixture)
from tests.test_work_pack import by, fresh, rows  # noqa: F401  (fresh is a fixture)
from yamlboard import cli, sources
from yamlboard import query as q
from yamlboard import snippets as sn
from yamlboard.engine import Workspace, run

EXAMPLES = Path(__file__).parents[1] / "examples"
ADAPTERS = EXAMPLES / "work-adapters"
MODEL = ("tickets", "status_changes", "time_logged", "people")
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def ago(days=0, hours=0) -> datetime:
    return NOW - timedelta(days=days, hours=hours)


def pack(folder: Path, tool: str) -> Path:
    """The pack with a tool's adapter over it, as the how-to says to copy it."""
    out = Path(shutil.copytree(EXAMPLES / "work", folder / "reports"))
    return Path(shutil.copytree(ADAPTERS / tool, out, dirs_exist_ok=True))


def read(folder: Path, sql: str) -> list[dict]:
    """The rows of ``sql``, which may call the folder's snippets, on its shared sources."""
    ws = Workspace.open(folder)
    assert not ws.errors, ws.errors
    r = ws.reports["work_progress"]
    df = run(sources.engine_at(q.place(r, ws.url(r), {})), q.Statement(sn.expand(sql, sn.shared(folder)), {}))
    return df.astype(object).where(df.notna(), None).to_dict("records")


def model(folder: Path) -> dict[str, list[tuple]]:
    """The columns of each table of the model, and their types."""
    return {name: [(c["column_name"], c["column_type"]) for c in read(folder, f"describe {{{{ snippet('{name}') }}}}")]
            for name in MODEL}


def tickets(folder: Path) -> dict[str, dict]:
    return {t["key"]: t for t in read(folder, "{{ snippet('tickets') }}")}


@pytest.mark.parametrize("tool", sorted(p.name for p in ADAPTERS.iterdir() if p.is_dir()))
def test_an_adapter_loads_without_its_tool(tool, tmp_path, capsys):
    assert cli.main(["validate", str(pack(tmp_path, tool))]) == 0, capsys.readouterr()


# --- a database ----------------------------------------------------------------------------------------------------

TABLES = """
create table project (id integer primary key, name varchar(50));
create table app_user (id integer primary key, name varchar(50));
create table issue (id integer primary key, issue_key varchar(20), title varchar(100), project_id integer, team varchar(50),
  kind varchar(20), priority varchar(20), status varchar(30), assignee_id integer, reporter_id integer, created_at timestamp,
  closed_at timestamp, updated_at timestamp, first_reply_at timestamp, planned_start date, due_date date,
  estimate_hours numeric(8, 2), parent_id integer);
create table issue_status_history (issue_id integer, changed_at timestamp, old_status varchar(30), new_status varchar(30));
create table time_entry (issue_id integer, spent_on date, hours numeric(8, 2), user_id integer);
insert into project values (1, 'Support'), (2, 'Website');
insert into app_user values (1, 'Ana'), (2, 'Bo');
"""


@pytest.fixture(params=["duckdb", pytest.param("postgres", marks=pytest.mark.db("postgres"))])
def database(request, tmp_path):
    """The pack on a database that holds the template's tables, with four issues in the window and one before it."""
    schema = "yb_work_pack"
    if request.param == "duckdb":
        url, shown = f"duckdb:///{tmp_path}/tracker.duckdb", f"duckdb:///{tmp_path}/tracker.duckdb?access_mode=read_only"
    else:
        url = shown = f"{db_url('postgres')}{'&' if '?' in db_url('postgres') else '?'}options=-csearch_path%3D{schema}"
    engine = create_engine(url)
    naive = {"tzinfo": None}

    def at(**kw):
        return ago(**kw).replace(**naive)

    issues = [  # id, key, project, team, kind, priority, status, assignee, created, closed, updated, reply, start, due, estimate
        (1, "S-1", 1, "Desk", "Billing", "High", "Closed", 1, at(days=20), at(days=19), at(days=19), at(days=20, hours=-2), None, None, None),
        (2, "S-2", 1, None, "Access", "Low", "Waiting for customer", 2, at(days=300), None, at(days=290), None, None, None, None),
        (3, "W-1", 2, "Web", "Story", "High", "Closed", 1, at(days=30), at(days=10), at(days=10), None, at(days=29).date(), at(days=12).date(), 40),
        (4, "W-2", 2, "Web", "Story", None, "New", None, at(days=3), None, at(days=3), None, None, None, 8),
        (5, "W-0", 2, "Web", "Story", "High", "Closed", 1, at(days=400), at(days=390), at(days=390), None, None, None, 5)]
    history = [(1, at(days=20), None, "New"), (1, at(days=20, hours=-1), "New", "In progress"), (1, at(days=19), "In progress", "Closed"),
               (3, at(days=28), "New", "In progress"), (3, at(days=20), "In progress", "In review"), (3, at(days=15), "In review", "Resolved"),
               (3, at(days=14), "Resolved", "In progress"), (3, at(days=10), "In progress", "Closed"), (5, at(days=395), "New", "Closed")]
    with engine.begin() as con:
        if request.param == "postgres":
            con.execute(text(f"drop schema if exists {schema} cascade"))
            con.execute(text(f"create schema {schema}"))
        for statement in filter(str.strip, TABLES.split(";")):
            con.execute(text(statement))
        for i, key, project, team, kind, priority, status, who, *when in issues:
            con.execute(text("insert into issue values (:i, :key, 'T', :project, :team, :kind, :priority, :status, :who, 2, "
                             ":created, :closed, :updated, :reply, :start, :due, :estimate, null)"),
                        {"i": i, "key": key, "project": project, "team": team, "kind": kind, "priority": priority,
                         "status": status, "who": who, **dict(zip(("created", "closed", "updated", "reply", "start", "due", "estimate"),
                                                                 when, strict=True))})
        for row in history:
            con.execute(text("insert into issue_status_history values (:a, :b, :c, :d)"), dict(zip("abcd", row, strict=True)))
        for row in [(3, at(days=25).date(), 30, 1), (3, at(days=11).date(), 15.5, 2), (5, at(days=395).date(), 9, 1)]:
            con.execute(text("insert into time_entry values (:a, :b, :c, :d)"), dict(zip("abcd", row, strict=True)))
    engine.dispose()
    out = pack(tmp_path, "sql")
    (out / "datasources.yml").write_text(yaml.safe_dump({"default": shown}))
    yield out
    if request.param == "postgres":
        engine = create_engine(url)
        with engine.begin() as con:
            con.execute(text(f"drop schema {schema} cascade"))
        engine.dispose()


def test_a_database_gives_the_model(database, capsys):
    assert model(database) == model(EXAMPLES / "work")
    found = tickets(database)
    assert set(found) == {"S-1", "S-2", "W-1", "W-2"}   # open for long, or changed in the window; not W-0
    assert {k: t["status_group"] for k, t in found.items()} == {"S-1": "Done", "S-2": "In progress", "W-1": "Done", "W-2": "To do"}
    assert cli.main(["test", str(database)]) == 0, capsys.readouterr()


def test_the_reports_on_a_database(database):
    cycle = {r["project"]: (r["tickets"], r["median_days"]) for r in rows("work_cycle_time", database)}
    assert cycle == {"Support": (1, 1.0), "Website": (1, 18.0)}   # 23 h; from the first start to the last end, reopened between
    assert by(rows("support_reopened", database), "key", value="times_reopened") == {"S-1": 0, "W-1": 1}
    assert by(rows("work_time", database), "key", value="logged_estimated") == {"W-1": 45.5, "W-2": 0}
    assert [r["key"] for r in rows("support_unanswered", database)] == ["S-2"]
    answers = {r["priority"]: r["answer_median"] for r in rows("support_times", database) if r["project"] == "Support"}
    assert answers == {"High": 2.0}   # S-2 was created before the period


# --- GitHub --------------------------------------------------------------------------------------------------------

def issue(number, *, labels=(), closed=None, created=10, assignee=None, pull=False, **over) -> dict:
    """An issue as GitHub's API answers it, the keys that the adapter reads and a few others."""
    return {"id": 900 + number, "number": number, "title": f"Issue {number}", "state": "closed" if closed is not None else "open",
            "created_at": iso(days=created), "closed_at": None if closed is None else iso(days=closed), "user": {"login": "gil", "type": "User"},
            "assignee": assignee and {"login": assignee}, "labels": [{"id": 1, "name": n, "color": "ff0000"} for n in labels],
            "milestone": None, "html_url": f"https://github.com/acme/shop/issues/{number}", "comments": 0,
            **({"pull_request": {"url": f"https://api.github.com/repos/acme/shop/pulls/{number}"}} if pull else {}), **over}


def iso(**kw) -> str:
    return ago(**kw).strftime("%Y-%m-%dT%H:%M:%SZ")


def event(number, kind, days, label=None) -> dict:
    return {"id": number * 100 + int(days * 10), "event": kind, "created_at": iso(days=days), "issue": {"number": number},
            **({"label": {"name": label}} if label else {})}


def comment(number, login, hours, association="NONE", kind="User") -> dict:
    return {"id": 1, "issue_url": f"https://api.github.com/repos/acme/shop/issues/{number}", "created_at": iso(days=10, hours=-hours),
            "user": {"login": login, "type": kind}, "author_association": association}


@pytest.fixture
def github(server, tmp_path, monkeypatch):  # noqa: F811
    """The pack on a stand-in for GitHub's API, which gives its lists two rows a page."""
    old = issue(1, created=400, labels=["bug", "priority: High"])                       # open, untouched for long
    issues = [issue(2, closed=4, labels=["in progress", "bug", "priority: High"], assignee="ana"),
              issue(3, labels=["in progress", "enhancement"], assignee="bo", milestone={"due_on": iso(days=-3)}),
              issue(4, labels=["priority: Low", "question"], parent_issue_url="https://api.github.com/repos/acme/shop/issues/3"),
              issue(5, closed=1, pull=True), issue(6)]
    lists = {
        "/repos/acme/shop/issues": lambda c: [old, *(i for i in issues if i["state"] == "open")] if c.query["state"] == "open" else issues,
        "/repos/acme/shop/issues/events": lambda c: [
            event(2, "labeled", 9, "in progress"), event(2, "closed", 7), event(2, "reopened", 6), event(2, "closed", 4),
            event(3, "labeled", 5, "in progress"), event(3, "labeled", 8, "enhancement"), event(4, "assigned", 5), event(5, "closed", 1)],
        "/repos/acme/shop/issues/comments": lambda c: [
            comment(2, "gil", 1, "MEMBER"), comment(2, "ci", 2, "MEMBER", "Bot"), comment(2, "passer", 3), comment(2, "ana", 5, "MEMBER"),
            comment(2, "bo", 9, "OWNER"), comment(4, "passer", 4)]}

    def answer(call):
        path = call.path
        page, all_rows = int(call.query.get("page", 1)), lists[path](call)
        more = {"Link": f'<{server.address}{path}?{"&".join(f"{k}={v}" for k, v in call.query.items() if k != "page")}&page={page + 1}>; '
                        'rel="next"'} if page * 2 < len(all_rows) else {}
        return 200, more, all_rows[2 * page - 2:2 * page]

    server.answer = answer
    monkeypatch.setenv("GITHUB_TOKEN", "a-token-of-the-tests")
    out = pack(tmp_path, "github")
    ds = (out / "datasources.yml").read_text("utf-8")
    (out / "datasources.yml").write_text(ds.replace("https://api.github.com", server.address), "utf-8")
    shared = (out / "snippets" / "sources.yml").read_text("utf-8")
    (out / "snippets" / "sources.yml").write_text(shared.replace("OWNER/REPOSITORY", "acme/shop"), "utf-8")
    return out


def test_github_gives_the_model(github, capsys):
    assert model(github) == model(EXAMPLES / "work")
    found = tickets(github)
    assert set(found) == {"#1", "#2", "#3", "#4", "#6"}   # not the pull request; #1 from the open ones, each once
    assert {k: (t["status_group"], t["type"], t["priority"]) for k, t in found.items()} == {
        "#1": ("To do", "bug", "High"), "#2": ("Done", "bug", "High"), "#3": ("In progress", "enhancement", None),
        "#4": ("To do", "question", "Low"), "#6": ("To do", None, None)}
    assert {t["project"] for t in found.values()} == {"acme/shop"} and found["#4"]["parent"] == "3"
    assert str(found["#3"]["due"])[:10] == iso(days=-3)[:10]
    assert cli.main(["test", str(github)]) == 0, capsys.readouterr()


def test_the_first_answer_on_github_is_a_member_s(github):
    """Not the author's own comment, a bot's, nor a passer-by's."""
    answered = {k: t["first_answered"] for k, t in tickets(github).items() if t["first_answered"] is not None}
    assert list(answered) == ["#2"]
    assert [r["answer_median"] for r in rows("support_times", github) if r["answered"]] == [5.0]


def test_the_reports_on_github(github):
    assert [(r["tickets"], r["median_days"]) for r in rows("work_cycle_time", github)] == [(1, 5.0)]
    assert by(rows("support_reopened", github), "key", value="times_reopened") == {"#2": 1}
    assert [r["key"] for r in rows("work_late", github)] == ["#3"]
    assert by(rows("support_open", github), "key").keys() == {"#1", "#3", "#4", "#6"}


def test_a_dashboard_s_reports_ask_github_once(github, server):  # noqa: F811
    for rid in Workspace.open(github).reports:
        rows(rid, github)
    assert len(server.calls) == 2 + 3 + 4 + 3   # two rows a page: 4 open issues, 5 changed, 8 events, 6 comments
