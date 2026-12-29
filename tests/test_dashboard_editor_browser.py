"""The dashboard editor in a browser: runs with YAMLBOARD_TEST_BROWSER set to chromium (firefox, webkit), as CI does."""

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
APP = Path(__file__).parent / "fixtures" / "editor_app.py"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    out = (tmp_path_factory.mktemp("editor") / "app.log").open("w+")
    app = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(APP), "--server.port", str(port), "--server.address",
         "127.0.0.1", "--server.headless", "true", "--browser.gatherUsageStats", "false", "--server.fileWatcherType",
         "none"], stdout=out, stderr=subprocess.STDOUT)
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for _ in range(300):
            try:
                direct.open(f"{url}/_stcore/health", timeout=1).close()
                break
            except OSError:
                assert app.poll() is None, Path(out.name).read_text()
                time.sleep(0.1)
        yield url
    finally:
        app.terminate()
        app.wait(10)
        out.close()


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        yield b
        b.close()


class Editor:
    def __init__(self, page):
        self.page = page
        self.cards = page.locator(".card")
        self.live = page.locator(".live")

    def told(self) -> dict:
        """The layout as Python has it."""
        return json.loads(self.page.get_by_test_id("stText").inner_text())

    def python(self, check, what=""):
        """Wait until Python's layout passes ``check``."""
        until = time.monotonic() + 15
        while time.monotonic() < until:
            if check(told := self.told()):
                return told
            self.page.wait_for_timeout(30)
        raise AssertionError(f"{what} {self.told()}")

    def titles(self, *wanted):
        """The titles in Python and in the browser, once they are the ``wanted`` ones."""
        self.python(lambda t: [c["title"] for c in t["cards"]] == list(wanted), wanted)
        assert self.cards.locator(".title").all_inner_texts() == list(wanted)

    def card(self, title):
        return self.cards.filter(has=self.page.get_by_text(title, exact=True))

    def item(self, title):
        return self.page.locator(".item").filter(has=self.page.get_by_text(title, exact=True))

    def box(self, target):
        """Where ``target`` is; a rerun may replace it while it is asked."""
        until = time.monotonic() + 15
        while not (box := target.bounding_box()) and time.monotonic() < until:
            self.page.wait_for_timeout(10)
        return box

    def centre(self, target):
        b = self.box(target)
        return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def grab(self, target, x, y):
        """Press ``target`` and move to ``x``, ``y`` without letting go."""
        mouse = self.page.mouse
        mouse.move(*self.centre(target))
        mouse.down()
        mouse.move(x, y, steps=6)

    def drag(self, target, x, y):
        self.grab(target, x, y)
        self.page.mouse.up()

    def left_of(self, card):
        b = self.box(card)
        return b["x"] + 8, b["y"] + 12

    def focused(self):
        return self.page.evaluate("""() => {
          let a = document.activeElement
          while (a?.shadowRoot?.activeElement) a = a.shadowRoot.activeElement
          return a?.closest(".card")?.querySelector(".title").textContent ?? a?.getAttribute("aria-label")
        }""")


@pytest.fixture
def editor(app, browser):
    """Opens the page with a query; a script error or an alert fails the test."""
    wrong, contexts = [], []

    def start(query="", answers_after=0, **context):
        contexts.append(browser.new_context(viewport=context.pop("viewport", {"width": 1200, "height": 900}), **context))
        page = contexts[-1].new_page()
        if answers_after:  # a slow network: what the server says arrives so many milliseconds later
            def slow(ws):
                server = ws.connect_to_server()
                server.on_message(lambda m: (page.wait_for_timeout(answers_after), ws.send(m)))
            page.route_web_socket(re.compile("_stcore/stream"), slow)
        page.on("pageerror", lambda e: wrong.append(str(e)))
        page.on("dialog", lambda d: (wrong.append("dialog"), d.dismiss()))
        page.goto(f"{app}/?{query}")
        page.locator(".tools button").first.wait_for()
        page.get_by_test_id("stText").wait_for()
        return Editor(page)

    yield start
    for c in contexts:
        c.close()
    assert wrong == []


def test_a_report_is_dropped_where_the_line_shows(editor):
    e = editor()
    e.grab(e.item("Sales"), *e.left_of(e.card("Stock")))
    assert e.page.locator(".marker").is_visible() and e.page.locator(".ghost").inner_text() == "Sales"
    e.page.mouse.up()
    e.titles("Orders", "Sales", "Stock", "Margin")
    assert e.told()["cards"][1]["source"] == "report:sales" and e.told()["changes"] == 1
    assert e.page.locator(".ghost").count() == 0 and not e.page.locator(".marker").is_visible()
    assert e.item("Sales").count() == 1  # a report can be added again


def test_dropped_right_of_a_row_s_last_chart_it_follows_it(editor):
    e = editor()  # three columns: Orders, Stock and an empty place, then Margin, two wide
    b = e.card("Stock").bounding_box()
    e.drag(e.item("Sales"), b["x"] + b["width"] + 60, b["y"] + 20)
    e.titles("Orders", "Stock", "Sales", "Margin")


def test_the_first_chart_of_an_empty_dashboard(editor):
    e = editor("empty=1")
    assert "Drag a report here" in e.page.locator(".none").inner_text()
    e.drag(e.item("Late orders"), *e.centre(e.page.locator(".area")))
    e.titles("Late orders")
    assert e.page.locator(".none").inner_text() == ""


def test_charts_are_reordered(editor):
    e = editor()
    e.drag(e.card("Margin"), *e.left_of(e.card("Orders")))
    e.titles("Margin", "Orders", "Stock")
    b = e.card("Stock").bounding_box()
    e.drag(e.card("Margin").locator(".title"), b["x"] + b["width"] - 5, b["y"] + 20)
    e.titles("Orders", "Stock", "Margin")


def test_the_corner_resizes(editor):
    e = editor()
    x, y = e.centre(e.card("Orders").locator(".corner"))
    one = e.card("Orders").bounding_box()["width"]
    e.drag(e.card("Orders").locator(".corner"), x + one, y + 30)  # one column, and 30 pixels: 100 of the chart's
    told = e.python(lambda t: t["changes"] == 1)
    assert (told["cards"][0]["width"], told["cards"][0]["height"]) == (2, 400)
    e.drag(e.card("Orders").locator(".corner"), 5, 5)  # no less than one column, and the lowest chart
    told = e.python(lambda t: t["changes"] == 2)
    assert (told["cards"][0]["width"], told["cards"][0]["height"]) == (1, 150)


def test_a_click_or_a_drop_elsewhere_changes_nothing(editor):
    e = editor()
    e.card("Stock").click()
    e.python(lambda t: t["selected"] == "c1", "the page shows its settings")
    assert e.focused() == "Stock" and "Stock" in e.page.locator(".tools .name").inner_text()
    e.drag(e.card("Stock"), 600, 880)
    e.grab(e.card("Stock"), *e.left_of(e.card("Orders")))
    e.page.keyboard.press("Escape")
    assert e.page.locator(".ghost").count() == 0 and e.live.inner_text() == "Cancelled"
    e.page.mouse.up()
    e.drag(e.card("Stock"), *e.left_of(e.card("Stock")))  # where it was
    e.page.wait_for_timeout(300)
    assert e.told()["changes"] == 0 and e.cards.locator(".title").all_inner_texts() == ["Orders", "Stock", "Margin"]


def test_everything_from_the_keyboard(editor):
    e = editor()
    key = e.page.keyboard.press
    e.item("Late orders").get_by_role("button").focus()
    key("Enter")
    e.titles("Orders", "Stock", "Margin", "Late orders")
    assert e.item("Late orders").count() == 0 and e.focused() == "Late orders"  # placed: its entry leaves the list
    assert e.live.inner_text() == "Late orders added, chart 4 of 4"
    key("ArrowLeft")
    e.titles("Orders", "Stock", "Late orders", "Margin")
    key("ArrowLeft")
    key("ArrowLeft")
    e.titles("Late orders", "Orders", "Stock", "Margin")
    key("ArrowLeft")  # the first already
    key("Shift+ArrowRight")
    key("Shift+ArrowDown")
    told = e.python(lambda t: t["cards"][0]["height"] == 350)
    assert told["cards"][0]["width"] == 2 and e.focused() == "Late orders"
    key("Shift+ArrowUp")
    e.python(lambda t: t["cards"][0]["height"] == 300)
    key("Shift+ArrowLeft")
    e.python(lambda t: t["cards"][0]["width"] == 1)
    key("ArrowDown")  # below Late orders, Margin
    e.titles("Orders", "Stock", "Margin", "Late orders")
    key("Delete")
    e.titles("Orders", "Stock", "Margin")
    assert e.item("Late orders").count() == 1 and e.focused() == "Margin"
    for _ in range(3):
        key("Backspace")
    e.titles()
    assert e.focused() == "Add Sales"


def test_everything_from_buttons(editor):
    e = editor()
    tool = e.page.locator(".tools").get_by_role("button", name="Move later", exact=True)
    assert tool.is_disabled()  # nothing selected
    e.card("Orders").click()
    tool.click()
    e.titles("Stock", "Orders", "Margin")
    for name in ("Wider", "Wider", "Taller"):
        e.page.locator(".tools").get_by_role("button", name=name, exact=True).click()
    e.python(lambda t: (t["cards"][1]["width"], t["cards"][1]["height"]) == (3, 350))  # one rerun can take several
    assert e.page.locator(".tools").get_by_role("button", name="Wider", exact=True).is_disabled()
    e.page.locator(".tools").get_by_role("button", name="Remove", exact=True).click()
    e.titles("Stock", "Margin")


def test_quick_edits_on_a_slow_page_are_not_undone(editor):
    e = editor("slow=1")
    e.card("Margin").focus()
    seen = []
    for key in ("ArrowLeft", "ArrowLeft", "Shift+ArrowRight", "ArrowRight", "ArrowRight", "ArrowLeft"):
        e.page.keyboard.press(key)
        seen.append(e.cards.locator(".title").all_inner_texts())
        e.page.wait_for_timeout(250)
        assert e.cards.locator(".title").all_inner_texts() == seen[-1]
    for _ in range(12):  # while the answers to the earlier copies come in
        e.page.wait_for_timeout(250)
        assert e.cards.locator(".title").all_inner_texts() == ["Orders", "Margin", "Stock"]
    e.titles("Orders", "Margin", "Stock")
    assert e.told()["cards"][1]["width"] == 3


def test_an_answer_to_an_older_copy_is_ignored(editor):
    e = editor(answers_after=500)
    e.card("Margin").focus()
    e.page.keyboard.press("ArrowLeft")
    e.page.wait_for_timeout(300)
    e.page.keyboard.press("ArrowLeft")  # the answer to the first is on its way
    for _ in range(30):
        assert e.cards.locator(".title").all_inner_texts() == ["Margin", "Orders", "Stock"]
        e.page.wait_for_timeout(50)
    e.titles("Margin", "Orders", "Stock")


def test_a_rerun_during_a_drag_does_not_lose_it(editor):
    e = editor("tick=1")
    e.grab(e.card("Margin"), *e.left_of(e.card("Orders")))
    runs = e.told()["runs"]
    e.python(lambda t: t["runs"] >= runs + 5, "reruns")
    assert e.page.locator(".ghost").is_visible() and e.page.locator(".card.moving").count() == 1
    e.page.mouse.up()
    e.titles("Margin", "Orders", "Stock")
    e.card("Orders").focus()
    runs = e.told()["runs"]
    e.python(lambda t: t["runs"] >= runs + 3, "reruns")
    assert e.focused() == "Orders"


def test_a_rerun_during_a_click_does_not_lose_it(editor):
    e = editor()
    add = e.item("Sales").get_by_role("button")
    held = add.element_handle()
    e.card("Stock").click()  # its answer comes back while the button is held
    e.page.mouse.move(*e.centre(add))
    e.page.mouse.down()
    e.python(lambda t: t["selected"] == "c1", "the page heard of the click before")
    e.page.wait_for_timeout(500)
    assert held.evaluate("b => b.isConnected")
    e.page.mouse.up()
    e.titles("Orders", "Stock", "Margin", "Sales")


def test_the_page_can_replace_the_layout(editor):
    e = editor()
    e.card("Orders").focus()
    e.page.keyboard.press("Delete")
    e.titles("Stock", "Margin")
    e.page.get_by_role("button", name="Reset").click()
    e.titles("Orders", "Stock", "Margin")
    e.card("Orders").focus()
    e.page.keyboard.press("ArrowRight")  # and the reader goes on from there
    e.titles("Stock", "Orders", "Margin")


def test_a_finger_drags_from_the_grip_and_scrolls_elsewhere(editor, browser):
    if browser.browser_type.name != "chromium":
        pytest.skip("touches are sent through Chromium's own protocol")
    e = editor("many=1", has_touch=True, viewport={"width": 390, "height": 800})
    touch = e.page.context.new_cdp_session(e.page)

    def swipe(start, end):
        for i in range(9):
            x, y = (a + (b - a) * i / 8 for a, b in zip(start, end, strict=True))
            touch.send("Input.dispatchTouchEvent", {"type": "touchMove" if i else "touchStart",
                                                    "touchPoints": [{"x": x, "y": y}]})
            e.page.wait_for_timeout(20)
        e.page.wait_for_timeout(200)  # at rest, not a flick: Chromium takes a tap on a list still gliding as "stop"
        touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

    x, y = e.centre(e.item("Report 1").locator(".title"))
    swipe((x, y), (x, y - 100))
    until = time.monotonic() + 15  # the browser scrolls after the touch, not during it
    while e.page.locator(".reports").evaluate("ul => ul.scrollTop") <= 20:
        assert time.monotonic() < until, "the list did not scroll"
        e.page.wait_for_timeout(30)
    assert e.told()["changes"] == 0
    e.card("Margin").scroll_into_view_if_needed()
    swipe(e.centre(e.card("Margin").locator(".grip")), e.left_of(e.card("Orders")))
    e.titles("Margin", "Orders", "Stock")
    e.item("Sales").get_by_role("button").tap()
    e.titles("Margin", "Orders", "Stock", "Sales")


def test_dragging_to_the_window_s_edge_scrolls_the_page(editor):
    e = editor(viewport={"width": 1200, "height": 330})
    e.card("Orders").scroll_into_view_if_needed()
    top = e.card("Margin").bounding_box()["y"]
    e.grab(e.card("Orders"), 700, 326)
    e.page.wait_for_timeout(600)
    assert e.card("Margin").bounding_box()["y"] < top
    e.page.keyboard.press("Escape")
    e.page.mouse.up()


def test_a_small_card_shows_its_chart_and_its_size(editor):
    e = editor("small=1")  # six a row
    for size in e.cards.locator(".size").all():
        text, card = size.bounding_box(), size.locator("..").bounding_box()
        assert text["y"] + text["height"] <= card["y"] + card["height"]
        assert size.evaluate("el => el.scrollWidth <= el.clientWidth"), size.inner_text()
    assert e.card("Orders").locator(".note").inner_text() == "orders-emea"


def test_a_full_dashboard_says_so(editor):
    e = editor("full=1")
    assert "200 charts at most" in e.page.locator(".full").inner_text()
    e.item("Sales").get_by_role("button").click()
    e.page.wait_for_timeout(300)
    assert e.cards.count() == 201 and e.told()["changes"] == 0


def test_the_list_of_reports_is_searched(editor):
    assert not editor().page.locator(".find").is_visible()  # two reports
    e = editor("many=1")
    e.page.locator(".find").fill("report 1")
    assert e.page.locator(".reports .title").all_inner_texts() == ["Report 1", "Report 10", "Report 11"]


def test_a_title_is_text(editor):
    e = editor()
    title = "<img src=x onerror=alert(1)>"
    e.drag(e.item(title), *e.left_of(e.card("Orders")))
    e.titles(title, "Orders", "Stock", "Margin")
    assert e.page.locator(".editor img").count() == 0


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_it_takes_the_page_s_colours(editor, scheme):
    e = editor(color_scheme=scheme)
    e.card("Orders").click()
    folder = os.environ.get("YAMLBOARD_TEST_SCREENSHOTS")
    if folder:
        e.page.screenshot(path=f"{folder}/editor-cards-{scheme}.png")
        editor("empty=1", color_scheme=scheme).page.screenshot(path=f"{folder}/editor-empty-{scheme}.png")
    ink, paper = e.card("Orders").evaluate("el => [getComputedStyle(el).color, getComputedStyle(el).backgroundColor]")
    light = [sum(map(int, re.findall(r"\d+", c)[:3])) for c in (ink, paper)]
    assert (light[0] < light[1]) == (scheme == "light")
