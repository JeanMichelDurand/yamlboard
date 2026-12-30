"""Alerts that people set on the board, for themselves: what is kept, whose rights they are checked with, and
``yamlboard alert`` on a real PostgreSQL (YAMLBOARD_TEST_PG_URL) with a fake SMTP server."""

import json
from datetime import timedelta

import duckdb
import pytest
import yaml

from tests.test_send import (  # noqa: F401 — fixtures
    ISSUER,
    NOW,
    address,
    body,
    folder,
    person,
    pg,
    smtp,
    to,
    world,
)
from yamlboard import alerts, board, reader_alerts, times
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.engine import Workspace
from yamlboard.schema import Alert
from yamlboard.store import Person, Refused

SUM = {"field": "amount", "aggregation": "sum"}


def doc(filters=(), **raw) -> str:
    raw = {"name": "Mine", "measure": SUM, "when": {"above": 100}, "notify": ["you"]} | raw
    return reader_alerts.dump(Alert.model_validate(raw), filters)


def report(folder, id="sales"):  # noqa: F811
    return Workspace.open(folder).reports[id]


# --- what is kept ------------------------------------------------------------------------------------------------

def test_an_alert_and_its_filters_come_back(folder):  # noqa: F811
    kept = doc([q.Filter("region", "in", ("North",))], period="yesterday", date="day", remind="1d", by="shop")
    alert, asker = reader_alerts.load(report(folder), kept, None)
    assert (alert.name, alert.when.above, alert.period, alert.by, alert.remind) == ("Mine", 100, "yesterday", "shop", 86400)
    assert asker.filters == (q.Filter("region", "in", ("North",)),) and "notify" not in json.loads(kept)
    assert reader_alerts.described(alert, report(folder)) == "Sum of amount above 100, yesterday, by shop"


@pytest.mark.parametrize("raw, filters, said", [
    ({"measure": {"field": "amount", "aggregation": "max"}}, (), "amount"),
    ({}, [q.Filter("shop", "in", ("Shop 01",))], "shop"),  # not filterable: without it, all the shops would be watched
    ({"by": "amount"}, (), "amount"),
    ({"when": {"change": {"above": 10}}}, (), "period"),
])
def test_what_the_report_does_not_allow_is_refused(folder, raw, filters, said):  # noqa: F811
    with pytest.raises(ValueError, match=said):
        reader_alerts.load(report(folder), doc(filters, **raw), None)


def test_a_report_with_row_level_security_is_checked_with_the_person_s_values(folder):  # noqa: F811
    ws = Workspace.open(folder)
    r = ws.reports["mine"]
    for values, expected in ((("North",), "8010"), (("South",), "8100"), ((), "0")):
        alert, asker = reader_alerts.load(r, doc(), {"regions": values, "email": ()})
        [reading] = alerts.evaluate(r, alert, ws.url(r), {}, asker).values()
        assert reading.value == expected
    with pytest.raises(ValueError, match="regions"):
        reader_alerts.load(r, doc(), None)  # nobody: refused, not all the rows


def test_the_period_of_the_alert_replaces_a_filter_on_its_date(folder, monkeypatch):  # noqa: F811
    monkeypatch.setenv(times.TODAY_VAR, "2026-02-01")
    ws = Workspace.open(folder)
    r = ws.reports["sales"]
    alert, asker = reader_alerts.load(r, doc([q.Filter("day", "period", ("last_7_days",)), q.Filter("region", "in", ("North",))],
                                             period="last_month"), None)
    [reading] = alerts.evaluate(r, alert, ws.url(r), {}, asker).values()
    assert reading.value == "1920"  # January, North: as the dashboard's table by month says


# --- `yamlboard alert` ---------------------------------------------------------------------------------------------

class Alerts:
    def __init__(self, w):
        from yamlboard.reader_alerts_pg import PostgresAlerts

        self.w, self.kept = w, PostgresAlerts(w.store)

    def run(self, *options) -> int:
        return main(["alert", str(self.w.folder), "--state", str(self.w.folder.parent / "state.json"), *options])

    def rows(self, sql) -> None:
        with duckdb.connect(str(self.w.folder.parent / "shop.duckdb")) as con:
            con.execute(sql)


@pytest.fixture
def mine(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(times, "now", lambda: world.now.replace(second=0))
    return Alerts(world)


@pg
def test_each_one_is_told_of_their_own_rows_once(mine, world, smtp, capsys):  # noqa: F811
    ana, ben = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    for who in (ana, ben):
        mine.kept.add(who, "mine", "Too much", doc([q.Filter("region", "in", ("North", "South"))], by="region"))
    assert mine.run() == 0 and to(smtp) == ["ana@example.com", "ben@example.com"]
    first, second = map(body, smtp.sent)
    assert "region: North: 8010" in first and "region: South: 8100" in first
    assert "region: North: 8010" in second and "8100" not in second
    assert "Limit: above 100" in second and "Filters: region: North, South" in second
    assert "https://board.example.com/?report=mine" in second and "reader" not in second
    assert smtp.sent[0]["Subject"] == "Too much"
    assert mine.run() == 0 and len(smtp.sent) == 2
    assert [a.told != {} for a in mine.kept.mine(ben)] == [True]


@pg
def test_it_starts_again_after_it_ended_and_reminds(mine, world, smtp):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "sales", "Rows", doc(measure={"field": "*"}, when={"above": 180}, remind="1d"))
    assert mine.run() == 0 and not smtp.sent
    mine.rows("INSERT INTO sale VALUES ('North', 'Shop 01', DATE '2026-03-01', 1)")
    assert mine.run() == 0 and len(smtp.sent) == 1 and "181" in body(smtp.sent[0])
    world.now += timedelta(days=1)
    assert mine.run() == 0 and len(smtp.sent) == 2 and "still on" in body(smtp.sent[1])
    mine.rows("DELETE FROM sale WHERE amount = 1 AND day = DATE '2026-03-01'")
    assert mine.run() == 0 and len(smtp.sent) == 2 and mine.kept.mine(ana)[0].told == {}  # nothing when it ends
    mine.rows("INSERT INTO sale VALUES ('North', 'Shop 01', DATE '2026-03-01', 1)")
    assert mine.run() == 0 and len(smtp.sent) == 3
    for _ in range(5):
        world.now += timedelta(days=1)
        mine.run()
    assert len(smtp.sent) == 3 + alerts.MAX_REMINDERS


@pg
def test_who_cannot_be_computed_for_is_not_checked(mine, world, smtp, capsys):  # noqa: F811
    world.now = NOW - timedelta(days=31)
    old = world.sign_in(person("old", "g-all"))
    world.now = NOW
    ana, ben = world.sign_in(person("ana", "g-pay")), world.sign_in(person("ben"))
    for who, id in ((old, "sales"), (ana, "pay"), (ben, "pay"), (ben, "gone")):
        mine.kept.add(who, id, "A", doc())
    assert mine.run() == 0 and to(smtp) == ["ana@example.com"]
    out = capsys.readouterr().out
    assert "old@example.com): has not signed in for 30 days" in out and out.count("skip ") == 3
    rules = yaml.safe_load((world.folder / "access.yml").read_text())
    rules["allow"] = {"domains": ["elsewhere.com"]}
    (world.folder / "access.yml").write_text(yaml.safe_dump(rules))
    mine.kept.add(ana, "sales", "B", doc())
    assert mine.run() == 0 and len(smtp.sent) == 1


@pg
def test_a_filter_the_report_no_longer_allows_stops_the_alert(mine, world, smtp, capsys):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "sales", "North", doc([q.Filter("region", "in", ("North",))]))
    raw = yaml.safe_load((world.folder / "sales.yml").read_text())
    raw["result_columns"][0]["filterable"] = False
    (world.folder / "sales.yml").write_text(yaml.safe_dump(raw))
    assert mine.run() == 1 and not smtp.sent and "region" in capsys.readouterr().err


@pg
def test_a_message_that_fails_is_sent_at_the_next_check(mine, world, smtp):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "sales", "A", doc())
    smtp.down = True
    assert mine.run() == 3 and mine.kept.mine(ana)[0].told == {}
    smtp.down = False
    assert mine.run() == 0 and mine.run() == 0 and len(smtp.sent) == 1


@pg
def test_two_runs_at_once_and_a_deleted_one(mine, world, smtp):  # noqa: F811
    from yamlboard.reader_alerts_pg import PostgresAlerts

    ana, ben = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    a = mine.kept.add(ana, "sales", "A", doc())
    other = PostgresAlerts(world.store)
    assert mine.kept.claim(a) and not other.claim(a)
    assert mine.run() == 0 and not smtp.sent
    mine.kept.tell(a, {"null": {"since": "2026-12-30T09:30:00", "sent": "2026-12-30T09:30:00", "period": ""}})
    assert not other.claim(a)  # read before the first run told Ana
    assert mine.run() == 0 and not smtp.sent
    mine.kept.remove(ben, a.id)
    assert mine.kept.mine(ana)
    [now] = mine.kept.mine(ana)
    mine.kept.remove(ana, a.id)
    assert not other.claim(now) and mine.kept.mine(ana) == []


@pg
def test_trying_it_and_the_limits(mine, world, smtp, monkeypatch, capsys):  # noqa: F811
    ana, ben = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    mine.kept.add(ana, "sales", "A", doc())
    mine.kept.add(ben, "sales", "B", doc())
    assert mine.run("--dry-run") == 0 and not smtp.sent and "would send to ben@example.com: B" in capsys.readouterr().out
    assert mine.run("--send-people-to", "me@test.example.org") == 0 and to(smtp) == ["me@test.example.org"] * 2
    assert smtp.sent[0]["Subject"] == "[test for ana@example.com] A"
    channels = (world.folder / "channels.yml").read_text()
    (world.folder / "channels.yml").write_text(channels.replace("- example.com", "- example.com\n    max_people: 1", 1))
    assert mine.run() == 3 and len(smtp.sent) == 2
    assert mine.run("--select", "pay") == 0
    monkeypatch.setattr(reader_alerts, "MAX_ALERTS", 1)
    with pytest.raises(Refused, match="You have 1 alerts"):
        mine.kept.add(ana, "sales", "C", doc())
    world.store.forget(ana)
    assert [a.name for a in mine.kept.everything()] == ["B"]


@pg
def test_without_people_or_without_the_storage_nothing_changes(mine, world, smtp, monkeypatch, capsys):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "sales", "A", doc())
    path = world.folder / "channels.yml"
    channels = path.read_text()
    path.write_text(channels.replace("people: mail\n", ""))
    assert mine.run() == 0 and not smtp.sent
    path.write_text(channels)
    monkeypatch.delenv("YAMLBOARD_STORE")
    assert mine.run() == 0 and not smtp.sent
    assert mine.run("--store", "postgresql://nobody@127.0.0.1:1/x") == 1
    assert "the storage" in capsys.readouterr().err
    assert mine.run("--store", "") == 1


# --- the page ------------------------------------------------------------------------------------------------------

@pg
def test_the_page_sets_and_deletes_one(mine, world, smtp, monkeypatch):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(world.folder))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "missing_auth_packages", list)
    monkeypatch.setattr(board, "storage", lambda: world.store if board.person().known else None)
    for cached in (board._access, board._workspace, board._channels):
        cached.clear()
    iat = int((NOW - type(NOW)(1970, 1, 1)).total_seconds())
    monkeypatch.setattr(board, "claims", lambda: person("ben", iat=iat))
    at = AppTest.from_file(str(board.__file__).replace("board.py", "app.py"), default_timeout=60)
    at.query_params["report"] = "Mine"
    at.run()
    assert not at.exception
    at.button(key="alert:add").click().run()
    assert "give the limit" in at.error[0].value
    at.session_state["mine:filters"] = [q.Filter("region", "in", ("North",))]
    at.selectbox(key="alert:measure").set_value("sum_amount").run()
    at.number_input(key="alert:limit").set_value(5).run()
    at.button(key="alert:add").click().run()
    assert not at.exception and at.success
    [a] = mine.kept.mine(Person(ISSUER, "ben"))
    assert a.name == "Sum of amount above 5" and json.loads(a.doc)["filters"][0]["values"] == ["North"]
    assert mine.run() == 0 and "- Sum of amount: 8010" in body(smtp.sent[0])
    at.selectbox(key="alert:when").set_value("up").run()
    assert at.selectbox(key="alert:period").value == "yesterday"  # its date has no hours
    at.button(key=f"alert:delete:{a.id}").click().run()
    assert not at.exception and mine.kept.mine(Person(ISSUER, "ben")) == []
