"""How long a dashboard takes to open after new data: with no version, with one, and prepared. docs/reference/load.md has the numbers.

    YAMLBOARD_TEST_PG_URL=postgresql+psycopg://… uv run --extra postgres --group browser python tests/load/fresh.py

On a PostgreSQL it fills a table, serves six charts that read it, and opens them in Chromium: from the address to the last chart drawn.
The new data is one more line in the table of loads, and a call to ``--hints``. Then the memory that the store of results takes.
"""

import argparse
import functools
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

TOKEN, ROWS, LOADS = "t" * 40, "yb_fresh_rows", "yb_fresh_loads"
DRAWN = """n => document.querySelectorAll('[data-testid=stVegaLiteChart] canvas, [data-testid=stVegaLiteChart] svg.marks').length >= n
          && !document.body.innerText.includes('Running query')"""
CHARTS = [("region", "line", "sum"), ("region", "column", "avg"), ("shop", "line", "sum"), ("shop", "column", "avg"), ("kind", "line", "sum"), ("kind", "column", "avg")]


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


def fill(url: str, rows: int) -> None:
    from sqlalchemy import create_engine

    with create_engine(url).begin() as con:
        for s in (f"drop table if exists {ROWS}", f"drop table if exists {LOADS}", f"create table {LOADS} (id serial, done timestamp default now())",
                  f"insert into {LOADS} default values", f"""create table {ROWS} as select date '2026-12-30' - (mod(i, 365)) as day, 'R' || mod(i, 4) as region,
                  'S' || mod(i, 12) as shop, 'K' || mod(i, 7) as kind, 5 + mod(i, 200) as amount from generate_series(1, {rows}) t(i)"""):
            con.exec_driver_sql(s)


def run_sql(url: str, *statements: str) -> None:
    from sqlalchemy import create_engine

    with create_engine(url).begin() as con:
        for s in statements:
            con.exec_driver_sql(s)


def write_board(folder: Path, url: str, mode: str) -> None:
    source = {"url": url} | ({"cache": "1d", "version": {"sql": f"select max(id) as id, max(done) as data_at from {LOADS}", "every": "1h"}} if mode != "by time" else {})
    (folder / "datasources.yml").write_text(json.dumps({"default": source}))
    cells = []
    for i, (by, chart, how) in enumerate(CHARTS):
        (folder / f"r{i}.yml").write_text(json.dumps({
            "id": f"r{i}", "title": f"R{i}", "sql": f"select * from {ROWS}", "view": {
                "rows": ["day"], "columns": [by], "grains": {"day": "month"}, "chart": chart, "measures": [{"field": "amount", "aggregation": how}]},
            "result_columns": [{"name": "day", "type": "date", "groupable": True, "grains": "all"}, {"name": by, "groupable": True},
                               {"name": "amount", "type": "integer", "measures": ["sum", "avg"]}]}))
        cells.append({"report": f"r{i}"})
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 3, "height": 260}, "cells": cells}))
    if mode == "prepared":
        (folder / "board.yml").write_text("prepare: {dashboards: [D]}\n")


class Board:
    def __init__(self, url: str, mode: str) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.folder, self.port, self.hints = Path(self.dir.name), free_port(), free_port()
        reports = self.folder / "reports"
        reports.mkdir()
        write_board(reports, url, mode)
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        more = ["--cache-ttl", "0"] if mode == "by time" else ["--hints", str(self.hints)]  # 0: each opening is a first one
        self.process = subprocess.Popen(
            [sys.executable, "-m", "yamlboard", "run", str(reports), "--log-dir", str(self.folder / "logs"), *more, f"--server.port={self.port}",
             "--server.headless=true"], env={**os.environ, "YAMLBOARD_HINT_TOKEN": TOKEN}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(300):
            try:
                self.http.open(f"http://127.0.0.1:{self.port}/_stcore/health", timeout=1).close()
                return
            except OSError:
                time.sleep(0.1)
        raise SystemExit("the board did not start")

    def log(self) -> str:
        return "".join(p.read_text() for p in (self.folder / "logs").glob("yamlboard.log*"))

    def queries(self) -> int:
        return len(re.findall(r" run [0-9a-f-]{36} on ", self.log()))

    def rounds(self) -> int:
        return self.log().count("6 of 6 ready")

    def call(self) -> None:
        self.http.open(urllib.request.Request(f"http://127.0.0.1:{self.hints}/look", method="POST", headers={"Authorization": f"Bearer {TOKEN}"})).close()

    def close(self) -> None:
        self.process.terminate()
        self.process.wait(20)
        self.dir.cleanup()


def measure(url: str, mode: str, times: int, browser) -> tuple[list[float], list[float], list[int]]:
    """The seconds to open after new data, and for who comes next; the queries of the first one."""
    board = Board(url, mode)
    first, second, asked = [], [], []
    try:
        opened(board, browser)  # the process loads what it needs once
        for i in range(times):
            if mode == "prepared":
                wait(lambda i=i: board.rounds() >= i + 1)
            if mode != "by time":
                run_sql(url, f"insert into {LOADS} default values")
                board.call()
                time.sleep(2)  # the look
            if mode == "prepared":
                wait(lambda i=i: board.rounds() >= i + 2)
            before = board.queries()
            first.append(opened(board, browser))
            asked.append(board.queries() - before)
            if mode != "by time":
                second.append(opened(board, browser))
    finally:
        board.close()
    return first, second, asked


def wait(true) -> None:
    end = time.monotonic() + 200
    while not true():
        if time.monotonic() > end:
            raise SystemExit("the pages were never ready")
        time.sleep(0.2)


def opened(board: Board, browser) -> float:
    context = browser.new_context(viewport={"width": 1600, "height": 1000})
    page = context.new_page()
    start = time.perf_counter()
    page.goto(f"http://127.0.0.1:{board.port}/dashboard")
    page.wait_for_function(DRAWN, arg=len(CHARTS), timeout=120_000)
    took = time.perf_counter() - start
    context.close()
    return took


def memory() -> None:
    """What the store's 64 MB are for the process, full of results of 200 and of 20,000 rows."""
    import pandas as pd

    from yamlboard.results import Results

    def resident() -> int:
        return int(re.search(r"VmRSS:\s+(\d+)", Path("/proc/self/status").read_text())[1]) // 1024

    def result(rows: int, i: int) -> pd.DataFrame:
        return pd.DataFrame({"n": range(rows), "region": [f"R{j % 4}" for j in range(rows)], "amount": [j * 1.5 + i for j in range(rows)]})

    for rows in (200, 20_000):
        store, before, i = Results(64 * 2**20), resident(), 0
        while not store._pushed:
            store.get(str(i), {"v": 1}, 1e9, 0, functools.partial(result, rows, i))
            i += 1
        print(f"| {rows:,} | {i:,} | {store._used / 2**20 / len(store._kept) * 1024:,.0f} KB | {resident() - before} MB |")
        store.clear()


def main() -> None:
    from playwright.sync_api import sync_playwright

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rows", type=int, default=5_000_000)
    p.add_argument("--times", type=int, default=5)
    args = p.parse_args()
    url = os.environ["YAMLBOARD_TEST_PG_URL"]
    fill(url, args.rows)
    try:
        print("| | Opens in, median | From, to | Queries | Who comes next |\n|---|---|---|---|---|")
        with sync_playwright() as play:
            browser = play.chromium.launch()
            for mode in ("by time", "with a version", "prepared"):
                first, second, asked = measure(url, mode, args.times, browser)
                after = f"{statistics.median(second):.1f} s" if second else ""
                print(f"| {mode} | {statistics.median(first):.1f} s | {min(first):.1f} to {max(first):.1f} s | {max(asked)} | {after} |", flush=True)
            browser.close()
    finally:
        run_sql(url, f"drop table {ROWS}", f"drop table {LOADS}")
    print("\n| Rows of a result | Results kept | Each | The process grew by |\n|---|---|---|---|")
    memory()


if __name__ == "__main__":
    main()
