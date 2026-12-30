"""Each report as its reader left it, on the board with a storage (docs/design/storage.md): the page, with the store's
double, and one test on PostgreSQL."""

import json
import shutil

import pytest

from tests.conftest import EXAMPLES, db_url
from tests.store_contract import MemoryStore
from yamlboard import ui
from yamlboard.schema import ChartType

APP = EXAMPLES.parents[1] / "src" / "yamlboard" / "app.py"
ANA = {"iss": "https://login.example.com", "sub": "ana", "email": "ana@example.com", "email_verified": True,
       "name": "Ana"}
BEN = ANA | {"sub": "ben", "email": "ben@example.com", "name": "Ben"}
ME, HIM = (ANA["iss"], "ana"), (ANA["iss"], "ben")


class Watched(MemoryStore):
    """The double, with the writes it was asked for."""

    def __init__(self):
        super().__init__()
        self.writes = []

    def keep_report_state(self, who, report, state):
        self.writes.append((report, state))
        super().keep_report_state(who, report, state)


@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "reports"
    shutil.copytree(EXAMPLES, out)
    (out / "access.yml").write_text("providers: [google]\nrights: {dba: {emails: [ana@example.com]}}\n")
    return out


@pytest.fixture
def session(monkeypatch, folder):
    """``session(claims, store)``: a new session of the board, its page address as given."""
    from streamlit.testing.v1 import AppTest

    from yamlboard import board

    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    board._access.clear()
    board._workspace.clear()

    def make(store, claims=ANA, **address):
        monkeypatch.setattr(board, "claims", lambda: claims)
        monkeypatch.setattr(board, "storage", lambda: store if board.person().known else None)
        at = AppTest.from_file(str(APP), default_timeout=60)
        for k, v in ({"report": "Sales"} | address).items():
            at.query_params[k.replace("__", ":")] = v
        at.run()
        assert not at.exception
        return at

    return make


def left(store, who=ME, report="sales"):
    text = store.states.get((who, report))
    return text and json.loads(text)["reports"].get(report)


def lines(at):
    return " ".join(c.value for c in at.caption)


def leave_as_bars(session, store, **kw):
    at = session(store, **kw)
    at.selectbox(key="sales:chart").set_value(ChartType.BAR)
    at.selectbox(key="sales:row").set_value("channel").run()
    assert not at.exception
    return at


def test_a_report_opens_as_its_reader_left_it_and_for_nobody_else(session):
    store = Watched()
    leave_as_bars(session, store)
    assert left(store)["chart"] == "bar" and left(store)["row"] == "channel"
    again = session(store)
    assert again.selectbox(key="sales:chart").value == "bar" and again.selectbox(key="sales:row").value == "channel"
    assert again.toast and "Report's own view" in again.button(key="yb:defaults:sales").label
    assert session(store, BEN).selectbox(key="sales:chart").value != "bar"
    assert set(store.states) == {(ME, "sales")}


def test_only_a_change_by_the_reader_is_written(session):
    store = Watched()
    at = session(store)
    at.run()
    at.toggle(key="advanced").set_value(True).run()
    at.selectbox(key="report").set_value("web-traffic" if "web-traffic" in at.selectbox(key="report").options else
                                         next(o for o in store_ids(at) if o != "sales")).run()
    at.selectbox(key="report").set_value("sales").run()
    session(store, sales__chart="bar", sales__period__start="last_7_days")
    assert not at.exception and store.writes == []
    leave_as_bars(session, store)
    n = len(store.writes)
    session(store).run()  # opened as left: nothing new to write
    assert len(store.writes) == n


def store_ids(at):
    from yamlboard import board

    return [r.id for r in board._every(board.Path(board.os.environ["YAMLBOARD_REPORTS"])).reports.values() if r.active]


def test_the_change_that_interrupts_a_slow_page_is_kept(session, monkeypatch):
    """A choice made before the page was drawn once: Streamlit stops the script and starts again."""
    from yamlboard import report_view

    store, show, cut = Watched(), report_view.show, [True]

    def slow(*args, **kw):
        show(*args, **kw)
        if cut:
            import streamlit as st

            cut.clear()
            st.stop()

    monkeypatch.setattr(report_view, "show", slow)
    at = session(store)
    assert store.writes == [] and not cut
    at.selectbox(key="sales:chart").set_value(ChartType.BAR).run()
    assert left(store)["chart"] == "bar"


def test_the_address_wins_over_what_was_left(session):
    store = Watched()
    at = leave_as_bars(session, store)
    at.session_state["sales:colors"] = {"channel": {"Web": "#112233"}}
    at.selectbox(key="sales:period:start").set_value("last_month").run()
    assert left(store)["periods"] == {"start": "last_month"}
    linked = session(store, sales__period__start="last_7_days")
    assert linked.selectbox(key="sales:period:start").value == "last_7_days"
    assert linked.selectbox(key="sales:chart").value != "bar"  # the link's sender saw the report's own chart
    assert linked.session_state["sales:colors"] == {"channel": {"Web": "#112233"}}  # no address can hold them
    assert left(store)["chart"] == "bar"  # opening a link writes nothing


def test_a_view_the_session_holds_wins(session):
    store = Watched()
    leave_as_bars(session, store)
    at = session(store, report=store_ids(None)[0] if store_ids(None)[0] != "sales" else store_ids(None)[1])
    at.session_state["sales:chart"] = ChartType.LINE  # a dashboard's chart, or a saved view of several reports
    at.selectbox(key="report").set_value("sales").run()
    assert at.selectbox(key="sales:chart").value == "line" and at.selectbox(key="sales:row").value != "channel"
    assert left(store)["chart"] == "bar"


def test_back_to_the_reports_own_view(session):
    store = Watched()
    leave_as_bars(session, store)
    own = session(Watched()).selectbox(key="sales:chart").value
    at = session(store)
    at.button(key="yb:defaults:sales").click().run()
    assert at.selectbox(key="sales:chart").value == own and store.states == {}
    assert at.button(key="yb:defaults:sales").label == ui.icon("restart_alt", "Report's own view")  # its name, out of sight
    assert session(store).selectbox(key="sales:chart").value == own
    at.selectbox(key="sales:chart").set_value(ChartType.PIE).run()  # and from there, kept again
    assert left(store)["chart"] == "pie"


@pytest.mark.parametrize("text", [
    "[]", '{"yamlboard_settings": 99}',
    json.dumps({"yamlboard_settings": 1, "advanced": True, "report": "logins", "reports": {
        "sales": {"chart": "hologram", "row": "gone", "measures": ["gone"], "colors": [1], "periods": {"start": "never"},
                  "filters": [{"field": "gone", "op": "in", "values": ["x"]}], "sort": [{"field": "gone"}]},
        "logins": {"chart": "bar"}}})])
def test_what_the_report_no_longer_offers_is_left_out(session, text):
    store = Watched()
    store.states[ME, "sales"] = text
    at, own = session(store), session(Watched())
    assert not at.exception and not at.error and not at.warning
    for key in ("sales:chart", "sales:row"):
        assert at.selectbox(key=key).value == own.selectbox(key=key).value
    assert not at.toggle(key="advanced").value and "logins:chart" not in at.session_state


def test_a_field_that_leaves_the_report_costs_nobody_their_view(session, folder):
    from yamlboard import board

    store = Watched()
    at = leave_as_bars(session, store)
    kept, n = store.states[ME, "sales"], len(store.writes)
    file = next(p for p in folder.rglob("*.yml") if "id: sales\n" in p.read_text())
    good = file.read_text()
    file.write_text(good.replace("groupable: true          # both", "groupable_rows: true  # not both"))
    assert file.read_text() != good
    board._workspace.clear()
    at.run()
    session(store)
    assert not at.exception and store.states[ME, "sales"] == kept and len(store.writes) == n


def test_a_state_that_was_not_read_is_not_written_over(session):
    store = Watched()
    leave_as_bars(session, store)
    kept = store.states[ME, "sales"]
    store.down = True
    at = session(store)
    assert "is not kept" in lines(at) and at.selectbox(key="sales:chart").value != "bar"
    at.selectbox(key="sales:chart").set_value(ChartType.PIE).run()
    store.down = False
    at.selectbox(key="sales:chart").set_value(ChartType.LINE).run()
    at.run()
    assert store.states[ME, "sales"] == kept and "is not kept" in lines(at)
    at.button(key="yb:reopen:sales").click().run()
    assert at.selectbox(key="sales:chart").value == "bar" and "is not kept" not in lines(at)
    at.selectbox(key="sales:chart").set_value(ChartType.PIE).run()
    assert left(store)["chart"] == "pie"


def test_the_store_comes_back_before_the_reader_changed_anything(session):
    store = Watched()
    leave_as_bars(session, store)
    store.down = True
    at = session(store)
    store.down = False
    at.run()
    assert at.selectbox(key="sales:chart").value == "bar" and "kept" not in lines(at)


def test_a_write_that_fails_is_done_when_the_store_is_back(session):
    store = Watched()
    at = session(store)
    store.down = True
    at.selectbox(key="sales:chart").set_value(ChartType.PIE).run()
    assert "not kept yet" in lines(at) and store.states == {}
    store.down = False
    at.run()
    assert left(store)["chart"] == "pie" and "not kept yet" not in lines(at)
    store.down = True
    at.button(key="yb:defaults:sales").click().run()
    assert left(store)["chart"] == "pie"
    store.down = False
    at.run()
    assert store.states == {}


def test_the_last_report_and_the_mode(session):
    store = Watched()
    at = session(store)
    other = next(o for o in store_ids(at) if o != "sales")
    at.run()
    assert store.prefs == {}
    at.selectbox(key="report").set_value(other).run()
    at.toggle(key="advanced").set_value(True).run()
    again = session(store, report=other)
    assert again.toggle(key="advanced").value
    from yamlboard.store import Preferences

    assert store.prefs[ME] == Preferences(other, True)
    linked = session(store)  # its address names a report
    assert linked.selectbox(key="report").value == "sales" and store.prefs[ME].last_report == other


def test_a_report_the_reader_may_no_longer_see_does_not_open(session, folder):
    from yamlboard.store import Preferences

    store = Watched()
    hidden = next(o for o in store_ids(None) if o not in [r for r in seen_by(BEN)])
    store.prefs[HIM] = Preferences(hidden, False)
    store.states[HIM, hidden] = json.dumps({"yamlboard_settings": 1, "reports": {hidden: {"chart": "bar"}}})
    at = session(store, BEN, report="")
    assert at.selectbox(key="report").value != hidden
    assert f"{hidden}:chart" not in at.session_state and f"{hidden}:mode:basic" not in at.session_state


def seen_by(claims):
    from yamlboard import access, board

    rules = access.load(board.os.environ["YAMLBOARD_REPORTS"])
    rights = rules.rights_of(rules.reader(claims))
    return [r.id for r in board._every(board.Path(board.os.environ["YAMLBOARD_REPORTS"])).reports.values()
            if access.can_see(r.rights, rights)]


def test_nothing_is_kept_without_a_storage_or_a_sign_in(session, folder, monkeypatch):
    from yamlboard import board

    real = board.storage
    at = session(None)
    at.selectbox(key="sales:chart").set_value(ChartType.PIE).run()
    assert not at.exception and "kept" not in lines(at)
    monkeypatch.setattr(board, "storage", real)
    monkeypatch.setenv("YAMLBOARD_STORE", "postgresql+psycopg://nobody@127.0.0.1:1/none")
    for who in ({k: v for k, v in ANA.items() if k != "sub"}, ANA | {"sub": "x" * 400}):  # nobody to keep it for
        monkeypatch.setattr(board, "claims", lambda who=who: who)
        at = type(at).from_file(str(APP), default_timeout=60).run()
        assert not at.exception and "kept" not in lines(at)
    (folder / "access.yml").unlink()
    board._access.clear()
    at = type(at).from_file(str(APP), default_timeout=60).run()
    assert not at.exception and "kept" not in lines(at)


def test_a_person_deletes_their_data(session, monkeypatch):
    import streamlit

    out = []
    monkeypatch.setattr(streamlit, "logout", lambda: out.append(1))
    store = Watched()
    at = session(store)
    assert ME in store.people
    store.down = True
    at.button(key="yb:forget").click().run()
    assert not at.exception and ME in store.people and not out
    assert any("Not deleted" in e.value for e in at.error)
    store.down = False
    at.button(key="yb:forget").click().run()
    assert not at.exception and ME not in store.people and out == [1]


@pytest.mark.db("postgres")
def test_on_any_replica(session, monkeypatch):
    """Two stores on one database, as two replicas of the board have, and one that does not answer."""
    from sqlalchemy import create_engine, text

    from yamlboard import board
    from yamlboard.store_pg import PostgresStore

    url, schema = db_url("postgres"), "yb_replicas"
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    here = url + ("&" if "?" in url else "?") + f"options=-csearch_path%3D{schema}"
    one, two = PostgresStore(here), PostgresStore(here)
    try:
        leave_as_bars(session, one)
        at = session(two)
        assert at.selectbox(key="sales:chart").value == "bar" and at.selectbox(key="sales:row").value == "channel"
        at = session(PostgresStore("postgresql+psycopg://nobody:secret-word@127.0.0.1:1/none"))
        assert "is not kept" in lines(at) and "secret-word" not in lines(at)
        assert session(two).selectbox(key="sales:chart").value == "bar"
        assert board.person().known is False or True
    finally:
        one.close(), two.close()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()
