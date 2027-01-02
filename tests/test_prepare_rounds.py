"""When the pages are read ahead: the rounds of ``prepare`` (docs/design/fresh-data.md)."""

import itertools
import threading
import time
from types import SimpleNamespace

import pytest

from yamlboard import prepare
from yamlboard.prepare import REST, Now, Opening, Rounds


class Board:
    """Datasources by name, each with a version that the test moves."""

    def __init__(self):
        self.version, self.read_, self.waited, self.on_read = {"a": 1, "b": 1}, [], 0, lambda page: None
        self.day, self.gone = 1, {}  # by page: why it is not in the store any more

    def where(self, url):
        return url

    def look(self, url, wait):
        self.waited += wait
        v = self.version[url]
        return v and Now(v, v, self.day)

    def read(self, one, url, known):
        self.read_.append((one.page, known))
        self.on_read(one.page)
        return lambda: self.gone.get(one.page, "")

    def took(self):
        out, self.read_ = self.read_, []
        return out


def page(name, url="a"):
    return Opening(name, SimpleNamespace(id=name, datasource=f"source {url}", sources={})), url


@pytest.fixture
def world():
    clock = [0.0]
    b = Board()
    made = Rounds(b, threads=False, clock=lambda: clock[0], spread=lambda: 25)
    return SimpleNamespace(board=b, rounds=made, clock=clock, later=lambda s=REST: clock.__setitem__(0, clock[0] + s))


def test_a_round_reads_the_list_in_its_order_and_then_what_changed(world):
    world.rounds.show([page("one"), page("two"), page("other", "b")])
    assert world.rounds.turn() == 2 and world.board.took() == [("one", 1), ("two", 1), ("other", 1)]
    world.later()
    assert world.rounds.turn() == 0 and world.board.took() == [], "nothing changed"
    world.board.version["b"] = 2
    assert world.rounds.turn() == 1 and world.board.took() == [("other", 2)]
    assert world.rounds.figures() == {"source a": (1, 0), "source b": (2, 0)}


def test_data_that_always_changes_is_read_twice_a_round_and_once_a_minute(world):
    world.rounds.show([page("one"), page("two"), page("three")])
    world.board.on_read = lambda page: world.board.version.update(a=world.board.version["a"] + 1)
    assert world.rounds.turn() == 1
    assert [p for p, _ in world.board.took()] == ["one", "two", "three"] * 2, "the last page has its turn, and it ends"
    assert world.rounds.figures() == {"source a": (1, 1)}
    world.later(REST - 1)
    assert world.rounds.turn() == 0 and world.board.took() == []
    world.later(1)
    assert world.rounds.turn() == 1


def test_new_data_during_a_round_goes_on_and_reads_the_first_ones_again(world):
    world.rounds.show([page("one"), page("two"), page("three")])
    world.board.on_read = lambda page: page == "two" and world.board.version.update(a=2)
    world.rounds.turn()
    assert world.board.took() == [("one", 1), ("two", 1), ("three", 2), ("one", 2), ("two", 2)]
    assert world.rounds.figures() == {"source a": (1, 0)}


def test_a_page_that_fails_leaves_the_others_and_is_counted(world, monkeypatch):
    said = []
    monkeypatch.setattr(prepare.log, "warning", lambda text, *values: said.append(text % values))

    def fails(page):
        if page == "one":
            raise ValueError("a value of somebody's row")

    world.board.on_read = fails
    world.rounds.show([page("one"), page("two")])
    world.rounds.turn()
    assert world.board.took() == [("one", 1), ("two", 1)]
    world.board.version["a"] = 2
    world.later()
    world.rounds.turn()
    assert world.rounds.figures() == {"source a": (2, 2)}
    assert said == ["prepare: one: report one is not ready: ValueError"], "once, without the text of the error"
    world.board.on_read, world.board.version["a"] = lambda page: None, 3
    world.later()
    world.rounds.turn()
    assert world.rounds.figures() == {"source a": (3, 2)}, "it is ready again"


def test_a_version_that_is_not_known_waits(world):
    world.board.version["a"] = None
    world.rounds.show([page("one")])
    assert world.rounds.turn() == 0 and world.board.waited == 1
    world.board.version["a"] = 5
    assert world.rounds.turn() == 1 and world.board.took() == [("one", 5)]
    world.board.version["a"] = None
    world.later()
    assert world.rounds.turn() == 0
    world.board.version["a"] = 5
    assert world.rounds.turn() == 0, "the same data: it is still there"


def test_another_list_ends_the_round_of_the_one_before(world):
    world.rounds.show([page("one"), page("two")])
    world.board.on_read = lambda name: name == "one" and world.rounds.show([page("new")])
    world.rounds.turn()
    assert world.board.took() == [("one", 1)]
    assert world.rounds.turn() == 0
    world.later()
    assert world.rounds.turn() == 1 and world.board.took() == [("new", 1)]
    world.rounds.show([])
    world.later()
    assert world.rounds.turn() == 0


# --- with its threads -----------------------------------------------------------------------------------------------------


def until(true):
    end = time.monotonic() + 5
    while not true() and time.monotonic() < end:
        time.sleep(0.01)
    assert true()


def test_a_datasource_that_hangs_does_not_stop_the_others_and_a_change_wakes_them(monkeypatch):
    monkeypatch.setattr(prepare, "REST", 0.05)
    b, go = Board(), threading.Event()
    b.on_read = lambda page: page == "slow" and go.wait(5)
    rounds = Rounds(b)
    rounds.show([page("slow"), page("one", "b")])
    until(lambda: ("one", 1) in b.read_)
    b.version["b"] = 2
    time.sleep(0.1)
    rounds.wake()
    until(lambda: ("one", 2) in b.read_)
    assert [p for p, _ in b.read_].count("slow") == 1
    go.set()
    rounds.show([])  # its threads end
    until(lambda: not any(line.running for line in rounds._lines.values()))
    rounds.show([page("one", "b")])
    until(lambda: b.read_.count(("one", 2)) == 2)
    rounds.show([])


def test_a_page_that_failed_once_is_read_again_at_the_next_round(world):
    failing = [True]

    def once(page):
        if page == "one" and failing:
            failing.pop()
            raise TimeoutError

    world.board.on_read = once
    world.rounds.show([page("one"), page("two"), page("three")])
    world.rounds.turn()
    world.board.took()
    world.later()
    assert world.rounds.turn() == 1 and world.board.took() == [("one", 1)], "the others are there"
    assert world.rounds.figures() == {"source a": (2, 1)}
    world.later()
    assert world.rounds.turn() == 0


def test_a_page_that_always_fails_is_read_less_and_less_often(world, monkeypatch):
    said = []
    monkeypatch.setattr(prepare.log, "warning", lambda text, *values: said.append(text % values))
    world.board.on_read = lambda page: {}[page]
    world.rounds.show([page("one")])
    at = []
    for minute in range(24 * 60):
        if world.rounds.turn():
            at.append(minute)
        world.later(60)
    assert at[:7] == [0, 1, 3, 7, 15, 31, 61] and {b - a for a, b in itertools.pairwise(at[5:])} == {30}
    assert len(at) < 55 and len(said) == 1


def test_a_new_day_waits_a_little_and_new_data_does_not(world):
    """So that the replicas do not all ask at midnight."""
    world.rounds.show([page("one")])
    assert world.rounds.turn() == 1, "a board that starts does not wait"
    world.later()
    world.board.took()
    world.board.day = 2
    assert world.rounds.turn() == 0
    world.later(24)
    assert world.rounds.turn() == 0
    world.later(1)
    assert world.rounds.turn() == 1 and world.board.took() == [("one", 1)]
    world.later()
    world.board.day = 3
    assert world.rounds.turn() == 0
    world.board.version["a"] = 2
    assert world.rounds.turn() == 1
    world.later()
    assert world.rounds.turn() == 0


def test_a_page_that_fails_does_not_make_the_others_read_a_new_day_at_once(world):
    """It is when the database is unwell already."""
    def fails(name):
        if name == "bad":
            raise ValueError

    world.board.on_read = fails
    world.rounds.show([page("one"), page("bad"), page("two")])
    world.rounds.turn()
    world.later()
    world.board.took()
    world.board.day = 2
    assert world.rounds.turn() == 1 and world.board.took() == [("bad", 1)], "its time has come, not that of the others"
    world.later()  # of the next round, the chance's 25 seconds being over
    assert world.rounds.turn() == 1 and world.board.took() == [("one", 1), ("two", 1)], "it is tried again in two minutes, not with them"
    world.board.day = 3
    world.later()
    assert world.rounds.turn() == 1 and world.board.took() == [("bad", 1)], "the next day waits anew"


def test_a_version_lost_while_a_day_waits(world):
    """The database is stopped around midnight, and back on another day: that one has a wait of its own."""
    world.rounds.show([page("one")])
    world.rounds.turn()
    world.later()
    world.board.took()
    world.board.day = 2
    assert world.rounds.turn() == 0
    world.board.version["a"] = None
    world.later(86400)
    assert world.rounds.turn() == 0
    world.board.version["a"], world.board.day = 1, 3
    assert world.rounds.turn() == 0
    world.later(24)
    assert world.rounds.turn() == 0 and world.board.took() == []
    world.later(1)
    assert world.rounds.turn() == 1 and world.board.took() == [("one", 1)]


def test_a_version_that_comes_and_goes_does_not_put_a_new_day_off(world):
    """Every second look fails: the wait is drawn once for the day, and the first look that answers after it reads."""
    world.rounds.show([page("one")])
    world.rounds.turn()
    world.later()
    world.board.took()
    world.board.day = 2
    for i in range(10):
        world.board.version["a"] = None if i % 2 else 1
        if world.rounds.turn():
            break
        world.later(5 if i % 2 else 25)
    assert i == 2 and world.board.took() == [("one", 1)], "30 seconds later, not never"


@pytest.mark.parametrize("trouble", ["unknown", "the look fails", "the read fails", "waits", "none"])
def test_no_thread_turns_without_a_rest(trouble, monkeypatch):
    """Whatever happens while a new day is waited for, and once that wait is over: with the threads, on a clock that jumps past it."""
    monkeypatch.setattr(prepare, "REST", 0.0)  # the rest after a round is not what is tried here
    now, looks = [0.0], []
    b = Board()

    def look(url, wait, real=b.look):
        looks.append(url)
        if trouble == "the look fails" and b.day == 2:
            raise ValueError
        return real(url, wait)

    b.look = look
    rounds = Rounds(b, clock=lambda: now[0], spread=lambda: 1000 if trouble == "waits" else 0.001)
    rounds.show([page("one")])
    until = time.monotonic() + 10
    while not rounds.figures()["source a"][0]:
        assert time.monotonic() < until
        time.sleep(0.01)
    if trouble == "the read fails":
        b.on_read = lambda page: 1 / 0
    b.day = 2
    for _ in range(3):  # a call each time, as a version that moves does
        now[0] += 60
        rounds.wake()
        time.sleep(0.1)
        if trouble == "unknown":
            b.version["a"] = None
    looks.clear()
    time.sleep(0.6)
    rounds.show([])  # its thread ends
    assert len(looks) <= 6, f"{len(looks)} looks in 0.6 seconds"


def test_what_is_ready_is_what_is_still_there(world, monkeypatch):
    lines, said = [], []
    monkeypatch.setattr(prepare.log, "info", lambda text, *values: lines.append(text % values))
    monkeypatch.setattr(prepare.log, "warning", lambda text, *values: said.append(text % values))
    world.rounds.show([page("one"), page("two"), page("three")])
    world.board.gone = {"one": "old"}
    world.rounds.turn()
    assert "2 of 3 ready on source a, 3 read" in lines[0] and not said and world.rounds.figures() == {"source a": (1, 1)}
    world.board.gone = {"one": "room", "two": "room"}
    for version in (2, 3):
        world.later()
        world.board.version["a"] = version
        world.rounds.turn()
    assert "1 of 3 ready" in lines[1] and len(said) == 1 and "YAMLBOARD_RESULTS_MB" in said[0]


def test_a_day_is_spread_over_a_minute_by_chance():
    rounds = Rounds(Board(), threads=False)
    found = {rounds._spread() for _ in range(50)}
    assert len(found) > 40 and min(found) >= 0 and max(found) <= 60
