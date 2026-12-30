"""What every store that keeps things does (docs/design/storage.md): one set of tests, run on ``MemoryStore`` here
(tests/test_store.py) and on PostgreSQL (tests/test_store_pg.py), so the double the pages are tested with cannot drift.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime

import pytest

from yamlboard import store as st
from yamlboard import times
from yamlboard.store import Conflict, Entry, Item, Missing, Person, Preferences, Profile, Refused, Stored, StoreDown

ISSUER = "https://login.example.com"
ANA = Person(ISSUER, "ana", "ana@example.com", "Ana", Profile.EDITOR)
BEN = Person(ISSUER, "ben", "ben@example.com", "Ben", Profile.READER)
CLEO = Person(ISSUER, "cleo", "cleo@example.com", "Cleo", Profile.EDITOR)
ADA = Person(ISSUER, "ada", "ada@example.com", "Ada", Profile.ADMIN)


@dataclass
class _Dashboard:
    owner: tuple[str, str] | None
    name: str
    reports: tuple[str, ...]
    doc: str
    shared: bool = False
    version: int = 1
    updated_by: tuple[str, str] | None = None
    updated_at: datetime = field(default_factory=times.now)


class MemoryStore:
    """A store in this process, to test the pages with. ``down = True``: every call raises ``StoreDown``."""

    keeps_reports = keeps_dashboards = has_worklist = True

    def __init__(self) -> None:
        self.down = False
        self.people: dict[tuple[str, str], Person] = {}
        self.prefs: dict[tuple[str, str], Preferences] = {}
        self.states: dict[tuple[tuple[str, str], str], str] = {}
        self.items: dict[tuple[str, str], list[Item]] = {}
        self.boards: dict[str, _Dashboard] = {}

    # --- people
    def _up(self) -> None:
        if self.down:
            raise StoreDown("The board's storage does not answer.")

    def _me(self, who: Person) -> tuple[str, str]:
        """``who``'s key, for a write."""
        self._up()
        st.identified(who)
        self.people.setdefault(self._key(who), who)
        return self._key(who)

    def _reader(self, who: Person) -> tuple[str, str]:
        """``who``'s key, for a read."""
        if who.known:
            st.storable(who)
        return self._key(who)

    @staticmethod
    def _key(who: Person) -> tuple[str, str]:
        return who.issuer, who.subject

    def visit(self, who: Person, signed_in: datetime | None = None) -> None:
        self.people[self._me(who)] = who

    def preferences(self, who: Person) -> Preferences:
        self._up()
        return self.prefs.get(self._reader(who), Preferences())

    def keep_preferences(self, who: Person, preferences: Preferences) -> None:
        st.checked_preferences(preferences)
        self.prefs[self._me(who)] = preferences

    def forget(self, who: Person, shared_too: bool = False) -> None:
        self._up()
        me = self._reader(who)
        self.people.pop(me, None)
        self.prefs.pop(me, None)
        self.items.pop(me, None)
        self.states = {k: v for k, v in self.states.items() if k[0] != me}
        self.boards = {i: d for i, d in self.boards.items() if d.owner != me or (d.shared and not shared_too)}
        for d in self.boards.values():
            d.owner = None if d.owner == me else d.owner
            d.updated_by = None if d.updated_by == me else d.updated_by

    # --- report states
    def report_state(self, who: Person, report: str) -> str | None:
        self._up()
        me = self._reader(who)
        if who.known:
            st.checked_report(report)
        return self.states.get((me, report))

    def keep_report_state(self, who: Person, report: str, state: str | None) -> None:
        st.checked_state(report, state)
        me = self._me(who)
        self.states.pop((me, report), None)
        if state is not None:
            self.states[me, report] = state  # the last one changed is the last one here
            for old in [k for k in self.states if k[0] == me][:-st.MAX_STATES]:
                del self.states[old]

    # --- dashboards
    def _shown(self, who: tuple[str, str] | None) -> str:
        return self.people[who].shown if who else ""

    def _entry(self, who: Person, id: str) -> Entry:
        d = self.boards[id]
        return Entry(id, d.name, d.owner == self._key(who), self._shown(d.owner), d.shared, d.version, d.reports,
                     d.updated_at, self._shown(d.updated_by))

    def dashboards(self, who: Person) -> list[Entry]:
        self._up()
        if not who.known:
            return []
        self._reader(who)
        found = [self._entry(who, i) for i in self.boards]
        return sorted((e for e in found if e.mine or e.shared), key=lambda e: (e.name.casefold(), e.id))

    def dashboard(self, who: Person, id: str) -> Stored:
        self._up()
        self._reader(who)
        id = st.valid_id(id)
        if not who.known or id not in self.boards:
            st.missing()
        entry = self._entry(who, id)
        if not (entry.mine or entry.shared):
            st.missing()
        return Stored(entry, self.boards[id].doc)

    def _seen(self, who: Person, action: st.Action, id: str, seen: int | None) -> _Dashboard:
        entry = self.dashboard(who, id).entry
        st.check(who, action, entry)
        if entry.version != seen:
            st.conflict()
        return self.boards[entry.id]

    def save_dashboard(self, who, doc, id=None, seen=None, placed=()):
        name, reports = st.checked_dashboard(doc)
        me = self._me(who)
        if id is None:
            st.check(who, st.Action.BUILD)
            st.limited(sum(d.owner == me for d in self.boards.values()), st.MAX_DASHBOARDS, "dashboards")
            id = str(uuid.uuid4())
            self.boards[id] = _Dashboard(me, name, reports, doc, updated_by=me)
        else:
            d = self._seen(who, st.Action.CHANGE, id, seen)
            d.name, d.reports, d.doc, d.updated_by, d.updated_at = name, reports, doc, me, times.now()
            d.version += 1
        self.items[me] = [i for i in self.items.get(me, []) if i.id not in st.valid_ids(placed)]
        return self.dashboard(who, id)

    def share(self, who, id, shared, seen):
        me = self._me(who)
        d = self._seen(who, st.Action.SHARE if shared else st.Action.UNSHARE, id, seen)
        d.shared, d.updated_by, d.updated_at = shared, me, times.now()
        d.version += 1
        return Stored(self._entry(who, st.valid_id(id)), d.doc)

    def delete_dashboard(self, who, id, seen):
        self._me(who)
        self._seen(who, st.Action.DELETE, id, seen)
        del self.boards[st.valid_id(id)]

    # --- the worklist
    def worklist(self, who: Person) -> list[Item]:
        self._up()
        return list(self.items.get(self._reader(who), []))

    def add_item(self, who: Person, cell: str) -> Item:
        report, title = st.checked_cell(cell)
        me = self._me(who)
        st.check(who, st.Action.BUILD)
        kept = self.items.setdefault(me, [])
        st.limited(len(kept), st.MAX_ITEMS, "charts in your worklist")
        kept.append(Item(str(uuid.uuid4()), report, title, cell, times.now()))
        return kept[-1]

    def remove_item(self, who: Person, id: str) -> None:
        me = self._me(who)
        self.items[me] = [i for i in self.items.get(me, []) if i.id not in st.valid_ids([id])]


def dashboard(name: str = "Sales", *reports: str) -> str:
    cells = [{"report": r, "view": {"chart": "bar"}} for r in reports or ("sales",)]
    return json.dumps({"yamlboard_dashboard": 1, "name": name, "cells": cells})


def cell(report: str = "sales", title: str = "Orders") -> str:
    return json.dumps({"report": report, "title": title, "view": {"chart": "bar"}})


class StoreContract:
    """Subclass it with a ``store`` fixture: an empty store."""

    # --- people and preferences
    def test_nothing_is_kept_at_first(self, store):
        assert store.keeps_reports and store.keeps_dashboards and store.has_worklist
        assert store.preferences(ANA) == Preferences()
        assert store.report_state(ANA, "sales") is None
        assert store.dashboards(ANA) == [] == store.worklist(ANA)
        store.forget(ANA)  # nothing to forget is no error

    def test_preferences(self, store):
        store.keep_preferences(ANA, Preferences("sales", True))
        store.visit(ANA)
        assert store.preferences(ANA) == Preferences("sales", True)
        assert store.preferences(BEN) == Preferences()
        store.keep_preferences(ANA, Preferences(None, False))
        assert store.preferences(ANA) == Preferences(None, False)

    def test_nobody_reads_nothing_and_writes_nothing(self, store):
        made = store.save_dashboard(ANA, dashboard()).entry
        store.share(ANA, made.id, True, made.version)
        for who in (st.NOBODY, Person(ISSUER, "", "ana@example.com"), Person("", "ana", "ana@example.com")):
            who = replace(who, profile=Profile.ADMIN)
            assert store.dashboards(who) == [] == store.worklist(who)
            assert store.report_state(who, "sales") is None and store.preferences(who) == Preferences()
            with pytest.raises(Missing):
                store.dashboard(who, made.id)
            for write in (lambda w: store.visit(w), lambda w: store.keep_preferences(w, Preferences("sales")),
                          lambda w: store.keep_report_state(w, "sales", "{}"), lambda w: store.add_item(w, cell()),
                          lambda w: store.save_dashboard(w, dashboard()),
                          lambda w: store.delete_dashboard(w, made.id, 2)):
                with pytest.raises(Refused, match="not signed in"):
                    write(who)
            store.forget(who)
        assert len(store.dashboards(ANA)) == 1

    def test_a_person_is_an_issuer_and_a_subject_not_an_email(self, store):
        store.keep_report_state(ANA, "sales", '{"a": 1}')
        assert store.report_state(replace(ANA, email="new@example.com"), "sales") == '{"a": 1}'
        assert store.report_state(replace(ANA, subject="other"), "sales") is None
        assert store.report_state(replace(ANA, issuer="https://elsewhere.example.com"), "sales") is None

    @pytest.mark.parametrize("id", ["\ud800", "a\x00", "x" * (st.MAX_ID + 1)])
    def test_an_id_no_store_can_hold_is_refused(self, store, id):
        for who in (replace(ANA, subject=id), replace(ANA, issuer=id)):
            for call in (lambda w: store.visit(w), lambda w: store.preferences(w), lambda w: store.forget(w),
                         lambda w: store.keep_preferences(w, Preferences()), lambda w: store.report_state(w, "sales"),
                         lambda w: store.keep_report_state(w, "sales", None), lambda w: store.dashboards(w),
                         lambda w: store.dashboard(w, str(uuid.uuid4())), lambda w: store.worklist(w),
                         lambda w: store.save_dashboard(w, dashboard()), lambda w: store.add_item(w, cell()),
                         lambda w: store.remove_item(w, str(uuid.uuid4()))):
                with pytest.raises(Refused):
                    call(who)
        for call in (lambda: store.report_state(ANA, id), lambda: store.keep_report_state(ANA, id, None),
                     lambda: store.keep_report_state(ANA, id, "{}"), lambda: store.add_item(ANA, cell(id)),
                     lambda: store.keep_preferences(ANA, Preferences(id)),
                     lambda: store.save_dashboard(ANA, dashboard("Sales", id))):
            with pytest.raises(Refused):
                call()
        store.remove_item(ANA, id)
        assert store.preferences(ANA) == Preferences() and store.worklist(ANA) == [] == store.dashboards(ANA)

    def test_the_longest_id_is_kept(self, store):
        id = "".join(chr(0x4E00 + i) for i in range(st.MAX_ID))  # 3 bytes each, and nothing to compress
        who = replace(ANA, issuer=id, subject=id)
        store.keep_report_state(who, id, "{}")
        store.keep_preferences(who, Preferences(id))
        assert store.report_state(who, id) == "{}" and store.preferences(who).last_report == id

    def test_a_name_that_cannot_be_kept_is_cleaned(self, store):
        odd = replace(ANA, email="a\ud800b", name="\ud800")
        store.visit(odd)
        assert store.save_dashboard(odd, dashboard("a\ud800b")).entry.name == "a b"
        assert store.dashboards(odd)[0].owner == "a b"

    # --- report states
    def test_past_the_limit_the_state_changed_longest_ago_goes(self, store, monkeypatch):
        monkeypatch.setattr(st, "MAX_STATES", 2)
        store.keep_report_state(BEN, "a", "{}")
        for report in ("a", "b", "a", "c"):
            store.keep_report_state(ANA, report, "{}")
        assert [store.report_state(ANA, r) for r in "abc"] == ["{}", None, "{}"]
        assert store.report_state(BEN, "a") == "{}"

    def test_a_report_state_comes_back_as_it_was_kept(self, store):
        state = '{"z": 1, "a": "\\u0000 é 😀",  "z2": 1.50}'
        store.keep_report_state(ANA, "finance/sales", state)
        assert store.report_state(ANA, "finance/sales") == state
        assert store.report_state(ANA, "sales") is None and store.report_state(BEN, "finance/sales") is None
        store.keep_report_state(ANA, "finance/sales", "{}")
        assert store.report_state(ANA, "finance/sales") == "{}"
        store.keep_report_state(ANA, "finance/sales", None)
        assert store.report_state(ANA, "finance/sales") is None
        store.keep_report_state(ANA, "finance/sales", None)

    @pytest.mark.parametrize("report, state", [
        ("sales", "not json"), ("sales", "[1]"), ("sales", '"\udc00"'), ("sales", ""), ("sales", '{"a": NaN}'),
        ("sales", '{"a": ' + "[" * 100_000 + "}"), ("", "{}"), ("a\x00b", "{}"),
        ("sales", json.dumps({"a": "x" * st.MAX_DOCUMENT}))])
    def test_a_state_that_cannot_be_kept_is_refused(self, store, report, state):
        with pytest.raises(Refused):
            store.keep_report_state(ANA, report, state)
        assert store.report_state(ANA, "sales") is None

    # --- dashboards
    def test_a_dashboard_is_its_owner_s_until_shared(self, store):
        store.visit(ANA)
        doc = dashboard("Sales", "sales", "stock", "sales")
        made = store.save_dashboard(ANA, doc)
        e = made.entry
        assert made.doc == doc
        assert (e.name, e.mine, e.owner, e.shared, e.version, e.reports, e.updated_by) == (
            "Sales", True, "ana@example.com", False, 1, ("sales", "stock"), "ana@example.com")
        assert store.dashboard(ANA, e.id) == made and store.dashboards(ANA) == [e]
        for other in (BEN, ADA):  # an admin neither: they never see someone's own
            assert store.dashboards(other) == []
            with pytest.raises(Missing):
                store.dashboard(other, e.id)
            with pytest.raises(Missing):  # it does not say that it exists
                store.save_dashboard(other, doc, e.id, 1)
            with pytest.raises(Missing):
                store.share(other, e.id, True, 1)
            with pytest.raises(Missing):
                store.delete_dashboard(other, e.id, 1)
        shared = store.share(ANA, e.id, True, 1)
        assert shared.entry.shared and shared.entry.version == 2 and shared.doc == doc
        [seen] = store.dashboards(BEN)
        assert seen == replace(shared.entry, mine=False)
        assert store.dashboard(BEN, e.id).doc == doc
        store.share(ANA, e.id, False, 2)
        assert store.dashboards(BEN) == []

    def test_the_list_is_by_name(self, store):
        for name in ("beta", "Alpha", "gamma"):
            store.save_dashboard(ANA, dashboard(name))
        assert [e.name for e in store.dashboards(ANA)] == ["Alpha", "beta", "gamma"]

    @pytest.mark.parametrize("id", ["", "x", "../..", "'; DROP TABLE yamlboard_people; --",
                                    "00000000-0000-0000-0000-000000000000", None])
    def test_no_such_dashboard(self, store, id):
        with pytest.raises(Missing):
            store.dashboard(ANA, id)
        if id is not None:
            with pytest.raises(Missing):
                store.save_dashboard(ANA, dashboard(), id, 1)

    def test_a_save_over_a_newer_version_writes_nothing(self, store):
        e = store.save_dashboard(ANA, dashboard("One")).entry
        assert store.save_dashboard(ANA, dashboard("Two", "stock"), e.id, 1).entry.version == 2
        for late in (lambda: store.save_dashboard(ANA, dashboard("Three"), e.id, 1),
                     lambda: store.save_dashboard(ANA, dashboard("Three"), e.id),
                     lambda: store.share(ANA, e.id, True, 1), lambda: store.delete_dashboard(ANA, e.id, 1)):
            with pytest.raises(Conflict):
                late()
        now = store.dashboard(ANA, e.id)
        assert (now.entry.name, now.entry.reports, now.entry.shared, now.entry.version) == ("Two", ("stock",), False, 2)
        store.delete_dashboard(ANA, e.id, 2)
        assert store.dashboards(ANA) == []

    def test_rights_are_checked_by_the_store(self, store):
        store.visit(ANA)
        e = store.save_dashboard(ANA, dashboard()).entry
        store.share(ANA, e.id, True, 1)
        for who in (BEN, CLEO):  # another's shared dashboard: a copy only
            for action in (lambda w: store.save_dashboard(w, dashboard("Mine"), e.id, 2),
                           lambda w: store.share(w, e.id, False, 2), lambda w: store.delete_dashboard(w, e.id, 2)):
                with pytest.raises(Refused, match="profile"):
                    action(who)
        own = store.save_dashboard(BEN, dashboard("Ben's")).entry  # a reader builds, and does not share
        with pytest.raises(Refused, match=r"profile \(reader\) does not let you share"):
            store.share(BEN, own.id, True, 1)
        store.visit(ADA)
        changed = store.save_dashboard(ADA, dashboard("Tidied"), e.id, 2).entry
        assert (changed.mine, changed.owner, changed.updated_by) == (False, "ana@example.com", "ada@example.com")
        assert not store.share(ADA, e.id, False, 3).entry.shared  # she gave up seeing it
        assert store.dashboards(ADA) == []

    def test_an_editor_made_a_reader_only_takes_theirs_back(self, store):
        e = store.save_dashboard(ANA, dashboard()).entry
        store.share(ANA, e.id, True, 1)
        now = replace(ANA, profile=Profile.READER)
        with pytest.raises(Refused):
            store.save_dashboard(now, dashboard("Again"), e.id, 2)
        assert not store.share(now, e.id, False, 2).entry.shared
        store.save_dashboard(now, dashboard("Again"), e.id, 3)

    @pytest.mark.parametrize("doc", [
        "no", "{}", '{"yamlboard_dashboard": 1}', '{"yamlboard_dashboard": 1, "cells": [{"view": "views/a.json"}]}',
        '{"yamlboard_dashboard": 1, "cells": [{"report": "sales", "view": "views/a.json"}]}',
        '{"yamlboard_dashboard": 1, "cells": [{"report": "a\\u0000"}]}', '{"yamlboard_dashboard": 1, "cells": [1]}'])
    def test_a_document_that_is_no_dashboard_is_refused(self, store, doc):
        with pytest.raises(Refused):
            store.save_dashboard(ANA, doc)
        assert store.dashboards(ANA) == []

    def test_a_dashboard_has_a_name_of_one_line(self, store):
        assert store.save_dashboard(ANA, dashboard("  a\x00\n b ")).entry.name == "a b"
        assert store.save_dashboard(ANA, dashboard("")).entry.name == "Dashboard"
        assert len(store.save_dashboard(ANA, dashboard("x" * 999)).entry.name) == st.MAX_NAME

    def test_limits(self, store, monkeypatch):
        monkeypatch.setattr(st, "MAX_DASHBOARDS", 2)
        monkeypatch.setattr(st, "MAX_ITEMS", 1)
        first = store.save_dashboard(ANA, dashboard()).entry
        store.save_dashboard(ANA, dashboard())
        with pytest.raises(Refused, match="2 dashboards"):
            store.save_dashboard(ANA, dashboard())
        store.save_dashboard(ANA, dashboard("Still"), first.id, 1)
        store.save_dashboard(BEN, dashboard())
        store.add_item(ANA, cell())
        with pytest.raises(Refused, match="1 charts"):
            store.add_item(ANA, cell())

    # --- the worklist
    def test_the_worklist_is_a_person_s_the_oldest_first(self, store):
        first, second = store.add_item(ANA, cell()), store.add_item(ANA, cell("stock", ""))
        assert (first.report, first.title, first.cell) == ("sales", "Orders", cell())
        assert second.title == "stock"  # no title: the report's id
        assert store.worklist(ANA) == [first, second] and store.worklist(BEN) == []
        store.remove_item(BEN, first.id)
        store.remove_item(ANA, "not an id")
        assert store.worklist(ANA) == [first, second]
        store.remove_item(ANA, first.id.upper())  # an id is a UUID, however written
        store.remove_item(ANA, first.id)
        assert store.worklist(ANA) == [second]
        with pytest.raises(Refused):
            store.add_item(ANA, '{"title": "of nothing"}')

    def test_what_is_placed_leaves_the_worklist_with_the_save_only(self, store):
        a, b, c = (store.add_item(ANA, cell(title=t)) for t in "abc")
        other = store.add_item(BEN, cell())
        e = store.save_dashboard(ANA, dashboard(), placed=[a.id, other.id, "not an id"]).entry
        assert store.worklist(ANA) == [b, c] and store.worklist(BEN) == [other]
        with pytest.raises(Conflict):
            store.save_dashboard(ANA, dashboard(), e.id, 7, placed=[b.id])
        assert store.worklist(ANA) == [b, c]
        store.save_dashboard(ANA, dashboard(), e.id, 1, placed=[b.id.upper()])
        assert store.worklist(ANA) == [c]

    # --- forgetting
    def test_forget_keeps_the_shared_dashboards_without_an_owner(self, store):
        store.keep_report_state(ANA, "sales", "{}")
        store.keep_report_state(BEN, "sales", "{}")
        store.keep_preferences(ANA, Preferences("sales"))
        store.add_item(ANA, cell())
        store.save_dashboard(ANA, dashboard("Own"))
        e = store.save_dashboard(ANA, dashboard("Shared")).entry
        store.share(ANA, e.id, True, 1)
        store.forget(ANA)
        assert store.report_state(ANA, "sales") is None and store.preferences(ANA) == Preferences()
        assert store.worklist(ANA) == [] and store.report_state(BEN, "sales") == "{}"
        [left] = store.dashboards(ANA)  # back, they are someone new: it is not theirs any more
        assert (left.id, left.mine, left.owner, left.updated_by) == (e.id, False, "", "")
        with pytest.raises(Refused):
            store.delete_dashboard(ANA, e.id, 2)
        with pytest.raises(Refused):  # nobody could open it again
            store.share(ADA, e.id, False, 2)
        store.delete_dashboard(ADA, e.id, 2)

    def test_forget_the_shared_ones_too(self, store):
        e = store.save_dashboard(ANA, dashboard()).entry
        store.share(ANA, e.id, True, 1)
        store.forget(ANA, shared_too=True)
        assert store.dashboards(ADA) == []
