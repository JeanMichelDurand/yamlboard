"""The editors in a real browser, over a reload and from the keyboard: runs with YAMLBOARD_TEST_BROWSER set, as CI does. What
tests/test_unsaved.py cannot do: the tab's session storage and the script that reads it."""

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from tests.conftest import EXAMPLES

pytestmark = pytest.mark.browser
playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def board(tmp_path_factory):
    folder = tmp_path_factory.mktemp("unsaved")
    shutil.copytree(EXAMPLES, folder / "reports")
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    log = (folder / "run.log").open("w+")
    run = subprocess.Popen(
        [sys.executable, "-m", "yamlboard", "run", str(folder / "reports"), "--edit", "--log-dir", str(folder / "logs")],
        env={**os.environ, "STREAMLIT_SERVER_PORT": str(port), "STREAMLIT_SERVER_HEADLESS": "true"},
        stdout=log, stderr=subprocess.STDOUT)
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for _ in range(300):
            try:
                direct.open(f"http://localhost:{port}/_stcore/health", timeout=1).close()
                break
            except OSError:
                assert run.poll() is None, (folder / "run.log").read_text()
                time.sleep(0.1)
        yield f"http://localhost:{port}"
    finally:
        run.terminate()
        run.wait(10)
        log.close()


@pytest.fixture
def page():
    with playwright.sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        yield browser.new_context(viewport={"width": 1400, "height": 1000}).new_page()
        browser.close()


KEY = "sessionStorage.getItem('yamlboard:unsaved')"


def test_a_chart_s_settings_stay_open_after_a_pick(board, page):
    """Each pick changes how many settings the chart has of its own: said in the menu's name or help, it closed the menu."""
    page.goto(f"{board}/dashboard")
    page.get_by_role("button", name="This chart's settings").first.click()
    menu = page.get_by_test_id("stPopoverBody")
    for n in (1, 2):
        menu.get_by_text(("Hide partial periods", "Trim empty periods")[n - 1]).click()
        playwright.expect(menu.get_by_text(f"Settings of its own: {n}")).to_be_visible(timeout=15000)


def test_a_dashboard_s_changes_come_back(board, page):
    page.goto(f"{board}/dashboard")
    page.get_by_role("button", name="Edit").first.click()
    name = page.get_by_role("textbox", name="Title", exact=True)
    name.fill("Changed")
    name.press("Tab")
    page.get_by_test_id("stPopover").get_by_role("button", name="Close").wait_for()  # the page has it
    page.locator(".card").first.click()
    page.locator(".tools").get_by_role("button", name="Remove").click()
    page.get_by_text("Put back").first.wait_for()
    page.reload()
    page.get_by_text("reloaded are back").wait_for()
    playwright.expect(name).to_have_value("Changed")
    playwright.expect(page.locator(".card")).to_have_count(2)
    page.get_by_test_id("stPopover").get_by_role("button", name="Close").click()
    page.get_by_role("button", name="Yes, discard them").click()
    page.get_by_role("heading", name="Overview").wait_for()
    page.reload()
    page.get_by_role("heading", name="Overview").wait_for()
    page.wait_for_function(f"!{KEY}")  # the tab forgets the key of a draft that is no more
    assert page.locator(".card").count() == 0


def test_a_report_s_changes_come_back_in_this_tab_alone(board, page):
    page.goto(f"{board}/?report=Sales")
    page.get_by_role("button", name="Edit", exact=False).first.click()
    title = page.get_by_role("dialog").get_by_role("textbox", name="Title")
    title.fill("Not saved")
    title.press("Tab")
    page.get_by_text("Unsaved changes").wait_for()
    page.reload()
    page.get_by_text("reloaded are back").wait_for()
    playwright.expect(title).to_have_value("Not saved")
    other = page.context.new_page()
    other.goto(f"{board}/?report=Sales")
    other.get_by_role("heading", name="Sales").wait_for()
    other.wait_for_timeout(1000)
    assert other.evaluate(KEY) is None and other.get_by_role("dialog").count() == 0


def test_the_chart_shown_is_kept_from_the_keyboard(board, page):
    page.goto(f"{board}/?report=Sales&sales:chart=Bar")
    page.get_by_role("button", name="Open on this chart").focus()
    page.keyboard.press("Enter")
    page.get_by_text("It will open on: Bar").wait_for()
    save = page.get_by_test_id("stPopoverBody").get_by_role("button", name="Save")
    save.focus()
    page.keyboard.press("Enter")
    page.get_by_text("Saved in sales.yml").wait_for()
    playwright.expect(page.get_by_text("It will open on")).to_have_count(0)
