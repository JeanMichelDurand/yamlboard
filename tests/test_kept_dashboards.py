"""Personal and shared dashboards on the board with a storage (docs/design/storage.md): the page, with the store's
double. What the store itself refuses is in tests/store_contract.py."""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from tests.conftest import EXAMPLES
from tests.store_contract import ADA, ANA, BEN, CLEO, MemoryStore
from yamlboard import board, charts, dashboard_editor, drafts, kept_dashboards
from yamlboard.access import Access, AccessError, load
from yamlboard.dashboard_editor import Card
from yamlboard.dashboards import DashboardError
from yamlboard.dashboards import load as load_dashboard
from yamlboard.schema import Report
from yamlboard.store import Profile

PAGE = Path(board.__file__).with_name("board_pages") / "dashboard.py"
SALES = {"report": "sales", "title": "Mine", "view": {"row": "region", "measures": ["count"]}}
SECRET = {"report": "planning", "title": "Payroll plan"}


def doc(*cells, name="Team", **more):
    return json.dumps({"yamlboard_dashboard": 1, "name": name, "cells": list(cells or [SALES]), **more})


@pytest.fixture
def folder(tmp_path, monkeypatch):
    out = tmp_path / "reports"
    shutil.copytree(EXAMPLES, out)
    text = (out / "planning.yml").read_text()
    (out / "planning.yml").write_text("rights: [boss]\n" + text)
    (out / "access.yml").write_text("providers: [google]\nrights: {boss: {emails: [cleo@example.com]}}\n")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(out))
    monkeypatch.delenv("YAMLBOARD_EDIT", raising=False)
    board._access.clear()
    board._workspace.clear()
    return out


@pytest.fixture
def told(monkeypatch):
    """The editor's answer, once: AppTest runs no JavaScript."""
    told = {}

    def edit(layout, reports, worklist, key):
        told["given"] = layout
        change = told.pop("to", None)
        return change and change(layout)

    monkeypatch.setattr(dashboard_editor, "edit", edit)
    return told


@pytest.fixture
def page(folder, told, monkeypatch):
    """``page(store, who)``: a new session of the Dashboards page, as ``gate`` leaves it for ``who``."""
    from streamlit.testing.v1 import AppTest

    def make(store, who, *rights, show=None):
        monkeypatch.setattr(board, "storage", lambda: store)
        monkeypatch.setattr(board, "claims", lambda: {"iss": who.issuer, "sub": who.subject})
        at = AppTest.from_file(str(PAGE), default_timeout=60)
        at.session_state[board.PERSON], at.session_state[board.RIGHTS] = who, frozenset(rights)
        at.session_state[board.READER] = {"email": (who.email,)}
        at.run()
        if show:
            at.selectbox(key="dashboard").set_value(show).run()
        assert not at.exception
        return at

    return make


def names(at):
    return list(at.selectbox(key="dashboard").options)


def keys(at):
    return {b.key for b in at.button}


def text(at):
    return " ".join(m.value for m in [*at.title, *at.caption, *at.markdown, *at.warning, *at.error]).replace("\\", "")


def shared(store, *cells, who=ANA, **more):
    entry = store.save_dashboard(who, doc(*cells, **more)).entry
    return store.share(who, entry.id, True, entry.version).entry


def click(at, key):
    at.button(key=key).click().run()
    assert not at.exception
    return at


# --- the profiles of access.yml -----------------------------------------------------------------------------------

def test_profiles(folder):
    (folder / "access.yml").write_text("providers: [google]\nprofiles:\n  admin: {emails: [ada@example.com]}\n"
                                       "  editor: {domains: [example.com]}\n")
    rules = load(folder)
    signed = {"email_verified": True}
    assert [rules.profile_of(rules.reader(signed | {"email": e})) for e in
            ("Ada@example.com", "ben@example.com", "eve@elsewhere.com")] == [Profile.ADMIN, Profile.EDITOR, Profile.READER]
    assert rules.profile_of(rules.reader({"email": "ada@example.com"})) is Profile.READER  # not verified
    assert Access(providers={"google": "G"}).profile_of(rules.reader(signed)) is Profile.READER


@pytest.mark.parametrize("profiles, said", [("{reader: {emails: [a@b.c]}}", "not listed"), ("{boss: {}}", "profiles"),
                                            ("{admin: {roles: [yb.admin]}}", "profiles.admin")])
def test_profiles_that_do_not_load(folder, profiles, said):
    (folder / "access.yml").write_text(f"providers: [google]\nprofiles: {profiles}\n")
    with pytest.raises(AccessError, match=said):
        load(folder)


# --- personal dashboards ------------------------------------------------------------------------------------------

def test_a_reader_builds_a_dashboard_only_they_see(page, told):
    store = MemoryStore()
    at = click(page(store, BEN), "dashboard:new")
    told["to"] = lambda layout: replace(layout, cards=(Card("new-1", "Any", source="report:sales"),), selected="new-1")
    at.run()
    d = at.session_state["dash:draft"].dashboard
    at.text_input(key=f"dash:{d.label}:{d.sig}:name").set_value("Ben's").run()
    click(at, "dashboard:write")
    assert at.title[0].value.replace("\\", "") == "Ben's" and "Yours: only you see it" in text(at)
    assert at.selectbox(key="dashboard").value == "Ben's (personal)"
    assert "dashboard:share" not in keys(at) and "dashboard:delete" in keys(at)  # a reader does not share
    assert "Ben's (personal)" not in names(page(store, ADA))  # not even for an admin
    click(at, "dashboard:delete")
    assert not store.boards and names(at) == ["Overview"]


def test_a_personal_copy_of_a_file(page, told, folder):
    store = MemoryStore()
    before = (folder / "dashboards/overview.json").read_bytes()
    at = click(page(store, BEN), "dashboard:edit")
    told["to"] = lambda layout: replace(layout, cards=layout.cards[:1])
    at.run()
    click(at, "dashboard:write")
    assert not at.error and at.selectbox(key="dashboard").value == "Overview (personal)"
    cell, = json.loads(next(iter(store.boards.values())).doc)["cells"]
    assert cell["report"] == "sales" and isinstance(cell["view"], dict)  # its view file is written in
    assert (folder / "dashboards/overview.json").read_bytes() == before


# --- shared ones --------------------------------------------------------------------------------------------------

def test_an_editor_shares_and_stops(page):
    store = MemoryStore()
    store.save_dashboard(ANA, doc())
    at = page(store, ANA, show="Team (personal)")
    click(at, "dashboard:share")
    assert at.selectbox(key="dashboard").value == "Team (shared)" and "shared with everyone" in text(at)
    seen = page(store, BEN, show="Team (shared)")
    assert "Shared by ana@example.com" in text(seen) and not {"dashboard:share", "dashboard:delete"} & keys(seen)
    click(at, "dashboard:share")
    assert "Team (shared)" not in names(page(store, BEN)) and at.selectbox(key="dashboard").value == "Team (personal)"


def test_another_s_shared_dashboard_is_edited_as_a_copy_but_by_an_admin(page, told):
    store = MemoryStore()
    entry = shared(store)
    for who, label in ((BEN, "Edit a copy"), (CLEO, "Edit a copy"), (ADA, "Edit")):
        at = page(store, who, show="Team (shared)")
        assert at.button(key="dashboard:edit").label == label
    at = click(page(store, CLEO, show="Team (shared)"), "dashboard:edit")
    told["to"] = lambda layout: replace(layout, cards=(replace(layout.cards[0], height=500),))
    at.run()
    click(at, "dashboard:write")
    assert len(store.boards) == 2 and store.boards[entry.id].version == entry.version
    assert at.selectbox(key="dashboard").value == "Team (personal)"


def test_a_report_a_reader_may_not_see(page):
    store = MemoryStore()
    shared(store, SALES, SECRET)
    shared(store, SECRET, name="Payroll")
    at = page(store, BEN, show="Team (shared)")
    assert "Payroll (shared)" not in names(at) and "Payroll" not in text(at) and "planning" not in text(at)
    assert "Payroll (shared)" in names(page(store, CLEO, "boss"))


def test_saving_keeps_the_charts_its_author_was_not_shown(page, told):
    store = MemoryStore()
    entry = shared(store, SECRET, SALES, SECRET | {"title": "Last"})
    at = click(page(store, ADA, show="Team (shared)"), "dashboard:edit")
    assert [c.title for c in told["given"].cards] == ["Mine"] and "2 chart(s) of reports you may not open" in text(at)
    told["to"] = lambda layout: replace(layout, cards=(replace(layout.cards[0], height=500),))
    at.run()
    click(at, "dashboard:write")
    cells = json.loads(store.boards[entry.id].doc)["cells"]
    assert [c["title"] for c in cells] == ["Payroll plan", "Mine", "Last"] and cells[1]["height"] == 500


def test_a_report_that_stops_loading_is_not_named(page, folder):
    store = MemoryStore()
    shared(store, SALES, SECRET)
    shared(store, SECRET, name="Payroll")
    (folder / "planning.yml").write_text("rights: [boss]\ntitel: x\n")   # nothing says any more who may see it
    board._workspace.clear()
    at = page(store, BEN, show="Team (shared)")
    assert "Payroll (shared)" not in names(at) and "Payroll" not in text(at) and "planning" not in text(at)
    click(at, "dashboard:edit")
    assert "1 chart(s) of the shared dashboard are not in your copy" in text(at) and "planning" not in text(at)
    for who in (ANA, ADA):   # its owner and an admin can mend it
        at = page(store, who, show="Team (shared)")
        assert "Payroll (shared)" in names(at) and "No report 'planning'" in text(at)


FILTERED = {"variables": [{"field": "dismissed", "values": ["Bob Martin"]}, {"field": "region", "values": ["North"]}],
            "colors": {"dismissed": {"Bob Martin": "#ff0000"}, "region": {"North": "#00ff00"}}}


def test_filters_and_colours_of_a_hidden_chart_are_not_shown_and_are_kept(page, told):
    store = MemoryStore()
    entry = shared(store, SALES, SECRET, **FILTERED)
    at = page(store, BEN, show="Team (shared)")
    assert [m.value for m in at.multiselect] == [["North"]]
    click(at, "dashboard:edit")
    assert "Bob" not in text(at) and "dismissed" not in str([s.options for s in [*at.selectbox, *at.multiselect]])
    click(at, "dashboard:write")   # their copy
    copy = next(b.doc for i, b in store.boards.items() if i != entry.id)
    assert "Bob" not in copy and "planning" not in copy and "North" in copy

    at = click(page(store, ADA, show="Team (shared)"), "dashboard:edit")
    assert "Bob" not in text(at)
    d = at.session_state["dash:draft"].dashboard
    at.text_input(key=f"dash:{d.label}:{d.sig}:name").set_value("Team 2").run()
    click(at, "dashboard:write")
    saved = json.loads(store.boards[entry.id].doc)
    assert saved["name"] == "Team 2" and [c["report"] for c in saved["cells"]] == ["sales", "planning"]
    assert {v["field"]: v["values"] for v in saved["variables"]} == {"dismissed": ["Bob Martin"], "region": ["North"]}
    assert saved["colors"] == FILTERED["colors"]


def test_a_right_gained_while_editing_loses_no_chart(page, told):
    store = MemoryStore()
    entry = shared(store, SALES, SECRET, **FILTERED)
    at = click(page(store, ADA, show="Team (shared)"), "dashboard:edit")
    at.session_state[board.RIGHTS] = frozenset({"boss"})
    at.run()
    d = at.session_state["dash:draft"].dashboard
    at.text_input(key=f"dash:{d.label}:{d.sig}:name").set_value("Team 2").run()
    click(at, "dashboard:write")
    saved = json.loads(store.boards[entry.id].doc)
    assert saved["name"] == "Team 2" and [c["report"] for c in saved["cells"]] == ["sales", "planning"]
    assert len(saved["variables"]) == 2 and saved["colors"] == FILTERED["colors"]


def test_the_measures_of_a_hidden_chart_are_not_named_by_its_colours_and_are_kept(page, told):
    colors = {charts.MEASURE: {"Row count": "#ff0000", "Sum of Severance": "#00ff00"}}
    store = MemoryStore()
    entry = shared(store, SALES, SECRET, colors=colors)
    at = click(page(store, BEN, show="Team (shared)"), "dashboard:edit")
    assert "Severance" not in text(at) + str([s.options for s in at.selectbox])
    click(at, "dashboard:write")   # their copy
    copy = next(b for i, b in store.boards.items() if i != entry.id)
    assert json.loads(copy.doc)["colors"] == {charts.MEASURE: {"Row count": "#ff0000"}}

    seen, left = kept_dashboards.without(load_dashboard(doc(SALES, SECRET, colors=colors)), {"planning"}, board.workspace().reports)
    back = json.loads(kept_dashboards.with_hidden(doc(colors={charts.MEASURE: {"Row count": "#0000ff"}}),
                                                  doc(SALES, SECRET, colors=colors), {"planning"}, left))
    assert seen.colors == {charts.MEASURE: {"Row count": "#ff0000"}}
    assert back["colors"] == {charts.MEASURE: {"Sum of Severance": "#00ff00", "Row count": "#0000ff"}}


def test_a_measure_of_the_reports_own_keeps_its_colour_beside_a_hidden_chart():
    own = Report.model_validate({"id": "s", "title": "S", "datasource": "db", "sql": "select v from t",
                                 "fields": [{"name": "v", "type": "number", "label": "V"}],
                                 "aggregations": {"geo_mean": {"function": "geo_mean", "label": "Geo mean", "fields": ["v"]}}})
    colors = {charts.MEASURE: {"Geo mean of V": "#ff0000", "Sum of V": "#00ff00", "Sum of Severance": "#0000ff"}}
    d = load_dashboard(doc({"report": "s"}, SECRET, colors=colors))
    seen, left = kept_dashboards.without(d, {"planning"}, {"s": own})
    assert seen.colors == {charts.MEASURE: {"Geo mean of V": "#ff0000", "Sum of V": "#00ff00"}}
    assert left == {f"{charts.MEASURE}:Sum of Severance"}


@pytest.mark.parametrize("values", [[1, 2], ["2026-02-01", "2026-01-01"], [True, "x"]])
def test_a_date_filter_that_holds_no_days_does_not_stop_the_page(page, values):
    store = MemoryStore()
    shared(store, SALES, variables=[{"field": "order_date", "values": values}])
    at = page(store, BEN, show="Team (shared)")
    assert [d.value for d in at.date_input] == [()]


def test_a_filter_s_values_are_scalars():
    for bad in ({"a": 1}, [1]):
        with pytest.raises(DashboardError, match="each value is a text"):
            load_dashboard(doc(variables=[{"field": "region", "values": [bad]}]))


def test_two_people_save_the_same_dashboard(page, told):
    store = MemoryStore()
    entry = shared(store)
    at = click(page(store, ADA, show="Team (shared)"), "dashboard:edit")
    told["to"] = lambda layout: replace(layout, cards=(replace(layout.cards[0], height=500),))
    at.run()
    store.save_dashboard(ANA, doc(name="Team, by Ana"), entry.id, entry.version)
    click(at, "dashboard:write")
    assert "saved again since you opened it" in text(at) and store.boards[entry.id].name == "Team, by Ana"
    click(at, "dashboard:latest")
    assert at.title[0].value.replace("\\", "") == "Team, by Ana" and "dashboard:write" not in keys(at)


def test_text_from_the_storage_is_no_markdown(page):
    store = MemoryStore()
    evil = "![x](https://evil.example/a.png)"
    shared(store, SALES | {"title": evil}, name=evil, description=evil)
    at = page(store, BEN, show=f"{evil} (shared)")
    shown = [m.value for m in [*at.title, *at.caption, *at.markdown] if "evil" in m.value]
    assert len(shown) == 3 and not any("](" in s or "https:" in s for s in shown)
    assert kept_dashboards.as_text("a\n# b") == "a \\# b"
    for address in ("https://example.com", "HTTP://example.com/a", "www.example.com"):  # a link when whole
        shown = kept_dashboards.as_text(address).replace("\\", "")
        assert address not in shown and shown.replace("\u2060", "") == address

    shared(store, SALES, name="Colours", colors={evil: {"a": "#ff0000"}})
    at = click(page(store, BEN, show="Colours (shared)"), "dashboard:edit")
    next(x for x in at.selectbox if x.label == "Field").set_value(evil).run()
    assert not [x.label for x in at.selectbox if "](" in x.label]
    entry = shared(store, SALES, name="Broken")   # written by another way than the page, which checks it
    store.boards[entry.id] = replace(store.boards[entry.id], doc=doc(name="Broken", settings={"period": evil}))
    at = page(store, BEN, show="Broken (shared)")
    assert "does not open" in text(at) and not [e.value for e in at.error if "](" in e.value]


# --- the storage is down ------------------------------------------------------------------------------------------

def test_the_storage_is_down(page, told):
    store = MemoryStore()
    entry = shared(store)
    at = click(page(store, ANA, show="Team (shared)"), "dashboard:edit")
    told["to"] = lambda layout: replace(layout, cards=(replace(layout.cards[0], height=500),))
    at.run()
    store.down = True
    click(at, "dashboard:write")
    assert "Not saved" in text(at) and "Your changes are still here" in text(at)
    store.down = False
    click(at, "dashboard:write")
    assert not at.error and json.loads(store.boards[entry.id].doc)["cells"][0]["height"] == 500
    store.down = True
    other = page(store, BEN)
    assert names(other) == ["Overview"] and "not listed" in text(other)


def test_send_to_a_kept_dashboard(folder, monkeypatch):
    from streamlit.testing.v1 import AppTest

    store = MemoryStore()
    mine = store.save_dashboard(BEN, doc(name="Ben's")).entry
    shared(store)
    monkeypatch.setattr(board, "storage", lambda: store)
    monkeypatch.setattr(board, "claims", lambda: {"iss": BEN.issuer, "sub": BEN.subject})
    at = AppTest.from_file(str(PAGE.with_name("report.py")), default_timeout=60)
    at.session_state[board.PERSON], at.session_state[board.RIGHTS] = BEN, frozenset()
    at.query_params["report"] = "Sales"
    at.run()
    to = at.selectbox(key="yb:send:sales:to")
    assert "Ben's (personal)" in to.options and "Team (shared)" not in to.options  # not one they may change
    to.set_value("Ben's (personal)").run()
    at.button(key="yb:send:sales:add").click().run()  # its page switch has no page to go to in this test
    assert at.session_state["dash:draft"].kept.entry.id == mine.id

    at = AppTest.from_file(str(PAGE.with_name("report.py")), default_timeout=60)   # the draft's name is no Markdown
    at.session_state[board.PERSON], at.session_state[board.RIGHTS] = BEN, frozenset()
    at.session_state["dash:draft"] = drafts.Draft(load_dashboard(doc(name="![x](https://evil.example/a.png)")), personal=True)
    at.query_params["report"] = "Sales"
    at.run()
    said = [m.value for m in at.markdown if "you are editing" in m.value]
    assert said and "](" not in said[0]


def test_same_names_are_told_apart():
    store = MemoryStore()
    a, b = (store.save_dashboard(ANA, doc()).entry for _ in range(2))
    found = kept_dashboards.options(store.dashboards(ANA), ANA, set(), {"sales"})
    assert set(found) == {f"Team (personal) {a.id}", f"Team (personal) {b.id}"}
    assert list(kept_dashboards.options([a], ANA, set(), {"sales"}, {"Team (personal)"})) == [f"Team (personal) {a.id}"]
