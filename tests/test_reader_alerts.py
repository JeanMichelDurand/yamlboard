"""Alerts that people set on the board, for themselves: what is kept, whose rights they are checked with, and
``yamlboard alert`` on a real PostgreSQL (YAMLBOARD_TEST_PG_URL) with a fake SMTP server."""

import json
from datetime import timedelta

import duckdb
import pytest
import yaml

from tests.test_send import (  # noqa: F401 — fixtures
    FAILS,
    ISSUER,
    NOW,
    address,
    body,
    folder,
    own_log,
    person,
    pg,
    smtp,
    to,
    with_french,
    world,
)
from yamlboard import alerts, board, i18n, mailings_pg, reader_alerts, reader_alerts_run, times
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
    monkeypatch.setattr(times, "now", lambda zone=None: world.now.replace(second=0))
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
def test_it_is_told_in_the_reports_words_of_its_language(mine, world, smtp, monkeypatch):  # noqa: F811
    with_french(world.folder)
    monkeypatch.setenv(i18n.VAR, "fr")
    mine.kept.add(world.sign_in(person("ana", "g-all")), "mine", "Too much", doc(by="region"))
    assert mine.run() == 0
    assert "Région: North" in body(smtp.sent[0]) and "Les miennes" in body(smtp.sent[0])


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
    assert mine.run() == 0 and sorted(m["Subject"] for m in smtp.sent) == ["A", *["Not checked any more: A"] * 2]
    assert to(smtp).count("ben@example.com") == 2  # what stopped for good is said, but not to who is away
    out = capsys.readouterr().out
    assert "old@example.com): has not signed in for 30 days" in out and out.count("skip ") == 3
    rules = yaml.safe_load((world.folder / "access.yml").read_text())
    rules["allow"] = {"domains": ["elsewhere.com"]}
    (world.folder / "access.yml").write_text(yaml.safe_dump(rules))
    mine.kept.add(ana, "sales", "B", doc())
    assert mine.run() == 0 and len(smtp.sent) == 3


@pytest.fixture
def two(mine, world, smtp):  # noqa: F811
    """Dan left, and his address is a newcomer's: Dan's rows are not theirs. ``two(name, minutes)`` signs one in, that many
    minutes after noon."""
    noon = world.now

    def sign_in(name, minutes):
        world.now = noon + timedelta(minutes=minutes)
        who = world.sign_in(person(name, *(["g-all"] if name == "dan" else [])) | {"email": "Dan@example.com"})
        world.now = noon + timedelta(minutes=max(minutes, 60))
        return who

    def subjects():
        assert mine.run() == 0
        return [m["Subject"] for m in smtp.sent]

    sign_in.subjects = subjects
    sign_in.dan = sign_in("dan", 0)
    mine.kept.add(sign_in.dan, "mine", "Dan's", doc(by="region"))
    return sign_in


@pg
def test_an_address_that_passed_to_someone_else_gets_nothing(mine, world, two, smtp, capsys):  # noqa: F811
    mine.kept.add(new := two("dan2", 1), "sales", "New", doc())
    assert two.subjects() == ["New"] and "another account" in capsys.readouterr().out
    assert "another account" in mine.kept.mine(two.dan)[0].unchecked.why and not mine.kept.mine(new)[0].unchecked
    world.store.forget(new)  # the newcomer deletes what is kept of them: the address is still not Dan's
    assert two.subjects() == ["New"]
    mine.kept.add(two.dan, "mine", "Added since", doc(by="region"))  # in a browser still open
    two("dan", 0)
    assert two.subjects() == ["New"]
    two("dan", 61)  # he is the last to sign in with it: his again
    assert sorted(two.subjects()) == ["Added since", "Dan's", "New"] and "South: 8100" in body(smtp.sent[1])
    assert not mine.kept.mine(two.dan)[0].unchecked


@pg
def test_an_address_that_passes_twice_gets_nothing(world, two):  # noqa: F811
    two("dan2", 1)
    assert two.subjects() == []
    two("dan", 61)  # after that check, and before the next one the newcomer again
    world.store.forget(two("dan2", 62))
    assert two.subjects() == []


@pg
def test_an_address_that_passed_is_kept_from_its_first_account_when_its_rights_change(mine, world, two):  # noqa: F811
    new = two("dan2", 1)
    assert two.subjects() == []
    rules = world.folder / "access.yml"
    before = rules.read_text()
    rules.write_text(before.replace("example.com", "example.org"))
    mine.run()
    rules.write_text(before)
    world.store.forget(new)
    assert two.subjects() == []


@pg
def test_an_older_sign_in_noted_late_does_not_take_an_address(world, two):  # noqa: F811
    """The newcomer's browser was open since before Dan's last sign-in."""
    two("dan", 5)
    new = two("dan2", 1)
    assert two.subjects() == ["Dan's"]
    people = mailings_pg.PostgresMailings(world.store)
    assert people.passed(new) and not people.passed(two.dan) and people.known("dan@example.com").person.subject == two.dan.subject
    world.store.forget(two.dan)
    assert people.known("dan@example.com") is None


@pg
def test_an_address_that_passes_while_the_checks_run_gets_nothing(mine, world, two, monkeypatch, capsys):  # noqa: F811
    send = reader_alerts_run.Run.send

    def late(run, due):
        world.late = two("dan2", 61)
        send(run, due)

    with monkeypatch.context() as m:
        m.setattr(reader_alerts_run.Run, "send", late)
        assert two.subjects() == [] and "another account" in capsys.readouterr().out
    world.store.forget(world.late)
    assert two.subjects() == []


@pg
def test_an_alert_does_not_go_to_the_address_its_person_just_left(world, two, monkeypatch):  # noqa: F811
    send = reader_alerts_run.Run.send

    def late(run, due):
        world.now += timedelta(minutes=1)
        world.sign_in(person("dan", "g-all") | {"email": "dan.new@example.com"})
        two("dan2", 62)
        send(run, due)

    monkeypatch.setattr(reader_alerts_run.Run, "send", late)
    assert two.subjects() == []


@pg
def test_two_accounts_that_sign_in_in_the_same_second_do_not_both_lose_the_address(world, two):  # noqa: F811
    two("dan2", 0)
    two("dan", 0)  # his session opens the board again
    assert mailings_pg.PostgresMailings(world.store).known("dan@example.com").person.subject != two.dan.subject


def change(world, id, **more) -> str:  # noqa: F811
    """Change a report's file; its text before."""
    path = world.folder / f"{id}.yml"
    was = path.read_text()
    path.write_text(yaml.safe_dump(yaml.safe_load(was) | more))
    return was


def ops(smtp) -> list[str]:  # noqa: F811
    return [m["Subject"] for m in smtp.sent if m["To"] == "ops@example.com"]


def told(smtp) -> list[str]:  # noqa: F811
    return [m["Subject"] for m in smtp.sent if m["To"] != "ops@example.com"]


@pg
def test_a_filter_the_report_no_longer_allows_stops_the_alert(mine, world, smtp, capsys):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    a = mine.kept.add(ana, "sales", "Northern", doc([q.Filter("region", "in", ("North",))], when={"above": 10**9}))
    fields = yaml.safe_load((world.folder / "sales.yml").read_text())["result_columns"]
    was = change(world, "sales", result_columns=[fields[0] | {"filterable": False}, *fields[1:]])
    assert mine.run("--dry-run") == 1 and not smtp.sent and mine.kept.mine(ana) == [a]
    assert mine.run() == 1
    err = capsys.readouterr().err
    assert "does not allow its filter on region" in err and "'North'" not in err
    assert told(smtp) == ["Not checked any more: Northern"] and ops(smtp) == ["[yamlboard] Check failed: Sales"]
    for mail in smtp.sent:
        assert "'North'" not in body(mail) and "[" not in body(mail)
    [failed] = [body(m) for m in smtp.sent if m["To"] == "ops@example.com"]
    assert "1 alert that people set" in failed and "ana" not in failed and "Northern" not in failed and "region" not in failed
    [now] = mine.kept.mine(ana)
    assert now.unchecked.text() == "Not checked since 30 Dec 2026: the report does not allow its filter on region"
    world.now += timedelta(days=1)
    assert mine.run() == 1 and len(smtp.sent) == 2  # once, and since the first day
    assert mine.kept.mine(ana)[0].unchecked.since == now.unchecked.since
    (world.folder / "sales.yml").write_text(was)
    assert mine.run() == 0 and mine.kept.mine(ana)[0].unchecked is None
    assert ops(smtp)[1:] == ["[yamlboard] Check works again: Sales"] and len(told(smtp)) == 1
    change(world, "sales", result_columns=[f for f in fields if f["name"] != "amount"], view={})
    assert mine.run() == 1 and len(told(smtp)) == 2  # it stopped again: a new message
    assert "does not allow what it watches" in body(smtp.sent[-1]) or "does not allow what it watches" in body(smtp.sent[-2])


@pg
def test_a_report_they_may_no_longer_see_is_not_named(mine, world, smtp):  # noqa: F811
    ana = world.sign_in(person("ana", "g-pay"))
    mine.kept.add(ana, "pay", "Mine", doc(when={"above": 10**9}))
    assert mine.run() == 0 and not smtp.sent
    world.sign_in(person("ana"))
    assert mine.run() == 0 and mine.run() == 0 and to(smtp) == ["ana@example.com"]  # not a failure: `operations` is not told
    [mail] = smtp.sent
    assert mail["Subject"] == "Not checked any more: Mine" and "gone, or is not one you may see" in body(mail)
    assert "pay" not in mail.as_string().lower() and "amount" not in body(mail)
    world.sign_in(person("ana", "g-pay"))
    assert mine.run() == 0 and mine.kept.mine(ana)[0].unchecked is None and len(smtp.sent) == 1


@pg
def test_a_database_that_is_down_is_the_run_s_failure_only(mine, world, smtp):  # noqa: F811
    ana, ben = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    mine.kept.add(ana, "mine", "A", doc())
    mine.kept.add(ben, "sales", "B", doc())
    was = change(world, "mine", sql="SELECT * FROM gone WHERE region IN (:reader_regions)")
    assert mine.run() == 1 and told(smtp) == ["B"]  # the others are checked
    assert ops(smtp) == ["[yamlboard] Check failed: Mine"] and "could not be read" in mine.kept.mine(ana)[0].unchecked.why
    assert mine.run() == 1 and len(smtp.sent) == 2
    (world.folder / "mine.yml").write_text(was)
    assert mine.run() == 0 and told(smtp) == ["B", "A"]  # told at once, by the run that finds it works again
    assert ops(smtp)[1:] == ["[yamlboard] Check works again: Mine"]


@pg
def test_stopping_is_told_again_when_the_message_could_not_leave(mine, world, smtp):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "gone", "A", doc())
    smtp.down = True
    assert mine.run() == 3 and not mine.kept.mine(ana)[0].unchecked.mailed
    smtp.down = False
    assert mine.run() == 0 and mine.run() == 0 and told(smtp) == ["Not checked any more: A"]


@pg
@pytest.mark.parametrize("options", [(), ("--dry-run",), ("--send-people-to", "me@test.example.org")])
def test_a_row_level_value_is_not_in_the_output_of_a_check_that_fails(mine, world, smtp, capfd, own_log, options):  # noqa: F811
    change(world, "mine", sql=FAILS)
    mine.kept.add(world.sign_in(person("ben")), "mine", "A", doc())
    assert mine.run(*options) == 1
    said = "".join(capfd.readouterr())
    assert "FAIL   mine / A" in said and "North" not in said
    assert all("North" not in body(m) for m in smtp.sent)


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
@pytest.mark.parametrize("period", [{"period": "last_month", "date": "day"}, {}])
def test_a_region_they_lost_is_not_told_of_again(mine, world, smtp, monkeypatch, period):  # noqa: F811
    monkeypatch.setenv(times.TODAY_VAR, "2026-02-01")
    ben = world.sign_in(person("ben", "g-all"))
    mine.kept.add(ben, "mine", "Low", doc(when={"below": 10**6}, by="region", remind="1d", **period))
    assert mine.run() == 0 and "South" in body(smtp.sent[0])
    world.now += timedelta(hours=1)
    world.sign_in(person("ben"))  # North only
    monkeypatch.setenv(times.TODAY_VAR, "2026-03-01")
    world.now += timedelta(days=2)
    assert mine.run() == 0 and len(smtp.sent) == 2
    assert "North" in body(smtp.sent[1]) and "South" not in body(smtp.sent[1])


@pg
def test_a_test_sends_what_was_told_already(mine, world, smtp):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "sales", "On", doc())
    mine.kept.add(ana, "gone", "Stopped", doc())
    assert mine.run() == 0 and len(smtp.sent) == 2
    before = mine.kept.mine(ana)
    assert mine.run("--send-people-to", "me@test.example.org") == 0
    assert sorted(m["Subject"] for m in smtp.sent[2:]) == [
        "[test for ana@example.com] Not checked any more: Stopped", "[test for ana@example.com] On"]
    assert mine.kept.mine(ana) == before and mine.run() == 0 and len(smtp.sent) == 4


@pg
def test_a_report_that_is_gone_beside_one_that_does_not_load(mine, world, smtp, capsys):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "gone", "Gone", doc())
    (world.folder / "other.yml").write_text("id: broken\ntitle: 3\n")
    mine.run()
    assert "skip   gone / Gone" in capsys.readouterr().out and mine.kept.mine(ana)[0].unchecked.kind == "gone"
    mine.kept.add(ana, "broken", "Broken", doc())
    mine.run()
    assert "broken / Broken (ana@example.com): its report does not load" in capsys.readouterr().err
    mine.kept.add(ana, "elsewhere", "E", doc())
    (world.folder / "other.yml").write_text("id: [")  # nothing says whose file it is
    mine.run()
    assert "elsewhere / E (ana@example.com): its report does not load" in capsys.readouterr().err


@pg
def test_more_people_than_allowed_each_have_a_turn(mine, world, smtp, capsys):  # noqa: F811
    path = world.folder / "channels.yml"
    path.write_text(path.read_text().replace("- example.com", "- example.com\n    max_people: 2", 1))
    for n in ("ana", "ben", "cat", "dan", "eve"):
        mine.kept.add(world.sign_in(person(n, "g-all")), "sales", "A", doc())
    smtp.refuse = {"ana@example.com", "ben@example.com"}  # who always fails does not keep the others waiting
    assert mine.run() == 3 and not smtp.sent and "5 people" in capsys.readouterr().err
    assert mine.run() == 3 and to(smtp) == ["cat@example.com", "dan@example.com"]
    assert mine.run() == 3 and to(smtp)[2:] == ["eve@example.com"]


@pg
def test_the_turn_is_the_person_s_not_the_alert_s(mine, world, smtp):  # noqa: F811
    path = world.folder / "channels.yml"
    path.write_text(path.read_text().replace("- example.com", "- example.com\n    max_people: 1", 1))
    ana, ben = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    mine.kept.add(ana, "sales", "A1", doc())
    assert mine.run() == 0 and to(smtp) == ["ana@example.com"]
    for name in ("A2", "A3"):
        mine.kept.add(ana, "sales", name, doc())
    mine.kept.add(ben, "sales", "B", doc())
    assert mine.run() == 3 and to(smtp)[1:] == ["ben@example.com"]
    assert mine.run() == 0 and to(smtp)[2:] == ["ana@example.com"] * 2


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
    assert mine.run() == 3 and to(smtp)[2:] == ["ana@example.com"]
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
    assert at.selectbox(key="alert:period").help == "The last complete one, in UTC."  # no board.yml: as it always said
    [a] = mine.kept.mine(Person(ISSUER, "ben"))
    mine.kept.note(a, reader_alerts.Unchecked("changed", "the report does not allow its filter on region", "2026-12-30T09:30:00Z"))
    at.run()
    assert any("Not checked since 30 Dec 2026" in m.value and "does not allow its filter" in m.value for m in at.markdown)
    at.button(key=f"alert:delete:{a.id}").click().run()
    assert not at.exception and mine.kept.mine(Person(ISSUER, "ben")) == []
