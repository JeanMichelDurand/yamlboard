"""An axis by hour in the board's time zone, in a browser of another one: neither engine knows zones, yamlboard writes the times."""

import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

pytestmark = pytest.mark.browser

REPORT = """id: {kind}
title: {kind}
sql: select timestamp '2026-10-24 22:00' + to_hours(i) as ts, i + 1 as n from range(5) t(i)
result_columns:
  - {{name: ts, type: timestamp, filterable: true, groupable: true, grains: all}}
  - {{name: n, type: integer, measures: [sum]}}
view: {{rows: [ts], grains: {{ts: hour}}, chart: {kind}, measures: [{{field: n, aggregation: sum}}]}}
"""
# Five hours around the change of 25 October 2026 in Paris, which has 02:00 twice.
HOURS = ["2026-10-25 00:00", "2026-10-25 01:00", "2026-10-25 02:00", "2026-10-25 02:00 +01:00", "2026-10-25 03:00"]
MARKS = """() => [...document.querySelectorAll('.vega-embed .mark-symbol.role-mark path, .vega-embed .mark-rect.role-mark path, \
.scatterlayer .points path, .barlayer .points path')].map(e => e.getBoundingClientRect()).map(r => [r.x + r.width / 2, r.y + r.height / 2])"""
TIP = """() => { const vega = document.querySelector('#vg-tooltip-element.visible');
  return vega ? vega.innerText.replace(/\\s+/g, ' ') : [...document.querySelectorAll('.hoverlayer text')].map(e => e.textContent).join(' ') }"""
LABELS = "() => [...document.querySelectorAll('.vega-embed text, .xaxislayer-above text')].map(e => e.textContent)"


@pytest.fixture(scope="module", params=["vega", "plotly"])
def board(request, tmp_path_factory):
    if request.param == "plotly":
        pytest.importorskip("plotly")
    folder = tmp_path_factory.mktemp("board")
    (folder / "board.yml").write_text("time_zone: Europe/Paris\n")
    (folder / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    for kind in ("line", "column"):
        (folder / f"{kind}.yml").write_text(REPORT.format(kind=kind))
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    url, log = f"http://127.0.0.1:{port}", folder / "board.log"
    with log.open("w") as out:
        app = subprocess.Popen(
            [sys.executable, "-m", "yamlboard", "run", str(folder), "--log-dir", str(folder / "logs"), f"--server.port={port}",
             "--server.address=127.0.0.1", "--server.headless=true"], stdout=out, stderr=out, env={**os.environ, "YAMLBOARD_CHARTS": request.param})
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


@pytest.mark.parametrize("kind", ["line", "column"])
def test_the_hours_of_the_board_in_a_browser_of_another_zone(board, kind):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        page = browser.new_context(timezone_id="Asia/Tokyo", viewport={"width": 1500, "height": 900}).new_page()
        page.goto(f"{board}/?report={kind}")
        until, marks = time.monotonic() + 30, []
        while len(marks) < 5 and time.monotonic() < until:
            page.wait_for_timeout(300)
            marks = page.evaluate(MARKS)
        page.wait_for_timeout(1000)  # drawn anew once the page knows its width
        for i, ((x, y), hour) in enumerate(zip(page.evaluate(MARKS), HOURS, strict=True)):
            until, said = time.monotonic() + 10, ""
            while not said.endswith(str(i + 1)) and time.monotonic() < until:
                page.mouse.move(x - 1, y)
                page.mouse.move(x, y)
                page.wait_for_timeout(200)
                said = page.evaluate(TIP)
            assert f"{hour}Sum" in said.replace(" Sum", "Sum"), said
        labels = page.evaluate(LABELS)
        assert HOURS[0] in labels and not any("22:00" in t for t in labels)
        if kind == "column":
            assert HOURS[3] in labels  # whole, its offset too
        browser.close()
