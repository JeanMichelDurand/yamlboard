"""The stores without a database, and the rules every store applies (docs/design/storage.md)."""

import inspect
import subprocess
import sys
from dataclasses import replace
from datetime import datetime

import pytest

from tests.store_contract import ADA, ANA, BEN, CLEO, MemoryStore, StoreContract, cell, dashboard
from yamlboard import dashboards, store
from yamlboard.store import (
    NOBODY,
    Action,
    Entry,
    NoStore,
    Preferences,
    Profile,
    Refused,
    SessionStore,
    StoreDown,
    may,
)


class TestMemoryStore(StoreContract):
    @pytest.fixture
    def store(self):
        return MemoryStore()

    def test_down(self, store):
        store.down = True
        for call in (lambda: store.dashboards(ANA), lambda: store.keep_report_state(ANA, "sales", "{}"),
                     lambda: store.visit(ANA)):
            with pytest.raises(StoreDown):
                call()


def _methods(cls):
    return {n: [(p.name, p.default) for p in inspect.signature(f).parameters.values()]
            for n, f in inspect.getmembers(cls, inspect.isfunction) if not n.startswith("_")}


@pytest.mark.parametrize("cls", [NoStore, SessionStore, MemoryStore])
def test_every_store_has_the_same_methods(cls):
    assert _methods(cls) == _methods(store.Store)


def test_the_module_needs_neither_streamlit_nor_a_database():
    """yamlboard lite runs it in the browser."""
    code = ("import sys, yamlboard.store; "
            "print([m for m in ('streamlit', 'sqlalchemy', 'duckdb', 'psycopg') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def _entry(mine, shared, owner="ana@example.com"):
    return Entry("1", "Sales", mine, owner, shared, 1, ("sales",), datetime(2026, 1, 1))


@pytest.mark.parametrize("mine, shared, action, allowed", [
    (True, False, Action.CHANGE, "reader editor admin"),
    (True, False, Action.SHARE, "editor admin"),
    (True, False, Action.DELETE, "reader editor admin"),
    (True, True, Action.CHANGE, "editor admin"),  # changing it publishes the change
    (True, True, Action.UNSHARE, "reader editor admin"),
    (True, True, Action.DELETE, "reader editor admin"),
    (False, True, Action.CHANGE, "admin"),
    (False, True, Action.UNSHARE, "admin"),
    (False, True, Action.DELETE, "admin"),
    (False, False, Action.CHANGE, ""),
    (False, False, Action.SHARE, ""),
    (False, False, Action.UNSHARE, ""),
    (False, False, Action.DELETE, ""),
])
def test_may(mine, shared, action, allowed):
    who = [p.value for p in Profile if may(replace(ANA, profile=p), action, _entry(mine, shared))]
    assert who == allowed.split()


def test_may_build_and_the_ownerless():
    assert all(may(w, Action.BUILD) for w in (ANA, BEN, ADA))
    assert not may(ADA, Action.DELETE)  # of nothing
    assert may(ADA, Action.DELETE, _entry(False, True, "")) and not may(ADA, Action.UNSHARE, _entry(False, True, ""))


def test_the_choices_still_open_are_one_constant_each(monkeypatch):
    s = MemoryStore()
    monkeypatch.setattr(store, "SHARERS", frozenset({Profile.ADMIN}))
    e = s.save_dashboard(CLEO, dashboard()).entry
    with pytest.raises(Refused):
        s.share(CLEO, e.id, True, 1)
    monkeypatch.setattr(store, "BUILDERS", frozenset({Profile.EDITOR, Profile.ADMIN}))
    for write in (lambda: s.save_dashboard(BEN, dashboard()), lambda: s.add_item(BEN, cell())):
        with pytest.raises(Refused, match="build dashboards"):
            write()
    s.keep_report_state(BEN, "sales", "{}")  # a reader's report still reopens as they left it


def test_a_person_is_shown_by_the_address_the_provider_vouches_for():
    assert ANA.shown == "ana@example.com"
    assert replace(ANA, email=None).shown == "Ana"
    assert replace(ANA, email=None, name="\x00").shown == "Someone"


def test_a_stored_dashboard_opens_as_a_file_does():
    s = MemoryStore()
    kept = s.save_dashboard(ANA, dashboard("Sales", "sales", "stock"))
    opened = dashboards.load(kept.doc, base=None)
    assert opened.name == "Sales" and [c.report for c in opened.cells] == ["sales", "stock"]


def test_no_store_keeps_nothing():
    s = NoStore()
    assert not (s.keeps_reports or s.keeps_dashboards or s.has_worklist)
    s.visit(ANA)
    s.forget(ANA)
    s.remove_item(ANA, "1")
    assert s.preferences(ANA) == Preferences() and s.report_state(ANA, "sales") is None
    assert s.dashboards(ANA) == [] == s.worklist(ANA)
    for write in (lambda: s.keep_report_state(ANA, "sales", "{}"), lambda: s.save_dashboard(ANA, dashboard()),
                  lambda: s.add_item(ANA, cell()), lambda: s.keep_preferences(ANA, Preferences("sales"))):
        with pytest.raises(Refused, match="without storage"):
            write()


def test_the_light_board_has_a_worklist_for_the_session(monkeypatch):
    session: dict = {}
    s = SessionStore(session)
    assert s.has_worklist and not s.keeps_reports and not s.keeps_dashboards
    first = s.add_item(NOBODY, cell())  # nobody signs in to the light board
    second = SessionStore(session).add_item(NOBODY, cell(title="Two"))
    assert SessionStore(session).worklist(NOBODY) == [first, second]
    assert SessionStore({}).worklist(NOBODY) == []
    s.remove_item(NOBODY, first.id)
    monkeypatch.setattr(store, "MAX_ITEMS", 1)
    with pytest.raises(Refused):
        s.add_item(NOBODY, cell())
    s.forget(NOBODY)
    assert s.worklist(NOBODY) == []
