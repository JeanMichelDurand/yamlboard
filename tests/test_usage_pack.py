"""``examples/usage``: the usage reports, on logs that yamlboard itself writes (the board, an export, a sending), compared with
what ``logs.read`` finds in them; then on what a log can lack."""

from __future__ import annotations

import logging
import re
import shutil
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest
import yaml

from tests.conftest import EXAMPLES
from tests.test_access import TENANT, any_board, board, folder  # noqa: F401  (the signed-in board, on tmp_path/reports)
from yamlboard import access, cli, dashboard_figures, logs
from yamlboard.dashboards import load as load_dashboard
from yamlboard.engine import TimeLimit, Workspace, engine_for, run
from yamlboard.query import Statement

ROOT = Path(__file__).parents[1]
PACK = ROOT / "examples" / "usage"
REPORTS = Workspace.open(str(PACK)).reports
DEFAULT = [id for id in REPORTS if id != "usage_readers"]
BOB = {"sub": "sub-bob", "tid": TENANT, "preferred_username": "bob@example.com", "name": "Bob"}
ANA = {"sub": "sub-ana", "tid": TENANT, "preferred_username": "ana@example.com", "name": "Ana"}
RUN = "11111111-1111-1111-1111-11111111111"


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    """A folder of its own to start from: the pack reads ``logs/`` and ``reports/`` in it."""
    (tmp_path / "logs").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def writes(here, monkeypatch):
    """``writes(name)``: from now on the log goes to the file ``name``, set up by ``logs.setup`` as a command does."""
    log = logging.getLogger(logs.LOGGER)
    level = log.level
    monkeypatch.setenv("YAMLBOARD_LOG_DIR", str(here / "logs"))
    monkeypatch.setattr(log, "handlers", [])
    monkeypatch.setattr(log, "propagate", False)

    def to(name="yamlboard.log"):
        stop()
        monkeypatch.setattr(log, "_yamlboard_setup", False, raising=False)
        logs.setup(name, stderr=False)

    def stop():
        for h in list(log.handlers):
            h.close()
            log.removeHandler(h)

    yield to
    stop()
    log.setLevel(level)


def rows(report: str, days: int = 90, **swap: str) -> list[dict]:
    """The rows of a report's SQL; ``swap``: another pattern for ``log_files``."""
    sql = REPORTS[report].sql.replace(":days", str(days))
    if swap:
        assert "'logs/yamlboard*.log*'" in sql
        sql = sql.replace("'logs/yamlboard*.log*'", swap["log_files"])
    with duckdb.connect() as con:
        cursor = con.execute(sql)
        return [dict(zip([d[0] for d in cursor.description], r, strict=True)) for r in cursor.fetchall()]


def runs() -> list[dict]:
    """``snippets/runs.sql``, through a report that has it."""
    sql = (PACK / "snippets" / "runs.sql").read_text("utf-8")
    for _ in range(3):
        sql = re.sub(r"\{\{ snippet\('(\w+)'\) \}\}", lambda m: (PACK / "snippets" / f"{m[1]}.sql").read_text("utf-8"), sql)
    with duckdb.connect() as con:
        cursor = con.execute(sql)
        return [dict(zip([d[0] for d in cursor.description], r, strict=True)) for r in cursor.fetchall()]


def write(text: str, name: str = "yamlboard.log") -> None:
    Path("logs", name).write_text(text, encoding="utf-8")


def aged(days: int, name: str = "yamlboard.log") -> None:
    """The log as it would be had it been written ``days`` earlier."""
    path = Path("logs", name)
    path.write_text(re.sub(r"(?m)^(\d{4}-\d\d-\d\d)(?=T)", lambda m: f"{datetime.fromisoformat(m[1]) - timedelta(days=days):%Y-%m-%d}",
                           path.read_text("utf-8")), encoding="utf-8")


def line(message: str, *, context: str = "", level: str = "INFO", day: str = "", time: str = "10:00:00.000") -> str:
    day = day or f"{datetime.now(timezone.utc):%Y-%m-%d}"
    return f"{day}T{time}+00:00 {level} yamlboard {f'[{context}] ' if context else ''}{message}\n"


def a_run(n: int, context: str, **more) -> str:
    return line(f"run {RUN}{n} on x", context=context, **more) + "SELECT 1\n" + line(f"run {RUN}{n}: 3 rows in 0.500 s", context=context, **more)


def open_sales(board, claims, clicks: int = 0):  # noqa: F811
    at = board(claims)
    at.query_params["report"] = "Sales"
    at.run()
    for _ in range(clicks):
        at.run()
    assert not at.exception
    return at


# --- a log the board wrote ----------------------------------------------------------------------------------------

def test_the_board_s_log(board, writes):  # noqa: F811
    writes()
    bob = open_sales(board, BOB, clicks=3)
    bob.segmented_control(key="sales:mode:basic").set_value(["Detail"]).run()
    bob.switch_page("board_pages/dashboard.py").run()
    open_sales(board, ANA)

    # the pack reads each line as `yamlboard log` does
    known = logs.read(logs.log_files("logs"))
    assert Counter((r.run_id, r.outcome, r.rows, r.seconds, r.fields.get("report"), r.fields.get("view"), r.fields.get("dashboard"),
                    r.reader) for r in known) \
        == Counter((r["run_id"], r["outcome"], r["rows"], r["seconds"], r["report"], r["view"], r["dashboard"], r["reader"]) for r in runs())
    assert {"ok", "cached"} <= {r.outcome for r in known}

    read = [r for r in rows("usage_readings") if r["report"] == "sales"]
    page = [r for r in read if r["opened_in"] == "On its page"]
    # Bob clicked and Ana did not: two readings, two readers, and more results than that
    assert len({r["reader_day"] for r in page}) == len({r["reader_number"] for r in page}) == 2
    assert sum(r["results"] for r in page) > 2 and sum(r["from_cache"] for r in page) >= 3
    assert {r["dashboard"] for r in read if r["opened_in"] == "In a dashboard"} == {"Overview"}
    assert sum(r["queries"] + r["from_cache"] for r in rows("usage_readings")) == len([r for r in known if r.fields.get("report")])
    [log] = rows("usage_log")
    assert (log["written_by"], log["finding"], log["queries"] + log["from_cache"]) == ("Board", "Readers known", len(known))
    assert {r["report"] for r in rows("usage_speed")} >= {"sales"}
    assert {(r["reader"], r["report"], r["days_read"]) for r in rows("usage_readers")} >= {
        ("bob@example.com", "sales", 1), ("ana@example.com", "sales", 1)}


def test_no_name_no_chosen_value_no_sql(board, writes):  # noqa: F811
    from yamlboard import query as q

    writes()
    at = board(BOB)
    at.query_params["report"] = "Sales"
    at.run()
    at.session_state["sales:filters"] = [q.Filter("region", "in", ("West",))]
    at.run()
    with pytest.raises(Exception, match="nope"), logs.context(sub="sub-bob", email="bob@example.com", report="sales", view="Chart"):
        run(engine_for("duckdb:///:memory:"), Statement("SELECT nope\nFROM range(1)\nWHERE 'West' = :f0", {"f0": "West"}))
    text = Path("logs/yamlboard.log").read_text("utf-8")
    assert "West" in text and "bob@example.com" in text and "SELECT" in text
    for report in DEFAULT:
        shown = repr(rows(report))
        assert not re.search(r"bob|sub-|@|West|select|nope|" + TENANT, shown, re.IGNORECASE), (report, shown)
    [failed] = rows("usage_failures")
    assert (failed["report"], failed["view"], failed["error_class"]) == ("sales", "Chart", "_duckdb.BinderException")


def test_a_dashboard_a_reader_keeps_shows_without_its_name():
    write(a_run(1, "sub=a report=sales view=Chart dashboard=Bob%20Martin%20-%20my%20leaving dashboard_id=42")
          + a_run(2, "sub=a report=sales view=Chart dashboard=Overview")
          + line(f"run {RUN}3 failed after 0.012 s: (a.B) c", level="WARNING",
                 context="report=sales dashboard=Bob%20Martin%20-%20my%20leaving dashboard_id=42"))
    assert {r["dashboard"] for r in rows("usage_readings")} == {"A dashboard of the storage", "Overview"}
    assert not any("Bob" in repr(rows(report)) for report in DEFAULT)


def test_without_sign_in_a_day_counts_once(monkeypatch, folder, writes):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    from tests.test_access import APP

    (folder / "access.yml").unlink()
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    writes()
    for _ in range(2):
        at = AppTest.from_file(str(APP), default_timeout=60)
        at.query_params["report"] = "Sales"
        at.run()
        assert not at.exception
    found = [r for r in rows("usage_readings") if r["report"] == "sales"]
    assert len({r["reader_day"] for r in found}) == 1 and {r["reader_number"] for r in found} == {None}
    assert rows("usage_log")[0]["finding"] == "No sign-in"


# --- which can go --------------------------------------------------------------------------------------------------

def test_reports_nobody_opens(board, folder, writes):  # noqa: F811
    (folder / "off.yml").write_text((folder / "sales.yml").read_text().replace("id: sales", "id: off") + "\nactive: false\n")
    shutil.copy(PACK / "usage_log.yml", folder)  # the pack in the folder it looks at: not a report nobody opens
    writes()
    open_sales(board, BOB)
    findings = lambda days=90: {r["report"]: r["finding"] for r in rows("usage_not_opened", days)}
    assert findings()["sales"] == "Opened" and findings()["places"] == "Log too short"
    assert not {"off", "usage_log"} & set(findings())
    aged(40)
    assert findings(30)["sales"] == findings(30)["places"] == "Not opened"
    assert findings(60)["sales"] == "Opened" and findings(60)["places"] == "Log too short"
    [sales] = [r for r in rows("usage_not_opened", 30) if r["report"] == "sales"]
    assert sales["days_ago"] == 40 and sales["title"] == "Sales" and sales["file"] == "reports/sales.yml"
    (folder / "sales.yml").unlink()
    assert findings(60)["sales"] == "Not in the folder"


def test_what_was_read_ahead_is_no_reading():
    """Its query counts in the slowest and the failures; whoever opened the page after it is the reading."""
    write(a_run(1, "report=sales view=Dashboard dashboard=D prepared=yes") + a_run(2, "report=stock view=Chart prepared=yes")
          + line(f"run {RUN}3 on x", context="report=stock view=Chart prepared=yes") + "SELECT 1\n"
          + line(f"run {RUN}3 failed after 1.000 s: OperationalError: no", context="report=stock view=Chart prepared=yes", level="WARNING")
          + line(f"run {RUN}1 served from the cache", context="sub=sub-bob email=bob@example.com report=sales view=Dashboard dashboard=D"))
    [read] = rows("usage_readings")
    assert (read["report"], read["queries"], read["from_cache"]) == ("sales", 0, 1)
    assert [(r["reader"], r["report"]) for r in rows("usage_readers")] == [("bob@example.com", "sales")]
    assert {r["report"]: r["last_opened"] is not None for r in rows("usage_not_opened")} == {"sales": True}
    assert {r["report"] for r in rows("usage_speed")} == {"sales", "stock"}
    assert [r["report"] for r in rows("usage_failures")] == ["stock"]
    [log] = rows("usage_log")
    assert (log["queries"], log["prepared"], log["finding"]) == (3, 3, "Readers known")
    assert [r.reader for r in logs.read(logs.log_files("logs"))].count("(prepared)") == 3


def test_exports_and_mailings_are_not_readings(folder, writes, tmp_path):  # noqa: F811
    writes()
    logging.getLogger(logs.LOGGER).info("the board is up")
    writes("yamlboard-export.log")
    assert cli.main(["export", "sales", "--reports", str(folder), "--format", "csv", "-o", str(tmp_path / "out.csv")]) == 0
    writes("yamlboard-send.log")  # what `yamlboard send` computes for a person, in the context it sets
    with logs.context(sub="sub-bob", email="bob@example.com"):
        dashboard_figures.panels(load_dashboard((folder / "dashboards" / "overview.json").read_text()), Workspace.open(folder), {},
                                 dashboard_figures.Reads())
    assert rows("usage_readings") == [] and rows("usage_speed") == []
    today = datetime.now(timezone.utc).date()
    [sales] = [r for r in rows("usage_not_opened") if r["report"] == "sales"]
    assert (sales["last_opened"], sales["last_exported"], sales["last_sent"]) == (None, today, today)
    assert sales["finding"] == "Log too short"
    log = {r["written_by"]: r for r in rows("usage_log")}
    assert log["Board"]["finding"] == "No query yet"
    assert log["Export"]["finding"] == log["Mailing"]["finding"] == "Not readings"
    assert log["Export"]["queries"] and log["Mailing"]["queries"]


@pytest.mark.parametrize("name", ["reports", "project-activity", "work", "dba", "sources", "api", "rls"])
def test_the_list_of_reports_is_the_board_s(name, here):
    """The report finds the ids and titles in the YAML texts: the same ones as yamlboard."""
    shutil.copytree(ROOT / "examples" / name, "reports")
    write(line("the board is up"))
    roots = [p.parent for p in Path("reports").rglob("datasources.yml")]
    known = {r.id: r.title for root in roots for r in Workspace.open(str(root)).reports.values() if r.active}
    assert known and {r["report"]: r["title"] for r in rows("usage_not_opened")} == known


def test_alerts_are_flagged(here):
    shutil.copytree(ROOT / "examples" / "project-activity", "reports")
    write(line("the board is up"))
    with_alerts = {r.id for r in Workspace.open("reports").reports.values() if r.alerts}
    assert with_alerts and {r["report"] for r in rows("usage_not_opened") if r["has_alerts"] == "Yes"} == with_alerts


# --- failures ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, expected", [
    ("(psycopg.errors.InvalidTextRepresentation) invalid input: \"bob@example.com\"", "psycopg.errors.InvalidTextRepresentation"),
    ("(_duckdb.CatalogException) Catalog Error: Table with name x does not exist!", "_duckdb.CatalogException"),
    ("postgresql error InvalidTextRepresentation 22P02. Its text is left out: it can quote the reader's values.",
     "postgresql error InvalidTextRepresentation 22P02"),
    ("Conversion Error: Could not convert string 'bob' to INT32", "Conversion Error"),
    ("Execution failed on sql 'SELECT 'bob': (x)\n  FROM t\n': (_duckdb.BinderException) Binder Error: 'a': (b.C) ", "_duckdb.BinderException"),
    ("Execution failed on sql 'SELECT 1': (sqlite3.OperationalError) no such table", "sqlite3.OperationalError"),
    ("bob: (b.C) is not a date\n  'x': (b.C) ", "Not said: look the run up in the log"),
    (str(TimeLimit(30)), "Stopped at the time limit"),
    ("tickets.example.com answered 400: the request is refused", "The API answered 400"),
    ("Execution failed on sql 'SELECT {'a': (t.salary_of_bob) }\n': (_duckdb.BinderException) Binder Error", "_duckdb.BinderException"),
    ("Execution failed on sql 'SELECT 1,\n {'a': (t.salary_of_bob) }': (_duckdb.BinderException) Binder Error", "_duckdb.BinderException"),
    ("(x.Y) this text ends as a cached result does: served from the cache", "x.Y"),
    ("bob@example.com is not a date", "Not said: look the run up in the log")])
def test_a_failure_shows_its_class_only(said, expected):
    write(line(f"run {RUN}1 failed after 0.012 s: {said}", context="report=sales view=Chart", level="WARNING"))
    [found] = rows("usage_failures")
    assert (found["error_class"], found["seconds"], found["run_id"]) == (expected, 0.012, RUN + "1")


def test_a_cancelled_query_is_neither_a_failure_nor_a_reading():
    write(line(f"run {RUN}1 on duckdb", context="report=sales view=Chart") + line(f"run {RUN}1 cancelled after 0.012 s", context="report=sales view=Chart"))
    assert rows("usage_failures") == [] and rows("usage_log")[0]["failed"] == 0


def test_a_log_of_failures_only_says_so():
    write(line(f"run {RUN}1 failed after 0.012 s: (a.B) c", context="report=sales view=Chart", level="WARNING"))
    assert rows("usage_log")[0]["finding"] == "Failures only"


# --- what a log can lack, or hold ----------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["", "2026-12-01 10:00:00,000 INFO yamlboard run x on y\n", re.sub("(?m)^", "board-1  | ", a_run(1, "report=sales")),
                                  "\n\nnot a log\n"])
def test_a_log_with_no_line_says_so(text):
    write(text)
    [log] = rows("usage_log")
    assert log["written_by"] == "Board" and log["finding"] == "No log line" and "log_files.sql" in log["meaning"] and log["files"] == 0
    assert rows("usage_readings") == rows("usage_failures") == rows("usage_speed") == []


def test_a_missing_log_names_the_pattern():
    for report in REPORTS:
        with pytest.raises(duckdb.IOException, match=r"No files found that match the pattern \"logs/yamlboard\*\.log\*\""):
            Path("reports").mkdir(exist_ok=True)
            Path("reports/a.yml").write_text("id: a\ntitle: A\n")
            rows(report)


def test_a_1_10_log_reads_the_same():
    """The lines of 1.10.0 and 1.11.0: without dashboard_id, a reader without email, an error that quotes a value."""
    day = "2026-12-20"
    write(line("logging to logs/yamlboard.log", day=day) + a_run(1, "sub=Ab3x tid=0a1b report=sales view=Chart", day=day)
          + line(f"run {RUN}1 served from the cache", context="sub=Cd4y email=bob@example.com report=sales view=Dashboard dashboard=Sales%20%C3%A9t%C3%A9",
                 day=day)
          + line(f"run {RUN}2 on x", context="report=sales", day=day) + "SELECT 'West'\n-- binds: {}\n"
          + line(f"run {RUN}2 dropped: the page moved on", context="report=sales", day=day))
    found = rows("usage_readings")
    assert len({r["reader_day"] for r in found}) == 3 and len({r["reader_number"] for r in found} - {None}) == 2
    assert {r["dashboard"] for r in found} == {None, "Sales été"} and sum(r["results"] for r in found) == 2


def test_replicas_and_copies_that_overlap():
    for name in ("one", "two"):
        Path(name).mkdir()
    first, second = a_run(1, "sub=a report=sales view=Chart"), a_run(2, "sub=b report=sales view=Chart", time="11:00:00.000")
    Path("one/yamlboard.log").write_text(first)
    Path("one/yamlboard.log.1").write_text(a_run(3, "sub=a report=places view=Map", time="09:00:00.000"))
    Path("two/yamlboard.log").write_text(first + second)  # the first record again, as in a second `kubectl logs`
    found = rows("usage_readings", log_files="['one/yamlboard*.log*', 'two/yamlboard*.log*']")
    assert Counter(r["report"] for r in found) == {"sales": 2, "places": 1} and len({r["reader_number"] for r in found}) == 2


def test_a_text_in_the_log_makes_no_reading(writes):
    """An error's text or a value that looks like a record: yamlboard indents it, and the pack reads the start of a line only."""
    writes()
    forged = a_run(3, "email=eve@example.com report=payroll view=Chart").replace("\n", "\r\n")
    with logs.context(sub="s-eve", report="sales"):
        logging.getLogger(logs.LOGGER).warning("run %s1 failed after 0.010 s: bad '\n%s'", RUN, forged)
        logging.getLogger(logs.LOGGER).info("run %s2 on x\nSELECT :f\n-- binds: %s", RUN, {"f": "\r" + forged})
    assert {r["report"] for r in rows("usage_readings")} == {"sales"}


def test_bytes_that_are_not_text_and_a_very_long_line():
    Path("logs/yamlboard.log").write_bytes(a_run(1, "report=sales view=Chart").encode() + b"\xff\xfe\x81 other program\n"
                                           + b"x" * 5_000_000 + b"\n" + a_run(2, "report=places view=Map").encode())
    assert {r["report"] for r in rows("usage_speed")} == {"sales", "places"}


# --- the folder ----------------------------------------------------------------------------------------------------

def test_names_are_off_and_every_report_has_its_right():
    ws = Workspace.open(str(PACK))
    assert not ws.errors and [r.id for r in ws.reports.values() if not r.active] == ["usage_readers"]
    rules = access.Access.model_validate(yaml.safe_load((PACK / "access.yml.example").read_text("utf-8")))
    assert {tuple(r.rights) for r in ws.reports.values()} == {("usage",), ("usage_names",)} == {(r,) for r in rules.rights}
    assert REPORTS["usage_readers"].rights == ("usage_names",)


def test_the_dashboard_draws_every_cell(monkeypatch, folder):  # noqa: F811
    from tests.test_api_sources import app

    write(a_run(1, "sub=a report=sales view=Chart") + a_run(2, "sub=b report=sales view=Dashboard dashboard=Overview")
          + line(f"run {RUN}3 failed after 0.012 s: (a.B) c", context="report=places view=Map", level="WARNING"))
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=PACK).run()
    assert "Readers by name" not in at.selectbox(key="report").options
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error and not at.main.warning
    assert len(at.get("vega_lite_chart") or at.get("arrow_vega_lite_chart")) == 7


def test_the_pack_does_not_count_itself():
    assert {r for r in re.findall(r"'(\w+)'", (PACK / "snippets" / "own_reports.sql").read_text())} == set(REPORTS)
    write(a_run(1, "sub=a report=usage_readings view=Chart") + a_run(2, "sub=a report=sales view=Chart"))
    assert {r["report"] for r in rows("usage_readings")} == {"sales"}
    assert EXAMPLES.name == "reports"  # the folder the pack looks for by default
