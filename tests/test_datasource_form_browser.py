"""*Datasources* in a real browser, from the keyboard: runs with YAMLBOARD_TEST_BROWSER set, as CI does."""

import duckdb
import pytest
import yaml

from tests.test_unsaved_browser import board, page, playwright  # noqa: F401 — the fixtures

pytestmark = pytest.mark.browser


def test_a_datasource_is_tested_and_added_from_the_keyboard(board, page, tmp_path):  # noqa: F811
    duckdb.connect(str(tmp_path / "w.duckdb")).close()
    page.goto(f"{board}/?report=Sales")
    page.get_by_role("button", name="Datasources").focus()
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog")
    file = dialog.locator("code").first.inner_text()
    database = dialog.get_by_role("combobox", name="Database")
    database.focus()
    page.keyboard.type("DuckDB")
    page.keyboard.press("Enter")
    path = dialog.get_by_role("textbox", name="File *")
    path.fill(str(tmp_path / "missing.duckdb"))
    path.press("Tab")
    test = dialog.get_by_role("button", name="Test the connection")
    test.focus()
    page.keyboard.press("Enter")
    dialog.get_by_text("No connection:").wait_for()
    path.fill(str(tmp_path / "w.duckdb"))
    path.press("Tab")
    test.focus()
    page.keyboard.press("Enter")
    dialog.get_by_text("The database answered.").wait_for()
    name = dialog.get_by_role("textbox", name="Name *", exact=True)
    name.fill("w")
    name.press("Tab")
    dialog.get_by_role("button", name="Save").focus()
    page.keyboard.press("Enter")
    page.get_by_text("Datasource w added").wait_for()
    playwright.expect(dialog).to_have_count(0)
    with open(file, encoding="utf-8") as f:
        assert yaml.safe_load(f)["w"] == f"duckdb:///{tmp_path}/w.duckdb?access_mode=read_only"
