"""What a reader without a mouse, or who does not see the charts, relies on (docs/concepts/accessibility.md)."""

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from tests.conftest import EXAMPLES
from tests.test_app import APP
from yamlboard import chart_table, charts, theme, ui
from yamlboard import query as q
from yamlboard.schema import Aggregation, ChartType, Grain, load_report

SALES = load_report(EXAMPLES / "sales.yml")
AMOUNT = q.Measure("amount", Aggregation.SUM)
KINDS = {k.name.lower(): k.value for k in ChartType}
ICON = re.compile(r":material/\w+:(?: \d+)?")  # an icon alone, or with a count


# --- the numbers of a chart ---------------------------------------------------------------------------------------


def test_a_table_reads_as_its_chart():
    df = pd.DataFrame({"order_date": pd.to_datetime(["2026-03-01", "2026-04-01"], utc=True), "region": ["North", None],
                       AMOUNT.alias: [12.5, 3.0]})
    out = chart_table.numbers(df, SALES, [q.Group("order_date", Grain.MONTH), q.Group("region")], [AMOUNT])
    assert out.values.tolist() == [["2026-03", "North", 12.5], ["2026-04", "(empty)", 3.0]]
    assert list(out.columns) == ["Order date", "Region", "Sum of Amount"]


def test_a_table_has_the_share_line():
    df = pd.DataFrame({"region": ["North"], AMOUNT.alias: [1.0], charts.LINE: [33.333], charts.LINE_NAME: ["Web"]})
    out = chart_table.numbers(df, SALES, [q.Group("region")], [AMOUNT])
    assert out["Web (%)"].tolist() == [33.3]


def test_a_table_writes_the_data_as_text():
    text = chart_table.html(pd.DataFrame([["<script>x</script>", 1]], columns=["<b>a</b>", "n"]), 'by "<i>"')
    assert "<script>" not in text and "<b>" not in text and "<i>" not in text and "&lt;script&gt;" in text
    assert text.count('scope="col"') == 2 and 'aria-label="by &quot;&lt;i&gt;&quot;"' in text


@pytest.mark.parametrize(("value", "text"), [
    (0.0000001, "1e-07"), (0.1 + 0.2, "0.3"), (1234567890123.5, "1234567890123.5"), (12345.678, "12345.678"), (3.0, "3"),
    (-0.000123456789012345, "-0.000123456789012345"), (1e21, "1e+21"), (float("inf"), "inf"), (float("nan"), "(empty)"),
    (Decimal("0.0000001"), "1E-7"), (12345678901234567890, "12345678901234567890"), (True, "True"), (None, "(empty)"),
])
def test_a_table_writes_a_number_as_precisely_as_the_chart(value, text):
    assert f">{text}</td>" in chart_table.html(pd.DataFrame({"n": pd.Series([value], dtype=object)}), "t")


COUNT = q.Measure()
SPLIT = pd.DataFrame({"region": ["N", "N", "S", None], "channel": ["a", "b", "a", "a"], AMOUNT.alias: [1.0, 3.0, 5.0, 2.0],
                      COUNT.alias: [1, 1, 3, 2]})
BY = [q.Group("region"), q.Group("channel")]


@pytest.mark.parametrize(("kind", "groups", "shares"), [
    ("column_percent", BY, [25.0, 75.0, 100.0, 100.0]), ("bar_percent", BY, [25.0, 75.0, 100.0, 100.0]),
    ("column_stacked", BY, [25.0, 75.0, 100.0, 100.0]), ("area", BY, [25.0, 75.0, 100.0, 100.0]),
    ("pie", BY[:1], [9.1, 27.3, 45.5, 18.2]), ("column", BY, None), ("line", BY, None), ("column_stacked", BY[:1], None),
])
def test_a_table_has_the_shares_its_chart_shows(kind, groups, shares):
    out = chart_table.numbers(SPLIT, SALES, groups, [AMOUNT], ChartType(KINDS[kind]))
    assert (out["Sum of Amount (%)"].tolist() if shares else "Sum of Amount (%)" in out) == (shares or False)
    assert out["Sum of Amount"].tolist() == [1.0, 3.0, 5.0, 2.0]  # and the amounts


def test_the_shares_of_several_measures_are_of_their_columns():
    out = chart_table.numbers(SPLIT[:3], SALES, BY[:1], [AMOUNT, COUNT], ChartType.COLUMN_PERCENT)
    assert out["Sum of Amount (%)"].tolist() == [50.0, 75.0, 62.5] and out["Row count (%)"].tolist() == [50.0, 25.0, 37.5]


def test_two_columns_of_the_same_title_are_both_written():
    text = chart_table.html(pd.DataFrame([["a", "b"]], columns=["Name", "Name"]), "t")
    assert ">a<" in text and ">b<" in text


def test_a_long_table_stops():
    assert chart_table.html(pd.DataFrame({"a": range(chart_table.ROWS + 5)}), "t").count("<tr>") == chart_table.ROWS + 1


# --- the pages ------------------------------------------------------------------------------------------------------


@pytest.fixture
def app(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(EXAMPLES))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["report"] = "sales"
    at.session_state["advanced"] = True
    return at


def test_an_icon_has_a_name():
    assert ui.icon("sort", "Sort", 2) == ":material/sort: 2 *Sort*" and ui.icon("sort", "Sort") == ":material/sort: *Sort*"


def test_no_button_of_the_source_shows_an_icon_without_a_name():
    found = []
    for path in Path(ui.__file__).parent.rglob("*.py"):
        for m in re.finditer(r'(?:popover|button)\(\s*f?"(:material/[^"]*)"', path.read_text(encoding="utf-8")):
            if ICON.fullmatch(m[1]):
                found.append(f"{path.name}: {m[0]}")
    assert found == []


def test_no_button_of_the_pages_shows_an_icon_without_a_name(app):
    for page in ("board_pages/report.py", "board_pages/dashboard.py"):
        app.switch_page(page).run()
        assert not app.exception and not app.error
        labels = [b.label for b in app.button] + [p.proto.popover.label for p in app.get("popover")]
        assert labels and [x for x in labels if ICON.fullmatch(x)] == []


def test_a_vega_chart_says_what_it_shows(app):
    import json

    app.run()
    spec = json.loads((app.get("arrow_vega_lite_chart") or app.get("vega_lite_chart"))[0].proto.spec)
    assert spec["description"] == "Line chart: Sum of Amount by Order date (week), split by Region"
    assert spec["config"]["axis"]["labelColor"] == theme.SOFT["light"]
    assert theme.contrast(theme.SOFT["light"], "#ffffff") >= 4.5


# --- in a browser ---------------------------------------------------------------------------------------------------


@pytest.fixture
def page(tmp_path):
    from playwright.sync_api import sync_playwright

    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    app = subprocess.Popen(
        [sys.executable, "-m", "yamlboard", "run", str(EXAMPLES), "--log-dir", str(tmp_path / "logs"), f"--server.port={port}",
         "--server.address=127.0.0.1", "--server.headless=true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for _ in range(300):
            try:
                direct.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        with sync_playwright() as p:
            browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
            opened = browser.new_page()
            opened.set_default_timeout(15_000)
            opened.goto(f"http://127.0.0.1:{port}/?report=Sales")
            yield opened
            browser.close()
    finally:
        app.terminate()
        app.wait(timeout=20)


@pytest.mark.browser
def test_the_keyboard_opens_the_table_and_sorts_and_filters_the_detail(page):
    from playwright.sync_api import expect

    table = page.get_by_role("button", name="Table")
    table.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("columnheader", name="Sum of Amount")).to_be_visible()
    expect(page).to_have_title("Sales · yamlboard")
    page.keyboard.press("Escape")

    page.get_by_role("button", name="Detail", exact=True).or_(page.get_by_role("radio", name="Detail")).first.click()
    region = page.locator("th", has=page.locator("button.name", has_text="Region"))
    region.locator("button.name").focus()
    page.keyboard.press("Enter")
    expect(region).to_have_attribute("aria-sort", "ascending")
    expect(region.locator("button.name")).to_be_focused()  # drawn again, and still there
    page.keyboard.press("Enter")
    expect(region).to_have_attribute("aria-sort", "descending")

    region.locator("button.search").focus()
    page.keyboard.press("Enter")
    page.keyboard.press("Escape")
    expect(region.locator("button.search")).to_be_focused()
    page.keyboard.press("Enter")
    page.keyboard.type("North")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Region contains North").first).to_be_visible()
