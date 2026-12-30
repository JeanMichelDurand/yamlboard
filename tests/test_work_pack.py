"""``examples/work``: its figures on the made-up data against hand-worked ones, what each report does without the optional
parts of the model, and its two dashboards."""

import shutil
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from yamlboard import board, cli, sources
from yamlboard import query as q
from yamlboard.engine import Workspace, run

ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / "examples" / "work"
SRC = ROOT / "src" / "yamlboard"
PROJECTS = {"work_progress", "work_late", "work_flow", "work_cycle_time", "work_load", "work_time", "work_schedule"}
SUPPORT = {"support_open", "support_times", "support_targets", "support_reopened", "support_unanswered", "support_volume"}


@pytest.fixture(autouse=True)
def fresh(same_hour):
    sources.forget()
    board.st.cache_data.clear()
    board.st.cache_resource.clear()
    yield
    sources.forget()


@pytest.fixture
def pack(tmp_path):
    return Path(shutil.copytree(EXAMPLE, tmp_path / "work"))


def rows(rid, folder=EXAMPLE, **params) -> list[dict]:
    """The rows of a report, as its detail table has them."""
    ws = Workspace.open(folder)
    assert not ws.errors, ws.errors
    r = ws.reports[rid]
    given = {p.name: params.get(p.name) for p in r.parameters}
    place = q.place(r, ws.url(r), given)
    df = run(sources.engine_at(place), q.Statement(r.sql, {k: v for k, v in given.items() if f":{k}" in r.sql}))
    return df.astype(object).where(df.notna(), None).to_dict("records")


def by(found, *keys, value=None):
    if value is None:
        return dict(Counter(tuple(r[k] for k in keys) if len(keys) > 1 else r[keys[0]] for r in found))
    return {tuple(r[k] for k in keys) if len(keys) > 1 else r[keys[0]]: r[value] for r in found}


def today():
    return datetime.now(timezone.utc).date()


def days(n):
    return today() + timedelta(days=n)


# --- projects ------------------------------------------------------------------------------------------------------

def test_the_pack_holds_its_reports():
    assert set(Workspace.open(EXAMPLE).reports) == PROJECTS | SUPPORT | {"support_answer_unknown", "work_check"}


def test_progress():
    assert by(rows("work_progress"), "project", "status_group") == {
        ("Website", "Done"): 4, ("Website", "In progress"): 1, ("Website", "To do"): 2,
        ("Data platform", "Done"): 2, ("Data platform", "In progress"): 2, ("Data platform", "To do"): 1,
        ("Support", "Done"): 7, ("Support", "In progress"): 1, ("Support", "To do"): 3}


def test_late_and_at_risk():
    assert {r["key"]: (r["risk"], r["days_late"], r["assignee"]) for r in rows("work_late")} == {
        "WEB-5": ("Late", 3, "Ana"), "DATA-4": ("Late", 1, "Dina"),
        "WEB-6": ("Due within 7 days, not started", -4, "Bo"), "DATA-5": ("Due within 7 days", -2, "Chen")}


def test_created_against_resolved():
    found = rows("work_flow")
    assert sum(r["created"] for r in found) == 23 and sum(r["resolved"] for r in found) == 13
    weeks = sorted({r["week"] for r in found})
    assert str(weeks[-1])[:10] == str(days(-today().weekday()))   # up to this week
    tickets = rows("work_progress")
    for week in weeks:
        end = datetime.fromisoformat(str(week)[:10]).date() + timedelta(days=6)
        still = [t for t in tickets if day(t["created_on"]) <= end and (not t["resolved_on"] or day(t["resolved_on"]) > end)]
        assert sum(r["open_at_end"] for r in found if r["week"] == week) == len(still), week
    assert sum(r["open_at_end"] for r in found if r["week"] == weeks[-1]) == 10


def day(value):
    return datetime.fromisoformat(str(value)[:10]).date()


def test_cycle_time():
    # Website: 240, 120, 480 and 216 hours from the start to the resolution. Data platform: 480 and 240.
    # Support, in hours: 4, 24, 33, 24, 5, 50 and 96.
    assert {r["project"]: (r["tickets"], r["not_known"], r["median_days"], r["p90_days"]) for r in rows("work_cycle_time")} == {
        "Website": (4, 0, 9.5, 17.0), "Data platform": (2, 0, 15.0, 19.0), "Support": (7, 0, 1.0, 2.9)}
    only = rows("work_cycle_time", start=days(-13), end=today())   # SUP-6 and SUP-7 alone
    assert [(r["project"], r["tickets"], r["median_days"]) for r in only] == [("Support", 2, 3.0)]


def test_workload():
    found = rows("work_load")
    assert by(found, "team", "status_group") == {
        ("Web", "In progress"): 1, ("Web", "To do"): 2, ("Data", "In progress"): 2, ("Data", "To do"): 1,
        ("Support", "In progress"): 1, ("Support", "To do"): 3}
    assert {r["key"]: r["hours_left"] for r in found if r["hours_left"]} == {"WEB-5": 8, "WEB-6": 8, "DATA-3": 36, "DATA-4": 12}
    assert sum(r["not_estimated"] for r in found) == 6


def test_time_against_estimate():
    total = Counter()
    for r in rows("work_time"):
        for k in ("estimate_hours", "logged_estimated", "logged_unestimated", "over_hours"):
            total[r["project"], k] += r[k] or 0
    assert +total == {
        ("Website", "estimate_hours"): 154, ("Website", "logged_estimated"): 151, ("Website", "logged_unestimated"): 5,
        ("Website", "over_hours"): 17, ("Data platform", "estimate_hours"): 202, ("Data platform", "logged_estimated"): 158,
        ("Data platform", "over_hours"): 8}


def test_schedule():
    found = {r["ticket"].split()[0]: (day(r["start_date"]), day(r["end_date"]), day(r["planned_end"])) for r in rows("work_schedule")}
    assert len(found) == 10
    assert found["WEB-3"] == (days(-47), days(-27), days(-30))    # done three days late
    assert found["WEB-5"] == (days(-24), today(), days(-3))       # late and open: up to today
    assert found["DATA-5"] == (days(-6), days(2), days(2))        # no start: since it was created


# --- support -------------------------------------------------------------------------------------------------------

def support(rid, folder=EXAMPLE, **params):
    return [r for r in rows(rid, folder, **params) if r["project"] == "Support"]


def test_open_by_age():
    # created at 9:00 UTC: before that time, the last day is not whole
    less = datetime.now(timezone.utc).hour < 9
    assert {r["key"]: r["age_days"] + less for r in support("support_open")} == {"SUP-8": 9, "SUP-9": 45, "SUP-10": 5, "SUP-11": 3}
    assert by(support("support_open"), "key", value="age") == {
        "SUP-8": "8 to 30 days", "SUP-9": "Over 30 days", "SUP-10": "2 to 7 days", "SUP-11": "2 to 7 days"}


def test_answer_and_resolution_times():
    names = ("tickets", "answered", "answer_median", "answer_p90", "resolved", "resolution_median", "resolution_p90")
    assert {r["priority"]: tuple(r[n] for n in names) for r in support("support_times")} == {
        "High": (4, 4, 2.0, 2.7, 3, 7.0, 30.2),          # answers 1, 3, 2, 2 h; resolutions 5, 36, 7 h
        "Medium": (4, 3, 6.0, 9.2, 3, 60.0, 92.0),       # 6, 10, 4 h; 30, 60, 100 h
        "Low": (2, 1, 20.0, 20.0, 1, 44.0, 44.0),
        "None": (1, 0, None, None, 0, None, None)}


def test_share_within_the_target():
    assert by(support("support_targets"), "target", "priority", "outcome") == {
        ("First answer", "High", "Within"): 4, ("First answer", "Medium", "Within"): 2, ("First answer", "Medium", "Late"): 2,
        ("First answer", "Low", "Within"): 1, ("First answer", "Low", "Late"): 1,
        ("Resolution", "High", "Within"): 2, ("Resolution", "High", "Late"): 2, ("Resolution", "Medium", "Within"): 2,
        ("Resolution", "Medium", "Late"): 2, ("Resolution", "Low", "Within"): 1, ("Resolution", "Low", "Late"): 1}


def test_a_target_is_set_in_one_place(pack):
    path = pack / "snippets" / "targets.sql"
    path.write_text(path.read_text("utf-8").replace("('High',    4,  24)", "('High',    2,  48)"), "utf-8")
    high = [r for r in support("support_targets", pack) if r["priority"] == "High"]
    assert by(high, "target", "outcome") == {("First answer", "Within"): 3, ("First answer", "Late"): 1,
                                             ("Resolution", "Within"): 3, ("Resolution", "Late"): 1}


def test_a_ticket_waiting_within_its_target_is_not_counted_yet(pack):
    path = pack / "snippets" / "targets.sql"
    path.write_text(path.read_text("utf-8").replace("24, 168", "9999, 9999"), "utf-8")
    assert "SUP-9" not in {r["key"] for r in support("support_targets", pack)}


def test_reopened():
    assert by(rows("support_reopened"), "outcome") == {"Done once": 11, "Reopened": 2}
    assert {r["key"]: r["times_reopened"] for r in rows("support_reopened") if r["times_reopened"]} == {"WEB-4": 1, "SUP-3": 1}


def test_the_oldest_without_an_answer():
    found = rows("support_unanswered")
    assert [r["key"] for r in found] == ["SUP-9", "SUP-10", "SUP-11"]   # no project ticket: nobody answers those
    now = datetime.now(timezone.utc)
    nine = now.replace(hour=9, minute=0, second=0, microsecond=0)
    assert abs(found[0]["waiting_hours"] - (now - nine + timedelta(days=45)).total_seconds() / 3600) <= 1.1


def test_a_ticket_whose_answer_is_not_known_is_in_a_report_of_its_own(pack):
    path = pack / "snippets" / "tickets.sql"
    path.write_text(f"select *, case when key = 'SUP-9' then 'Not known' end as first_answer from ({path.read_text('utf-8')}\n) x", "utf-8")
    assert [r["key"] for r in rows("support_unanswered", pack)] == ["SUP-10", "SUP-11"]
    assert [r["key"] for r in rows("support_answer_unknown", pack)] == ["SUP-9"] and rows("support_answer_unknown") == []


def test_volume():
    assert by(support("support_volume"), "type") == {"Access": 3, "Billing": 3, "Incident": 3, "Request": 2}
    assert by(rows("support_volume"), "key", value="created_on").keys() == by(rows("work_progress"), "key").keys()


# --- a tool that lacks something -----------------------------------------------------------------------------------

def without(pack, name, *columns):
    """The pack whose snippet ``name`` has no row, or none of ``columns``."""
    path = pack / "snippets" / f"{name}.sql"
    text = path.read_text("utf-8")
    path.write_text(f"select * replace ({', '.join(f'null as {c}' for c in columns)}) from ({text}) x" if columns else
                    f"select * from ({text}) x where false", "utf-8")


def test_without_status_changes(pack):
    without(pack, "status_changes")
    assert {r["project"]: (r["tickets"], r["not_known"], r["median_days"], r["p90_days"]) for r in rows("work_cycle_time", pack)} == {
        "Website": (0, 4, None, None), "Data platform": (0, 2, None, None), "Support": (0, 7, None, None)}
    assert rows("support_reopened", pack) == []


def test_without_a_first_answer(pack):
    without(pack, "tickets", "first_answered")
    assert rows("support_unanswered", pack) == []
    assert {r["target"] for r in rows("support_targets", pack)} == {"Resolution"}
    assert {(r["answered"], r["answer_median"]) for r in rows("support_times", pack)} == {(0, None)}


def test_without_estimates_or_a_time_log(pack):
    without(pack, "tickets", "estimate_hours")
    found = rows("work_time", pack)
    assert sum(r["logged_unestimated"] for r in found) == 314 and not any(r["logged_estimated"] for r in found)
    assert not any(r["hours_left"] for r in rows("work_load", pack))
    without(pack, "time_logged")
    assert rows("work_time", pack) == []


def test_the_total_of_a_ticket_stands_for_a_time_log_it_does_not_have(pack):
    without(pack, "time_logged")
    path = pack / "snippets" / "tickets.sql"
    path.write_text(f"select * replace (10.0 as spent_hours) from ({path.read_text('utf-8')}) x", "utf-8")
    assert {r["key"]: r["hours_left"] for r in rows("work_load", pack)}["WEB-5"] == 20


def test_without_dates_priority_or_team(pack):
    without(pack, "tickets", "due", "start", "priority", "team", "project", "type", "assignee")
    assert rows("work_late", pack) == rows("work_schedule", pack) == rows("support_targets", pack) == []
    assert by(rows("work_progress", pack), "project", "team", "type", "priority") == {("None",) * 4: 23}


def test_a_team_comes_from_the_assignee(pack):
    without(pack, "tickets", "team")
    (pack / "snippets" / "people.sql").write_text("select * from (values ('Ana', 'Design'), ('Fay', 'Desk')) t(person, team)")
    assert by(rows("work_load", pack), "team") == {"Design": 1, "Desk": 2, "None": 7}


# --- the check of the model ----------------------------------------------------------------------------------------

def verdicts(folder, *of) -> dict[str, int]:
    return {r["what"]: r["found"] for r in rows("work_check", folder) if r["verdict"] in of}


def test_the_sample_is_a_right_model():
    assert verdicts(EXAMPLE, "Wrong") == {} and verdicts(EXAMPLE, "Look") == {"Entries of more than 24 hours": 6}
    assert verdicts(EXAMPLE, "Info")['Status "In review" read as In progress'] == 1


@pytest.mark.parametrize("name, change, what, found, verdict", [
    ("tickets", "select * from ({}) x union all by name select * from ({}) y where key = 'WEB-1'", "Tickets given twice", 1, "Wrong"),
    ("tickets", "select * replace (null as title) from ({}) x", "Tickets with an empty required column", 23, "Wrong"),
    ("tickets", "select * replace (if(key = 'WEB-1', 'Closed', status_group) as status_group) from ({}) x",
     "Tickets in another group than the three", 1, "Wrong"),
    ("tickets", "select * replace (if(key in ('WEB-1', 'WEB-2'), null, resolved) as resolved) from ({}) x",
     "Done without a date, or a date without being done", 2, "Wrong"),
    ("tickets", "select * replace (created + to_days(4) as created) from ({}) x", "Created in the future", 1, "Wrong"),
    ("tickets", "select * replace (first_answered - to_hours(2) as first_answered) from ({}) x",
     "Resolved or answered before it was created", 1, "Wrong"),
    ("tickets", "select * replace (if(priority = 'High', 'P1', priority) as priority) from ({}) x",
     'Priority "P1" without a target', 10, "Look"),
    ("tickets", "select * from ({}) x where false", "Tickets", 0, "Wrong"),
    ("status_changes", "select * replace ('Closed' as to_group) from ({}) x", "Changes to or from another group than the three", 34, "Wrong"),
    ("status_changes", "select * replace (changed_at - to_days(2) as changed_at) from ({}) x",
     "Done, but its changes end more than a day apart", 13, "Look"),
    ("status_changes", "select * from ({}) x where to_group <> 'Done'", "Done, with a history that never says so", 13, "Look"),
    ("time_logged", "select * replace ('9' || ticket_id as ticket_id) from ({}) x", "Entries on a ticket that is not here", 11, "Look"),
    ("people", "select * from (values ('Ana', 'Web'), ('Ana', 'Data')) t(person, team)", "People given twice", 1, "Wrong"),
])
def test_a_mistake_in_the_model_is_said(pack, name, change, what, found, verdict):
    path = pack / "snippets" / f"{name}.sql"
    path.write_text(change.replace("{}", path.read_text("utf-8") + "\n"), "utf-8")
    assert verdicts(pack, verdict).get(what) == found


def test_the_command_fails_while_the_model_is_wrong(pack, capsys):
    without(pack, "tickets", "title")
    assert cli.main(["test", str(pack)]) == 1
    assert "nothing is wrong in the model" in capsys.readouterr().out


# --- who is named, and the pages -----------------------------------------------------------------------------------

def test_only_two_reports_name_a_person():
    named = {r.id for r in Workspace.open(EXAMPLE).reports.values() if {"assignee", "requester", "person"} & set(r.field_map)}
    assert named == {"work_late", "support_unanswered"}
    for rid in PROJECTS | SUPPORT:
        for r in rows(rid):
            assert not {"requester", "person"} & set(r) and ("assignee" in r) == (rid in named), rid


def test_the_commands_pass(capsys):
    for command in ("validate", "check", "test"):
        assert cli.main([command, str(EXAMPLE)]) == 0, capsys.readouterr()


@pytest.mark.parametrize("name, used", [("Projects", PROJECTS), ("Support", SUPPORT)])
def test_a_dashboard_reads_the_tool_once(name, used, monkeypatch):
    from streamlit.testing.v1 import AppTest

    seen, load = [], sources._load_source
    monkeypatch.setattr(sources, "_load_source", lambda s, notes: seen.append(s.name) or load(s, notes))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(EXAMPLE))
    at = AppTest.from_file(str(SRC / "app.py"), default_timeout=60)
    at.switch_page("board_pages/dashboard.py").run()
    if at.title[0].value != name:
        seen.clear()
        sources.forget()
        board.st.cache_data.clear()
        at.selectbox(key="dashboard").set_value(name).run()
    assert at.title[0].value == name and not at.exception and not at.error and not at.main.warning
    assert sorted(seen) == ["raw_tickets", "raw_time"]
    from yamlboard import dashboards
    shown = next(d for d in dashboards.load_dir(EXAMPLE / "dashboards")[0] if d.name == name)
    assert {c.report for c in shown.cells} == used
