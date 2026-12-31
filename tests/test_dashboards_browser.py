"""What only a browser shows of the board's two pages: the address of a dashboard, and the buttons that Streamlit puts on a chart."""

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
