"""The order a dashboard's charts are drawn in: the screen its reader sees first."""

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

import pytest

from yamlboard import first_screen


def test_a_screen_holds_the_rows_that_begin_on_it():
    def cut(rows, *window):
        return first_screen.screens(rows, lambda r: r, *window)

    assert cut([300] * 5) == [[300, 300], [300, 300], [300]]
    assert cut([300] * 5, 1440) == [[300] * 3, [300, 300]]
    assert cut([300] * 5, 4000) == [[300] * 5]
    assert cut([1200, 150, 150]) == [[1200], [150], [150]]  # a row taller than a screen leaves none empty
    assert cut([], 900) == []


@pytest.mark.parametrize(("sent", "size"), [([1440, 1440], (1440, False)), ([812.5, 390], (812, True)), ([800, 640], (800, True)), ([1, 641], (300, False)),
                                            ([10**9, float("inf")], (4000, False)), ([900, 0], (900, False))]
                         + [(other, (900, False)) for other in (None, 900, "900; x", "ab", [], [1], [1, 2, 3], [True, 400], [float("nan"), 400], [[1], 400],
                                                                {"height": 1, "width": 2})])
def test_a_size_is_whatever_a_browser_sends(sent, size):
    assert first_screen._said(sent) == size


@pytest.fixture
def session(monkeypatch):
    kept = {}
    monkeypatch.setattr(first_screen.st, "session_state", kept)
    return kept


ROWS = [[300, 200], [300], [300], [300]]


def parts(dashboard, rows=ROWS):
    return first_screen.parts(dashboard, rows, lambda c: c)


def test_only_an_opening_is_drawn_by_screens(session):
    """A click or a change on an open dashboard draws all at once: its reader may be at the bottom."""
    by_screen = [ROWS[:2], ROWS[2:]]
    assert parts("a") == by_screen
    assert parts("a") == by_screen  # run again before its first screen was sent
    first_screen.opened("a")
    assert parts("a") == [ROWS]
    assert parts("b") == by_screen
    assert parts("a") == by_screen  # b was left before its first screen
    first_screen.opened("a")
    first_screen.left()
    assert parts("a") == by_screen


def test_a_dashboard_of_one_screen_makes_the_one_before_open_again(session):
    first_screen.opened("long")
    assert parts("short", ROWS[:1]) == [ROWS[:1]]
    assert len(parts("long")) == 2


def test_on_a_phone_the_charts_of_a_row_are_under_each_other(session):
    session[first_screen.WINDOW] = (800, True)
    assert parts("a") == [ROWS[:1], ROWS[1:3], ROWS[3:]]  # 200 and 300 pixels are two cards, not one
    session[first_screen.WINDOW] = (800, False)
    assert parts("a") == [ROWS[:2], ROWS[2:]]


def done(value):
    f = Future()
    f.set_result(value)
    return f


def test_a_screen_is_given_whole_before_the_next_one_is_started():
    told = []

    def start(part):
        told.append(f"start {part}")
        return {done(n): n for n in part}

    for f, n in first_screen.in_order([[1, 2], [3], [4, 5]], start, lambda: told.append("pause")):
        assert f.result() == n
        told.append(n)
    assert told == ["start [1, 2]", 1, 2, "pause", "start [3]", 3, "pause", "start [4, 5]", 4, 5]


def test_a_slow_chart_holds_back_none():
    """All the others are started and given while the first one is still waited for, with no pause."""
    go, told = threading.Event(), []
    with ThreadPoolExecutor(4) as pool:
        given = first_screen.in_order([["slow", "a"], ["b", "c"], ["d"]], lambda part: {
            pool.submit(lambda n=n: n == "slow" and go.wait(30)): n for n in part}, lambda: told.append("pause"))
        for _, n in given:
            told.append(n)
            if len(told) == 4:
                go.set()
    assert sorted(told[:4]) == ["a", "b", "c", "d"] and told[4:] == ["slow"]


def test_no_query_runs_during_the_pause():
    """A thread that runs one may hold a connection, or a DuckDB file's lock."""
    running, seen = [], []

    def query():
        running.append(1)
        time.sleep(0.005)
        running.pop()

    with ThreadPoolExecutor(4) as pool:
        for _ in first_screen.in_order([[1, 2, 3], [4, 5]], lambda part: {pool.submit(query): n for n in part}, lambda: seen.append(len(running))):
            pass
    assert seen in ([0], [])  # []: a machine so slow that a query took longer than a result that is ready


def test_an_empty_screen_and_none_at_all():
    assert [*first_screen.in_order([], lambda part: {}, lambda: None)] == []
    assert [n for _, n in first_screen.in_order([[], [1]], lambda part: {done(n): n for n in part}, lambda: None)] == [1]


def test_without_a_browser_there_is_no_pause(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: pytest.fail("waited"))
    first_screen.pause()


def test_what_the_caller_puts_back_is_given_too():
    """A report on request is looked for first, then run: its second future comes among the others, whatever screen is being drawn."""
    left, given = {}, []
    for _, n in first_screen.in_order([[1, 2], [3]], lambda part: {done(x): x for x in part}, lambda: None, left=left):
        given.append(n)
        if n == 1:
            left[done("1 again")] = "1 again"
    assert sorted(given, key=str) == [1, "1 again", 2, 3] and left == {}
