"""The version of the data (``versions``): never old rows kept as new, whatever the order of the loads, the looks and the failures."""

import logging
import random
import threading
import time
from datetime import date, datetime
from decimal import Decimal

import pytest

from yamlboard import versions
from yamlboard.versions import IDLE, LIMIT, Versions

Q = "select v"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def wall(self):
        return self.t + 1_000_000


class Base:
    """A database whose look gives ``row``, takes ``takes`` seconds, and may fail."""

    def __init__(self, clock):
        self.clock, self.row, self.takes, self.error, self.looks = clock, [("v", 1)], 0.0, None, 0

    def ask(self):
        self.looks += 1
        row = self.row
        self.clock.t += self.takes
        if self.error:
            raise self.error
        return [row]


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def base(clock):
    return Base(clock)


@pytest.fixture
def found(clock):
    return Versions(threads=False, clock=clock, wall=clock.wall)


def get(found, base, every=10, query=Q, datasource="d"):
    return found.now(datasource, "warehouse", query, base.ask, every)


def first(found, base, **more):
    get(found, base, **more)
    found.turn()
    return get(found, base, **more)


# --- never old as new --------------------------------------------------------------------------------------------------


def story(seed, before):
    """Loads, looks, queries, failures, calls and quiet times in a random order. ``before``: the version is read before the query, as
    it must be. A revision is one state of the data, and its version's row is written with it."""
    dice, clock = random.Random(seed), Clock()
    base, now, loads, seen, kept, running = Base(clock), 1, [(0.0, 1)], {}, {}, []
    every = dice.choice([1, 10, 120])
    found = Versions(threads=False, clock=clock, wall=clock.wall)

    def number():
        known = get(found, base, every)
        return known.number if known else None

    def look():
        nonlocal now
        during, looked = dice.random() < 0.3, None

        def ask():
            nonlocal now, looked
            looked = now  # the database answers on what it holds as the look begins, and new data comes before the answer does
            base.looks += 1
            clock.t += dice.choice([0, 0, 0.2, 3, LIMIT + 1])
            if during:
                load()
            if dice.random() < 0.2:
                raise OSError("down")
            return [[("v", looked)]]

        base.ask, kept_ask = ask, base.ask
        get(found, base, every)
        if found.turn() and (known := get(found, base, every)) and known.number not in seen:
            seen[known.number] = looked
        base.ask = kept_ask

    def load():
        nonlocal now
        now += 1
        loads.append((clock.wall(), now))

    def query():
        if before:
            running.append((number(), None))
        else:
            running.append((None, now))

    def answer():
        if not running:
            return
        under, rows = running.pop(dice.randrange(len(running)))
        under, rows = (under, now) if before else (number(), rows)
        if under is not None:
            kept.setdefault(under, rows)

    def read():
        under = number()
        if under not in kept:
            return
        assert kept[under] >= seen[under], "rows older than the version they are kept under"
        said = found.standing("d", Q, under)
        assert said and not said.newer
        there = max(rev for at, rev in loads if at < said.at or rev == 1)
        assert kept[under] >= there, "said to be current when newer data was there"

    steps = [look, look, load, query, query, answer, answer, read, read, found.called]
    for _ in range(150):
        dice.choice(steps)()
        clock.t += dice.choice([0, 0.1, 1, 5, 11, 40]) if dice.random() < 0.97 else IDLE + 1
    return len(kept)


def test_old_rows_are_never_kept_as_new():
    assert sum(story(seed, before=True) for seed in range(300)) > 1000  # the stories do keep results


def test_a_version_read_after_the_query_is_caught():
    """The test above is worth something: the same stories, with the one mistake that this design is about."""
    caught = 0
    for seed in range(300):
        try:
            story(seed, before=False)
        except AssertionError:
            caught += 1
    assert caught > 50


# --- the number --------------------------------------------------------------------------------------------------------


def test_the_same_row_keeps_its_number_and_another_takes_a_new_one(found, base, clock):
    a = first(found, base)
    clock.t += 11
    found.turn()
    b = get(found, base)
    assert b.number == a.number and b.since == a.since + 11 and b.first == a.first
    base.row = [("v", 2)]
    clock.t += 11
    found.turn()
    c = get(found, base)
    base.row = [("v", 1)]  # back to the first one: results kept under it may hold what was there in between
    clock.t += 11
    found.turn()
    assert a.number < c.number < get(found, base).number


@pytest.mark.parametrize(("one", "other"), [
    ([("v", 1)], [("v", "1")]), ([("v", 1)], [("v", True)]), ([("v", None), ("n", 1)], [("v", ""), ("n", 1)]),
    ([("v", datetime(2027, 1, 2))], [("v", date(2027, 1, 2))]), ([("max", 1), ("max", 2)], [("max", 3), ("max", 2)]),
    ([("v", b"a")], [("v", memoryview(b"b"))]), ([("v", Decimal("1.10"))], [("v", Decimal("1.11"))]),
])
def test_any_column_that_changes_is_a_new_version(found, base, clock, one, other):
    base.row = one
    a = first(found, base)
    base.row = other
    clock.t += 11
    found.turn()
    assert get(found, base).number != a.number


def test_bytes_are_compared_by_what_they_hold(found, base, clock):
    base.row = [("v", memoryview(b"ab"))]
    a = first(found, base)
    base.row = [("v", memoryview(b"ab"))]  # another object
    clock.t += 11
    found.turn()
    assert get(found, base).number == a.number


def test_a_number_is_never_given_twice(found, base, clock):
    a = first(found, base)
    clock.t += versions.FORGOTTEN + 1
    get(found, base, query="another")  # which forgets the first
    assert first(found, base).number > a.number
    assert first(found, base, datasource="e").number > a.number


def test_data_at_is_the_age_of_the_data(found, base):
    base.row = [("DATA_AT", datetime(2027, 1, 2, 14, 30)), ("n", 3)]
    assert first(found, base).data_at == datetime(2027, 1, 2, 14, 30)
    base.row = [("data_at", "yesterday")]
    assert first(found, base, query="text").data_at is None


# --- how long it holds -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("every", "holds"), [(1, 60), (10, 60), (100, 300)])
def test_a_number_holds_only_while_a_look_confirms_it(found, base, clock, every, holds):
    first(found, base, every=every)
    for _ in range(int(holds)):  # somebody uses it each second, and no look comes
        clock.t += 1
        last = get(found, base, every=every)
    assert last
    clock.t += 1
    assert get(found, base, every=every) is None


def test_a_number_holds_from_when_its_look_began(found, base, clock):
    base.takes, began = 4, clock.t
    first(found, base)
    clock.t = began + 3 * 44  # three waits: 4 s for the look, then ten times as much
    assert get(found, base)
    clock.t += 1
    assert get(found, base) is None


def test_after_a_quiet_time_a_number_waits_for_a_look(found, base, clock):
    a = first(found, base, every=3600)
    clock.t += IDLE + 1
    assert found.turn() == 0, "nobody uses it: it is not looked at"
    assert get(found, base, every=3600) is None  # an hour between two looks, but this one is of before the quiet time
    assert found.turn() == 1 and get(found, base, every=3600).number == a.number


def test_what_is_kept_is_looked_at_though_nobody_uses_it(found, base, clock):
    first(found, base)
    found.keep({"d": {Q}})
    clock.t += IDLE + 1
    assert found.turn() == 1
    found.keep({})
    clock.t += 11
    assert found.turn() == 1  # its time starts as it is let go
    clock.t += IDLE
    assert found.turn() == 0


# --- what goes wrong ---------------------------------------------------------------------------------------------------


def test_a_failure_gives_no_number_at_once_and_is_said_once(found, base, clock, caplog):
    caplog.set_level(logging.INFO, "yamlboard")
    a = first(found, base)
    base.error = OSError("secret of a row")
    for _ in range(3):
        clock.t += 11
        found.turn()
        assert get(found, base) is None and found.standing("d", Q, a.number) is None
    base.error = None
    clock.t += 11
    found.turn()
    assert get(found, base).number == a.number, "the same row is the same version"
    said = [r.getMessage() for r in caplog.records]
    assert [("cached by time" in s, "known again" in s) for s in said] == [(False, False), (True, False), (False, True)]
    assert "secret" not in "".join(said) and "OSError" in said[1]


@pytest.mark.parametrize("rows", [[], [[("v", None)]], [[("v", 1)], [("v", 2)]], [[("v", object())]]])
def test_an_answer_that_is_no_version(found, base, rows, caplog):
    base.ask = lambda: rows
    assert first(found, base) is None and "cached by time" in caplog.text and "object at" not in caplog.text


def test_the_log_and_the_repr_never_hold_the_row(found, base, caplog):
    caplog.set_level(logging.DEBUG, "yamlboard")
    base.row = [("batch", "B-4711")]
    first(found, base)
    shown = repr(next(iter(found._lookers["d"].versions.values())))
    assert "number" in shown and "4711" not in shown + caplog.text


def test_an_answer_past_the_limit_is_dropped(found, base, clock):
    base.takes = LIMIT + 0.1
    assert first(found, base) is None


def test_a_slow_look_is_not_asked_again_at_once(found, base, clock):
    base.takes = 4
    first(found, base)
    for wait, looks in ((39, 1), (2, 2)):
        clock.t += wait
        get(found, base)
        found.called()  # not even by a call
        found.turn()
        assert base.looks == looks


# --- a call ------------------------------------------------------------------------------------------------------------


def test_a_call_looks_now_and_again_a_little_later(found, base, clock):
    first(found, base, every=3600)
    clock.t += 60
    found.called()
    at, start = [], clock.t
    for _ in range(60):
        if found.turn():
            at.append(clock.t - start)
        clock.t += 1
    assert at == [0, 5, 30]


def test_many_calls_are_one_look_a_second(found, base, clock):
    first(found, base)
    before = base.looks
    clock.t += 1
    for _ in range(1000):
        found.called()
        found.turn()
        clock.t += 0.01
    assert base.looks - before <= 11


def test_a_call_looks_at_nothing_that_nobody_uses(found, base, clock):
    first(found, base)
    clock.t += IDLE + 1
    found.called()
    assert found.turn() == 0


# --- what a page says --------------------------------------------------------------------------------------------------


def test_a_result_is_said_by_its_own_number(found, base, clock):
    a = first(found, base)
    began = clock.wall() + 11
    clock.t += 11
    base.takes = 2
    found.turn()
    assert found.standing("d", Q, a.number) == versions.Standing(began, False), "when the look began, not when it ended"
    base.row = [("v", 2)]
    clock.t += 30
    found.turn()
    assert found.standing("d", Q, a.number) == versions.Standing(began, True)
    assert found.standing("d", Q, 10**9) is None and found.standing("d", "other", a.number) is None


# --- threads -----------------------------------------------------------------------------------------------------------


def until(what, seconds=5):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end
        time.sleep(0.005)


def test_readers_at_once_wait_for_one_look():
    found, looks, go, got = Versions(), [], threading.Event(), []

    def ask():
        looks.append(1)
        go.wait(5)
        return [[("v", 1)]]

    readers = [threading.Thread(target=lambda: got.append(found.now("d", "w", Q, ask, 60))) for _ in range(20)]
    for r in readers:
        r.start()
    until(lambda: looks)
    time.sleep(0.05)
    assert not got
    go.set()
    for r in readers:
        r.join(5)
    assert len(looks) == 1 and len({k.number for k in got}) == 1 and len(got) == 20


def test_a_look_that_hangs_holds_nobody_and_no_other_datasource(monkeypatch):
    monkeypatch.setattr(versions, "LIMIT", 0.1)
    found, stop = Versions(), threading.Event()

    def hangs():
        stop.wait(10)
        return [[("v", 1)]]

    try:
        assert found.now("slow", "slow", Q, hangs, 60, wait=3) is None
        start = time.monotonic()
        assert found.now("slow", "slow", Q, hangs, 60, wait=3) is None and time.monotonic() - start < 1
        assert found.now("other", "other", Q, lambda: [[("v", 1)]], 60, wait=3)
    finally:
        stop.set()
    until(lambda: found._lookers["slow"].versions[Q].failures == 1)  # its late answer is dropped


def test_the_thread_ends_when_nobody_reads_and_starts_again(monkeypatch):
    monkeypatch.setattr(versions, "IDLE", 0.1)
    found = Versions()
    a = found.now("d", "w", Q, lambda: [[("v", 1)]], 0.02)
    looker = found._lookers["d"]
    until(lambda: not looker._running)
    assert found.now("d", "w", Q, lambda: [[("v", 1)]], 0.02).number == a.number


def test_new_data_gives_a_new_number_by_itself(monkeypatch):
    monkeypatch.setattr(versions, "GAP", 0.01)
    found, row = Versions(), [1]
    a = found.now("d", "w", Q, lambda: [[("v", row[0])]], 0.02)
    row[0] = 2
    until(lambda: found.now("d", "w", Q, lambda: [[("v", row[0])]], 0.02).number > a.number)


def test_nothing_runs_until_a_version_is_asked_for():
    before = threading.active_count()
    Versions().called()
    Versions().keep({})
    assert threading.active_count() == before
