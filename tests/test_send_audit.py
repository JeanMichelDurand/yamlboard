"""What the audit trail says of the dashboards and the alerts sent to people, and what a report's own aggregates and
percentiles become in an email. On a real PostgreSQL (YAMLBOARD_TEST_PG_URL) with a fake SMTP server."""

import json
import re

import duckdb
import pytest
import yaml

from tests.test_reader_alerts import doc, mine  # noqa: F401 — fixtures
from tests.test_send import (  # noqa: F401 — fixtures
    FILE,
    ISSUER,
    NOW,
    address,
    body,
    dashboard,
    folder,
    own_log,
    page,
    person,
    pg,
    shown,
    smtp,
    to,
    world,
)
from tests.test_send_chat import SLACK, chat, posts  # noqa: F401 — fixtures
from yamlboard import alerts, audit, board, metrics, reader_alerts, times
from yamlboard.engine import Workspace
from yamlboard.mailings import Every, When
from yamlboard.store import Person


@pytest.fixture
def trail(tmp_path):
    yield tmp_path / "audit.jsonl"
    audit.start("")


def lines(trail, *keys):
    said = [json.loads(x) for x in trail.read_text().splitlines()] if trail.exists() else []
    return [tuple(e[k] for k in keys) for e in said]


def full(trail):
    """A trail that cannot be written: a folder in its place."""
    trail.unlink(missing_ok=True)
    trail.mkdir()


# --- `yamlboard send` ----------------------------------------------------------------------------------------------

@pg
def test_who_was_sent_which_report(world, smtp, trail):  # noqa: F811
    ana, _ = world.sign_in(person("ana", "g-pay", "g-all")), world.sign_in(person("ben"))
    kept = world.store.save_dashboard(ana, dashboard({"report": "sales"}, name="Own")).entry
    world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com"], When())
    world.kept.ask(ana, kept.id, "Own", ["ana@example.com"], When())
    assert world.send("--audit", str(trail)) == 0 and len(smtp.sent) == 3
    got = lines(trail, "event", "outcome", "channel", "sub", "email", "report", "view", "dashboard", "dashboard_id", "format", "rows")
    send = ("send", "ok", "command")
    assert sorted(got) == sorted([
        (*send, "ana", "ana@example.com", "mine", "Dashboard", "Week & month", None, "email", 2),
        (*send, "ana", "ana@example.com", "pay", "Dashboard", "Week & month", None, "email", 2),
        (*send, "ben", "ben@example.com", "mine", "Dashboard", "Week & month", None, "email", 1),
        (*send, "ana", "ana@example.com", "sales", "Dashboard", "Own", kept.id, "email", 2)])
    log = (world.folder.parent / "logs" / "yamlboard-send.log").read_text()
    assert all(run in log for (run,) in lines(trail, "run_id")) and "North" not in trail.read_text()


@pg
def test_a_message_not_delivered_and_a_test(world, smtp, trail):  # noqa: F811
    ben = world.sign_in(person("ben"))
    world.kept.ask(ben, FILE, "Week", ["ben@example.com"], When())
    smtp.down = True
    assert world.send("--audit", str(trail)) == 3
    assert lines(trail, "outcome", "reason", "report") == [("ok", None, "mine"), ("failed", "delivery", None)]
    smtp.down = False
    trail.unlink()
    assert world.send("--audit", str(trail), "--dry-run") == 0 and lines(trail, "event") == []
    assert world.send("--audit", str(trail), "--send-people-to", "me@test.example.org") == 0
    assert lines(trail, "sub", "email") == [(None, "me@test.example.org")]


@pg
def test_what_cannot_be_recorded_is_not_sent(world, chat, smtp, posts, trail, monkeypatch, capsys):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When())
    full(trail)
    assert world.send("--audit", str(trail)) == 1 and "cannot write the audit trail" in capsys.readouterr().err
    trail.rmdir()
    monkeypatch.setattr(audit, "_to_file", lambda *args: (_ for _ in ()).throw(OSError(28, "No space left")))
    assert world.send("--audit", str(trail)) == 1 and not smtp.sent  # it filled up once the run had begun
    world.kept.ask(ana, FILE, "Chat", ["channel:team"], When())
    assert world.send("--audit", str(trail)) == 1 and not posts.sent and not smtp.sent
    monkeypatch.undo()
    assert len(world.kept.everything()) == 2 and all(m.done == () for m in world.kept.everything())


@pg
def test_a_post_has_no_reader_and_no_report(world, chat, smtp, posts, trail):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["channel:team"], When())
    posts.down.add(SLACK)
    assert world.send("--audit", str(trail)) == 3
    posts.down.clear()
    assert world.send("--audit", str(trail)) == 0
    assert lines(trail, "event", "outcome", "sub", "email", "report", "dashboard", "format") == [
        ("send", o, None, None, None, "Week & month", "slack") for o in ("ok", "failed", "ok")]


# --- readers' alerts -----------------------------------------------------------------------------------------------

@pg
def test_an_alert_is_recorded_or_not_sent(mine, world, smtp, trail, monkeypatch, capsys):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "sales", "Rows of North", doc())
    mine.kept.add(ana, "gone", "Stopped", doc())
    with monkeypatch.context() as m:
        m.setattr(audit, "_to_file", lambda *args: (_ for _ in ()).throw(OSError(28, "No space left")))
        assert mine.run("--audit", str(trail)) == 3 and "Rows of North" not in [x["Subject"] for x in smtp.sent]
        assert "was not sent" in capsys.readouterr().err
    assert mine.run("--audit", str(trail)) == 0 and "Rows of North" in [x["Subject"] for x in smtp.sent]
    assert lines(trail, "event", "outcome", "channel", "sub", "email", "report", "view", "format") == [
        ("send", "ok", "command", "ana", "ana@example.com", "sales", "Alert", "email")]
    assert "North" not in trail.read_text()


def logged(path):
    """The runs that returned a report's rows, from the run log: not those that look its columns up."""
    said = path.read_text()
    asked = {run: text for run, text in re.findall(r"run ([0-9a-f-]{36}) on (.*?)\n-- binds", said, re.DOTALL)}
    return {run for run, text in asked.items() if "WHERE 1 = 0" not in text}


@pg
def test_every_query_of_a_message_is_recorded(own, world, smtp, trail):  # noqa: F811
    raw = yaml.safe_load((own / "mine.yml").read_text())
    raw["view"] = {"rows": ["day"], "grains": {"day": "month"}, "columns": ["region"], "split_first": True, "hide_partial": True,
                   "measures": [{"field": "amount", "aggregation": "sum"}, {"field": "amount", "aggregation": "p90"}]}
    (own / "mine.yml").write_text(yaml.safe_dump(raw))
    raw = yaml.safe_load((own / "sales.yml").read_text())
    raw["view"] = {"chart": "kpi", "measures": [{"field": "amount", "aggregation": "sum"}],
                   "filters": [{"field": "day", "op": "between", "values": ["2026-02-01", "2026-02-28"]}]}
    (own / "sales.yml").write_text(yaml.safe_dump(raw))
    (own / "dashboards" / "all.json").write_text(dashboard({"report": "mine"}, {"report": "sales"}, name="All"))
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, "file:all.json", "All", ["ana@example.com"], When())
    assert world.send("--audit", str(trail)) == 0 and "Change" in smtp.sent[0].get_body(("html",)).get_content()
    got = lines(trail, "event", "outcome", "report", "rows", "run_id")
    assert {g[:2] for g in got} == {("send", "ok")} and all(g[3] for g in got)
    assert sum(g[2] == "sales" for g in got) == 2 and sum(g[2] == "mine" for g in got) >= 3  # the split, the whole, the dates
    assert {g[4] for g in got} == logged(own.parent / "logs" / "yamlboard-send.log")


@pg
def test_every_query_of_an_alert_is_recorded(mine, world, smtp, trail, monkeypatch):  # noqa: F811
    monkeypatch.setenv(times.TODAY_VAR, "2026-03-01")
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "sales", "Up", doc(when={"change": {"above": 1}}, period="last_month", date="day"))
    assert mine.run("--audit", str(trail)) == 0 and to(smtp) == ["ana@example.com"]
    got = lines(trail, "report", "view", "rows", "run_id")
    assert len({g[3] for g in got} - {None}) == 2 and [g[:3] for g in got] == [("sales", "Alert", 1)] * 2


@pg
def test_a_claim_is_let_go_when_nothing_can_be_written(mine, world, smtp, trail, monkeypatch):  # noqa: F811
    """The mail server is down, and the disk fills up after the first line: the next run must not find it taken."""
    ana = world.sign_in(person("ana", "g-all"))
    mine.kept.add(ana, "sales", "A", doc())
    real = audit.write

    def write(event, outcome="ok", **known):
        if outcome == "failed":
            raise audit.AuditError("the disk is full")
        real(event, outcome, **known)
    smtp.down = True
    with monkeypatch.context() as m:
        m.setattr(audit, "write", write)
        assert mine.run("--audit", str(trail)) == 3
    smtp.down = False
    assert mine.run("--audit", str(trail)) == 0 and to(smtp) == ["ana@example.com"]


# --- what people ask for on the board ------------------------------------------------------------------------------

@pg
def test_asking_and_stopping_are_recorded_or_not_done(page, world, trail, monkeypatch):  # noqa: F811
    iat = int((NOW - type(NOW)(1970, 1, 1)).total_seconds())
    monkeypatch.setenv(audit.VAR, str(trail))
    at = page(person("ana", "g-all", iat=iat))
    at.button(key="dashboard:mail:ask").click().run()
    [m] = world.kept.sent_by(Person(ISSUER, "ana"))
    at.button(key=f"dashboard:mail:stop:{m.id}").click().run()
    assert not at.exception and world.kept.everything() == []
    keys = ("event", "outcome", "sub", "dashboard", "dashboard_id", "own")
    assert [x for x in lines(trail, *keys) if x[0].startswith("mailing")] == [
        (f"mailing_{e}", o, "ana", "Week & month" if e == "create" else m.name, None, True)
        for e in ("create", "delete") for o in ("started", "ok")]
    full(trail)
    at.button(key="dashboard:mail:ask").click().run()
    assert world.kept.everything() == []


@pg
def test_leaving_someone_else_s_mailing(page, world, trail, monkeypatch):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    m = world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com"], When(Every.DAY, 10))
    monkeypatch.setenv(audit.VAR, str(trail))
    at = page(person("ben", iat=int((NOW - type(NOW)(1970, 1, 1)).total_seconds())))
    at.button(key=f"dashboard:mail:stop:{m.id}").click().run()
    assert [x for x in lines(trail, "event", "outcome", "sub", "own") if x[0].startswith("mailing")] == [
        ("mailing_delete", o, "ben", False) for o in ("started", "ok")]


@pg
def test_an_alert_is_set_and_deleted(page, world, trail, monkeypatch):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    from yamlboard.reader_alerts_pg import PostgresAlerts

    iat = int((NOW - type(NOW)(1970, 1, 1)).total_seconds())
    page(person("ben", iat=iat))  # what the fixture sets up
    monkeypatch.setenv(audit.VAR, str(trail))
    monkeypatch.setattr(board, "claims", lambda: person("ben", iat=iat))
    at = AppTest.from_file(str(board.__file__).replace("board.py", "app.py"), default_timeout=60)
    at.query_params["report"] = "Mine"
    at.run()
    at.number_input(key="alert:limit").set_value(5).run()
    at.button(key="alert:add").click().run()
    [a] = PostgresAlerts(world.store).everything()
    at.button(key=f"alert:delete:{a.id}").click().run()
    assert not at.exception and PostgresAlerts(world.store).everything() == []
    assert [x for x in lines(trail, "event", "outcome", "sub", "report") if x[0].startswith("alert")] == [
        (f"alert_{e}", o, "ben", "mine") for e in ("create", "delete") for o in ("started", "ok")]


def test_a_cached_result_that_is_not_recorded_is_not_counted(folder, monkeypatch):  # noqa: F811
    monkeypatch.setattr(board.logs, "served", lambda run_id, fresh: True)
    hits = []
    monkeypatch.setattr(metrics, "hit", lambda: hits.append(1))
    ws = Workspace.open(folder)
    place = board.q.place(ws.reports["sales"], ws.url(ws.reports["sales"]), {})
    board.fetch(place, "SELECT 1 AS a", {}, 0)
    assert hits == [1]

    def refuse(*args, **known):
        raise board.NotAudited("full")
    monkeypatch.setattr(board, "audited", refuse)
    with pytest.raises(board.NotAudited):
        board.fetch(place, "SELECT 1 AS a", {}, 0)
    assert hits == [1]


# --- a report's own aggregates, and percentiles ----------------------------------------------------------------------

@pytest.fixture
def own(folder):  # noqa: F811
    raw = yaml.safe_load((folder / "mine.yml").read_text())
    raw["aggregations"] = {"spread": {"function": "mad", "label": "Spread", "fields": ["amount"]}}
    raw["result_columns"][-1]["measures"] = ["sum", "avg", "p90", "spread"]
    raw["view"]["measures"] = [{"field": "amount", "aggregation": "spread"}, {"field": "amount", "aggregation": "p90"}]
    (folder / "mine.yml").write_text(yaml.safe_dump(raw))
    return folder


def test_own_aggregates_and_percentiles_in_an_email(own):
    # North has 0, 2, … 178: its median 89, the median distance to it 45, its 90th percentile 160.2
    [p, k] = shown(own, {"report": "mine"}, {"report": "mine", "settings": {"chart": "kpi"}})
    assert p.header == ("region", "Spread of amount", "90th percentile of amount") and p.rows == (("North", "45", "160.20"),)
    assert [r[:2] for r in k.rows] == [("Spread of amount", "45"), ("90th percentile of amount", "160.20")]
    [split] = shown(own, {"report": "mine", "view": {"row": "region", "column": "day", "grains": {"day": "month"},
                                                     "measures": ["Spread of amount"]}}, regions=("North", "South"))
    assert not split.failed and [r[0] for r in split.rows] == ["North", "South"]


def test_the_first_measure_split_as_the_board_draws_it(own):
    """The others are the row's own value, not the split's: a percentile of the parts says nothing of the whole."""
    raw = yaml.safe_load((own / "mine.yml").read_text())
    raw["view"] = {"rows": ["day"], "grains": {"day": "month"}, "columns": ["region"], "split_first": True, "measures": [
        {"field": "amount", "aggregation": "sum"}, {"field": "amount", "aggregation": "p90"}]}
    (own / "mine.yml").write_text(yaml.safe_dump(raw))
    with duckdb.connect(str(own.parent / "shop.duckdb")) as con:
        parts = con.execute("SELECT strftime(day, '%Y-%m') AS m, sum(amount) FILTER (region = 'North'), sum(amount) FILTER "
                            "(region = 'South'), quantile_cont(amount, 0.9) FROM sale GROUP BY m ORDER BY m").fetchall()
    [p] = shown(own, {"report": "mine"}, regions=("North", "South"))
    assert p.header == ("day", "North", "South", "90th percentile of amount") and not p.failed
    assert [(r[0], *(float(v.replace(",", "")) for v in r[1:])) for r in p.rows] == [
        (m, a, b, pytest.approx(q, abs=0.05)) for m, a, b, q in parts]
    assert "90th percentile of amount: all the values of region together" in p.note
    [north] = shown(own, {"report": "mine"}, regions=("North",))
    assert north.header == ("day", "North", "90th percentile of amount") and north.rows[0][2] != p.rows[0][3]
    [off] = shown(own, {"report": "mine", "view": {"split_first": False}}, regions=("North", "South"))
    assert off.header == ("day", "Sum of amount", "90th percentile of amount") and off.rows[0][2] == p.rows[0][3]

    raw["view"] |= {"rows": ["region"], "columns": ["shop"], "grains": {}}
    raw["result_columns"][1] |= {"groupable": True}
    (own / "mine.yml").write_text(yaml.safe_dump(raw))
    [many] = shown(own, {"report": "mine"})  # 15 shops: too many columns, one line each
    assert many.header == ("region", "shop", "Sum of amount", "90th percentile of amount") and len(many.rows) == 15
    assert {r[3] for r in many.rows} == {"160.20"} and "all the values of shop together" in many.note


def test_an_alert_does_not_depend_on_what_the_view_splits(own):
    raw = yaml.safe_load((own / "mine.yml").read_text())
    raw["view"] |= {"rows": ["day"], "grains": {"day": "month"}, "columns": ["region"], "split_first": True}
    (own / "mine.yml").write_text(yaml.safe_dump(raw))
    ws = Workspace.open(own)
    report, both = ws.reports["mine"], {"regions": ("North", "South"), "email": ()}
    for by, expected in ((None, ["161.1"]), ("region", ["160.2", "161.2"])):  # 0 to 179, then the even and the odd ones
        kept = doc(measure={"field": "amount", "aggregation": "p90"}, when={"above": 1}, **({"by": by} if by else {}))
        alert, asker = reader_alerts.load(report, kept, both)
        assert sorted(r.value for r in alerts.evaluate(report, alert, ws.url(report), {}, asker).values()) == expected


@pg
@pytest.mark.parametrize("aggregation, value", [("spread", "45"), ("p90", "160.2")])
def test_an_alert_on_one(own, mine, world, smtp, aggregation, value):  # noqa: F811
    ben = world.sign_in(person("ben"))
    mine.kept.add(ben, "mine", "A", doc(measure={"field": "amount", "aggregation": aggregation}, when={"above": 1}))
    assert mine.run() == 0 and to(smtp) == ["ben@example.com"] and f": {value}" in body(smtp.sent[0])
