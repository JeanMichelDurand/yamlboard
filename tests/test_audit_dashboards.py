"""The audit trail of the dashboards the storage keeps: who saved, shared, changed and deleted which."""

from dataclasses import replace

import pytest

from tests import test_audit, test_kept_dashboards
from tests.store_contract import ADA, ANA, BEN, CLEO, MemoryStore
from tests.test_audit import events
from tests.test_kept_dashboards import SECRET, click, doc, shared
from yamlboard import audit
from yamlboard.dashboard_editor import Card
from yamlboard.store import Action, Conflict, Missing, Refused, StoreDown, StoreError, check

off, trail = test_audit.off, test_audit.trail
folder, page, told = test_kept_dashboards.folder, test_kept_dashboards.page, test_kept_dashboards.told


@pytest.fixture(autouse=True)
def on(trail):
    audit.start(str(trail))


def changes(trail):
    return [(e["event"], e["outcome"], e["reason"], e["own"], e["sub"]) for e in events(trail)
            if e["event"].startswith(("dashboard_", "data_"))]


def test_a_dashboard_is_saved_changed_shared_and_deleted(page, told, trail):
    store = MemoryStore()
    at = click(page(store, ANA), "dashboard:new")
    told["to"] = lambda layout: replace(layout, cards=(Card("new-1", "Any", source="report:sales"),), selected="new-1")
    at.run()
    d = at.session_state["dash:draft"].dashboard
    at.text_input(key=f"dash:{d.label}:{d.sig}:name").set_value("Team").run()
    click(at, "dashboard:write")
    click(at, "dashboard:edit")
    told["to"] = lambda layout: replace(layout, cards=(replace(layout.cards[0], height=500),))
    at.run()
    click(at, "dashboard:write")
    click(at, "dashboard:share")
    click(at, "dashboard:share")
    click(at, "dashboard:delete")
    who = ANA.subject
    assert changes(trail) == [
        (f"dashboard_{c}", o, None, True, who) for c in ("create", "change", "share", "unshare", "delete") for o in ("started", "ok")]
    lines = [e for e in events(trail) if e["event"].startswith("dashboard_")]
    assert lines[0]["dashboard_id"] is None and len({e["dashboard_id"] for e in lines[1:]}) == 1
    assert {e["dashboard"] for e in lines[1:]} == {"Team"} and not store.boards


def test_an_admin_changes_someone_else_s(page, trail):
    store = MemoryStore()
    entry = shared(store)
    at = page(store, ADA, show="Team (shared)")
    click(at, "dashboard:share")
    assert changes(trail) == [("dashboard_unshare", o, None, False, ADA.subject) for o in ("started", "ok")]
    reads = [e for e in events(trail) if e["event"] == "read" and e["dashboard"] != "Overview"]
    assert reads and {(e["dashboard"], e["dashboard_id"], e["report"]) for e in reads} == {("Team", entry.id, "sales")}


def test_one_of_hidden_reports_named_in_an_address(page, trail):
    store = MemoryStore()
    entry = shared(store, SECRET, who=CLEO, name="Pay")
    at = page(store, BEN)
    at.query_params["dashboard"] = "Pay (shared)"
    at.run()
    refused = [e for e in events(trail) if e["outcome"] == "refused"]
    assert [(e["event"], e["dashboard"], e["dashboard_id"], e["reason"]) for e in refused] == [
        ("read", "Pay", entry.id, "rights")]


@pytest.fixture
def signed(page, monkeypatch):
    """``board``'s own functions, for a reader, without a page."""
    from yamlboard import board as b

    monkeypatch.setattr(b.st, "session_state", {b.PERSON: ANA, b.RIGHTS: frozenset(), b.AUDIT_SESSION: "s"})
    monkeypatch.setattr(b, "claims", lambda: {"iss": ANA.issuer, "sub": ANA.subject})
    return b


@pytest.mark.parametrize("error, outcome, reason", [
    (Refused("too many"), "refused", "request"), (Conflict("x"), "failed", "conflict"),
    (Missing("x"), "failed", "conflict"), (StoreDown("x"), "failed", "storage")])
def test_what_the_storage_does_not_do(signed, trail, error, outcome, reason):
    entry = MemoryStore().save_dashboard(ANA, doc()).entry

    def fail():
        raise error

    with pytest.raises(type(error)):
        signed.changed(Action.CHANGE, fail, entry)
    assert changes(trail) == [("dashboard_change", "started", None, True, ANA.subject),
                                   ("dashboard_change", outcome, reason, True, ANA.subject)]
    with pytest.raises(Refused):  # an admin's right that is not hers
        signed.changed(Action.CHANGE, lambda: check(ANA, Action.CHANGE, replace(entry, mine=False)),
                       replace(entry, mine=False))
    assert changes(trail)[-1][1:4] == ("refused", "rights", False)


def test_nothing_is_changed_that_cannot_be_recorded(signed, trail, monkeypatch):
    done = []
    real = audit.write
    monkeypatch.setattr(audit, "write", lambda *a, **k: (_ for _ in ()).throw(audit.AuditError("full")))
    with pytest.raises(StoreError, match="record cannot be written"):
        signed.changed(Action.BUILD, lambda: done.append(1))
    assert not done
    # The disk fills once it is started: it is done, and its first line stays.
    monkeypatch.setattr(audit, "write", lambda event, outcome="ok", **k: real(event, outcome, **k)
                        if outcome == "started" else (_ for _ in ()).throw(audit.AuditError("full")))
    signed.changed(Action.BUILD, lambda: done.append(1))
    assert done and [c[1] for c in changes(trail)] == ["started"]


@pytest.mark.parametrize("shared_too, names", [(False, ["Mine"]), (True, ["Mine", "Team"])])
def test_deleting_one_s_data_names_the_dashboards_that_go(signed, trail, monkeypatch, shared_too, names):
    store, left = MemoryStore(), []
    store.save_dashboard(ANA, doc(name="Mine"))
    shared(store)
    shared(store, who=CLEO, name="Cleo's")
    monkeypatch.setattr(signed, "storage", lambda: store)
    monkeypatch.setattr(signed.st, "logout", lambda: left.append(1))
    signed.st.session_state["yb:forget_shared"] = shared_too
    signed._forget()
    assert left
    lines = [(e["event"], e["outcome"], e["dashboard"]) for e in events(trail)]
    assert lines[0] == ("data_delete", "started", None) and lines[-2:] == [
        ("data_delete", "ok", None), ("sign_out", "ok", None)]
    assert sorted(d for e, o, d in lines[1:-2] if (e, o) == ("dashboard_delete", "ok")) == names
