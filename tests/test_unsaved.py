"""What an editor has not saved, over a reload of the page (unsaved.py). AppTest runs no JavaScript: ``browser_tab`` stands for
the browser's session storage. The script itself is tried in tests/test_dashboard_editor_browser.py."""

import pytest
import streamlit as st

from tests.store_contract import ANA, BEN, MemoryStore
from tests.test_kept_dashboards import folder, page, shared, told  # noqa: F401 — the fixtures
from yamlboard import board, store, unsaved


@pytest.fixture
def browser_tab(monkeypatch):
    """One tab of a browser: what its session storage holds, sent to a session that does not know it."""
    held = {}

    def fake(key, found):
        if key is None:
            if held and not st.session_state.get("asked"):
                st.session_state["asked"] = True
                found(held["key"])
                st.rerun()
        elif key:
            held["key"] = key
        else:
            held.clear()

    monkeypatch.setattr(unsaved, "_tab", fake)
    unsaved._KEPT.clear()
    yield held
    unsaved._KEPT.clear()


def name_box(at):
    return next((w for w in at.text_input if str(w.key).endswith(":name") and str(w.key).startswith("dash:")), None)


@pytest.fixture
def edited(page, browser_tab):  # noqa: F811
    """Ana changed the name of her dashboard, and has not saved."""
    kept = MemoryStore()
    shared(kept)
    at = page(kept, ANA, show="Team (shared)")
    at.button(key="dashboard:edit").click().run()
    name_box(at).input("Changed").run()
    assert not at.exception and browser_tab["key"]
    return kept


def test_a_dashboard_is_there_after_a_reload(edited, page):  # noqa: F811
    at = page(edited, ANA)
    assert name_box(at).value == "Changed" and any("reloaded are back" in c.value for c in at.caption)
    at.button(key="dashboard:discard").click().run()
    assert name_box(at) is None and not unsaved._KEPT
    assert name_box(page(edited, ANA)) is None


def test_whoever_signs_in_next_in_the_tab_finds_nothing(edited, page, browser_tab):  # noqa: F811
    at = page(edited, BEN)
    assert name_box(at) is None and not any("reloaded" in c.value for c in at.caption) and not browser_tab  # nor does the tab keep the key
    assert not any("Changed" in str(w.value) for w in [*at.text_input, *at.title, *at.markdown])


def test_signing_out_deletes_the_drafts(edited, page, monkeypatch):  # noqa: F811
    monkeypatch.setattr(st, "logout", lambda: None)
    monkeypatch.setattr(board, "person", lambda: ANA)
    board._sign_out()
    assert not unsaved._KEPT
    monkeypatch.undo()


def test_another_tab_finds_nothing(edited, page, browser_tab):  # noqa: F811
    browser_tab.clear()
    assert name_box(page(edited, ANA)) is None


def test_someone_no_other_could_be_told_from_keeps_nothing(monkeypatch):
    monkeypatch.setattr(st, "session_state", {unsaved.KEY: "k", board.PERSON: store.Person("https://idp", "")})
    unsaved.keep(unsaved.REPORT, {"a": 1}, 1)
    assert not unsaved._KEPT


def test_the_limits(monkeypatch):
    state, now = {unsaved.KEY: "k0"}, [100.0]
    monkeypatch.setattr(st, "session_state", state)
    monkeypatch.setattr(unsaved.time, "monotonic", lambda: now[0])
    unsaved.keep(unsaved.REPORT, {"a": 1}, unsaved.MAX_SIZE + 1)
    assert not unsaved._KEPT
    for n in range(unsaved.MAX_DRAFTS + 2):
        state[unsaved.KEY] = f"k{n}"
        unsaved.keep(unsaved.REPORT, {"n": n}, 1)
    assert len(unsaved._KEPT) == unsaved.MAX_DRAFTS and unsaved._held(unsaved.REPORT) == {"n": n}
    state[unsaved.KEY] = "k0"
    assert unsaved._held(unsaved.REPORT) is None  # the oldest went
    state[unsaved.KEY] = f"k{n}"
    now[0] += unsaved.KEPT_FOR + 1
    assert unsaved._held(unsaved.REPORT) is None and not unsaved._KEPT
