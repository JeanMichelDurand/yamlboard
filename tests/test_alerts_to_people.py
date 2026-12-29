"""Alerts with ``send_to``: each person is written to about their own rows, over a fake SMTP server."""

from __future__ import annotations

import errno
import json
import smtplib
import socketserver
import sqlite3
import threading
from pathlib import Path

import duckdb
import pytest
import yaml

from yamlboard import alerts, channels, sources
from yamlboard.cli import main
from yamlboard.engine import Workspace

SMTP = smtplib.SMTP  # the real client: the fixture replaces it
EXAMPLE = Path(__file__).parents[1] / "examples" / "timesheets"
EMAIL = {"type": "email", "host": "smtp.example.com", "sender": "board@example.com"}
CHANNELS = {"operations": "ops", "channels": {
    "people": {**EMAIL, "domains": ["example.com"], "reply_to": "lead@example.com"},
    "ops": {**EMAIL, "to": ["it@example.com"]}, "lead": {**EMAIL, "to": ["lead@example.com"]}}}
ALERT = {"name": "Timesheet to complete", "send_to": "email", "measure": {"field": "hours", "aggregation": "sum"},
         "period": "last_week", "when": {"below": 35}, "notify": ["people"], "remind": "1d", "message": "Please fill it in."}


class Server:
    sent: list
    refused: set
    down: bool

    def __init__(self, *args, **kwargs):
        type(self).connections += 1
        if self.down:
            raise ConnectionRefusedError("no server")

    def quit(self):
        pass

    def close(self):
        pass

    def starttls(self, context):
        pass

    def send_message(self, mail, to_addrs):
        to = [x.strip() for x in mail["To"].split(",")]
        assert to == to_addrs
        if set(to) <= self.refused:
            raise smtplib.SMTPRecipientsRefused({x: (550, b"unknown") for x in to})
        self.sent.append(mail)
        return {}


class Folder:
    def __init__(self, root, monkeypatch, server):
        self.root, self.monkeypatch, self.server = root, monkeypatch, server
        self.db = str(root / "t.duckdb")
        self.sql("create table hours(email text, project text, day date, hours double)")
        (root / "datasources.yml").write_text(yaml.safe_dump({"db": f"duckdb:///{self.db}"}))
        self.state = root / "state.json"
        self.channels()
        self.report(ALERT)

    def sql(self, statement, *values):
        with duckdb.connect(self.db) as con:
            con.execute(statement, values or None)

    def channels(self, **people):
        found = {**CHANNELS["channels"], "people": {**CHANNELS["channels"]["people"], **people}}
        (self.root / "channels.yml").write_text(yaml.safe_dump({**CHANNELS, "channels": found}))

    def report(self, *alerts):
        (self.root / "hours.yml").write_text(yaml.safe_dump({
            "id": "hours", "title": "Hours", "datasource": "db", "sql": "select * from hours", "fields": [
                {"name": "email", "groupable": True}, {"name": "project", "label": "Project", "groupable": True},
                {"name": "day", "type": "date", "filterable": True},
                {"name": "hours", "label": "Hours", "type": "number", "measures": ["sum", "avg"]}],
            "alerts": list(alerts)}))

    def log(self, day, **hours):
        for who, n in hours.items():
            self.sql("insert into hours values (?, 'A', ?, ?)", f"{who}@example.com", day, n)

    def run(self, today, *args):
        self.server.sent.clear()
        self.server.connections = 0
        self.monkeypatch.setenv("YAMLBOARD_TODAY", today)
        code = main(["alert", str(self.root), "--state", str(self.state), *args])
        return code, sorted(m["To"] for m in self.server.sent)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    server = type("Fake", (Server,), {"sent": [], "refused": set(), "down": False, "connections": 0})
    monkeypatch.setattr(smtplib, "SMTP", server)
    return Folder(tmp_path, monkeypatch, server)


# 2026-03-02 is a Monday: the week before is 2026-02-23 to 2026-03-01.

def test_each_person_reads_their_own_rows_only(folder):
    folder.log("2026-02-24", ann=12, bob=0, cid=40)
    assert folder.run("2026-03-02") == (0, ["ann@example.com", "bob@example.com"])
    ann = next(m for m in folder.server.sent if m["To"] == "ann@example.com")
    assert (ann["Subject"], ann["Reply-To"], ann["Auto-Submitted"]) == (
        "Timesheet to complete", "lead@example.com", "auto-generated")
    assert ann.get_content() == ("Please fill it in.\n\nPeriod: 2026-02-23 to 2026-03-01\nHours: 12 (below 35)\n\n"
                                 "Sent by yamlboard, report Hours\n")
    assert folder.run("2026-03-02") == (0, [])


def test_reminders_stop_and_the_next_period_starts_again(folder):
    folder.report({**ALERT, "max_reminders": 2})
    folder.log("2026-02-24", ann=1)
    folder.log("2026-03-03", ann=1)
    days = [bool(folder.run(f"2026-03-{d:02}")[1]) for d in range(2, 10)]
    assert days == [True, True, True, False, False, False, False, True]


def test_no_word_once_it_is_done(folder):
    folder.log("2026-02-24", ann=1, bob=1)
    folder.run("2026-03-02")
    folder.log("2026-02-25", ann=40)
    assert folder.run("2026-03-03") == (0, ["bob@example.com"])
    folder.run("2026-03-10")
    assert "ann@" not in folder.state.read_text()  # kept to the end of the period, for its reminders


def test_crossing_the_limit_again_counts_as_a_reminder(folder):
    def days(first, last):
        told = []
        for d in range(first, last):  # late one day, not the next
            folder.sql("delete from hours")
            folder.log("2026-02-24", ann=1 if d % 2 == 0 else 40)
            folder.log("2026-03-03", ann=1)
            told.append(bool(folder.run(f"2026-03-{d:02}")[1]))
        return told

    folder.report({**ALERT, "max_reminders": 1})
    assert days(2, 9) == [True, False, True, False, False, False, False]
    assert days(9, 10) == [True]  # another period
    folder.state.unlink()
    folder.report({k: v for k, v in ALERT.items() if k != "remind"})
    assert days(2, 9) == [True] + [False] * 6


def test_whoever_is_no_longer_listed_is_not_written_to(folder):
    folder.log("2026-02-24", ann=1)
    folder.run("2026-03-02")
    assert folder.run("2026-03-10") == (0, [])  # no row for last week: away, or gone
    assert "ann@" not in folder.state.read_text()


def test_without_a_period(folder):
    folder.report({**{k: v for k, v in ALERT.items() if k not in ("period", "remind")}})
    folder.log("2026-02-24", ann=1)
    assert folder.run("2026-03-02")[1] == ["ann@example.com"] and folder.run("2026-03-20")[1] == []
    folder.sql("delete from hours")
    folder.run("2026-03-21")
    folder.log("2026-02-24", ann=1)
    assert folder.run("2026-03-22")[1] == ["ann@example.com"]


def test_nothing_logged_adds_up_to_zero(folder):
    folder.sql("insert into hours values ('ann@example.com', null, '2026-02-24', null)")
    assert folder.run("2026-03-02") == (0, ["ann@example.com"])


def test_by_splits_a_persons_lines(folder):
    folder.report({**ALERT, "by": "project"})
    folder.sql("insert into hours values ('ann@example.com', 'A', '2026-02-24', 1), "
               "('ann@example.com', 'B', '2026-02-24', 2), ('ann@example.com', 'C', '2026-02-24', 3)")
    folder.run("2026-03-02")
    (mail,) = folder.server.sent
    for line in ("Project: A: Hours: 1 ", "Project: B: Hours: 2 ", "Project: C: Hours: 3 "):
        assert line in mail.get_content()


@pytest.mark.parametrize("other", ["Ann@example.com", "ann@Example.com", " ann@example.com "])
@pytest.mark.parametrize("by", [None, "project"])
def test_two_spellings_of_an_address_are_not_written_to(folder, capsys, other, by):
    """Each spelling has a part of the person's rows: 20 and 20 hours are not two weeks under 35."""
    folder.report({**ALERT, "by": by})
    folder.log("2026-02-24", ann=20, bob=1)
    folder.sql("insert into hours values (?, 'B', '2026-02-24', 20)", other)
    assert folder.run("2026-03-02") == (3, ["bob@example.com", "it@example.com"])
    ops = next(m for m in folder.server.sent if m["To"] == "it@example.com").get_content()
    assert "1 address written in several ways" in ops and "lower(trim(" in ops and "ann" not in ops.lower()
    assert "ann@example.com" in capsys.readouterr().err
    folder.sql("update hours set email = lower(trim(email))")
    assert folder.run("2026-03-02")[1] == (["it@example.com"] if by is None else ["ann@example.com", "it@example.com"])


def test_two_spellings_are_said_even_when_neither_is_over_the_limit(folder):
    folder.report({**ALERT, "when": {"above": 35}})
    folder.log("2026-02-24", ann=20)
    folder.sql("insert into hours values ('Ann@example.com', 'B', '2026-02-24', 20)")
    assert folder.run("2026-03-02") == (3, ["it@example.com"])


@pytest.mark.parametrize("period", ["last_week", None])
def test_a_change_of_spelling_is_not_a_new_start(folder, period):
    folder.report({**{k: v for k, v in ALERT.items() if k != "remind"}, "period": period})
    folder.log("2026-02-24", ann=1)
    assert folder.run("2026-03-02")[1] == ["ann@example.com"]
    folder.sql("insert into hours values ('ANN@example.com', 'B', '2026-02-24', 1)")
    assert folder.run("2026-03-02")[1] == ["it@example.com"]
    folder.sql("update hours set email = 'Ann@Example.com '")
    assert folder.run("2026-03-02")[1] == ["it@example.com"]  # works again; and she knows already


@pytest.mark.parametrize("value", [
    "mallory@evil.com", "mallory@mail.example.com", "mallory@example.com.evil.com", "a@example.com, mallory@evil.com",
    "mallory@evil.com\nBcc: b@example.com", "Mallory <mallory@example.com>", "mallory", "mallory@evil.com@example.com", "é@example.com",
    "=?utf-8?q?mallory=40evil.com=2C?=x@example.com", "=?utf-8?b?bWFsbG9yeUBldmlsLmNvbSw=?=@example.com",
    "mallory%evil.com@example.com", "evil.com!mallory@example.com"])
def test_an_address_not_allowed_is_never_written_to(folder, capsys, value):
    folder.log("2026-02-24", ann=1)
    folder.sql("insert into hours values (?, 'A', '2026-02-24', 1)", value)
    code, to = folder.run("2026-03-02")
    assert (code, to) == (3, ["ann@example.com", "it@example.com"])
    ops = next(m for m in folder.server.sent if m["To"] == "it@example.com").get_content()
    assert "1 refused address" in ops and "mallory" not in ops
    assert "FAIL   hours / Timesheet to complete: " in capsys.readouterr().err


def test_no_address(folder):
    folder.sql("insert into hours values (null, 'A', '2026-02-24', 50), ('  ', 'A', '2026-02-24', 1)")
    assert folder.run("2026-03-02") == (3, ["it@example.com"])
    assert folder.server.sent[0].get_content().count("some rows have no address") == 1
    assert folder.run("2026-03-02") == (3, [])  # operations knows


def test_too_many_people_and_nobody_is_written_to(folder):
    folder.channels(max_people=2)
    folder.report(ALERT, {**ALERT, "name": "Other", "when": {"above": 100}})
    folder.log("2026-02-24", ann=1, bob=1, cid=200)  # three people, over the two alerts
    assert folder.run("2026-03-02") == (3, ["it@example.com", "it@example.com"])
    assert "3 people to write to, more than `max_people` (2): nobody was" in folder.server.sent[0].get_content()
    folder.channels(max_people=3)
    assert folder.run("2026-03-02")[1].count("it@example.com") == 2  # and they are told that it works again
    assert folder.run("2026-03-02") == (0, [])


def ops_told(folder, today):
    """What operations is sent by a run: its subject, and its error."""
    folder.run(today)
    return [(m["Subject"].split(":")[0], m.get_content().split("Error: ")[-1].strip()) for m in folder.server.sent
            if m["To"] == "it@example.com"]


def test_operations_is_told_when_the_reasons_change(folder):
    folder.report({k: v for k, v in ALERT.items() if k != "remind"})
    folder.sql("insert into hours values (null, 'A', '2026-02-24', 1)")
    no_address = "not everyone could be written to: some rows have no address"
    too_many = "3 people to write to, more than `max_people` (2): nobody was"
    assert ops_told(folder, "2026-03-02") == [("[yamlboard] Check failed", no_address)]
    folder.channels(max_people=2)
    folder.log("2026-02-24", ann=1, bob=1, cid=1)
    assert ops_told(folder, "2026-03-02") == [("[yamlboard] Check failed", f"{no_address}; {too_many}")]
    assert ops_told(folder, "2026-03-02") == []
    folder.channels()
    assert ops_told(folder, "2026-03-02") == [("[yamlboard] Check still fails", no_address)]  # the other one is over
    folder.sql("insert into hours values (null, 'B', '2026-02-24', 1), ('mallory', 'B', '2026-02-24', 1)")
    assert [x[0] for x in ops_told(folder, "2026-03-02")] == ["[yamlboard] Check failed"]
    folder.sql("insert into hours values ('mallory2', 'B', '2026-02-24', 1)")
    assert ops_told(folder, "2026-03-02") == []  # one more of the same kind
    folder.sql("delete from hours where email is null or email like 'mallory%'")
    assert [x[0] for x in ops_told(folder, "2026-03-02")] == ["[yamlboard] Check works again"]


def test_a_refused_address_counts_whatever_its_value(folder, capsys):
    folder.report({k: v for k, v in ALERT.items() if k != "remind"})
    told = []
    for hours in (1, 40, 1, 40):  # the value crosses the limit; the address is still wrong
        folder.sql("delete from hours")
        folder.sql("insert into hours values ('mallory@evil.com', 'A', '2026-02-24', ?)", hours)
        told.append([x[0] for x in ops_told(folder, "2026-03-02")])
        assert "mallory@evil.com" in capsys.readouterr().err
    assert told == [["[yamlboard] Check failed"], [], [], []]
    folder.sql("update hours set email = 'ann@example.com'")
    assert [x[0] for x in ops_told(folder, "2026-03-02")] == ["[yamlboard] Check works again"]


def test_a_failed_check_does_not_hide_the_next_problem(folder):
    folder.report({k: v for k, v in ALERT.items() if k != "remind"})
    folder.channels(max_people=1)
    folder.log("2026-02-24", ann=1, bob=1)
    folder.sql("alter table hours rename to gone")
    assert "does not exist" in ops_told(folder, "2026-03-02")[0][1]
    state = json.loads(folder.state.read_text())  # as 1.8.0 wrote it: a failed check was the only kind
    del state["failures"]["hours"]["Timesheet to complete"]["ops"][""]["kinds"]
    folder.state.write_text(json.dumps(state))
    assert ops_told(folder, "2026-03-02") == []
    folder.sql("alter table gone rename to hours")
    assert "max_people" in ops_told(folder, "2026-03-02")[0][1]


def test_a_disk_without_locks_writes_to_nobody_but_channels(folder, monkeypatch, capsys):
    """Two runs at once could not be told apart: an ordinary alert goes on, one to people does not."""
    def no_locks(fd):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    lead = {**ALERT, "name": "List", "send_to": None, "by": "email", "notify": ["lead"]}
    folder.report({k: v for k, v in ALERT.items() if k != "remind"}, lead)
    folder.log("2026-02-24", ann=1)
    lock = alerts._lock
    monkeypatch.setattr(alerts, "_lock", no_locks)
    assert folder.run("2026-03-02", "--send-people-to", "me@example.com") == (0, ["me@example.com"])  # needs no lock
    assert folder.run("2026-03-02") == (3, ["it@example.com", "lead@example.com"])
    ops = next(m for m in folder.server.sent if m["To"] == "it@example.com").get_content()
    assert "nobody was: the state file cannot be locked" in ops and "Timesheet to complete" in ops
    assert "warn   " in capsys.readouterr().err
    assert folder.run("2026-03-02") == (3, [])  # operations knows
    monkeypatch.setattr(alerts, "_lock", lock)
    assert folder.run("2026-03-02") == (0, ["ann@example.com", "it@example.com"])  # and is told that it works again


def test_a_refused_address_does_not_stop_the_others_and_is_tried_again(folder):
    folder.log("2026-02-24", **{f"p{i}": 1 for i in range(6)})
    folder.server.refused = {f"p{i}@example.com" for i in range(5)}
    assert folder.run("2026-03-02") == (3, ["p5@example.com"])
    folder.server.refused.clear()
    assert folder.run("2026-03-02") == (0, [f"p{i}@example.com" for i in range(5)])


def test_a_server_that_is_down_is_not_tried_for_everyone(folder, capsys):
    folder.log("2026-02-24", **{f"p{i}": 1 for i in range(9)})
    folder.server.down = True
    assert folder.run("2026-03-02") == (3, []) and folder.server.connections == 3
    assert "6 messages left for the next check" in capsys.readouterr().err
    folder.server.down = False
    assert len(folder.run("2026-03-02")[1]) == 9


def test_dry_run_and_test_address(folder, capsys):
    folder.report(ALERT, {**ALERT, "name": "List", "send_to": None, "by": "email", "notify": ["lead"]})
    folder.log("2026-02-24", ann=1, bob=2)
    assert folder.run("2026-03-02", "--dry-run") == (0, [])
    assert "would send to people (ann@example.com): Timesheet to complete" in capsys.readouterr().out
    for _ in range(2):  # the state is neither read nor kept
        assert folder.run("2026-03-02", "--send-people-to", "me@elsewhere.org") == (0, ["me@elsewhere.org"] * 2)
    assert sorted(m["Subject"] for m in folder.server.sent) == [
        "[test for ann@example.com] Timesheet to complete", "[test for bob@example.com] Timesheet to complete"]
    assert not folder.state.exists()
    assert folder.run("2026-03-02", "--send-people-to", "not an address") == (1, [])
    assert folder.run("2026-03-02") == (0, ["ann@example.com", "bob@example.com", "lead@example.com"])


@pytest.mark.parametrize("option", ["--send-people-to", "--state", "--channels", "--datasources", "--select"])
@pytest.mark.parametrize("value", ["", " "])
def test_an_option_left_empty_sends_nothing(folder, capsys, monkeypatch, option, value):
    """As from a script's variable that is not set: the option's absence would write to everyone."""
    monkeypatch.chdir(folder.root)
    folder.log("2026-02-24", ann=1)
    folder.state.write_text(before := '{"alerts": {}, "failures": {}}')
    assert folder.run("2026-03-02", option, value) == (1, [])
    assert option in capsys.readouterr().err
    assert folder.state.read_text() == before and not (folder.root / "alerts-state.json").exists()


def test_an_empty_test_address_is_refused_by_the_function_too(folder):
    folder.log("2026-02-24", ann=1)
    folder.server.connections = 0
    with pytest.raises(ValueError, match="not one plain"):
        alerts.run_alerts(Workspace.open(str(folder.root)), channels.load(folder.root / "channels.yml"), folder.state,
                          test_to="")
    assert not folder.server.connections and not folder.state.exists()


def test_a_failed_check_writes_to_nobody_but_operations(folder):
    folder.sql("drop table hours")
    assert folder.run("2026-03-02") == (1, ["it@example.com"])


@pytest.fixture
def joined(folder):
    """The people in a SQLite file, their hours in the DuckDB one, and a report whose ``sources`` join them."""
    people = folder.root / "people.db"
    with sqlite3.connect(people) as con:
        con.execute("create table person (code text, email text)")
        con.executemany("insert into person values (?, ?)", [(x, f"{x}@example.com") for x in ("ann", "bob", "cid")])
    con.close()
    folder.sql("create table entry(code text, project text, day date, hours double)")
    folder.sql("""insert into entry values ('ann', 'Bridge', '2026-02-24', 12), ('ann', 'Tunnel', '2026-02-25', 3),
                  ('bob', 'Bridge', '2026-02-24', 7), ('cid', 'Tunnel', '2026-02-24', 40),
                  ('bob', 'Bridge', '2026-02-17', 40)""")
    (folder.root / "datasources.yml").write_text(yaml.safe_dump({
        "db": f"duckdb:///{folder.db}", "staff": f"sqlite:///{people}"}))

    def report(**hours):
        sources.forget()  # a load is reused for 10 seconds: each run here reads again
        (folder.root / "hours.yml").write_text(yaml.safe_dump({
            "id": "hours", "title": "Hours",
            "parameters": [{"name": "since", "type": "date"}, {"name": "until", "type": "date"}],
            "ranges": [{"start": "since", "end": "until", "label": "Period"}],
            "sources": {
                "person": {"datasource": "staff", "sql": "select code, email from person"},
                "logged": {"datasource": "db", "sql": "select code, project, hours from entry "
                                                      "where day between :since and :until", **hours}},
            "sql": "select p.email, l.project, l.hours from person p left join logged l on l.code = p.code",
            "fields": [{"name": "email", "groupable": True},
                       {"name": "project", "label": "Project", "groupable": True},
                       {"name": "hours", "label": "Hours", "type": "number", "measures": ["sum"]}],
            "alerts": [{**ALERT, "by": "project"}]}))

    report()
    folder.report = report
    return folder


def test_a_report_that_joins_datasources_writes_to_each_person_their_own_rows(joined):
    assert joined.run("2026-03-02") == (0, ["ann@example.com", "bob@example.com"])
    text = {m["To"]: m.get_content() for m in joined.server.sent}
    ann, bob = text["ann@example.com"], text["bob@example.com"]
    assert "Project: Bridge" in ann and "Hours: 12 " in ann and "Project: Tunnel" in ann and "Hours: 3 " in ann
    assert "Hours: 7 " not in ann and "Hours: 40 " not in ann and "bob" not in ann
    assert bob.count("Hours: ") == 1 and "Project: Bridge" in bob and "Hours: 7 " in bob  # last week's, not 40
    assert "Tunnel" not in bob and "ann" not in bob
    assert joined.run("2026-03-02") == (0, [])


@pytest.mark.parametrize(("broken", "message"), [
    ({"sql": "select * from gone where :since < :until"}, "gone"),  # one source answers, the other does not
    ({"max_rows": 2}, "2 rows")])  # its first rows are not enough to write to anyone
def test_a_source_that_fails_writes_to_nobody_but_operations(joined, broken, message):
    joined.report(**broken)
    assert joined.run("2026-03-02") == (1, ["it@example.com"])
    told = joined.server.sent[0].get_content()
    assert "source 'logged'" in told and message in told
    joined.report()
    assert joined.run("2026-03-02") == (0, ["ann@example.com", "bob@example.com", "it@example.com"])


@pytest.mark.parametrize(("change", "message"), [
    ({"send_to": "hours"}, "'hours' is not a text field"), ({"send_to": "nope"}, "'nope' is not a text field"),
    ({"by": "email"}, "another field than `send_to`"), ({"when": {"no_data": True}}, "cannot find a person with no row"),
    ({"period": "last_7_days"}, "use last_week"), ({"remind": None, "max_reminders": 1}, "needs `remind`"),
    ({"send_to": None, "max_reminders": 1}, "goes with `send_to`"), ({"notify": ["lead"]}, "has no `domains`"),
    ({"send_to": None}, "which is missing"), ({"notify": ["nobody"]}, "unknown channel 'nobody'")])
def test_validate_refuses_an_alert(folder, capsys, change, message):
    folder.report({**ALERT, **change})
    assert main(["validate", str(folder.root)]) == 1
    assert message in capsys.readouterr().err
    folder.log("2026-02-24", ann=1)
    if "nobody" not in message:  # nor does the command write to anyone
        code, to = folder.run("2026-03-02")
        assert code == 1 and set(to) == {"it@example.com"}


@pytest.mark.parametrize(("entry", "message"), [
    ({"to": ["a@example.com"], "domains": ["example.com"]}, "do not go together"), ({}, "'to' is missing"),
    ({"to": ["a@example.com"], "max_people": 3}, "goes with `domains`"), ({"domains": []}, "at least 1"),
    ({"domains": ["${DOMAIN}"], "password": "${P}", "user": "u"}, "not in the environment"),
    ({"domains": ["*"]}, "written example.com"), ({"domains": ["example.com"], "max_people": 0}, "greater than"),
    ({"to": ["a@example.com"], "reply_to": "x"}, "not one plain")])
def test_a_channels_keys(entry, message):
    (problem,) = channels.Channels({"c": {**EMAIL, **entry}}).problems()
    assert message in problem


def test_operations_needs_recipients_of_its_own():
    found = channels.Channels({"c": {**EMAIL, "domains": ["example.com"]}}, "c")
    assert "writes only to the people" in found.problems()[0]


def test_a_channel_refuses_the_other_kind_of_message(folder):
    message = channels.Message("alert", "r", "R", "A", ())
    with pytest.raises(channels.DeliveryError, match="only those"):
        channels.Channels({"c": {**EMAIL, "domains": ["example.com"]}}).deliver("c", message)


def test_the_example(capsys, monkeypatch, tmp_path):
    monkeypatch.delenv("YAMLBOARD_TODAY", raising=False)
    assert main(["validate", str(EXAMPLE)]) == 0
    assert main(["alert", str(EXAMPLE), "--dry-run", "--state", str(tmp_path / "s.json")]) == 0
    out = capsys.readouterr().out
    assert "(bo@example.com)" in out and "(chloe@example.com)" in out and "Hours: 0 (below 35)" in out
    assert "(ana@" not in out and "dev@" not in out and "Name: Bo: 15" in out


def test_the_state_says_who_was_told(folder):
    folder.log("2026-02-24", ann=1)
    folder.run("2026-03-02")
    folder.run("2026-03-03")
    (entry,) = json.loads(folder.state.read_text())["alerts"]["hours"]["Timesheet to complete"]["people"].values()
    assert (entry["period"], entry["reminders"]) == ("2026-02-23 to 2026-03-01", 1)


class Mailbox:
    """A real SMTP server on this machine, for the real smtplib: what it is told to deliver, and to whom."""

    def __init__(self):
        self.recipients, self.quit, self.refuse = [], b"221 bye", ()
        box = self

        class Session(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"220 ready\r\n")
                data = False
                for line in self.rfile:
                    if data and line != b".\r\n":
                        continue
                    verb, answer = line[:4].upper(), b"250 ok"
                    if data:
                        data = False
                    elif verb == b"RCPT":
                        to = line.split(b"<")[1].split(b">")[0].decode()
                        if to in box.refuse:
                            answer = b"550 unknown"
                        else:
                            box.recipients.append(to)
                    elif verb == b"DATA":
                        data, answer = True, b"354 go"
                    elif verb == b"QUIT":
                        self.wfile.write(box.quit + b"\r\n")
                        return
                    self.wfile.write(answer + b"\r\n")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Session)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.settings = {"host": "127.0.0.1", "port": self.server.server_address[1], "security": "none"}


@pytest.fixture
def mailbox(folder, monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", SMTP)
    box = Mailbox()
    folder.channels(**box.settings)
    yield box
    box.server.shutdown()
    box.server.server_close()


ENCODED = "=?utf-8?q?mallory=40evil.com=2C?=x@example.com"  # read as a header: mallory@evil.com, x@example.com


def test_the_server_is_given_only_the_address_checked(folder, mailbox):
    folder.log("2026-02-24", ann=1)
    folder.sql("insert into hours values (?, 'A', '2026-02-24', 1)", ENCODED)
    folder.run("2026-03-02")
    assert mailbox.recipients == ["ann@example.com"]


def test_a_header_that_reads_as_other_addresses_is_not_sent(folder, mailbox, monkeypatch):
    monkeypatch.setattr(channels.People, "allowed", lambda self, value: value)  # were the first check to miss one
    folder.sql("insert into hours values (?, 'A', '2026-02-24', 1)", ENCODED)
    assert folder.run("2026-03-02")[0] == 3
    assert mailbox.recipients == []


def test_a_channels_own_recipients_are_the_addresses_of_its_list(mailbox):
    entry = {**EMAIL, **mailbox.settings, "to": ['"Durand, Jo" <jo@example.com>', "=?utf-8?q?Roy=2C_Al?= <al@example.com>",
                                                 "bo@example.com", "root"]}
    channels.Channels({"c": entry}).deliver("c", channels.Message("failure", "r", "R", "A", (
        channels.Line("start", None, "", ""),)))
    assert mailbox.recipients == ["jo@example.com", "al@example.com", "bo@example.com", "root"]


def test_an_error_once_the_message_is_accepted_is_not_a_failure(folder, mailbox):
    mailbox.quit = b"421 closing"
    folder.log("2026-02-24", ann=1)
    assert [folder.run("2026-03-02")[0] for _ in range(2)] == [0, 0]
    assert mailbox.recipients == ["ann@example.com"]


def test_an_error_at_the_end_does_not_hide_a_refused_address(folder, mailbox):
    mailbox.quit, mailbox.refuse = b"421 closing", {f"p{i}@example.com" for i in range(4)}
    folder.log("2026-02-24", **{f"p{i}": 1 for i in range(6)})
    assert folder.run("2026-03-02")[0] == 3
    assert mailbox.recipients == ["p4@example.com", "p5@example.com"]
