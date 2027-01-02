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


def test_a_page_that_cannot_be_asked_keeps_its_statement():
    page, stopped = Page(), threading.Event()
    page.grace = "?"
    with Threads() as threads:
        threads.submit(waiting, page, stopped)
        assert not stopped.wait(0.5)
        page.grace = 0
        assert stopped.wait(5)


def test_few_threads_whatever_the_number_of_statements():
    """Of a database that does not answer: each stop takes its time."""
    sent, go, handles = [], threading.Event(), []
    for _ in range(40):
        handles.append(running.Handle(lambda: (sent.append(1), go.wait(20))))
    before = threading.active_count()
    running._stop(handles)
    until(lambda: len(sent) == running.SENDERS)
    time.sleep(0.5)
    assert len(sent) == running.SENDERS and threading.active_count() <= before + running.SENDERS + 1
    go.set()
    until(lambda: all(h.sent for h in handles))
    for h in handles:
        h.end()


def context(ran=()):
    from streamlit.runtime.scriptrunner_utils.script_requests import ScriptRequests

    return SimpleNamespace(script_requests=ScriptRequests(), fragment_ids_this_run=list(ran))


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


def visit(it, steps):
    """``steps(ask)`` on one tab: ``ask`` runs the page again, a button pressed or not, and waits for nothing."""
    from streamlit.proto.BackMsg_pb2 import BackMsg
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
    from websockets.asyncio.client import connect

    async def one():
        async with connect(f"ws://127.0.0.1:{it.port}/_stcore/stream", max_size=None, proxy=None, subprotocols=["streamlit", "PLACEHOLDER_AUTH_TOKEN"]) as ws:
            first, ids = Reader(ws, "", "report=Slow"), {}
            await first.ask()
            ids["start"] = first.button(OPEN).id  # the board waits for what a browser keeps, or for this

            async def ask(button=None, advanced=False):
                message = BackMsg()
                message.rerun_script.query_string = "report=Slow"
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
