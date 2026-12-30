"""The audit trail: its lines, what the board and ``yamlboard export`` put in it, and what happens when it fails."""

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from tests.conftest import EXAMPLES
from tests.test_access import ACCESS_YML, TENANT
from yamlboard import access, audit, cli, logs

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"
BOB = {"sub": "bob-1", "tid": TENANT, "preferred_username": "bob@example.com", "name": "Bob"}


full_disk = pytest.mark.skipif(not os.path.exists("/dev/full"), reason="Linux's /dev/full: every write fails")


@pytest.fixture(autouse=True)
def off(monkeypatch):
    monkeypatch.delenv(audit.VAR, raising=False)
    monkeypatch.setattr(audit, "_target", None)
    monkeypatch.setattr(audit, "_torn", False)


@pytest.fixture
def trail(tmp_path):
    return tmp_path / "audit.jsonl"


def events(path):
    return [json.loads(text) for text in path.read_text("ascii").splitlines()] if path.exists() else []


def brief(path, *keys):
    return [tuple(e[k] for k in keys) for e in events(path)]


# --- a line --------------------------------------------------------------------------------------------------------

def test_every_line_has_every_key_in_order(trail):
    audit.start(str(trail))
    audit.write("read", report="sales", rows=3, email="")
    (event,) = events(trail)
    assert tuple(event) == audit.KEYS
    assert event["v"] == audit.VERSION and event["time"].endswith("+00:00")
    assert event["report"] == "sales" and event["rows"] == 3 and event["email"] is None and event["sub"] is None


@pytest.mark.parametrize("value", ['x"}\n{"v":1,"event":"sign_in"', "a\r\nb", "a\u2028b\u2029c\x85d", "\x00\x1b[2K", "\ud800"])
def test_a_value_cannot_end_or_forge_a_line(trail, value):
    audit.start(str(trail))
    audit.write("sign_in", sub=value)
    raw = trail.read_bytes()
    assert raw.count(b"\n") == 1 and all(32 <= c < 127 for c in raw[:-1])
    assert events(trail)[0]["sub"] == value


def test_only_known_events_reasons_and_keys():
    for bad in ({"event": "login"}, {"event": "read", "outcome": "no"}, {"event": "read", "reason": "ORA-00942"},
                {"event": "read", "sql": "select 1"}):
        with pytest.raises(ValueError):
            audit.line(**bad)
    assert set(access.REFUSALS) <= set(audit.REASONS)


def test_off_writes_nothing(trail):
    audit.start()
    audit.write("read")
    assert not audit.active() and not trail.exists()


def test_a_renamed_file_is_made_again(trail):
    audit.start(str(trail))
    audit.write("sign_in")
    trail.rename(trail.with_suffix(".1"))
    audit.write("sign_out")
    assert brief(trail, "event") == [("sign_out",)]
    if os.name == "posix":
        assert not stat.S_IMODE(trail.stat().st_mode) & 0o027


def test_a_half_written_line_is_refused_then_ended(trail, monkeypatch):
    audit.start(str(trail))
    real = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: real(fd, data[:20]))
    with pytest.raises(audit.AuditError, match="disk is full"):
        audit.write("read")
    monkeypatch.setattr(os, "write", real)
    audit.write("sign_out")
    half, whole = trail.read_text().splitlines()
    assert len(half) == 20 and json.loads(whole)["event"] == "sign_out"


def test_a_half_line_left_before_a_restart_is_ended_first(trail):
    trail.write_bytes(b'{"v":1,"ti')
    audit.start(str(trail))
    audit.write("sign_in")
    audit.write("sign_out")
    half, *whole = trail.read_text().split("\n")
    assert half == '{"v":1,"ti' and [json.loads(text)["event"] for text in whole[:-1]] == ["sign_in", "sign_out"]


def test_another_session_is_recorded_while_a_new_target_is_checked(trail, tmp_path, monkeypatch):
    audit.start(str(trail))
    real, on = audit.check, []
    monkeypatch.setattr(audit, "check", lambda value=None: (on.append(audit.active()), real(value))[1])
    audit.start(str(tmp_path / "other.jsonl"))
    assert on == [True] and audit.active()


@pytest.mark.skipif(os.name != "posix", reason="a mode is POSIX's")
def test_a_file_already_there_keeps_its_mode(trail):
    trail.touch()
    trail.chmod(0o604)
    audit.start(str(trail))
    audit.write("sign_in")
    assert stat.S_IMODE(trail.stat().st_mode) == 0o604


@full_disk
def test_a_full_disk_is_seen_at_the_write_not_at_the_start():
    audit.start("/dev/full")
    assert audit.active()
    with pytest.raises(audit.AuditError, match="No space left"):
        audit.write("read")


def test_standard_output(capfd):
    audit.start("-")
    audit.write("sign_in", sub="a")
    assert json.loads(capfd.readouterr().out)["sub"] == "a"


def test_a_standard_output_that_would_block_inside_a_line(capfd, monkeypatch):
    audit.start("-")
    real, sent = os.write, []

    def once(fd, data):
        if sent:
            raise BlockingIOError(11, "would block")
        sent.append(real(fd, data[:20]))
        return sent[0]

    monkeypatch.setattr(os, "write", once)
    with pytest.raises(audit.AuditError, match="would block"):
        audit.write("read")
    monkeypatch.setattr(os, "write", real)
    audit.write("sign_out")
    half, whole = capfd.readouterr().out.splitlines()
    assert len(half) == 20 and json.loads(whole)["event"] == "sign_out"


BOTH = """
import logging, threading
from yamlboard import audit, logs
logs.setup()
audit.start("-")
def records():
    for _ in range(150):
        logging.getLogger(logs.LOGGER).info("x" * 18_000)
def lines():
    for _ in range(150):
        audit.write("read")
threads = [threading.Thread(target=f) for f in (records, lines, records, lines)]
for t in threads: t.start()
for t in threads: t.join()
"""


def test_no_line_is_lost_among_the_run_log_s_on_standard_output():
    env = {**os.environ, "YAMLBOARD_LOG_DIR": "-"}
    with subprocess.Popen([sys.executable, "-c", BOTH], env=env, stdout=subprocess.PIPE, bufsize=0) as run:
        got = b""
        while more := os.read(run.stdout.fileno(), 9_000):  # a slow reader: the pipe is full most of the time
            got += more
            time.sleep(0.0002)
    assert run.returncode == 0
    found = [text for text in got.split(b"\n") if text.startswith(b'{"v":')]
    assert len(found) == 300 and all(json.loads(text)["event"] == "read" for text in found)
    assert got.count(b"x" * 18_000 + b"\n") == 300


# --- the commands --------------------------------------------------------------------------------------------------

def test_run_does_not_start_without_its_trail(monkeypatch, tmp_path, trail, capsys):
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(env) or 0)
    run = ["run", str(EXAMPLES), "--log-dir", str(tmp_path / "logs")]
    assert cli.main([*run, "--audit", str(tmp_path / "missing" / "a.jsonl")]) == 2 and not seen
    assert "not starting" in capsys.readouterr().err
    assert cli.main([*run, "--audit", str(trail)]) == 0 and seen[audit.VAR] == str(trail)
    monkeypatch.setenv(audit.VAR, "-")
    assert cli.main(run) == 0 and seen[audit.VAR] == "-"


@pytest.mark.parametrize("option, variable", [("{trail}", None), ("-", None), (None, "{trail}"), (None, "-")])
def test_run_does_not_edit_with_a_trail(monkeypatch, tmp_path, trail, capsys, option, variable):
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(env) or 0)
    run = ["run", str(EXAMPLES), "--edit", "--log-dir", str(tmp_path / "logs")]
    assert cli.main(run) == 0 and seen  # no trail: it starts
    seen.clear()
    if variable:
        monkeypatch.setenv(audit.VAR, variable.format(trail=trail))
    assert cli.main([*run, *(["--audit", option.format(trail=trail)] if option else [])]) == 2
    assert not seen and not trail.exists() and "does not record" in " ".join(capsys.readouterr().err.split())


def _export(tmp_path, *extra, name="sales", reports=EXAMPLES):
    out = tmp_path / "out.csv"
    return cli.main(["export", name, "--reports", str(reports), "--format", "csv", "-o", str(out), *extra]), out


KEEP = ("event", "outcome", "reason", "channel", "report", "view", "format")


def test_export_is_recorded(tmp_path, trail, folder):
    ask = ("--audit", str(trail))
    assert _export(tmp_path, *ask)[0] == 0
    assert _export(tmp_path, *ask, "-p", "nope")[0] == 2
    assert _export(tmp_path, *ask, name="ash-activity", reports=folder)[0] == 4
    assert brief(trail, *KEEP) == [
        ("export", "ok", None, "command", "sales", "aggregate", "csv"),
        ("export", "failed", "configuration", "command", "sales", "aggregate", "csv"),
        ("export", "refused", "rights", "command", "ash-activity", "aggregate", "csv")]
    first = events(trail)[0]
    assert first["rows"] > 0 and first["run_id"]


def test_export_writes_no_file_it_cannot_record(tmp_path, trail, monkeypatch, capsys):
    code, out = _export(tmp_path, "--audit", str(tmp_path / "missing" / "a"))
    assert code == 2 and not out.exists()

    def full(*args, **known):
        raise audit.AuditError("cannot write the audit trail")

    monkeypatch.setattr(audit, "write", full)
    code, out = _export(tmp_path, "--audit", str(trail))
    assert code == 5 and not out.exists() and "nothing was written" in capsys.readouterr().err


@full_disk
def test_export_on_a_full_disk(tmp_path, capsys):
    code, out = _export(tmp_path, "--audit", "/dev/full")
    assert code == 5 and not out.exists() and "nothing was written" in capsys.readouterr().err


# --- the board -----------------------------------------------------------------------------------------------------

@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "reports"
    shutil.copytree(EXAMPLES, out)
    (out / "access.yml").write_text(ACCESS_YML)
    return out


@pytest.fixture
def board(monkeypatch, folder, trail, tmp_path):
    from streamlit.testing.v1 import AppTest

    from yamlboard import board as b

    for name in b.AUTH_PACKAGES:
        pytest.importorskip(name)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setenv(audit.VAR, str(trail))
    monkeypatch.setattr(b, "missing_providers", lambda names: [])
    b._access.clear()
    b._workspace.clear()

    def make(claims, **address):
        monkeypatch.setattr(b, "claims", lambda: claims)
        at = AppTest.from_file(str(APP), default_timeout=60)
        for key, value in address.items():
            at.query_params[key] = value
        return at.run()

    return make


def test_a_reader_signs_in_and_reads(board, trail):
    at = board(BOB, report="Sales")
    assert not at.exception and not at.error
    first, *reads = events(trail)
    assert (first["event"], first["outcome"], first["channel"]) == ("sign_in", "ok", "board")
    assert "Chart" in {e["view"] for e in reads}
    for e in reads:
        assert (e["event"], e["outcome"], e["report"]) == ("read", "ok", "sales") and e["run_id"]
        assert (e["sub"], e["tid"], e["email"]) == ("bob-1", TENANT, "bob@example.com")
        assert e["session"] == first["session"]
    n = len(events(trail))
    at.run()  # the same results again, from the cache
    assert len(events(trail)) == n


def test_nothing_of_the_query_is_recorded(board, trail):
    board(BOB, report="Sales")
    text = trail.read_text().lower()
    assert "select" not in text and "bind" not in text and "2026-" not in text.replace('"time":"2026-', "")


def test_refusals_are_recorded_once(board, trail):
    at = board({"sub": "x", "email": "x@elsewhere.org", "email_verified": True, "name": "X"})
    at.run()
    assert brief(trail, "event", "outcome", "reason", "sub", "email") == [
        ("sign_in", "refused", "account", "x", "x@elsewhere.org")]


def test_an_address_naming_a_hidden_report_is_a_refusal(board, trail):
    board(BOB, report="Database activity")
    refused = [e for e in events(trail) if e["outcome"] == "refused"]
    assert [(e["event"], e["report"], e["reason"], e["sub"]) for e in refused] == [
        ("read", "ash-activity", "rights", "bob-1")]


def test_an_address_naming_no_report_is_a_refusal_without_its_text(board, trail):
    at = board(BOB, report="no-such-" + "x" * 5000)
    at.run()
    refused = [e for e in events(trail) if e["outcome"] == "refused"]
    assert [(e["event"], e["report"], e["reason"], e["sub"]) for e in refused] == [
        ("read", None, "unknown_report", "bob-1")]
    assert "no-such" not in trail.read_text()


@pytest.mark.parametrize("name", ["Sales", "sales"])
def test_an_address_naming_a_report_they_may_see_is_no_refusal(board, trail, name):
    board(BOB, report=name)
    assert events(trail) and all(e["outcome"] == "ok" for e in events(trail))


def test_a_title_that_is_also_a_hidden_reports_is_no_refusal(board, trail, folder):
    """The page opens the one they may see. By its id, the hidden one is a refusal."""
    text = (folder / "sales.yml").read_text(encoding="utf-8")
    (folder / "sales.yml").write_text(text.replace("title: Sales", "title: Database activity", 1), encoding="utf-8")
    board(BOB, report="Database activity")
    assert events(trail) and all(e["outcome"] == "ok" for e in events(trail))
    trail.unlink()
    board(BOB, report="Database activity (sales)")  # as the list calls it when they see both
    assert events(trail) and all(e["outcome"] == "ok" for e in events(trail))
    at = board(BOB, open="ash-activity")
    refused = [e for e in events(trail) if e["outcome"] == "refused"]
    assert not at.exception and at.session_state["report"] != "ash-activity"
    assert [(e["event"], e["report"], e["reason"]) for e in refused] == [("read", "ash-activity", "rights")]


def _linked(folder):
    """An orders report whose customers link to a report that needs a right; the address behind one of them."""
    import yaml

    from yamlboard import links
    from yamlboard.schema import load_report

    name = {"name": "customer", "filterable": True}
    to = {"report": "clients", "filters": {"customer": "customer"}}
    sql = "select 'Secret client' as customer"
    for rid, more in (("orders", {"fields": [{**name, "link": to}]}), ("clients", {"rights": ["dba"], "fields": [name]})):
        (folder / f"{rid}.yml").write_text(yaml.safe_dump(
            {"id": rid, "title": rid.title(), "sql": sql, **more}))
    source, target = (load_report(folder / f"{rid}.yml") for rid in ("orders", "clients"))
    return dict(parse_qsl(links.href(source, source.field_map["customer"].link, target, {"customer": "Secret client"})[1:]))


@pytest.mark.parametrize("may", [True, False])
def test_a_link_followed_is_recorded_as_any_address_without_its_value(board, trail, folder, may):
    address = _linked(folder)
    who = {**BOB, "roles": ["yamlboard.dba", "yamlboard.reader"]} if may else BOB
    at = board(who, report="Orders")
    assert not at.exception and "clients" not in {e["report"] for e in events(trail)}  # a link shown is not followed
    trail.unlink()
    at = board(who, **address)
    assert not at.exception
    found = {(e["event"], e["outcome"], e["reason"]) for e in events(trail) if e["report"] == "clients"}
    assert found == {("read", "ok", None) if may else ("read", "refused", "rights")}
    assert "ecret" not in trail.read_text()


@full_disk
def test_a_disk_that_fills_while_the_board_runs_stops_it_until_there_is_room(board, trail):
    at = board(BOB, report="Sales")
    assert not at.error
    kept = trail.rename(trail.with_suffix(".kept"))
    trail.symlink_to("/dev/full")
    box = at.selectbox(key="report")
    other = next(name for name in box.options if name != "Sales")
    box.select(other).run()
    assert not at.exception and not at.dataframe and "record cannot be written" in at.error[0].value
    trail.unlink()
    kept.rename(trail)
    at.run()
    assert not at.exception and not at.error
    assert len({e["report"] for e in events(trail) if e["event"] == "read"}) == 2


def test_a_dashboard_s_reads_name_it(board, trail):
    from streamlit.testing.v1 import AppTest

    at = board(BOB)
    assert isinstance(at, AppTest)
    trail.unlink()
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception
    reads = [e for e in events(trail) if e["view"] == "Dashboard"]
    assert reads and all(e["dashboard"] and e["report"] and e["sub"] == "bob-1" for e in reads)
    assert len({e["session"] for e in events(trail)}) == 1


def test_a_dashboard_of_hidden_reports_named_in_an_address_is_a_refusal(board, trail, folder):
    (folder / "dashboards" / "hidden.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "Hidden", "cells": [{"report": "ash-activity", "view": {"chart": "line"}}]}))
    at = board(BOB)
    at.query_params["dashboard"] = "Hidden"
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception
    refused = [e for e in events(trail) if e["outcome"] == "refused"]
    assert [(e["report"], e["dashboard"], e["reason"], e["sub"]) for e in refused] == [(None, "Hidden", "rights", "bob-1")]


def test_a_variable_s_values_name_their_report_and_dashboard(board, trail, folder):
    for path in (folder / "dashboards").glob("*.json"):
        path.unlink()
    (folder / "dashboards" / "v.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "V", "variables": [{"field": "region"}],
         "cells": [{"report": "sales", "view": {"chart": "line"}}]}))
    at = board(BOB)
    trail.unlink()
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception
    reads = events(trail)
    assert None in {e["view"] for e in reads}, reads
    assert {(e["report"], e["dashboard"]) for e in reads} == {("sales", "V")}


def test_nothing_is_shown_that_cannot_be_recorded(board, trail, monkeypatch):
    real = audit.write

    def full(event, outcome="ok", **known):
        if event == "read":
            raise audit.AuditError(f"cannot write the audit trail {trail}: No space left on device")
        real(event, outcome, **known)

    monkeypatch.setattr(audit, "write", full)
    at = board(BOB, report="Sales")
    assert not at.exception and not at.dataframe
    assert "record cannot be written" in at.error[0].value and str(trail) not in at.error[0].value


def test_the_board_stops_without_its_trail(board, trail, monkeypatch, tmp_path):
    monkeypatch.setenv(audit.VAR, str(tmp_path / "missing" / "a"))
    at = board(BOB)
    assert "cannot write the audit trail" in at.error[0].value and not at.selectbox


def test_a_request_the_report_does_not_allow(board, trail, monkeypatch):
    from yamlboard import board as b
    from yamlboard import query as q

    audit.start(str(trail))
    monkeypatch.setattr(b, "claims", lambda: None)
    with logs.context(report="sales"), b.shown_errors():
        raise q.NotAllowed("median of 'secret value' is not allowed")
    assert brief(trail, "event", "outcome", "reason", "report") == [("read", "refused", "request", "sales")]
    assert "secret" not in trail.read_text()


@pytest.mark.parametrize("page", ["report", "dashboard"])
def test_a_request_refused_before_any_query(board, trail, monkeypatch, page):
    from yamlboard import query as q

    def no(*_args, **_known):
        raise q.NotAllowed("no 'secret value'")

    at = board(BOB, report="Sales")
    trail.unlink()
    monkeypatch.setattr(q, "coerce_parameters", no)
    at.run() if page == "report" else at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and "secret value" in at.error[0].value
    refused = [e for e in events(trail) if e["event"] == "read"]
    assert refused and all((e["outcome"], e["reason"], e["sub"]) == ("refused", "request", "bob-1") for e in refused)
    assert all(e["report"] for e in refused) and "secret" not in trail.read_text()
    if page == "dashboard":
        assert all(e["dashboard"] and e["view"] == "Dashboard" for e in refused)


def _broken(folder):
    """The sales report on a table that is gone."""
    import yaml

    path = folder / "sales.yml"
    sql = "select * from gone_table where order_date between :start and :end"
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), "sql": sql}))


def test_a_report_on_a_missing_table_leaves_a_line(board, trail, folder):
    _broken(folder)
    at = board(BOB, report="Sales")
    assert not at.exception and at.error
    reads = [e for e in events(trail) if e["event"] == "read"]
    assert [(e["outcome"], e["reason"], e["report"], e["sub"]) for e in reads] == [("failed", "database", "sales", "bob-1")]
    assert "gone_table" not in trail.read_text()


def test_a_dashboard_on_a_missing_table_leaves_a_line_for_each_chart(board, trail, folder):
    _broken(folder)
    for path in (folder / "dashboards").glob("*.json"):
        path.unlink()
    (folder / "dashboards" / "v.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "V", "variables": [{"field": "region"}],
         "cells": [{"report": "sales", "view": {"chart": "line"}}]}))
    at = board(BOB)
    trail.unlink()
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception
    assert {(e["outcome"], e["reason"], e["report"], e["dashboard"]) for e in events(trail)} == {
        ("failed", "database", "sales", "V")}
    assert {e["view"] for e in events(trail)} == {None, "Dashboard"}


def test_a_failure_that_cannot_be_recorded_is_said(board, trail, folder, monkeypatch):
    _broken(folder)
    real = audit.write

    def full(event, outcome="ok", **known):
        if event == "read":
            raise audit.AuditError("No space left on device")
        real(event, outcome, **known)

    monkeypatch.setattr(audit, "write", full)
    at = board(BOB, report="Sales")
    assert not at.exception and "record cannot be written" in at.error[0].value


def test_a_download_is_recorded_when_it_is_built(trail, monkeypatch):
    import pandas as pd

    from yamlboard import board as b

    audit.start(str(trail))
    monkeypatch.setattr(b, "claims", lambda: None)
    df = pd.DataFrame({"a": [1, 2]})
    df.attrs["run_id"] = "r-1"
    with logs.context(report="sales", view="Detail"):
        build = b.SOURCE.recorded("detail", "CSV", df, lambda: "a\n1\n2\n")
    assert events(trail) == []
    assert build() == build() == "a\n1\n2\n"
    assert brief(trail, "event", "report", "view", "format", "rows", "run_id") == [
        ("export", "sales", "Detail", "csv", 2, "r-1")] * 2

    def full(*args, **known):
        raise audit.AuditError("full")

    monkeypatch.setattr(audit, "write", full)
    with pytest.raises(b.NotAudited):
        build()


def test_a_reader_signs_out_even_without_a_trail(trail, monkeypatch):
    import streamlit as st

    from yamlboard import board as b

    left = []
    monkeypatch.setattr(st, "logout", lambda: left.append(1))
    monkeypatch.setattr(b, "claims", lambda: None)
    audit.start(str(trail))
    b._sign_out()
    assert brief(trail, "event") == [("sign_out",)]
    monkeypatch.setattr(audit, "write", lambda *a, **k: (_ for _ in ()).throw(audit.AuditError("full")))
    b._sign_out()
    assert left == [1, 1]
