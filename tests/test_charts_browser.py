"""Bar charts in a browser: every bar has its label. Runs with YAMLBOARD_TEST_BROWSER set, as CI does."""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from urllib.parse import unquote

import pytest

from yamlboard import charts

pytestmark = pytest.mark.browser
REPORT = """id: r{n}
title: R{n}
sql: select 'event ' || lpad(cast(i as varchar), 2, '0') as ev, (i * 37) % 23 + 1 as n from range({n}) t(i)
result_columns:
  - {{name: ev, groupable: true}}
  - {{name: n, type: integer, measures: [sum]}}
view: {{rows: [ev], measures: [{{field: n, aggregation: sum}}], chart: bar, sort_by_value: true}}
"""
BARS = (12, 22, 45)
# Three columns on two axes, and a click filters: two groups of bars hear it.
TWO_AXES = """id: two_axes
title: Two axes
sql: select * from (values ('one', 5, 7, 100), ('two', 6, 8, 300)) t(ev, a, b, c)
result_columns:
  - {name: ev, groupable: true, filterable: true}
  - {name: a, type: integer, measures: [sum]}
  - {name: b, type: integer, measures: [sum]}
  - {name: c, type: integer, measures: [sum]}
view:
  rows: [ev]
  measures: [{field: a, aggregation: sum}, {field: b, aggregation: sum}, {field: c, aggregation: sum, axis: secondary}]
  chart: stacked_column
"""
LABELS = """() => [...document.querySelectorAll('svg')].map(s => [...s.querySelectorAll('text')].filter(
  t => /^event/.test(t.textContent) && getComputedStyle(t).opacity !== '0').sort(
  (a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top).map(t => t.textContent)).filter(l => l.length)"""

# The middle of the tallest column of a colour: that of the second axis over "two".
TALLEST = """hex => {
  const rgb = 'rgb(' + [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)).join(', ') + ')';
  const box = [...document.querySelectorAll('svg path')].filter(p => getComputedStyle(p).fill === rgb).map(
    p => p.getBoundingClientRect()).filter(b => b.height > 40).sort((a, b) => b.height - a.height)[0];
  return box && [box.x + box.width / 2, box.y + box.height / 2]}"""


@pytest.fixture(params=["vega", "plotly"])
def board(request, tmp_path):
    if request.param == "plotly":
        pytest.importorskip("plotly")
    for n in BARS:
        (tmp_path / f"r{n}.yml").write_text(REPORT.format(n=n), encoding="utf-8")
    (tmp_path / "two_axes.yml").write_text(TWO_AXES, encoding="utf-8")
    (tmp_path / "dashboards").mkdir()
    (tmp_path / "dashboards" / "d.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 2, "height": 300}, "cells": [{"report": f"r{n}"} for n in BARS]}))
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    log = tmp_path / "board.log"
    with log.open("w") as out:
        app = subprocess.Popen(
            [sys.executable, "-m", "yamlboard", "run", str(tmp_path), "--log-dir", str(tmp_path / "logs"), f"--server.port={port}",
             "--server.address=127.0.0.1", "--server.headless=true"], stdout=out, stderr=out,
            env={**os.environ, "YAMLBOARD_CHARTS": request.param})
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for _ in range(300):
            try:
                direct.open(f"{url}/_stcore/health", timeout=1).close()
                break
            except OSError:
                assert app.poll() is None, log.read_text()
                time.sleep(0.1)
        yield url
    finally:
        app.terminate()
        app.wait(10)


def test_every_bar_of_a_dashboard_chart_has_its_label_highest_first(board):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        page = browser.new_page()
        page.goto(f"{board}/dashboard")
        until, drawn = time.monotonic() + 30, []
        while [len(names) for names in drawn] != list(BARS) and time.monotonic() < until:
            page.wait_for_timeout(100)
            drawn = page.evaluate(LABELS)
        browser.close()
    for n, names in zip(BARS, drawn, strict=True):
        assert names == [f"event {i:02}" for i in sorted(range(n), key=lambda i: -((i * 37) % 23 + 1))]


def test_columns_on_two_axes_are_drawn_and_one_of_the_second_filters(board):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        page = browser.new_page()
        page.goto(f"{board}/?report=Two%20axes")
        page.locator("svg text", has_text="two").first.wait_for(timeout=30_000)
        until, at = time.monotonic() + 30, None
        while not at and time.monotonic() < until:
            page.wait_for_timeout(100)
            at = page.evaluate(TALLEST, charts.PALETTE[2])
        assert at, "no column on the second axis"
        page.mouse.click(*at)
        page.wait_for_url(lambda url: '"values":["two"]' in unquote(url).replace(" ", ""), timeout=30_000)
        browser.close()
