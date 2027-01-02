"""The cache that follows the data, as a reader sees it in a browser: on a board that runs, with its threads and its port for calls."""

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request

import duckdb
import pytest
import yaml

pytestmark = pytest.mark.browser
TOKEN = "t" * 40
MEASURE = [{"field": "amount", "aggregation": "max"}]
SAID = """() => [...document.querySelectorAll('[data-testid=stCaptionContainer]')].map(e => e.innerText).filter(t => t.includes('data of'))"""


def free():
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


class Data:
    """A Parquet file, which every process reads while another one writes the next: the version is in it, with the rows."""

    def __init__(self, file):
        self.file, self.loads = file, 0

    def load(self):
        """Load ``n``: each region's amount is ``n``, and the data is of 14:``n``."""
        self.loads += 1
        new = self.file.with_suffix(".new")
        duckdb.sql(f"copy (select r as region, {self.loads} as amount, timestamp '2026-12-30 14:00:00' + interval {self.loads} minute as done "
                   f"from (values ('North'), ('South')) t(r)) to '{new}' (format parquet)")
        new.replace(self.file)


@pytest.fixture
def started(tmp_path):
    """``start(every)``: a board on a file of data, its address, its port for calls and the data."""
    running = []

    def start(every, slow="", reports=("one",), more=lambda root: None):
        data = Data(tmp_path / "sales.parquet")
        data.load()
        root = tmp_path / "reports"
        (root / "dashboards").mkdir(parents=True)
        (root / "datasources.yml").write_text(yaml.safe_dump({"default": {"url": "duckdb:///:memory:", "cache": "1d", "version": {
            "sql": f"select max(done) as data_at from '{data.file}'", "every": every}}}))
        for rid in reports:
            (root / f"{rid}.yml").write_text(yaml.safe_dump({
                "id": rid, "title": rid, "sql": f"select region, amount, '{rid}' as w from '{data.file}' {slow}",
                "view": {"rows": ["region"], "measures": MEASURE, "chart": "kpi"} if rid == "one" else {"rows": ["region"], "measures": MEASURE},
                "result_columns": [{"name": "region", "groupable_rows": True}, {"name": "amount", "type": "integer", "measures": ["max"]}]}))
        (root / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 4, "height": 200},
                                                                "cells": [{"report": r} for r in reports]}))
        more(root)
        port, hints, log = free(), free(), tmp_path / "board.log"
        with log.open("w") as out:
            app = subprocess.Popen(
                [sys.executable, "-m", "yamlboard", "run", str(root), "--log-dir", str(tmp_path / "logs"), "--hints", str(hints),
                 f"--server.port={port}", "--server.address=127.0.0.1", "--server.headless=true"],
                stdout=out, stderr=out, env={**os.environ, "YAMLBOARD_HINT_TOKEN": TOKEN})
        running.append(app)
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(300):
            try:
                direct.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=1).close()
                break
            except OSError:
                assert app.poll() is None, log.read_text()
                time.sleep(0.1)

        def call():
            with direct.open(urllib.request.Request(f"http://127.0.0.1:{hints}/look", method="POST",
                                                    headers={"Authorization": f"Bearer {TOKEN}"}), timeout=5) as r:
                assert r.status == 204

        return f"http://127.0.0.1:{port}", call, data

    yield start
    for app in running:
        app.terminate()
        app.wait(10)


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        yield browser.new_page(viewport={"width": 1400, "height": 900})
        browser.close()


def said(page, n):
    """The minute of the data that each of the page's ``n`` charts says."""
    page.wait_for_function(f"() => ({SAID})().length >= {n}", timeout=30_000)
    return [int(re.search(r"data of 2026-12-30 14:(\d\d)", t)[1]) for t in page.evaluate(SAID)]


def figures(page):
    """The cards' numbers."""
    page.wait_for_function("() => document.querySelectorAll('[data-testid=stMetricValue]').length > 0", timeout=30_000)
    return {t.strip() for t in page.locator("[data-testid=stMetricValue]").all_inner_texts()}


def test_after_a_call_a_reload_shows_the_new_figures(started, page):
    url, call, data = started("1h")
    page.goto(f"{url}/?report=one")
    assert said(page, 1) == [1] and figures(page) == {"1"}
    data.load()
    page.reload()
    assert said(page, 1) == [1] and figures(page) == {"1"}, "nobody said that the data changed"
    call()
    until = time.monotonic() + 15
    while said(page, 1) != [2]:
        assert time.monotonic() < until
        time.sleep(0.3)
        page.reload()
    assert figures(page) == {"2"}


def test_a_joined_report_is_ready_with_the_new_data_of_one_of_its_databases(started, page, tmp_path):
    """Two databases, read ahead when one changes: the page that opens then shows the new rows, with no load of its own."""
    stock = tmp_path / "stock.sqlite"

    def units(n):
        with sqlite3.connect(stock) as con:
            con.execute("create table if not exists stock (region text, units integer)")
            con.execute("delete from stock")
            con.executemany("insert into stock values (?, ?)", [("North", n), ("South", n)])

    def joined(root):
        units(100)
        here = yaml.safe_load((root / "datasources.yml").read_text())
        (root / "datasources.yml").write_text(yaml.safe_dump(here | {"shop": {"url": f"sqlite:///{stock}"}}))
        (root / "both.yml").write_text(yaml.safe_dump({
            "id": "both", "title": "Both", "sql": "select s.region, s.amount + t.units as total from s join t using (region)", "cache": "1d",
            "sources": {"s": {"datasource": "default", "sql": f"select region, amount from '{tmp_path / 'sales.parquet'}'"},
                        "t": {"datasource": "shop", "sql": "select region, units from stock", "version": {
                            "sql": "select sum(units) as n from stock", "every": "1h"}}},
            "view": {"rows": ["region"], "measures": [{"field": "total", "aggregation": "max"}], "chart": "kpi"},
            "result_columns": [{"name": "region", "groupable_rows": True}, {"name": "total", "type": "integer", "measures": ["max"]}]}))
        (root / "board.yml").write_text("prepare: {reports: [both]}\n")

    def runs():
        text = "".join(p.read_text() for p in (tmp_path / "logs").glob("yamlboard.log*"))
        return [line for line in text.splitlines() if re.search(r" run [0-9a-f-]{36} on ", line)], text.count("1 of 1 ready on default + shop")

    def ready(n):
        until = time.monotonic() + 90
        while runs()[1] < n:
            assert time.monotonic() < until
            time.sleep(0.2)

    url, call, _ = started("1h", more=joined)
    ready(1)
    for n, change, shown in ((1, None, "101"), (2, lambda: units(200), "201")):
        if change:
            change()
            call()
            ready(n)
        before = len(runs()[0])
        page.goto(f"{url}/?report=both")
        assert figures(page) == {shown}
        assert len(runs()[0]) == before and all("prepared=yes" in line for line in runs()[0])


def test_the_charts_of_a_dashboard_agree_while_data_loads(started, page):
    # More charts than the page reads at once, and slow ones: the version changes between the first one's query and the last one's.
    charts = [f"r{i}" for i in range(16)]
    url, _, data = started("1s", "where (select sum(hash(i) % 7) from range(30000000) t(i)) > 0", charts)
    stop = threading.Event()

    def loading():
        while not stop.is_set() and data.loads < 59:
            data.load()
            stop.wait(0.5)

    thread, seen = threading.Thread(target=loading), []
    page.goto(f"{url}/dashboard")
    said(page, len(charts))
    thread.start()
    try:
        for _ in range(8):
            page.reload()
            seen.append(said(page, len(charts)))
    finally:
        stop.set()
        thread.join(10)
    assert all(len(set(round_)) == 1 for round_ in seen), seen
    assert len({r[0] for r in seen}) > 2, "the data did change under the page"
