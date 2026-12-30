"""The board shows a folder's reports by the access rules that came with them, also while the files are replaced."""

import json
import os
from pathlib import Path

import pytest

from yamlboard import access, cli
from yamlboard import board as b

APP = Path(cli.__file__).parent / "app.py"
REPORT = "id: {id}\ntitle: {title}\nsql: select '{title}' as a, 1 as n\nfields:\n  - {{name: a, group: true}}\n  - {{name: n, aggregations: [sum]}}\n"
RULES = "providers: [google]\nallow: {emails: [ana@example.com, ben@example.com]}\nrights: {hr: {emails: [%s]}}\n"
PAY = REPORT.format(id="pay", title="Pay") + "rights: [hr]\n"
# Ben holds `hr`, which no report names; then it is Ana's, with the report it is for. Ben sees it in neither.
BEFORE = {"datasources.yml": 'default: "duckdb:///:memory:"\n', "sales.yml": REPORT.format(id="sales", title="Sales"),
          "access.yml": RULES % "ben@example.com"}
AFTER = {"access.yml": RULES % "ana@example.com", "pay.yml": PAY}


@pytest.fixture
def folder(monkeypatch, tmp_path):
    """Files of a board that Ben is signed in to: ``folder(files)`` writes them, ``folder.page()`` opens it."""
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(b, "_RULED", set())
    monkeypatch.setattr(b, "missing_auth_packages", lambda *a: [])
    monkeypatch.setattr(b, "missing_providers", lambda names: [])
    monkeypatch.setattr(b, "claims", lambda: {"email": "ben@example.com", "email_verified": True, "sub": "ben", "iss": "x", "name": "Ben"})
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    for cached in (b._access, b._workspace):
        cached.clear()

    def write(files):
        for name, text in files.items():
            (tmp_path / name).parent.mkdir(exist_ok=True)
            (tmp_path / name).write_text(text)

    def page(dashboard=None):
        at = AppTest.from_file(str(APP), default_timeout=60)
        return at.switch_page("board_pages/dashboard.py").run() if dashboard else at.run()

    write.page, write.path = page, tmp_path
    return write


def offered(at):
    assert not at.exception
    return sorted(at.sidebar.selectbox(key="report").options)


@pytest.mark.parametrize("ends_first", ["_access", "_workspace"])
def test_reports_and_rules_are_read_together(folder, ends_first):
    folder(BEFORE)
    at = folder.page()
    assert offered(at) == ["Sales"]
    folder(AFTER)
    getattr(b, ends_first).clear()  # what is kept for a minute ends
    assert offered(at.run()) == ["Sales"]


def test_a_dashboard_file_is_read_with_the_reports_it_draws(folder):
    folder(BEFORE | {"dashboards/first.json": json.dumps({"yamlboard_dashboard": 1, "name": "First", "cells": [{"report": "sales"}]})})
    def named(at):
        assert not at.exception
        return " ".join([*at.selectbox(key="dashboard").options, *(m.value for m in at.markdown), *(e.value for e in at.error)])

    assert "First" in named(folder.page("dashboard"))
    folder(AFTER | {"dashboards/staff.json": json.dumps({"yamlboard_dashboard": 1, "name": "Staff", "cells": [{"report": "pay"}]})})
    said = named(folder.page("dashboard"))
    assert "First" in said and "Staff" not in said and "pay" not in said


def test_rules_replaced_while_the_reports_load_are_read_again(tmp_path):
    tries = []

    def read():
        tries.append(len(tries))
        if len(tries) == 1:
            (tmp_path / "access.yml").write_text(RULES % "ana@example.com")
        return len(tries)

    (tmp_path / "access.yml").write_text(RULES % "ben@example.com")
    rules, got = access.together(tmp_path, read)
    assert rules.rights["hr"].emails == ("ana@example.com",) and got == 2

    def always():
        tries.append(len(tries))
        (tmp_path / "access.yml").write_text(RULES % f"x{len(tries)}@example.com")

    with pytest.raises(access.AccessError, match="changes while it is read"):
        access.together(tmp_path, always)


def test_a_part_that_reruns_alone_looks_at_the_folder_as_it_is_now(folder, monkeypatch):
    held = BEFORE | {"pay.yml": PAY}
    folder(held)
    state, reruns = {b.GATED: True}, []
    monkeypatch.setattr(b.st, "session_state", state)
    monkeypatch.setattr(b.st, "rerun", lambda scope: reruns.append(scope))
    b.settle()
    rules = b._access(os.environ["YAMLBOARD_REPORTS"])
    b._let_in(rules, rules.reader(b.claims()), b.claims())
    report = b.workspace().reports["pay"]
    for change in ({"pay.yml": PAY.replace("[hr]", "[boss]")}, {"access.yml": RULES % "ana@example.com"}, {"access.yml": "a: ["}):
        folder(held)
        b._access.clear()  # read again: nothing changed
        b.recheck(report)
        assert not reruns
        folder(change)
        b._access.clear()
        assert b.workspace().reports["pay"] == report  # a run of the page goes on with one read
        b.recheck(report)
        assert reruns == ["app"]
        reruns.clear()


@pytest.mark.parametrize("command", ["send", "alert"])
def test_the_commands_that_write_to_people_read_them_together(folder, monkeypatch, command):
    """What `yamlboard send` and the readers' part of `yamlboard alert` start with, the files replaced as they open the reports."""
    from yamlboard import reader_alerts_run, send_cmd, store_pg

    folder(BEFORE | {"channels.yml": (
        "url: https://board.example.com\npeople: mail\n"
        "channels: {mail: {type: email, host: h, sender: a@example.com, domains: [example.com]}}\n")})
    module = send_cmd if command == "send" else reader_alerts_run
    opened, seen = module.Workspace.open, {}

    def replaced(*args):
        found = opened(*args)
        folder(AFTER)
        return found

    def run(ws, rules, *rest):
        seen.update(reports=set(ws.reports), hr=rules.rights["hr"].emails)
        raise ValueError("seen")

    class Kept:
        def __init__(self, url): ...
        def prepare(self): ...
        def close(self): ...

    monkeypatch.chdir(folder.path)  # where `alert` keeps its state
    monkeypatch.setattr(module.Workspace, "open", replaced)
    monkeypatch.setattr(module, "Run", run)
    monkeypatch.setattr(store_pg, "PostgresStore", Kept)
    with pytest.raises(ValueError, match="seen"):
        cli.main([command, str(folder.path), "--store", "postgresql+psycopg://x/y"])
    assert seen == {"reports": {"sales", "pay"}, "hr": ("ana@example.com",)}


@pytest.mark.parametrize("rules", [True, False])
def test_a_dashboard_file_that_is_not_text_does_not_stop_the_board(folder, rules):
    folder({k: v for k, v in BEFORE.items() if rules or k != "access.yml"} | {"dashboards/x.json": ""})
    (folder.path / "dashboards" / "x.json").write_bytes('{"a": "é"}'.encode("latin-1"))
    assert offered(folder.page()) == ["Sales"]
    assert b.dashboards.load_dir(folder.path / "dashboards")[1] == {str(folder.path / "dashboards" / "x.json"): "x.json: not UTF-8 text"}
