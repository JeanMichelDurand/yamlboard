"""``examples/work-adapters``: each tool's data, made up, turned into the model of ``examples/work``: the same columns and
types as its sample, the figures its reports then show, and the cases each tool has of its own."""

import contextlib
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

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


@pytest.fixture(autouse=True)
def now(fresh, monkeypatch):  # noqa: F811
    """``NOW``, read again for each test: the file may have been imported on the day before."""
    monkeypatch.setattr(f"{__name__}.NOW", datetime.now(timezone.utc).replace(microsecond=0))


def ago(days=0, hours=0) -> datetime:
    return NOW - timedelta(days=days, hours=hours)


def pack(folder: Path, *tools: str) -> Path:
    """The pack with a tool's adapter over it, as the how-to says to copy it."""
    out = Path(shutil.copytree(EXAMPLES / "work", folder / "reports"))
    for tool in tools:
        shutil.copytree(ADAPTERS / tool, out, dirs_exist_ok=True)
    return out


def read(folder: Path, sql: str) -> list[dict]:
    """The rows of ``sql``, which may call the folder's snippets, on its shared sources."""
    ws = Workspace.open(folder)
    assert not ws.errors, ws.errors
    r = ws.reports["work_progress"]
    df = run(sources.engine_at(q.place(r, ws.url(r), {})), q.Statement(sn.expand(sql, sn.shared(folder)), {}))
    return df.astype(object).where(df.notna(), None).to_dict("records")


def model(folder: Path) -> dict[str, list[tuple]]:
    """The columns of each table of the model, and their types. Oracle gives names in capitals, which DuckDB reads alike."""
    return {name: [(c["column_name"].lower(), c["column_type"]) for c in read(folder, f"describe {{{{ snippet('{name}') }}}}")
                   if c["column_name"] != "first_answer"]   # the one that may be left out
            for name in MODEL}


def tickets(folder: Path) -> dict[str, dict]:
    return {t["key"]: t for t in read(folder, "{{ snippet('tickets') }}")}


@pytest.mark.parametrize("tool", sorted(p.name for p in ADAPTERS.iterdir() if p.is_dir()))
def test_an_adapter_loads_without_its_tool(tool, tmp_path, capsys):
    assert cli.main(["validate", str(pack(tmp_path, *(["sql"] if tool.startswith("sql-") else []), tool))]) == 0, capsys.readouterr()


# --- a database ----------------------------------------------------------------------------------------------------

TABLES = """
create table project (id integer primary key, name varchar(50));
create table app_user (id integer primary key, name varchar(50));
create table issue (id integer primary key, issue_key varchar(20), title varchar(100), project_id integer, team varchar(50),
  kind varchar(20), priority varchar(20), status varchar(30), assignee_id integer, reporter_id integer, created_at {time},
  closed_at {time}, updated_at {time}, first_reply_at {time}, planned_start date, due_date date,
  estimate_hours numeric(8, 2), parent_id integer);
create table issue_status_history (issue_id integer, changed_at {time}, old_status varchar(30), new_status varchar(30));
create table time_entry (issue_id integer, spent_on date, hours numeric(8, 2), user_id integer);
insert into project values (1, 'Support');
insert into project values (2, 'Website');
insert into app_user values (1, 'Ana');
insert into app_user values (2, 'Bo')
"""
SERVERS = {"postgres": (), "oracle": ("sql-oracle",), "mariadb": ("sql-mysql",)}  # and the adapters copied over `sql`


def drop(engine) -> None:
    for table in ("time_entry", "issue_status_history", "issue", "app_user", "project"):
        with contextlib.suppress(DBAPIError), engine.begin() as con:
            con.execute(text(f"drop table {table}"))


@pytest.fixture(params=["duckdb", *(pytest.param(name, marks=pytest.mark.db(name)) for name in SERVERS)])
def database(request, tmp_path):
    """The pack on a database that holds the template's tables, with four issues in the window and one before it."""
    on_file = request.param == "duckdb"
    url = f"duckdb:///{tmp_path}/tracker.duckdb" if on_file else db_url(request.param)
    engine = create_engine(url)

    def at(**kw):
        return ago(**kw).replace(tzinfo=None)

    issues = [  # id, key, project, team, kind, priority, status, assignee, created, closed, updated, reply, start, due, estimate
        (1, "S-1", 1, "Desk", "Billing", "High", "Closed", 1, at(days=20), at(days=19), at(days=19), at(days=20, hours=-2), None, None, None),
        (2, "S-2", 1, None, "Access", "Low", "Waiting for customer", 2, at(days=300), None, at(days=290), None, None, None, None),
        (3, "W-1", 2, "Web", "Story", "High", "Closed", 1, at(days=30), at(days=10), at(days=10), None, at(days=29).date(), at(days=12).date(), 40),
        (4, "W-2", 2, "Web", "Story", None, "New", None, at(days=3), None, at(days=3), None, None, None, 8),
        (5, "W-0", 2, "Web", "Story", "High", "Closed", 1, at(days=400), at(days=390), at(days=390), None, None, None, 5)]
    history = [(1, at(days=20), None, "New"), (1, at(days=20, hours=-1), "New", "In progress"), (1, at(days=19), "In progress", "Closed"),
               (3, at(days=28), "New", "In progress"), (3, at(days=20), "In progress", "In review"), (3, at(days=15), "In review", "Resolved"),
               (3, at(days=14), "Resolved", "In progress"), (3, at(days=10), "In progress", "Closed"), (5, at(days=395), "New", "Closed")]
    names = ("i", "k", "project", "team", "kind", "priority", "status", "who", "created", "closed", "updated", "reply", "starts", "due", "estimate")
    drop(engine)
    with engine.begin() as con:
        for statement in TABLES.replace("{time}", "datetime" if request.param == "mariadb" else "timestamp").split(";"):
            con.execute(text(statement))
        for row in issues:
            con.execute(text("insert into issue values (:i, :k, 'T', :project, :team, :kind, :priority, :status, :who, 2, "
                             ":created, :closed, :updated, :reply, :starts, :due, :estimate, null)"), dict(zip(names, row, strict=True)))
        for row in history:
            con.execute(text("insert into issue_status_history values (:a, :b, :c, :d)"), dict(zip("abcd", row, strict=True)))
        for row in [(3, at(days=25).date(), 30, 1), (3, at(days=11).date(), 15.5, 2), (5, at(days=395).date(), 9, 1)]:
            con.execute(text("insert into time_entry values (:a, :b, :c, :d)"), dict(zip("abcd", row, strict=True)))
    engine.dispose()
    out = pack(tmp_path, "sql", *SERVERS.get(request.param, ()))
    (out / "datasources.yml").write_text(yaml.safe_dump({"default": f"{url}?access_mode=read_only" if on_file else url}))
    yield out
    if not on_file:
        drop(engine)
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


PARIS = {  # the how-to's table, step 3: ten o'clock in Paris, in winter and in summer
    "postgres": "select (created_at at time zone 'Europe/Paris') at time zone 'UTC' from (select cast(:t as timestamp) as created_at) x",
    "oracle": "select cast(from_tz(cast(created_at as timestamp), 'Europe/Paris') at time zone 'UTC' as timestamp) from "
              "(select to_date(:t, 'YYYY-MM-DD HH24:MI:SS') as created_at from dual) x",
    "mariadb": "select convert_tz(created_at, 'Europe/Paris', 'UTC') from (select cast(:t as datetime) as created_at) x"}


@pytest.mark.parametrize("name", [pytest.param(name, marks=pytest.mark.db(name)) for name in PARIS])
def test_the_page_s_conversions_to_utc(name):
    page = (EXAMPLES.parent / "docs" / "how-to" / "work-pack-adapter.md").read_text("utf-8")
    assert re.search(r"select (.*) from \(?\(select", PARIS[name])[1] in page
    engine = create_engine(db_url(name))
    with engine.connect() as con:
        for t, hour in (("2026-01-15 10:00:00", 9), ("2026-07-15 10:00:00", 8)):
            found = con.execute(text(PARIS[name]), {"t": t}).scalar()
            if found is None and name == "mariadb":     # the page says it: convert_tz knows no zone there
                pytest.skip("this MariaDB has no time zone tables: mariadb-tzinfo-to-sql /usr/share/zoneinfo | mariadb mysql")
            assert found.hour == hour
    engine.dispose()


def test_the_page_s_whole_example(tmp_path, capsys):
    """An unknown schema: codes, a deleted ticket, custom fields and a history as rows, seconds since 1970, minutes."""
    page = (EXAMPLES.parent / "docs" / "how-to" / "work-pack-adapter.md").read_text("utf-8")
    files = dict(re.findall(r"`snippets/([a-z_.]+)`:\n\n```\w+\n(.*?)```", page, re.DOTALL))
    assert set(files) == {"sources.yml", "tickets.sql", "status_changes.sql", "time_logged.sql"}

    def ts(days, hours=0):
        return int(ago(days=days, hours=hours).timestamp())

    engine = create_engine(f"duckdb:///{tmp_path}/unknown.duckdb")
    with engine.begin() as con:
        for statement in f"""
            create table tk_queue as select * from (values (1, 'Help desk')) t(id, label);
            create table tk_status as select * from (values ('N', 'New'), ('D', 'Doing'), ('P', 'Pending'), ('S', 'Solved')) t(code, label);
            create table tk_prio as select * from (values (1, 'High'), (3, 'Low')) t(code, label);
            create table usr as select * from (values (7, 'Fay')) t(id, full_name);
            create table tk as select * from (values
              (1, 'T1', 'Solved once', 1, 'ask', 1, 'S', 7, 'Gil', {ts(9)}, {ts(5)}, {ts(5)}, 0),
              (2, 'T2', 'Waits', 1, 'bug', 3, 'P', null, 'Hal', {ts(8)}, null, {ts(2)}, 0),
              (3, 'T3', 'Deleted', 1, 'bug', 3, 'N', null, 'Hal', {ts(8)}, null, {ts(2)}, 1),
              (4, 'T4', 'Long ago', 1, 'bug', null, 'S', null, 'Hal', {ts(900)}, {ts(800)}, {ts(800)}, 0),
              (5, 'T5', 'New one', 1, 'ask', null, 'N', null, 'Gil', {ts(0)}, null, {ts(0)}, 0)
            ) t(id, ref, summary, queue_id, kind, prio, st, owner_id, opened_by, opened_ts, closed_ts, updated_ts, is_deleted);
            create table tk_custom as select * from (values (1, 'due_date', '{ago(days=6).date()}'), (1, 'estimate_min', '90'),
              (2, 'due_date', 'soon')) t(tk_id, fld, val);
            create table tk_log as select * from (values (1, {ts(8)}, 'st', 'N', 'D'), (1, {ts(7)}, 'prio', '3', '1'), (1, {ts(7)}, 'st', 'D', 'P'),
              (1, {ts(5)}, 'st', 'P', 'S'), (2, {ts(3)}, 'st', 'N', 'P')) t(tk_id, ts, fld, old_val, new_val);
            create table tk_work as select * from (values (1, date '{ago(days=7).date()}', 75, 'Fay')) t(tk_id, work_day, minutes, person)
        """.split(";"):
            con.execute(text(statement.replace(":", "\\:")))
    engine.dispose()
    out = pack(tmp_path, "sql")
    (out / "datasources.yml").write_text(yaml.safe_dump({"default": f"duckdb:///{tmp_path}/unknown.duckdb?access_mode=read_only"}))
    for name, content in files.items():
        (out / "snippets" / name).write_text(content, "utf-8")
    groups = out / "snippets" / "status_group.sql"
    groups.write_text(groups.read_text("utf-8").replace("'In progress', 'In review', 'Waiting for customer'", "'Doing', 'Pending'")
                      .replace("'Closed', 'Resolved', 'Rejected'", "'Solved'"), "utf-8")
    assert [c for c, _ in model(out)["tickets"]] == [c for c, _ in model(EXAMPLES / "work")["tickets"]]
    assert {k: (t["status_group"], t["priority"], t["estimate_hours"]) for k, t in tickets(out).items()} == {
        "T1": ("Done", "High", 1.5), "T2": ("In progress", "Low", None), "T5": ("To do", None, None)}
    assert cli.main(["test", str(out)]) == 0, capsys.readouterr()
    checks = {r["what"]: r["found"] for r in rows("work_check", out)}
    assert checks["Tickets"] == 3 and checks["Hours since the last ticket was created"] == 0
    assert checks["Tickets with due"] == 1 and checks["Changes of status"] == 3   # "soon" is no date; doing to pending is no change
    assert [(r["tickets"], r["median_days"]) for r in rows("work_cycle_time", out)] == [(1, 3.0)]
    assert by(rows("work_time", out), "key", value="logged_estimated") == {"T1": 1.25}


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


def comment(number, login, hours, association="NONE", kind="User", days=10) -> dict:
    return {"id": 1, "issue_url": f"https://api.github.com/repos/acme/shop/issues/{number}", "created_at": iso(days=days, hours=-hours),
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
        assert call.query.get("since", iso(days=180)[:10] + "T00:00:00Z") == iso(days=180)[:10] + "T00:00:00Z"
        page, all_rows = int(call.query.get("page", 1)), lists[path](call)
        more = {"Link": f'<{server.address}{path}?{"&".join(f"{k}={v}" for k, v in call.query.items() if k != "page")}&page={page + 1}>; '
                        'rel="next"'} if page * 2 < len(all_rows) else {}
        return 200, more, all_rows[2 * page - 2:2 * page]

    server.answer, server.lists, server.issues = answer, lists, issues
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


def test_an_issue_older_than_the_comments_read_is_not_called_unanswered(github, server):  # noqa: F811
    """GitHub gives the comments of the last 180 days: #1, open for 400, may have been answered before them."""
    found = rows("support_unanswered", github)
    assert [r["key"] for r in found] == ["#3", "#4", "#6"]   # a row is a ticket, and only that
    assert {r["waiting_hours"] for r in found} <= {240, 241}   # 241 when the clock passed an hour since NOW
    assert by(found, "priority") == {"None": 2, "Low": 1}
    assert [r["key"] for r in rows("support_answer_unknown", github)] == ["#1"]
    (github / "snippets" / "targets.sql").write_text("select 'High' as priority, 4 as first_answer_hours, 24 as resolution_hours", "utf-8")
    assert [r["key"] for r in rows("support_targets", github) if r["target"] == "First answer"] == ["#2"]   # #1 is not late

    # A member's comment in the 180 days says that it had an answer, not that this was the first
    comments = server.lists["/repos/acme/shop/issues/comments"](None)
    server.lists["/repos/acme/shop/issues/comments"] = lambda c: [*comments, comment(1, "ana", 0, "MEMBER", days=20)]
    sources.forget()
    one = tickets(github)["#1"]
    assert (one["first_answered"], one["first_answer"]) == (None, "Answered")
    assert [r["key"] for r in rows("support_unanswered", github)] == ["#3", "#4", "#6"] and rows("support_answer_unknown", github) == []
    assert cli.main(["test", str(github)]) == 0


def test_the_reports_on_github(github):
    assert [(r["tickets"], r["median_days"]) for r in rows("work_cycle_time", github)] == [(1, 5.0)]
    assert by(rows("support_reopened", github), "key", value="times_reopened") == {"#2": 1}
    assert [r["key"] for r in rows("work_late", github)] == ["#3"]
    assert by(rows("support_open", github), "key").keys() == {"#1", "#3", "#4", "#6"}


def test_a_dashboard_s_reports_ask_github_once(github, server):  # noqa: F811
    for rid in Workspace.open(github).reports:
        rows(rid, github)
    assert len(server.calls) == 2 + 3 + 4 + 3   # two rows a page: 4 open issues, 5 changed, 8 events, 6 comments


# --- ServiceNow ----------------------------------------------------------------------------------------------------

WHERE = "of the filter"   # the key of what a query looks at and the answer does not hold


def history(n, *states) -> list[dict]:
    """``states``: (name, days ago it started). Each record is written again when its state ends, the last one is not."""
    ends = [days for _, days in states[1:]] + [states[-1][1]]
    return [{WHERE: {"definition.name": "Incident State Duration", "sys_updated_on": kept(days=end)}, "sys_id": f"m{n}{i}", "id": f"s{n}",
             "value": name, "start": kept(days=days)} for i, ((name, days), end) in enumerate(zip(states, ends, strict=True))]


def sla(n, task, days, hours=0) -> dict:
    return {WHERE: {"sla.target": "response", "stage": "completed", "sys_updated_on": kept(days=days, hours=hours)}, "sys_id": f"a{n}",
            "task": f"s{task}", "end_time": kept(days=days, hours=hours)}


def kept_by(query: str, row: dict, midnight: str = "00:00:00") -> bool:
    """An encoded query as ServiceNow reads it: `^OR` joins the condition to the one before it, `^` a new one to all.
    ``midnight``: that of the time zone in which it counts days, in UTC."""
    every = []
    for part in query.split("^"):
        if part.startswith("ORDERBY"):
            continue
        name, op, value = re.fullmatch(r"(?:OR)?([a-z_.]+)(>=|=)(.*)", part).groups()
        if value == "javascript:gs.daysAgoStart(180)":
            value = f"{kept(days=180)[:10]} {midnight}"
        got = row[WHERE][name]      # a KeyError: a field that this stand-in does not know
        true = got >= value if op == ">=" else got == value
        if part.startswith("OR"):
            every[-1] = every[-1] or true
        else:
            every.append(true)
    return all(every)


def shown(value, name=None) -> dict:
    """A value as ``sysparm_display_value=all`` gives it. The one shown is in the account's language and zone: never read a time there."""
    return {"value": value or "", "display_value": name if name is not None else f"shown {value}" if value else ""}


def kept(**kw) -> str:
    return ago(**kw).strftime("%Y-%m-%d %H:%M:%S")


def incident(n, state, priority="3 - Moderate", opened=10, resolved=None, closed=None, **over) -> dict:
    return {WHERE: {"active": "false" if closed is not None else "true", "sys_updated_on": kept(days=closed if closed is not None else 0)},
            "sys_id": shown(f"s{n}"), "number": shown(f"INC{n}"), "short_description": shown(f"Incident {n}"), "state": shown("9", state),
            "priority": shown(priority[0], priority), "category": shown("network", "Network"), "assignment_group": shown("g1", "Desk"),
            "assigned_to": shown("u1", "Fay"), "caller_id": shown("u2", "Gil"), "opened_at": shown(kept(days=opened)),
            "resolved_at": shown(resolved is not None and kept(days=resolved)), "closed_at": shown(closed is not None and kept(days=closed)),
            "due_date": shown(""), "parent_incident": shown(""), **over}


@pytest.fixture
def servicenow(server, tmp_path, monkeypatch):  # noqa: F811
    """The pack on a stand-in for ServiceNow's Table API, which gives its lists two rows a page."""
    tables = {
        "incident": [incident(1, "Closed", "1 - Critical", resolved=6, closed=1), incident(2, "On Hold"),
                     incident(3, "New", assigned_to=shown(""), assignment_group=shown("")), incident(4, "Canceled", closed=7),
                     incident(5, "Resolved", resolved=2, due_date=shown(kept(days=3)))],
        "metric_instance": [*history(1, ("New", 10), ("In Progress", 9), ("On Hold", 8), ("Resolved", 7.5), ("In Progress", 7), ("Resolved", 6),
                                     ("Closed", 1)), *history(2, ("New", 10), ("On Hold", 4))],
        "task_sla": [sla(1, 1, 10, -3), sla(2, 1, 9)]}

    def answer(call):
        if call.path == "/oauth_token.do":
            return 200, {}, {"access_token": "a-token", "expires_in": 1799}
        tasks = {i["sys_id"]["value"]: i[WHERE] for i in tables["incident"]}
        found = []
        for row in tables[call.path.removeprefix("/api/now/table/")]:
            if "task" in row:
                row = row | {WHERE: row[WHERE] | {f"task.{k}": v for k, v in tasks[row["task"]].items()}}
            if kept_by(call.query["sysparm_query"], row, server.midnight):
                found.append({k: v for k, v in row.items() if k != WHERE})
        first, size = int(call.query["sysparm_offset"]), 2
        return 200, {"X-Total-Count": str(len(found))}, {"result": found[first:first + size]}

    server.answer, server.tables, server.midnight = answer, tables, "00:00:00"
    monkeypatch.setenv("SERVICENOW_CLIENT_ID", "an-id-of-the-tests")
    monkeypatch.setenv("SERVICENOW_CLIENT_SECRET", "a-secret-of-the-tests")
    out = pack(tmp_path, "servicenow")
    ds = (out / "datasources.yml").read_text("utf-8")
    (out / "datasources.yml").write_text(ds.replace("https://example.service-now.com", server.address), "utf-8")
    shared = (out / "snippets" / "sources.yml").read_text("utf-8")
    (out / "snippets" / "sources.yml").write_text(shared.replace("size: 1000", "size: 2"), "utf-8")
    return out


def test_servicenow_gives_the_model(servicenow, capsys):
    assert model(servicenow) == model(EXAMPLES / "work")
    found = tickets(servicenow)
    assert {k: (t["status"], t["status_group"], t["priority"]) for k, t in found.items()} == {
        "INC1": ("Closed", "Done", "1 - Critical"), "INC2": ("On Hold", "In progress", "3 - Moderate"),
        "INC3": ("New", "To do", "3 - Moderate"), "INC4": ("Canceled", "Done", "3 - Moderate"), "INC5": ("Resolved", "Done", "3 - Moderate")}
    assert str(found["INC1"]["resolved"])[:19] == kept(days=6) and str(found["INC4"]["resolved"])[:19] == kept(days=7)
    assert found["INC3"]["team"] is None and found["INC3"]["assignee"] is None and found["INC2"]["team"] == "Desk"
    assert cli.main(["test", str(servicenow)]) == 0, capsys.readouterr()


def test_the_reports_on_servicenow(servicenow):
    assert [(r["tickets"], r["not_known"], r["median_days"]) for r in rows("work_cycle_time", servicenow)] == [(1, 2, 3.0)]
    assert by(rows("support_reopened", servicenow), "key", value="times_reopened") == {"INC1": 1}
    assert {r["priority"]: r["answer_median"] for r in rows("support_times", servicenow) if r["answered"]} == {"1 - Critical": 3.0}
    assert {r["key"] for r in rows("support_unanswered", servicenow)} == {"INC2", "INC3"}
    looks = {r["what"] for r in rows("work_check", servicenow) if r["verdict"] == "Look"}
    assert looks == {'Priority "1 - Critical" without a target', 'Priority "3 - Moderate" without a target'}


def test_an_old_answer_of_an_open_incident_is_read(servicenow, server):  # noqa: F811
    """INC2 was answered 249 days ago, long before the days that the history is read from."""
    server.tables["incident"][1] = incident(2, "On Hold", opened=250)
    server.tables["incident"].append(incident(6, "Closed", opened=300, resolved=8, closed=1))
    server.tables["task_sla"] += [sla(3, 2, 249), sla(4, 6, 299)]
    assert {r["key"] for r in rows("support_unanswered", servicenow)} == {"INC3"}
    found = tickets(servicenow)
    assert str(found["INC2"]["first_answered"])[:19] == kept(days=249) and str(found["INC6"]["first_answered"])[:19] == kept(days=299)


def test_an_incident_whose_first_states_are_not_read_has_no_cycle_time(servicenow, server, capsys):  # noqa: F811
    """Its cycle time would start at the first state read, and its reopenings before it would be missing."""
    server.tables["incident"] += [
        incident(6, "Closed", opened=300, resolved=10, closed=1), incident(7, "Closed", opened=300, resolved=20, closed=2),
        incident(8, "In Progress", opened=300), incident(9, "Resolved", opened=300, resolved=5)]
    server.tables["metric_instance"] += [
        *history(6, ("New", 300), ("In Progress", 250), ("On Hold", 200), ("In Progress", 150), ("Resolved", 10), ("Closed", 1)),
        *history(7, ("New", 300), ("In Progress", 290), ("Resolved", 280), ("In Progress", 270), ("Resolved", 20), ("Closed", 2)),
        *history(8, ("New", 300), ("In Progress", 299)),                                                      # none is read
        *history(9, ("New", 300), ("In Progress", 100), ("Resolved", 5))]                                      # all are
    assert {r["key"]: str(r["first_state"])[:10] for r in rows("servicenow_history", servicenow)} == {
        "INC6": kept(days=200)[:10], "INC7": kept(days=270)[:10], "INC8": "None"}
    assert [(r["tickets"], r["not_known"], r["median_days"]) for r in rows("work_cycle_time", servicenow)] == [(2, 4, 49.0)]   # 3 and 95
    assert by(rows("support_reopened", servicenow), "key", value="times_reopened") == {"INC1": 1, "INC9": 0}
    assert cli.main(["test", str(servicenow)]) == 0, capsys.readouterr()   # an incident open for long is no error


def test_an_incident_opened_on_the_first_day_read_may_miss_its_first_states(servicenow, server):  # noqa: F811
    """Where the day starts at 8:00 UTC, the states that ended before that hour are not read."""
    server.midnight = "08:00:00"
    first = ago(days=180).replace(hour=1, minute=0, second=0)
    at = (NOW - first).total_seconds() / 86400      # days ago, 1:00 UTC on that day
    server.tables["incident"] += [incident(6, "Closed", opened=at, resolved=10, closed=1), incident(7, "Closed", opened=at, resolved=10, closed=1)]
    server.tables["metric_instance"] += [
        *history(6, ("New", at), ("In Progress", at - 2 / 24), ("On Hold", at - 4 / 24), ("In Progress", 100), ("Resolved", 10), ("Closed", 1)),
        *history(7, ("New", at), ("In Progress", 100), ("Resolved", 10), ("Closed", 1))]                       # all are read
    assert [r["key"] for r in rows("servicenow_history", servicenow)] == ["INC6"]


def test_without_the_metric_no_history_is_called_cut(servicenow, server):  # noqa: F811
    server.tables["incident"][1] = incident(2, "On Hold", opened=250)
    server.tables["metric_instance"].clear()
    assert rows("servicenow_history", servicenow) == [] and rows("support_reopened", servicenow) == []


# --- Jira ----------------------------------------------------------------------------------------------------------

STATUSES = {"1": ("À faire", "new"), "3": ("En cours", "indeterminate"), "4": ("Revue", "indeterminate"), "5": ("Fini", "done")}


def jira_time(**kw) -> str:
    """As Jira writes a time: in the account's zone, without a colon in it."""
    return ago(**kw).astimezone(timezone(timedelta(hours=1))).strftime("%Y-%m-%dT%H:%M:%S.000%z")


def jira_issue(n, status, moves=(), *, total=None, **fields) -> dict:
    """``moves``: (days ago, from, to). ``total``: the changes that Jira counts, when it gives fewer."""
    histories = [{"id": str(i), "created": jira_time(days=days), "items": [{"field": "assignee", "from": None, "to": "x"},
                  {"field": "status", "from": a, "fromString": STATUSES[a][0], "to": b, "toString": STATUSES[b][0]}]}
                 for i, (days, a, b) in enumerate(moves)]
    name, category = STATUSES[status]
    return {"id": str(100 + n), "key": f"WEB-{n}", "changelog": {"startAt": 0, "total": total or len(histories), "histories": histories},
            "fields": {"summary": f"Issue {n}", "status": {"name": name, "statusCategory": {"key": category}}, "project": {"name": "Website"},
                       "issuetype": {"name": "Story"}, "priority": {"name": "High"}, "assignee": {"displayName": "Ana"},
                       "reporter": {"displayName": "Eva"}, "created": jira_time(days=20), "resolutiondate": None, "duedate": None,
                       "timeoriginalestimate": None, "timespent": None, "customfield_10001": None, **fields}}


@pytest.fixture(params=["cloud", "data center"])
def jira(request, server, tmp_path, monkeypatch):  # noqa: F811
    """The pack on a stand-in for Jira's API, two issues a page, paged as Cloud does or as Data Center."""
    issues = [
        jira_issue(1, "5", [(18, "1", "3"), (15, "3", "4"), (12, "4", "5"), (11, "5", "3"), (8, "3", "5")], resolutiondate=jira_time(days=8),
                   timeoriginalestimate=36000, timespent=45000, duedate=ago(days=9).date().isoformat(),
                   customfield_10001={"name": "Web"}, customfield_10015=ago(days=19).date().isoformat(),
                   customfield_99999={"completedCycles": [{"stopTime": {"epochMillis": int(ago(days=20, hours=-2).timestamp() * 1000)}}]}),
        jira_issue(2, "4", [(5, "1", "4")], parent={"id": "101"}), jira_issue(3, "1", assignee=None, priority=None),
        jira_issue(4, "5", [(6, "1", "3"), (4, "3", "5")]),                                    # done, without a resolution
        jira_issue(5, "5", [(2, "3", "5")], total=140, resolutiondate=jira_time(days=2))]      # its history is cut short
    cloud = request.param == "cloud"

    def answer(call):
        if call.path == "/rest/api/2/status":
            return 200, {}, [{"id": k, "name": n, "statusCategory": {"id": 1, "key": c}} for k, (n, c) in STATUSES.items()]
        assert call.path == ("/rest/api/2/search/jql" if cloud else "/rest/api/2/search")
        assert call.query["jql"].startswith("project in (WEB, SUP) AND ") and call.query["expand"] == "changelog"
        assert call.headers["Authorization"].startswith("Basic " if cloud else "Bearer ")
        first = int(call.query.get("nextPageToken", "t0")[1:]) if cloud else int(call.query["startAt"])
        page = {"issues": issues[first:first + 2]}
        if cloud:
            return 200, {}, page | ({"nextPageToken": f"t{first + 2}", "isLast": False} if first + 2 < len(issues) else {"isLast": True})
        return 200, {}, page | {"startAt": first, "maxResults": 2, "total": len(issues)}

    server.answer = answer
    monkeypatch.setenv("JIRA_EMAIL", "reader@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "a-token-of-the-tests")
    out = pack(tmp_path, "jira")
    ds, shared = out / "datasources.yml", out / "snippets" / "sources.yml"
    address, wanted = ds.read_text("utf-8"), shared.read_text("utf-8")
    if not cloud:  # what the two files say to change
        address = re.sub(r"(?m)^# ?(?=jira:|  )", "", address[address.index("# jira:\n"):])
        wanted = wanted.replace("/rest/api/2/search/jql          # Data Center: /rest/api/2/search", "/rest/api/2/search")
        wanted = re.sub(r"(?m)^      maxResults: 100 .*\n", "", wanted)
        wanted = re.sub(r"(?m)^    paging: .*\n    # Data Center: (paging: .*)$", r"    \1", wanted).replace("size: 100", "size: 2")
    ds.write_text(re.sub(r"https://[a-z.]+", server.address, address), "utf-8")
    shared.write_text(wanted, "utf-8")
    return out


def test_jira_gives_the_model(jira):
    assert model(jira) == model(EXAMPLES / "work")
    found = tickets(jira)
    assert {k: t["status_group"] for k, t in found.items()} == {   # by category, whatever the language
        "WEB-1": "Done", "WEB-2": "In progress", "WEB-3": "To do", "WEB-4": "Done", "WEB-5": "Done"}
    one = found["WEB-1"]
    assert (one["estimate_hours"], one["spent_hours"], one["team"], one["priority"]) == (10, 12.5, "Web", "High")
    assert str(one["created"])[:19] == kept(days=20) and str(one["start"])[:10] == ago(days=19).date().isoformat()
    assert str(found["WEB-4"]["resolved"])[:19] == kept(days=4) and found["WEB-2"]["parent"] == "101"


def test_the_reports_on_jira(jira):
    # WEB-1: 18 to 8 days ago; WEB-4: 6 to 4. WEB-5, whose history is cut short, has no cycle time rather than a wrong one
    assert {r["team"]: (r["tickets"], r["not_known"], r["median_days"]) for r in rows("work_cycle_time", jira)} == {
        "Web": (1, 0, 10.0), "None": (1, 1, 2.0)}
    assert by(rows("support_reopened", jira), "key", value="times_reopened") == {"WEB-1": 1, "WEB-4": 0}
    assert by(rows("work_time", jira), "key", value="logged_estimated") == {"WEB-1": 12.5}
    assert [r["answer_median"] for r in rows("support_times", jira) if r["answered"]] == [2.0]


def test_a_history_that_jira_cut_short_fails_the_tests(jira, capsys):
    assert [(r["key"], r["changes"], r["given"]) for r in rows("jira_history", jira)] == [("WEB-5", 140, 1)]
    assert cli.main(["test", str(jira)]) == 1
    out = capsys.readouterr().out
    assert "FAIL   jira_history" in out and out.count("FAIL") == 1
