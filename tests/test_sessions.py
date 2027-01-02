"""No page keeps the session of a reader who left: each holds its results, and a server runs for months.

What Streamlit is given to keep for a page (the function that builds a download, above all) must not hold the
session: ``ui.on_click``. A real server and its websocket, as AppTest has neither. A page added to the board or
the dev app is added to ``PAGES``.
"""

import asyncio
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from tests.conftest import EXAMPLES
from yamlboard import cli

SERVER = Path(__file__).parent / "fixtures" / "session_server.py"
OPEN = "Open them as their YAML sets them"  # the button for a browser that keeps nothing, as these readers
VISITS = 3
BOARD = ["run", str(EXAMPLES)]
DEV = ["dev", "--yaml", str(EXAMPLES / "sales.yml"), "--file", "{csv}"]
DEV_URL = ["dev", "--url", "duckdb:///:memory:"]
# The command, the page, its address, what its reader does there, and what must then be on it.
PAGES = {
    "report": (BOARD, "", "report=Sales", ["views"], "vega_lite_chart"),
    "report, advanced": (BOARD, "", "report=Sales&advanced=true", ["views"], "vega_lite_chart"),
    "map": (BOARD, "", "report=Energy+sites", ["views"], "bidi_component"),
    "explore": (["run", str(EXAMPLES.parent / "explore")], "", "report=Application+log", [], "vega_lite_chart"),
    "gantt": (BOARD, "", "report=Project+planning", ["views"], "vega_lite_chart"),
    "dashboard": (BOARD, "dashboard", "dashboard=Overview", [], "vega_lite_chart"),
    "dashboard, edited": (BOARD, "dashboard", "dashboard=Overview", ["Edit"], "bidi_component"),
    "report, --edit": ([*BOARD, "--edit"], "", "report=Sales", ["views"], "vega_lite_chart"),
    "dev, file": (DEV, "file", "", [], "dataframe"),
    "dev, schema": (DEV_URL, "", "", [], "alert"),
    "dev, query": (DEV, "query", "", [], "button"),
    "dev, report": (DEV, "report", "", ["views"], "vega_lite_chart"),
}


class Reader:
    """A browser that keeps nothing: it opens a page, acts on its widgets, and leaves."""

    def __init__(self, ws, page: str, query: str):
        self.ws, self.page, self.query = ws, page, query
        self.values: dict[str, dict] = {}  # of the widgets it set, sent again with each run as a browser does
        self.shown: list[tuple[str, object]] = []

    async def ask(self, widget: str | None = None, **value) -> None:
        from streamlit.proto.BackMsg_pb2 import BackMsg
        from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

        ask = BackMsg()
        ask.rerun_script.query_string, ask.rerun_script.page_name = self.query, self.page
        for name, given in (self.values | ({widget: value} if widget else {})).items():
            state = ask.rerun_script.widget_states.widgets.add(id=name)
            for kind, v in given.items():
                if isinstance(v, list):
                    getattr(state, kind).data.extend(v)
                else:
                    setattr(state, kind, v)
        if widget and "trigger_value" not in value:
            self.values[widget] = value
        await self.ws.send(ask.SerializeToString())
        self.shown = []
        while True:
            said = ForwardMsg.FromString(await asyncio.wait_for(self.ws.recv(), 60))
            kind = said.WhichOneof("type")
            if kind == "new_session":
                self.shown.clear()
            elif kind == "delta" and (what := said.delta.new_element.WhichOneof("type")):
                self.shown.append((what, getattr(said.delta.new_element, what)))
            elif kind == "script_finished" and said.script_finished != ForwardMsg.FINISHED_EARLY_FOR_RERUN:
                return

    def button(self, label: str):
        return next((e for kind, e in self.shown if kind == "button" and e.label == label), None)

    async def visit(self, acts: list[str], expected: str) -> None:
        await self.ask()
        if start := self.button(OPEN):
            await self.ask(start.id, trigger_value=True)
        for act in acts:
            if act == "views":  # every view the report offers, one under the other
                views = next(e for kind, e in self.shown if kind == "button_group" and e.label == "View")
                await self.ask(views.id, string_array_value=[o.content for o in views.options])
            else:
                await self.ask(self.button(act).id, trigger_value=True)
        kinds = [kind for kind, _ in self.shown]
        failed = [e for kind, e in self.shown if kind == "exception"]
        assert expected in kinds and not failed, f"{sorted(set(kinds))} {failed}"


class Server:
    def __init__(self, command: list[str], folder: Path, monkeypatch):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        given = {}
        monkeypatch.setattr(cli, "_call", lambda cmd, env: given.update(cmd=cmd, env=env) or 0)
        assert cli.main([*command, "--log-dir", str(folder), f"--server.port={self.port}", "--server.headless=true",
                         "--server.address=127.0.0.1", "--server.disconnectedSessionTTL=1"]) == 0
        options = given["cmd"][given["cmd"].index("run"):]
        self.process = subprocess.Popen(
            [sys.executable, str(SERVER), *options], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=open(folder / "err.txt", "wb"), text=True, cwd=folder,  # noqa: SIM115  the process's own
            env=given["env"] | {"PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
        self.lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(line) for line in self.process.stdout], daemon=True).start()
        end = time.monotonic() + 60
        while True:
            try:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    f"http://127.0.0.1:{self.port}/_stcore/health", timeout=2).close()
                return
            except OSError:
                if self.process.poll() is not None or time.monotonic() > end:
                    self.close()
                    raise AssertionError((folder / "err.txt").read_text("utf-8")) from None
                time.sleep(0.1)

    def sessions(self) -> int:
        self.process.stdin.write("\n")
        self.process.stdin.flush()
        while not (line := self.lines.get(timeout=30)).startswith("SESSIONS"):
            pass
        return int(line.split()[1])

    def visit(self, page: str, query: str, acts: list[str], expected: str) -> None:
        from websockets.asyncio.client import connect

        async def one() -> None:
            async with connect(f"ws://127.0.0.1:{self.port}/_stcore/stream", max_size=None, proxy=None,
                               subprotocols=["streamlit", "PLACEHOLDER_AUTH_TOKEN"]) as ws:
                await Reader(ws, page, query).visit(acts, expected)

        asyncio.run(one())

    def close(self) -> None:
        self.process.stdin.close()  # it ends with its input
        try:
            self.process.wait(30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


@pytest.mark.parametrize("command", [BOARD, [*BOARD, "--edit"], DEV, DEV_URL],
                         ids=["board", "board --edit", "dev", "dev --url"])
def test_no_page_keeps_the_session_of_a_reader_who_left(command, tmp_path, monkeypatch):
    csv = tmp_path / "data.csv"
    csv.write_text("day,region,amount\n" + "".join(f"2026-01-{d:02},North,{d}\n" for d in range(1, 29)), encoding="utf-8")
    server = Server([str(csv) if a == "{csv}" else a for a in command], tmp_path, monkeypatch)
    try:
        kept, before = {}, 1  # Streamlit's loop may name the last one
        for name, (_, page, query, acts, expected) in ((n, p) for n, p in PAGES.items() if p[0] == command):
            for _ in range(VISITS):
                server.visit(page, query, acts, expected)
            end = time.monotonic() + 20  # a session ends shortly after its reader's connection; a busy machine takes longer
            while (alive := server.sessions()) > before and time.monotonic() < end:
                time.sleep(0.2)
            if alive > before:
                kept[name], before = alive - before, alive
        assert not kept, f"sessions alive after {VISITS} visits a page, all left: {kept}"
    finally:
        server.close()
