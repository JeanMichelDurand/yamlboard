"""When the pages are read ahead: the rounds of ``prepare`` (docs/design/fresh-data.md)."""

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

    def where(self, url):
        return url

    def look(self, url, wait):
        self.waited += wait
        v = self.version[url]
        return v and Now(v, v)

    def read(self, one, url, known):
        self.read_.append((one.page, known))
        self.on_read(one.page)

    def took(self):
        out, self.read_ = self.read_, []
        return out


def page(name, url="a"):
    return Opening(name, SimpleNamespace(id=name, datasource=f"source {url}")), url


@pytest.fixture
def world():
    clock = [0.0]
    b = Board()
    made = Rounds(b, threads=False, clock=lambda: clock[0])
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
    assert world.board.took() == [("one", 1), ("two", 1)], "not asked twice for the same data"
    world.later()
    assert world.rounds.turn() == 0, "nor until the data changes"
    world.board.version["a"] = 2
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
