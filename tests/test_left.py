"""What a page that is rerun, or whose tab is closed, was waiting for is stopped (``running.watched``, ``board.waited``)."""

import asyncio
import json
import re
import threading
import time
from types import SimpleNamespace

import pytest

from tests.test_cancel import Threads, _nothing_left, until  # noqa: F401  its check after each test
from tests.test_sessions import OPEN, Reader, Server
from tests.test_timeout import SLOW
from yamlboard import board, running
from yamlboard.engine import Cancelled


class Page:
    def __init__(self):
        self.grace = None

    def left(self):
        if self.grace == "?":
            raise AttributeError
        return self.grace


def waiting(page, stopped):
    """A statement that ``page`` waits for, until it is stopped."""
    with running.watched(object(), page.left), running.asking("k"):
        handle = running.Handle(stopped.set)
        with running.registered(handle):
            assert stopped.wait(20)
            handle.end()


def test_a_page_that_is_gone_leaves_what_it_waited_for():
    page, stopped = Page(), threading.Event()
    with Threads() as threads:
        threads.submit(waiting, page, stopped)
        assert not stopped.wait(0.5)
        page.grace = 0
        assert stopped.wait(5)
    assert not running._WATCHED


def test_not_at_once_when_its_next_run_may_ask_for_the_same():
    page, other, stopped = Page(), Page(), threading.Event()
    with Threads() as threads:
        threads.submit(waiting, page, stopped)
        page.grace = 1
        assert not stopped.wait(0.5)
        threads.submit(waiting, other, stopped)  # the next run, which waits for it as well
        assert not stopped.wait(1.5)
        other.grace = 0
        assert stopped.wait(5)


def test_a_page_that_cannot_be_asked_keeps_its_statement(caplog):
    caplog.set_level("INFO", "yamlboard")
    page, stopped = Page(), threading.Event()
    page.grace = "?"
    with Threads() as threads:
        threads.submit(waiting, page, stopped)
        assert not stopped.wait(0.5)
        assert caplog.text.count("could not be asked") == 1, "not at each look"
        page.grace = 0
        assert stopped.wait(5)


@pytest.fixture
def dead():
    """``dead(n, where)``: statements that do not end, on a datasource where a stop takes its time. How many stops were begun."""
    begun, go, handles = [], threading.Event(), []

    def make(n, where):
        new = [running.Handle(lambda: (begun.append(where), go.wait(30)), where) for _ in range(n)]
        handles.extend(new)
        running._stop(new)
        return new

    yield make, begun
    for h in handles:
        h._ended.set()  # not `end`, which waits for the stop on its way
    go.set()
    until(lambda: not running._LANES)


def test_a_datasource_that_does_not_answer_holds_no_other_s_stops(dead):
    """Each of its own in turn, and one stop a statement in the queue, whatever the time it has waited."""
    make, begun = dead
    for n in range(6):
        make(200 if n == 0 else 40, f"dead {n}")
    time.sleep(1)  # past the first times a stop is sent again
    stopped, start = threading.Event(), time.perf_counter()
    running._stop([running.Handle(stopped.set, "healthy")])
    assert stopped.wait(10) and time.perf_counter() - start < 1
    assert sorted(begun) == sorted(f"dead {n}" for n in range(6) for _ in range(running.SENDERS))
    assert len(running._LANES["dead 0"].waiting) == 200 - running.SENDERS and not [a for a in running._AGAIN if str(a[-1].where).startswith("dead")]
    assert len([t for t in threading.enumerate() if t.name == "yamlboard-cancel"]) <= 6 * running.SENDERS + 1


def test_the_pages_are_still_looked_at_after_a_mistake(monkeypatch, caplog):
    real, raised = running.cancel, []

    def cancel(name):
        if not raised:
            raised.append(name)
            raise RuntimeError("once")
        return real(name)

    monkeypatch.setattr(running, "cancel", cancel)
    page, stopped = Page(), threading.Event()
    with Threads() as threads:
        threads.submit(waiting, page, stopped)
        page.grace = 0
        assert stopped.wait(5) and raised
    assert "could not be looked at: RuntimeError" in caplog.text


def test_a_thread_that_dies_is_replaced(monkeypatch):
    monkeypatch.setattr(threading, "excepthook", lambda _: None)
    real, died = running._look_once, threading.Event()

    def once():
        if not died.is_set():
            died.set()
            raise SystemExit
        return real()

    page, stopped = Page(), threading.Event()
    monkeypatch.setattr(running, "_look_once", once)
    with Threads() as threads:
        other, done = Page(), threading.Event()
        threads.submit(waiting, other, done)
        assert died.wait(5)
        until(lambda: not running._looking)
        threads.submit(waiting, page, stopped)
        page.grace = other.grace = 0
        assert stopped.wait(5)
        done.set()


def context(ran=()):
    from streamlit.runtime.scriptrunner_utils.script_requests import ScriptRequests

    return SimpleNamespace(script_requests=ScriptRequests(), fragment_ids_this_run=list(ran), session_id="ana")


def test_what_streamlit_says_of_a_run():
    """Its private names, read on each version of the CI."""
    from streamlit.runtime.scriptrunner_utils.script_requests import RerunData

    page = context()
    assert board._left(page, True) is None
    page.script_requests.request_rerun(RerunData(fragment_id="search"))
    assert board._left(page, True) is None, "the page's own run goes on: the fragment's waits for its end"
    page.script_requests.request_stop()
    assert board._left(page, False) == board.STAYS

    box = context(ran=["search"])
    box.script_requests.request_rerun(RerunData(fragment_id="other"))
    assert board._left(box, True) is None
    box.script_requests.request_rerun(RerunData(fragment_id="search"))
    assert board._left(box, True) == 0 and board._left(box, False) is None, "a detail's next page waits, as before"


def test_a_streamlit_that_does_not_say_it_is_told_once(caplog):
    board._unreadable.cache_clear()
    page = SimpleNamespace(script_requests=SimpleNamespace(_state=None), fragment_ids_this_run=[])
    assert board._left(page, True) is None is board._left(page, False)
    assert caplog.text.count("does not say when a page is left") == 1


def test_a_search_that_is_replaced_ends_its_run_and_says_nothing(monkeypatch):
    from streamlit.runtime.scriptrunner_utils.exceptions import StopException
    from streamlit.runtime.scriptrunner_utils.script_requests import RerunData

    box = context(ran=["search"])
    monkeypatch.setattr(board, "get_script_run_ctx", lambda **_: box)
    with pytest.raises(StopException), board.waited(replaced=True):
        box.script_requests.request_rerun(RerunData(fragment_id="search"))
        raise Cancelled
    box = context(ran=["search"])
    with pytest.raises(Cancelled), board.waited(replaced=True):
        raise Cancelled


# --- on a server, as a browser asks ---------------------------------------------------------------------------------------

@pytest.fixture(params=["by time", "with a version"])
def server(tmp_path, monkeypatch, request):
    folder = tmp_path / "reports"
    folder.mkdir()
    version = {"version": {"sql": "select 1 as v"}} if request.param == "with a version" else {}
    (folder / "datasources.yml").write_text(json.dumps({"default": {"url": "duckdb:///:memory:", **version}}))
    (folder / "slow.yml").write_text(json.dumps({"id": "slow", "title": "Slow", "datasource": "default", "sql": "select 'a' as kind, n from (" + SLOW["duckdb"] + ") t",
                                                 "result_columns": [{"name": "kind", "filterable": True, "groupable": True}, {"name": "n", "type": "integer"}],
                                                 "view": {"rows": ["kind"]}}))
    it = Server(["run", str(folder)], tmp_path, monkeypatch)
    log = lambda: "".join(p.read_text("utf-8") for p in tmp_path.glob("*.log*"))
    yield it, log
    it.close()


def visit(it, steps, query="report=Slow", page=""):
    """``steps(ask)`` on one tab, of ``page`` at this address: ``ask`` runs the page again, a button pressed or not, and waits for nothing."""
    from streamlit.proto.BackMsg_pb2 import BackMsg
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
    from websockets.asyncio.client import connect

    async def one():
        async with connect(f"ws://127.0.0.1:{it.port}/_stcore/stream", max_size=None, proxy=None, subprotocols=["streamlit", "PLACEHOLDER_AUTH_TOKEN"]) as ws:
            first, ids = Reader(ws, page, query), {}
            await first.ask()
            if start := first.button(OPEN):  # the board waits for what a browser keeps, or for this
                ids["start"] = start.id

            async def ask(button=None, advanced=False):
                message = BackMsg()
                message.rerun_script.query_string, message.rerun_script.page_name = query, page
                widgets = message.rerun_script.widget_states.widgets
                if button:
                    await soon(lambda: button in ids)
                    widgets.add(id=ids[button]).trigger_value = True
                if advanced:
                    await soon(lambda: "advanced" in ids)
                    widgets.add(id=ids["advanced"]).bool_value = True
                await ws.send(message.SerializeToString())

            async def read():
                async for text in ws:
                    element = ForwardMsg.FromString(text).delta.new_element
                    for id_ in (element.button.id, element.checkbox.id):
                        if id_.endswith(("slow:refresh", "-advanced")):
                            ids[re.split("[:-]", id_)[-1]] = id_
                        for name in ("run_it", "cancel"):
                            if f"slow:{name}:" in id_:
                                ids[name] = id_
                        if found := re.search(r"dashboard:.*:c(\w+):(run_it|cancel)$|dashboard:(run_all)$", id_):  # of a chart: cancel1
                            ids[found[3] or found[2] + found[1]] = id_

            ask.ids = ids  # of the buttons as last drawn, for a test that waits for the next ones
            reading = asyncio.create_task(read())
            await steps(ask)
            reading.cancel()

    asyncio.run(one())


async def soon(true, seconds=40):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "never came"
        await asyncio.sleep(0.05)


def begun(log):
    """Not those dropped before they start: a run that waited for the same rows, and whose page is gone as well."""
    return len(re.findall(r"^GROUP BY", log(), re.MULTILINE)) - log().count("dropped: nobody waits")


def ended(log):
    return len(re.findall(r"cancelled after", log()))


def test_a_closed_tab_and_another_request_stop_the_query(server):
    it, log = server

    async def steps(ask):
        await ask("start")
        await soon(lambda: begun(log) == 1)
        await ask(advanced=True)  # a click that asks for the same rows: they are waited for, not asked twice
        await asyncio.sleep(board.STAYS + 2)
        assert (begun(log), ended(log)) == (1, 0)
        await ask("refresh", advanced=True)
        await soon(lambda: (begun(log), ended(log)) == (2, 1))
        await asyncio.sleep(0.5)

    visit(it, steps)
    until(lambda: ended(log) == 2, 15)
