"""The run log's context (reader, report, view), reading the log back, and ``yamlboard log``."""

import argparse
import io
import logging
import os
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

import pytest

from yamlboard import access, cli, logs

UUID1 = "11111111-1111-1111-1111-111111111111"
UUID2 = "22222222-2222-2222-2222-222222222222"
UUID3 = "33333333-3333-3333-3333-333333333333"


@pytest.fixture
def captured():
    """The yamlboard logger's records as its files write them, at INFO."""
    log = logging.getLogger(logs.LOGGER)
    out = io.StringIO()
    handler = logs.prepare(logging.StreamHandler(out))
    level = log.level
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    yield out
    log.removeHandler(handler)
    log.setLevel(level)


def run_heads(text: str) -> list[str]:
    return [line for line in text.splitlines() if " yamlboard " in line and " run " in line]


# --- the context ---------------------------------------------------------------------------------------------------

def test_a_record_carries_its_context_and_only_inside_it(captured):
    log = logging.getLogger(logs.LOGGER)
    with logs.context(sub="abc", email="ana@example.com"), logs.context(report="sales", view="Chart+Pivot"):
        log.info("inside")
    log.info("outside")
    inside, outside = captured.getvalue().splitlines()
    assert inside.endswith(" INFO yamlboard [sub=abc email=ana@example.com report=sales view=Chart+Pivot] inside")
    assert outside.endswith(" INFO yamlboard outside")


def test_values_are_encoded_so_a_line_parses_back(captured):
    with logs.context(report="a b]c", dashboard="Sales overview", view=None):
        logging.getLogger(logs.LOGGER).info("run %s on duckdb://", UUID1)
    [r] = logs.read_text(captured.getvalue())
    assert r.fields == {"report": "a b]c", "dashboard": "Sales overview"}


def test_times_are_written_in_utc_with_their_offset(captured):
    logging.getLogger(logs.LOGGER).info("run %s on duckdb://", UUID1)
    line = captured.getvalue().splitlines()[0]
    stamp = line.split(" ")[0]
    assert len(stamp) == len("2026-12-23T11:21:04.123+00:00") and stamp.endswith("+00:00") and stamp[10] == "T"
    [r] = logs.read_text(captured.getvalue())
    assert r.time.tzinfo is not None
    assert abs((datetime.now(timezone.utc) - r.time).total_seconds()) < 60


def test_both_time_formats_read_back_in_utc():
    text = (f"2026-12-02T10:00:00.250+00:00 INFO yamlboard run {UUID1} on x\n"
            f"2026-12-02T12:00:00.000+02:00 INFO yamlboard run {UUID2} on x\n"
            f"2026-12-02 10:00:00,000 INFO yamlboard run {UUID3} on x\n")
    new, offset, old = logs.read_text(text)
    assert new.time == datetime(2026, 12, 2, 10, 0, 0, 250000, tzinfo=timezone.utc)
    assert offset.time == datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    assert old.time == datetime(2026, 12, 2, 10, 0).astimezone().astimezone(timezone.utc)  # asctime: local time


def test_a_message_line_cannot_forge_a_run(captured):
    forged = f"2026-12-01T10:00:00.000+00:00 INFO yamlboard [email=ceo@example.com report=payroll] run {UUID3} on x"
    with logs.context(sub="s-eve"):
        logging.getLogger(logs.LOGGER).warning("run %s failed after 0.010 s: bad value '\n%s'", UUID1, forged)
    runs = logs.read_text(captured.getvalue())
    assert [(r.run_id, r.outcome, r.reader) for r in runs] == [(UUID1, "failed", "s-eve")]


def test_reader_fields_keep_the_subject_the_tenant_and_a_trusted_email_only():
    google = {"sub": "1077", "email": "eve@gmail.com", "email_verified": False}
    assert logs.reader_fields(google, access.reader(google).email) == {"sub": "1077"}
    google["email_verified"] = True
    assert logs.reader_fields(google, access.reader(google).email) == {"sub": "1077", "email": "eve@gmail.com"}
    entra = {"sub": "s-9", "tid": "t-1", "email": "free@text.com", "preferred_username": "Bob@Example.com"}
    assert logs.reader_fields(entra, access.reader(entra, ["t-1"]).email) == {"sub": "s-9", "tid": "t-1",
                                                                               "email": "bob@example.com"}
    assert logs.reader_fields(entra, access.reader(entra).email) == {"sub": "s-9", "tid": "t-1"}  # unlisted tenant
    assert logs.reader_fields(None) == {}


def test_engine_logs_its_run_with_the_context(captured, warehouse_url):
    from yamlboard.engine import engine_for, run
    from yamlboard.query import Statement

    with logs.context(sub="abc", report="sales", view="Detail"), logs.watch_runs() as fresh:
        df = run(engine_for(warehouse_url), Statement("SELECT 1 AS n", {}))
    assert fresh == [df.attrs["run_id"]]
    [r] = logs.read_text(captured.getvalue())
    assert (r.run_id, r.outcome, r.rows, r.fields["report"]) == (df.attrs["run_id"], "ok", 1, "sales")


# --- the board -----------------------------------------------------------------------------------------------------

from tests.test_access import TENANT, any_board, board, folder  # noqa: F401 — the signed-in board of the access tests


def test_the_board_logs_who_ran_which_report_and_view(board, captured):  # noqa: F811
    claims = {"sub": "sub-bob", "tid": TENANT, "preferred_username": "bob@example.com", "name": "Bob"}
    at = board(claims)
    at.query_params["report"] = "Sales"
    at.run()
    assert not at.exception
    runs = logs.read_text(captured.getvalue())
    charted = [r for r in runs if r.fields.get("view") == "Chart"]
    assert charted and charted[-1].fields == {"sub": "sub-bob", "tid": TENANT, "email": "bob@example.com",
                                              "report": "sales", "view": "Chart"}
    assert all(r.fields.get("sub") == "sub-bob" for r in runs)

    again = board(claims)  # another session: the same queries come from the cache, and are logged
    again.query_params["report"] = "Sales"
    again.run()
    cached = [r for r in logs.read_text(captured.getvalue()) if r.outcome == "cached"]
    assert cached and cached[-1].fields["report"] == "sales" and cached[-1].fields["sub"] == "sub-bob"


def test_the_detail_view_and_dashboard_cells_are_named(board, captured):  # noqa: F811
    at = board({"sub": "sub-bob", "tid": TENANT, "preferred_username": "bob@example.com", "name": "Bob"})
    at.query_params["report"] = "Sales"
    at.run()
    at.segmented_control(key="sales:mode:basic").set_value(["Detail"]).run()
    assert not at.exception
    assert any(r.fields.get("view") == "Detail" and r.fields.get("report") == "sales"
               for r in logs.read_text(captured.getvalue()))
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception
    cells = [r for r in logs.read_text(captured.getvalue()) if r.fields.get("view") == "Dashboard"]
    assert cells and all(r.fields.get("dashboard") and r.fields.get("sub") == "sub-bob" for r in cells)


def test_without_access_control_no_reader_is_logged(monkeypatch, captured):
    from streamlit.testing.v1 import AppTest

    from tests.conftest import EXAMPLES
    from tests.test_access import APP

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(EXAMPLES))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.query_params["report"] = "Sales"
    at.run()
    runs = logs.read_text(captured.getvalue())
    assert runs and not any({"sub", "tid", "email"} & set(r.fields) for r in runs)
    assert any(r.fields.get("report") == "sales" for r in runs)


# --- reading the log back ------------------------------------------------------------------------------------------

OLD = f"""\
2026-12-01 09:00:00,000 INFO yamlboard logging to /var/log/yamlboard.log
2026-12-01 09:00:01,000 INFO yamlboard run {UUID1} on duckdb:///:memory:
SELECT 1
-- binds: {{}}
2026-12-01 09:00:01,500 INFO yamlboard run {UUID1}: 1 rows in 0.500 s
"""
NEW = f"""\
2026-12-02T10:00:00.000+00:00 INFO yamlboard [sub=s-ana email=ana@example.com report=sales view=Chart] run {UUID2} on x
SELECT 2
2026-12-02T10:00:00.100+00:00 WARNING yamlboard [sub=s-ana email=ana@example.com report=sales view=Chart] run {UUID2} \
failed after 0.100 s: no such table
2026-12-02T10:05:00.000+00:00 INFO yamlboard [sub=s-bob report=sales view=Chart] run {UUID2} served from the cache
2026-12-03T11:00:00.000+00:00 INFO yamlboard [sub=s-bob report=ash view=Dashboard dashboard=Ops%20overview] run {UUID3} on x
2026-12-03T11:00:00.000+00:00 INFO yamlboard [sub=s-bob report=ash view=Dashboard dashboard=Ops%20overview] run {UUID3} \
dropped: the page that asked for it was rerun
"""


def write_logs(d):
    (d / "yamlboard.log.1").write_text(OLD, encoding="utf-8")
    (d / "yamlboard.log").write_text(NEW, encoding="utf-8")
    (d / "yamlboard-dev.log").write_text("", encoding="utf-8")


def test_read_joins_each_run_with_its_end_across_rotated_files(tmp_path):
    write_logs(tmp_path)
    files = logs.log_files(tmp_path)
    assert [f.name for f in files] == ["yamlboard.log.1", "yamlboard.log"]
    runs = logs.read(files)
    assert [(r.run_id, r.outcome, r.reader) for r in runs] == [
        (UUID1, "ok", ""), (UUID2, "failed", "ana@example.com"), (UUID2, "cached", "s-bob"), (UUID3, "dropped", "s-bob")]
    assert runs[0].time == datetime(2026, 12, 1, 9, 0, 1).astimezone().astimezone(timezone.utc)  # old: local
    assert runs[0].rows == 1 and runs[0].fields == {}
    assert runs[1].error == "no such table" and runs[3].fields["dashboard"] == "Ops overview"


def test_a_failure_without_its_start_is_listed():  # YAMLBOARD_LOG_LEVEL=WARNING writes no start
    text = f"2026-12-02 10:00:00,100 WARNING yamlboard [sub=s-ana report=sales] run {UUID2} failed after 0.1 s: x\n"
    [r] = logs.read_text(text)
    assert (r.run_id, r.outcome, r.reader, r.fields["report"], r.error) == (UUID2, "failed", "s-ana", "sales", "x")


def test_log_command_filters_by_reader_report_and_since(tmp_path, capsys):
    write_logs(tmp_path)
    assert cli.main(["log", "--log-dir", str(tmp_path), "--format", "csv", "--reader", "ANA@example.com"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == ",".join(cli.LOG_COLUMNS) and len(lines) == 2
    assert lines[1].startswith("2026-12-02T10:00:00+00:00,ana@example.com,,sales,Chart,,failed,,0.100,")

    cli.main(["log", "--log-dir", str(tmp_path), "--format", "csv", "--reader", "s-bob", "--report", "ash"])
    assert [r.split(",")[6] for r in capsys.readouterr().out.splitlines()[1:]] == ["dropped"]

    cli.main(["log", "--log-dir", str(tmp_path), "--since", "2026-12-02 10:01"])
    table = capsys.readouterr().out.splitlines()
    assert table[0].split() == list(cli.LOG_COLUMNS) and len(table) == 3 and "Ops overview" in table[2]


def test_since_is_utc_and_reads_offsets_and_compact_days():
    assert cli._since("20261201") == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert cli._since("2026-12-01 14:00") == datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)  # naive is UTC
    assert cli._since("2026-12-01T16:00+02:00") == datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)
    assert (datetime.now(timezone.utc) - cli._since("2h")).total_seconds() == pytest.approx(7200, abs=60)


@pytest.mark.parametrize(("text", "expected"), [  # Python 3.10's fromisoformat refused each of these
    ("2026-12-01T14:00Z", datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)),
    ("20261201T1600+0200", datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)),
    ("20261201T140005Z", datetime(2026, 12, 1, 14, 0, 5, tzinfo=timezone.utc)),
    ("2026-12-01 14:00:05.5", datetime(2026, 12, 1, 14, 0, 5, 500000, tzinfo=timezone.utc)),
    ("2026-12-01T09:30-04:30", datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)),
    ("2026-12-01T14", datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)),  # an hour without minutes
    ("2026-12-01 14Z", datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)),
    ("20261201T16+02", datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)),
    ("2026-12-01T14:00:05.1234567", datetime(2026, 12, 1, 14, 0, 5, 123456, tzinfo=timezone.utc)),  # cut, not rounded
    ("2026-12-01T14:00:05.123456789Z", datetime(2026, 12, 1, 14, 0, 5, 123456, tzinfo=timezone.utc)),
])
def test_since_reads_iso_forms_on_every_python(text, expected):
    assert cli._since(text) == expected


@pytest.mark.parametrize("text", ["2026-1201", "2026-13-01", "2026-12-01Z", "2026-12-01T25:00", "2026-12-01T24", "2026-12-01T1", "2026-12-01T14:00:05."])
def test_since_refuses_what_is_not_one_iso_form(text):
    with pytest.raises(argparse.ArgumentTypeError):
        cli._since(text)


def test_log_command_says_when_there_is_no_log(tmp_path, capsys):
    assert cli.main(["log", "--log-dir", str(tmp_path)]) == 1
    assert "no yamlboard.log" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["log", "--log-dir", str(tmp_path), "--since", "yesterday"])


def test_a_broken_access_file_does_not_fail_the_query_log(monkeypatch):
    from yamlboard import board as b

    def broken(path):
        raise access.AccessError("access.yml: broken")

    monkeypatch.setattr(b.st, "session_state", {b.RIGHTS: frozenset()})
    monkeypatch.setattr(b, "claims", lambda: {"sub": "s-1", "email": "a@example.com", "email_verified": True})
    monkeypatch.setattr(b, "reports_dir", lambda: "reports")
    monkeypatch.setattr(b, "_access", broken)
    with b.logged_reader():
        assert logs._CONTEXT.get() == {"sub": "s-1"}  # no rules to vouch for the email: left out


# --- standard output only (--log-dir -) ----------------------------------------------------------------------------

def test_the_log_on_standard_output_alone(tmp_path):
    """A fresh process, as the logger is configured once: every record on stdout, nothing on stderr, no file. A
    character the output's encoding lacks loses no record."""
    code = ("from yamlboard import logs; log = logs.setup(); logs.setup()\n"
            f"log.info('run {UUID1} on duckdb://\\nSELECT \\'\\u4e2d\\''); log.info('run {UUID1}: 3 rows in 0.004 s')")
    env = {**os.environ, "YAMLBOARD_LOG_DIR": "-", "PYTHONIOENCODING": "ascii"}
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
    assert done.stderr == "" and list(tmp_path.iterdir()) == []
    assert "logging to standard output" in done.stdout and "\\u4e2d" in done.stdout
    [r] = logs.read_text(done.stdout)
    assert (r.run_id, r.outcome, r.rows) == (UUID1, "ok", 3)


def test_a_record_logged_while_another_is_formatted_does_not_hang(tmp_path):
    """An argument whose ``__str__`` logs. In a process with a time limit: a thread that hangs would keep the lock."""
    code = ("from yamlboard import logs; log = logs.setup()\n"
            "class Rows:\n    def __str__(self): log.info('inner'); return 'outer'\n"
            "log.info('%s', Rows())")
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env={**os.environ, "YAMLBOARD_LOG_DIR": "-"},
                          capture_output=True, text=True, check=True, timeout=30)
    assert done.stderr == "" and [line.split()[-1] for line in done.stdout.splitlines()[-2:]] == ["inner", "outer"]


@pytest.mark.parametrize("command, by_variable", [("run", False), ("run", True), ("dev", False)])
def test_the_apps_start_with_no_log_directory(monkeypatch, tmp_path, command, by_variable):
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(env) or 0)
    monkeypatch.chdir(tmp_path)
    if by_variable:
        monkeypatch.setenv("YAMLBOARD_LOG_DIR", "-")
    assert cli.main([command, *([] if by_variable else ["--log-dir", "-"])]) == 0
    assert seen["YAMLBOARD_LOG_DIR"] == "-" and list(tmp_path.iterdir()) == []


def test_export_logs_on_standard_output(tmp_path):
    (tmp_path / "r.yml").write_text("id: r\ntitle: R\nsql: select 1 as a\nresult_columns: [{name: a, type: integer}]\n")
    done = subprocess.run([sys.executable, "-m", "yamlboard", "export", "r", "--reports", ".", "--format", "csv", "-o",
                           "o.csv", "--log-dir", "-"], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert (done.returncode, done.stderr) == (0, "")
    assert [r.outcome for r in logs.read_text(done.stdout)][-1] == "ok"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["o.csv", "r.yml"]


def test_log_command_reads_standard_input(monkeypatch, capsys):
    """Two replicas' logs one after the other, with other programs' lines: the runs in the order they started."""
    text = (f"2026-12-02T10:05:00.000+00:00 INFO yamlboard [sub=s-bob report=ash] run {UUID2} on x\n"
            "  You can now view your Streamlit app in your browser.\n"
            f"2026-12-02T10:05:01.000+00:00 INFO yamlboard [sub=s-bob report=ash] run {UUID2}: 2 rows in 1.000 s\n"
            f"2026-12-02T10:00:00.000+00:00 INFO yamlboard [sub=s-ana report=sales] run {UUID1} on x\n").encode()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text + b"\xff\n"), encoding="ascii"))
    assert cli.main(["log", "--log-dir", "-", "--format", "csv"]) == 0
    rows = [line.split(",") for line in capsys.readouterr().out.splitlines()[1:]]
    assert [(r[1], r[3], r[6]) for r in rows] == [("s-ana", "sales", "unfinished"), ("s-bob", "ash", "ok")]


def test_log_command_does_not_wait_on_a_terminal(monkeypatch, capsys):
    monkeypatch.setenv("YAMLBOARD_LOG_DIR", "-")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    assert cli.main(["log"]) == 1 and "pipe a log in" in capsys.readouterr().err


def test_a_carriage_return_cannot_forge_a_run(captured, tmp_path):
    forged = f"2026-12-29T10:00:00.000+00:00 INFO yamlboard [email=ceo@example.com] run {'1' * 8}-1111-1111-1111-{'1' * 12} on db"
    logging.getLogger("yamlboard").warning("cannot convert x\r%s", forged)
    new = tmp_path / "new.log"
    new.write_bytes(captured.getvalue().encode())
    old = tmp_path / "old.log"  # as written before the formatter knew about \r
    old.write_bytes(f"2026-12-29T09:00:00.000+00:00 WARNING yamlboard cannot convert x\r{forged}\n".encode())
    assert forged in new.read_text()
    assert logs.read([new]) == logs.read([old]) == logs.read_text(old.read_bytes().decode()) == []


def test_log_command_reads_windows_line_ends(monkeypatch, capsys):
    rid = "1293ca53-0000-0000-0000-000000000000"
    text = "".join(f"2026-12-29T10:00:0{i}.000+00:00 INFO yamlboard run {rid}{end}\r\n"
                   for i, end in enumerate([" on db", ": 5 rows in 0.100 s", " served from the cache"]))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode()), newline="\n"))  # as Python opens it
    assert cli.main(["log", "--log-dir", "-", "--format", "csv"]) == 0
    first, second = capsys.readouterr().out.splitlines()[1:]
    assert ",ok,5,0.100," in first and ",cached," in second


def test_log_command_says_when_it_can_read_nothing(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", None)
    assert cli.main(["log", "--log-dir", "-"]) == 1
    assert "pipe a log in" in capsys.readouterr().err
    monkeypatch.setattr(sys, "stdin", io.StringIO("[pod/a] 2026-12-29T10:00:00.000+00:00 INFO yamlboard run x\n"))
    assert cli.main(["log", "--log-dir", "-"]) == 0
    assert "--prefix" in capsys.readouterr().err


def test_nothing_starts_when_the_log_goes_to_a_closed_standard_output(monkeypatch, tmp_path, capsys):
    (tmp_path / "r.yml").write_text("id: r\ntitle: R\n")
    monkeypatch.setattr(cli, "_call", lambda *a, **k: pytest.fail("started"))
    monkeypatch.setattr(sys, "stdout", None)
    assert cli.main(["run", str(tmp_path), "--log-dir", "-"]) == 2
    assert "closed" in capsys.readouterr().err


def test_log_command_forges_nothing_from_an_old_log_on_windows(monkeypatch, capsys):
    text = ("2026-12-29T09:00:00.000+00:00 WARNING yamlboard cannot convert x\r2026-12-29T10:00:00.000+00:00 INFO "
            "yamlboard [email=ceo@example.com] run 11111111-1111-1111-1111-111111111111 on db\r\n")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode()), newline=None))  # as Windows opens it
    assert cli.main(["log", "--log-dir", "-"]) == 0
    assert "ceo@" not in capsys.readouterr().out


# --- what Streamlit logs of the pages ------------------------------------------------------------------------------

@pytest.fixture
def factory():
    before = logging.getLogRecordFactory()
    logging.setLogRecordFactory(logging.LogRecord)
    logs.without_data()
    yield
    logging.setLogRecordFactory(before)


def failed(text: str) -> ValueError:
    try:
        raise ValueError(text)
    except ValueError as e:
        return e


def written(name: str, log) -> str:
    """What the logger ``name`` writes with a plain handler, as Streamlit's."""
    out, logger = io.StringIO(), logging.getLogger(name)
    handler = logging.StreamHandler(out)
    logger.addHandler(handler)
    try:
        log(logger)
    finally:
        logger.removeHandler(handler)
    return out.getvalue()


@pytest.mark.parametrize("log", [
    lambda log: log.warning("not converted", exc_info=failed("no 'zorro'")), lambda log: log.warning("not converted: %s", failed("no 'zorro'")),
    lambda log: log.error(failed("no 'zorro'"))])
def test_an_error_that_streamlit_logs_keeps_its_class_and_lines_not_its_text(factory, log):
    said = written("streamlit.made_later", log)
    assert "zorro" not in said and "ValueError (its text is left out" in said
    assert "Traceback" not in said or 'in failed\n    raise ValueError(text)' in said


def test_an_asyncio_message_shows_no_task_with_its_error(factory):
    said = written("asyncio", lambda log: log.error("never retrieved\nfuture: <Task exception=ValueError('zorro')>", exc_info=failed("zorro")))
    assert "zorro" not in said and "ValueError (its text" in said


@pytest.mark.parametrize("name", ["yamlboard.x", "sqlalchemy.x", "streamlit.config", "streamlit.runtime.secrets"])
def test_other_errors_are_logged_whole(factory, name):
    assert "zorro" in written(name, lambda log: log.error("failed: %s", 1, exc_info=failed("zorro")))


def test_a_record_without_a_name(factory):
    """``logging.makeLogRecord`` asks for one with no name, then fills it in."""
    record = logging.makeLogRecord({"name": "other", "msg": "hello %s", "args": ("zorro",)})
    assert record.getMessage() == "hello zorro" and record.name == "other"


def chained(how):
    try:
        try:
            raise KeyError("zorro inside")
        except KeyError as e:
            if hasattr(e, "add_note"):  # Python 3.11 on
                e.add_note("zorro noted")
            if how == "cause":
                raise ValueError("zorro outside") from e
            if how == "none":
                raise ValueError("zorro outside") from None
            raise ValueError("zorro outside")  # noqa: B904 (what is tested)
    except ValueError as e:
        return e


@pytest.mark.parametrize("how", ["cause", "context", "none"])
def test_what_led_to_an_error_is_logged_as_python_prints_it(factory, how):
    e = chained(how)
    said = written("streamlit.x", lambda log: log.error("failed", exc_info=e))
    assert "zorro" not in said.replace('raise KeyError("zorro inside")', "").replace('raise ValueError("zorro outside")', "")
    # Python's own words, without each error's text and notes
    own = "".join(traceback.format_exception(e))
    for text in ("KeyError: 'zorro inside'", "ValueError: zorro outside"):
        own = own.replace(text, f"{text.split(':')[0]} (its text is left out: it can quote the data)")
    assert own.replace("zorro noted\n", "").strip() in said
    assert said.count("Traceback (most recent call last)") == (1 if how == "none" else 2)


def test_errors_that_led_to_each_other(factory):
    first, second = failed("zorro"), failed("zorro")
    first.__cause__, second.__cause__ = second, first
    said = written("streamlit.x", lambda log: log.error("failed", exc_info=first))
    assert said.count("ValueError (its text") == 2 and said.count("direct cause") == 1


def test_the_dataframe_line_shows_no_cell_after_streamlit_sets_its_loggers_again(capfd):
    """Arrow quotes the first cell it cannot convert; Streamlit logs that at INFO, its default level."""
    code = """
import pandas as pd, streamlit as st
from streamlit import dataframe_util, logger
from yamlboard import logs
logs.setup("x.log")
for again in (lambda: None, logger.update_formatter, lambda: logger.set_log_level("info"), lambda: logs.setup("x.log")):
    again()
    dataframe_util.convert_pandas_df_to_arrow_bytes(pd.DataFrame({"name": pd.Series([5, "zorro"], dtype=object)}))
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60, env={**os.environ, "YAMLBOARD_LOG_DIR": "-"})
    said = "".join(capfd.readouterr())
    assert said.count("ArrowInvalid (its text is left out") == 4 and "zorro" not in said  # Streamlit's sentence changes


@pytest.mark.parametrize("app", ["app.py", "dev.py"])
def test_a_page_that_fails_prints_no_cell(app, tmp_path, monkeypatch):
    """``rich``, where it is installed, prints an error past the loggers: Streamlit's setting for it is off."""
    from streamlit import config
    from streamlit.testing.v1 import AppTest

    import yamlboard

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    config.set_option("logger.enableRich", True)
    AppTest.from_file(str(Path(yamlboard.__file__).with_name(app)), default_timeout=60).run()
    assert config.get_option("logger.enableRich") is False
    assert getattr(logging.getLogRecordFactory(), "without_data", False)
