"""A report with ``run: on_request``: nothing is sent to its database before *Run*, and again after a change of what it was asked for."""

import asyncio
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

import duckdb
import pytest
import yaml
from streamlit.testing.v1 import AppTest

from tests.test_cancel import Threads, until
from tests.test_fresh_data import data, known, looks  # noqa: F401  fixtures
from tests.test_left import soon, visit
from tests.test_sessions import Server
from tests.test_timeout import SLOW
from tests.test_who_waits_for_a_version import slow, waiting  # noqa: F401  a fixture
from yamlboard import board, cli, embedding, logs, on_request, reader_alerts, running, settings, times
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import for_name
from yamlboard.engine import SourceError, Workspace
from yamlboard.schema import RunWhen, parse_report

SESSION = board.st.session_state
APP = Path(board.__file__).with_name("app.py")
DOC = {"id": "r", "title": "R", "datasource": "shop", "run": "on_request", "sql": "select * from sale where day between cast(:start as date) and cast(:end as date) and qty >= :least",
       "parameters": [{"name": "start", "type": "date"}, {"name": "end", "type": "date"}, {"name": "least", "type": "integer", "default": 0}],
       "ranges": [{"start": "start", "end": "end"}],
       "result_columns": [{"name": "region", "filterable": True, "groupable": True}, {"name": "product", "filterable": True, "groupable": True},
                          {"name": "qty", "type": "integer", "filterable": True, "measures": ["sum"]}, {"name": "day", "type": "date", "filterable": True}], "view": {"rows": ["region"]}}


@pytest.fixture
def folder(tmp_path):
    with duckdb.connect(str(tmp_path / "shop.duckdb")) as con:
        con.execute("create table sale as select ['North', 'South'][1 + i % 2] as region, 'P' || i % 3 as product, i as qty, current_date - 1 as day from range(300) t(i)")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"shop": f"duckdb:///{tmp_path / 'shop.duckdb'}"}))
    write(tmp_path)
    board._workspace.clear()
    board.KEPT.clear()
    return tmp_path


def write(folder, **more):
    (folder / "r.yml").write_text(yaml.safe_dump({**DOC, **more}))
    board._workspace.clear()


@pytest.fixture
def ran(monkeypatch):
    """Each statement sent to a report's database."""
    from yamlboard import engine

    real, seen = engine.execute, []
    monkeypatch.setattr(engine, "execute", lambda e, stmt, read: seen.append(stmt) or real(e, stmt, read))
    return seen


@pytest.fixture
def opened(folder, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))

    def make(**address):
        at = AppTest.from_file(str(APP), default_timeout=60)
        for k, v in address.items():
            at.query_params[k.replace("__", ":")] = v
        return fine(at.run())

    return make


def fine(at):
    assert not at.exception and not at.error, [e.value for e in (*at.exception, *at.error)]
    return at


def prompted(at):
    return any("This report runs when you ask for it." in m.value for m in at.markdown)


def press(at):
    return fine(next(b for b in at.button if ":run_it:" in (b.key or "")).click().run())


def charts(at):
    return len(at.get("vega_lite_chart")) + len(at.get("arrow_vega_lite_chart"))


def test_nothing_is_sent_before_run(opened, ran):
    at = opened()
    assert prompted(at) and not ran and not charts(at)
    assert at.title[0].value == "R" and at.selectbox(key="r:period:start") and at.selectbox(key="r:new_field")
    press(at)
    assert ran and charts(at) and not prompted(at)
    assert not [b for b in at.button if ":cancel:" in (b.key or "")], "gone once it has run"


def test_the_choices_of_the_view_ask_nothing_more(opened, ran):
    at = press(opened())
    sent = len(ran)
    fine(at.selectbox(key="r:row").set_value("product").run())
    assert charts(at) and not prompted(at) and len(ran) == sent + 1
    fine(at.segmented_control(key="r:mode:basic").set_value(["Chart", "Detail"]).run())
    assert charts(at) and not prompted(at) and len(ran) == sent + 3, "the rows and their count"


@pytest.mark.parametrize("change", ["period", "filter", "parameter"])
def test_what_it_was_asked_for_changes(opened, ran, change):
    at = press(opened())
    sent = len(ran)
    if change == "period":
        at.selectbox(key="r:period:start").set_value("last_3_months").run()
    elif change == "filter":
        at.selectbox(key="r:new_field").set_value("region").run()
        at.multiselect(key="r:new:region:values").set_value(["North"])
        at.session_state["r:filters"] = settings.checked_filters(parse_report(yaml.safe_dump(DOC)), [{"field": "region", "op": "in", "values": ["North"]}])[0]
        at.run()
    else:  # the form's own *Run* is a request
        at.number_input(key="r:param:least").set_value(5)
        next(b for b in at.button if b.label == "Run" and ":run_it:" not in (b.key or "")).click().run()
        assert len(ran) > sent and charts(fine(at)) and not prompted(at)
        return
    assert prompted(fine(at)) and not charts(at) and len(ran) == sent
    press(at)
    assert charts(at) and len(ran) > sent


def test_a_period_that_ends_now_stays_as_it_was_asked(opened, ran, monkeypatch):
    """Else each click would be another slow query."""
    write_ = {"result_columns": [*DOC["result_columns"][:-1], {"name": "day", "type": "timestamp", "filterable": True}], "parameters": [
        {"name": "start", "type": "timestamp"}, {"name": "end", "type": "timestamp"}, {"name": "least", "type": "integer", "default": 0}],
        "sql": "select region, product, qty, cast(day as timestamp) as day from sale where day between :start and :end and qty >= :least"}
    write(Path(board.os.environ["YAMLBOARD_REPORTS"]), **write_)
    clock = [datetime(2030, 1, 1, 10, 0)]

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].replace(tzinfo=tz)

    monkeypatch.setattr(times, "datetime", Now)
    at = press(opened())
    ends = {v for s in ran for v in s.binds.values() if isinstance(v, datetime)}
    sent = len(ran)
    clock[0] = datetime(2030, 1, 1, 10, 3)
    fine(at.run())
    assert len(ran) == sent and not prompted(at)
    fine(at.selectbox(key="r:row").set_value("product").run())
    assert {v for s in ran for v in s.binds.values() if isinstance(v, datetime)} == ends


def test_a_result_that_is_there_is_shown_at_once(opened, ran):
    press(opened())
    sent = len(ran)
    at = opened()
    assert charts(at) and not prompted(at) and len(ran) == sent
    fine(at.selectbox(key="r:row").set_value("product").run())
    assert prompted(at) and len(ran) == sent, "another reader has not asked for this one"


def test_a_kept_result_is_for_readers_with_the_same_rights(folder, opened, ran, monkeypatch):
    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)
    write(folder, sql=DOC["sql"] + " and region in (:reader_regions)")
    (folder / "access.yml").write_text(yaml.safe_dump({"providers": ["google"], "allow": {"domains": ["example.com"]}, "reader": {"regions": [
        {"values": ["North"], "emails": ["ana@example.com", "eve@example.com"]}, {"values": ["South"], "emails": ["bob@example.com"]}]}}))
    who = {}
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "claims", lambda: {"sub": who["name"], "email": f"{who['name']}@example.com", "email_verified": True})
    board._access.clear()
    who["name"] = "ana"
    press(opened())
    sent = len(ran)
    who["name"] = "bob"
    at = opened()
    assert prompted(at) and not charts(at) and len(ran) == sent
    who["name"] = "eve"
    assert charts(opened()) and len(ran) == sent


def test_a_link_does_not_run_it_and_the_request_is_in_no_address_nor_saved_view(opened, ran):
    filters = json.dumps([{"field": "region", "op": "in", "values": ["South"]}])
    at = opened(r__filters=filters)
    assert prompted(at) and not ran
    press(at)
    assert not [k for k in at.query_params if "asked" in k or ":run" in k]
    report = parse_report(yaml.safe_dump(DOC))
    assert "asked" not in json.dumps(settings.export({k: at.session_state[k] for k in ("r:asked", "r:filters")}, {"r": report}))


def test_a_filter_s_values_are_typed(opened, ran):
    at = fine(opened().selectbox(key="r:new_field").set_value("region").run())
    assert at.multiselect(key="r:new:region:values").options == [] and not ran


def test_the_audit_trail_and_the_log_of_a_kept_result(opened, caplog):
    press(opened())
    caplog.clear()
    with caplog.at_level(logging.INFO, logs.LOGGER):
        opened()
    assert caplog.text.count("served from the cache") >= 1 and " on duckdb" not in caplog.text


# --- with a version of the data ---------------------------------------------------------------------------------------------


@pytest.fixture
def sales(data, looks, monkeypatch):  # noqa: F811
    """The board of ``test_fresh_data`` with its report on request, its version known."""
    data.report("sales", run="on_request")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(data.root))
    board._workspace.clear()
    known(data, looks)
    monkeypatch.setattr(board.st, "session_state", SESSION)  # the pages' own again, in place of the fixture's
    return data


def board_page():
    return fine(AppTest.from_file(str(APP), default_timeout=60).run())


def offers_newer(at):
    return any("Newer data is there" in c.value for c in at.caption)


def newer(data, looks):  # noqa: F811
    data.load(100)
    looks.pass_()


def test_new_data_leaves_the_page_as_it_is_and_offers_to_run(sales, looks, ran):  # noqa: F811
    at = press(board_page())
    sent = len(ran)
    fine(at.run())
    assert len(ran) == sent and charts(at) and not offers_newer(at)
    newer(sales, looks)
    for _ in range(2):
        fine(at.run())
        assert len(ran) == sent and charts(at) and offers_newer(at) and not prompted(at)
        assert any("newer data is there" in c.value for c in at.caption), "its card says from when it is"
    press(at)
    assert len(ran) > sent and charts(at) and not offers_newer(at)


def test_one_who_looked_at_what_another_ran_keeps_it_too(sales, looks, ran):  # noqa: F811
    press(board_page())
    sent, at = len(ran), board_page()
    assert charts(at) and len(ran) == sent
    newer(sales, looks)
    fine(at.run())
    assert charts(at) and offers_newer(at) and len(ran) == sent
    late = board_page()
    assert prompted(late) and not charts(late) and len(ran) == sent, "who opens it now would take it for the new data"


def test_a_result_is_in_memory_once(sales, looks, ran):  # noqa: F811
    press(board_page())
    assert len(board.KEPT._kept) == 2, "the columns and the rows"


def test_a_result_ends_with_its_time(folder, opened, ran, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(board.KEPT, "_clock", lambda: clock[0])
    press(opened())
    clock[0] = board.cache_ttl() - 1
    assert charts(opened())
    clock[0] += 2
    assert prompted(opened())


@pytest.mark.parametrize("lost", ["time", "room"])
def test_only_run_sends_a_query_twice(folder, opened, ran, monkeypatch, lost):
    clock = [0.0]
    monkeypatch.setattr(board.KEPT, "_clock", lambda: clock[0])
    at = press(opened())
    sent = len(ran)
    if lost == "time":
        clock[0] = board.cache_ttl() + 1
    else:
        board.KEPT._drop(next(reversed(board.KEPT._kept)))
    for _ in range(2):
        fine(at.run())
        assert len(ran) == sent and prompted(at) and not charts(at)
    press(at)
    assert len(ran) > sent and charts(at)


def test_the_figures_last_as_long_as_they_are_kept(opened, ran, monkeypatch):
    """Not as long as the columns, read before them, nor from the time when they were asked: the query can last longer than that."""
    clock, real = [0.0], board.run
    monkeypatch.setattr(board.KEPT, "_clock", lambda: clock[0])

    def slow_one(engine, stmt):
        clock[0] += 2 * board.cache_ttl()
        return real(engine, stmt)

    monkeypatch.setattr(board, "run", slow_one)
    at = press(opened())
    sent = len(ran)
    clock[0] += board.cache_ttl() - 1
    assert charts(fine(at.run())) and len(ran) == sent


def said(at, text):
    return [text in c.value for c in at.caption].count(True)


@pytest.mark.parametrize("page", ["report", "dashboard"])
def test_why_the_button_is_back(opened, dashboard, ran, monkeypatch, page):
    clock = [0.0]
    monkeypatch.setattr(board.KEPT, "_clock", lambda: clock[0])
    at = dashboard() if page == "dashboard" else opened(report="r")
    run = run_cell if page == "dashboard" else press
    assert not said(at, "no longer kept")
    run(at)
    clock[0] = board.cache_ttl() + 1
    fine(at.run())
    assert said(at, "What you ran is no longer kept.") == 1
    run(at)
    assert not said(at, "no longer kept")


@pytest.mark.parametrize("page", ["report", "dashboard"])
def test_a_result_too_large_to_keep_says_so(opened, dashboard, ran, monkeypatch, caplog, page):
    board._too_large.cache_clear()
    at = dashboard() if page == "dashboard" else opened(report="r")
    run = run_cell if page == "dashboard" else press
    monkeypatch.setattr(board.KEPT, "_size", 10)
    for _ in range(2):
        run(at)
        assert charts(at) and said(at, "too large to keep") == 1
        sent = len(ran)
        fine(at.run())
        assert len(ran) == sent and said(at, "What you ran is no longer kept.") == 1 and not said(at, "too large to keep")
    assert caplog.text.count("report r: a result is too large to keep") == 1


def test_who_signs_in_next_in_the_same_tab_starts_again(folder, opened, ran, monkeypatch):
    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)
    write(folder, cache="off")
    (folder / "access.yml").write_text(yaml.safe_dump({"providers": ["google"], "allow": {"domains": ["example.com"]}}))
    who = ["ana"]
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "claims", lambda: {"sub": who[0], "email": f"{who[0]}@example.com", "email_verified": True})
    board._access.clear()
    at = press(opened())
    sent = len(ran)
    assert charts(fine(at.run()))
    who[0] = "bob"
    fine(at.run())
    assert prompted(at) and not charts(at) and len(ran) == sent and not said(at, "no longer kept")


def test_without_a_cache_a_reader_keeps_what_they_ran(opened, ran, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "0")
    at = press(opened())
    sent = len(ran)
    for _ in range(2):
        assert charts(fine(at.run())) and len(ran) == sent
    other = opened()
    assert prompted(other) and len(ran) == sent, "it is no other reader's"


def test_run_asks_again_when_there_is_no_cache(folder, opened, ran, monkeypatch):
    write(folder, cache="off")
    at = press(opened())
    sent = len(ran)
    next(b for b in at.button if b.label == "Run" and ":run_it:" not in (b.key or "")).click().run()
    assert charts(fine(at)) and len(ran) > sent


def test_a_query_that_failed_is_not_sent_again(opened, monkeypatch):
    at, real, sent = opened(), board.run, []

    def broken(*asked):
        sent.append(asked)
        raise SourceError("no")

    monkeypatch.setattr(board, "run", broken)
    next(b for b in at.button if ":run_it:" in (b.key or "")).click().run()
    assert at.error and len(sent) == 1
    monkeypatch.setattr(board, "run", real)
    fine(at.run())
    assert prompted(at) and len(sent) == 1 and not said(at, "no longer kept"), "it never was"


def test_two_cards_of_two_versions_each_say_so(sales, looks, ran):  # noqa: F811
    at = press(board_page())
    newer(sales, looks)
    fine(at.segmented_control(key="sales:mode:basic").set_value(["Chart", "Detail"]).run())
    said = [c.value for c in at.caption if " data " in c.value and "UTC" in c.value]
    assert sum(", newer data is there" in s for s in said) == 1 and sum(", no newer data at " in s for s in said) == 1, said
    sent = len(ran)
    fine(at.run())
    assert len(ran) == sent


def test_a_database_that_cannot_be_stopped_says_so(opened, ran, monkeypatch):
    """Not pressed here, where a page is never answered while it runs: what the click leaves."""
    at = opened()
    at.session_state["r:goes_on"] = True
    fine(at.run())
    said = "This database cannot be told to stop: the query before goes on to its end, or to its time limit."
    assert [c.value for c in at.caption].count(said) == 1
    assert said not in [c.value for c in fine(at.run()).caption]
    assert [d.stops for d in map(for_name, ("duckdb", "sqlite", "postgresql", "mysql", "snowflake"))] == [True, True, True, False, False]


@pytest.mark.parametrize("kind, wrong, said", [("integer", "x", "x is not a whole number."), ("number", "x", "x is not a number."), ("date", "x", "x is not a day, as 2026-12-31."),
                                               ("timestamp", "x", "x is not a time, as 2026-12-31T14:30:00Z.")])
def test_a_typed_value_of_another_type(kind, wrong, said):
    def page(kind):
        from types import SimpleNamespace

        from yamlboard.on_request import typed
        from yamlboard.schema import FieldType
        typed(SimpleNamespace(type=FieldType(kind)), "k", ["x"])

    at = AppTest.from_function(page, args=(kind,)).run()
    assert not at.exception and [c.value for c in at.caption] == [said]


def test_cancel_takes_nothing_from_another_reader(sales, looks, slow):  # noqa: F811
    """Two sessions wait for one result; one of them gives it up."""
    runs, stopped, go = slow
    url = Workspace.open(sales.root)
    place = q.place(url.reports["sales"], url.url(url.reports["sales"]), {})

    def read(session):
        with running.watched((session, "r", 0), lambda: None):
            return int(board.fetch(place, "select sum(amount) as n from sales", {}, None, on_request.Ask("r", "a", {}, {}))["n"][0])

    with Threads() as threads:
        for s in ("ana", "bob"):
            found = threads.submit(read, s)
            until(lambda n=s: (n, "r", 0) in running._WATCHED and waiting() == 1 + (n == "bob"))
        running.cancel_all(lambda name: name[0] == "ana")
        until(lambda: waiting() == 1)
        assert not stopped
        go.set()
        assert found.result(10) == 30
    assert len(runs) == 1


def test_it_is_not_prepared_and_validate_says_why(sales, capsys):
    (sales.root / "board.yml").write_text(yaml.safe_dump({"prepare": {"reports": ["sales"]}}))
    assert cli.main(["validate", str(sales.root)]) == 0
    assert "'sales': not prepared: it runs when a reader asks for it (`run: on_request`)" in capsys.readouterr().err
    assert board.pages_to_prepare(None)[1] == []


@pytest.mark.parametrize("old", ["daily", True, ["a"], {"at": "6:00"}, None])
def test_an_old_key_of_that_name_is_ignored(folder, capsys, old):
    write(folder, run=old)
    assert parse_report((folder / "r.yml").read_text()).run is RunWhen.ON_OPEN
    assert main(["validate", str(folder)]) == 0
    assert ("run is not used: write `on_request` or `on_open`" in capsys.readouterr().err) == (old is not None)


def test_a_reader_s_alert_is_refused():
    with pytest.raises(ValueError, match="this report runs when someone asks for it"):
        reader_alerts.load(parse_report(yaml.safe_dump(DOC)), "{}", None)


# --- on a dashboard --------------------------------------------------------------------------------------------------------------


@pytest.fixture
def dashboard(folder, monkeypatch, ran):
    """Opens a dashboard of two charts on request and one that is not."""
    write(folder)
    for rid, run in (("r2", "on_request"), ("other", "on_open")):
        (folder / f"{rid}.yml").write_text(yaml.safe_dump({**DOC, "id": rid, "title": rid, "run": run}))
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "variables": [{"field": "region"}], "cells": [
        {"report": "r", "title": "One"}, {"report": "r2", "title": "Two"}, {"report": "other", "title": "Three"}]}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    board._workspace.clear()

    def make():
        at = AppTest.from_file(str(APP), default_timeout=60)
        at.query_params["dashboard"] = "D"
        at.switch_page("board_pages/dashboard.py")
        return fine(at.run())

    return make


def waiting_cells(at):
    return sum("This report runs when you ask for it." in c.value for c in at.caption)


def run_cell(at, n=0):
    return fine([b for b in at.button if (b.key or "").endswith(":run_it")][n].click().run())


@pytest.fixture
def page_of(monkeypatch):
    """The HTML page that the last run of a dashboard offers, built as a click does."""
    from streamlit.elements.widgets.button import ButtonMixin

    offered, button = [], ButtonMixin._download_button

    def caught(self, label, data, *args, **kwargs):  # noqa: F811
        if callable(data) and "HTML" in label:
            offered.append(data)
        return button(self, label, data, *args, **kwargs)

    monkeypatch.setattr(ButtonMixin, "_download_button", caught)

    def last():
        made = offered[-1]()
        return made if isinstance(made, str) else made.decode() if isinstance(made, bytes) else made.read()

    return last


def test_a_dashboard_s_chart_runs_when_it_is_asked_for(dashboard, ran):
    at = dashboard()
    assert waiting_cells(at) == 2 and charts(at) == 1
    sent = len(ran)
    fine(at.run())
    assert len(ran) == sent
    run_cell(at)
    assert waiting_cells(at) == 1 and charts(at) == 2 and len(ran) == sent + 2, "its columns and its rows"
    fine(at.run())
    assert charts(at) == 2 and len(ran) == sent + 2
    assert not [b for b in at.button if (b.key or "").endswith(":cancel")]
    late = dashboard()
    assert charts(late) == 2 and waiting_cells(late) == 1 and len(ran) == sent + 2, "another reader sees what was run"


def test_all_of_them_at_once(dashboard):
    at = dashboard()
    button = at.button(key="dashboard:run_all")
    assert button.label == "Run the 2 charts on request"
    fine(button.click().run())
    assert charts(at) == 3 and not waiting_cells(at) and not [b for b in at.button if b.key == "dashboard:run_all"]


def test_a_filter_of_the_dashboard_brings_the_button_back(dashboard, ran):
    at = run_cell(dashboard())
    fine(next(m for m in at.multiselect if m.key.endswith("var:region")).set_value(["North"]).run())
    assert waiting_cells(at) == 2 and charts(at) == 1
    sent = len(ran)
    fine(at.run())
    assert len(ran) == sent and waiting_cells(at) == 2
    run_cell(at)
    assert charts(at) == 2


def test_a_click_elsewhere_runs_no_chart_again(dashboard, ran, monkeypatch):
    """Its result is gone, with its time or for want of room: it was asked for once."""
    at = run_cell(dashboard())
    board.KEPT.clear()
    sent = len(ran)
    fine(at.run())
    assert waiting_cells(at) == 2 and len(ran) == sent
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "0")
    run_cell(at)
    assert charts(fine(at.run())) == 2, "with no cache, this reader keeps what they ran"
    assert waiting_cells(dashboard()) == 2


def test_in_the_editor(dashboard, ran):
    at = dashboard()
    sent = len(ran)
    fine(at.button(key="dashboard:edit").click().run())
    assert waiting_cells(at) == 2 and len(ran) == sent
    run_cell(at)
    assert waiting_cells(at) == 1 and charts(at) == 2
    sent = len(ran)
    fine(at.run())
    assert len(ran) == sent


@pytest.mark.parametrize("view, more", [
    ({"chart": "kpi", "measures": [{"field": "qty", "aggregation": "sum"}]}, {}),
    ({"rows": []}, {"map": {"lat": "lat", "lon": "lon"}, "sql": DOC["sql"].replace("*", "*, 48.0 + qty % 3 as lat, 2.0 + qty % 5 as lon", 1),
                    "result_columns": [*DOC["result_columns"], {"name": "lat", "type": "number"}, {"name": "lon", "type": "number"}]})], ids=["kpi", "map"])
def test_other_views_on_request(folder, opened, dashboard, ran, view, more):
    write(folder, view=view, **more)
    for page, run in ((lambda: opened(report="r"), press), (dashboard, run_cell)):
        board.KEPT.clear()
        at = page()
        sent = len(ran)
        run(at)
        assert len(ran) > sent
        sent = len(ran)
        fine(at.run())
        assert len(ran) == sent, "all that the view asks is there"
        assert not prompted(at) and waiting_cells(at) == (run is run_cell), "the other chart on request"


def test_a_report_that_joins_sources(folder, opened, ran):
    write(folder, datasource=None, sources={"s": {"datasource": "shop", "sql": "select * from sale"}}, sql=DOC["sql"].replace("from sale", "from s"))
    at = opened()
    assert prompted(at) and not ran
    press(at)
    sent = len(ran)
    fine(at.run())
    assert charts(at) and sent and len(ran) == sent
    fine(at.selectbox(key="r:period:start").set_value("last_3_months").run())
    assert prompted(at) and len(ran) == sent


def test_a_chart_that_failed_is_not_asked_again(dashboard, monkeypatch):
    at, real = dashboard(), board.run
    sent = []

    def broken(*asked):
        sent.append(asked)
        raise SourceError("no")

    monkeypatch.setattr(board, "run", broken)
    monkeypatch.setattr(board, "columns_for", broken)
    next(b for b in at.button if (b.key or "").endswith(":run_it")).click().run()
    assert at.error and not at.exception
    monkeypatch.setattr(board, "run", real)
    asked = len(sent)
    at.run()
    assert waiting_cells(fine(at)) == 2 and len(sent) == asked


def test_the_dashboard_s_html_page(dashboard, page_of):
    at = dashboard()
    assert page_of().count("Not run: this report runs when it is asked for.") == 2
    run_cell(at)
    assert page_of().count("Not run: this report runs when it is asked for.") == 1


def test_a_frame_has_the_button_too(dashboard, monkeypatch):
    monkeypatch.setattr(embedding, "framed", lambda: sys._getframe(1).f_code.co_filename.endswith("dashboard.py"))  # the page's own, not the sign-in's
    at = dashboard()
    assert waiting_cells(at) == 2 and not [b for b in at.button if b.key == "dashboard:edit"]
    run_cell(at)
    assert charts(at) == 2


def test_a_dashboard_s_chart_keeps_its_data_and_offers_to_run(sales, looks, ran):  # noqa: F811
    (sales.root / "dashboards").mkdir()
    (sales.root / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": [{"report": "sales"}]}))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.query_params["dashboard"] = "D"
    at.switch_page("board_pages/dashboard.py")
    run_cell(fine(at.run()))
    sent = len(ran)
    again = lambda: [b for b in at.button if (b.key or "").endswith(":run_it")]
    assert charts(at) and not again()
    newer(sales, looks)
    fine(at.run())
    assert charts(at) and again() and len(ran) == sent and any("newer data is there" in c.value for c in at.caption)
    run_cell(at)
    assert charts(at) and not again() and len(ran) > sent


def test_cancel_stops_the_query(tmp_path, monkeypatch):
    """On a server, as a browser asks: the page is answered beside the run that waits."""
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    (reports / "slow.yml").write_text(json.dumps({"id": "slow", "title": "Slow", "datasource": "default", "run": "on_request", "sql": "select 'a' as kind, n from (" + SLOW["duckdb"] + ") t",
                                                  "result_columns": [{"name": "kind", "groupable": True}, {"name": "n", "type": "integer"}], "view": {"rows": ["kind"]}}))
    it = Server(["run", str(reports)], tmp_path, monkeypatch)
    log = lambda: "".join(p.read_text("utf-8") for p in tmp_path.glob("*.log*"))

    async def steps(ask):
        await ask("start")
        await ask("run_it")
        await soon(lambda: "GROUP BY" in log())
        await ask("cancel")
        start = time.monotonic()
        await soon(lambda: "cancelled after" in log(), 10)
        assert time.monotonic() - start < board.STAYS, "at once, not as for a page that is left"

    try:
        visit(it, steps)
    finally:
        it.close()
    assert log().count("GROUP BY") == 1


def test_cancel_then_run_at_once_and_cancel_twice(tmp_path, monkeypatch):
    """During its second query, after the columns'. Streamlit drops a click that another follows within milliseconds: *Run* then waits for the query that
    goes on, else for another one. Whichever it is, none is left at the end."""
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    (reports / "slow.yml").write_text(json.dumps({"id": "slow", "title": "Slow", "datasource": "default", "run": "on_request", "sql": "select 'a' as kind, n from (" + SLOW["duckdb"] + ") t",
                                                  "result_columns": [{"name": "kind", "groupable": True}, {"name": "n", "type": "integer"}], "view": {"rows": ["kind"]}}))
    it = Server(["run", str(reports)], tmp_path, monkeypatch)
    log = lambda: "".join(p.read_text("utf-8") for p in tmp_path.glob("*.log*"))

    async def steps(ask):
        await ask("start")
        await ask("run_it")
        await soon(lambda: log().count("GROUP BY") == 1)
        await ask("cancel")
        del ask.ids["cancel"]
        await ask("run_it")
        await soon(lambda: "cancel" in ask.ids and log().count("GROUP BY") == log().count("cancelled after") + 1)
        await ask("cancel")
        await ask("cancel")
        await soon(lambda: log().count("cancelled after") == log().count("GROUP BY"), 15)
        await asyncio.sleep(1)

    try:
        visit(it, steps)
    finally:
        it.close()
    assert log().count("cancelled after") == log().count("GROUP BY") <= 2 and "Uncaught app" not in (tmp_path / "err.txt").read_text()


def test_cancel_on_one_chart_of_three(tmp_path, monkeypatch):
    """The two others go on, and are not asked a second time by the page that runs again."""
    reports = tmp_path / "reports"
    (reports / "dashboards").mkdir(parents=True)
    (reports / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    for rid in "abc":
        (reports / f"{rid}.yml").write_text(json.dumps({
            "id": rid, "title": rid, "datasource": "default", "run": "on_request", "sql": f"select 'only_{rid}' as kind, n from ({SLOW['duckdb']}) t",
            "result_columns": [{"name": "kind", "groupable": True}, {"name": "n", "type": "integer"}], "view": {"rows": ["kind"]}}))
    (reports / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": [{"report": r} for r in "abc"]}))
    it = Server(["run", str(reports)], tmp_path, monkeypatch)
    log = lambda: "".join(p.read_text("utf-8") for p in tmp_path.glob("*.log*"))
    asked = lambda: [log().count("GROUP BY"), log().count("cancelled after")]

    async def steps(ask):
        await ask()
        await ask("run_all")
        await soon(lambda: asked() == [3, 0] and len([i for i in ask.ids if i.startswith("cancel")]) == 3)
        charts = sorted(i for i in ask.ids if i.startswith("cancel"))
        ask.ids.pop(again := charts[1].replace("cancel", "run_it"), None)
        await ask(charts[1])
        await soon(lambda: asked()[1] == 1, board.STAYS)
        await soon(lambda: again in ask.ids)
        await asyncio.sleep(board.STAYS + 1)
        assert asked() == [3, 1], "neither stopped as left behind, nor sent again"

    try:
        visit(it, steps, "dashboard=D", "dashboard")
    finally:
        it.close()
    assert "Uncaught app" not in (tmp_path / "err.txt").read_text()


def test_commands_run_it(folder, tmp_path, capsys):
    assert main(["check", str(folder)]) == 0
    assert main(["export", "r", "--reports", str(folder), "--format", "csv", "-o", str(tmp_path / "out.csv")]) == 0
    assert "North" in (tmp_path / "out.csv").read_text()
