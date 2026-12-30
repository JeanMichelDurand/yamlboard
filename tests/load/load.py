"""How many readers one replica of the board holds. docs/reference/load.md has the method and the numbers.

    uv run python tests/load/load.py --readers 1 5 10 20

For each number of readers it starts a new `yamlboard run`, on its own CPUs (Linux), and speaks to it as browsers do, by
websocket. Each reader opens a report, then again and again: waits, changes the period of the chart, waits for the
page. An answer counts only if the page shows the period asked for. One line of a Markdown table per number of readers.
"""

import argparse
import asyncio
import contextlib
import os
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

GRAINS = ["Day", "Week", "Month", "Quarter", "Year"]
OPEN = "Open them as their YAML sets them"  # the button for a browser that keeps nothing, as these readers
REPORT = """\
id: load
title: Load
sql: select * from orders
result_columns:
  - {name: order_date, type: date, label: Order date, filterable: true, groupable_rows: true, grains: all}
  - {name: region, label: Region, filterable: true, groupable: true}
  - {name: amount, type: integer, label: Amount, measures: [sum, avg]}
view:
  rows: [order_date]
  grains: {order_date: month}
  columns: [region]
  measures: [{field: amount, aggregation: sum}]
"""
HEADER = """\
| Readers | Changes a second | Median | 95 in 100 under | Longest | CPU | Memory | Errors |
|---|---|---|---|---|---|---|---|"""


def make_board(folder: Path, rows: int) -> None:
    import duckdb

    with duckdb.connect(str(folder / "orders.duckdb")) as con:
        con.execute(f"""create table orders as
            select date '2026-12-30' - cast(i % 365 as integer) as order_date,
                   ['North', 'South', 'East', 'West'][1 + cast(hash(i, 'r') % 4 as integer)] as region,
                   cast(5 + hash(i, 'a') % 200 as integer) as amount
            from range(0, {rows}) t(i)""")
    (folder / "datasources.yml").write_text(f'default: "duckdb:///{folder / "orders.duckdb"}"\n', encoding="utf-8")
    (folder / "load.yml").write_text(REPORT, encoding="utf-8")


class Server:
    """`yamlboard run` on a free port, held to `cpus`; what it used, read in /proc."""

    def __init__(self, folder: Path, cache_ttl: int, cpus: set[int]):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.log = open(folder / "server.log", "wb")  # noqa: SIM115  __exit__ closes it
        own = os.sched_getaffinity(0)
        if cpus:
            os.sched_setaffinity(0, cpus)       # a child starts on its parent's CPUs
        self.process = subprocess.Popen(
            [sys.executable, "-m", "yamlboard", "run", str(folder), "--cache-ttl", str(cache_ttl), "--log-dir", "-",
             f"--server.port={self.port}", "--server.address=127.0.0.1", "--server.headless=true"],
            stdout=self.log, stderr=subprocess.STDOUT)
        os.sched_setaffinity(0, own)

    def __enter__(self):
        end = time.monotonic() + 60
        while True:
            try:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    f"http://127.0.0.1:{self.port}/_stcore/health", timeout=2).close()
                return self
            except OSError:
                if self.process.poll() is not None or time.monotonic() > end:
                    self.__exit__()
                    raise SystemExit("the board did not start:\n" + Path(self.log.name).read_text("utf-8")) from None
                time.sleep(0.2)

    def __exit__(self, *_):
        self.process.terminate()
        self.process.wait(30)
        self.log.close()

    def _pids(self) -> list[int]:
        found, todo = [], [self.process.pid]
        while todo:
            pid = todo.pop()
            found.append(pid)
            for task in Path(f"/proc/{pid}/task").glob("*/children"):
                with contextlib.suppress(OSError):  # a thread that has just ended
                    todo += map(int, task.read_text().split())
        return found

    def cpu(self) -> float:
        """Seconds of CPU used so far, by the server and its children."""
        ticks = 0
        for pid in self._pids():
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            ticks += int(fields[11]) + int(fields[12])
        return ticks / os.sysconf("SC_CLK_TCK")

    def memory(self) -> int:
        """In MiB; a page that processes share counts once in all (Pss)."""
        kib = 0
        for pid in self._pids():
            kib += int(Path(f"/proc/{pid}/smaps_rollup").read_text().split("\nPss:")[1].split()[0])
        return kib // 1024


class Reader:
    def __init__(self, port: int, seed: int):
        self.url = f"ws://127.0.0.1:{port}/_stcore/stream"
        self.random = random.Random(seed)
        self.ids: dict[str, str] = {}
        self.grain = "Month"

    async def ask(self, ws, widget: str | None = None, **value) -> str:
        """Run the page, with a widget changed. What it showed, as text."""
        from streamlit.proto.BackMsg_pb2 import BackMsg
        from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

        ask = BackMsg()
        ask.rerun_script.query_string = "report=Load"
        if widget:
            ask.rerun_script.widget_states.widgets.add(id=self.ids[widget], **value)
        await ws.send(ask.SerializeToString())
        shown: list[str] = []
        while True:
            said = ForwardMsg.FromString(await asyncio.wait_for(ws.recv(), 120))
            kind = said.WhichOneof("type")
            if kind == "new_session":
                shown.clear()
            elif kind == "delta":
                element = said.delta.new_element
                what = element.WhichOneof("type")
                if what in ("button", "selectbox"):
                    self.ids[getattr(element, what).label] = getattr(element, what).id
                elif what == "markdown":
                    shown.append(element.markdown.body)
                elif what in ("exception", "vega_lite_chart", "arrow_vega_lite_chart"):
                    shown.append(what)
            elif kind == "script_finished" and said.script_finished != ForwardMsg.FINISHED_EARLY_FOR_RERUN:
                return "\n".join(shown)

    async def read(self, start: float, think: float, begin: float, end: float, times: list, errors: list) -> None:
        """Open the report at `start`, then change the period until `end`; count what is asked from `begin` on."""
        from websockets.asyncio.client import connect

        await asyncio.sleep(max(0, start - time.monotonic()))
        try:
            async with connect(self.url, max_size=None, proxy=None, ping_interval=None,
                               subprotocols=["streamlit", "PLACEHOLDER_AUTH_TOKEN"]) as ws:
                await self.ask(ws)
                self.check(await self.ask(ws, OPEN, trigger_value=True))
                while True:
                    await asyncio.sleep(self.random.expovariate(1 / think))
                    asked = time.monotonic()
                    if asked >= end:
                        return
                    self.grain = self.random.choice([g for g in GRAINS if g != self.grain])
                    self.check(await self.ask(ws, "Order date by", string_value=self.grain))
                    if asked >= begin:
                        times.append(time.monotonic() - asked)
        except Exception as e:  # noqa: BLE001  one reader's failure is a result, not the end of the test
            errors.append(f"{type(e).__name__}: {e}"[:300])

    def check(self, shown: str) -> None:
        if f"({self.grain.lower()})" not in shown or "vega_lite_chart" not in shown or "exception" in shown:
            raise ValueError(f"asked for {self.grain}, shown: {shown[:200]}")


async def measure(server: Server, readers: int, think: float, duration: float) -> dict:
    now = time.monotonic()
    begin = now + max(10, 2 * think)       # they arrive over the first half, the second lets the board settle
    end = begin + duration
    times: list[float] = []
    errors: list[str] = []
    tasks = [asyncio.create_task(Reader(server.port, n).read(now + (begin - now) / 2 * n / readers, think, begin, end,
                                                             times, errors)) for n in range(readers)]
    await asyncio.sleep(begin - time.monotonic())
    cpu, own, at = server.cpu(), time.process_time(), time.monotonic()
    memory = 0
    while time.monotonic() < end:
        memory = max(memory, server.memory())
        await asyncio.sleep(1)
    window = time.monotonic() - at
    result = {"readers": readers, "cpu": (server.cpu() - cpu) / window, "own": (time.process_time() - own) / window,
              "memory": memory}
    await asyncio.gather(*tasks)
    return result | {"times": sorted(times), "errors": errors, "rate": len(times) / duration}


def line(r: dict) -> str:
    t = r["times"]
    if not t:
        return f"| {r['readers']} | 0 | | | | {r['cpu']:.0%} | {r['memory']} MiB | {len(r['errors'])} |"
    p95 = t[max(0, -(-len(t) * 95 // 100) - 1)]
    return (f"| {r['readers']} | {r['rate']:.1f} | {statistics.median(t):.2f} s | {p95:.2f} s | {t[-1]:.2f} s "
            f"| {r['cpu']:.0%} | {r['memory']} MiB | {len(r['errors'])} |")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--readers", type=int, nargs="+", default=[1, 5, 10, 20])
    p.add_argument("--think", type=float, default=10, help="seconds between a page and the next change, on average")
    p.add_argument("--duration", type=float, default=60, help="seconds measured, once the readers have arrived")
    p.add_argument("--rows", type=int, default=1_000_000, help="rows of the table the report reads")
    p.add_argument("--cache-ttl", type=int, default=600, help="the board's; 0: every change runs its query")
    p.add_argument("--cpus", type=int, default=2, help="CPUs of the replica; the readers get the others. 0: shared")
    a = p.parse_args(argv)
    every = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else []
    if not Path("/proc/self/statm").exists():
        p.error("Linux only: it reads /proc")
    if a.cpus and a.cpus >= len(every):
        p.error(f"--cpus {a.cpus} leaves none of the {len(every)} CPUs to the readers")
    cpus = set(every[:a.cpus])
    if cpus:
        os.sched_setaffinity(0, set(every) - cpus)
    failed = False
    try:
        print(HEADER, flush=True)
        for readers in a.readers:
            with tempfile.TemporaryDirectory() as folder:
                make_board(Path(folder), a.rows)
                with Server(Path(folder), a.cache_ttl, cpus) as server:
                    r = asyncio.run(measure(server, readers, a.think, a.duration))
            print(line(r), flush=True)
            for e in sorted(set(r["errors"])):
                print(f"  {e}", file=sys.stderr)
            if r["own"] > 0.7:
                print(f"  the readers' own process used {r['own']:.0%} of a CPU: these times are partly its own",
                      file=sys.stderr)
            failed = failed or bool(r["errors"]) or not r["times"]
    finally:
        if cpus:
            os.sched_setaffinity(0, set(every))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
