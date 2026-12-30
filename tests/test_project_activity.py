"""``examples/project-activity``: its figures against hand-worked ones, its pages, and the how-to's joined report."""

from __future__ import annotations

import csv
import io
import re
import shutil
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from tests.test_api_sources import app, server  # noqa: F401  (server is a fixture)
from yamlboard import cli, sources
from yamlboard.engine import Workspace

ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / "examples" / "project-activity"
REPORTS = Workspace.open(str(EXAMPLE)).reports
TITLES = ["Missing timesheets", "Time logged against estimate", "Progress of the backlog", "Schedule"]


@pytest.fixture(autouse=True)
def fresh(same_hour):
    sources.forget()
    yield
    sources.forget()


def rows(sql: str, **params) -> list[dict]:
    """The rows of a report's SQL, or a snippet's, on DuckDB."""
    with duckdb.connect() as con:
        cursor = con.execute(re.sub(r":(start|end)\b", r"$\1", sql), params or None)
        return [dict(zip([d[0] for d in cursor.description], r, strict=True)) for r in cursor.fetchall()]


def snippet(name: str) -> str:
    return (EXAMPLE / "snippets" / f"{name}.sql").read_text("utf-8")


def the_day() -> date:
    return rows("select current_date as d")[0]["d"]


def missing(start: date, end: date) -> dict[str, tuple[float, float, float]]:
    found = rows(REPORTS["missing_timesheets"].sql, start=start, end=end)
    return {r["name"]: (float(r["expected_hours"]), float(r["logged_hours"]), float(r["missing_hours"])) for r in found}


def last_week() -> tuple[date, date, date]:
    monday = the_day() - timedelta(days=the_day().weekday())
    return monday, monday - timedelta(days=7), monday - timedelta(days=1)


def test_last_week_by_hand():
    _, start, end = last_week()
    # A full week is 5 days of 7.5. Ana logs some of it under Ana@Example.com; Bo logs 3 days; Chloe was off on
    # Wednesday and logs 4; Dev is away; Eli logs 4 days and 4 hours on the Saturday, which count as logged and not as
    # expected; Farid started on Wednesday (3 days); Gita left on Tuesday (2 days); Noor has no row, and the leave
    # that starts today changes nothing.
    assert missing(start, end) == {
        "Ana": (37.5, 37.5, 0), "Bo": (37.5, 22.5, 15), "Chloe": (30, 30, 0), "Dev": (0, 0, 0),
        "Eli": (37.5, 34, 3.5), "Farid": (22.5, 0, 22.5), "Gita": (15, 0, 15), "Noor": (37.5, 0, 37.5)}


def test_a_joiner_a_leaver_and_a_weekend():
    monday, start, _ = last_week()
    before = missing(start - timedelta(days=7), start - timedelta(days=1))
    assert "Farid" not in before and before["Gita"] == (37.5, 0, 37.5)  # not here yet; still here
    assert "Gita" not in missing(monday, monday + timedelta(days=6))  # gone
    weekend = missing(monday - timedelta(days=2), monday - timedelta(days=1))
    assert weekend["Eli"] == (0, 4, 0) and weekend["Noor"] == (0, 0, 0)


def test_with_no_leave_data_a_day_off_is_missing():
    _, start, end = last_week()
    report = REPORTS["missing_timesheets"].sql
    body = snippet("leave").strip()
    assert body in report
    none = "select email, end_date as day, cast(null as decimal(5, 2)) as hours from (" + snippet("people") + "\n) p where 1 = 0"
    found = {r["name"]: float(r["missing_hours"]) for r in rows(report.replace(body, none), start=start, end=end)}
    assert (found["Chloe"], found["Dev"]) == (7.5, 37.5)


def expected_with(weekly: float, leave: list[tuple[int, object]], *, end_date: str = "null") -> tuple[float, int]:
    """Last week's expected hours of one person with these leave rows (days after its Monday, hours), and the days
    listed twice."""
    _, start, end = last_week()
    sql = REPORTS["missing_timesheets"].sql
    people = (f"select 'Kim' as name, 'kim@example.com' as email, 'Web' as team, {weekly} as weekly_hours, "
              f"cast(null as date) as start_date, cast({end_date} as date) as end_date")
    off = " union all ".join(f"select 'Kim@Example.com' as email, date '{start + timedelta(days=d)}' as day, "
                             f"cast({'null' if h is None else h} as decimal(5, 2)) as hours" for d, h in leave)
    for name, new in (("people", people), ("leave", off)):
        assert snippet(name).strip() in sql
        sql = sql.replace(snippet(name).strip(), new)
    (found,) = rows(sql, start=start, end=end)
    assert float(found["missing_hours"]) == float(found["expected_hours"])  # nothing logged
    return float(found["expected_hours"]), found["leave_days_listed_twice"]


def test_hours_off_by_hand():
    # 24 hours a week, worked as three days of 8
    assert expected_with(24, [(0, 8)]) == (16, 0)
    assert expected_with(24, [(0, 8), (1, 8), (2, 8)]) == (0, 0)
    assert expected_with(24, [(0, None)]) == (19.2, 0)  # a whole day is a fifth of the week: give the hours
    assert expected_with(37.5, [(0, 3.75)]) == (33.75, 0)
    assert expected_with(37.5, [(0, None)]) == (30, 0)
    assert expected_with(37.5, [(d, 8) for d in range(5)]) == (0, 0)  # never under 0
    assert expected_with(37.5, [(5, 8), (6, None)]) == (37.5, 0)  # a weekend
    assert expected_with(37.5, [(4, None)], end_date=f"'{last_week()[1] + timedelta(days=1)}'") == (15, 0)  # gone


def test_a_leave_line_listed_twice_counts_once_and_is_reported():
    assert expected_with(37.5, [(0, 3.75), (0, 3.75)]) == (33.75, 1)
    assert expected_with(37.5, [(0, None), (0, None)]) == (30, 1)
    assert "leave_days_listed_twice = 0" in [t.expression for t in REPORTS["missing_timesheets"].tests]


def test_estimates_by_hand():
    done = min(the_day().weekday(), 5)  # this week's weekdays already over
    logged = {1: 3 * 37.5, 2: 4 * 37.5, 3: 37.5 + 7.5 * done, 4: 6 * 22.5, 5: 2 * 22.5 + 7.5 * min(done, 3),
              6: 4 * 37.5, 7: 4 * 37.5 - 7.5 + 7.5 * done, 8: 8 * 30 + 4 + 7.5 * min(done, 4), 9: 0, 10: 0, 11: 0}
    found = {r["task_id"]: r for r in rows(REPORTS["time_vs_estimate"].sql)}
    assert {k: float(r["logged_hours"]) for k, r in found.items()} == logged
    by_project: dict[str, list[float]] = {}
    for r in found.values():
        total = by_project.setdefault(r["project"], [0, 0, 0])
        total[0] += float(r["estimate_hours"] or 0)
        total[1] += float(r["logged_estimated"])
        total[2] += float(r["logged_unestimated"])
    assert by_project == {
        "Website": [380, logged[1] + logged[2] + logged[3], 0], "Mobile app": [230, logged[4] + logged[5], 0],
        "Data platform": [430, logged[6] + logged[7], 0], "Support": [0, 0, logged[8]]}
    assert sum(float(r["hours"]) for r in rows(snippet("time_log"))) == sum(logged.values())
    assert found[8]["used_percent"] is None and found[8]["over_hours"] == 0  # no estimate
    assert (found[1]["used_percent"], found[1]["over_hours"]) == (113, 12.5)


def test_a_zero_estimate_and_time_on_an_unknown_task():
    sql = REPORTS["time_vs_estimate"].sql.replace("'Website design',    'Done',        100",
                                                  "'Website design',    'Done',          0")
    sql = sql.replace("('eli@example.com',    8, 8, 0, 4, 7.5)",
                      "('eli@example.com',    8, 8, 0, 4, 7.5), ('eli@example.com', 99, 1, 1, 1, 2.0)")
    found = {r["task_id"]: r for r in rows(sql)}
    assert found[1]["used_percent"] is None and found[1]["over_hours"] == 112.5
    assert found[99]["project"] == "Unknown" and found[99]["logged_hours"] == 2


def test_only_the_timesheets_name_people():
    for rid in ("time_vs_estimate", "backlog_progress", "schedule"):
        assert not {"name", "email"} & set(REPORTS[rid].field_map)


@pytest.mark.parametrize("title", TITLES)
def test_each_page_draws(title, monkeypatch):
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=EXAMPLE)
    at.session_state["report"] = next(r.id for r in REPORTS.values() if r.title == title)
    at.run()
    assert not at.exception and not at.error
    assert at.get("vega_lite_chart") or at.get("arrow_vega_lite_chart")


def test_the_dashboard_draws_every_cell(monkeypatch):
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=EXAMPLE).run()
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error and not at.main.warning
    assert len(at.get("vega_lite_chart") or at.get("arrow_vega_lite_chart")) == 5


def test_the_reminders_go_to_those_who_miss_hours(tmp_path, capsys):
    assert cli.main(["alert", str(EXAMPLE), "--dry-run", "--state", str(tmp_path / "state.json")]) == 0
    out = capsys.readouterr().out
    for who in ("bo", "eli", "farid", "gita", "noor"):
        assert f"would send to people ({who}@example.com)" in out
    assert "ana@" not in out and "chloe@" not in out and "dev@" not in out


def test_the_pack_runs_on_a_database_of_ones_own(tmp_path):
    """The how-to's steps, with a SQLite file in place of the made-up data."""
    folder = tmp_path / "pack"
    shutil.copytree(EXAMPLE, folder)
    with sqlite3.connect(tmp_path / "own.db") as con:
        for name in ("people", "working_days", "leave", "time_log", "tasks", "backlog_items"):
            found = rows(snippet(name))
            columns = list(found[0])
            con.execute(f"create table own_{name} ({', '.join(columns)})")
            con.executemany(f"insert into own_{name} values ({', '.join('?' * len(columns))})",
                            [[v.isoformat() if isinstance(v, date) else float(v) if type(v).__name__ == "Decimal" else v
                              for v in r.values()] for r in found])
            (folder / "snippets" / f"{name}.sql").write_text(f"select * from own_{name}", "utf-8")
    con.close()
    (folder / "datasources.yml").write_text(f"default: sqlite:///{tmp_path}/own.db\n", "utf-8")
    period = ["-p", f"start={the_day() - timedelta(days=7)}", "-p", f"end={the_day()}"]
    assert cli.main(["check", str(folder), *period]) == 0
    assert cli.main(["test", str(folder), *period]) == 0


def test_the_joined_report_of_the_how_to(server, tmp_path, monkeypatch):  # noqa: F811
    blocks = re.findall(r"^```yaml\n(.*?)^```", (ROOT / "docs" / "how-to" / "project-activity.md").read_text("utf-8"),
                        re.MULTILINE | re.DOTALL)
    with duckdb.connect(str(tmp_path / "time.duckdb")) as con:
        con.execute("create table time_entry as select * from (values (1, 5.0), (1, 2.5), (2, 4.0), (9, 1.0)) "
                    "t(task_id, hours)")
    with duckdb.connect(str(tmp_path / "erp.duckdb")) as con:
        con.execute("create table work_package as select * from (values (1, 'Web', 10.0), (2, 'Data', null), "
                    "(3, 'Data', 20.0)) t(task_id, team, estimate_hours)")
    datasources = next(b for b in blocks if "servicenow:" in b)
    datasources = re.sub(r"https://[\w.-]+\.com", server.address, datasources)
    for name in ("timelog", "erp"):
        datasources = re.sub(rf'"[^"\n]*@{name}[^"]*"',
                             f'"duckdb:///{tmp_path}/{"time" if name == "timelog" else "erp"}.duckdb"', datasources)
    (tmp_path / "datasources.yml").write_text(datasources, "utf-8")
    (tmp_path / "r.yml").write_text(next(b for b in blocks if b.startswith("id: ")), "utf-8")
    for name in ("SERVICENOW_CLIENT_ID", "SERVICENOW_CLIENT_SECRET"):
        monkeypatch.setenv(name, f"made-up-{name.lower()}")  # a short one would be hidden in every later test's errors
    tickets = [{"number": f"INC{n}", "assignment_group.name": team} for n, team in enumerate(["Web", "Web", "Ops"])]
    server.answer = lambda call: (200, {}, {"access_token": "made-up-token"}) if call.path == "/oauth_token.do" else (
        200, {"X-Total-Count": "3"}, {"result": tickets[int(call.query["sysparm_offset"]):]})

    out = tmp_path / "out.csv"
    assert cli.main(["export", "team_activity", "--reports", str(tmp_path), "--view", "detail", "--format", "csv",
                     "-o", str(out)]) == 0
    found = {r["team"]: r for r in csv.DictReader(io.StringIO(out.read_text("utf-8-sig")))}
    figures = {team: [float(r[c] or 0) for c in ("estimate_hours", "logged_estimated", "logged_unestimated", "open_tickets")]
               for team, r in found.items()}
    assert figures == {"Web": [10, 7.5, 0, 2], "Data": [20, 0, 4, 0], "Ops": [0, 0, 0, 1], "Unknown": [0, 0, 1, 0]}
