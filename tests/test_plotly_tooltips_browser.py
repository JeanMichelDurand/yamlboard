"""The tooltips of Plotly's charts in a browser: what ``customdata`` holds there, no test in Python can see."""

import os

import pandas as pd
import pytest

from yamlboard import query as q
from yamlboard.schema import Aggregation, ChartType, Report

pytestmark = pytest.mark.browser
pytest.importorskip("plotly")

REPORT = Report.model_validate({"id": "r", "title": "R", "sql": "select 1", "fields": [
    {"name": "team", "groupable": True}, {"name": "hours", "type": "number", "measures": ["sum"]}]})
HOURS = q.Measure("hours", Aggregation.SUM)


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        yield b
        b.close()


@pytest.mark.parametrize(("kind", "at", "said"), [
    (ChartType.PIE, (436, 218), ["team: a", "Sum of hours: 30 (75.0%)"]),
    (ChartType.DONUT, (436, 218), ["team: a", "Sum of hours: 30 (75.0%)"]),
    (ChartType.COLUMN, (180, 250), ["team: a", "Sum of hours: 30"])])
def test_a_tooltip_says_the_group_and_its_value(browser, kind, at, said):
    from yamlboard import charts_plotly

    figure = charts_plotly.build(pd.DataFrame({"team": ["a", "b"], HOURS.alias: [30, 10]}), kind, REPORT, "team", HOURS)
    page = browser.new_page(viewport={"width": 700, "height": 500})
    try:
        page.set_content(figure.update_layout(width=600, height=400).to_html(include_plotlyjs=True))
        box = page.locator(".js-plotly-plot").bounding_box()
        page.mouse.move(box["x"] + at[0] - 5, box["y"] + at[1])
        page.mouse.move(box["x"] + at[0], box["y"] + at[1])
        page.locator(".hoverlayer .hovertext").wait_for()
        assert page.locator(".hoverlayer .hovertext .nums tspan").all_text_contents() == said
    finally:
        page.close()
