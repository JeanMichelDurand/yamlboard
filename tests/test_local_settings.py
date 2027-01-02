"""Settings kept in the browser: what a session takes back from them."""

import json
from types import SimpleNamespace

import pandas as pd
import pytest

from yamlboard import first_screen, local_settings, settings, sort_table, unsaved


def test_restored_keys_skip_the_page_address_and_a_bad_item(ws):
    doc = {"yamlboard_settings": settings.VERSION, "report": "sales",
           "reports": {"sales": {"chart": "bar", "page_size": 10}, "gone": {"chart": "pie"}}}
    keys, rids = local_settings.restored_keys(json.dumps(doc), ws.reports, set())
    assert keys["report"] == "sales" and keys["sales:page_size"] == 10 and rids == ["sales"]
    keys, rids = local_settings.restored_keys(json.dumps(doc), ws.reports, {"report", "sales:chart"})
    assert keys == {} and rids == []                                # a link's view is the whole view: nothing mixed in
    keys, rids = local_settings.restored_keys(json.dumps(doc), ws.reports, {"report"})
    assert "report" not in keys and keys["sales:page_size"] == 10   # the link names the report only: its choices stay
    assert local_settings.restored_keys("{not json", ws.reports, set()) == ({}, [])
    assert local_settings.restored_keys('{"yamlboard_settings": 99}', ws.reports, set()) == ({}, [])


@pytest.mark.parametrize("draw", [
    lambda: local_settings.read({}, "folder"),
    lambda: unsaved._tab(None, lambda key: pytest.fail("nothing was said")), lambda: first_screen.follow.__wrapped__(),
    lambda: sort_table.sort_table(pd.DataFrame({"a": [1]}), {}, [], key="table", on_sort=lambda order: pytest.fail("no click"))],
    ids=["settings", "unsaved", "window", "table"])
def test_what_a_browser_says_after_its_reader_changed_page(draw, monkeypatch):
    """The session had forgotten the component: a ``KeyError`` in place of the page."""
    import streamlit as st

    state, called = {}, []
    monkeypatch.setattr(st, "session_state", state)
    monkeypatch.setattr(st, "context", SimpleNamespace(headers={"Host": "board"}))
    monkeypatch.setattr(st.components.v2, "component", lambda *a, **k: lambda **given: called.extend(
        v for name, v in given.items() if name.startswith("on_")))
    for name in ("caption", "button", "stop"):
        monkeypatch.setattr(st, name, lambda *a, **k: None)
    draw()
    assert called
    for callback in called:
        callback()
    assert not state
