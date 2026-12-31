"""A board on a deployed copy: which version it shows, when it takes the next one, and when it shows nothing."""

import errno
import gc
import logging
import os
import time
from dataclasses import replace
from pathlib import Path

import pytest

from tests.test_deploy import TO, Memory
from yamlboard import access, bundle, cli, deployed, places
from yamlboard.deployed import Closed, CopyError, Follower
from yamlboard.names import RULED_VAR

APP = Path(cli.__file__).parent / "app.py"
REPORT = "id: {id}\ntitle: {title}\nsql: select '{title}' as a, 1 as n\nfields:\n  - {{name: a, group: true}}\n  - {{name: n, aggregations: [sum]}}\n"
OPEN = {"datasources.yml": 'default: "duckdb:///:memory:"\n', "sales.yml": REPORT.format(id="sales", title="Sales one")}
RULES = "providers: [google]\nallow: {emails: [ana@example.com, ben@example.com]}\nrights: {hr: {emails: [%s]}}\n"
PAY = REPORT.format(id="pay", title="Pay") + "rights: [hr]\n"
RULED = {**OPEN, "access.yml": RULES % "ana@example.com", "pay.yml": PAY}


def copy(files, commit="1", sign_in=None):
    return bundle.pack(bundle.Bundle(commit * 40, "2026-12-30T10:00:00Z", "1.16.0", "access.yml" in files if sign_in is None else sign_in,
                                     {k: v.encode() if isinstance(v, str) else v for k, v in files.items()}))


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def storage():
    return Memory()


@pytest.fixture
def started(storage, tmp_path):
    """A board started on ``files``: its follower and its clock."""
    def start(files, outage=3600, age=0.0):
        root, clock = tmp_path / "root", Clock()
        root.mkdir()
        storage.content = copy(files)
        first = deployed.take(storage.content, root)
        one = Follower(lambda: storage, first, outage=outage, age=age, clock=clock)
        one.check()
        return one, clock

    return start


def test_a_new_version_is_taken_whole(started, storage):
    one, _ = started(RULED)
    first = one.current()
    one.check()
    assert one.current() is first and one.up_to_date
    storage.content = copy({**RULED, "pay.yml": PAY.replace("Pay", "Pay two"), "access.yml": RULES % "ben@example.com"}, "2")
    one.check()
    new = one.current()
    assert (new.commit, new.folder != first.folder) == ("2" * 40, True)
    assert "ben@" in (new.folder / "access.yml").read_text() and "Pay two" in (new.folder / "pay.yml").read_text()
    assert "ana@" in (first.folder / "access.yml").read_text().split("rights")[1]  # who still shows it keeps all of it


@pytest.mark.parametrize("content", [
    b"garbage", b"", copy(RULED)[:-30],
    copy({**RULED, "bad.yml": "id: bad\n"}, "2"),  # one report that does not load
    copy({**RULED, "access.yml": "providers: 3"}, "2"),
    copy({**RULED, "access.yml": RULES.replace("hr", "boss") % "a@b.example"}, "2"),  # a right nobody holds
    copy({"access.yml": RULED["access.yml"]}, "2"),  # no report
], ids=["garbage", "empty", "cut", "bad report", "bad access.yml", "unknown right", "no report"])  # a copy has the time in it
def test_a_version_that_does_not_load_is_not_taken(started, storage, caplog, content):
    one, clock = started(RULED)
    first = one.current()
    storage.content = content
    with caplog.at_level(logging.INFO, "yamlboard"):
        for _ in range(3):
            clock.now += 30
            one.check()
    assert one.current() is first and not one.up_to_date
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1 and "keeps commit 111111111111" in caplog.text  # said once
    assert [p for p in first.folder.parent.iterdir()] == [first.folder]
    clock.now += 100_000
    one.check()
    assert one.current() is first  # the storage answers: this is not an outage
    storage.content = copy({**RULED, "sales.yml": REPORT.format(id="sales", title="Three")}, "3")
    one.check()
    assert one.current().commit == "3" * 40 and one.up_to_date


@pytest.mark.parametrize(("error", "again"), [(OSError(errno.ENAMETOOLONG, "x"), False), (ValueError("x"), False), (RecursionError(), False),
                                               (OSError(errno.ENOSPC, "x"), True)])
def test_a_copy_that_cannot_be_written_is_read_again_only_if_that_may_help(started, storage, monkeypatch, caplog, error, again):
    one, _ = started(RULED)
    storage.content, reads = copy(RULED, "2"), []
    unpack, read = bundle.unpack, storage.read
    monkeypatch.setattr(storage, "read", lambda seen=None: reads.append(found := read(seen)) or found)

    def fails(*_):
        raise error

    monkeypatch.setattr(bundle, "unpack", fails)
    for _ in range(3):
        one.check()
    assert [r is not None for r in reads] == [True, again, again] and one.current().commit == "1" * 40 and not one.up_to_date
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1
    monkeypatch.setattr(bundle, "unpack", unpack)
    one.check()
    assert one.up_to_date is again  # the disk has room again


def test_going_back_to_the_version_shown_after_a_wrong_one(started, storage):
    one, _ = started(RULED)
    first, good = one.current(), storage.content
    storage.content = b"garbage"
    one.check()
    storage.content = good
    one.check()
    assert one.current() is first and one.up_to_date


def test_rules_never_go_away(started, storage, tmp_path):
    one, _ = started(RULED)
    first = one.current()
    storage.content = copy(OPEN, "2")  # deployed with --no-sign-in
    one.check()
    assert one.current() is first and not one.up_to_date
    assert deployed.take(storage.content, tmp_path / "root").signs_in is False  # a restart opens it: that was asked for


def test_an_open_board_that_gets_rules_keeps_them(started, storage):
    one, _ = started(OPEN)
    storage.content = copy(RULED, "2")
    one.check()
    storage.content = copy(OPEN, "3")
    one.check()
    assert one.current().commit == "2" * 40


def test_a_storage_that_does_not_answer_is_waited_for_an_hour(started, storage, caplog):
    one, clock = started(RULED)
    first = one.current()
    storage.fails = places.Unreachable("no answer")
    clock.now += 3599
    one.check()
    assert one.current() is first and not one.up_to_date
    clock.now += 2
    one.check()
    with pytest.raises(Closed):
        one.current()
    storage.fails = None
    one.check()
    assert one.current() is first and one.up_to_date


def test_no_outage_is_accepted_with_zero(started, storage):
    one, clock = started(RULED, outage=0)
    clock.now += 45  # between two looks: nothing has failed
    assert one.current()
    storage.fails = places.Unreachable("no answer")
    one.check()
    with pytest.raises(Closed):
        one.current()


@pytest.mark.parametrize("fails", [places.Missing("gone"), places.Refused("403")])
def test_a_copy_taken_away_closes_the_board_at_once(started, storage, fails):
    one, _ = started(RULED)
    storage.fails = fails
    one.check()
    with pytest.raises(Closed):
        one.current()
    storage.fails = places.Unreachable("then no answer")  # which does not open it again
    one.check()
    with pytest.raises(Closed):
        one.current()
    storage.fails = None
    one.check()
    assert one.current()


def test_a_wrong_copy_does_not_reopen_a_board_that_was_closed(started, storage):
    """Taken away because it showed too much, then a repair that does not load: the old version must not come back."""
    one, _ = started(RULED)
    good = storage.content
    storage.fails = places.Missing("gone")
    one.check()
    storage.fails, storage.content = None, copy({**RULED, "bad.yml": "id: bad\n"}, "2")
    for _ in range(2):  # read, then unchanged
        one.check()
        with pytest.raises(Closed):
            one.current()
    storage.content = copy({**RULED, "sales.yml": REPORT.format(id="sales", title="Repaired")}, "3")
    one.check()
    assert one.current().commit == "3" * 40
    storage.fails = places.Missing("gone")
    one.check()
    storage.fails, storage.content = None, good  # the very same version, put back
    one.check()
    assert one.current().commit == "1" * 40


def test_a_look_that_never_ends_closes_the_board(started):
    one, clock = started(RULED)
    clock.now += 3600 + 4 * deployed.EVERY + 1
    with pytest.raises(Closed):
        one.current()


def test_an_error_nobody_thought_of_is_an_outage(started, storage):
    one, clock = started(RULED)
    storage.fails = RuntimeError("a driver's own")
    one.check()
    assert one.current()
    clock.now += 3601
    with pytest.raises(Closed):
        one.current()


def test_a_board_whose_first_reader_comes_late_and_finds_no_storage(storage, tmp_path):
    first = deployed.take(copy(RULED), tmp_path)
    storage.fails = places.Unreachable("no answer")
    one = Follower(lambda: storage, first, age=7200, clock=Clock())
    one.check()
    with pytest.raises(Closed):
        one.current()


def test_a_directory_goes_with_the_last_session_that_shows_it(started, storage):
    one, _ = started(RULED)
    first = one.current()
    folders = []
    for i in "234":
        storage.content = copy({**RULED, "sales.yml": REPORT.format(id="sales", title=f"Title {i}")}, i)
        one.check()
        folders.append(one.current().folder)
    session = one.current()
    storage.content = copy({**RULED, "sales.yml": REPORT.format(id="sales", title="Title 5")}, "5")
    one.check()
    gc.collect()
    assert [f.exists() for f in folders] == [False, False, True] and first.folder.exists()  # the first one: its theme
    del session
    gc.collect()
    assert not folders[2].exists()


def test_what_waits_for_a_restart_is_said(started, storage, caplog):
    one, _ = started(RULED)
    storage.content = copy({**RULED, "theme.yml": "title: New\n"}, "2")
    with caplog.at_level(logging.INFO, "yamlboard"):
        one.check()
    assert one.current().commit == "2" * 40 and "restart the board to take theme.yml of commit 222222222222" in caplog.text


def test_old_files_get_a_new_date_once_a_day(started, storage):
    one, clock = started(RULED)
    file = one.current().folder / "access.yml"
    os.utime(file, (1, 1))
    one.check()
    assert file.stat().st_mtime == 1
    clock.now += 86_400
    one.check()
    assert time.time() - file.stat().st_mtime < 60


# --- the pages -----------------------------------------------------------------------------------------------------------

@pytest.fixture
def board(monkeypatch, storage, tmp_path):
    """The board as `yamlboard run` starts it on a copy of ``files``, its pages read by ``email``."""
    from streamlit.testing.v1 import AppTest

    from yamlboard import board as b

    monkeypatch.setattr(b, "_RULED", set())
    monkeypatch.setattr(b, "missing_auth_packages", lambda *a: [])
    monkeypatch.setattr(b, "missing_providers", lambda names: [])
    monkeypatch.setattr(places, "open_place", lambda address: storage)
    monkeypatch.setattr(deployed, "_follower", None)
    monkeypatch.setattr(deployed, "EVERY", 3600)  # the tests say when it looks
    who = {"email": None}
    monkeypatch.setattr(b, "claims", lambda: who["email"] and {"email": who["email"], "email_verified": True, "sub": who["email"], "iss": "x",
                                                              "name": who["email"]})
    for cached in (b._access, b._workspace, b._channels):
        cached.clear()

    def start(files):
        storage.content = copy(files)
        first = deployed.fetch(TO, tmp_path)
        for name, value in deployed.variables(TO, first, 3600).items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("YAMLBOARD_REPORTS", str(first.folder))
        monkeypatch.delenv(RULED_VAR, raising=False)
        return deployed.follower()

    def page(email=None):
        who["email"] = email
        return AppTest.from_file(str(APP), default_timeout=60).run()

    start.page, start.who = page, who
    return start


def offered(at):
    return sorted(at.sidebar.selectbox(key="report").options) if at.sidebar.selectbox else []


def test_a_page_takes_the_new_version_without_a_restart(board, storage):
    one = board(OPEN)
    at = board.page()
    assert not at.exception and offered(at) == ["Sales one"]
    storage.content = copy({**OPEN, "sales.yml": REPORT.format(id="sales", title="Sales two"), "new.yml": REPORT.format(id="new", title="New")}, "2")
    at.run()
    assert offered(at) == ["Sales one"]  # not looked yet
    one.check()
    at.run()
    assert not at.exception and offered(at) == ["New", "Sales two"]


def test_reports_and_rights_change_together(board, storage):
    """The new version gives the right to someone else and renames the report. No cache of a minute mixes the two."""
    one = board(RULED)
    ana, ben = board.page("ana@example.com"), board.page("ben@example.com")
    assert (offered(ana), offered(ben)) == (["Pay", "Sales one"], ["Sales one"])
    storage.content = copy({**RULED, "access.yml": RULES % "ben@example.com", "pay.yml": PAY.replace("title: Pay", "title: Salaries")}, "2")
    one.check()
    board.who["email"] = "ana@example.com"
    ana.run()
    board.who["email"] = "ben@example.com"
    ben.run()
    assert (offered(ana), offered(ben)) == (["Sales one"], ["Salaries", "Sales one"])


def test_a_reader_taken_out_of_the_rules_sees_nothing_more(board, storage):
    """Signed in, with a page open: the next click."""
    one = board(RULED)
    ana, ben = board.page("ana@example.com"), board.page("ben@example.com")
    assert offered(ana) == ["Pay", "Sales one"]
    storage.content = copy({**RULED, "access.yml": (RULES % "ben@example.com").replace("[ana@example.com, ben", "[ben")}, "2")
    one.check()
    board.who["email"] = "ana@example.com"
    ana.run()
    assert not ana.exception and offered(ana) == [] and "Sales one" not in str(ana.main) + str(ana.sidebar)
    board.who["email"] = "ben@example.com"
    ben.run()
    assert offered(ben) == ["Pay", "Sales one"]


def test_two_boards_on_one_copy(storage, tmp_path):
    """Each takes the version when it looks, whole, and neither goes back."""
    storage.content = copy(RULED)
    boards = []
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        boards.append(Follower(lambda: storage, deployed.take(storage.content, tmp_path / name)))
    for n in "234":
        storage.content = copy({**RULED, "access.yml": RULES % f"ana{n}@example.com"}, n)
        for i, one in enumerate(boards):
            before = [b.current().commit[0] for b in boards]
            one.check()
            assert [b.current().commit[0] for b in boards] == [n if j <= i else c for j, c in enumerate(before)]
            assert f"ana{n}@" in (one.current().folder / "access.yml").read_text()


def test_a_part_that_reruns_alone_leaves_the_old_version(board, storage, rerun_fragment):
    one = board(RULED)
    at = board.page("ana@example.com")
    at.sidebar.selectbox(key="report").select("pay").run()
    assert not at.exception and at.session_state["report"] == "pay"
    storage.content = copy({**RULED, "access.yml": RULES % "ben@example.com"}, "2")
    one.check()
    rerun_fragment(at, 0)
    assert not at.exception and offered(at) == ["Sales one"]


def test_a_copy_taken_away_shows_nothing_until_it_is_back(board, storage):
    one = board(RULED)
    at = board.page("ana@example.com")
    assert offered(at)
    storage.fails = places.Missing("gone")
    one.check()
    for page in (at.run(), board.page("ana@example.com")):
        assert not page.exception and not page.selectbox and "shows nothing for now" in page.error[0].value
    assert at.session_state["yb:rights"] is access.REFUSED  # so a query of an old page is refused too
    storage.fails = None
    one.check()
    assert offered(at.run()) and not at.error


def test_an_open_board_whose_copy_is_gone_shows_nothing(board, storage):
    one = board(OPEN)
    at = board.page()
    storage.fails = places.Refused("403")
    one.check()
    at.run()
    assert not at.selectbox and at.error
    storage.fails = None
    one.check()
    assert offered(at.run()) == ["Sales one"]


def test_rules_that_vanish_from_the_directory_do_not_open_the_board(board, storage):
    from yamlboard import board as b

    one = board(RULED)
    storage.content = copy({**RULED, "sales.yml": REPORT.format(id="sales", title="Sales two")}, "2")
    one.check()
    board.page("ana@example.com")
    (one.current().folder / "access.yml").unlink()  # a system that empties its temporary directory
    b._access.clear()
    at = board.page()
    assert not at.selectbox and "it shows nothing" in at.error[0].value


def test_the_browser_keeps_its_settings_from_one_version_to_the_next(board, storage):
    from yamlboard import board as b

    one = board(OPEN)
    name = b.folder_name()
    storage.content = copy({**OPEN, "x.yml": REPORT.format(id="x", title="X")}, "2")
    one.check()
    assert b.folder_name() == name and "bucket" not in name


# --- the commands --------------------------------------------------------------------------------------------------------

@pytest.fixture
def waits(monkeypatch, storage):
    """``yamlboard run``, up to the board it starts: its environment, and what its folder holds then."""
    seen = {}

    def call(cmd, env):
        seen.update(env, files=sorted(p.name for p in Path(env["YAMLBOARD_REPORTS"]).iterdir()), app=Path(cmd[cmd.index("run") + 1]).name)
        return 7

    monkeypatch.setattr(cli, "_call", call)
    monkeypatch.setattr(places, "open_place", lambda address: storage)
    return seen


def test_run_starts_on_the_copy(waits, storage, monkeypatch):
    storage.content = copy(RULED)
    assert cli.main(["run", TO, "--copy-outage", "60"]) == 7
    assert waits["files"] == [".yamlboard", *sorted(RULED)] and waits[RULED_VAR] == "1"
    assert (waits[deployed.ADDRESS_VAR], waits[deployed.OUTAGE_VAR]) == (TO, "60")
    assert not Path(waits["YAMLBOARD_REPORTS"]).exists()  # gone with the board
    monkeypatch.setenv(deployed.OUTAGE_VAR, "0")
    assert cli.main(["run", TO]) == 7 and waits[deployed.OUTAGE_VAR] == "0"
    monkeypatch.setenv(deployed.OUTAGE_VAR, "soon")
    assert cli.main(["run", TO]) == 2


def test_run_does_not_start_without_a_copy_it_can_show(waits, storage, capsys):
    assert cli.main(["run", TO]) == 1 and "nothing is deployed there" in capsys.readouterr().err
    storage.content = copy({**RULED, "bad.yml": "id: bad\n"})
    assert cli.main(["run", TO]) == 1 and "bad.yml" in capsys.readouterr().err
    storage.fails = places.Unreachable("x")
    assert cli.main(["run", TO]) == 1 and not waits
    storage.fails = None
    assert cli.main(["run", TO, "--edit"]) == 2


def test_a_folder_of_files_is_no_copy(waits, tmp_path, monkeypatch):
    monkeypatch.setenv(deployed.ADDRESS_VAR, "s3://left/over")
    for name, text in OPEN.items():
        (tmp_path / name).write_text(text)
    assert cli.main(["run", str(tmp_path)]) == 7
    assert deployed.ADDRESS_VAR not in waits and waits["YAMLBOARD_REPORTS"] == str(tmp_path.resolve())


def test_an_export_reads_the_copy(storage, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(places, "open_place", lambda address: storage)
    storage.content = copy(RULED)
    out = tmp_path / "out.csv"
    assert cli.main(["export", "sales", "--reports", TO, "--view", "detail", "--format", "csv", "-o", str(out)]) == 0
    assert "Sales one" in out.read_text()
    assert cli.main(["export", "pay", "--reports", TO, "--format", "csv", "-o", str(out)]) != 0  # its right is asked, as on a folder


def test_the_metrics_say_which_commit_is_shown(started, storage, monkeypatch):
    from yamlboard import metrics

    one, _ = started(RULED)
    monkeypatch.setattr(deployed, "_follower", one)
    assert f'yamlboard_copy_info{{commit="{"1" * 40}"}} 1' in metrics.render(lambda: 0)
    assert "yamlboard_copy_up_to_date 1" in metrics.render(lambda: 0)
    storage.content = b"garbage"
    one.check()
    assert "yamlboard_copy_up_to_date 0" in metrics.render(lambda: 0)


def test_a_copy_that_cannot_be_unpacked_leaves_nothing(tmp_path):
    with pytest.raises(CopyError):
        deployed.take(copy({**RULED, "bad.yml": "id: bad\n"}), tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_part_that_shows_rows_sends_the_page_back_to_its_start(board, storage, monkeypatch):
    """The same rule without AppTest, which keeps no fragment on every Streamlit: ``recheck``, which each such part calls first."""
    from yamlboard import board as b

    one = board(OPEN)
    state, reruns = {b.GATED: True}, []
    monkeypatch.setattr(b.st, "session_state", state)
    monkeypatch.setattr(b.st, "rerun", lambda scope: reruns.append(scope))
    b.settle()
    report = b.workspace().reports["sales"]
    b.recheck(report)
    assert reruns == []
    storage.content = copy({**OPEN, "new.yml": REPORT.format(id="new", title="New")}, "2")
    one.check()
    b.recheck(report)
    assert reruns == ["app"] and set(b.workspace().reports) == {"sales"}  # until then, all of it is the old version
    b.settle()
    assert set(b.workspace().reports) == {"sales", "new"}
    storage.fails = places.Missing("gone")
    one.check()
    b.recheck(b.workspace().reports["sales"])
    assert reruns == ["app", "app"]


def test_the_history_that_came_with_the_copy(board, storage, monkeypatch):
    """*History* without Git, of the version shown: a new one sends the page back to its start."""
    from yamlboard import history
    from yamlboard.names import HISTORY_VAR

    def version(n, what):
        change = {"id": n * 40, "when": "2026-07-01T10:00:00Z", "who": "Ana", "what": what}
        made = bundle.read(copy(RULED, n))
        return bundle.pack(replace(made, history={"sales": {"changes": [change], "more": True, "partial": False}}))

    def dialog(at):
        at.button(key="yb:history").click().run()
        assert not at.exception
        return [m.value for m in at.markdown], [c.value for c in at.caption]

    monkeypatch.setattr(history, "git", lambda *_, **__: pytest.fail("Git was asked"))
    one = board(RULED)
    assert not [b for b in board.page("ben@example.com").button if b.key == "yb:history"]  # `run --history` only
    monkeypatch.setenv(HISTORY_VAR, "1")
    storage.content = version("2", "The first reason")
    one.check()
    at = board.page("ben@example.com")
    said, captions = dialog(at)
    assert "**The first reason**" in said and "The last change: older ones are in Git." in captions
    storage.content = version("3", "Another reason")
    one.check()
    said, _ = dialog(at.run())
    assert "**Another reason**" in said and "**The first reason**" not in said


def test_a_download_does_not_cross_versions(board, storage, monkeypatch):
    """``board.whole`` asks ``_unchanged`` on the click, long after the page."""
    from yamlboard import board as b

    one = board(OPEN)
    monkeypatch.setattr(b.st, "session_state", {b.GATED: True})
    b.settle()
    report = b.workspace().reports["sales"]
    assert b._unchanged(report)
    storage.content = copy({**OPEN, "new.yml": REPORT.format(id="new", title="New")}, "2")
    one.check()
    assert not b._unchanged(report)
    b.settle()
    assert b._unchanged(b.workspace().reports["sales"])
    storage.fails = places.Refused("403")
    one.check()
    assert not b._unchanged(b.workspace().reports["sales"])


def test_the_settings_of_the_week_and_the_dashboards_change_with_the_reports(board, storage):
    """``board.yml`` says what a day and a week are: another version's would give wrong totals."""
    import json

    from yamlboard import board as b

    def dashboard(name):
        return json.dumps({"yamlboard_dashboard": 1, "name": name, "cells": [{"report": "sales"}]})

    one = board({**RULED, "board.yml": "time_zone: America/New_York\n", "dashboards/a.json": dashboard("One")})
    state = {}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(b.st, "session_state", state)
        b.settle()
        shown = lambda: (b.zone(), [d.name for d in b.dashboard_files()[0]], b._shown(str(b.reports_dir())).reports.reports["sales"].time_zone)
        assert shown() == ("America/New_York", ["One"], "America/New_York")
        storage.content = copy({**RULED, "board.yml": "time_zone: Europe/Paris\n", "dashboards/a.json": dashboard("Two")}, "2")
        one.check()
        assert shown() == ("America/New_York", ["One"], "America/New_York")  # this run of the page began before
        b.settle()
        assert shown() == ("Europe/Paris", ["Two"], "Europe/Paris")


def test_a_wrong_board_yml_is_not_taken(started, storage):
    one, _ = started({**RULED, "board.yml": "first_day: sunday\n"})
    first = one.current()
    storage.content = copy({**RULED, "board.yml": "first_day: someday\n"}, "2")
    one.check()
    assert one.current() is first and not one.up_to_date
