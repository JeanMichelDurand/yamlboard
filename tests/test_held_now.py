"""What stands for now on a page with a version: the periods that end now keep their statement for ten minutes (docs/design/fresh-data.md)."""

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import yamlboard
from tests.test_fresh_data import Data
from yamlboard import board, results, times, versions
from yamlboard.version_query import look_failure
from yamlboard.versions import Known

APP = Path(yamlboard.__file__).with_name("app.py")
SEEN = datetime(2026, 12, 30, 14, 32, 20)  # when the version was first looked at
VERSION = {"sql": "select max(id) as id from loads", "every": "1s"}


def seconds(at):
    return at.replace(tzinfo=timezone.utc).timestamp()


@pytest.mark.parametrize(("after", "said"), [(0, "14:32"), (40, "14:32"), (599, "14:32"), (600, "14:42"), (1199, "14:42"), (6000, "16:12")])
def test_it_moves_in_steps_from_the_change(after, said):
    known = [Known(1, 0, 5.0, None, seconds(SEEN)), Known(2, 0, 1.0, None, seconds(SEEN) - 4)]
    at = versions.stands_at(known, 5.0 + after, seconds(SEEN) + after)
    assert f"{at:%H:%M}" == said and at.second == 0


@pytest.mark.parametrize("moved", [-3600, 3600])
def test_a_machine_whose_time_was_set_goes_by_its_clock(moved):
    assert versions.stands_at([Known(1, 0, 0.0, None, seconds(SEEN))], 30.0, seconds(SEEN) + 30 + moved) is None


def test_the_same_number_keeps_its_first_look_and_a_new_one_starts_again():
    row, clock = [1], [0.0]
    made = versions.Versions(threads=False, clock=lambda: clock[0], wall=lambda: seconds(SEEN) + clock[0])

    def at():
        made.now("d", "d", "q", lambda begun: [[("v", row[0])]], 1)
        made.turn()
        return f"{made.stands_at([made.now('d', 'd', 'q', lambda begun: [[('v', row[0])]], 1)]):%H:%M}"

    assert at() == "14:32"
    clock[0] = 240
    assert at() == "14:32"
    row[0], clock[0] = 2, 300
    assert at() == "14:37"


def test_a_period_ends_then_in_the_block_only(monkeypatch):
    monkeypatch.setattr(times, "now", lambda zone=None: datetime(2026, 12, 30, 15, 1))
    at = datetime(2026, 12, 30, 14, 32)
    hour = lambda: times.period_bounds("last_hour", False)[1]
    with times.holding(at):
        assert hour() == at
        later = times.still(hour)
        with times.holding(None):
            assert hour() == datetime(2026, 12, 30, 15, 1)
        assert hour() == at
    assert hour() == datetime(2026, 12, 30, 15, 1)
    got = []
    t = threading.Thread(target=lambda: got.append(later()))
    t.start()
    t.join()
    assert got == [at], "a download made later and elsewhere"


def test_a_day_that_is_set_stays_the_day(monkeypatch):
    monkeypatch.setenv(times.TODAY_VAR, "2026-05-03")
    with times.holding(SEEN):
        assert times.period_bounds("last_hour", False)[1] == datetime(2026, 5, 3, 23, 59)


# --- on the pages -------------------------------------------------------------------------------------------------------


class Clock:
    """Python's time and the versions' clock, moved together."""

    def __init__(self):
        self.at = SEEN

    def after(self, **more):
        self.at = SEEN + timedelta(**more)


@pytest.fixture
def clock(monkeypatch):
    made = Clock()
    monkeypatch.setattr(times, "now", lambda zone=None: made.at.replace(second=0))
    monkeypatch.setattr(times, "today", lambda zone=None: times.wall(made.at, zone).date())
    looks = versions.Versions(look_failure, threads=False, clock=lambda: (made.at - SEEN).total_seconds(), wall=lambda: seconds(made.at))
    monkeypatch.setattr(board, "VERSIONS", looks)
    monkeypatch.setattr(board, "KEPT", results.Results(10**6))
    return made


@pytest.fixture
def folder(tmp_path, clock, monkeypatch):
    data = Data(tmp_path / "reports")
    data.write("create table events (seen timestamp, n integer)", "insert into events values ('2026-12-30 14:00', 1)")
    data.datasource(version=VERSION)
    data.report("sales", sql="select seen, n from events", view={"rows": ["seen"], "filters": [{"field": "seen", "op": "period", "values": ["last_hour"]}]}, result_columns=[
        {"name": "seen", "type": "timestamp", "filterable": True, "groupable_rows": True, "grains": ["hour"]},
        {"name": "n", "type": "integer", "measures": ["sum"]}])
    (data.root / "dashboards").mkdir()
    (data.root / "dashboards" / "d.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 1, "height": 200}, "cells": [{"report": "sales"}]}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(data.root))
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.st.cache_data.clear()
    return data


@pytest.fixture
def asked(monkeypatch):
    """What is asked of the database: the values of each statement."""
    out, real = [], board.run
    monkeypatch.setattr(board, "run", lambda engine, stmt: out.append(stmt.binds) or real(engine, stmt))
    return out


def opened(where):
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    if where == "dashboard":
        at.switch_page("board_pages/dashboard.py").run()
    return at


def said(at):
    assert not at.exception and not at.error
    return " ".join(x.value for x in (*at.caption, *at.markdown))


@pytest.mark.parametrize("where", ["report", "dashboard"])
def test_a_page_asks_the_same_for_ten_minutes_and_shows_the_bounds(folder, clock, asked, where):
    opened(where)  # by time: the version is not known yet
    board.VERSIONS.turn()
    asked.clear()
    page = opened(where)
    first = len(asked)
    assert first and "2026-12-30 13:32" in said(page) and "14:32" in said(page)
    clock.after(seconds=5)
    board.VERSIONS.turn()
    clock.after(minutes=1)
    shown = said(opened(where))
    assert "13:32 to 2026-12-30 14:32" in shown and "14:33" not in shown and len(asked) == first, "the same statement, kept"
    clock.after(minutes=10, seconds=5)
    board.VERSIONS.turn()
    page = opened(where)
    assert "2026-12-30 13:42" in said(page) and "14:42" in said(page) and len(asked) > first


def test_without_a_version_now_is_now(folder, clock, asked):
    folder.datasource()
    opened("report")
    clock.after(minutes=2)
    assert "13:34" in said(opened("report"))


def test_the_detail_keeps_it_when_it_is_drawn_alone(folder, clock, asked, rerun_fragment):
    page = opened("report")
    page.session_state["sales:mode:basic"] = ["Detail"]
    board.VERSIONS.turn()
    asked.clear()
    page.run()
    assert asked
    clock.after(seconds=5)
    board.VERSIONS.turn()
    clock.after(minutes=1)
    asked.clear()
    rerun_fragment(page)
    assert not page.exception and asked == []


def test_it_is_never_yesterday(folder, clock, monkeypatch):
    """Seen at 23:55, opened at 00:02: the day of a date and the end of a period must agree."""
    from yamlboard.engine import Workspace

    monkeypatch.setattr(board.st, "session_state", {})
    ws = Workspace.open(folder.root)
    place = ws.url(ws.reports["sales"])
    clock.at = datetime(2026, 12, 30, 23, 55)
    board.stands_at(place, None)
    board.VERSIONS.turn()
    board._look_again()
    assert board.stands_at(place, None) == datetime(2026, 12, 30, 23, 55)
    clock.at = datetime(2026, 12, 31, 0, 0, 30)
    assert board.stands_at(place, None) == datetime(2026, 12, 30, 23, 55), "the same for all of a run"
    board.VERSIONS.turn()
    board._look_again()
    assert board.stands_at(place, None) == datetime(2026, 12, 31)


@pytest.mark.parametrize("where", ["report", "dashboard"])
def test_a_download_has_the_periods_of_its_page(folder, clock, asked, monkeypatch, where):
    """Clicked an hour later: every row of the page's period, and a file that says the period its figures are of."""
    from streamlit.elements.widgets.button import ButtonMixin

    given, button = {}, ButtonMixin._download_button
    monkeypatch.setattr(ButtonMixin, "_download_button",
                        lambda self, label, data, *a, **k: given.__setitem__(k.get("file_name") or a[0], data) or button(self, label, data, *a, **k))
    opened(where)
    board.VERSIONS.turn()
    given.clear()
    page = AppTest.from_file(str(APP), default_timeout=60)
    page.session_state["sales:mode:basic"] = ["Chart", "Detail"]
    page.run()
    if where == "dashboard":
        given.clear()
        page.switch_page("board_pages/dashboard.py").run()
    said(page)
    hour = [v for b in asked[-1:] for v in b.values()][:2]
    assert hour == [datetime(2026, 12, 30, 13, 32), datetime(2026, 12, 30, 14, 32)]
    clock.after(hours=1)
    made = {name: read() for name, read in given.items() if callable(read)}
    html = [x if isinstance(x, str) else x.decode() for name, x in made.items() if name.endswith(".html")]
    assert html and all("2026-12-30 13:32" in x and "2026-12-30 14:32" in x and "15:32" not in x for x in html), sorted(made)
    if where == "report":
        every = next(name for name in made if "detail" in name and name.endswith(".csv") and "page" not in name)
        asked.clear()
        given[every]()
        assert [v for b in asked for v in b.values()][:2] == hour
