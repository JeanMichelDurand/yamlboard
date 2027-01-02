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


@pytest.mark.parametrize(("sent", "height"), [(1440, 1440), (812.5, 812), (1, 300), (10**9, 4000), (float("inf"), 4000), (None, 900), ("900; x", 900),
                                              (True, 900), (float("nan"), 900), ([1], 900)])
def test_a_height_is_whatever_a_browser_sends(sent, height):
    assert first_screen._said(sent) == height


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
