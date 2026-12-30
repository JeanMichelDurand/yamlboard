"""``yamlboard alert`` on a DuckDB file, with a channel type that keeps what it is sent."""

from __future__ import annotations

import errno
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest
import yaml

from yamlboard import alerts, channels, url_state
from yamlboard.cli import main
from yamlboard.schema import ReportError, parse_report

SENT: list[tuple[str, channels.Message]] = []
DOWN: set[str] = set()


@channels.register("memory")
class Memory(channels.Channel):
    box: str
    token: str = ""

    def send(self, message: channels.Message) -> None:
        if self.box in DOWN:
            raise ConnectionError(f"refused with {self.token}")
        SENT.append((self.box, message))


CHANNELS = {
    "url": "https://board.example.com/",
    "operations": "ops",
    "channels": {"team": {"type": "memory", "box": "team", "token": "${ALERT_TOKEN}"},
                 "boss": {"type": "memory", "box": "boss"}, "ops": {"type": "memory", "box": "ops"}},
}
ALERT = {"name": "Too few", "by": "region", "period": "yesterday", "when": {"below": 2}, "notify": ["team"]}


def report(*found, **more):
    return {"id": "orders", "title": "Orders", "datasource": "db", "sql": "select * from orders", "fields": [
        {"name": "region", "groupable": True, "filterable": True},
        {"name": "day", "type": "date", "filterable": True},
        {"name": "amount", "type": "number", "measures": ["sum", "avg"]}],
        "alerts": list(found), **more}


class Folder:
    def __init__(self, root, monkeypatch):
        self.root, self.monkeypatch = root, monkeypatch
        self.db = str(root / "orders.duckdb")
        self.sql("create table orders(region text, day date, amount double)")
        (root / "datasources.yml").write_text(yaml.safe_dump({"db": f"duckdb:///{self.db}"}))
        self.write("channels.yml", CHANNELS)
        self.report(ALERT)

    def sql(self, statement):
        with duckdb.connect(self.db) as con:
            con.execute(statement)

    def write(self, name, data):
        (self.root / name).write_text(yaml.safe_dump(data))

    def report(self, *found, **more):
        self.write("orders.yml", report(*found, **more))

    def orders(self, day, **counts):
        for region, n in counts.items():
            self.sql(f"insert into orders select '{region}', date '{day}', 10 from range({n})")

    def run(self, today, *args):
        SENT.clear()
        self.monkeypatch.setenv("YAMLBOARD_TODAY", today)
        return main(["alert", str(self.root), "--state", str(self.root / "state" / "a.json"), *args])


@pytest.fixture
def folder(tmp_path, monkeypatch):
    DOWN.clear()
    monkeypatch.setenv("ALERT_TOKEN", "s3cret-token")
    return Folder(tmp_path, monkeypatch)


def events():
    return [(box, m.kind, [(x.event, x.group, x.value) for x in m.lines]) for box, m in SENT]


def test_start_once_then_end(folder):
    folder.orders("2026-03-01", North=1, South=5)
    assert folder.run("2026-03-02") == 0
    assert events() == [("team", "alert", [("start", "region: North", "1")])]
    message = SENT[0][1]
    assert (message.limit, message.period) == ("below 2", "2026-03-01")
    assert folder.run("2026-03-02") == 0 and not SENT  # still on: said once
    folder.orders("2026-03-02", North=3, South=4)
    assert folder.run("2026-03-03") == 0
    assert events() == [("team", "alert", [("end", "region: North", "3")])]


def test_a_group_value_stays_on_its_line(folder):
    name = "North\n- ended: South\u2028x" + "y" * 300
    with duckdb.connect(folder.db) as con:
        con.execute("insert into orders values (?, date '2026-03-01', 1)", [name])
    folder.run("2026-03-02")
    label = SENT[0][1].lines[0].group
    assert label.startswith("region: North - ended: South xyyy") and label.endswith("…")
    assert len(label.splitlines()) == 1


def test_link_opens_the_period_and_group(folder):
    folder.orders("2026-03-01", North=1)
    folder.run("2026-03-02")
    address = urlsplit(SENT[0][1].lines[0].link)
    query = {k: v[0] for k, v in parse_qs(address.query).items()}
    assert address.netloc == "board.example.com" and query["open"] == "orders" and "report" not in query
    read = url_state.read(parse_report(yaml.safe_dump(report(ALERT))), query)
    assert [(f.field, f.op) for f in read.filters] == [("day", "between"), ("region", "in")] and not read.skipped


def test_a_group_with_no_row_left_counts_as_zero(folder):
    folder.orders("2026-02-28", North=5)
    assert folder.run("2026-03-02") == 0
    assert events() == [("team", "alert", [("start", "region: North", "0")])]
    assert folder.run("2026-03-09") == 0 and not SENT  # gone from both periods, but remembered
    folder.orders("2026-03-09", North=5)
    folder.run("2026-03-10")
    assert events() == [("team", "alert", [("end", "region: North", "5")])]


def test_reminder(folder):
    folder.report({**ALERT, "remind": "2d"})
    for day in ("01", "02", "03"):
        folder.orders(f"2026-03-{day}", North=1)
    folder.run("2026-03-02")
    folder.run("2026-03-03")
    assert not SENT
    folder.run("2026-03-04")
    assert events() == [("team", "alert", [("reminder", "region: North", "1")])]


def test_failed_delivery_is_retried_and_hides_secrets(folder, capsys):
    folder.report({**ALERT, "notify": ["team", "boss"]})
    folder.orders("2026-03-01", North=1)
    DOWN.add("team")
    assert folder.run("2026-03-02") == alerts.DELIVERY_FAILED
    assert [box for box, _ in SENT] == ["boss"]
    err = capsys.readouterr().err
    assert "s3cret-token" not in err and "${ALERT_TOKEN}" in err
    DOWN.clear()
    assert folder.run("2026-03-02") == 0
    assert [box for box, _ in SENT] == ["team"]  # only the one that had not been told


@pytest.mark.parametrize("quoted", ["/services/T1/B2/XyZsecret?sig=a%2Fb", "XyZsecret", "/services/T1/B2/XyZsecret"])
def test_a_webhook_quoted_in_part_is_redacted(monkeypatch, quoted):
    @channels.register("hook")
    class Hook(channels.Channel):
        url: str

        def send(self, message):
            raise ConnectionError(f"POST {quoted} failed")

    monkeypatch.setenv("HOOK", "https://hooks.example.com/services/T1/B2/XyZsecret?sig=a%2Fb")
    found = channels.Channels({"x": {"type": "hook", "url": "${HOOK}"}})
    with pytest.raises(channels.DeliveryError) as e:
        found.deliver("x", channels.Message("alert", "r", "R", "a", ()))
    assert "XyZsecret" not in str(e.value) and "${HOOK}" in str(e.value)
    del channels.TYPES["hook"]


def test_unset_secret_fails_the_delivery(folder, monkeypatch):
    folder.orders("2026-03-01", North=1)
    monkeypatch.delenv("ALERT_TOKEN")
    assert folder.run("2026-03-02") == alerts.DELIVERY_FAILED


def test_failed_check_tells_operations_once_and_keeps_the_state(folder):
    folder.orders("2026-03-01", North=1)
    folder.run("2026-03-02")
    folder.sql("alter table orders rename to gone")
    assert folder.run("2026-03-02") == alerts.CHECK_FAILED
    assert [(box, m.kind, m.lines[0].event) for box, m in SENT] == [("ops", "failure", "start")]
    assert "gone" in SENT[0][1].error or "orders" in SENT[0][1].error
    assert folder.run("2026-03-02") == alerts.CHECK_FAILED and not SENT
    folder.sql("alter table gone rename to orders")
    assert folder.run("2026-03-02") == 0
    assert [(box, m.lines[0].event) for box, m in SENT] == [("ops", "end")]  # the alert itself is not said again


def test_report_limited_by_rights_sends_no_database_text(folder):
    folder.report(ALERT, rights=["dba"])
    folder.sql("drop table orders")
    folder.run("2026-03-02")
    assert "orders" not in SENT[0][1].error


def test_a_report_that_does_not_load(folder):
    (folder.root / "broken.yml").write_text("id: [")
    assert folder.run("2026-03-02") == alerts.CHECK_FAILED
    assert [(box, m.report) for box, m in SENT] == [("ops", "broken.yml")]
    (folder.root / "broken.yml").unlink()
    assert folder.run("2026-03-02") == 0
    assert [m.lines[0].event for _, m in SENT] == ["end"]


def test_works_again_is_retried_for_a_report_that_did_not_load(folder):
    (folder.root / "broken.yml").write_text("id: [")
    folder.run("2026-03-02")
    (folder.root / "broken.yml").unlink()
    DOWN.add("ops")
    assert folder.run("2026-03-02") == alerts.DELIVERY_FAILED
    DOWN.clear()
    assert folder.run("2026-03-02") == 0
    assert [m.lines[0].event for _, m in SENT] == ["end"]
    assert folder.run("2026-03-02") == 0 and not SENT  # said once, then forgotten
    assert "broken.yml" not in json.loads((folder.root / "state" / "a.json").read_text())["failures"]


def test_a_file_that_did_not_load_is_forgotten_without_operations(folder):
    (folder.root / "broken.yml").write_text("id: [")
    folder.run("2026-03-02")
    (folder.root / "broken.yml").unlink()
    folder.write("channels.yml", {k: v for k, v in CHANNELS.items() if k != "operations"})
    assert folder.run("2026-03-02") == 0 and not SENT
    assert "broken.yml" not in json.loads((folder.root / "state" / "a.json").read_text())["failures"]


def test_dry_run_sends_and_keeps_nothing(folder, monkeypatch, capsys):
    folder.orders("2026-03-01", North=1)
    monkeypatch.delenv("ALERT_TOKEN")  # a dry run needs no secret
    assert folder.run("2026-03-02", "--dry-run") == 0
    assert not SENT and not (folder.root / "state").exists()
    assert "would send to team: [yamlboard] Too few: 1 started" in capsys.readouterr().out


def test_lost_state_sends_again(folder):
    folder.orders("2026-03-01", North=1)
    folder.run("2026-03-02")
    (folder.root / "state" / "a.json").write_text("{")
    folder.run("2026-03-02")
    assert len(SENT) == 1
    assert json.loads((folder.root / "state" / "a.json").read_text())["alerts"]["orders"]["Too few"]["team"]


@pytest.mark.parametrize(("extra", "when", "today", "expected"), [
    ({}, {"above": 2}, "2026-03-02", [("start", None, "3")]),
    ({}, {"outside": [4, 9]}, "2026-03-02", [("start", None, "3")]),
    ({}, {"no_data": True}, "2026-03-05", [("start", None, "no data")]),
    ({}, {"change": {"above": 40}}, "2026-03-02", [("start", None, "3 (+50.0% from 2)")]),
    ({}, {"change": {"below": 40}}, "2026-03-03", [("start", None, "0 (-100.0% from 3)")]),
    ({"measure": {"field": "amount", "aggregation": "sum"}}, {"below": 1}, "2026-03-05", [("start", None, "0")]),
    ({"measure": {"field": "amount", "aggregation": "avg"}}, {"below": 1}, "2026-03-05", []),
    ({"period": None}, {"above": 4}, "2026-03-02", [("start", None, "5")]),
])
def test_conditions(folder, extra, when, today, expected):
    folder.report({"name": "a", "period": "yesterday", "notify": "team", "when": when, **extra})
    folder.orders("2026-02-28", North=2)
    folder.orders("2026-03-01", North=3)
    assert folder.run(today) == 0
    assert [(x.event, x.group, x.value) for _, m in SENT for x in m.lines] == expected


def test_period_through_the_ranges_of_the_sql(folder):
    folder.report({"name": "a", "period": "yesterday", "notify": "team", "when": {"below": 2}},
                  sql="select * from orders where day between :a and :b",
                  parameters=[{"name": "a", "type": "date", "default": "2000-01-01"},
                              {"name": "b", "type": "date", "default": "2000-01-31"}],
                  ranges=[{"start": "a", "end": "b"}])
    folder.orders("2026-03-01", North=3)
    assert folder.run("2026-03-02") == 0 and not SENT
    assert folder.run("2026-03-03") == 0 and len(SENT) == 1
    assert "period%3Aa=custom" in SENT[0][1].link


def test_periods(monkeypatch):
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-03-04")  # a Wednesday
    got = {p: tuple(w.text() for w in alerts.windows(p))
           for p in ("yesterday", "last_7_days", "last_week", "last_month", "last_quarter", "last_year")}
    assert got == {"yesterday": ("2026-03-03", "2026-03-02"),
                   "last_7_days": ("2026-02-25 to 2026-03-03", "2026-02-18 to 2026-02-24"),
                   "last_week": ("2026-02-23 to 2026-03-01", "2026-02-16 to 2026-02-22"),
                   "last_month": ("2026-02-01 to 2026-02-28", "2026-01-01 to 2026-01-31"),
                   "last_quarter": ("2025-10-01 to 2025-12-31", "2025-07-01 to 2025-09-30"),
                   "last_year": ("2025-01-01 to 2025-12-31", "2024-01-01 to 2024-12-31")}
    assert alerts.windows("last_hour")[0].text() == "2026-03-04 22:00 to 23:00 UTC"


def test_the_documented_channels_pass_validate():
    for page in ("alerts.md", "alert-channels.md"):
        text = (Path(__file__).parents[1] / "docs" / "how-to" / page).read_text(encoding="utf-8")
        blocks = [yaml.safe_load(b) for b in re.findall(r"```yaml\n(.*?)```", text, re.DOTALL)]
        found = next(b for b in blocks if "channels" in b)
        assert channels.Channels(found["channels"], found.get("operations")).problems() == [], page


def test_validate_accepts(folder, capsys):
    assert main(["validate", str(folder.root)]) == 0
    assert "ok     orders" in capsys.readouterr().out


@pytest.mark.parametrize(("change", "message"), [
    ({"notify": ["nobody"]}, "unknown channel 'nobody'"),
    ({"by": "amount"}, "cannot be grouped"),
    ({"measure": {"field": "amount", "aggregation": "max"}}, "max of 'amount' is not allowed"),
    ({"date": "region"}, "not a date"),
    ({"period": "last_hour"}, "needs timestamps"),
    ({"period": None, "when": {"change": {"above": 1}}}, "needs `period`"),
    ({"parameters": {"x": 1}}, "unknown parameters: x"),
])
def test_validate_refuses(folder, capsys, change, message):
    folder.report({**ALERT, **change})
    assert main(["validate", str(folder.root)]) == 1
    assert message in capsys.readouterr().err


def test_validate_refuses_reader_values_and_bad_channels(folder, capsys):
    folder.report(ALERT, sql="select * from orders where region in (:reader_regions)")
    folder.write("channels.yml", {"channels": {"team": {"type": "pigeon"}, "x": {"type": "memory", "colour": 1}}})
    assert main(["validate", str(folder.root)]) == 1
    err = capsys.readouterr().err
    for message in ("depend on the reader", "unknown type 'pigeon'", "unknown key 'colour'", "'box' is missing"):
        assert message in err


@pytest.mark.parametrize("bad", [
    {"when": {"above": 1, "below": 0}}, {"when": {}}, {"when": {"abvoe": 1}}, {"remind": "soon"},
    {"period": "today"}, {"notify": []}, {"remnid": "1d"},
])
def test_shape_is_refused_at_load(bad):
    with pytest.raises(ReportError):
        parse_report(yaml.safe_dump(report({**ALERT, **bad})))


def test_alert_names_are_unique():
    with pytest.raises(ReportError, match="duplicate alert names"):
        parse_report(yaml.safe_dump(report(ALERT, ALERT)))


def test_a_second_run_at_the_same_time_sends_nothing(folder, capsys):
    folder.orders("2026-03-01", North=1)
    state = folder.root / "state" / "a.json"
    codes = []

    def send(self, message):  # a second run starts while the first one is sending
        SENT.append((self.box, message))
        if len(SENT) > 1:
            return
        state_before = state.read_bytes()
        thread = threading.Thread(target=lambda: codes.append(main(
            ["alert", str(folder.root), "--state", str(state)])))
        thread.start()
        thread.join()
        assert state.read_bytes() == state_before

    folder.monkeypatch.setattr(Memory, "send", send)
    assert folder.run("2026-03-02") == 0 and len(SENT) == 1
    assert codes == [alerts.CHECK_FAILED]
    err = capsys.readouterr().err
    assert "another `yamlboard alert` is running" in err and "nothing was checked or sent" in err
    assert folder.run("2026-03-02") == 0 and not SENT  # released at the end of the run


def test_the_lock_goes_with_its_process(folder):
    """Another process holds the state file, then is killed: the next run is not blocked by what it left."""
    state = folder.root / "state" / "a.json"
    script = ("import sys, pathlib; from yamlboard import alerts\n"
              "with alerts.locked(pathlib.Path(sys.argv[1])): print('held', flush=True); sys.stdin.read()")
    held = subprocess.Popen([sys.executable, "-c", script, str(state)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert held.stdout.readline() == "held\n"
        folder.orders("2026-03-01", North=1)
        assert folder.run("2026-03-02") == alerts.CHECK_FAILED and not SENT
        assert folder.run("2026-03-02", "--dry-run") == 0  # reads only
    finally:
        held.kill()
        held.communicate()
    assert folder.run("2026-03-02") == 0 and len(SENT) == 1


def test_a_lock_left_by_another_user_can_still_be_taken(folder, monkeypatch):
    """Someone ran the command by hand as root: the lock file is theirs, readable, not writable."""
    opened = os.open

    def theirs(path, flags, *args, **kwargs):
        if str(path).endswith(".lock") and flags & os.O_RDWR:
            raise PermissionError(errno.EACCES, "Permission denied")
        return opened(path, flags, *args, **kwargs)

    folder.orders("2026-03-01", North=1)
    (folder.root / "state").mkdir()
    (folder.root / "state" / "a.json.lock").touch()
    monkeypatch.setattr(os, "open", theirs)
    assert folder.run("2026-03-02") == 0 and len(SENT) == 1


def test_the_lock_on_windows(tmp_path, monkeypatch):
    """The calls made there, on a stand-in for `msvcrt`: this has not run on Windows."""
    held = set()

    class Msvcrt:
        LK_NBLCK, LK_UNLCK = 2, 0

        @staticmethod
        def locking(fd, mode, size):
            assert os.lseek(fd, 0, os.SEEK_CUR) == 0 and size == 1  # it locks from the current position
            file = os.fstat(fd).st_ino
            if mode == Msvcrt.LK_UNLCK:
                held.remove(file)
            elif file in held:
                raise PermissionError(errno.EACCES, "Permission denied")
            else:
                held.add(file)

    monkeypatch.setattr(alerts, "fcntl", None)
    monkeypatch.setattr(alerts, "msvcrt", Msvcrt, raising=False)
    with alerts.locked(tmp_path / "a.json") as held_now:
        assert held_now
        with pytest.raises(BlockingIOError, match="another"), alerts.locked(tmp_path / "a.json"):
            pass
        assert held
    assert not held
    monkeypatch.setattr(alerts, "_lock", no_locks)
    with alerts.locked(tmp_path / "a.json") as held_now:
        assert not held_now  # and nothing to unlock at the end


def test_a_run_that_fails_releases_the_lock(folder):
    folder.orders("2026-03-01", North=1)
    folder.monkeypatch.setattr(alerts._Run, "send_mail", lambda self: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        folder.run("2026-03-02")
    folder.monkeypatch.undo()
    folder.monkeypatch.setenv("ALERT_TOKEN", "x")
    assert folder.run("2026-03-02") == 0


def no_locks(fd):
    raise OSError(errno.ENOTSUP, "Operation not supported")


def test_a_disk_without_locks_warns_and_goes_on(folder, capsys):
    folder.monkeypatch.setattr(alerts, "_lock", no_locks)
    folder.orders("2026-03-01", North=1)
    assert folder.run("2026-03-02", "--dry-run") == 0 and "locked" not in capsys.readouterr().err
    assert folder.run("2026-03-02") == 0 and len(SENT) == 1
    assert "warn   " in (err := capsys.readouterr().err) and "cannot be locked" in err
    assert folder.run("2026-03-02") == 0 and not SENT  # the state is kept
    DOWN.add("team")
    folder.orders("2026-03-02", North=5)
    assert folder.run("2026-03-03") == alerts.DELIVERY_FAILED  # the usual exit code


def test_a_reminder_does_not_skip_a_day_for_a_run_that_starts_early():
    at, day = datetime(2026, 3, 2, 9, 1), 86400
    told = {"k": {"sent": "2026-03-02T09:01:00Z"}}
    due = at + timedelta(days=1)
    assert alerts.changes({"k": True}, told, day, due - timedelta(minutes=5)) == {"k": "reminder"}
    assert alerts.changes({"k": True}, told, day, due - timedelta(minutes=6)) == {}
    # Counted from when it was due: checked every few minutes, it does not come earlier each day.
    assert alerts._sent("reminder", told["k"], day, due - timedelta(minutes=5)) == alerts.times.iso(due)
    # Said for another reason, long before it is due: the next one is a full `remind` later.
    assert alerts._sent("reminder", told["k"], day, at + timedelta(hours=1)) == "2026-03-02T10:01:00Z"


def test_a_check_stopped_by_the_time_limit_fails_and_ends_no_alert(folder):
    folder.write("datasources.yml", {"db": {"url": f"duckdb:///{folder.db}", "timeout": 1}})
    folder.orders("2026-03-01", North=1)
    folder.run("2026-03-02")
    assert events() == [("team", "alert", [("start", "region: North", "1")])]
    folder.sql("alter table orders rename to kept")
    folder.sql("create view orders as select 'North' as region, date '2026-03-01' as day, 1.0 as amount "
               "from range(100000000) a, range(100000000) b where a.range + b.range = 7")
    assert folder.run("2026-03-02") == alerts.CHECK_FAILED
    assert [(box, m.kind, m.lines[0].event) for box, m in SENT] == [("ops", "failure", "start")]
    assert "stopped after 1 s" in SENT[0][1].error
    folder.sql("drop view orders")
    folder.sql("alter table kept rename to orders")
    assert folder.run("2026-03-02") == 0
    assert [(box, m.lines[0].event) for box, m in SENT] == [("ops", "end")]  # still on, not said again
