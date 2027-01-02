"""How many readers one server holds while a dashboard still opens within the target. docs/design/first-paint.md has the protocol.

    uv run --group browser python tests/load/dashboards.py --readers 1 10 20 --cpus 1

For each number of readers it starts a new `yamlboard run` on its own CPUs (Linux). All readers but one speak to it by
websocket, as a browser does, and draw nothing. The last one is a real Chromium, which times what its reader waits for: from
the click that picks a dashboard to the last chart on screen. Every reader opens a dashboard, looks at it (`--think` seconds on
average, at random), and opens another.

Three times are given, 95 in 100 of each: *page*, the whole answer as the websocket readers get it; *server*, in the browser,
until the last chart on screen has arrived; *screen*, until it is drawn. The difference of the last two is the browser's share.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import os
import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import load  # tests/load/load.py: the server, held to its CPUs, and what it used

WIDTH, HEIGHT, TARGET = 1440, 900, 0.2
REPORT = """\
id: load
title: Load
sql: select * from facts
result_columns:
  - {{name: day, type: date, label: Day, filterable: true, groupable_rows: true, grains: all}}
  - {{name: series, label: Series, filterable: true, groupable: true}}
{measures}
view:
  rows: [day]
  grains: {{day: month}}
  columns: [series]
  measures: [{{field: m1, aggregation: sum}}]
"""
# In the page: when each message came, and when each chart was last drawn and painted.
HOOK = """() => {
  const m = window.__m = {down: 0, came: [], charts: new Map()};
  const Own = window.WebSocket;
  window.WebSocket = class extends Own { constructor(...a) { super(...a);
    this.addEventListener('message', e => m.came.push([performance.now(), e.data.byteLength || e.data.size || 0])); } };
  addEventListener('pointerdown', e => { m.down = e.timeStamp; }, true);
  const chart = '[data-testid=stVegaLiteChart]';
  new MutationObserver(all => { const hit = new Set();
    for (const r of all) { const at = (r.target.nodeType === 1 ? r.target : r.target.parentElement)?.closest(chart); if (at) hit.add(at);
      for (const n of r.addedNodes) if (n.nodeType === 1) { if (n.matches(chart)) hit.add(n); n.querySelectorAll(chart).forEach(c => hit.add(c)); } }
    const drawn = [...hit].filter(c => c.querySelector('.marks'));
    if (drawn.length) requestAnimationFrame(() => { const after = new MessageChannel();  // once the frame is painted
      after.port1.onmessage = () => drawn.forEach(c => m.charts.set(c, performance.now())); after.port2.postMessage(0); });
  }).observe(document, {subtree: true, childList: true, attributes: true});
  window.__seen = name => [...document.querySelectorAll(chart)].filter(c => c.closest('[data-testid=stColumn]')?.innerText.includes(name + ' chart ')
    && m.charts.has(c) && c.getBoundingClientRect().top < innerHeight).map(c => m.charts.get(c));
}"""


def make_board(folder: Path, dashboards: int, charts: int, series: int) -> list[str]:
    import duckdb

    with duckdb.connect(str(folder / "facts.duckdb")) as con:
        measures = ", ".join(f"cast(5 + hash(i, {m}) % 200 as integer) as m{m}" for m in range(1, charts + 1))
        con.execute(f"""create table facts as select date '2026-12-30' - cast((i * 7919) % 365 as integer) as day,
            'Series ' || lpad(cast(i % {series} as varchar), 3, '0') as series, {measures} from range(0, 100000) t(i)""")
    (folder / "datasources.yml").write_text(f'default: "duckdb:///{folder / "facts.duckdb"}"\n', encoding="utf-8")
    (folder / "load.yml").write_text(REPORT.format(measures="\n".join(
        f"  - {{name: m{m}, type: integer, label: Measure {m}, measures: [sum, avg]}}" for m in range(1, charts + 1))), encoding="utf-8")
    (folder / "dashboards").mkdir()
    names = [f"Board {d}" for d in range(1, dashboards + 1)]
    for d, name in enumerate(names):  # the same charts in another order, so that each opening draws others in each place
        cells = [{"report": "load", "title": f"{name} chart {c + 1}", "view": {
            "chart": ["line", "column-stacked"][c % 2], "row": "day", "grains": {"day": "month"}, "column": "series",
            "measures": [f"sum_m{1 + (c + d) % charts}"]}} for c in range(charts)]
        (folder / "dashboards" / f"board-{d + 1}.json").write_text(json.dumps(
            {"yamlboard_dashboard": 1, "name": name, "grid": {"columns": 2, "height": 300}, "cells": cells}), encoding="utf-8")
    return names


class Reader:
    """By websocket: opens dashboards, draws nothing."""

    def __init__(self, port: int, seed: int, names: list[str], charts: int) -> None:
        self.url, self.names, self.charts = f"ws://127.0.0.1:{port}/_stcore/stream", names, charts
        self.random, self.widget, self.now = random.Random(seed), "", names[0]

    async def open(self, ws, name: str) -> None:
        from streamlit.proto.BackMsg_pb2 import BackMsg
        from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

        ask = BackMsg()
        ask.rerun_script.query_string = "dashboard=" + (self.now if self.widget else name).replace(" ", "+")
        ask.rerun_script.page_name = "dashboard"
        if self.widget:
            ask.rerun_script.widget_states.widgets.add(id=self.widget, string_value=name)
        await ws.send(ask.SerializeToString())
        drawn, titles = 0, 0
        while True:
            said = ForwardMsg.FromString(await asyncio.wait_for(ws.recv(), 120))
            kind = said.WhichOneof("type")
            if kind == "new_session":
                drawn = titles = 0
            elif kind == "ref_hash":  # a message this browser already has: Streamlit sends its name alone
                drawn += 1
            elif kind == "delta":
                element = said.delta.new_element
                what = element.WhichOneof("type")
                if what == "selectbox" and element.selectbox.label == "Dashboard":
                    self.widget = element.selectbox.id
                elif what == "markdown" and f"{name} chart " in element.markdown.body:
                    titles += 1
                elif what == "exception":
                    raise ValueError(f"{name}: an error on the page")
                elif what in ("vega_lite_chart", "arrow_vega_lite_chart"):
                    drawn += 1
            elif kind == "script_finished" and said.script_finished != ForwardMsg.FINISHED_EARLY_FOR_RERUN:
                if titles < self.charts or drawn < self.charts:
                    raise ValueError(f"{name}: {titles} titles and {drawn} charts of {self.charts}")
                self.now = name
                return

    async def read(self, start: float, think: float, begin: float, end: float, times: list, errors: list) -> None:
        from websockets.asyncio.client import connect

        await asyncio.sleep(max(0, start - time.monotonic()))
        try:
            async with connect(self.url, max_size=None, proxy=None, ping_interval=None,
                               subprotocols=["streamlit", "PLACEHOLDER_AUTH_TOKEN"]) as ws:
                await self.open(ws, self.now)
                while True:
                    await asyncio.sleep(self.random.expovariate(1 / think))
                    asked = time.monotonic()
                    if asked >= end:
                        return
                    await self.open(ws, self.random.choice([n for n in self.names if n != self.now]))
                    if asked >= begin:
                        times.append(time.monotonic() - asked)
        except Exception as e:  # noqa: BLE001  one reader's failure is a result, not the end of the test
            errors.append(f"{type(e).__name__}: {e}"[:300])


async def watch(port: int, names: list[str], begin: float, end: float, seen: list, errors: list) -> None:
    """The reader with a browser: (server, screen) of each of its openings, in seconds."""
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--no-proxy-server"], executable_path=os.environ.get("YAMLBOARD_CHROMIUM") or None)
        page = await browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        await page.add_init_script(f"({HOOK})()")
        try:
            await page.goto(f"http://127.0.0.1:{port}/dashboard?dashboard={names[0].replace(' ', '+')}")
            await page.wait_for_function("name => __seen(name).length > 0", arg=names[0], timeout=60000)
            turn = 0
            while time.monotonic() < end:
                turn += 1
                name, asked = names[turn % len(names)], time.monotonic()
                await page.locator("[data-testid=stSidebar] [role=combobox]").first.click()
                option = page.get_by_role("option", name=name, exact=True)
                await option.wait_for()
                await page.evaluate("() => { __m.came = []; }")
                await option.click()
                await page.wait_for_function("""name => { const t = __seen(name), all = [...t, ...__m.came.map(m => m[0])];
                    return t.length && performance.now() - Math.max(...all) > 400; }""", arg=name, timeout=60000)
                down, came, drawn = await page.evaluate("name => [__m.down, __m.came, __seen(name)]", name)
                last = max(drawn)
                arrived = [t for t, size in came if size > 300 and t <= last]  # a small message is Streamlit's own
                if asked >= begin:
                    seen.append(((max(arrived) - down) / 1000, (last - down) / 1000))
                await asyncio.sleep(1)  # more often than the others, for enough openings to say 95 in 100
        except Exception as e:  # noqa: BLE001
            errors.append(f"browser: {type(e).__name__}: {e}"[:300])
        finally:
            await browser.close()


def seconds(value: float) -> str:
    return "-" if math.isnan(value) else f"{value:.2f} s"


def p95(values: list[float]) -> float:
    values = sorted(values)
    return values[max(0, math.ceil(len(values) * 0.95) - 1)] if values else math.nan


async def measure(server: load.Server, readers: int, a: argparse.Namespace, names: list[str]) -> dict:
    first: list[str] = []
    for name in names:  # every dashboard once, so that the results are there
        await Reader(server.port, 0, [name], a.charts).read(0, 1, 0, 0, [], first)
    now = time.monotonic()
    begin = now + max(8, a.think)
    end = begin + a.duration
    times, errors, seen = [], list(first), []
    others = [asyncio.create_task(Reader(server.port, n + 1, names, a.charts).read(
        now + (begin - now) / 2 * n / max(readers - 1, 1), a.think, begin, end, times, errors)) for n in range(readers - 1)]
    eyes = asyncio.create_task(watch(server.port, names, begin, end, seen, errors))
    await asyncio.sleep(begin - time.monotonic())
    cpu, at, memory = server.cpu(), time.monotonic(), 0
    while time.monotonic() < end:
        with contextlib.suppress(OSError):
            memory = max(memory, server.memory())
        await asyncio.sleep(1)
    used = (server.cpu() - cpu) / (time.monotonic() - at)
    await asyncio.gather(eyes, *others)
    return {"readers": readers, "rate": (len(times) + len(seen)) / a.duration, "page": p95(times), "server": p95([s for s, _ in seen]),
            "screen": p95([s for _, s in seen]), "half": sorted(s for _, s in seen)[len(seen) // 2] if seen else math.nan,
            "n": len(seen), "cpu": used, "memory": memory, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--readers", type=int, nargs="+", default=[1, 10, 20, 30])
    p.add_argument("--think", type=float, default=10, help="seconds a reader looks at a dashboard, on average")
    p.add_argument("--duration", type=float, default=60, help="seconds measured, once the readers have arrived")
    p.add_argument("--dashboards", type=int, default=4)
    p.add_argument("--charts", type=int, default=10, help="per dashboard")
    p.add_argument("--series", type=int, default=5, help="per chart")
    p.add_argument("--cache-ttl", type=int, default=600, help="the board's; 0: every opening runs its queries")
    p.add_argument("--cpus", type=int, default=1, help="CPUs of the server; the readers and the browser get the others")
    a = p.parse_args(argv)
    every = sorted(os.sched_getaffinity(0))
    if a.cpus >= len(every):
        p.error(f"--cpus {a.cpus} leaves none of the {len(every)} CPUs to the readers")
    os.sched_setaffinity(0, set(every[a.cpus:]))
    print("| Readers | Openings a second | Page | Server | Screen, half | Screen, 95 in 100 | Within 0.2 s | CPU | Memory | Errors |\n"
          "|---|---|---|---|---|---|---|---|---|---|", flush=True)
    failed = False
    for readers in a.readers:
        with tempfile.TemporaryDirectory() as folder:
            names = make_board(Path(folder), a.dashboards, a.charts, a.series)
            with load.Server(Path(folder), a.cache_ttl, set(every[:a.cpus])) as server:
                r = asyncio.run(measure(server, readers, a, names))
        held = r["n"] and r["screen"] <= TARGET and not r["errors"]
        print(f"| {readers} | {r['rate']:.1f} | {seconds(r['page'])} | {seconds(r['server'])} | {seconds(r['half'])} | {seconds(r['screen'])} ({r['n']}) | "
              f"{'yes' if held else 'no'} | {r['cpu']:.0%} | {r['memory']} MiB | {len(r['errors'])} |", flush=True)
        for e in sorted(set(r["errors"])):
            print(f"  {e}", file=sys.stderr)
        failed = failed or bool(r["errors"])
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
