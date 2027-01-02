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

    def ask(self, begun=None):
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
    """Loads, looks, queries, failures, hangs, calls and quiet times in a random order, against a model of what each number promises.
    ``before``: the version is read before the query, as it must be. A revision is one state of the data; its row is written with it,
    and can be that of an earlier one."""
    dice, clock = random.Random(seed), Clock()
    base, every = Base(clock), dice.choice([1, 10, 120, 3600])
    found = Versions(threads=False, clock=clock, wall=clock.wall)
    rev, row, rows, loads = 1, 1, [1], [(0.0, 1)]  # a load: when, on the machine's clock, and its revision
    seen, kept, running = {}, {}, []  # by number: the revision of its first look; that of the rows kept under it
    good = None  # the last look, if it was answered in time: when it began, how long it took, the revision it read
    busy = called = None  # a look that runs; the first call that no look has followed
    used, back_at = clock.t, 0.0  # the last use; when somebody came back after a quiet time

    def number():
        nonlocal used, back_at
        t = clock.t
        if t - used > IDLE:
            back_at = t
        used = t
        known = get(found, base, every)
        if known is None:
            return None
        assert good, "the last look failed, or its answer was late"
        began, took, _ = good
        assert began >= back_at, "a number of before a quiet time, with no look since"
        assert t - began <= max(60, took + max(every, min(10 * took, 180)) + 10), "a number that no look confirmed lately"
        assert busy is None or t - busy <= LIMIT, "the look hangs"
        assert called is None or t - called <= LIMIT + 1, "a call that no look followed"
        return known.number

    def load():
        nonlocal rev, row
        clock.t += 0.001  # no two things at the same instant: what was there at a time is then certain
        rev += 1
        if len(rows) > 1 and good and good[2] == rev - 1 and dice.random() < 0.4:  # an earlier row again, when the last one was seen
            row = dice.choice([r for r in rows if r != row])
        else:
            row = max(rows) + 1
            rows.append(row)
        loads.append((clock.wall(), rev))

    def ask(*_):
        nonlocal busy, called, looked
        busy, called = clock.t, None
        pause = lambda: dice.choice([0, 0, 0, 0.2, 2, 4, LIMIT + 1])
        clock.t += pause()
        if dice.random() < 0.3:
            load()
        answer, looked = [[("v", row)]], rev
        clock.t += pause()
        number()  # a page comes while it runs
        if dice.random() < 0.3:
            load()
        if dice.random() < 0.2:
            looked = None
            raise OSError("down")
        return answer

    looked = None
    base.ask = ask

    def look():
        nonlocal good, busy
        began = clock.t
        if found.turn():
            took, busy = clock.t - began, None
            good = (began, took, looked) if looked is not None and took <= LIMIT else None
            if (known := number()) is not None:
                seen.setdefault(known, looked)

    def call():
        nonlocal called
        if clock.t - used <= IDLE:
            called = clock.t if called is None else called
        found.called()

    def query():
        running.append((number(), None) if before else (None, rev))

    def answer():
        if running:
            under, old = running.pop(dice.randrange(len(running)))
            under, old = (under, rev) if before else (number(), old)
            if under is not None:
                kept.setdefault(under, old)

    def read():
        if (under := number()) not in kept:
            return
        assert kept[under] >= seen[under], "rows older than the version they are kept under"
        said = found.standing(under)
        assert said and not said.newer
        there = max(r for at, r in loads if at <= said.at)
        assert kept[under] >= there, "said to be current when newer data was there"

    steps = [look, look, look, load, query, query, answer, answer, read, read, number, call]
    for _ in range(200):
        dice.choice(steps)()
        clock.t += dice.choice([0, 0.1, 1, 5, 7, 11, 40]) if dice.random() < 0.97 else dice.choice([IDLE + 1, 3700])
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


@pytest.mark.parametrize(("every", "holds"), [(1, 60), (10, 60), (100, 110), (3600, 3610)])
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
    clock.t = began + 60  # the wait is 44: 4 s for the look, then ten times as much
    assert get(found, base)
    clock.t += 1
    assert get(found, base) is None


def test_after_a_quiet_time_a_number_waits_for_a_look(found, base, clock):
    a = first(found, base, every=3600)
    clock.t += IDLE + 1
    assert found.turn() == 0, "nobody uses it: it is not looked at"
    assert get(found, base, every=3600) is None  # an hour between two looks, but this one is of before the quiet time
    assert found.turn() == 1 and get(found, base, every=3600).number == a.number


def test_who_waits_for_new_data_is_told_of_each_new_number_and_of_nothing_else(found, base, clock):
    told = []
    found.moved = lambda: told.append(get(found, base).number)  # which may ask for the number at once
    a = first(found, base)
    for row in ([("v", 1)], [("v", 2)], [], [("v", 2)]):
        base.row = row
        clock.t += 11
        found.turn()
        get(found, base)
    assert len(told) == 2 and told[0] == a.number


def test_a_call_that_no_look_follows_ends_the_number(found, base, clock):
    first(found, base, every=3600)
    clock.t += 300
    get(found, base, every=3600)
    clock.t += 300
    found.called()
    clock.t += LIMIT + 1
    assert get(found, base, every=3600)
    found.called()  # another one does not give it more time
    clock.t += 0.1
    assert get(found, base, every=3600) is None
    assert found.turn() == 1 and get(found, base, every=3600)


# --- what goes wrong ---------------------------------------------------------------------------------------------------


def test_a_failure_gives_no_number_at_once_and_is_said_once(found, base, clock, caplog):
    caplog.set_level(logging.INFO, "yamlboard")
    a = first(found, base)
    base.error = OSError("secret of a row")
    for _ in range(3):
        clock.t += 11
        found.turn()
        assert get(found, base) is None and found.standing(a.number) is None
    base.error = None
    clock.t += 11
    found.turn()
    assert get(found, base).number == a.number, "the same row is the same version"
    said = [r.getMessage() for r in caplog.records]
    assert [("cached by time" in s, "known again" in s) for s in said] == [(False, False), (True, False), (False, True)]
    assert "secret" not in "".join(said) and "OSError" in said[1]


@pytest.mark.parametrize("rows", [[], [[("v", None)]], [[("v", 1)], [("v", 2)]], [[("v", object())]]])
def test_an_answer_that_is_no_version(found, base, rows, caplog):
    base.ask = lambda begun: rows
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


@pytest.mark.parametrize(("every", "wait"), [(10, 180), (3600, 3600)])
def test_the_rest_after_a_long_look_has_an_end(found, base, clock, every, wait):
    base.takes = 600  # a driver that hung, then let go
    get(found, base, every=every)
    found.turn()
    base.takes, ended = 0, clock.t
    at = []
    while clock.t < ended + wait + 5:
        get(found, base, every=every)
        if found.turn():
            at.append(clock.t - ended)
        clock.t += 1
    assert at[0] == wait
    base.takes = 600
    clock.t += every
    get(found, base, every=every)
    found.turn()
    get(found, base, every=every)
    found.called()
    clock.t += 180
    assert found.turn() == 1, "a call waits for three minutes at most"


def test_a_look_that_hangs_ends_the_number(found, base, clock):
    first(found, base)
    clock.t += 11
    got = []

    def hangs(begun):
        for _ in range(3):
            got.append(get(found, base))
            clock.t += LIMIT / 2 + 0.1
        return [[("v", 1)]]

    base.ask = hangs
    get(found, base)
    found.turn()
    assert [g is not None for g in got] == [True, True, False]


def test_a_version_is_never_looked_at_twice_at_once(found, base, clock):
    inside = []

    def ask(begun):
        found.called()
        clock.t += 2
        inside.append(found.turn())
        return [[("v", 1)]]

    base.ask = ask
    get(found, base)
    assert found.turn() == 1 and inside == [0]


def test_reasons_that_alternate_are_said_once_each(found, base, clock, caplog):
    get(found, base)
    for i in range(10):
        base.error = OSError() if i % 2 else KeyError()
        found.turn()
        clock.t += 11
        get(found, base)
    assert [r.getMessage().rpartition(": ")[2] for r in caplog.records] == ["KeyError", "OSError"]


def test_the_numbers_of_before_are_not_kept_for_ever(found, base, clock):
    numbers = []
    for i in range(50):
        base.row = [("v", i)]
        numbers.append(first(found, base).number)
        clock.t += 11
    one = found._lookers["d"].versions[Q]
    assert len(one.past) == versions._PAST and found.standing(numbers[0]) is None and found.standing(numbers[-2]).newer


def test_the_time_shown_is_when_the_query_was_sent(found, base, clock):
    """Not when it was answered: what was loaded meanwhile may not be in it."""
    sent = []

    def ask(begun):
        clock.t += 2  # the thread is ready, the query is not sent
        begun(True)
        sent.append(clock.wall())
        clock.t += 3
        return [[("v", 1)]]

    base.ask = ask
    for _ in range(2):  # a new number, then the same one
        get(found, base)
        found.turn()
        assert get(found, base).since == sent[-1] == found.standing(get(found, base).number).at
        clock.t += 60


def test_a_look_that_waits_for_its_turn_is_not_slow_and_begins_when_it_is_sent(found, base, clock):
    a, got = first(found, base), []
    clock.t += 11

    def ask(begun):
        begun(False)
        got.append(get(found, base))
        clock.t += 3
        found.called()
        clock.t += LIMIT + 2
        got.append(get(found, base))  # a look is to follow the call, and none was sent
        clock.t += 1
        begun(True)
        got.append(get(found, base))
        clock.t += LIMIT - 1
        return [[("v", 1)]]

    base.ask = ask
    get(found, base)
    began = clock.wall() + 3 + LIMIT + 2 + 1
    found.turn()
    assert got[0] and got[1] is None and got[2] and get(found, base) == versions.Known(a.number, began, a.first, first_at=a.first_at)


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


def test_a_reader_who_refreshes_does_not_end_the_number_of_the_others(found, base, clock):
    base.takes = 4
    first(found, base)  # then it rests for 40 seconds
    found.called(again=False)
    clock.t += 30
    assert get(found, base) and found.turn() == 0
    clock.t += 11
    assert found.turn() == 1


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


def test_a_call_while_nobody_reads_asks_for_nothing_later(found, base, clock):
    first(found, base, every=3600)
    clock.t += IDLE + 1
    found.called()
    before = base.looks
    for _ in range(60):
        get(found, base, every=3600)
        found.turn()
        clock.t += 1
    assert base.looks - before == 1, "the one of who came back"


# --- what a page says --------------------------------------------------------------------------------------------------


def test_a_result_is_said_by_its_own_number(found, base, clock):
    a = first(found, base)
    began = clock.wall() + 11
    clock.t += 11
    base.takes = 2
    found.turn()
    assert found.standing(a.number) == versions.Standing(began, False), "when the look began, not when it ended"
    base.row = [("v", 2)]
    clock.t += 30
    found.turn()
    assert found.standing(a.number) == versions.Standing(began, True)
    assert found.standing(10**9) is None


# --- threads -----------------------------------------------------------------------------------------------------------


def until(what, seconds=5):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end
        time.sleep(0.005)


def test_readers_at_once_wait_for_one_look():
    found, looks, go, got = Versions(), [], threading.Event(), []

    def ask(begun):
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

    def hangs(begun):
        stop.wait(10)
        return [[("v", 1)]]

    try:
        assert found.now("slow", "slow", Q, hangs, 60, wait=3) is None
        start = time.monotonic()
        assert found.now("slow", "slow", Q, hangs, 60, wait=3) is None and time.monotonic() - start < 1
        assert found.now("other", "other", Q, lambda begun: [[("v", 1)]], 60, wait=3)
    finally:
        stop.set()
    until(lambda: found._lookers["slow"].versions[Q].failures == 1)  # its late answer is dropped


def test_nobody_waits_for_a_version_whose_thread_is_held_by_another(monkeypatch):
    monkeypatch.setattr(versions, "LIMIT", 0.3)
    found, stop = Versions(), threading.Event()

    def hangs(begun):
        stop.wait(10)
        return [[("v", 1)]]

    def timed(query, ask):
        start = time.monotonic()
        assert found.now("d", "w", query, ask, 60, wait=3) is None
        return time.monotonic() - start

    try:
        assert 0.2 < timed("one", hangs) < 2
        assert [timed("two", lambda begun: [[("v", 2)]]) < 0.2 for _ in range(5)] == [True] * 5
    finally:
        stop.set()
    until(lambda: found._lookers["d"].versions["two"].known)


def test_nobody_waits_for_a_version_that_rests():
    """After a slow look, the next one is far: a page does not wait for it."""
    found = Versions()
    assert found.now("d", "w", Q, lambda begun: [[("v", 1)]], 60, wait=3)
    looker = found._lookers["d"]
    with looker.changed:
        one = looker.versions[Q]
        one.confirmed, one.soonest = None, time.monotonic() + 100
    start = time.monotonic()
    assert found.now("d", "w", Q, lambda begun: [[("v", 1)]], 60, wait=3) is None and time.monotonic() - start < 1
    assert one.wanted(time.monotonic()), "not for a failure: it only rests"


def test_nobody_waits_after_a_failure(monkeypatch):
    found = Versions()

    def fails(begun):
        raise OSError

    assert found.now("d", "w", Q, fails, 2, wait=3) is None
    start = time.monotonic()
    assert found.now("d", "w", Q, fails, 2, wait=3) is None and time.monotonic() - start < 1, "the next look is near: still not"


def test_the_thread_ends_when_nobody_reads_and_starts_again(monkeypatch):
    monkeypatch.setattr(versions, "IDLE", 0.1)
    found = Versions()
    a = found.now("d", "w", Q, lambda begun: [[("v", 1)]], 0.02)
    looker = found._lookers["d"]
    until(lambda: not looker._running)
    assert found.now("d", "w", Q, lambda begun: [[("v", 1)]], 0.02).number == a.number


def test_new_data_gives_a_new_number_by_itself(monkeypatch):
    monkeypatch.setattr(versions, "GAP", 0.01)
    found, row = Versions(), [1]
    a = found.now("d", "w", Q, lambda begun: [[("v", row[0])]], 0.02)
    row[0] = 2
    until(lambda: found.now("d", "w", Q, lambda begun: [[("v", row[0])]], 0.02).number > a.number)


def test_nothing_runs_until_a_version_is_asked_for():
    before = threading.active_count()
    Versions().called()
    assert threading.active_count() == before
