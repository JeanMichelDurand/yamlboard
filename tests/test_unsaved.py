"""What an editor has not saved, over a reload of the page (unsaved.py). AppTest runs no JavaScript: ``browser_tab`` stands for
the browser's session storage. The script itself is tried in tests/test_dashboard_editor_browser.py."""

import json

import pytest
import streamlit as st

from tests.store_contract import ANA, BEN, CLEO, MemoryStore
from tests.test_kept_dashboards import SALES, SECRET, folder, page, shared, told  # noqa: F401 — the fixtures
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


def words(at):
    """The words of the page: ``str(at.main)`` has none of them."""
    def every(block):
        for e in getattr(block, "children", {}).values():
            yield e
            yield from every(e)
    def said(element, name):
        try:
            return str(getattr(element, name, ""))
        except KeyError:  # the oldest Streamlit: an element without a state has no value
            return ""
    return " ".join(said(e, n) for block in (at.main, at.sidebar) for e in every(block) for n in ("value", "label", "options", "help"))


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
    unsaved.keep(unsaved.REPORT, {"a": 1})
    assert not unsaved._KEPT


def test_one_person_pushes_nobody_out(monkeypatch):
    unsaved._KEPT.clear()
    state = {unsaved.KEY: "ben's", board.PERSON: BEN}
    monkeypatch.setattr(st, "session_state", state)
    unsaved.keep(unsaved.DASHBOARD, {"n": "ben's"})
    state[board.PERSON] = ANA
    for n in range(unsaved.MAX_DRAFTS + 1):
        state[unsaved.KEY] = f"k{n}"
        unsaved.keep(unsaved.REPORT, {"n": n})
    assert len(unsaved._KEPT) == unsaved.MAX_EACH + 1 and unsaved._held(unsaved.REPORT) == {"n": n}
    state[unsaved.KEY] = f"k{n - unsaved.MAX_EACH}"
    assert unsaved._held(unsaved.REPORT) is None  # her oldest
    state.update({unsaved.KEY: "ben's", board.PERSON: BEN})
    assert unsaved._held(unsaved.DASHBOARD) == {"n": "ben's"}
    unsaved._KEPT.clear()


def test_a_right_that_went_away_before_the_reload(page, browser_tab):  # noqa: F811
    """Neither the chart nor its report's title comes back; saving keeps what the dashboard had, unseen."""
    kept = MemoryStore()
    entry = shared(kept, SALES, SECRET, who=CLEO)
    at = page(kept, CLEO, "boss", show="Team (shared)")
    at.button(key="dashboard:edit").click().run()
    name_box(at).input("Changed").run()
    assert "Payroll plan" in words(at) and unsaved._KEPT
    at = page(kept, CLEO)
    assert not at.exception and name_box(at).value == "Changed"
    assert not {"Payroll plan", "planning", "Planning"} & {w for w in ("Payroll plan", "planning", "Planning") if w in words(at)}
    assert "1 chart of a report you may not open is not shown here" in words(at)
    at.button(key="dashboard:write").click().run()
    assert not at.exception
    saved = json.loads(kept.dashboard(CLEO, entry.id).doc)
    assert saved["name"] == "Changed" and [c["report"] for c in saved["cells"]] == ["sales", "planning"]


def test_the_limits(monkeypatch):
    state, now = {unsaved.KEY: "k0"}, [100.0]
    monkeypatch.setattr(st, "session_state", state)
    monkeypatch.setattr(unsaved.time, "monotonic", lambda: now[0])
    unsaved.keep(unsaved.REPORT, {"title": "a" * unsaved.MAX_SIZE})
    assert not unsaved._KEPT
    unsaved.keep(unsaved.REPORT, {"no data": lambda: 1})
    assert not unsaved._KEPT
    for n in range(unsaved.MAX_DRAFTS + 2):
        state[unsaved.KEY] = f"k{n}"
        unsaved.keep(unsaved.REPORT, {"n": n})
    assert len(unsaved._KEPT) == unsaved.MAX_DRAFTS and unsaved._held(unsaved.REPORT) == {"n": n}
    state[unsaved.KEY] = "k0"
    assert unsaved._held(unsaved.REPORT) is None  # the oldest went
    state[unsaved.KEY] = f"k{n}"
    now[0] += unsaved.KEPT_FOR + 1
    assert unsaved._held(unsaved.REPORT) is None and not unsaved._KEPT
