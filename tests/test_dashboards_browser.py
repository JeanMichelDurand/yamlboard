"""What only a browser shows of the board's two pages: the address of a dashboard, and the buttons that Streamlit puts on a chart."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from tests.conftest import EXAMPLES

pytestmark = pytest.mark.browser
BUTTONS = """() => [...document.querySelectorAll('[data-testid=stElementToolbarButton], .modebar-btn')].filter(e => e.offsetParent)
  .map(e => e.dataset.title || e.querySelector('button').getAttribute('aria-label'))"""
CHART = "[data-testid=stVegaLiteChart] canvas, [data-testid=stVegaLiteChart] svg, .modebar-btn"
PNG = {"vega": "Download as PNG", "plotly": "Download plot as a PNG"}


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    out = tmp_path_factory.mktemp("board") / "reports"
    shutil.copytree(EXAMPLES, out)
    return out


@pytest.fixture(scope="module", params=["vega", "plotly"])
def engine(request):
    if request.param == "plotly":
        pytest.importorskip("plotly")
    return request.param


@pytest.fixture(scope="module")
def board(folder, engine):
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    url, log = f"http://127.0.0.1:{port}", folder.parent / "board.log"
    with log.open("w") as out:
        app = subprocess.Popen(
            [sys.executable, "-m", "yamlboard", "run", str(folder), "--log-dir", str(folder.parent / "logs"), f"--server.port={port}",
             "--server.address=127.0.0.1", "--server.headless=true"], stdout=out, stderr=out, env={**os.environ, "YAMLBOARD_CHARTS": engine})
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


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        yield browser.new_page(viewport={"width": 1400, "height": 900})
        browser.close()


def opened(page, name):
    page.get_by_role("heading", name=name, exact=True).wait_for(timeout=30_000)


def test_the_address_names_the_dashboard_it_shows(board, page, folder):
    """``/dashboard`` alone opened another one, once one came first in the list."""
    from playwright.sync_api import expect

    page.goto(f"{board}/dashboard")
    opened(page, "Overview")
    expect(page).to_have_url(f"{board}/dashboard?dashboard=Overview", timeout=10_000)
    link = page.url
    text = (folder / "dashboards" / "overview.json").read_text(encoding="utf-8")
    (folder / "dashboards" / "a.json").write_text(text.replace('"Overview"', '"Another"'), encoding="utf-8")
    try:
        page.goto(link)
        opened(page, "Overview")
        page.goto(f"{board}/dashboard?dashboard=Gone")
        opened(page, "Another")
        expect(page).to_have_url(f"{board}/dashboard?dashboard=Another", timeout=10_000)
        page.get_by_role("combobox", name="Dashboard").click()
        page.get_by_role("option", name="Overview").click()
        expect(page).to_have_url(re.compile("dashboard=Overview$"), timeout=10_000)
        assert not page.get_by_role("button", name="Clear value").count()
    finally:
        (folder / "dashboards" / "a.json").unlink()


def test_a_chart_has_no_second_table_nor_full_screen(board, page, engine):
    page.goto(f"{board}/?report=Sales")
    page.locator(CHART).first.wait_for(state="attached", timeout=30_000)
    page.wait_for_timeout(1000)
    assert PNG[engine] in page.evaluate(BUTTONS) and not {"Show data", "Fullscreen"} & set(page.evaluate(BUTTONS))
    assert page.get_by_role("button", name="Full screen").count() and page.get_by_role("button", name="Table").count()
    page.goto(f"{board}/dashboard?dashboard=Overview")
    page.locator(CHART).first.wait_for(state="attached", timeout=30_000)
    page.wait_for_timeout(1000)
    # A dashboard's chart has no full screen of ours.
    assert {PNG[engine], "Fullscreen"} <= set(page.evaluate(BUTTONS)) and "Show data" not in page.evaluate(BUTTONS)


def test_a_link_opens_the_dashboard_as_it_was_shown(board, page):
    from playwright.sync_api import expect

    page.goto(f"{board}/dashboard?dashboard=Overview&period=last_month")
    opened(page, "Overview")
    period = page.get_by_role("combobox", name="Period")
    expect(period).to_have_value("One month to today", timeout=10_000)
    period.click()
    page.get_by_role("option", name="Last 7 days").click()
    expect(page).to_have_url(re.compile("period=last_7_days"), timeout=10_000)
    link = page.url
    page.goto("about:blank")
    page.goto(link)
    opened(page, "Overview")
    expect(page.get_by_role("combobox", name="Period")).to_have_value("Last 7 days", timeout=10_000)
    page.get_by_role("button", name="Back to the dashboard's file").click()
    expect(page).to_have_url(f"{board}/dashboard?dashboard=Overview", timeout=10_000)


def test_the_address_names_the_report_it_shows(board, page):
    from playwright.sync_api import expect

    def pick(name):
        page.get_by_role("combobox", name="Report", exact=True).click()
        page.get_by_role("option", name=name, exact=True).click()
        opened(page, name)

    page.goto(board)
    expect(page).to_have_url(re.compile(r"[?&]report=\w"), timeout=30_000)
    first = page.get_by_role("combobox", name="Report", exact=True).input_value()
    opened(page, first)
    pick("Sales")
    expect(page).to_have_url(re.compile("[?&]report=Sales"), timeout=10_000)
    pick(first)
    expect(page).to_have_url(re.compile("[?&]report=" + first.replace(" ", r"(\+|%20)")), timeout=10_000)
    page.reload()
    opened(page, first)
    page.goto(f"{board}/?report=Gone")
    page.get_by_text("The report the address names is not here").wait_for(timeout=30_000)
    opened(page, first)
    expect(page).not_to_have_url(re.compile("Gone"), timeout=10_000)


def test_the_filters_opened_with_the_keyboard_take_the_focus(board, page):
    page.goto(f"{board}/?report=Sales")
    opened(page, "Sales")
    page.locator(CHART).first.wait_for(state="attached", timeout=30_000)
    button = page.locator("[data-testid=stPopoverButton]").filter(has_text="Filters").first
    inside = "() => !!document.activeElement.closest('[data-testid=stPopoverBody]')"
    button.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    page.wait_for_function(inside, timeout=10_000)
    page.keyboard.press("Escape")
    page.wait_for_function("() => document.activeElement.dataset.testid === 'stPopoverButton'", timeout=10_000)
    page.reload()
    page.locator(CHART).first.wait_for(state="attached", timeout=30_000)
    button.click()  # a mouse's leaves the focus where it is
    page.locator("[data-testid=stPopoverBody]").wait_for(timeout=10_000)
    page.wait_for_timeout(500)
    assert not page.evaluate(inside)


@pytest.fixture
def long(folder):
    """Two dashboards of ten charts, which take more than one screen; removed after: the board opens on the first of its list."""
    files = []
    for name in ("First long", "Second long"):
        cells = [{"report": "sales", "title": f"{name} {i}", "view": {"chart": "column", "row": "region", "measures": ["sum_amount"]}} for i in range(10)]
        files.append(folder / "dashboards" / f"{name}.json")
        files[-1].write_text(json.dumps({"yamlboard_dashboard": 1, "name": name, "grid": {"columns": 2, "height": 300}, "cells": cells}), encoding="utf-8")
    yield
    for file in files:
        file.unlink()


def test_every_chart_comes_in_its_place_whatever_the_window(long, board, page):
    """The charts on screen are drawn first: none is lost below, nor out of order, also for a reader who leaves while they come."""
    titles = """() => [...document.querySelectorAll('[data-testid=stColumn]')].filter(c => c.querySelector('.marks, .main-svg'))
      .map(c => c.querySelector('strong').textContent)"""

    def shows(name):
        wanted = [f"{name} {i}" for i in range(10)]
        page.wait_for_function(f"wanted => JSON.stringify(({titles})()) === JSON.stringify(wanted)", arg=wanted, timeout=30_000)
        assert not page.get_by_test_id("stException").count()

    def choose(name):
        page.get_by_test_id("stSidebar").get_by_role("combobox").first.click()
        page.get_by_role("option", name=name, exact=True).click()

    page.goto(f"{board}/dashboard?dashboard=First+long")
    shows("First long")
    page.evaluate("() => { window.same = true }")
    for height in (1600, 500):  # the page is told, and does not run again for it
        page.set_viewport_size({"width": 1400, "height": height})
        page.wait_for_timeout(900)
        shows("First long")
        choose("Second long")
        page.wait_for_timeout(60)  # while the charts come
        choose("First long")
        shows("First long")
        choose("Second long")
        shows("Second long")
        choose("First long")
    assert page.evaluate("() => window.same")


def test_the_button_of_the_last_chart_opens_its_report(long, board, page):
    page.goto(f"{board}/dashboard?dashboard=First+long")
    page.wait_for_function("() => document.querySelectorAll('[data-testid=stColumn] :is(.marks, .main-svg)').length >= 10", timeout=30_000)
    last = page.get_by_test_id("stColumn").filter(has_text="First long 9").last
    last.scroll_into_view_if_needed()
    last.hover()
    last.locator("[class*='-open'] button").filter(visible=True).click()
    page.wait_for_url(re.compile("report=sales"), timeout=10_000)
    page.get_by_test_id("stVegaLiteChart").or_(page.get_by_test_id("stPlotlyChart")).first.wait_for(timeout=30_000)
    page.get_by_role("link", name="Dashboards").click()
    page.wait_for_function("() => document.querySelectorAll('[data-testid=stColumn] :is(.marks, .main-svg)').length >= 10", timeout=30_000)


def test_the_size_of_the_window_reaches_the_session(board, page):
    """The next dashboard is cut by it. The component is told what its session knows, in the messages the page receives."""
    known = []
    page.on("websocket", lambda ws: ws.on("framereceived", lambda data: known.extend(
        re.findall(rb'"known":\s*(\d+),\s*"narrow":\s*(\w+)', data if isinstance(data, bytes) else data.encode()))))

    def wait_for(size):
        for _ in range(100):
            if known and known[-1] == size:
                return
            page.wait_for_timeout(100)
        pytest.fail(f"{size} in {known}")

    page.goto(f"{board}/dashboard?dashboard=Overview")
    wait_for((b"900", b"false"))
    page.set_viewport_size({"width": 1400, "height": 1600})
    wait_for((b"1600", b"false"))
    page.set_viewport_size({"width": 400, "height": 1600})
    wait_for((b"1600", b"true"))
