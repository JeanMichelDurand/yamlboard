"""The dashboard editor's rules in Python: what the browser sends is read against what the page gave. What moves the
cards is JavaScript: tests/test_dashboard_editor_browser.py."""

import re
from dataclasses import replace
from pathlib import Path

import pytest

from yamlboard import dashboard_editor
from yamlboard.dashboard_editor import Card, Layout, read
from yamlboard.dashboards import HEIGHTS
from yamlboard.schema import ChartType

A, B = Card("c0", "Orders", "line"), Card("c1", "Stock", "bar", width=2, height=400)
REPORTS = [Card("report:sales", "Sales", "column")]
WORKLIST = [Card("item:1", "Late orders", "bar", width=2)]
LAYOUT = Layout(3, (A, B))


def sent(*cards):
    return read(list(cards), LAYOUT, REPORTS, WORKLIST).cards


def raw(key, source="", width=1, height=None, **more):
    return {"key": key, "source": source, "width": width, "height": height, **more}


def test_the_order_and_the_sizes_are_the_browser_s():
    assert sent(raw("c1", width=3, height=250), raw("c0")) == (replace(B, width=3, height=250), A)
    assert read([], LAYOUT, REPORTS, WORKLIST) == Layout(3)


def test_a_title_a_kind_or_a_source_never_comes_from_the_browser():
    assert sent(raw("c0", source="item:1", title="Else", kind="pie")) == (A,)
    assert sent(raw("new-1", source="report:sales", title="Else", width=2)) == (
        Card("new-1", "Sales", "column", 2, None, "report:sales"),)


@pytest.mark.parametrize("card", [
    raw("c9"), raw("new-1"), raw("new-1", source="report:hidden"), raw("new-1", source=3), raw("item:1", "item:1"),
    raw("new-" + "x" * 41, "report:sales"), raw("new-<b>", "report:sales"), raw(None), raw(["c0"]), {}, "c0", None])
def test_what_names_no_card_is_dropped(card):
    assert sent(card, raw("c0")) == (A,)


@pytest.mark.parametrize("cards", [None, "c0", 3, {"key": "c0"}])
def test_what_is_no_list_of_cards_is_an_empty_grid(cards):
    assert read(cards, LAYOUT, REPORTS, WORKLIST).cards == ()


@pytest.mark.parametrize("width, height, kept", [
    (0, 1, (1, HEIGHTS[0])), (99, 10**9, (3, HEIGHTS[1])), (True, True, (1, None)), ("2", "300", (1, None)),
    (2.5, 300.5, (1, None)), (None, None, (1, None)), (2, 320, (2, 320))])
def test_sizes_stay_within_the_grid(width, height, kept):
    [card] = sent(raw("c0", width=width, height=height))
    assert (card.width, card.height) == kept


def test_a_report_is_added_several_times_a_worklist_entry_once():
    twice = sent(raw("new-1", "report:sales"), raw("new-2", "report:sales"), raw("new-3", "item:1"),
                 raw("new-4", "item:1"), raw("c0"), raw("c0"))
    assert [c.key for c in twice] == ["new-1", "new-2", "new-3", "c0"]
    layout = replace(LAYOUT, cards=twice)  # given back, they keep their source
    again = read([raw("new-3"), raw("new-9", "item:1"), raw("new-1")], layout, REPORTS, WORKLIST).cards
    assert [(c.key, c.source) for c in again] == [("new-3", "item:1"), ("new-1", "report:sales")]


def test_the_selected_card_is_one_of_the_grid():
    for key, kept in (("c1", "c1"), ("c0", None), ("report:sales", None), (["c1"], None), (None, None)):
        assert read([raw("c1")], LAYOUT, REPORTS, WORKLIST, key).selected == kept


def test_a_grid_has_an_end(monkeypatch):
    monkeypatch.setattr(dashboard_editor, "MAX_CARDS", 2)
    assert len(sent(*(raw(f"new-{i}", "report:sales") for i in range(5)))) == 2
    assert [c.key for c in sent(raw("new-1", "report:sales"), raw("c1"), raw("new-2", "report:sales"))] == ["new-1", "c1"]


def test_a_long_dashboard_keeps_every_chart():
    cards = tuple(Card(f"c{i}", "Any") for i in range(dashboard_editor.MAX_CARDS + 5))
    asked = [raw("new-1", "report:sales"), *(raw(c.key) for c in cards)]
    assert read(asked, Layout(2, cards), REPORTS).cards == cards


def test_text_is_never_set_as_html():
    """Titles come from colleagues: one place sets HTML, from the constants above it."""
    js = dashboard_editor.JS
    assert re.findall(r"\w+\.(?:inner|outer)HTML = .*", js) == [
        """span.innerHTML = '<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor">' + ICONS[name] + "</svg>\""""]
    assert not re.search(r"insertAdjacentHTML|document\.write|eval\(|new Function|createContextualFragment", js)
    assert "http" not in js  # nothing is loaded from elsewhere


def test_every_chart_has_a_name():
    names = dashboard_editor._kinds()
    assert set(names) == {c.value for c in ChartType}
    assert (names["line"], names["bar-stacked"], names["column-percent"]) == ("Line", "Stacked bar",
                                                                             "100% stacked column")


def test_the_page_mounts_it_and_nothing_changes_by_itself():
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(Path(__file__).parent / "fixtures" / "editor_app.py"), default_timeout=30).run()
    assert not app.exception
    [editor] = app.get("bidi_component")
    assert editor.proto.component_name == "yamlboard_dashboard_editor"
    app.run()
    assert '"runs": 2, "changes": 0' in app.text[0].value
